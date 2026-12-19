// Le choix exact de chaque SGBD : pour chaque besoin de l'application, la base choisie (C),
// celles qui pourraient le faire moins bien (P) et celles qui ne conviennent pas (X), avec la raison.
// L'onglet « Pourquoi ces SGBD » (fiches, matrice, duel A contre B) est construit à partir de ces données.

const SGBD = {
  redis: {
    nom: "Redis", type: "Clé-valeur en mémoire", couleur: "var(--redis)",
    role: "L'état ACTUEL du réseau, modifié à chaque emprunt et lu en moins d'une milliseconde.",
    donnees: "station:{id} (Hash), station:{id}:velos (Set), velo:{id} (Hash), stations:geo (GEO), classements (Sorted Set), trajet_en_cours (TTL), cache, stations bonus, fil d'événements (List)",
    forces: ["Tout en mémoire : lecture et écriture en O(1), < 1 ms", "Opérations atomiques : SPOP, INCR, HINCRBY", "TTL : une clé disparaît seule", "Structures prêtes : Sorted Set, GEO, Pub/Sub"],
  },
  mongodb: {
    nom: "MongoDB", type: "Documents (JSON)", couleur: "var(--mongo)",
    role: "La base de RÉFÉRENCE : fiches complètes, CRUD, recherches libres et indicateurs métier.",
    donnees: "stations, velos, utilisateurs, locations, avis, pannes, plans_reequilibrage",
    forces: ["Recherche sur n'importe quel champ (index secondaires)", "Agrégations : $group, $lookup, $facet", "Documents imbriqués (batterie, étapes d'un plan)", "Index géographique 2dsphere"],
  },
  cassandra: {
    nom: "Cassandra", type: "Colonnes larges, distribuée", couleur: "var(--cassandra)",
    role: "L'HISTORIQUE massif et daté : écrit une fois, relu par clé dans l'ordre du temps.",
    donnees: "releves_par_velo, trajets_par_utilisateur, trajets_par_station_jour, trajets_par_heure, profil_station_heure",
    forces: ["Écritures massives, réparties sur plusieurs nœuds", "Lecture d'une partition déjà triée par date", "Compteurs natifs (counter)", "Pas de point unique de panne"],
  },
  neo4j: {
    nom: "Neo4j", type: "Graphe", couleur: "var(--neo4j)",
    role: "Les RELATIONS : flux entre stations, parcours à plusieurs sauts, algorithmes de graphe.",
    donnees: "(:Station)-[:FLUX]->(:Station), (:Utilisateur)-[:FREQUENTE|A_NOTE]->(:Station), (:Velo)-[:A_EU]->(:Panne), [:REEQUILIBRAGE]",
    forces: ["Parcours de relations sans jointure", "Motifs à plusieurs sauts en une requête Cypher", "Algorithmes GDS : PageRank, Louvain", "point.distance pour la géographie"],
  },
};

