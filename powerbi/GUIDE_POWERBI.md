# Tableau de bord Power BI VéloFlux

Power BI se branche sur l'API (http://localhost:8080/api/powerbi), qui lit elle-même les 4 bases.
Power BI ne se connecte pas directement à Redis, Cassandra ou Neo4j : l'API leur sert de passerelle unique.

## 1. Les 6 tables

| Table Power BI | Route API | Base(s) source |
|---|---|---|
| Stations | /api/powerbi/stations | MongoDB + Redis + Neo4j |
| TrajetsHeure | /api/powerbi/trajets-heure | Cassandra |
| Revenus | /api/powerbi/revenus | MongoDB |
| Pannes | /api/powerbi/pannes | MongoDB |
| Flux | /api/powerbi/flux | Neo4j |
| Prevision | /api/powerbi/prevision | Redis + Cassandra (jumeau prédictif) |

Ajouter `?format=csv` à une route pour télécharger le même contenu en CSV (plan B hors ligne).

## 2. Importer les données (10 min)

1. Lancer l'application : `docker compose up -d`, puis vérifier http://localhost:8080/api/powerbi
2. Power BI Desktop > Accueil > Transformer les données > Nouvelle source > **Requête vide**.
3. Éditeur avancé : coller la requête `BaseUrl` de `VeloFlux_PowerQuery.pq`, nommer la requête **BaseUrl**.
4. Répéter pour chaque table (une requête vide par table), avec le nom indiqué dans le fichier.
5. À la première connexion : accès **Anonyme** > Se connecter. Puis Fermer et appliquer.

Méthode simple sans Power Query : Obtenir des données > **Web** > coller
`http://localhost:8080/api/powerbi/stations?format=csv` > OK (une fois par table).

## 3. Relations (vue Modèle)

| De | Vers | Cardinalité |
|---|---|---|
| Revenus[station_id] | Stations[station_id] | plusieurs-à-un |
| Pannes[station_id] | Stations[station_id] | plusieurs-à-un |
| Prevision[station_id] | Stations[station_id] | plusieurs-à-un |
| Flux[depart_id] | Stations[station_id] | plusieurs-à-un (active) |

## 4. Mesures DAX (Modélisation > Nouvelle mesure)

```
Trajets = SUM ( Revenus[trajets] )
Revenu total = SUM ( Revenus[revenu_usd] )
Revenu par trajet = DIVIDE ( [Revenu total], [Trajets] )
Durée moyenne (min) = DIVIDE ( SUM ( Revenus[duree_totale_min] ), [Trajets] )
Part électrique = DIVIDE ( CALCULATE ( [Trajets], Revenus[type_velo] = "electrique" ), [Trajets] )
Taux de remplissage réseau = DIVIDE ( SUM ( Stations[velos_dispo] ), SUM ( Stations[capacite] ) )
Stations vides = COUNTROWS ( FILTER ( Stations, Stations[velos_dispo] = 0 ) )
Stations pleines = COUNTROWS ( FILTER ( Stations, Stations[places_libres] = 0 ) )
Pannes ouvertes = CALCULATE ( COUNTROWS ( Pannes ), Pannes[statut] = "ouverte" )
Délai moyen réparation (h) = AVERAGE ( Pannes[delai_h] )
Trajets moyens par heure = AVERAGEX ( VALUES ( TrajetsHeure[jour] ), CALCULATE ( SUM ( TrajetsHeure[nb_trajets] ) ) )
Stations à risque (prévision) = CALCULATE ( DISTINCTCOUNT ( Prevision[station_id] ), Prevision[risque] <> "ok" )
```

## 5. Les 4 pages du rapport

| Page | Visuels |
|---|---|
| 1. Synthèse | cartes : Trajets, Revenu total, Revenu par trajet, Part électrique, Pannes ouvertes ; courbe Revenu total par Revenus[jour] ; histogramme empilé Revenu total par Stations[zone] et Revenus[abonnement] |
| 2. Usage horaire (Cassandra) | courbe Trajets moyens par heure, axe TrajetsHeure[heure], légende TrajetsHeure[type_jour] ; segment TrajetsHeure[jour] |
| 3. Réseau (Neo4j + Redis) | carte (Map ou Azure Maps) Stations[latitude]/[longitude], taille = Stations[departs], couleur = Stations[solde] ; tableau Flux trié par nb_trajets ; barres Stations[solde] (top 15) |
| 4. Qualité et prévision | matrice Pannes : type_panne x gravite ; barres Délai moyen réparation par type ; courbe Prevision[stock_prevu] par Prevision[pas] avec segment Stations[nom] ; carte KPI Stations à risque |

## 6. Actualiser

Accueil > **Actualiser** relit l'API : les chiffres Redis (disponibilité) et la prévision changent à chaque fois,
puisque le simulateur fait bouger le réseau.
