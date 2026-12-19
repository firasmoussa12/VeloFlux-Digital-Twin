// ============================================================================
// VéloFlux - requêtes Power Query (langage M) pour Power BI Desktop
// Utilisation : Power BI Desktop > Accueil > Transformer les données >
//   Nouvelle source > Requête vide > Éditeur avancé > coller UNE requête ci-dessous
//   (une requête vide par table, renommée comme indiqué).
// L'application doit tourner : docker compose up -d  (API sur http://localhost:8080)
// ============================================================================


// ---------- Requête "BaseUrl" (paramètre) : à créer en premier ----------
"http://localhost:8080" meta [IsParameterQuery = true, Type = "Text", IsParameterQueryRequired = true]


// ---------- Requête "Stations" (MongoDB + Redis + Neo4j) ----------
let
    Source  = Json.Document(Web.Contents(BaseUrl, [RelativePath = "/api/powerbi/stations"])),
    Table   = Table.FromRecords(Source, null, MissingField.UseNull),
    Types   = Table.TransformColumnTypes(Table, {
        {"station_id", Int64.Type}, {"nom", type text}, {"zone", type text}, {"capacite", Int64.Type},
        {"latitude", type number}, {"longitude", type number}, {"velos_dispo", Int64.Type},
        {"places_libres", Int64.Type}, {"taux_remplissage", Percentage.Type}, {"arrivees", Int64.Type},
        {"departs", Int64.Type}, {"solde", Int64.Type}, {"note_moyenne", type number},
        {"nb_avis", Int64.Type}, {"pannes_ouvertes", Int64.Type}, {"station_bonus", type logical}})
in
    Types


// ---------- Requête "TrajetsHeure" (Cassandra) ----------
let
    Source  = Json.Document(Web.Contents(BaseUrl, [RelativePath = "/api/powerbi/trajets-heure"])),
    Table   = Table.FromRecords(Source, null, MissingField.UseNull),
    Types   = Table.TransformColumnTypes(Table, {
        {"jour", type date}, {"heure", Int64.Type}, {"type_jour", type text},
        {"nb_trajets", Int64.Type}, {"duree_moy_min", type number}, {"revenu_usd", Currency.Type}})
in
    Types


// ---------- Requête "Revenus" (MongoDB) ----------
let
    Source  = Json.Document(Web.Contents(BaseUrl, [RelativePath = "/api/powerbi/revenus"])),
    Table   = Table.FromRecords(Source, null, MissingField.UseNull),
    Types   = Table.TransformColumnTypes(Table, {
        {"jour", type date}, {"station_id", Int64.Type}, {"abonnement", type text}, {"type_velo", type text},
        {"trajets", Int64.Type}, {"revenu_usd", Currency.Type}, {"duree_totale_min", type number},
        {"distance_totale_km", type number}})
in
    Types


// ---------- Requête "Pannes" (MongoDB) ----------
let
    Source  = Json.Document(Web.Contents(BaseUrl, [RelativePath = "/api/powerbi/pannes"])),
    Table   = Table.FromRecords(Source, null, MissingField.UseNull),
    Types   = Table.TransformColumnTypes(Table, {
        {"panne_id", type text}, {"velo_id", Int64.Type}, {"station_id", Int64.Type},
        {"type_panne", type text}, {"gravite", type text}, {"statut", type text},
        {"date_signalement", type datetime}, {"date_resolution", type datetime}, {"delai_h", type number}})
in
    Types


// ---------- Requête "Flux" (Neo4j) ----------
let
    Source  = Json.Document(Web.Contents(BaseUrl, [RelativePath = "/api/powerbi/flux", Query = [n = "500"]])),
    Table   = Table.FromRecords(Source, null, MissingField.UseNull),
    Types   = Table.TransformColumnTypes(Table, {
        {"depart_id", Int64.Type}, {"depart", type text}, {"zone_depart", type text},
        {"arrivee_id", Int64.Type}, {"arrivee", type text}, {"zone_arrivee", type text},
        {"nb_trajets", Int64.Type}, {"duree_moy_sec", Int64.Type}, {"distance_km", type number}})
in
    Types


// ---------- Requête "Prevision" (jumeau prédictif : Redis + Cassandra) ----------
let
    Source  = Json.Document(Web.Contents(BaseUrl, [RelativePath = "/api/powerbi/prevision", Query = [horizon = "3"]])),
    Table   = Table.FromRecords(Source, null, MissingField.UseNull),
    Types   = Table.TransformColumnTypes(Table, {
        {"station_id", Int64.Type}, {"nom", type text}, {"zone", type text}, {"pas", Int64.Type},
        {"heure", type text}, {"stock_prevu", type number}, {"capacite", Int64.Type}, {"risque", type text}})
in
    Types
