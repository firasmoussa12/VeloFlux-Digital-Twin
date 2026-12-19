"""Exports pour Power BI : des tables PLATES (une ligne = un fait), en JSON ou en CSV.

Power BI Desktop -> Obtenir des données -> Web -> http://localhost:8080/api/powerbi/stations
(ou ajouter ?format=csv). Chaque table vient de la base la mieux placée pour la produire.
"""
import csv
import io

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

from db import get_cassandra, get_mongo, get_redis, neo4j_query

router = APIRouter(prefix="/api/powerbi", tags=["Power BI"])


def sortie(lignes, colonnes, format_, nom):
    """Toutes les lignes ont TOUTES les colonnes (None si absent) : Power BI exige un schéma stable."""
    lignes = [{c: l.get(c) for c in colonnes} for l in lignes]
    if format_ == "csv":
        tampon = io.StringIO()
        ecrivain = csv.DictWriter(tampon, fieldnames=colonnes)
        ecrivain.writeheader()
        ecrivain.writerows(lignes)
        return Response(tampon.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{nom}.csv"'})
    return lignes


@router.get("/stations")
def stations(format: str = "json"):
    """Une ligne par station : référence (MongoDB) + état actuel (Redis) + solde du graphe (Neo4j)
    + qualité (MongoDB : notes et pannes ouvertes)."""
    db, r = get_mongo(), get_redis()
    notes = {d["_id"]: d for d in db.avis.aggregate([
        {"$group": {"_id": "$station_id", "note": {"$avg": "$note"}, "nb": {"$sum": 1}}}])}
    pannes = {d["_id"]: d["nb"] for d in db.pannes.aggregate([
        {"$match": {"statut": "ouverte"}}, {"$group": {"_id": "$station_id", "nb": {"$sum": 1}}}])}
    try:
        graphe = {d["id"]: d for d in neo4j_query(
            "MATCH (s:Station) RETURN s.id AS id, s.arrivees AS arrivees, s.departs AS departs, s.solde AS solde")}
    except Exception:  # noqa: BLE001
        graphe = {}
    bonus = {int(x) for x in r.smembers("stations:bonus")}
    pipe = r.pipeline()
    refs = list(db.stations.find().sort("_id", 1))
    for s in refs:
        pipe.hgetall(f"station:{s['_id']}")
    etats = pipe.execute()
    lignes = []
    for s, e in zip(refs, etats):
        sid, g, n = s["_id"], graphe.get(s["_id"], {}), notes.get(s["_id"], {})
        lignes.append({
            "station_id": sid, "nom": s["nom"], "zone": s["zone"], "capacite": s["capacite"],
            "latitude": s["position"]["coordinates"][1], "longitude": s["position"]["coordinates"][0],
            "velos_dispo": int(e.get("velos_dispo", 0)), "places_libres": int(e.get("places_libres", 0)),
            "taux_remplissage": round(int(e.get("velos_dispo", 0)) / s["capacite"], 3) if s["capacite"] else None,
            "arrivees": g.get("arrivees"), "departs": g.get("departs"), "solde": g.get("solde"),
            "note_moyenne": round(n["note"], 2) if n else None, "nb_avis": n.get("nb", 0),
            "pannes_ouvertes": pannes.get(sid, 0), "station_bonus": sid in bonus,
        })
    colonnes = ["station_id", "nom", "zone", "capacite", "latitude", "longitude", "velos_dispo",
                "places_libres", "taux_remplissage", "arrivees", "departs", "solde", "note_moyenne",
                "nb_avis", "pannes_ouvertes", "station_bonus"]
    return sortie(lignes, colonnes, format, "stations")


@router.get("/trajets-heure")
def trajets_heure(format: str = "json"):
    """Cassandra (table de compteurs) : une ligne par jour et par heure."""
    s = get_cassandra()
    lignes = []
    for r in s.execute("SELECT jour, heure, nb_trajets, duree_totale_sec, revenu_centimes FROM velos.trajets_par_heure"):
        j = r.jour.date()
        nb = r.nb_trajets or 0
        lignes.append({"jour": j.isoformat(), "heure": r.heure,
                       "type_jour": "weekend" if j.weekday() >= 5 else "semaine",
                       "nb_trajets": nb, "duree_moy_min": round((r.duree_totale_sec or 0) / nb / 60, 2) if nb else None,
                       "revenu_usd": round((r.revenu_centimes or 0) / 100, 2)})
    lignes.sort(key=lambda x: (x["jour"], x["heure"]))
    return sortie(lignes, ["jour", "heure", "type_jour", "nb_trajets", "duree_moy_min", "revenu_usd"], format, "trajets_heure")


@router.get("/revenus")
def revenus(format: str = "json"):
    """MongoDB : revenus par jour x station de départ x abonnement x type de vélo."""
    lignes = list(get_mongo().locations.aggregate([
        {"$match": {"statut": "terminee"}},
        {"$group": {"_id": {"jour": "$jour", "station": "$station_depart", "abonnement": "$type_abonnement",
                            "type_velo": "$type_velo"},
                    "trajets": {"$sum": 1}, "revenu": {"$sum": "$cout_usd"},
                    "duree": {"$sum": "$duree_sec"}, "distance": {"$sum": "$distance_km"}}},
        {"$project": {"_id": 0, "jour": "$_id.jour", "station_id": "$_id.station",
                      "abonnement": "$_id.abonnement", "type_velo": "$_id.type_velo", "trajets": 1,
                      "revenu_usd": {"$round": ["$revenu", 2]},
                      "duree_totale_min": {"$round": [{"$divide": ["$duree", 60]}, 1]},
                      "distance_totale_km": {"$round": ["$distance", 2]}}},
        {"$sort": {"jour": 1, "station_id": 1}},
    ], allowDiskUse=True))
    return sortie(lignes, ["jour", "station_id", "abonnement", "type_velo", "trajets", "revenu_usd",
                           "duree_totale_min", "distance_totale_km"], format, "revenus")


@router.get("/pannes")
def pannes(format: str = "json"):
    """MongoDB : une ligne par panne, avec le délai de réparation calculé."""
    lignes = []
    for p in get_mongo().pannes.find():
        fin = p.get("date_resolution")
        lignes.append({"panne_id": p["_id"], "velo_id": p["velo_id"], "station_id": p["station_id"],
                       "type_panne": p["type_panne"], "gravite": p["gravite"], "statut": p["statut"],
                       "date_signalement": p["date_signalement"].isoformat(sep=" "),
                       "date_resolution": fin.isoformat(sep=" ") if fin else None,
                       "delai_h": round((fin - p["date_signalement"]).total_seconds() / 3600, 1) if fin else None})
    return sortie(lignes, ["panne_id", "velo_id", "station_id", "type_panne", "gravite", "statut",
                           "date_signalement", "date_resolution", "delai_h"], format, "pannes")


@router.get("/flux")
def flux(n: int = 500, format: str = "json"):
    """Neo4j : les n relations FLUX les plus fortes (origine -> destination)."""
    lignes = neo4j_query("""
        MATCH (a:Station)-[f:FLUX]->(b:Station) WHERE a <> b
        RETURN a.id AS depart_id, a.nom AS depart, a.zone AS zone_depart,
               b.id AS arrivee_id, b.nom AS arrivee, b.zone AS zone_arrivee,
               f.nb_trajets AS nb_trajets, f.duree_moy_sec AS duree_moy_sec, f.distance_km AS distance_km
        ORDER BY f.nb_trajets DESC LIMIT $n""", n=n)
    return sortie(lignes, ["depart_id", "depart", "zone_depart", "arrivee_id", "arrivee", "zone_arrivee",
                           "nb_trajets", "duree_moy_sec", "distance_km"], format, "flux")


@router.get("/prevision")
def prevision(horizon: int = 3, format: str = "json"):
    """Jumeau prédictif : une ligne par station et par heure prévue (stock prévu)."""
    from api.routes_jumeau import prevision as calculer
    p = calculer(horizon)
    lignes = []
    for st in p["stations"]:
        for k, (h, stock) in enumerate(zip(st["heures"], st["courbe"])):
            lignes.append({"station_id": st["id"], "nom": st["nom"], "zone": st["zone"], "pas": k, "heure": h,
                           "stock_prevu": stock, "capacite": st["capacite"], "risque": st["risque"]})
    return sortie(lignes, ["station_id", "nom", "zone", "pas", "heure", "stock_prevu", "capacite", "risque"],
                  format, "prevision")


TABLES = ["stations", "trajets-heure", "revenus", "pannes", "flux", "prevision"]


@router.get("")
def catalogue():
    """Liste des tables disponibles pour Power BI."""
    return [{"table": t, "json": f"/api/powerbi/{t}", "csv": f"/api/powerbi/{t}?format=csv"} for t in TABLES]


@router.get("/{inconnue}")
def table_inconnue(inconnue: str):
    raise HTTPException(404, f"Table inconnue. Tables : {', '.join(TABLES)}")
