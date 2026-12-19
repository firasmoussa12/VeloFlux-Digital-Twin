"""Neo4j : analyses de RELATIONS (flux, rééquilibrage, recommandations, centralité)."""
from fastapi import APIRouter

from db import neo4j_query

router = APIRouter(prefix="/api/neo4j", tags=["Neo4j"])


@router.get("/desequilibre")
def stations_desequilibrees(n: int = 15):
    """Stations qui se remplissent (solde > 0) ou se vident (solde < 0)."""
    return neo4j_query("""
        MATCH (s:Station)
        RETURN s.id AS id, s.nom AS nom, s.zone AS zone,
               s.arrivees AS arrivees, s.departs AS departs, s.solde AS solde
        ORDER BY abs(s.solde) DESC LIMIT $n""", n=n)


@router.get("/reequilibrage")
def plan_de_reequilibrage(seuil: int = 50, distance_max_m: int = 3000):
    """Pour chaque station qui se vide, la station la plus proche qui se remplit
    (où le camion de rééquilibrage doit aller chercher des vélos)."""
    return neo4j_query("""
        MATCH (vide:Station) WHERE vide.solde < -$seuil
        MATCH (pleine:Station) WHERE pleine.solde > $seuil
        WITH vide, pleine, point.distance(vide.position, pleine.position) AS d
        WHERE d < $dmax
        ORDER BY d
        WITH vide, collect({nom: pleine.nom, id: pleine.id, solde: pleine.solde, d: d})[0] AS source
        RETURN vide.id AS id, vide.nom AS station_qui_se_vide, vide.solde AS solde,
               source.id AS source_id, source.nom AS prendre_les_velos_a,
               source.solde AS solde_source, toInteger(source.d) AS distance_m
        ORDER BY solde ASC LIMIT 15""", seuil=seuil, dmax=distance_max_m)


@router.get("/flux")
def principaux_flux(n: int = 80):
    """Les n trajets origine -> destination les plus fréquents (lignes sur la carte)."""
    return neo4j_query("""
        MATCH (a:Station)-[f:FLUX]->(b:Station) WHERE a <> b
        RETURN a.id AS depart_id, a.nom AS depart, a.position.latitude AS lat1, a.position.longitude AS lon1,
               b.id AS arrivee_id, b.nom AS arrivee, b.position.latitude AS lat2, b.position.longitude AS lon2,
               f.nb_trajets AS nb, f.duree_moy_sec AS duree_moy_sec
        ORDER BY f.nb_trajets DESC LIMIT $n""", n=n)


@router.get("/stations/{station_id}/recommandations")
def recommandations(station_id: int):
    """1) destinations les plus fréquentes depuis cette station (1 saut)
       2) 'les usagers de cette station fréquentent aussi...' (2 sauts : Station <- Utilisateur -> Station)"""
    destinations = neo4j_query("""
        MATCH (s:Station {id: $id})-[f:FLUX]->(d:Station) WHERE d <> s
        RETURN d.id AS id, d.nom AS nom, f.nb_trajets AS nb, round(f.duree_moy_sec / 60.0, 1) AS duree_moy_min
        ORDER BY nb DESC LIMIT 5""", id=station_id)
    aussi = neo4j_query("""
        MATCH (s:Station {id: $id})<-[:FREQUENTE]-(u:Utilisateur)-[:FREQUENTE]->(autre:Station)
        WHERE autre <> s
        RETURN autre.id AS id, autre.nom AS nom, count(DISTINCT u) AS usagers_communs
        ORDER BY usagers_communs DESC LIMIT 5""", id=station_id)
    return {"destinations_frequentes": destinations, "usagers_frequentent_aussi": aussi}


@router.get("/chemin")
def chemin_entre_stations(depart: int, arrivee: int):
    """Plus court chemin dans le graphe des flux réellement empruntés (en nombre de trajets)."""
    res = neo4j_query("""
        MATCH (a:Station {id: $a}), (b:Station {id: $b})
        MATCH p = shortestPath((a)-[:FLUX*..6]->(b))
        RETURN [n IN nodes(p) | n.nom] AS stations, length(p) AS nb_etapes""", a=depart, b=arrivee)
    return res[0] if res else {"stations": [], "nb_etapes": None}


