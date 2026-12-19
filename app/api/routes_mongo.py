"""MongoDB : CRUD des entités + agrégations pour les KPIs métier."""
import re
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from db import get_mongo

router = APIRouter(prefix="/api/mongo", tags=["MongoDB"])


# ============================ CRUD UTILISATEURS ============================
class Utilisateur(BaseModel):
    prenom: str
    nom: str
    email: str
    genre: str = "Unknown"
    annee_naissance: Optional[int] = None
    type_abonnement: str = "occasionnel"       # abonne | occasionnel
    programme_tarif_reduit: bool = False


@router.get("/utilisateurs")
def lister_utilisateurs(q: str = "", page: int = 1, taille: int = 20):
    """READ (liste) : recherche insensible à la casse sur nom, prénom, e-mail ou identifiant."""
    filtre = {}
    if q:
        motif = {"$regex": re.escape(q), "$options": "i"}
        filtre = {"$or": [{"nom": motif}, {"prenom": motif}, {"email": motif}, {"_id": motif}]}
    db = get_mongo()
    docs = list(db.utilisateurs.find(filtre).sort("_id", 1).skip((page - 1) * taille).limit(taille))
    return {"total": db.utilisateurs.count_documents(filtre), "page": page, "resultats": docs}


@router.get("/utilisateurs/{user_id}")
def lire_utilisateur(user_id: str):
    """READ (un document) + statistiques calculées par agrégation sur ses trajets."""
    db = get_mongo()
    u = db.utilisateurs.find_one({"_id": user_id})
    if not u:
        raise HTTPException(404, "Utilisateur introuvable")
    stats = list(db.locations.aggregate([
        {"$match": {"user_id": user_id}},
        {"$group": {"_id": None, "nb_trajets": {"$sum": 1}, "depense_usd": {"$sum": "$cout_usd"},
                    "duree_moy_min": {"$avg": {"$divide": ["$duree_sec", 60]}}}},
    ]))
    u["stats"] = stats[0] if stats else {"nb_trajets": 0, "depense_usd": 0, "duree_moy_min": 0}
    u["stats"].pop("_id", None)
    u["derniers_avis"] = list(db.avis.find({"user_id": user_id}).sort("date_avis", -1).limit(5))
    return u


@router.post("/utilisateurs", status_code=201)
def creer_utilisateur(u: Utilisateur):
    """CREATE : nouvel identifiant = plus grand U##### + 1."""
    db = get_mongo()
    if db.utilisateurs.find_one({"email": u.email}):
        raise HTTPException(409, "E-mail déjà utilisé")
    dernier = db.utilisateurs.find_one(sort=[("_id", -1)])
    nouvel_id = f"U{int(dernier['_id'][1:]) + 1:05d}" if dernier else "U00001"
    doc = {"_id": nouvel_id, **u.model_dump(exclude_none=True),
           "date_inscription": datetime.now().replace(microsecond=0)}
    db.utilisateurs.insert_one(doc)
    return doc


@router.put("/utilisateurs/{user_id}")
def modifier_utilisateur(user_id: str, u: Utilisateur):
    """UPDATE : $set des champs envoyés."""
    res = get_mongo().utilisateurs.update_one({"_id": user_id}, {"$set": u.model_dump(exclude_none=True)})
    if res.matched_count == 0:
        raise HTTPException(404, "Utilisateur introuvable")
    return lire_utilisateur(user_id)


@router.delete("/utilisateurs/{user_id}")
def supprimer_utilisateur(user_id: str):
    """DELETE : l'historique des trajets est conservé (anonymisé par l'identifiant)."""
    res = get_mongo().utilisateurs.delete_one({"_id": user_id})
    if res.deleted_count == 0:
        raise HTTPException(404, "Utilisateur introuvable")
    return {"supprime": user_id}


# ============================ PANNES / VÉLOS (lecture) ============================
@router.get("/pannes")
def lister_pannes(statut: str = "", gravite: str = "", limite: int = 50):
    """Filtre sur n'importe quel champ : c'est exactement ce que Cassandra ne sait pas faire."""
    filtre = {}
    if statut:
        filtre["statut"] = statut
    if gravite:
        filtre["gravite"] = gravite
    db = get_mongo()
    return {"total": db.pannes.count_documents(filtre),
            "resultats": list(db.pannes.find(filtre).sort("date_signalement", -1).limit(limite))}


@router.get("/velos/{velo_id}")
def lire_velo(velo_id: int):
    db = get_mongo()
    v = db.velos.find_one({"_id": velo_id})
    if not v:
        raise HTTPException(404, "Vélo introuvable")
    v["pannes"] = list(db.pannes.find({"velo_id": velo_id}).sort("date_signalement", -1))
    return v


@router.get("/stations")
def lister_stations():
    return list(get_mongo().stations.find().sort("_id", 1))


@router.get("/stations/proches")
def stations_proches(lat: float, lon: float, rayon_m: int = 1000):
    """Requête géographique $near (utilise l'index 2dsphere)."""
    return list(get_mongo().stations.find({"position": {"$near": {
        "$geometry": {"type": "Point", "coordinates": [lon, lat]}, "$maxDistance": rayon_m}}}).limit(10))


