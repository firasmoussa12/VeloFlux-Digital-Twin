"""Chargement Neo4j : le GRAPHE des relations (flux entre stations, usagers, pannes).

Pourquoi Neo4j ici :
- Les questions portent sur des liens à plusieurs sauts : "d'où viennent les vélos qui remplissent
  cette station ?", "quelles stations fréquentent les usagers de la station X ?", "quelles stations
  sont des carrefours du réseau ?" (PageRank), "quels quartiers d'usage existent ?" (Louvain).
- MongoDB ($graphLookup) et Cassandra (pas de jointure) sont mauvais pour ce type de parcours.

On ne charge PAS les 183 215 trajets un par un : on les AGRÈGE en relations
(:Station)-[:FLUX {nb_trajets, duree_moy_sec, distance_km}]->(:Station)  (23 648 relations).

Modèle :
  (:Station {id, nom, zone, capacite, position, arrivees, departs, solde})
  (:Utilisateur {id, type_abonnement})
  (:Velo {id, type, etat})
  (:Panne {id, type_panne, gravite, statut})
  (Station)-[:FLUX]->(Station)
  (Utilisateur)-[:FREQUENTE {nb}]->(Station)      départs d'un usager depuis une station (nb >= 2)
  (Utilisateur)-[:A_NOTE {note_moy, nb}]->(Station)
  (Velo)-[:A_EU]->(Panne)-[:SIGNALEE_A]->(Station)
  (Utilisateur)-[:A_SIGNALE]->(Panne)
"""
import config
from db import get_neo4j, neo4j_query
from load.csv_utils import lignes, lire

LOT = 5_000


def par_lots(cypher, lignes_):
    lignes_ = list(lignes_)
    for i in range(0, len(lignes_), LOT):
        neo4j_query(cypher, rows=lignes_[i:i + LOT])
    return len(lignes_)


def charger(force=config.FORCE_RELOAD):
    deja = neo4j_query("MATCH (s:Station) RETURN count(s) AS n")[0]["n"]
    if deja > 0 and not force:
        print("Neo4j déjà chargé -> ignoré")
        return
    print("Neo4j : chargement...")

    # Suppression par paquets (transactions implicites obligatoires pour IN TRANSACTIONS)
    with get_neo4j().session(database="neo4j") as s:
        s.run("MATCH (n) CALL { WITH n DETACH DELETE n } IN TRANSACTIONS OF 10000 ROWS").consume()

    for label in ["Station", "Utilisateur", "Velo", "Panne"]:
        neo4j_query(f"CREATE CONSTRAINT {label.lower()}_id IF NOT EXISTS "
                    f"FOR (n:{label}) REQUIRE n.id IS UNIQUE")

    # --- Nœuds
    n = par_lots("""UNWIND $rows AS r
        CREATE (:Station {id: r.station_id, nom: r.nom, zone: r.zone, capacite: r.capacite,
                          position: point({latitude: r.latitude, longitude: r.longitude})})""",
                 lignes(lire("stations")))
    print(f"  neo4j: {n} Station")

    n = par_lots("""UNWIND $rows AS r
        CREATE (:Utilisateur {id: r.user_id, type_abonnement: r.type_abonnement})""",
                 lignes(lire("utilisateurs")[["user_id", "type_abonnement"]]))
    print(f"  neo4j: {n} Utilisateur")

    n = par_lots("UNWIND $rows AS r CREATE (:Velo {id: r.velo_id, type: r.type, etat: r.etat})",
                 lignes(lire("velos")[["velo_id", "type", "etat"]]))
    print(f"  neo4j: {n} Velo")

    # --- FLUX : agrégation des trajets origine -> destination
    loc = lire("locations")
    flux = (loc.groupby(["station_depart", "station_arrivee"])
               .agg(nb=("location_id", "size"), duree=("duree_sec", "mean"), dist=("distance_km", "mean"))
               .reset_index())
    flux["duree"] = flux["duree"].round().astype(int)
    flux["dist"] = flux["dist"].round(3)
    n = par_lots("""UNWIND $rows AS r
        MATCH (a:Station {id: r.station_depart}), (b:Station {id: r.station_arrivee})
        CREATE (a)-[:FLUX {nb_trajets: r.nb, duree_moy_sec: r.duree, distance_km: r.dist}]->(b)""",
                 lignes(flux))
    print(f"  neo4j: {n} FLUX")

    # --- FREQUENTE : seulement les habitudes (au moins 2 départs) pour garder un graphe lisible
    freq = loc.groupby(["user_id", "station_depart"]).size().reset_index(name="nb")
    freq = freq[freq.nb >= 2]
    n = par_lots("""UNWIND $rows AS r
        MATCH (u:Utilisateur {id: r.user_id}), (s:Station {id: r.station_depart})
        CREATE (u)-[:FREQUENTE {nb: r.nb}]->(s)""", lignes(freq))
    print(f"  neo4j: {n} FREQUENTE")

    # --- A_NOTE : moyenne des notes d'un usager pour une station
    avis = lire("avis").groupby(["user_id", "station_id"]).agg(note=("note", "mean"), nb=("note", "size")).reset_index()
    avis["note"] = avis["note"].round(2)
    n = par_lots("""UNWIND $rows AS r
        MATCH (u:Utilisateur {id: r.user_id}), (s:Station {id: r.station_id})
        CREATE (u)-[:A_NOTE {note_moy: r.note, nb: r.nb}]->(s)""", lignes(avis))
    print(f"  neo4j: {n} A_NOTE")

    # --- Pannes : nœud + 3 relations
    n = par_lots("""UNWIND $rows AS r
        MATCH (v:Velo {id: r.velo_id}), (s:Station {id: r.station_id})
        CREATE (p:Panne {id: r.panne_id, type_panne: r.type_panne, gravite: r.gravite, statut: r.statut})
        CREATE (v)-[:A_EU]->(p)-[:SIGNALEE_A]->(s)
        WITH p, r MATCH (u:Utilisateur {id: r.user_id}) CREATE (u)-[:A_SIGNALE]->(p)""",
                 lignes(lire("pannes")[["panne_id", "velo_id", "station_id", "user_id",
                                         "type_panne", "gravite", "statut"]]))
    print(f"  neo4j: {n} Panne")

    # --- Solde de chaque station calculé DANS le graphe (arrivées - départs)
    neo4j_query("""MATCH (s:Station)
        OPTIONAL MATCH (s)<-[i:FLUX]-()
        WITH s, sum(i.nb_trajets) AS arrivees
        OPTIONAL MATCH (s)-[o:FLUX]->()
        WITH s, arrivees, sum(o.nb_trajets) AS departs
        SET s.arrivees = arrivees, s.departs = departs, s.solde = arrivees - departs""")
    print("Neo4j : OK")


if __name__ == "__main__":
    charger(force=True)
