"""Opérations MÉTIER qui écrivent dans PLUSIEURS bases à la fois.

C'est ici qu'on voit le rôle de chaque SGBD sur un même événement :
  emprunter : Redis (vélo retiré de la station, trajet en cours) + MongoDB (location "en_cours")
              + Cassandra (relevé "debut_trajet")
  rendre    : Redis (vélo rangé, compteurs) + MongoDB (location terminée, coût)
              + Cassandra (relevé, historiques, compteurs horaires) + Neo4j (relation FLUX +1)

MongoDB et Redis sont obligatoires (l'opération échoue s'ils échouent).
Cassandra et Neo4j sont mis à jour "au mieux" : en cas d'erreur, on renvoie un avertissement
(cohérence à terme ; on pourrait rejouer l'événement plus tard).
"""
import json
import random
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from api.outils import calculer_cout, distance_km
from db import get_cassandra, get_mongo, get_redis, neo4j_query

router = APIRouter(prefix="/api/flux", tags=["Opérations multi-bases"])

DUREE_MAX_TRAJET = 3 * 3600   # TTL de la clé Redis "trajet en cours"
POINTS_BONUS = 10             # points éco pour un retour dans une station bonus


def maintenant():
    return datetime.now().replace(microsecond=0)


def journal(evenement):
    """Fil d'événements temps réel : LPUSH + LTRIM = liste des 100 derniers."""
    r = get_redis()
    evenement["heure"] = maintenant().strftime("%H:%M:%S")
    r.lpush("evenements", json.dumps(evenement, ensure_ascii=False))
    r.ltrim("evenements", 0, 99)


def inserer_releve(velo_id, horodatage, lat, lon, batterie, evenement, location_id):
    """Relevé capteur dans Cassandra. Une valeur absente (batterie d'un vélo classique,
    location_id d'un rééquilibrage) n'est pas écrite : écrire NULL créerait un tombstone."""
    champs = {"velo_id": velo_id, "horodatage": horodatage, "latitude": lat, "longitude": lon,
              "evenement": evenement, "location_id": location_id, "batterie_pct": batterie}
    champs = {k: v for k, v in champs.items() if v is not None}   # on n'écrit que les colonnes renseignées
    colonnes, valeurs = list(champs), list(champs.values())
    get_cassandra().execute(
        f"INSERT INTO velos.releves_par_velo ({', '.join(colonnes)}) VALUES ({', '.join(['%s'] * len(valeurs))})",
        valeurs)


def essayer(avertissements, nom, fonction):
    try:
        fonction()
    except Exception as e:  # noqa: BLE001
        avertissements.append(f"{nom} non mis à jour : {e.__class__.__name__}")


# =============================== EMPRUNTER ===============================
class Emprunt(BaseModel):
    user_id: str
    station_id: int


@router.post("/emprunter")
def emprunter(e: Emprunt):
    db, r = get_mongo(), get_redis()
    u = db.utilisateurs.find_one({"_id": e.user_id})
    if not u:
        raise HTTPException(404, "Utilisateur introuvable")
    if r.exists(f"trajet_en_cours:{e.user_id}"):
        raise HTTPException(409, "Cet utilisateur a déjà un trajet en cours")

    # SPOP est ATOMIQUE : deux personnes ne peuvent pas prendre le même vélo
    velo_id = r.spop(f"station:{e.station_id}:velos")
    if velo_id is None:
        raise HTTPException(409, "Aucun vélo disponible dans cette station")
    velo = r.hgetall(f"velo:{velo_id}")
    station = r.hgetall(f"station:{e.station_id}")

    location_id = f"L{r.incr('seq:location'):07d}"   # INCR atomique = identifiant unique
    debut = maintenant()
    trajet = {"location_id": location_id, "user_id": e.user_id, "velo_id": int(velo_id),
              "station_depart": e.station_id, "debut": debut.isoformat(),
              "type_abonnement": u.get("type_abonnement", "occasionnel"),
              "type_velo": velo.get("type", "classique"),
              "tarif_reduit": bool(u.get("programme_tarif_reduit", False))}

    # ---- Redis (temps réel)
    pipe = r.pipeline()
    pipe.hincrby(f"station:{e.station_id}", "velos_dispo", -1)
    pipe.hincrby(f"station:{e.station_id}", "places_libres", 1)
    pipe.hset(f"velo:{velo_id}", mapping={"station": "", "etat": "en_trajet"})
    pipe.set(f"trajet_en_cours:{e.user_id}", json.dumps(trajet), ex=DUREE_MAX_TRAJET)
    pipe.incr("compteur:trajets_en_cours")
    pipe.zincrby("classement:departs", 1, e.station_id)
    pipe.execute()

    # ---- MongoDB (référence)
    db.locations.insert_one({"_id": location_id, **{k: v for k, v in trajet.items() if k != "location_id"},
                             "debut": debut, "statut": "en_cours"})

    # ---- Cassandra (historique capteur)
    avert = []
    essayer(avert, "Cassandra", lambda: inserer_releve(
        int(velo_id), debut, float(station["lat"]), float(station["lon"]),
        int(velo["batterie"]) if "batterie" in velo else None, "debut_trajet", location_id))

    journal({"type": "emprunt", "texte": f"{e.user_id} emprunte le vélo {velo_id} à {station.get('nom')}"})
    return {**trajet, "avertissements": avert}


