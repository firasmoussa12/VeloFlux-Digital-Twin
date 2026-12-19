# Dictionnaire des données - projet vélos en libre-service

Source : Ford GoBike, trajets de février 2019 (région de San Francisco), nettoyés et enrichis par `scripts/prepare_data.py`.
Le fichier d'origine reste intact dans `data/raw/`. Les données sont reproductibles (graine aléatoire fixe = 42).

## Réel ou simulé ?

| Réel (issu du dataset) | Simulé (généré par le script) |
|---|---|
| Stations : nom, GPS | Jour et heure des trajets (le fichier d'origine n'avait gardé que minutes:secondes) |
| Vélos : identifiants | `user_id`, noms, e-mails, dates d'inscription |
| Trajets : stations, durées, minutes:secondes | Capacité des stations, zone (calculée à partir du GPS) |
| Type d'abonnement, genre, année de naissance, tarif réduit | Vélos électriques, batterie, relevés capteurs |
| | Avis, pannes, coût des trajets |

## Fichiers et identifiants communs

Clés partagées entre toutes les bases : `station_id` (entier), `velo_id` (entier), `user_id` (U00001...), `location_id` (L0000001...).

| Fichier | Lignes | Colonnes |
|---|---|---|
| `stations.csv` | 329 | station_id, nom, latitude, longitude, zone, capacite |
| `velos.csv` | 4 618 | velo_id, type (classique/electrique), etat (en_service/en_maintenance/hors_service), batterie_pct (vide si classique), station_actuelle, dernier_trajet, nb_trajets |
| `utilisateurs.csv` | 10 434 | user_id, prenom, nom, email, genre, annee_naissance (vide si inconnue), type_abonnement (abonne/occasionnel), programme_tarif_reduit, date_inscription |
| `locations.csv` | 183 215 | location_id, user_id, velo_id, station_depart, station_arrivee, debut, fin, jour (AAAA-MM-JJ), heure (0-23), jour_semaine (lundi...dimanche), duree_sec, distance_km (à vol d'oiseau entre les deux stations), cout_usd (tarif simulé), type_abonnement, type_velo, tarif_reduit, trajet_long (> 3 h), boucle (départ = arrivée) |
| `avis.csv` | 10 901 | avis_id, user_id, station_id, location_id, velo_id, note (1-5), commentaire, date_avis |
| `pannes.csv` | 1 600 | panne_id, velo_id, user_id, location_id, station_id, date_signalement, type_panne, gravite (mineure/majeure/critique), statut (ouverte/resolue), date_resolution |
| `releves.csv` | 91 664 | velo_id, horodatage, latitude, longitude, batterie_pct, evenement (debut_trajet/fin_trajet/recharge), location_id |

Format des dates : `AAAA-MM-JJ HH:MM:SS`. Booléens : `True` / `False`.

## Tarif simulé (`cout_usd`)

Abonné : 45 min incluses puis 0,15 $/min. Occasionnel : 2 $ + 0,15 $/min après 30 min. Vélo électrique : +0,10 $/min. Tarif réduit : -50 %. Plafond : 25 $ par trajet.

## Nettoyage appliqué

- 4 lignes dupliquées supprimées.
- 197 trajets sans station supprimés.
- 77 années de naissance impossibles (avant 1930) mises à "inconnu".
- Genre manquant -> `Unknown`.

## Lien entre données réelles et simulées (utile pour les KPIs)

- Les heures de pointe (8h et 17h) et le creux du week-end sont imposés à la génération.
- Les pannes sont tirées 10 fois plus souvent parmi les trajets "suspects" (moins de 3 min dans la même station, ou plus de 3 h).
- Les notes sont plus basses après une panne et dans les stations les plus déséquilibrées.
- Le solde de flux d'une station (arrivées - départs) est réel : `67 San Francisco Caltrain Station 2` se remplit (+1313), `243 Bancroft Way at College Ave` se vide (-646).

## Limites à connaître (à mentionner dans le rapport)

- Les vélos électriques n'existent pas dans les données de 2019 : ils sont simulés (25 % de la flotte).
- Un vélo ne change pas forcément de station de façon continue : la station d'arrivée d'un trajet n'est pas toujours la station de départ du suivant.
- Un vélo en panne peut être réutilisé avant sa réparation.
- La disponibilité en temps réel des stations n'est pas dans les données : elle se simule dans Redis à partir de la capacité et des flux.
- La zone ("East Bay", "San Jose", "San Francisco") est une approximation par coordonnées.
