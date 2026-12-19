"""Banc d'essai : la MÊME question posée aux différentes bases, temps mesuré en direct.

Pour chaque question, on exécute la requête dans chaque base capable d'y répondre (20 fois,
on garde la médiane), et on explique pourquoi les autres bases sont écartées.
C'est la preuve chiffrée du choix « cette base et pas l'autre ».
"""
import statistics
import time

from fastapi import APIRouter, HTTPException

from db import get_cassandra, get_mongo, get_redis, neo4j_query

router = APIRouter(prefix="/api/benchmark", tags=["Banc d'essai des SGBD"])

REPETITIONS = 20
STATION, USAGER, LAT, LON = 67, "U07394", 37.776, -122.395


def mesurer(fonction):
    """Exécute fonction() une fois pour chauffer, puis REPETITIONS fois (5 si la requête est lourde) ;
    renvoie la médiane en ms."""
    t0 = time.perf_counter()
    resultat = fonction()
    n = REPETITIONS if (time.perf_counter() - t0) * 1000 < 50 else 5
    durees = []
    for _ in range(n):
        t0 = time.perf_counter()
        fonction()
        durees.append((time.perf_counter() - t0) * 1000)
    return round(statistics.median(durees), 2), n


# ---------------------------------------------------------------- les requêtes de chaque base
def dispo_redis():
    return int(get_redis().hget(f"station:{STATION}", "velos_dispo"))


def dispo_mongo():
    return get_mongo().velos.count_documents({"station_actuelle": STATION, "etat": "en_service"})


def historique_cassandra():
    return len(list(get_cassandra().execute(
        "SELECT debut, station_depart, station_arrivee FROM velos.trajets_par_utilisateur "
        "WHERE user_id = %s LIMIT 20", (USAGER,))))


def historique_mongo():
    return len(list(get_mongo().locations.find({"user_id": USAGER}, {"debut": 1, "station_depart": 1,
                    "station_arrivee": 1}).sort("debut", -1).limit(20)))


def kpi_mongo():
    return len(list(get_mongo().locations.aggregate([
        {"$group": {"_id": "$station_depart", "revenu": {"$sum": "$cout_usd"}}},
        {"$lookup": {"from": "stations", "localField": "_id", "foreignField": "_id", "as": "st"}},
        {"$unwind": "$st"},
        {"$group": {"_id": "$st.zone", "revenu": {"$sum": "$revenu"}}}])))


def destinations_neo4j():
    return len(neo4j_query("""MATCH (s:Station {id: $id})-[f:FLUX]->(d:Station) WHERE d <> s
        RETURN d.id AS id, f.nb_trajets AS nb ORDER BY nb DESC LIMIT 5""", id=STATION))


def destinations_mongo():
    return len(list(get_mongo().locations.aggregate([
        {"$match": {"station_depart": STATION, "station_arrivee": {"$ne": STATION}}},
        {"$group": {"_id": "$station_arrivee", "nb": {"$sum": 1}}},
        {"$sort": {"nb": -1}}, {"$limit": 5}])))


def destinations_cassandra():
    """Possible, mais il faut lire 28 partitions (une par jour) puis compter en Python."""
    s = get_cassandra()
    compte = {}
    jours = [r.jour.date() for r in s.execute("SELECT DISTINCT jour FROM velos.trajets_par_heure")]
    for j in jours:
        for r in s.execute("SELECT station_arrivee FROM velos.trajets_par_station_jour "
                           "WHERE station_depart = %s AND jour = %s", (STATION, j)):
            if r.station_arrivee != STATION:
                compte[r.station_arrivee] = compte.get(r.station_arrivee, 0) + 1
    return len(sorted(compte.items(), key=lambda x: -x[1])[:5])


def deux_sauts_neo4j():
    return len(neo4j_query("""
        MATCH (s:Station {id: $id})<-[:FREQUENTE]-(u:Utilisateur)-[:FREQUENTE]->(autre:Station)
        WHERE autre <> s
        RETURN autre.id AS id, count(DISTINCT u) AS n ORDER BY n DESC LIMIT 5""", id=STATION))


def deux_sauts_mongo():
    """Même question en MongoDB : deux agrégations successives (les habitués, puis leurs stations)."""
    db = get_mongo()
    habitues = [d["_id"] for d in db.locations.aggregate([
        {"$match": {"station_depart": STATION}},
        {"$group": {"_id": "$user_id", "nb": {"$sum": 1}}},
        {"$match": {"nb": {"$gte": 2}}}])]
    return len(list(db.locations.aggregate([
        {"$match": {"user_id": {"$in": habitues}, "station_depart": {"$ne": STATION}}},
        {"$group": {"_id": {"s": "$station_depart", "u": "$user_id"}, "nb": {"$sum": 1}}},
        {"$match": {"nb": {"$gte": 2}}},
        {"$group": {"_id": "$_id.s", "n": {"$sum": 1}}},
        {"$sort": {"n": -1}}, {"$limit": 5}])))


def proches_redis():
    return len(get_redis().geosearch("stations:geo", longitude=LON, latitude=LAT, radius=500, unit="m"))


def proches_mongo():
    return len(list(get_mongo().stations.find({"position": {"$near": {
        "$geometry": {"type": "Point", "coordinates": [LON, LAT]}, "$maxDistance": 500}}}, {"_id": 1})))


