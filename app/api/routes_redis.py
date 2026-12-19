"""Redis : état ACTUEL du réseau (lecture en mémoire, < 1 ms)."""
import json

from fastapi import APIRouter, HTTPException

from db import get_redis

router = APIRouter(prefix="/api/redis", tags=["Redis"])


def stations_par_ids(ids):
    """HGETALL de plusieurs stations en un seul aller-retour (pipeline)."""
    r = get_redis()
    pipe = r.pipeline()
    for i in ids:
        pipe.hgetall(f"station:{i}")
    return [s for s in pipe.execute() if s]


@router.get("/stations")
def toutes_les_stations():
    """Disponibilité de toutes les stations (pour la carte)."""
    return stations_par_ids(get_redis().zrange("stations:geo", 0, -1))


@router.get("/stations/{station_id}")
def une_station(station_id: int):
    r = get_redis()
    s = r.hgetall(f"station:{station_id}")
    if not s:
        raise HTTPException(404, "Station introuvable")
    s["velos"] = sorted(r.smembers(f"station:{station_id}:velos"), key=int)
    return s


@router.get("/proches")
def stations_proches(lat: float, lon: float, rayon_m: int = 800):
    """GEOSEARCH : stations dans un rayon, triées par distance, avec leur disponibilité."""
    r = get_redis()
    res = r.geosearch("stations:geo", longitude=lon, latitude=lat, radius=rayon_m, unit="m",
                      withdist=True, sort="ASC", count=10)
    stations = stations_par_ids([sid for sid, _ in res])
    for s, (_, dist) in zip(stations, res):
        s["distance_m"] = round(dist)
    return stations


@router.get("/alertes-stations")
def stations_vides_ou_pleines():
    """Stations sans vélo (impossible d'emprunter) ou sans place (impossible de rendre)."""
    stations = toutes_les_stations()
    return {
        "vides": [s for s in stations if int(s["velos_dispo"]) == 0],
        "pleines": [s for s in stations if int(s["places_libres"]) == 0],
    }


@router.get("/classements")
def classements(n: int = 10):
    """Sorted Sets : ZREVRANGE renvoie directement le top N, déjà trié."""
    r = get_redis()
    dep = r.zrevrange("classement:departs", 0, n - 1, withscores=True)
    arr = r.zrevrange("classement:arrivees", 0, n - 1, withscores=True)
    usr = r.zrevrange("classement:utilisateurs", 0, n - 1, withscores=True)
    noms = {s["id"]: s["nom"] for s in stations_par_ids({i for i, _ in dep + arr})}
    return {
        "stations_departs": [{"id": i, "nom": noms.get(i), "nb": int(sc)} for i, sc in dep],
        "stations_arrivees": [{"id": i, "nom": noms.get(i), "nb": int(sc)} for i, sc in arr],
        "utilisateurs": [{"user_id": i, "nb": int(sc)} for i, sc in usr],
    }


@router.get("/live")
def tableau_de_bord_temps_reel():
    r = get_redis()
    return {
        "trajets_en_cours": int(r.get("compteur:trajets_en_cours") or 0),
        "trajets_termines_live": int(r.get("compteur:trajets_live") or 0),
        "revenu_live_usd": round(float(r.get("compteur:revenu_live") or 0), 2),
        "evenements": [json.loads(e) for e in r.lrange("evenements", 0, 29)],
    }


@router.get("/velos/{velo_id}")
def etat_velo(velo_id: int):
    v = get_redis().hgetall(f"velo:{velo_id}")
    if not v:
        raise HTTPException(404, "Vélo introuvable")
    return v
