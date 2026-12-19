-- Modélisation Cassandra "requête d'abord" : UNE table par question posée.
-- Les mêmes trajets sont donc écrits dans plusieurs tables (dénormalisation assumée).

CREATE KEYSPACE IF NOT EXISTS velos
  WITH replication = {'class': 'SimpleStrategy', 'replication_factor': 1};

-- Q1 : "Les derniers relevés capteurs d'un vélo" (courbe batterie, trace GPS)
--      partition = velo_id, tri par date décroissante
CREATE TABLE IF NOT EXISTS velos.releves_par_velo (
  velo_id      int,
  horodatage   timestamp,
  latitude     double,
  longitude    double,
  batterie_pct int,
  evenement    text,
  location_id  text,
  PRIMARY KEY ((velo_id), horodatage)
) WITH CLUSTERING ORDER BY (horodatage DESC);

-- Q2 : "Historique des trajets d'un utilisateur, du plus récent au plus ancien"
CREATE TABLE IF NOT EXISTS velos.trajets_par_utilisateur (
  user_id         text,
  debut           timestamp,
  location_id     text,
  velo_id         int,
  station_depart  int,
  station_arrivee int,
  duree_sec       int,
  distance_km     double,
  cout_usd        double,
  type_velo       text,
  PRIMARY KEY ((user_id), debut, location_id)
) WITH CLUSTERING ORDER BY (debut DESC, location_id ASC);

-- Q3 : "Tous les départs d'une station pour un jour donné"
--      partition composite (station, jour) : une partition ne grossit pas à l'infini
CREATE TABLE IF NOT EXISTS velos.trajets_par_station_jour (
  station_depart  int,
  jour            date,
  debut           timestamp,
  location_id     text,
  user_id         text,
  velo_id         int,
  station_arrivee int,
  duree_sec       int,
  cout_usd        double,
  PRIMARY KEY ((station_depart, jour), debut, location_id)
);

-- Q4 : "Nombre de trajets par heure pour chaque jour" (pics 8h / 17h)
--      table de COMPTEURS : incrémentés à chaque trajet, sans lecture préalable
CREATE TABLE IF NOT EXISTS velos.trajets_par_heure (
  jour             date,
  heure            int,
  nb_trajets       counter,
  duree_totale_sec counter,
  revenu_centimes  counter,
  PRIMARY KEY ((jour), heure)
);

-- Table technique : savoir si le chargement initial a déjà été fait
CREATE TABLE IF NOT EXISTS velos.meta (
  cle    text PRIMARY KEY,
  valeur text
);

-- Q5 (jumeau prédictif) : "Combien de départs et d'arrivées à cette station, à cette heure,
--      un jour de semaine / de week-end ?" -> profil horaire appris sur l'historique,
--      et mis à jour en continu à chaque trajet (compteurs).
CREATE TABLE IF NOT EXISTS velos.profil_station_heure (
  station_id int,
  jour_type  text,
  heure      int,
  departs    counter,
  arrivees   counter,
  PRIMARY KEY ((station_id), jour_type, heure)
);