# =============================== RENDRE ===============================
class Retour(BaseModel):
    user_id: str
    station_id: int
    duree_sec: Optional[int] = None   # utilisé par le simulateur pour une durée réaliste


@router.post("/rendre")
def rendre(ret: Retour):
    db, r = get_mongo(), get_redis()
    brut = r.get(f"trajet_en_cours:{ret.user_id}")
    if not brut:
        raise HTTPException(404, "Aucun trajet en cours pour cet utilisateur")
    t = json.loads(brut)
    arrivee = r.hgetall(f"station:{ret.station_id}")
    if not arrivee:
        raise HTTPException(404, "Station introuvable")
    if int(arrivee["places_libres"]) <= 0:
        raise HTTPException(409, "Station pleine : aucune place libre")
    depart = r.hgetall(f"station:{t['station_depart']}")

    debut = datetime.fromisoformat(t["debut"])
    fin = maintenant()
    duree = ret.duree_sec or max(60, int((fin - debut).total_seconds()))
    dist = distance_km(depart["lat"], depart["lon"], arrivee["lat"], arrivee["lon"])
    cout = calculer_cout(duree, t["type_abonnement"], t["type_velo"], t["tarif_reduit"])
    velo_id = t["velo_id"]
    velo = r.hgetall(f"velo:{velo_id}")
    batterie = None
    if "batterie" in velo:   # un vélo électrique se décharge pendant le trajet
        batterie = max(0, int(velo["batterie"]) - random.randint(1, 8))

    # ---- Redis
    pipe = r.pipeline()
    pipe.sadd(f"station:{ret.station_id}:velos", velo_id)
    pipe.hincrby(f"station:{ret.station_id}", "velos_dispo", 1)
    pipe.hincrby(f"station:{ret.station_id}", "places_libres", -1)
    pipe.hset(f"velo:{velo_id}", mapping={"station": ret.station_id, "etat": "en_service",
                                          **({"batterie": batterie} if batterie is not None else {})})
    pipe.delete(f"trajet_en_cours:{ret.user_id}")
    pipe.decr("compteur:trajets_en_cours")
    pipe.incr("compteur:trajets_live")
    pipe.incrbyfloat("compteur:revenu_live", cout)
    pipe.zincrby("classement:arrivees", 1, ret.station_id)
    pipe.zincrby("classement:utilisateurs", 1, ret.user_id)
    pipe.execute()

    # ---- MongoDB
    db.locations.update_one({"_id": t["location_id"]}, {"$set": {
        "station_arrivee": ret.station_id, "fin": fin, "duree_sec": duree, "distance_km": dist,
        "cout_usd": cout, "statut": "terminee", "jour": debut.date().isoformat(), "heure": debut.hour,
        "boucle": ret.station_id == t["station_depart"], "trajet_long": duree > DUREE_MAX_TRAJET}})
    maj_velo = {"$set": {"station_actuelle": ret.station_id, "dernier_trajet": fin, "etat": "en_service"},
                "$inc": {"nb_trajets": 1}}
    if batterie is not None:
        maj_velo["$set"]["batterie.pct"] = batterie
    db.velos.update_one({"_id": velo_id}, maj_velo)

    avert = []

    # ---- Cassandra : 1 relevé + 2 historiques + compteurs
    def ecrire_cassandra():
        s = get_cassandra()
        inserer_releve(velo_id, fin, float(arrivee["lat"]), float(arrivee["lon"]), batterie,
                       "fin_trajet", t["location_id"])
        s.execute("""INSERT INTO velos.trajets_par_utilisateur (user_id, debut, location_id, velo_id,
                     station_depart, station_arrivee, duree_sec, distance_km, cout_usd, type_velo)
                     VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                  (ret.user_id, debut, t["location_id"], velo_id, t["station_depart"], ret.station_id,
                   duree, dist, cout, t["type_velo"]))
        s.execute("""INSERT INTO velos.trajets_par_station_jour (station_depart, jour, debut, location_id,
                     user_id, velo_id, station_arrivee, duree_sec, cout_usd)
                     VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                  (t["station_depart"], debut.date(), debut, t["location_id"], ret.user_id, velo_id,
                   ret.station_id, duree, cout))
        s.execute("""UPDATE velos.trajets_par_heure SET nb_trajets = nb_trajets + 1,
                     duree_totale_sec = duree_totale_sec + %s, revenu_centimes = revenu_centimes + %s
                     WHERE jour = %s AND heure = %s""", (duree, round(cout * 100), debut.date(), debut.hour))
        # le profil du jumeau prédictif APPREND en continu : +1 départ, +1 arrivée
        jour_type = "weekend" if debut.weekday() >= 5 else "semaine"
        s.execute("""UPDATE velos.profil_station_heure SET departs = departs + 1
                     WHERE station_id = %s AND jour_type = %s AND heure = %s""",
                  (t["station_depart"], jour_type, debut.hour))
        s.execute("""UPDATE velos.profil_station_heure SET arrivees = arrivees + 1
                     WHERE station_id = %s AND jour_type = %s AND heure = %s""",
                  (ret.station_id, jour_type, fin.hour))
    essayer(avert, "Cassandra", ecrire_cassandra)

    # ---- Neo4j : la relation FLUX est mise à jour (moyenne glissante de la durée)
    essayer(avert, "Neo4j", lambda: neo4j_query("""
        MATCH (a:Station {id: $a}), (b:Station {id: $b})
        MERGE (a)-[f:FLUX]->(b)
        ON CREATE SET f.nb_trajets = 1, f.duree_moy_sec = $duree, f.distance_km = $dist
        ON MATCH SET f.duree_moy_sec = toInteger((f.duree_moy_sec * f.nb_trajets + $duree) / (f.nb_trajets + 1)),
                     f.nb_trajets = f.nb_trajets + 1
        SET a.departs = a.departs + 1, a.solde = a.solde - 1
        SET b.arrivees = b.arrivees + 1, b.solde = b.solde + 1""",
        a=t["station_depart"], b=ret.station_id, duree=duree, dist=dist))

    journal({"type": "retour", "texte": f"{ret.user_id} rend le vélo {velo_id} à {arrivee['nom']} "
                                         f"({duree // 60} min, {cout} $)"})
    # Station bonus du jumeau prédictif (Redis) : l'usager aide le réseau -> points éco
    bonus = 0
    if r.sismember("stations:bonus", ret.station_id):
        bonus = POINTS_BONUS
        r.zincrby("classement:eco", bonus, ret.user_id)
        db.utilisateurs.update_one({"_id": ret.user_id}, {"$inc": {"points_eco": bonus}})
        journal({"type": "bonus", "texte": f"{ret.user_id} gagne {bonus} points en rendant son vélo "
                                           f"à {arrivee['nom']} (station en manque)"})
    if batterie is not None and batterie < 15:
        journal({"type": "alerte", "texte": f"Batterie faible ({batterie} %) : vélo {velo_id}"})
    return {"location_id": t["location_id"], "velo_id": velo_id, "duree_sec": duree,
            "distance_km": dist, "cout_usd": cout, "batterie": batterie, "points_bonus": bonus,
            "avertissements": avert}