// C = choisie · P = possible mais moins bonne · X = inadaptée
const BESOINS = [
  { besoin: "Vélos disponibles dans une station, en direct", groupe: "Temps réel", choix: "redis",
    raisons: {
      redis: ["C", "HGET en mémoire, < 1 ms ; HINCRBY à chaque emprunt ou retour."],
      mongodb: ["P", "Un compte sur disque à chaque lecture ; des milliers d'écritures par minute chargent la base de référence."],
      cassandra: ["X", "Un counter ne dit pas QUEL vélo est présent, et lire juste après écrire n'est pas son point fort."],
      neo4j: ["X", "Il faudrait recréer une relation Vélo→Station à chaque emprunt : transaction sur disque, trop lente pour du temps réel."] } },
  { besoin: "Deux usagers ne prennent jamais le même vélo", groupe: "Temps réel", choix: "redis",
    raisons: {
      redis: ["C", "SPOP retire un vélo de l'ensemble de façon atomique : un seul gagnant, sans verrou."],
      mongodb: ["P", "findOneAndUpdate est atomique, mais sur disque et plus lent sous forte concurrence."],
      cassandra: ["X", "Il faudrait des transactions légères (LWT, Paxos) : 4 allers-retours, très coûteux."],
      neo4j: ["P", "Possible avec une transaction et un verrou sur le nœud, mais lourd pour une opération aussi fréquente."] } },
  { besoin: "Trajet en cours qui expire seul après 3 h", groupe: "Temps réel", choix: "redis",
    raisons: {
      redis: ["C", "SET ... EX 10800 : la clé disparaît exactement à l'échéance."],
      mongodb: ["P", "Index TTL possible, mais la purge ne passe que toutes les 60 s environ."],
      cassandra: ["P", "TTL par ligne possible, mais chaque expiration laisse un tombstone."],
      neo4j: ["X", "Aucune expiration native : il faudrait un traitement planifié."] } },
  { besoin: "Classements (top stations, usagers, points éco)", groupe: "Temps réel", choix: "redis",
    raisons: {
      redis: ["C", "Sorted Set : ZINCRBY met à jour, ZREVRANGE lit le top déjà trié."],
      mongodb: ["P", "Il faut retrier ($sort) à chaque lecture ou maintenir un compteur par document."],
      cassandra: ["X", "On ne peut pas trier sur une valeur qui change (le tri est figé dans la clé à l'écriture)."],
      neo4j: ["X", "Tri complet des nœuds à chaque lecture : pas fait pour un classement vivant."] } },
  { besoin: "Stations proches d'un point, avec leur disponibilité", groupe: "Temps réel", choix: "redis",
    raisons: {
      redis: ["C", "GEOSEARCH en mémoire, puis la disponibilité est à côté, dans le même serveur."],
      mongodb: ["P", "$near sur l'index 2dsphere fonctionne, mais la disponibilité en direct est dans Redis."],
      cassandra: ["X", "Aucun index géographique."],
      neo4j: ["P", "point.distance fonctionne, mais sur toutes les stations sans index spatial dédié ici."] } },
  { besoin: "Cache d'un calcul coûteux (profil du jumeau)", groupe: "Temps réel", choix: "redis",
    raisons: {
      redis: ["C", "Motif cache-aside : GET, sinon calcul puis SET avec TTL de 5 min."],
      mongodb: ["P", "Possible, mais un cache sur disque perd l'intérêt du cache."],
      cassandra: ["X", "Un cache est réécrit sans cesse : tombstones et compaction."],
      neo4j: ["X", "Pas fait pour stocker des résultats temporaires."] } },
  { besoin: "Relevés capteurs d'un vélo (série temporelle)", groupe: "Historique", choix: "cassandra",
    raisons: {
      cassandra: ["C", "Partition = vélo, clustering = date DESC : lecture directe des derniers relevés ; écritures massives réparties."],
      mongodb: ["P", "Collections time series possibles, mais un serveur principal unique encaisse toutes les écritures."],
      redis: ["X", "Tout en RAM : des milliards de relevés en production coûteraient trop cher."],
      neo4j: ["X", "Un relevé n'est relié à rien qu'on parcourt : le graphe n'apporte rien."] } },
  { besoin: "Historique des trajets d'un usager", groupe: "Historique", choix: "cassandra",
    raisons: {
      cassandra: ["C", "Une partition par usager, déjà triée du plus récent au plus ancien."],
      mongodb: ["P", "find + sort avec index : correct ici, plus coûteux à des milliards de lignes."],
      redis: ["X", "Garder tout l'historique en mémoire n'a pas de sens."],
      neo4j: ["X", "Lecture par clé sans saut : aucun intérêt à en faire des relations."] } },
  { besoin: "Compteurs de trajets par heure, écrits à chaque trajet", groupe: "Historique", choix: "cassandra",
    raisons: {
      cassandra: ["C", "Type counter : UPDATE ... = n + 1 sans lire avant, distribué."],
      mongodb: ["P", "$inc fonctionne, mais tout passe par un serveur principal."],
      redis: ["P", "INCR est idéal pour le direct, mais garder des mois d'historique horaire en RAM n'est pas raisonnable."],
      neo4j: ["X", "Pas de compteur natif ; chaque +1 est une transaction."] } },
  { besoin: "Fiche complète d'un utilisateur, vélo ou panne (CRUD)", groupe: "Gestion", choix: "mongodb",
    raisons: {
      mongodb: ["C", "insert / find / update ($set) / delete sur un document ; champs optionnels sans NULL."],
      cassandra: ["X", "On ne modifie pas une colonne de la clé (statut d'une panne) et on ne cherche que par clé."],
      redis: ["X", "Pas de recherche par champ ; les données de référence n'ont pas à vivre en RAM."],
      neo4j: ["P", "Possible avec des propriétés, mais sans documents imbriqués et ce n'est pas son métier."] } },
  { besoin: "Recherche multi-critères (pannes ouvertes ET critiques)", groupe: "Gestion", choix: "mongodb",
    raisons: {
      mongodb: ["C", "Index composé (statut, gravité) : find({statut, gravite}) direct."],
      cassandra: ["X", "Refusé sans la clé de partition, sauf ALLOW FILTERING qui lit tout le cluster."],
      redis: ["X", "Il faudrait maintenir un Set par combinaison de critères à la main."],
      neo4j: ["P", "Possible avec des index de propriétés, mais aucun lien n'est parcouru."] } },
  { besoin: "Indicateurs métier (revenu par zone, délai de réparation)", groupe: "Gestion", choix: "mongodb",
    raisons: {
      mongodb: ["C", "Pipeline $group → $lookup → $group, calculé dans la base."],
      cassandra: ["X", "Pas de GROUP BY libre ni de jointure : une table pré-agrégée par indicateur."],
      redis: ["X", "Pas de langage d'agrégation : il faudrait tout calculer en Python."],
      neo4j: ["P", "Agrégation possible en Cypher, mais sur des données qui ne sont pas des relations."] } },
  { besoin: "Plan de tournée du camion enregistré et historisé", groupe: "Gestion", choix: "mongodb",
    raisons: {
      mongodb: ["C", "Un document contient le plan et le tableau de ses étapes ; son statut change (proposé → exécuté)."],
      cassandra: ["P", "Possible, mais la liste d'étapes et le changement de statut s'y modélisent mal."],
      redis: ["X", "Une décision doit être durable et consultable : pas en mémoire volatile."],
      neo4j: ["P", "Les étapes pourraient être des relations, mais l'historique de plans n'est pas un graphe."] } },
  { besoin: "Flux entre stations et déséquilibre (arrivées − départs)", groupe: "Réseau", choix: "neo4j",
    raisons: {
      neo4j: ["C", "Relation FLUX pondérée : le solde se lit sur les relations entrantes et sortantes du nœud."],
      mongodb: ["P", "Deux $group sur 183 215 trajets à chaque calcul."],
      cassandra: ["P", "Seulement avec une table dédiée par question."],
      redis: ["X", "Des compteurs isolés, sans les liens entre stations."] } },
  { besoin: "Recommandation à 2 sauts (les habitués de X vont aussi à…)", groupe: "Réseau", choix: "neo4j",
    raisons: {
      neo4j: ["C", "Un motif : (Station)<-[:FREQUENTE]-(Utilisateur)-[:FREQUENTE]->(Station)."],
      mongodb: ["P", "Deux agrégations enchaînées ou $graphLookup : de plus en plus coûteux à chaque saut."],
      cassandra: ["X", "Pas de jointure : une requête par habitué."],
      redis: ["X", "Croisement de Sets usager par usager dans le code."] } },
  { besoin: "Stations carrefours et communautés (PageRank, Louvain)", groupe: "Réseau", choix: "neo4j",
    raisons: {
      neo4j: ["C", "Bibliothèque GDS : gds.pageRank et gds.louvain sur le graphe des flux."],
      mongodb: ["X", "Aucun algorithme de graphe : il faudrait exporter vers Python."],
      cassandra: ["X", "Aucun algorithme de graphe."],
      redis: ["X", "Aucun algorithme de graphe."] } },
];
