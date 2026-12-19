"""Chargement Cassandra : l'HISTORIQUE massif et daté (écrit une fois, jamais modifié).

Pourquoi Cassandra ici :
- releves (capteurs) et trajets = séries temporelles en ajout seul, très gros volume en production.
- On lit toujours "par clé, dans l'ordre du temps" -> clé de partition + colonne de clustering triée.
- Écritures très rapides et répartition horizontale (pas de maître unique).
- Compteurs natifs (table trajets_par_heure).

Attention : écrire None dans une colonne crée un TOMBSTONE (marqueur de suppression).
On utilise donc UNSET_VALUE pour "ne pas écrire la colonne" (ex : batterie d'un vélo classique).
"""
from pathlib import Path

from cassandra.concurrent import execute_concurrent_with_args
from cassandra.query import UNSET_VALUE

import config
from db import get_cassandra
from load.csv_utils import lignes, lire

SCHEMA = Path(__file__).with_name("schema_cassandra.cql")
LOT = 20_000


def creer_schema(session):
    texte = "\n".join(l for l in SCHEMA.read_text(encoding="utf-8").splitlines()
                      if not l.strip().startswith("--"))
    for instruction in texte.split(";"):
        if instruction.strip():
            session.execute(instruction)


def val(r, cle):
    """Valeur de la colonne ou UNSET_VALUE si absente (évite les tombstones)."""
    return r.get(cle, UNSET_VALUE)


def executer(session, cql, parametres, nom):
    stmt = session.prepare(cql)
    total = 0
    for i in range(0, len(parametres), LOT):
        paquet = parametres[i:i + LOT]
        execute_concurrent_with_args(session, stmt, paquet, concurrency=100, raise_on_first_error=True)
        total += len(paquet)
        print(f"  cassandra.{nom}: {total}/{len(parametres)}", end="\r")
    print(f"  cassandra.{nom}: {total} lignes          ")


def deja_charge(session):
    row = session.execute("SELECT valeur FROM velos.meta WHERE cle = 'chargement'").one()
    return row is not None and row.valeur == "ok"


def charger_profils(session, force=False):
    """Jumeau prédictif : profil horaire de chaque station (départs / arrivées par heure,
    semaine vs week-end). Chargé séparément pour pouvoir l'ajouter à une base déjà remplie."""
    row = session.execute("SELECT valeur FROM velos.meta WHERE cle = 'profils'").one()
    if row is not None and row.valeur == "ok" and not force:
        print("Cassandra profils déjà chargés -> ignoré")
        return
    session.execute("TRUNCATE velos.profil_station_heure")
    loc = lire("locations")
    loc["jour_type"] = loc["debut"].dt.dayofweek.map(lambda d: "weekend" if d >= 5 else "semaine")
    dep = loc.groupby(["station_depart", "jour_type", "heure"]).size().reset_index(name="nb")
    arr = loc.groupby(["station_arrivee", "jour_type", "heure"]).size().reset_index(name="nb")
    executer(session, """UPDATE velos.profil_station_heure SET departs = departs + ?
        WHERE station_id = ? AND jour_type = ? AND heure = ?""",
        [(int(a.nb), int(a.station_depart), a.jour_type, int(a.heure)) for a in dep.itertuples()],
        "profil_station_heure (départs)")
    executer(session, """UPDATE velos.profil_station_heure SET arrivees = arrivees + ?
        WHERE station_id = ? AND jour_type = ? AND heure = ?""",
        [(int(a.nb), int(a.station_arrivee), a.jour_type, int(a.heure)) for a in arr.itertuples()],
        "profil_station_heure (arrivées)")
    # nombre de jours observés de chaque type : sert à transformer un total en moyenne
    jours = loc.drop_duplicates("jour").assign(t=lambda d: d["jour_type"]).groupby("t").size()
    for t, n in jours.items():
        session.execute("INSERT INTO velos.meta (cle, valeur) VALUES (%s, %s)", (f"jours_{t}", str(int(n))))
    session.execute("INSERT INTO velos.meta (cle, valeur) VALUES ('profils', 'ok')")
    print("Cassandra profils : OK")


def charger(force=config.FORCE_RELOAD):
    session = get_cassandra()
    creer_schema(session)
    charger_profils(session, force)
    if deja_charge(session) and not force:
        print("Cassandra déjà chargé -> ignoré")
        return
    print("Cassandra : chargement...")
    for t in ["releves_par_velo", "trajets_par_utilisateur", "trajets_par_station_jour", "trajets_par_heure"]:
        session.execute(f"TRUNCATE velos.{t}")

    # --- Q1 : relevés capteurs (les recharges n'ont pas de location_id -> colonne non écrite)
    releves = [(r["velo_id"], r["horodatage"], r["latitude"], r["longitude"],
                val(r, "batterie_pct"), r["evenement"], val(r, "location_id"))
               for r in lignes(lire("releves"))]
    executer(session, """INSERT INTO velos.releves_par_velo
        (velo_id, horodatage, latitude, longitude, batterie_pct, evenement, location_id)
        VALUES (?, ?, ?, ?, ?, ?, ?)""", releves, "releves_par_velo")

    # --- Q2 et Q3 : les MÊMES trajets écrits dans deux tables (une par requête)
    loc = lire("locations")
    trajets = list(lignes(loc))
    executer(session, """INSERT INTO velos.trajets_par_utilisateur
        (user_id, debut, location_id, velo_id, station_depart, station_arrivee,
         duree_sec, distance_km, cout_usd, type_velo) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        [(r["user_id"], r["debut"], r["location_id"], r["velo_id"], r["station_depart"],
          r["station_arrivee"], r["duree_sec"], r["distance_km"], float(r["cout_usd"]), r["type_velo"])
         for r in trajets], "trajets_par_utilisateur")

    executer(session, """INSERT INTO velos.trajets_par_station_jour
        (station_depart, jour, debut, location_id, user_id, velo_id, station_arrivee, duree_sec, cout_usd)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        [(r["station_depart"], r["debut"].date(), r["debut"], r["location_id"], r["user_id"],
          r["velo_id"], r["station_arrivee"], r["duree_sec"], float(r["cout_usd"]))
         for r in trajets], "trajets_par_station_jour")

    # --- Q4 : compteurs. On pré-agrège avec pandas puis on fait "compteur = compteur + N"
    loc["jour_date"] = loc["debut"].dt.date
    loc["cents"] = (loc["cout_usd"] * 100).round().astype(int)
    agg = loc.groupby(["jour_date", "heure"]).agg(nb=("location_id", "size"),
                                                  duree=("duree_sec", "sum"),
                                                  cents=("cents", "sum")).reset_index()
    executer(session, """UPDATE velos.trajets_par_heure
        SET nb_trajets = nb_trajets + ?, duree_totale_sec = duree_totale_sec + ?,
            revenu_centimes = revenu_centimes + ?
        WHERE jour = ? AND heure = ?""",
        [(int(a.nb), int(a.duree), int(a.cents), a.jour_date, int(a.heure)) for a in agg.itertuples()],
        "trajets_par_heure")

    session.execute("INSERT INTO velos.meta (cle, valeur) VALUES ('chargement', 'ok')")
    print("Cassandra : OK")


if __name__ == "__main__":
    charger(force=True)