@router.get("/trajet-en-cours/{user_id}")
def trajet_en_cours(user_id: str):
    r = get_redis()
    brut = r.get(f"trajet_en_cours:{user_id}")
    if not brut:
        raise HTTPException(404, "Aucun trajet en cours")
    return {**json.loads(brut), "expire_dans_sec": r.ttl(f"trajet_en_cours:{user_id}")}


# =============================== PANNES (CRUD multi-bases) ===============================
class Panne(BaseModel):
    velo_id: int
    station_id: int
    type_panne: str          # frein, pneu, chaine, batterie...
    gravite: str = "mineure"  # mineure | majeure | critique
    user_id: Optional[str] = None


def changer_etat_velo(velo_id, etat):
    """Met l'état du vélo à jour dans MongoDB et Redis ; retire/ajoute le vélo de sa station."""
    db, r = get_mongo(), get_redis()
    db.velos.update_one({"_id": velo_id}, {"$set": {"etat": etat}})
    r.hset(f"velo:{velo_id}", "etat", etat)
    station = r.hget(f"velo:{velo_id}", "station")
    if not station:
        return
    cle = f"station:{station}:velos"
    if etat != "en_service" and r.srem(cle, velo_id):
        r.hincrby(f"station:{station}", "velos_dispo", -1)
        r.hincrby(f"station:{station}", "places_libres", 1)
    elif etat == "en_service" and not r.sismember(cle, velo_id) \
            and int(r.hget(f"station:{station}", "places_libres") or 0) > 0:
        r.sadd(cle, velo_id)
        r.hincrby(f"station:{station}", "velos_dispo", 1)
        r.hincrby(f"station:{station}", "places_libres", -1)


