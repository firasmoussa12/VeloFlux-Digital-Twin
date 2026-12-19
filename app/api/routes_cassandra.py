"""Cassandra : lecture de l'historique PAR CLÉ DE PARTITION (jamais de recherche libre)."""
from datetime import date

from cassandra.util import Date as CassDate
from fastapi import APIRouter

from db import get_cassandra

router = APIRouter(prefix="/api/cassandra", tags=["Cassandra"])

JOURS_WEEKEND = {5, 6}  # samedi, dimanche (date.weekday())


def lignes(rows):
    """Convertit les lignes Cassandra en dict (le type 'date' de Cassandra -> texte AAAA-MM-JJ)."""
    return [{k: (str(v.date()) if isinstance(v, CassDate) else v) for k, v in r._asdict().items()}
            for r in rows]


@router.get("/utilisateurs/{user_id}/trajets")
def trajets_utilisateur(user_id: str, limite: int = 20):
    """Partition = user_id ; déjà triée par date décroissante -> lecture directe, sans tri."""
    rows = get_cassandra().execute(
        "SELECT * FROM velos.trajets_par_utilisateur WHERE user_id = %s LIMIT %s", (user_id, limite))
    return lignes(rows)


@router.get("/velos/{velo_id}/releves")
def releves_velo(velo_id: int, limite: int = 100):
    """Série temporelle d'un vélo (batterie, GPS)."""
    rows = get_cassandra().execute(
        "SELECT * FROM velos.releves_par_velo WHERE velo_id = %s LIMIT %s", (velo_id, limite))
    return lignes(rows)


@router.get("/stations/{station_id}/jour/{jour}")
def departs_station_jour(station_id: int, jour: date):
    """Partition composite (station, jour) : on DOIT donner les deux."""
    rows = get_cassandra().execute(
        "SELECT * FROM velos.trajets_par_station_jour WHERE station_depart = %s AND jour = %s",
        (station_id, jour))
    return lignes(rows)


@router.get("/trajets-par-heure")
def trajets_par_heure():
    """Lit la table de compteurs puis calcule la moyenne par heure : semaine vs week-end."""
    s = get_cassandra()
    jours = [r.jour.date() for r in s.execute("SELECT DISTINCT jour FROM velos.trajets_par_heure")]
    cumul = {"semaine": [0] * 24, "weekend": [0] * 24}
    nb_jours = {"semaine": 0, "weekend": 0}
    par_jour = []
    for j in sorted(jours):
        type_j = "weekend" if j.weekday() in JOURS_WEEKEND else "semaine"
        nb_jours[type_j] += 1
        total = 0
        for r in s.execute("SELECT heure, nb_trajets FROM velos.trajets_par_heure WHERE jour = %s", (j,)):
            cumul[type_j][r.heure] += r.nb_trajets
            total += r.nb_trajets
        par_jour.append({"jour": j.isoformat(), "trajets": total})
    moyenne = {k: [round(v / max(nb_jours[k], 1), 1) for v in cumul[k]] for k in cumul}
    return {"moyenne_par_heure": moyenne, "nb_jours": nb_jours, "par_jour": par_jour}
