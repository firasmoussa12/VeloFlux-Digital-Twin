-- Requêtes Cassandra à montrer en soutenance
-- Lancer le shell :  docker exec -it velos-cassandra cqlsh
USE velos;
DESCRIBE TABLES;

-- Q1 : derniers relevés d'un vélo électrique (partition velo_id, déjà triée par date DESC)
SELECT horodatage, batterie_pct, evenement FROM releves_par_velo WHERE velo_id = 5276 LIMIT 10;

-- Vélo classique : la colonne batterie_pct n'a jamais été écrite (null à l'affichage, aucun tombstone)
SELECT horodatage, batterie_pct, evenement FROM releves_par_velo WHERE velo_id = 11 LIMIT 5;

-- Q2 : historique d'un utilisateur, du plus récent au plus ancien
SELECT debut, station_depart, station_arrivee, duree_sec, cout_usd
FROM trajets_par_utilisateur WHERE user_id = 'U07394' LIMIT 10;

-- Q2 bis : ses trajets sur une période (filtre sur la colonne de clustering = autorisé)
SELECT debut, station_depart, station_arrivee FROM trajets_par_utilisateur
WHERE user_id = 'U07394' AND debut >= '2019-02-10' AND debut < '2019-02-20';

-- Q3 : départs d'une station un jour donné (il FAUT donner toute la clé de partition)
SELECT debut, user_id, station_arrivee, duree_sec FROM trajets_par_station_jour
WHERE station_depart = 58 AND jour = '2019-02-20';

-- Q4 : compteurs par heure d'un jour de semaine puis d'un dimanche (pics à 8h et 17h)
SELECT heure, nb_trajets, revenu_centimes FROM trajets_par_heure WHERE jour = '2019-02-20';
SELECT heure, nb_trajets FROM trajets_par_heure WHERE jour = '2019-02-24';

-- Agrégats autorisés À L'INTÉRIEUR d'une partition
SELECT count(*), avg(duree_sec), sum(cout_usd) FROM trajets_par_utilisateur WHERE user_id = 'U07394';

-- Mise à jour d'un compteur (sans lecture préalable : très rapide)
UPDATE trajets_par_heure SET nb_trajets = nb_trajets + 1 WHERE jour = '2019-02-20' AND heure = 8;

-- ❌ Ce que Cassandra REFUSE (à montrer pour justifier MongoDB) :
-- SELECT * FROM trajets_par_utilisateur WHERE station_depart = 58;
--   -> "Cannot execute this query ... use ALLOW FILTERING" (scan de tout le cluster)
-- SELECT station_depart, count(*) FROM trajets_par_utilisateur GROUP BY station_depart;
--   -> GROUP BY uniquement sur les colonnes de la clé primaire