@router.post("/pannes", status_code=201)
def declarer_panne(p: Panne):
    db, r = get_mongo(), get_redis()
    if not db.velos.find_one({"_id": p.velo_id}):
        raise HTTPException(404, "Vélo introuvable")
    panne_id = f"P{r.incr('seq:panne'):05d}"
    doc = {"_id": panne_id, **p.model_dump(exclude_none=True),
           "date_signalement": maintenant(), "statut": "ouverte"}
    db.pannes.insert_one(doc)
    if p.gravite in ("majeure", "critique"):
        changer_etat_velo(p.velo_id, "en_maintenance")

    avert = []
    essayer(avert, "Neo4j", lambda: neo4j_query("""
        MATCH (v:Velo {id: $velo}), (s:Station {id: $station})
        CREATE (v)-[:A_EU]->(pa:Panne {id: $id, type_panne: $type, gravite: $gravite, statut: 'ouverte'})
               -[:SIGNALEE_A]->(s)
        WITH pa OPTIONAL MATCH (u:Utilisateur {id: $user})
        FOREACH (_ IN CASE WHEN u IS NULL THEN [] ELSE [1] END | CREATE (u)-[:A_SIGNALE]->(pa))""",
        velo=p.velo_id, station=p.station_id, id=panne_id, type=p.type_panne, gravite=p.gravite, user=p.user_id))

    journal({"type": "alerte" if p.gravite == "critique" else "panne",
             "texte": f"Panne {p.gravite} ({p.type_panne}) sur le vélo {p.velo_id}"})
    if p.gravite == "critique":
        r.publish("alertes", json.dumps({"panne_id": panne_id, "velo_id": p.velo_id}))  # Pub/Sub
    return {**doc, "avertissements": avert}


@router.put("/pannes/{panne_id}/resoudre")
def resoudre_panne(panne_id: str):
    db = get_mongo()
    panne = db.pannes.find_one({"_id": panne_id})
    if not panne:
        raise HTTPException(404, "Panne introuvable")
    if panne["statut"] == "resolue":
        raise HTTPException(409, "Panne déjà résolue")
    db.pannes.update_one({"_id": panne_id}, {"$set": {"statut": "resolue", "date_resolution": maintenant()}})
    # le vélo repart en service s'il n'a plus d'autre panne ouverte
    if not db.pannes.find_one({"velo_id": panne["velo_id"], "statut": "ouverte"}):
        changer_etat_velo(panne["velo_id"], "en_service")
    avert = []
    essayer(avert, "Neo4j", lambda: neo4j_query(
        "MATCH (p:Panne {id: $id}) SET p.statut = 'resolue'", id=panne_id))
    journal({"type": "reparation", "texte": f"Panne {panne_id} résolue (vélo {panne['velo_id']})"})
    return {**db.pannes.find_one({"_id": panne_id}), "avertissements": avert}


@router.delete("/pannes/{panne_id}")
def supprimer_panne(panne_id: str):
    if get_mongo().pannes.delete_one({"_id": panne_id}).deleted_count == 0:
        raise HTTPException(404, "Panne introuvable")
    avert = []
    essayer(avert, "Neo4j", lambda: neo4j_query("MATCH (p:Panne {id: $id}) DETACH DELETE p", id=panne_id))
    return {"supprime": panne_id, "avertissements": avert}
