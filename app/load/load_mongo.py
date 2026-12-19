"""Chargement MongoDB : la base de RÉFÉRENCE (une collection par entité).

Pourquoi MongoDB ici :
- CRUD et recherche sur n'importe quel champ (index secondaires) : fiches utilisateur, vélo, panne...
- Pipeline d'agrégation ($group, $lookup) pour les KPIs métier (revenus, notes, pannes).
- Index géographique 2dsphere sur les stations.
- Documents imbriqués : un vélo électrique a un sous-document "batterie", pas un vélo classique.
"""
from pymongo import ASCENDING, DESCENDING, GEOSPHERE

import config
from db import get_mongo
from load.csv_utils import lignes, lire

LOT = 10_000  # insert_many par paquets


def inserer(collection, docs):
    lot = []
    for d in docs:
        lot.append(d)
        if len(lot) == LOT:
            collection.insert_many(lot, ordered=False)
            lot = []
    if lot:
        collection.insert_many(lot, ordered=False)
    print(f"  mongo.{collection.name}: {collection.estimated_document_count()} documents")


def doc_station(r):
    return {
        "_id": r["station_id"],
        "nom": r["nom"],
        "zone": r["zone"],
        "capacite": r["capacite"],
        # Format GeoJSON : [longitude, latitude] (dans cet ordre !)
        "position": {"type": "Point", "coordinates": [r["longitude"], r["latitude"]]},
    }


def doc_velo(r):
    d = {
        "_id": r["velo_id"],
        "type": r["type"],
        "etat": r["etat"],
        "station_actuelle": r.get("station_actuelle"),
        "dernier_trajet": r.get("dernier_trajet"),
        "nb_trajets": r["nb_trajets"],
    }
    if r["type"] == "electrique":   # champ présent SEULEMENT pour les vélos électriques
        d["batterie"] = {"pct": r.get("batterie_pct")}
    return d


def doc_avec_id(cle):
    """Renomme la clé métier (user_id, location_id...) en _id."""
    def f(r):
        r["_id"] = r.pop(cle)
        return r
    return f


def charger(force=config.FORCE_RELOAD):
    db = get_mongo()
    if db.locations.estimated_document_count() > 0 and not force:
        print("MongoDB déjà chargé -> ignoré")
        return
    print("MongoDB : chargement...")
    for nom in ["stations", "velos", "utilisateurs", "locations", "avis", "pannes"]:
        db[nom].drop()

    inserer(db.stations, map(doc_station, lignes(lire("stations"))))
    inserer(db.velos, map(doc_velo, lignes(lire("velos"))))
    inserer(db.utilisateurs, map(doc_avec_id("user_id"), lignes(lire("utilisateurs"))))

    def doc_location(r):
        r = doc_avec_id("location_id")(r)
        r["statut"] = "terminee"          # les trajets "en_cours" sont créés par l'API
        return r
    inserer(db.locations, map(doc_location, lignes(lire("locations"))))
    inserer(db.avis, map(doc_avec_id("avis_id"), lignes(lire("avis"))))
    # date_resolution n'existe pas pour une panne ouverte (champ absent, pas null)
    inserer(db.pannes, map(doc_avec_id("panne_id"), lignes(lire("pannes"))))

    # Index = ce qui rend les recherches et le CRUD rapides
    db.stations.create_index([("position", GEOSPHERE)])
    db.utilisateurs.create_index("email", unique=True)
    db.utilisateurs.create_index([("nom", ASCENDING), ("prenom", ASCENDING)])
    db.locations.create_index([("user_id", ASCENDING), ("debut", DESCENDING)])
    db.locations.create_index("velo_id")
    db.locations.create_index("station_depart")
    db.locations.create_index("statut")
    db.avis.create_index("station_id")
    db.avis.create_index("user_id")
    db.pannes.create_index([("statut", ASCENDING), ("gravite", ASCENDING)])
    db.pannes.create_index("velo_id")
    print("MongoDB : OK")


if __name__ == "__main__":
    charger(force=True)