# ============================ KPIs (agrégations) ============================
@router.get("/kpi/resume")
def kpi_resume():
    db = get_mongo()
    total = list(db.locations.aggregate([{"$group": {
        "_id": None, "trajets": {"$sum": 1}, "revenu": {"$sum": "$cout_usd"},
        "duree_moy": {"$avg": "$duree_sec"}, "distance_moy": {"$avg": "$distance_km"}}}]))[0]
    return {
        "utilisateurs": db.utilisateurs.estimated_document_count(),
        "stations": db.stations.estimated_document_count(),
        "velos": db.velos.estimated_document_count(),
        "velos_electriques": db.velos.count_documents({"type": "electrique"}),
        "trajets": total["trajets"],
        "revenu_usd": round(total["revenu"], 2),
        "duree_moy_min": round(total["duree_moy"] / 60, 1),
        "distance_moy_km": round(total["distance_moy"], 2),
        "pannes_ouvertes": db.pannes.count_documents({"statut": "ouverte"}),
        "note_moyenne": round(list(db.avis.aggregate([{"$group": {"_id": None, "m": {"$avg": "$note"}}}]))[0]["m"], 2),
    }


@router.get("/kpi/revenus-par-zone")
def kpi_revenus_par_zone():
    """$group par station puis $lookup vers stations pour obtenir la zone, puis $group par zone."""
    return list(get_mongo().locations.aggregate([
        {"$group": {"_id": {"station": "$station_depart", "abonnement": "$type_abonnement"},
                    "revenu": {"$sum": "$cout_usd"}, "trajets": {"$sum": 1}}},
        {"$lookup": {"from": "stations", "localField": "_id.station", "foreignField": "_id", "as": "st"}},
        {"$unwind": "$st"},
        {"$group": {"_id": {"zone": "$st.zone", "abonnement": "$_id.abonnement"},
                    "revenu": {"$sum": "$revenu"}, "trajets": {"$sum": "$trajets"}}},
        {"$project": {"_id": 0, "zone": "$_id.zone", "abonnement": "$_id.abonnement",
                      "revenu": {"$round": ["$revenu", 2]}, "trajets": 1}},
        {"$sort": {"zone": 1, "abonnement": 1}},
    ]))


@router.get("/kpi/revenus-par-jour")
def kpi_revenus_par_jour():
    return list(get_mongo().locations.aggregate([
        {"$match": {"statut": "terminee"}},
        {"$group": {"_id": "$jour", "revenu": {"$sum": "$cout_usd"}, "trajets": {"$sum": 1}}},
        {"$project": {"_id": 0, "jour": "$_id", "revenu": {"$round": ["$revenu", 2]}, "trajets": 1}},
        {"$sort": {"jour": 1}},
    ]))


@router.get("/kpi/velo-classique-vs-electrique")
def kpi_types_velo():
    return list(get_mongo().locations.aggregate([
        {"$group": {"_id": "$type_velo", "trajets": {"$sum": 1}, "duree_moy_sec": {"$avg": "$duree_sec"},
                    "distance_moy_km": {"$avg": "$distance_km"}, "cout_moy": {"$avg": "$cout_usd"}}},
        {"$project": {"_id": 0, "type_velo": "$_id", "trajets": 1,
                      "duree_moy_min": {"$round": [{"$divide": ["$duree_moy_sec", 60]}, 1]},
                      "distance_moy_km": {"$round": ["$distance_moy_km", 2]},
                      "cout_moy": {"$round": ["$cout_moy", 2]}}},
    ]))


@router.get("/kpi/notes-stations")
def kpi_notes_stations(min_avis: int = 20):
    """$facet : top 10 et flop 10 dans une seule requête."""
    base = [
        {"$group": {"_id": "$station_id", "note_moy": {"$avg": "$note"}, "nb_avis": {"$sum": 1}}},
        {"$match": {"nb_avis": {"$gte": min_avis}}},
        {"$lookup": {"from": "stations", "localField": "_id", "foreignField": "_id", "as": "st"}},
        {"$project": {"_id": 0, "station_id": "$_id", "nom": {"$first": "$st.nom"},
                      "note_moy": {"$round": ["$note_moy", 2]}, "nb_avis": 1}},
    ]
    return list(get_mongo().avis.aggregate(base + [{"$facet": {
        "meilleures": [{"$sort": {"note_moy": -1}}, {"$limit": 10}],
        "pires": [{"$sort": {"note_moy": 1}}, {"$limit": 10}],
    }}]))[0]


@router.get("/kpi/pannes")
def kpi_pannes():
    db = get_mongo()
    par_type = list(db.pannes.aggregate([
        {"$group": {"_id": {"type": "$type_panne", "gravite": "$gravite"}, "nb": {"$sum": 1}}},
        {"$project": {"_id": 0, "type_panne": "$_id.type", "gravite": "$_id.gravite", "nb": 1}},
        {"$sort": {"type_panne": 1}},
    ]))
    delai = list(db.pannes.aggregate([
        {"$match": {"statut": "resolue"}},
        {"$project": {"type_panne": 1, "heures": {"$divide": [
            {"$subtract": ["$date_resolution", "$date_signalement"]}, 3_600_000]}}},
        {"$group": {"_id": "$type_panne", "delai_moy_h": {"$avg": "$heures"}, "nb": {"$sum": 1}}},
        {"$project": {"_id": 0, "type_panne": "$_id", "delai_moy_h": {"$round": ["$delai_moy_h", 1]}, "nb": 1}},
        {"$sort": {"delai_moy_h": -1}},
    ]))
    return {"par_type_gravite": par_type, "delai_resolution": delai}
