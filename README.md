# VéloFlux : gestion des vélos en libre-service avec 4 SGBD NoSQL

Projet « Gestion et exploration des données ». Application de vélos en libre-service (stations, vélos classiques et électriques, utilisateurs, trajets, pannes, avis, capteurs) qui répartit ses données entre **MongoDB, Cassandra, Redis et Neo4j** selon le type de question posée. Elle comprend une API Python (FastAPI) et un tableau de bord web.

---

## 1. Démarrage rapide

Prérequis : **Docker Desktop** (8 Go de RAM conseillés) et une connexion Internet au premier lancement, pour télécharger les images et le plugin GDS de Neo4j.

```bash
cd velos-nosql
docker compose up -d --build        # démarre les 4 bases + l'application + le simulateur
docker compose logs -f app          # suivre le chargement (2 à 5 min la 1re fois)
```

Quand les logs affichent `Uvicorn running on http://0.0.0.0:8000` (port interne ; sur le PC c'est **8080**) :

| Adresse | Contenu |
|---|---|
| http://localhost:8080 | Tableau de bord (front-end) |
| http://localhost:8080/docs | Documentation interactive de l'API (Swagger), pour tester chaque route |
| http://localhost:7474 | Navigateur Neo4j (utilisateur `neo4j`, mot de passe `velos12345`) |

### Commandes utiles

```bash
docker compose ps                                   # état des conteneurs (healthy ?)
docker compose stop simulateur                      # arrêter les trajets simulés
docker compose start simulateur                     # les relancer
docker compose exec app python -m load.load_all --force   # tout recharger depuis les CSV
docker compose down                                 # arrêter (les données sont conservées)
docker compose down -v                              # arrêter ET effacer les données

# Shells natifs des bases (pour la démonstration)
docker exec -it velos-mongo mongosh velos
docker exec -it velos-cassandra cqlsh
docker exec -it velos-redis redis-cli
docker exec -it velos-neo4j cypher-shell -u neo4j -p velos12345
```

### Lancer l'application Python hors Docker (pour développer)

```bash
docker compose up -d mongo cassandra redis neo4j   # seulement les bases
cd app
python -m venv .venv && .venv\Scripts\activate    # Windows   (Linux/Mac : source .venv/bin/activate)
pip install -r requirements.txt
python -m load.load_all                            # chargement des CSV
uvicorn api.main:app --reload                      # http://localhost:8000 (hors Docker)
python simulateur.py                               # (autre terminal) trajets simulés
```

Python 3.11 est conseillé. À partir de 3.12, le code bascule automatiquement sur le réacteur asyncio du driver Cassandra.

---

## 2. Démarche suivie

1. **Domaine** : un service de vélos en libre-service. On y trouve des entités classiques (utilisateurs, vélos), des données en temps réel (disponibilité des stations), de gros volumes datés (trajets, capteurs) et un vrai réseau (flux entre stations). Chacun de ces quatre aspects correspond naturellement à un type de base NoSQL.
2. **Fonctionnalités** : s'inscrire, emprunter et rendre un vélo, trouver une station proche, noter, signaler une panne. Côté administration : réparer, rééquilibrer le réseau et suivre les KPIs.
3. **Données** : dataset réel Ford GoBike (février 2019), nettoyé et enrichi en Python (voir `data/LISEZMOI_donnees.md`). Les identifiants `user_id`, `velo_id`, `station_id` et `location_id` sont **identiques dans les 4 bases**.
4. **Choix des SGBD** : on part de la *question* posée et non de la donnée (section 3).
5. **Modélisation** : une structure adaptée à chaque base (section 4).
6. **Chargement** : scripts `app/load/*.py`, idempotents (ils ne rechargent pas si c'est déjà fait).
7. **Fonctionnalités** : CRUD dans MongoDB. Les opérations métier (emprunt, retour, panne) écrivent dans plusieurs bases à la fois (`api/routes_flux.py`).
8. **Analyse et dashboards** : requêtes complexes par base (`api/routes_*.py` et dossier `requetes/`), restituées dans le front.

---

## 3. Pourquoi ces 4 bases

| Base | Question à laquelle elle répond | Pourquoi elle et pas une autre |
|---|---|---|
| **MongoDB** | « Donne-moi / modifie la fiche de X » et « calcule un KPI métier » | Requêtes sur **n'importe quel champ** (index secondaires), `$group`/`$lookup`/`$facet` pour les KPIs, modification facile d'un document (panne ouverte → résolue), index géographique `2dsphere`, sous-documents. Cassandra ne sait filtrer que sur sa clé et n'a ni jointure ni GROUP BY libre. |
| **Cassandra** | « Donne-moi l'historique daté de X » sur un très gros volume | Données en **ajout seul** (trajets, relevés capteurs) lues **par clé dans l'ordre du temps** : clé de partition + clustering trié. Écritures massives, montée en charge horizontale sans maître, compteurs natifs. MongoDB devient coûteux à des milliards de lignes ; Redis garderait tout en RAM. |
| **Redis** | « Quel est l'état **actuel**, à la milliseconde ? » | La disponibilité change à **chaque** emprunt : `HINCRBY` en mémoire en O(1). `SPOP` atomique (deux usagers ne peuvent pas prendre le même vélo), TTL pour les trajets en cours, `GEOSEARCH`, Sorted Sets pour les classements, Pub/Sub pour les alertes. Neo4j et MongoDB écrivent sur disque, avec transactions : trop lents pour des compteurs modifiés des milliers de fois par minute. |
| **Neo4j** | « Comment les stations sont-elles **reliées** ? » | Parcours à plusieurs sauts (usagers communs à deux stations, plus court chemin), algorithmes de graphe (PageRank, Louvain), rééquilibrage par distance. `$graphLookup` de MongoDB devient très coûteux dès 2 ou 3 sauts ; Cassandra et Redis ne savent pas parcourir un graphe. |

**Remarque sur les valeurs absentes.** Les valeurs vides (`batterie_pct` des vélos classiques, `date_resolution` des pannes ouvertes) ne justifient **pas** MongoDB face à Cassandra : Cassandra gère très bien les colonnes absentes. Dans les deux bases, on **n'écrit simplement pas** le champ. Dans Cassandra, écrire `NULL` créerait un *tombstone* (marqueur de suppression qui ralentit les lectures) : le chargeur utilise donc `UNSET_VALUE`.

---

## 4. Quelles colonnes dans quelle base

### MongoDB : base de référence (`velos`)

| Collection | Champs (issus de quel CSV) | Remarques |
|---|---|---|
| `stations` | `_id`=station_id, nom, zone, capacite, `position` (GeoJSON depuis latitude/longitude) | index `2dsphere` |
| `velos` | `_id`=velo_id, type, etat, station_actuelle, dernier_trajet, nb_trajets, **`batterie.pct` (électriques seulement)** | sous-document absent pour les classiques |
| `utilisateurs` | `_id`=user_id, prenom, nom, email, genre, annee_naissance (si connue), type_abonnement, programme_tarif_reduit, date_inscription | index unique sur email |
| `locations` | `_id`=location_id, toutes les colonnes de locations.csv + `statut` (en_cours / terminee) | 183 215 documents |
| `avis` | `_id`=avis_id, user_id, station_id, location_id, velo_id, note, commentaire, date_avis | |
| `pannes` | `_id`=panne_id, velo_id, user_id, location_id, station_id, date_signalement, type_panne, gravite, statut, date_resolution (si résolue) | index (statut, gravite) |

### Cassandra : historique (`keyspace velos`), une table par requête

| Table | Clé primaire | Colonnes | Requête servie |
|---|---|---|---|
| `releves_par_velo` | `((velo_id), horodatage DESC)` | latitude, longitude, batterie_pct, evenement, location_id | courbe de batterie / trace GPS d'un vélo |
| `trajets_par_utilisateur` | `((user_id), debut DESC, location_id)` | velo_id, station_depart, station_arrivee, duree_sec, distance_km, cout_usd, type_velo | historique d'un usager |
| `trajets_par_station_jour` | `((station_depart, jour), debut, location_id)` | user_id, velo_id, station_arrivee, duree_sec, cout_usd | départs d'une station un jour donné |
| `trajets_par_heure` | `((jour), heure)` | **counters** : nb_trajets, duree_totale_sec, revenu_centimes | profil horaire semaine / week-end |

Les mêmes trajets sont écrits dans deux tables : c'est la **dénormalisation assumée** de Cassandra. Les colonnes non utilisées ici (genre, e-mail, commentaire…) restent dans MongoDB.

### Redis : état actuel (aucun historique)

| Clé | Type | Contenu (dérivé de) |
|---|---|---|
| `station:{id}` | Hash | nom, zone, capacite, lat, lon, **velos_dispo, places_libres** (stations + velos) |
| `station:{id}:velos` | Set | vélos en service présents (velos.station_actuelle) |
| `velo:{id}` | Hash | type, etat, station, batterie (velos) |
| `stations:geo` | GEO | latitude/longitude des stations |
| `classement:departs` / `:arrivees` / `:utilisateurs` | Sorted Set | comptes issus de locations |
| `trajet_en_cours:{user_id}` | String JSON + **TTL 3 h** | créé à l'emprunt, supprimé au retour |
| `seq:location`, `seq:panne` | String (INCR) | générateurs d'identifiants |
| `compteur:*`, `evenements` | String / List | KPIs en direct, fil des 100 derniers événements |
| `alertes` | canal Pub/Sub | pannes critiques |

### Neo4j : graphe

```
(:Station {id, nom, zone, capacite, position, arrivees, departs, solde})
(:Utilisateur {id, type_abonnement})   (:Velo {id, type, etat})   (:Panne {id, type_panne, gravite, statut})

(Station)-[:FLUX {nb_trajets, duree_moy_sec, distance_km}]->(Station)   23 648 relations (agrégat des 183 215 trajets)
(Utilisateur)-[:FREQUENTE {nb}]->(Station)                              départs répétés (nb >= 2)
(Utilisateur)-[:A_NOTE {note_moy, nb}]->(Station)
(Velo)-[:A_EU]->(Panne)-[:SIGNALEE_A]->(Station)    (Utilisateur)-[:A_SIGNALE]->(Panne)
```

On ne met dans Neo4j que ce qui sert aux relations : pas d'e-mail, pas de commentaire, pas de relevé capteur.

---

## 5. Qui écrit quoi, et quand ?

| Événement | MongoDB | Cassandra | Redis | Neo4j |
|---|---|---|---|---|
| Emprunt | location `en_cours` | relevé `debut_trajet` | `SPOP` vélo, dispo −1, `trajet_en_cours` (TTL) | — |
| Retour | location `terminee` + coût, vélo mis à jour | relevé `fin_trajet`, 2 historiques, compteurs | `SADD` vélo, dispo +1, classements, revenu | `FLUX.nb_trajets +1`, soldes |
| Panne majeure / critique | panne créée, vélo `en_maintenance` | — | vélo retiré de la station, alerte Pub/Sub | nœud Panne + relations |
| Panne résolue | statut `resolue`, vélo `en_service` | — | vélo remis en station | statut mis à jour |
| CRUD utilisateur | oui | — | — | — |

MongoDB et Redis sont **obligatoires** : l'opération échoue s'ils sont indisponibles. Cassandra et Neo4j sont mis à jour **au mieux** : en cas d'erreur, l'API renvoie un `avertissement` (cohérence à terme).

---

## 6. Dashboards et KPIs

| Onglet | Base | Indicateurs |
|---|---|---|
| Vue d'ensemble | MongoDB + Redis | tuiles de KPIs, carte de disponibilité en direct, stations proches du clic |
| Temps réel | Redis | trajets en cours, revenu en direct, fil d'événements (rafraîchi toutes les 3 s), top stations, stations vides/pleines, emprunter/rendre |
| Gestion & KPIs | MongoDB | revenus par zone et abonnement, revenus par jour, pannes par type et gravité, délai de réparation, top/flop des notes, classique vs électrique, **CRUD utilisateurs et pannes** |
| Historique | Cassandra | trajets par heure semaine vs week-end, trajets par jour, historique d'un usager, batterie d'un vélo, départs d'une station un jour donné |
| Réseau & flux | Neo4j | carte des flux, stations déséquilibrées, plan de rééquilibrage, recommandations, PageRank, Louvain, vélos à risque |

---

## 7. Structure du projet

```
velos-nosql/
├── docker-compose.yml          4 SGBD + app + simulateur
├── data/                       CSV nettoyés + dictionnaire des données
├── requetes/                   requêtes natives à montrer en soutenance
│   ├── mongodb.js  cassandra.cql  redis.txt  neo4j.cypher
├── powerbi/                    VeloFlux_PowerQuery.pq, GUIDE_POWERBI.md
└── app/
    ├── Dockerfile  requirements.txt  start.sh
    ├── config.py               paramètres de connexion
    ├── db.py                   connexions aux 4 bases
    ├── simulateur.py           emprunts / retours / pannes en continu
    ├── load/                   chargement CSV -> bases
    │   ├── csv_utils.py  load_mongo.py  load_cassandra.py  schema_cassandra.cql
    │   ├── load_redis.py  load_neo4j.py  load_all.py
    ├── api/                    FastAPI
    │   ├── main.py  outils.py
    │   ├── routes_mongo.py  routes_cassandra.py  routes_redis.py  routes_neo4j.py
    │   ├── routes_flux.py      opérations multi-bases
    │   ├── routes_jumeau.py    jumeau numérique prédictif (4 bases)
    │   ├── routes_powerbi.py   exports Power BI
    │   └── routes_benchmark.py banc d'essai des SGBD
    └── static/                 front-end : index.html, app.js, style.css
```

---

## 8. Scénario de démonstration (10 min)

1. `docker compose ps` : les 5 services sont *healthy* ; la pastille verte de chaque base est visible en haut du tableau de bord.
2. **Vue d'ensemble** : cliquer sur la carte près de la gare Caltrain pour obtenir les stations proches (Redis `GEOSEARCH`).
3. **Temps réel** : emprunter avec `U00042` à la station 58, puis rendre à une station qui a des places. Le fil d'événements bouge. Montrer dans `redis-cli` : `HGETALL station:58`, `TTL trajet_en_cours:U00042`.
4. **Gestion** : créer, modifier et supprimer un utilisateur ; déclarer une panne critique (le vélo disparaît de sa station dans Redis), puis la résoudre.
5. **Historique** : pics à 8h et 17h en semaine, courbe plate le week-end (compteurs Cassandra). Dans `cqlsh`, montrer qu'une requête hors clé est refusée.
6. **Réseau** : la station 67 se remplit (+1 313) et la 243 se vide (−646). Plan de rééquilibrage, PageRank. Dans le navigateur Neo4j, visualiser les flux vers la station 67.

---

## 9. Limites (à dire à l'oral)

- Les vélos électriques, les relevés capteurs, la disponibilité en temps réel et les coûts sont **simulés** (voir `data/LISEZMOI_donnees.md`).
- Il n'y a pas de transaction entre bases : MongoDB est la source de vérité, Redis et Neo4j sont reconstructibles (`python -m load.load_all --force`).
- Cassandra tourne sur un seul nœud (`replication_factor = 1`) ; en production, on aurait 3 nœuds et un facteur de réplication de 3.
- Les relations FLUX de Neo4j sont un **agrégat** : on perd le détail de chaque trajet, qui reste dans Cassandra et MongoDB.

---

## 10. Fonctionnalité innovante : le jumeau numérique prédictif

Onglet **Jumeau prédictif** (routes `/api/jumeau/*`, fichier `app/api/routes_jumeau.py`). Une seule requête fait travailler les 4 bases pour répondre à « que va-t-il se passer dans les prochaines heures ? » :

| Étape | Base | Rôle |
|---|---|---|
| 1 | Redis | état actuel de chaque station (vélos, places) |
| 2 | Cassandra | profil horaire appris : départs/arrivées moyens par station, heure et type de jour (table `profil_station_heure`, compteurs mis à jour à chaque trajet) ; résultat mis en **cache Redis 5 min** |
| 3 | Python | simulation heure par heure : stock + arrivées − départs → heure où la station sera vide ou pleine, emprunts et retours perdus |
| 4 | Neo4j | choix des stations donneuses pour le camion : proches (`point.distance`) ET liées par la relation FLUX (on ramène les vélos là d'où ils viennent) |
| 5 | MongoDB | plan de tournée enregistré (`plans_reequilibrage`), puis exécuté : les vélos changent de station dans les 4 bases |
| 6 | Redis | stations « bonus » (Set avec TTL 30 min) : rendre son vélo là rapporte 10 points éco (Sorted Set `classement:eco` + MongoDB `points_eco`) |

## 11. Power BI

Routes `/api/powerbi/*` : 6 tables plates (JSON ou `?format=csv`) issues des 4 bases. Fichiers prêts dans `powerbi/` :
`VeloFlux_PowerQuery.pq` (requêtes à coller dans Power BI Desktop) et `GUIDE_POWERBI.md` (relations, mesures DAX, 4 pages de rapport).

## 12. Pourquoi ces SGBD : matrice, duel et banc d'essai

Onglet **Pourquoi ces SGBD** du front : une fiche par base, la matrice des 16 besoins de l'application
(★ base choisie, ● possible mais moins bonne, ✕ inadaptée, avec la raison), un duel « A contre B »
et un **banc d'essai** qui pose en direct la même question à chaque base et affiche le temps médian mesuré
(`/api/benchmark`, fichier `app/api/routes_benchmark.py` ; données du choix dans `app/static/choix.js`).
