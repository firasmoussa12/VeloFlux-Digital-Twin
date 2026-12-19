// Requêtes Neo4j à montrer en soutenance
// Navigateur : http://localhost:7474   (utilisateur neo4j / mot de passe velos12345)

// ---------- Le modèle
CALL db.schema.visualization();

// ---------- Visualiser les flux autour de la gare Caltrain (station 67)
MATCH (a:Station)-[f:FLUX]->(b:Station {id: 67})
WHERE f.nb_trajets > 50
RETURN a, f, b;

// ---------- Stations les plus déséquilibrées (solde = arrivées - départs)
MATCH (s:Station)
RETURN s.nom, s.arrivees, s.departs, s.solde
ORDER BY abs(s.solde) DESC LIMIT 10;

// ---------- Recalculer le solde directement depuis les relations (sans propriété stockée)
MATCH (s:Station {id: 243})
OPTIONAL MATCH (s)<-[i:FLUX]-() WITH s, sum(i.nb_trajets) AS arrivees
OPTIONAL MATCH (s)-[o:FLUX]->() RETURN s.nom, arrivees, sum(o.nb_trajets) AS departs;

// ---------- Plan de rééquilibrage : station qui se vide -> station proche qui se remplit
MATCH (vide:Station) WHERE vide.solde < -50
MATCH (pleine:Station) WHERE pleine.solde > 50
WITH vide, pleine, point.distance(vide.position, pleine.position) AS d
WHERE d < 3000
ORDER BY d
WITH vide, collect({nom: pleine.nom, d: toInteger(d)})[0] AS source
RETURN vide.nom, vide.solde, source.nom AS aller_chercher_a, source.d AS metres
ORDER BY vide.solde;

// ---------- Recommandation à 2 sauts : "les usagers de la station 67 vont aussi à..."
MATCH (s:Station {id: 67})<-[:FREQUENTE]-(u:Utilisateur)-[:FREQUENTE]->(autre:Station)
WHERE autre <> s
RETURN autre.nom, count(DISTINCT u) AS usagers_communs
ORDER BY usagers_communs DESC LIMIT 5;

// ---------- Plus court chemin réellement emprunté entre deux stations
MATCH p = shortestPath((a:Station {id: 243})-[:FLUX*..6]->(b:Station {id: 67}))
RETURN [n IN nodes(p) | n.nom] AS etapes, length(p);

// ---------- Vélos à risque (plusieurs pannes)
MATCH (v:Velo)-[:A_EU]->(p:Panne)
WITH v, count(p) AS nb, collect(p.type_panne) AS types WHERE nb >= 2
RETURN v.id, v.type, nb, types ORDER BY nb DESC LIMIT 10;

// ---------- Utilisateurs qui ont signalé des pannes ET mis une mauvaise note à la même station
MATCH (u:Utilisateur)-[:A_SIGNALE]->(:Panne)-[:SIGNALEE_A]->(s:Station)<-[n:A_NOTE]-(u)
WHERE n.note_moy <= 2
RETURN u.id, s.nom, n.note_moy LIMIT 10;

// ---------- Graph Data Science : PageRank (stations "carrefours")
CALL gds.graph.project('flux_oriente', 'Station', {FLUX: {properties: 'nb_trajets'}});
CALL gds.pageRank.stream('flux_oriente', {relationshipWeightProperty: 'nb_trajets'})
YIELD nodeId, score
RETURN gds.util.asNode(nodeId).nom AS station, round(score, 3) AS score
ORDER BY score DESC LIMIT 10;

// ---------- Louvain : communautés d'usage comparées aux zones géographiques
CALL gds.graph.project('flux_non_oriente', 'Station', {FLUX: {orientation: 'UNDIRECTED', properties: 'nb_trajets'}});
CALL gds.louvain.stream('flux_non_oriente', {relationshipWeightProperty: 'nb_trajets'})
YIELD nodeId, communityId
WITH communityId, gds.util.asNode(nodeId).zone AS zone, count(*) AS nb
RETURN communityId, zone, nb ORDER BY communityId, nb DESC;
