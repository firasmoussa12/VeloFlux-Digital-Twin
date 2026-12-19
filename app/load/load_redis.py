"""Chargement Redis : l'ÉTAT ACTUEL en mémoire (temps réel). Aucun historique ici.

Pourquoi Redis ici :
- La disponibilité d'une station change à CHAQUE emprunt/retour -> HINCRBY en mémoire, O(1), < 1 ms.
- Structures adaptées : Hash (station, vélo), Set (vélos présents), Sorted Set (classements),
  GEO (stations proches), List (fil d'événements), clé avec TTL (trajet en cours), INCR (identifiants).
- Données reconstructibles : si Redis est vidé, on relance ce script depuis les CSV / MongoDB.

Clés créées :
  station:{id}            Hash  nom, zone, capacite, lat, lon, velos_dispo, places_libres
  station:{id}:velos      Set   identifiants des vélos disponibles à la station
  velo:{id}               Hash  type, etat, station, batterie (si électrique)
  stations:geo            GEO   position de chaque station
  classement:departs      ZSet  station -> nombre de départs
  classement:arrivees     ZSet  station -> nombre d'arrivées
  classement:utilisateurs ZSet  user_id -> nombre de trajets
  seq:location / seq:panne       compteurs pour générer les nouveaux identifiants
"""
import config
from db import get_redis
from load.csv_utils import lignes, lire


def charger(force=config.FORCE_RELOAD):
    r = get_redis()
    if r.exists("stations:geo") and not force:
        print("Redis déjà chargé -> ignoré")
        return
    print("Redis : chargement...")
    r.flushdb()

    stations = lire("stations")
    velos = lire("velos")
    loc = lire("locations")

    # Vélos en service rangés par station (dans la limite de la capacité)
    en_service = velos[velos.etat == "en_service"].groupby("station_actuelle")["velo_id"].apply(list)

    pipe = r.pipeline()   # pipeline = on envoie tout en un seul aller-retour réseau
    for s in lignes(stations):
        sid = s["station_id"]
        presents = en_service.get(sid, [])[: s["capacite"]]   # le surplus est considéré "au dépôt"
        pipe.hset(f"station:{sid}", mapping={
            "id": sid, "nom": s["nom"], "zone": s["zone"], "capacite": s["capacite"],
            "lat": s["latitude"], "lon": s["longitude"],
            "velos_dispo": len(presents), "places_libres": s["capacite"] - len(presents),
        })
        if presents:
            pipe.sadd(f"station:{sid}:velos", *presents)
        pipe.geoadd("stations:geo", (s["longitude"], s["latitude"], sid))

    for v in lignes(velos):
        infos = {"id": v["velo_id"], "type": v["type"], "etat": v["etat"],
                 "station": v.get("station_actuelle", "")}
        if v["type"] == "electrique":
            infos["batterie"] = v.get("batterie_pct", 100)
        pipe.hset(f"velo:{v['velo_id']}", mapping=infos)
    pipe.execute()

    # Classements (Sorted Sets) initialisés avec l'historique
    r.zadd("classement:departs", loc.groupby("station_depart").size().to_dict())
    r.zadd("classement:arrivees", loc.groupby("station_arrivee").size().to_dict())
    r.zadd("classement:utilisateurs", loc.groupby("user_id").size().to_dict())

    # Compteurs d'identifiants : le prochain trajet sera L0183216, la prochaine panne P01601
    r.set("seq:location", int(loc.location_id.str[1:].astype(int).max()))
    r.set("seq:panne", int(lire("pannes").panne_id.str[1:].astype(int).max()))
    r.set("compteur:trajets_en_cours", 0)

    print(f"  redis: {r.dbsize()} clés")
    print("Redis : OK")


if __name__ == "__main__":
    charger(force=True)
