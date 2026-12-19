// Requêtes MongoDB à montrer en soutenance
// Lancer le shell :  docker exec -it velos-mongo mongosh velos

// ---------- CRUD
db.utilisateurs.insertOne({ _id: "U99999", prenom: "Bechir", nom: "Ben Hamouda", email: "bechir@exemple.tn",
  genre: "Male", type_abonnement: "abonne", programme_tarif_reduit: false, date_inscription: new Date() })
db.utilisateurs.findOne({ _id: "U99999" })
db.utilisateurs.updateOne({ _id: "U99999" }, { $set: { type_abonnement: "occasionnel" } })
db.utilisateurs.deleteOne({ _id: "U99999" })

// Schéma souple : seuls les vélos électriques ont un sous-document "batterie"
db.velos.findOne({ type: "electrique" })
db.velos.findOne({ type: "classique" })
db.velos.countDocuments({ batterie: { $exists: false } })      // 3481 vélos classiques

// Recherche sur n'importe quel champ (index secondaire) - impossible en Cassandra sans table dédiée
db.pannes.find({ statut: "ouverte", gravite: "critique" }).sort({ date_signalement: -1 }).limit(5)
db.pannes.find({ statut: "ouverte", gravite: "critique" }).explain("executionStats").queryPlanner.winningPlan

// ---------- Géographie : stations à moins de 500 m de la gare Caltrain (index 2dsphere)
db.stations.find({ position: { $near: { $geometry: { type: "Point", coordinates: [-122.395, 37.776] }, $maxDistance: 500 } } },
  { nom: 1 })

// ---------- KPI 1 : revenu par zone et par type d'abonnement ($group -> $lookup -> $group)
db.locations.aggregate([
  { $group: { _id: { station: "$station_depart", abonnement: "$type_abonnement" },
              revenu: { $sum: "$cout_usd" }, trajets: { $sum: 1 } } },
  { $lookup: { from: "stations", localField: "_id.station", foreignField: "_id", as: "st" } },
  { $unwind: "$st" },
  { $group: { _id: { zone: "$st.zone", abonnement: "$_id.abonnement" },
              revenu: { $sum: "$revenu" }, trajets: { $sum: "$trajets" } } },
  { $sort: { revenu: -1 } }
])

// ---------- KPI 2 : délai moyen de réparation par type de panne (calcul sur des dates)
db.pannes.aggregate([
  { $match: { statut: "resolue" } },
  { $project: { type_panne: 1, heures: { $divide: [{ $subtract: ["$date_resolution", "$date_signalement"] }, 3600000] } } },
  { $group: { _id: "$type_panne", delai_moyen_h: { $avg: "$heures" }, nb: { $sum: 1 } } },
  { $sort: { delai_moyen_h: -1 } }
])

// ---------- KPI 3 : top / flop des stations par note ($facet = deux résultats en une requête)
db.avis.aggregate([
  { $group: { _id: "$station_id", note: { $avg: "$note" }, nb: { $sum: 1 } } },
  { $match: { nb: { $gte: 20 } } },
  { $facet: { meilleures: [{ $sort: { note: -1 } }, { $limit: 5 }],
              pires:      [{ $sort: { note: 1 } },  { $limit: 5 }] } }
])

// ---------- KPI 4 : les notes sont-elles plus basses après une panne ? ($lookup avis -> pannes)
db.avis.aggregate([
  { $lookup: { from: "pannes", localField: "location_id", foreignField: "location_id", as: "panne" } },
  { $group: { _id: { $gt: [{ $size: "$panne" }, 0] }, note_moyenne: { $avg: "$note" }, nb: { $sum: 1 } } }
])