def _projection_gds(nom, orientation):
    neo4j_query("""
        CALL gds.graph.exists($nom) YIELD exists AS existe
        WITH existe WHERE NOT existe
        CALL gds.graph.project($nom, 'Station',
             {FLUX: {orientation: $orientation, properties: 'nb_trajets'}})
        YIELD graphName RETURN graphName""", nom=nom, orientation=orientation)


@router.get("/hubs")
def stations_hubs(n: int = 10):
    """PageRank pondéré par le nombre de trajets (plugin GDS). Repli : degré pondéré."""
    try:
        _projection_gds("flux_oriente", "NATURAL")
        return {"methode": "PageRank (GDS)", "resultats": neo4j_query("""
            CALL gds.pageRank.stream('flux_oriente', {relationshipWeightProperty: 'nb_trajets'})
            YIELD nodeId, score
            WITH gds.util.asNode(nodeId) AS s, score
            RETURN s.id AS id, s.nom AS nom, s.zone AS zone, round(score, 3) AS score
            ORDER BY score DESC LIMIT $n""", n=n)}
    except Exception:  # noqa: BLE001  plugin GDS absent
        return {"methode": "degré pondéré (GDS indisponible)", "resultats": neo4j_query("""
            MATCH (s:Station)
            RETURN s.id AS id, s.nom AS nom, s.zone AS zone, s.arrivees + s.departs AS score
            ORDER BY score DESC LIMIT $n""", n=n)}


@router.get("/communautes")
def communautes():
    """Louvain : regroupe les stations qui échangent beaucoup de trajets entre elles.
    On compare ces 'quartiers d'usage' à la zone géographique approximative."""
    try:
        _projection_gds("flux_non_oriente", "UNDIRECTED")
        return neo4j_query("""
            CALL gds.louvain.stream('flux_non_oriente', {relationshipWeightProperty: 'nb_trajets'})
            YIELD nodeId, communityId
            WITH communityId, gds.util.asNode(nodeId) AS s
            WITH communityId, s.zone AS zone, count(*) AS nb, collect(s.nom)[0..3] AS exemples
            WITH communityId, collect({zone: zone, nb: nb}) AS zones, sum(nb) AS nb_stations,
                 collect(exemples)[0] AS exemples
            WHERE nb_stations >= 5
            RETURN communityId AS communaute, nb_stations, zones, exemples
            ORDER BY nb_stations DESC""")
    except Exception as e:  # noqa: BLE001
        return {"erreur": f"GDS indisponible : {e.__class__.__name__}"}


@router.get("/velos-a-risque")
def velos_a_risque(n: int = 15):
    """Vélos avec plusieurs pannes et les stations où elles ont été signalées."""
    return neo4j_query("""
        MATCH (v:Velo)-[:A_EU]->(p:Panne)-[:SIGNALEE_A]->(s:Station)
        WITH v, count(p) AS nb_pannes, collect(DISTINCT p.type_panne) AS types,
             collect(DISTINCT s.nom)[0..3] AS stations
        WHERE nb_pannes >= 2
        RETURN v.id AS velo_id, v.type AS type, nb_pannes, types, stations
        ORDER BY nb_pannes DESC LIMIT $n""", n=n)


@router.get("/stations-pannes")
def stations_ou_les_pannes_se_concentrent(n: int = 10):
    return neo4j_query("""
        MATCH (p:Panne)-[:SIGNALEE_A]->(s:Station)
        RETURN s.id AS id, s.nom AS nom, count(p) AS nb_pannes,
               sum(CASE p.gravite WHEN 'critique' THEN 1 ELSE 0 END) AS critiques
        ORDER BY nb_pannes DESC LIMIT $n""", n=n)