def proches_neo4j():
    return len(neo4j_query("""MATCH (s:Station)
        WHERE point.distance(s.position, point({latitude: $lat, longitude: $lon})) < 500
        RETURN s.id""", lat=LAT, lon=LON))


# ---------------------------------------------------------------- les 6 questions
SCENARIOS = [
    {"id": "dispo", "question": "Combien de vélos à la station 67, maintenant ?", "choix": "redis",
     "bases": {
         "redis": (dispo_redis, "HGET station:67 velos_dispo"),
         "mongodb": (dispo_mongo, "count_documents sur velos (station, état)"),
         "cassandra": "Un compteur Cassandra ne permet pas de retirer un vélo précis de façon atomique (SPOP) : deux usagers pourraient prendre le même vélo, et une lecture suit chaque écriture.",
         "neo4j": "Il faudrait une relation (Velo)-[:EST_A]->(Station) recréée à chaque emprunt : écriture transactionnelle sur disque, des milliers de fois par minute.",
     }},
    {"id": "historique", "question": "Les 20 derniers trajets de l'usager U07394", "choix": "cassandra",
     "bases": {
         "cassandra": (historique_cassandra, "1 partition user_id, déjà triée par date"),
         "mongodb": (historique_mongo, "find + sort + limit (index user_id, debut)"),
         "redis": "Tout l'historique devrait tenir en RAM : 183 215 trajets ici, des milliards en production.",
         "neo4j": "Un trajet n'est pas un lien à parcourir : on lit par clé, sans saut ; le graphe n'apporte rien et coûte en stockage.",
     }},
    {"id": "kpi", "question": "Revenu total par zone géographique", "choix": "mongodb",
     "bases": {
         "mongodb": (kpi_mongo, "$group → $lookup → $group"),
         "cassandra": "Pas de GROUP BY libre ni de jointure : il faudrait créer une table pré-agrégée pour chaque indicateur.",
         "redis": "Pas de langage d'agrégation : il faudrait rapatrier les 183 215 trajets en Python.",
         "neo4j": "Le revenu n'est pas une relation ; agréger 183 215 trajets n'est pas le métier d'une base graphe.",
     }},
    {"id": "destinations", "question": "Les 5 destinations les plus fréquentes depuis la station 67", "choix": "neo4j",
     "bases": {
         "neo4j": (destinations_neo4j, "1 saut sur la relation FLUX (déjà agrégée)"),
         "mongodb": (destinations_mongo, "$match + $group sur les trajets"),
         "cassandra": (destinations_cassandra, "28 partitions (une par jour) + comptage en Python"),
         "redis": "Il faudrait maintenir un Sorted Set par station de départ, à la main, sans pouvoir l'interroger autrement.",
     }},
    {"id": "deux_sauts", "question": "Les habitués de la station 67 : où partent-ils aussi ? (2 sauts)", "choix": "neo4j",
     "bases": {
         "neo4j": (deux_sauts_neo4j, "Station ← Utilisateur → Station en un motif"),
         "mongodb": (deux_sauts_mongo, "2 agrégations enchaînées ($in sur les habitués)"),
         "cassandra": "Pas de jointure : il faudrait lire la partition de chaque habitué, une requête par usager.",
         "redis": "Il faudrait croiser des Sets usager par usager dans le code : aucun parcours de graphe.",
     }},
    {"id": "proches", "question": "Les stations à moins de 500 m de la gare Caltrain", "choix": "redis",
     "bases": {
         "redis": (proches_redis, "GEOSEARCH (index géo en mémoire)"),
         "mongodb": (proches_mongo, "$near sur l'index 2dsphere"),
         "neo4j": (proches_neo4j, "point.distance sur toutes les stations"),
         "cassandra": "Aucun index géographique : il faudrait lire toutes les stations et filtrer en Python.",
     }},
]
NOMS = {"redis": "Redis", "mongodb": "MongoDB", "cassandra": "Cassandra", "neo4j": "Neo4j"}


@router.get("")
def liste():
    return [{"id": s["id"], "question": s["question"], "choix": s["choix"]} for s in SCENARIOS]


@router.get("/{scenario_id}")
def executer(scenario_id: str):
    sc = next((s for s in SCENARIOS if s["id"] == scenario_id), None)
    if not sc:
        raise HTTPException(404, "Scénario inconnu")
    if scenario_id == "dispo":
        get_mongo().velos.create_index([("station_actuelle", 1), ("etat", 1)])   # comparaison équitable
    resultats = []
    for base in ["redis", "mongodb", "cassandra", "neo4j"]:
        entree = sc["bases"][base]
        ligne = {"base": base, "nom": NOMS[base], "choisie": base == sc["choix"]}
        if isinstance(entree, str):
            ligne.update(statut="ecartee", raison=entree)
        else:
            fonction, detail = entree
            try:
                ms, n = mesurer(fonction)
                ligne.update(statut="mesuree", ms=ms, detail=detail, executions=n)
            except Exception as e:  # noqa: BLE001
                ligne.update(statut="indisponible", detail=detail, raison=f"base indisponible ({e.__class__.__name__})")
        resultats.append(ligne)
    return {"id": sc["id"], "question": sc["question"], "choix": sc["choix"],
            "repetitions": REPETITIONS, "resultats": resultats}
