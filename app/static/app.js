// VéloFlux - front-end (JavaScript sans framework + Chart.js + Leaflet)
// Chaque bloc appelle une route de l'API : /api/mongo, /api/cassandra, /api/redis, /api/neo4j, /api/flux

const COULEURS = { s1: "#257de0", s2: "#f47230", s3: "#00b894", s4: "#f2a600",
  bon: "#0f8a2e", attention: "#d98a00", critique: "#d03b3c", texte2: "#5b6474", grille: "#eef0f3" };
const FOND_CARTE = "https://{s}.basemaps.cartocdn.com/light_all/{z}/{x}/{y}{r}.png";   // fond clair et sobre (CARTO Positron)
const ATTRIBUTION = "© OpenStreetMap © CARTO";
const graphes = {};           // instances Chart.js (pour les détruire avant de redessiner)
const charge = {};            // onglets déjà chargés

Chart.defaults.font.family = "system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif";
Chart.defaults.color = COULEURS.texte2;
Chart.defaults.plugins.legend.labels.boxWidth = 10;
Chart.defaults.plugins.tooltip.mode = "index";
Chart.defaults.plugins.tooltip.intersect = false;
Chart.defaults.borderColor = COULEURS.grille;
Chart.defaults.plugins.tooltip.backgroundColor = "#111827";
Chart.defaults.plugins.tooltip.padding = 10;
Chart.defaults.plugins.tooltip.cornerRadius = 8;
Chart.defaults.animation.duration = 900;
Chart.defaults.animation.easing = "easeOutQuart";

// ------------------------------------------------------------ animations utilitaires
// compteur qui défile de l'ancienne valeur vers la nouvelle (ex : "8 003", "4 994 $", "12,2 min")
function animerValeurs(conteneur) {
  const el = typeof conteneur === "string" ? $(conteneur) : conteneur;
  if (!el) return;
  const anciens = el._anciens || [];
  const nouveaux = [];
  el.querySelectorAll(".valeur").forEach((v, i) => {
    const m = v.textContent.trim().match(/^(-?[\d\s\u202f\u00a0]+(?:,\d+)?)(.*)$/s);
    if (!m) { nouveaux.push(null); return; }
    const finBlanche = m[1].match(/[\s\u202f\u00a0]*$/)[0];   // l'espace avant « $ » ou « min » est conservé
    const texteNb = m[1].replace(/[\s\u202f\u00a0]/g, "");
    const cible = parseFloat(texteNb.replace(",", "."));
    const dec = texteNb.includes(",") ? texteNb.split(",")[1].length : 0;
    const suite = finBlanche + m[2];
    nouveaux.push(cible);
    const depart = anciens[i] ?? 0;
    if (depart === cible) return;
    if (anciens.length) v.classList.add("change");
    const t0 = performance.now(), duree = 900;
    const pas = (t) => {
      const k = Math.min(1, (t - t0) / duree), e = 1 - Math.pow(1 - k, 3);
      v.textContent = nombre(depart + (cible - depart) * e, dec) + suite;
      if (k < 1) requestAnimationFrame(pas);
    };
    requestAnimationFrame(pas);
  });
  el._anciens = nouveaux;
}

// horloge de l'en-tête et position de la barre d'onglets sous l'en-tête
setInterval(() => { $("#horloge").textContent = new Date().toLocaleTimeString("fr-FR"); }, 1000);
function placerNav() { $("nav").style.top = $("header").offsetHeight + "px"; }
window.addEventListener("resize", placerNav);
setTimeout(placerNav, 0);

// ------------------------------------------------------------ utilitaires
async function api(url, options = {}) {
  const rep = await fetch(url, { headers: { "Content-Type": "application/json" }, ...options });
  const donnees = await rep.json().catch(() => ({}));
  if (!rep.ok) throw new Error(donnees.detail || `Erreur ${rep.status}`);
  return donnees;
}
const $ = (s) => document.querySelector(s);
const nombre = (n, d = 0) => Number(n).toLocaleString("fr-FR", { maximumFractionDigits: d, minimumFractionDigits: d });
const echapper = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const dateFr = (d) => d ? new Date(d).toLocaleString("fr-FR", { dateStyle: "short", timeStyle: "short" }) : "";

function toast(message, erreur = false) {
  const t = $("#toast");
  t.textContent = message;
  t.className = "toast visible" + (erreur ? " erreur" : "");
  clearTimeout(t._minuterie);
  t._minuterie = setTimeout(() => (t.className = "toast"), 3500);
}

function remplirTable(selecteur, lignes, colonnes, vide = "Aucune donnée") {
  const tbody = $(selecteur + " tbody");
  tbody.innerHTML = lignes.length ? "" : `<tr><td colspan="${colonnes}" class="vide">${vide}</td></tr>`;
  lignes.forEach((html) => tbody.insertAdjacentHTML("beforeend", html));
}

function graphe(id, config) {
  if (graphes[id]) graphes[id].destroy();
  const axes = config.type === "line" || config.type === "bar";
  if (axes) {
    config.options = config.options || {};
    config.options.scales = config.options.scales || {};
    for (const axe of ["x", "y"]) {
      config.options.scales[axe] = { grid: { color: COULEURS.grille }, border: { display: false },
        ...(config.options.scales[axe] || {}) };
    }
  }
  config.options = { responsive: true, maintainAspectRatio: false, ...config.options };
  graphes[id] = new Chart(document.getElementById(id), config);
}

const barres = (extra = {}) => ({ borderRadius: 4, borderSkipped: "start", maxBarThickness: 28, ...extra });

// ------------------------------------------------------------ onglets
document.querySelectorAll("#onglets button").forEach((b) => b.addEventListener("click", () => {
  document.querySelectorAll("#onglets button").forEach((x) => x.classList.toggle("actif", x === b));
  document.querySelectorAll(".onglet").forEach((s) => s.classList.toggle("actif", s.id === b.dataset.onglet));
  ouvrir(b.dataset.onglet);
}));

function ouvrir(onglet) {
  if (onglet === "accueil") { chargerAccueil(); setTimeout(() => carteStations?.invalidateSize(), 50); }
  if (onglet === "redis") chargerRedis();
  if (onglet === "mongo" && !charge.mongo) { charge.mongo = true; chargerMongo(); }
  if (onglet === "cassandra" && !charge.cassandra) { charge.cassandra = true; chargerCassandra(); }
  if (onglet === "neo4j" && !charge.neo4j) { charge.neo4j = true; chargerNeo4j(); }
  if (onglet === "neo4j") setTimeout(() => carteFlux?.invalidateSize(), 50);
  if (onglet === "jumeau") { if (!charge.jumeau) { charge.jumeau = true; lancerJumeau(); } else setTimeout(() => carteJumeau?.invalidateSize(), 50); }
  if (onglet === "powerbi" && !charge.powerbi) { charge.powerbi = true; chargerPowerBI(); }
  if (onglet === "choix" && !charge.choix) { charge.choix = true; chargerChoix(); }
}

// ------------------------------------------------------------ santé des bases
async function chargerSante() {
  try {
    const s = await api("/api/sante");
    $("#sante").innerHTML = Object.entries(s).map(([nom, etat]) =>
      `<span class="${etat === "ok" ? "ok" : "ko"}" title="${echapper(etat)}">${nom}</span>`).join("");
  } catch { $("#sante").innerHTML = `<span class="ko">API injoignable</span>`; }
}

// ================================================================ ACCUEIL
let carteStations, coucheStations, marqueurClic;

function couleurStation(s) {
  if (+s.velos_dispo === 0) return COULEURS.critique;
  if (+s.places_libres === 0) return COULEURS.s1;
  if (+s.velos_dispo < 3) return COULEURS.attention;
  return COULEURS.bon;
}

async function chargerAccueil() {
  try {
    const [k, live] = await Promise.all([api("/api/mongo/kpi/resume"), api("/api/redis/live")]);
    const tuiles = [
      [nombre(k.trajets), "trajets enregistrés", "MongoDB"],
      [nombre(k.revenu_usd) + " $", "revenu total", "MongoDB"],
      [nombre(k.utilisateurs), "utilisateurs", "MongoDB"],
      [`${nombre(k.velos)}`, `vélos dont ${nombre(k.velos_electriques)} électriques`, "MongoDB"],
      [nombre(k.duree_moy_min, 1) + " min", "durée moyenne", "MongoDB"],
      [nombre(k.note_moyenne, 2) + " / 5", "note moyenne", "MongoDB"],
      [nombre(k.pannes_ouvertes), "pannes ouvertes", "MongoDB"],
      [nombre(live.trajets_en_cours), "trajets en cours", "Redis"],
    ];
    $("#tuiles").innerHTML = tuiles.map(([v, l, s]) =>
      `<div class="tuile"><div class="valeur">${v}</div><div class="libelle">${l}</div><div class="src">${s}</div></div>`).join("");
    animerValeurs("#tuiles");
  } catch (e) { toast(e.message, true); }

  if (!carteStations) {
    carteStations = L.map("carte-stations").setView([37.78, -122.35], 11);
    L.tileLayer(FOND_CARTE, { attribution: ATTRIBUTION, maxZoom: 19 }).addTo(carteStations);
    coucheStations = L.layerGroup().addTo(carteStations);
    carteStations.on("click", (e) => chercherProches(e.latlng.lat, e.latlng.lng));
  }
  const stations = await api("/api/redis/stations");
  coucheStations.clearLayers();
  stations.forEach((s) => {
    L.circleMarker([+s.lat, +s.lon], { radius: 6, color: +s.velos_dispo === 0 ? couleurStation(s) : "#fff", weight: 2, fillColor: couleurStation(s), fillOpacity: 1,
      className: +s.velos_dispo === 0 ? "pulse-critique" : "" })
      .bindTooltip(`<b>${echapper(s.nom)}</b><br>${s.velos_dispo} vélos · ${s.places_libres} places libres<br>station ${s.id}`)
      .addTo(coucheStations);
  });
}

async function chercherProches(lat, lon) {
  if (marqueurClic) marqueurClic.remove();
  marqueurClic = L.circle([lat, lon], { radius: 800, color: "#1f4fd8", weight: 1.5, fillOpacity: 0.06, dashArray: "6 6" }).addTo(carteStations);
  const proches = await api(`/api/redis/proches?lat=${lat}&lon=${lon}&rayon_m=800`);
  remplirTable("#table-proches", proches.map((s) =>
    `<tr><td>${echapper(s.nom)}</td><td>${s.distance_m} m</td><td>${s.velos_dispo}</td><td>${s.places_libres}</td></tr>`),
    4, "Aucune station à moins de 800 m");
}

// ================================================================ REDIS (temps réel)
let minuterieRedis;

async function chargerRedis() {
  await rafraichirLive();
  clearInterval(minuterieRedis);
  minuterieRedis = setInterval(() => { if ($("#redis").classList.contains("actif")) rafraichirLive(); }, 3000);
}

async function rafraichirLive() {
  try {
    const [live, cl, al] = await Promise.all([api("/api/redis/live"), api("/api/redis/classements"),
      api("/api/redis/alertes-stations")]);
    $("#tuiles-live").innerHTML = [
      [live.trajets_en_cours, "trajets en cours", "GET compteur"],
      [live.trajets_termines_live, "trajets terminés depuis le lancement", "INCR"],
      [nombre(live.revenu_live_usd, 2) + " $", "revenu en direct", "INCRBYFLOAT"],
      [al.vides.length, "stations vides", "HGETALL × 329"],
      [al.pleines.length, "stations pleines", "HGETALL × 329"],
    ].map(([v, l, s]) => `<div class="tuile"><div class="valeur">${v}</div><div class="libelle">${l}</div><div class="src">Redis · ${s}</div></div>`).join("");
    animerValeurs("#tuiles-live");

    const cle = (e) => e.heure + e.texte;
    const dejaVus = $("#fil")._vus || new Set();
    $("#fil").innerHTML = live.evenements.map((e) =>
      `<li class="${dejaVus.size && !dejaVus.has(cle(e)) ? "nouveau" : ""}"><span class="h">${e.heure}</span><span class="type ${echapper(e.type)}">${echapper(e.type)}</span>${echapper(e.texte)}</li>`).join("")
      || `<li class="aide">Aucun événement. Lancez le simulateur ou empruntez un vélo.</li>`;
    $("#fil")._vus = new Set(live.evenements.map(cle));

    const top = cl.stations_departs;
    graphe("g-top-stations", { type: "bar",
      data: { labels: top.map((s) => s.nom.slice(0, 32)), datasets: [{ label: "Départs", data: top.map((s) => s.nb),
        backgroundColor: COULEURS.s1, ...barres() }] },
      options: { indexAxis: "y", animation: false, plugins: { legend: { display: false } } } });

    const ligne = (s) => `<li>${echapper(s.nom)} <span class="aide">(${s.id})</span></li>`;
    $("#liste-vides").innerHTML = al.vides.slice(0, 8).map(ligne).join("") || "<li>Aucune</li>";
    $("#liste-pleines").innerHTML = al.pleines.slice(0, 8).map(ligne).join("") || "<li>Aucune</li>";
    $("#top-users").innerHTML = cl.utilisateurs.slice(0, 5).map((u) => `<li>${u.user_id} · <b>${u.nb}</b> trajets</li>`).join("");
  } catch (e) { toast(e.message, true); }
}

document.querySelectorAll("#form-emprunt [data-action]").forEach((b) => b.addEventListener("click", async () => {
  const f = new FormData($("#form-emprunt"));
  const corps = { user_id: f.get("user_id").trim(), station_id: +f.get("station_id") };
  if (b.dataset.action === "rendre") corps.duree_sec = Math.max(1, +f.get("duree")) * 60;
  try {
    const r = await api(`/api/flux/${b.dataset.action}`, { method: "POST", body: JSON.stringify(corps) });
    $("#resultat-emprunt").textContent = JSON.stringify(r, null, 2);
    toast(b.dataset.action === "emprunter" ? `Vélo ${r.velo_id} emprunté` : `Vélo rendu : ${r.cout_usd} $`);
    rafraichirLive();
  } catch (e) { $("#resultat-emprunt").textContent = e.message; toast(e.message, true); }
}));

// ================================================================ MONGODB
const ordreGravite = ["mineure", "majeure", "critique"];
const couleurGravite = { mineure: COULEURS.s1, majeure: COULEURS.s2, critique: COULEURS.s3 };

async function chargerMongo() {
  try {
    const [zones, jours, pannes, notes, types] = await Promise.all([
      api("/api/mongo/kpi/revenus-par-zone"), api("/api/mongo/kpi/revenus-par-jour"),
      api("/api/mongo/kpi/pannes"), api("/api/mongo/kpi/notes-stations"),
      api("/api/mongo/kpi/velo-classique-vs-electrique")]);

    const nomsZones = [...new Set(zones.map((z) => z.zone))];
    const serie = (ab, couleur, libelle) => ({ label: libelle, backgroundColor: couleur, ...barres(),
      data: nomsZones.map((z) => (zones.find((x) => x.zone === z && x.abonnement === ab) || {}).revenu || 0) });
    graphe("g-revenus-zone", { type: "bar", data: { labels: nomsZones,
      datasets: [serie("abonne", COULEURS.s1, "Abonnés"), serie("occasionnel", COULEURS.s2, "Occasionnels")] },
      options: { scales: { y: { title: { display: true, text: "Revenu ($)" } } } } });

    graphe("g-revenus-jour", { type: "line", data: { labels: jours.map((j) => j.jour.slice(5)),
      datasets: [{ label: "Revenu ($)", data: jours.map((j) => j.revenu), borderColor: COULEURS.s1,
        backgroundColor: COULEURS.s1, borderWidth: 2, pointRadius: 0, pointHoverRadius: 5, tension: 0.25 }] },
      options: { plugins: { legend: { display: false } } } });

    const typesPanne = [...new Set(pannes.par_type_gravite.map((p) => p.type_panne))];
    graphe("g-pannes", { type: "bar", data: { labels: typesPanne,
      datasets: ordreGravite.map((g) => ({ label: g, backgroundColor: couleurGravite[g], ...barres(),
        borderColor: "#fff", borderWidth: { top: 2 },
        data: typesPanne.map((t) => (pannes.par_type_gravite.find((p) => p.type_panne === t && p.gravite === g) || {}).nb || 0) })) },
      options: { scales: { x: { stacked: true }, y: { stacked: true } } } });

    graphe("g-delai", { type: "bar", data: { labels: pannes.delai_resolution.map((d) => d.type_panne),
      datasets: [{ label: "Heures", data: pannes.delai_resolution.map((d) => d.delai_moy_h), backgroundColor: COULEURS.s1, ...barres() }] },
      options: { indexAxis: "y", plugins: { legend: { display: false } } } });

    const ligneNote = (s) => `<li>${echapper(s.nom)} · <b>${nombre(s.note_moy, 2)}</b> <span class="aide">(${s.nb_avis} avis)</span></li>`;
    $("#notes-top").innerHTML = notes.meilleures.map(ligneNote).join("");
    $("#notes-flop").innerHTML = notes.pires.map(ligneNote).join("");

    remplirTable("#table-types", types.map((t) =>
      `<tr><td>${t.type_velo}</td><td>${nombre(t.trajets)}</td><td>${nombre(t.duree_moy_min, 1)} min</td><td>${nombre(t.distance_moy_km, 2)} km</td><td>${nombre(t.cout_moy, 2)} $</td></tr>`), 5);
  } catch (e) { toast(e.message, true); }
  chargerUtilisateurs();
  chargerPannes();
}

// ---------- CRUD utilisateurs
let pageUsers = 1, totalUsers = 0, minuterieRecherche;

async function chargerUtilisateurs() {
  const q = encodeURIComponent($("#recherche-user").value.trim());
  const r = await api(`/api/mongo/utilisateurs?q=${q}&page=${pageUsers}`);
  totalUsers = r.total;
  remplirTable("#table-users", r.resultats.map((u) =>
    `<tr class="cliquable" data-id="${u._id}"><td>${u._id}</td><td>${echapper(u.prenom)} ${echapper(u.nom)}</td><td>${echapper(u.email)}</td>
     <td>${u.type_abonnement}${u.programme_tarif_reduit ? " · réduit" : ""}</td><td>${(u.date_inscription || "").slice(0, 10)}</td>
     <td><button class="petit secondaire" data-modifier="${u._id}">Modifier</button> <button class="petit danger" data-supprimer="${u._id}">Supprimer</button></td></tr>`), 6);
  $("#page-info").textContent = `page ${pageUsers} / ${Math.max(1, Math.ceil(totalUsers / 20))} · ${nombre(totalUsers)} utilisateurs`;
}

$("#recherche-user").addEventListener("input", () => {
  clearTimeout(minuterieRecherche);
  minuterieRecherche = setTimeout(() => { pageUsers = 1; chargerUtilisateurs(); }, 300);
});
$("#page-prec").onclick = () => { if (pageUsers > 1) { pageUsers--; chargerUtilisateurs(); } };
$("#page-suiv").onclick = () => { if (pageUsers * 20 < totalUsers) { pageUsers++; chargerUtilisateurs(); } };

function ouvrirFormulaireUser(u = {}) {
  const f = $("#form-user");
  f.reset();
  for (const [cle, val] of Object.entries(u)) {
    const champ = f.elements[cle];
    if (!champ) continue;
    if (champ.type === "checkbox") champ.checked = !!val; else champ.value = val ?? "";
  }
  f.classList.remove("cache");
  f.elements.prenom.focus();
}
$("#btn-nouvel-user").onclick = () => ouvrirFormulaireUser();
$("#btn-annuler-user").onclick = () => $("#form-user").classList.add("cache");

$("#form-user").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = ev.target;
  const corps = { prenom: f.prenom.value, nom: f.nom.value, email: f.email.value, genre: f.genre.value,
    type_abonnement: f.type_abonnement.value, programme_tarif_reduit: f.programme_tarif_reduit.checked };
  if (f.annee_naissance.value) corps.annee_naissance = +f.annee_naissance.value;
  const id = f._id.value;
  try {
    const u = await api(id ? `/api/mongo/utilisateurs/${id}` : "/api/mongo/utilisateurs",
      { method: id ? "PUT" : "POST", body: JSON.stringify(corps) });
    toast(id ? `Utilisateur ${id} modifié` : `Utilisateur ${u._id} créé`);
    f.classList.add("cache");
    if (!id) $("#recherche-user").value = u._id;
    chargerUtilisateurs();
  } catch (e) { toast(e.message, true); }
});

$("#table-users").addEventListener("click", async (ev) => {
  const mod = ev.target.dataset.modifier, sup = ev.target.dataset.supprimer;
  if (mod) return ouvrirFormulaireUser(await api(`/api/mongo/utilisateurs/${mod}`));
  if (sup) {
    if (!confirm(`Supprimer l'utilisateur ${sup} ?`)) return;
    try { await api(`/api/mongo/utilisateurs/${sup}`, { method: "DELETE" }); toast(`${sup} supprimé`); chargerUtilisateurs(); }
    catch (e) { toast(e.message, true); }
    return;
  }
  const tr = ev.target.closest("tr[data-id]");
  if (tr) afficherFiche(tr.dataset.id);
});

async function afficherFiche(id) {
  const [u, trajets] = await Promise.all([api(`/api/mongo/utilisateurs/${id}`),
    api(`/api/cassandra/utilisateurs/${id}/trajets?limite=5`).catch(() => [])]);
  const s = u.stats;
  $("#fiche-user").classList.remove("cache");
  $("#fiche-user").innerHTML = `<h3>${echapper(u.prenom)} ${echapper(u.nom)} · ${u._id}</h3>
    <p>${nombre(s.nb_trajets)} trajets · ${nombre(s.depense_usd, 2)} $ dépensés · ${nombre(s.duree_moy_min, 1)} min en moyenne
    <span class="aide">(agrégation MongoDB)</span></p>
    <p><b>5 derniers trajets</b> <span class="aide">(Cassandra)</span> : ${trajets.map((t) =>
      `${dateFr(t.debut)} station ${t.station_depart} → ${t.station_arrivee}`).join(" · ") || "aucun"}</p>
    <p><b>Derniers avis</b> : ${u.derniers_avis.map((a) => `${a.note}/5 « ${echapper(a.commentaire)} »`).join(" · ") || "aucun"}</p>`;
}

// ---------- pannes
async function chargerPannes() {
  const statut = $("#filtre-statut").value, gravite = $("#filtre-gravite").value;
  const r = await api(`/api/mongo/pannes?statut=${statut}&gravite=${gravite}&limite=20`);
  $("#total-pannes").textContent = `${nombre(r.total)} pannes (20 plus récentes affichées)`;
  remplirTable("#table-pannes", r.resultats.map((p) =>
    `<tr><td>${p._id}</td><td>${p.velo_id}</td><td>${p.station_id}</td><td>${p.type_panne}</td>
     <td><span class="badge ${p.gravite}">${p.gravite}</span></td><td><span class="badge ${p.statut}">${p.statut}</span></td>
     <td>${dateFr(p.date_signalement)}</td>
     <td>${p.statut === "ouverte" ? `<button class="petit secondaire" data-resoudre="${p._id}">Résoudre</button>` : ""}
         <button class="petit danger" data-supprimer-panne="${p._id}">Supprimer</button></td></tr>`), 8);
}
$("#filtre-statut").onchange = chargerPannes;
$("#filtre-gravite").onchange = chargerPannes;

$("#form-panne").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = ev.target;
  try {
    const p = await api("/api/flux/pannes", { method: "POST", body: JSON.stringify({
      velo_id: +f.velo_id.value, station_id: +f.station_id.value, type_panne: f.type_panne.value, gravite: f.gravite.value }) });
    toast(`Panne ${p._id} déclarée${p.gravite !== "mineure" ? " · vélo mis en maintenance" : ""}`);
    chargerPannes();
  } catch (e) { toast(e.message, true); }
});

$("#table-pannes").addEventListener("click", async (ev) => {
  const res = ev.target.dataset.resoudre, sup = ev.target.dataset.supprimerPanne;
  try {
    if (res) { await api(`/api/flux/pannes/${res}/resoudre`, { method: "PUT" }); toast(`Panne ${res} résolue`); }
    if (sup && confirm(`Supprimer la panne ${sup} ?`)) { await api(`/api/flux/pannes/${sup}`, { method: "DELETE" }); toast(`Panne ${sup} supprimée`); }
    if (res || sup) chargerPannes();
  } catch (e) { toast(e.message, true); }
});

// ================================================================ CASSANDRA
async function chargerCassandra() {
  try {
    const h = await api("/api/cassandra/trajets-par-heure");
    const heures = [...Array(24).keys()].map((x) => `${x}h`);
    const ligne = (data, couleur, label) => ({ label, data, borderColor: couleur, backgroundColor: couleur,
      borderWidth: 2, pointRadius: 0, pointHoverRadius: 5, tension: 0.3 });
    graphe("g-heures", { type: "line", data: { labels: heures, datasets: [
      ligne(h.moyenne_par_heure.semaine, COULEURS.s1, `Jour de semaine (${h.nb_jours.semaine} j)`),
      ligne(h.moyenne_par_heure.weekend, COULEURS.s2, `Week-end (${h.nb_jours.weekend} j)`)] },
      options: { scales: { y: { title: { display: true, text: "Trajets moyens" } } } } });

    graphe("g-par-jour", { type: "bar", data: { labels: h.par_jour.map((j) => j.jour.slice(5)),
      datasets: [{ label: "Trajets", data: h.par_jour.map((j) => j.trajets), ...barres(),
        backgroundColor: h.par_jour.map((j) => [0, 6].includes(new Date(j.jour).getDay()) ? COULEURS.s2 : COULEURS.s1) }] },
      options: { plugins: { legend: { display: false }, subtitle: { display: true, text: "Bleu : semaine · orange : week-end" } } } });
  } catch (e) { toast(e.message, true); }
  historiqueUser();
  batterieVelo();
  departsStation();
}

async function historiqueUser() {
  const id = $("#c-user").value.trim();
  const t = await api(`/api/cassandra/utilisateurs/${id}/trajets?limite=15`);
  remplirTable("#table-c-user", t.map((x) =>
    `<tr><td>${dateFr(x.debut)}</td><td>${x.station_depart} → ${x.station_arrivee}</td><td>${Math.round(x.duree_sec / 60)} min</td><td>${nombre(x.cout_usd, 2)} $</td></tr>`), 4);
}
$("#btn-c-user").onclick = historiqueUser;

async function batterieVelo() {
  const id = $("#c-velo").value;
  const r = (await api(`/api/cassandra/velos/${id}/releves?limite=200`)).reverse();
  const avecBatterie = r.filter((x) => x.batterie_pct !== null);
  $("#info-batterie").textContent = r.length
    ? `${r.length} relevés · ${avecBatterie.length ? "vélo électrique" : "vélo classique : pas de colonne batterie (aucun tombstone)"}`
    : "Aucun relevé pour ce vélo";
  graphe("g-batterie", { type: "line", data: { labels: avecBatterie.map((x) => dateFr(x.horodatage)),
    datasets: [{ label: "Batterie (%)", data: avecBatterie.map((x) => x.batterie_pct), borderColor: COULEURS.s3,
      backgroundColor: COULEURS.s3, borderWidth: 2, pointRadius: 0, pointHoverRadius: 5, stepped: true }] },
    options: { plugins: { legend: { display: false } }, scales: { y: { min: 0, max: 100 }, x: { ticks: { maxTicksLimit: 6 } } } } });
}
$("#btn-c-velo").onclick = batterieVelo;

async function departsStation() {
  const r = await api(`/api/cassandra/stations/${$("#c-station").value}/jour/${$("#c-jour").value}`);
  const parHeure = Array(24).fill(0);
  r.forEach((t) => parHeure[new Date(t.debut).getHours()]++);
  $("#info-station-jour").textContent = `${r.length} départs lus dans une seule partition`;
  graphe("g-station-jour", { type: "bar", data: { labels: [...Array(24).keys()].map((x) => `${x}h`),
    datasets: [{ label: "Départs", data: parHeure, backgroundColor: COULEURS.s1, ...barres() }] },
    options: { plugins: { legend: { display: false } } } });
}
$("#btn-c-station").onclick = departsStation;

// ================================================================ NEO4J
let carteFlux;

async function chargerNeo4j() {
  try {
    const [flux, deseq, reeq, hubs, risque] = await Promise.all([api("/api/neo4j/flux?n=80"),
      api("/api/neo4j/desequilibre?n=40"), api("/api/neo4j/reequilibrage"), api("/api/neo4j/hubs"),
      api("/api/neo4j/velos-a-risque")]);

    carteFlux = L.map("carte-flux").setView([37.79, -122.38], 12);
    L.tileLayer(FOND_CARTE, { attribution: ATTRIBUTION }).addTo(carteFlux);
    const max = Math.max(...flux.map((f) => f.nb));
    flux.forEach((f) => L.polyline([[f.lat1, f.lon1], [f.lat2, f.lon2]],
      { color: COULEURS.s1, weight: 1 + 7 * f.nb / max, opacity: 0.55 })
      .bindTooltip(`${echapper(f.depart)} → ${echapper(f.arrivee)}<br><b>${f.nb}</b> trajets · ${Math.round(f.duree_moy_sec / 60)} min en moyenne`)
      .addTo(carteFlux));
    const stations = await api("/api/redis/stations");
    const position = Object.fromEntries(stations.map((s) => [s.id, [+s.lat, +s.lon]]));
    deseq.forEach((s) => {
      if (!position[s.id]) return;
      L.circleMarker(position[s.id], { radius: 4 + Math.sqrt(Math.abs(s.solde)) / 2.5, color: "#fff", weight: 2,
        fillColor: s.solde > 0 ? COULEURS.s2 : COULEURS.s1, fillOpacity: 0.9 })
        .bindTooltip(`<b>${echapper(s.nom)}</b><br>solde ${s.solde > 0 ? "+" : ""}${s.solde} (arrivées ${s.arrivees}, départs ${s.departs})`)
        .addTo(carteFlux);
    });

    const top = deseq.slice(0, 20).sort((a, b) => b.solde - a.solde);
    graphe("g-desequilibre", { type: "bar", data: { labels: top.map((s) => s.nom.slice(0, 30)),
      datasets: [{ label: "Solde arrivées − départs", data: top.map((s) => s.solde), ...barres({ borderSkipped: false }),
        backgroundColor: top.map((s) => (s.solde > 0 ? COULEURS.s2 : COULEURS.s1)) }] },
      options: { indexAxis: "y", plugins: { legend: { display: false },
        subtitle: { display: true, text: "Orange : se remplit · bleu : se vide" } } } });

    remplirTable("#table-reeq", reeq.map((r) =>
      `<tr><td>${echapper(r.station_qui_se_vide)}</td><td>${r.solde}</td><td>${echapper(r.prendre_les_velos_a)}</td><td>+${r.solde_source}</td><td>${nombre(r.distance_m)} m</td></tr>`), 5);

    $("#methode-hubs").textContent = hubs.methode;
    $("#hubs").innerHTML = hubs.resultats.map((h) => `<li>${echapper(h.nom)} <span class="aide">${h.zone}</span> · <b>${h.score}</b></li>`).join("");

    remplirTable("#table-risque", risque.map((v) =>
      `<tr><td>${v.velo_id}</td><td>${v.type}</td><td>${v.nb_pannes}</td><td>${v.types.join(", ")}</td></tr>`), 4);
  } catch (e) { toast(e.message, true); }
  recommandations();
  api("/api/neo4j/communautes").then((c) => {
    if (!Array.isArray(c)) return remplirTable("#table-commu", [], 4, c.erreur);
    remplirTable("#table-commu", c.map((g) =>
      `<tr><td>${g.communaute}</td><td>${g.nb_stations}</td><td>${g.zones.map((z) => `${z.zone} (${z.nb})`).join(", ")}</td><td>${g.exemples.map(echapper).join(", ")}</td></tr>`), 4);
  }).catch(() => {});
}

async function recommandations() {
  const r = await api(`/api/neo4j/stations/${$("#n-station").value}/recommandations`);
  $("#reco-dest").innerHTML = r.destinations_frequentes.map((d) => `<li>${echapper(d.nom)} · <b>${d.nb}</b> trajets</li>`).join("") || "<li>Aucune</li>";
  $("#reco-aussi").innerHTML = r.usagers_frequentent_aussi.map((d) => `<li>${echapper(d.nom)} · <b>${d.usagers_communs}</b> usagers</li>`).join("") || "<li>Aucune</li>";
}
$("#btn-n-station").onclick = recommandations;

// ================================================================ JUMEAU PRÉDICTIF (4 bases)
let carteJumeau, coucheJumeau, couchePlan, prevJumeau, planCourant;
const COULEUR_RISQUE = { vide: COULEURS.critique, pleine: COULEURS.s1, ok: COULEURS.bon };

// liste des heures dans le formulaire
for (let h = 0; h < 24; h++) $("#jumeau-heure").insertAdjacentHTML("beforeend", `<option value="${h}">${h}h</option>`);

function parametresJumeau() {
  const f = $("#form-jumeau");
  return `horizon=${f.horizon.value}&jour_type=${f.jour_type.value}&heure=${f.heure.value}`;
}

async function lancerJumeau() {
  if (!carteJumeau) {
    carteJumeau = L.map("carte-jumeau").setView([37.78, -122.35], 11);
    L.tileLayer(FOND_CARTE, { attribution: ATTRIBUTION }).addTo(carteJumeau);
    coucheJumeau = L.layerGroup().addTo(carteJumeau);
    couchePlan = L.layerGroup().addTo(carteJumeau);
  }
  try {
    prevJumeau = await api(`/api/jumeau/prevision?${parametresJumeau()}`);
  } catch (e) { return toast(e.message, true); }
  const p = prevJumeau, t = p.timings;

  // 1) le pipeline des bases, avec leur temps de réponse réel
  const etapes = [
    ["redis", "1 · Redis", "État actuel", "vélos et places de 329 stations (pipeline HGETALL)", t.redis_etat_ms],
    [`cassandra${p.profil_depuis_cache ? " cache" : ""}`, "2 · Cassandra", "Profil horaire appris",
      `départs et arrivées moyens, ${p.jour_type}, ${p.horizon} h à partir de ${p.heure}h`, t.cassandra_profil_ms],
    ["python", "3 · Python", "Simulation", "stock + arrivées − départs, heure par heure", t.simulation_ms],
    ["neo4j", "4 · Neo4j", "Choix des donneurs", "proches ET d'où viennent les vélos (FLUX)", null],
    ["mongo", "5 · MongoDB", "Plan enregistré", "tournée historisée puis exécutée", null],
  ];
  const max = Math.max(...etapes.map((e) => e[4] || 0), 1);
  $("#pipeline").innerHTML = etapes.map(([cls, num, titre, detail, ms]) => `<div class="etape ${cls}">
      <div class="num">${num}</div><div class="titre">${titre}</div><div class="detail">${detail}</div>
      <div class="ms">${ms == null ? "au clic sur « Générer le plan »" : nombre(ms, 1) + " ms"}</div>
      <div class="barre-ms"><span data-largeur="${ms ? Math.max(4, 100 * ms / max) : 0}"></span></div></div>`).join("");
  // les étapes s'allument l'une après l'autre, comme le parcours réel de la requête
  document.querySelectorAll("#pipeline .etape").forEach((el, i) => setTimeout(() => {
    el.classList.add("allumee");
    const barre = el.querySelector(".barre-ms span");
    barre.style.width = barre.dataset.largeur + "%";
    setTimeout(() => el.classList.remove("allumee"), 700);
  }, 220 * i));

  // 2) tuiles
  const r = p.resume;
  $("#tuiles-jumeau").innerHTML = [
    [r.stations_vont_se_vider, `stations vont se vider d'ici ${p.horizon} h`],
    [r.stations_vont_se_remplir, `stations vont déborder d'ici ${p.horizon} h`],
    [nombre(r.emprunts_impossibles), "emprunts qui échoueraient (demande perdue)"],
    [nombre(r.retours_impossibles), "retours refusés (station pleine)"],
    [p.stations_bonus.length, "stations bonus publiées dans Redis (TTL 30 min)"],
  ].map(([v, l]) => `<div class="tuile"><div class="valeur">${v}</div><div class="libelle">${l}</div></div>`).join("");
  animerValeurs("#tuiles-jumeau");

  // 3) carte du risque
  coucheJumeau.clearLayers();
  const bonus = new Set(p.stations_bonus);
  p.stations.forEach((st) => {
    if (bonus.has(st.id)) L.circleMarker([st.lat, st.lon], { radius: 12, color: COULEURS.attention, weight: 2, fill: false, className: "pulse-bonus" }).addTo(coucheJumeau);
    L.circleMarker([st.lat, st.lon], { radius: st.risque === "ok" ? 5 : 7, color: st.risque === "vide" ? COULEUR_RISQUE.vide : "#fff", weight: 2,
      fillColor: COULEUR_RISQUE[st.risque], fillOpacity: 1, className: st.risque === "vide" ? "pulse-critique" : "" })
      .bindTooltip(`<b>${echapper(st.nom)}</b><br>${st.stock_actuel} vélos / ${st.capacite}<br>` +
        etatTexte(st))
      .on("click", () => courbeStation(st.id))
      .addTo(coucheJumeau);
  });

  // 4) tableau des stations les plus urgentes
  const urgentes = p.stations.filter((st) => st.risque === "vide")
    .sort((a, b) => a.vide_dans_h - b.vide_dans_h || b.emprunts_impossibles - a.emprunts_impossibles).slice(0, 8);
  remplirTable("#table-jumeau", urgentes.map((st) =>
    `<tr class="cliquable" data-station="${st.id}"><td>${echapper(st.nom)}</td><td>${st.stock_actuel} / ${st.capacite}</td>
     <td><span class="badge critique">${urgence(st.vide_dans_h)}</span></td><td>${nombre(st.emprunts_impossibles, 1)}</td></tr>`), 4,
    "Aucune station ne va se vider sur cet horizon");
  // on montre de préférence une station qui n'est pas encore vide mais va le devenir
  const aMontrer = urgentes.find((st) => st.vide_dans_h > 0) || p.stations.find((st) => st.risque === "vide" && st.vide_dans_h > 0)
    || urgentes[0] || p.stations.find((st) => st.risque === "pleine") || p.stations[0];
  if (aMontrer) courbeStation(aMontrer.id);
  chargerEco();
  chargerPlans();
}

function etatTexte(st) {
  if (st.risque === "vide") return urgence(st.vide_dans_h);
  if (st.risque === "pleine") return st.pleine_dans_h < 1 / 60 ? "déjà pleine" : `pleine dans ${dureeH(st.pleine_dans_h)}`;
  return "stable";
}

function urgence(h) {
  return h < 1 / 60 ? "déjà vide" : `vide dans ${dureeH(h)}`;
}

function dureeH(h) {
  if (h == null) return "";
  if (h < 1 / 60) return "maintenant";
  return h < 1 ? `${Math.round(h * 60)} min` : `${Math.floor(h)} h ${String(Math.round((h % 1) * 60)).padStart(2, "0")}`;
}

function courbeStation(id) {
  const st = prevJumeau.stations.find((x) => x.id === id);
  if (!st) return;
  $("#jumeau-station-titre").innerHTML = `<b>${echapper(st.nom)}</b> · capacité ${st.capacite} · ` +
    etatTexte(st);
  graphe("g-jumeau", { type: "line", data: { labels: st.heures, datasets: [
    { label: "Vélos prévus", data: st.courbe, borderColor: COULEUR_RISQUE[st.risque], backgroundColor: COULEUR_RISQUE[st.risque],
      borderWidth: 2, pointRadius: 4, tension: 0.2 },
    { label: "Capacité", data: st.heures.map(() => st.capacite), borderColor: COULEURS.texte2, borderDash: [4, 4],
      borderWidth: 1.5, pointRadius: 0 }] },
    options: { animation: false, scales: { y: { min: 0, suggestedMax: st.capacite + 2, title: { display: true, text: "Vélos" } } } } });
}

$("#table-jumeau").addEventListener("click", (ev) => {
  const tr = ev.target.closest("tr[data-station]");
  if (tr) courbeStation(+tr.dataset.station);
});
$("#form-jumeau").addEventListener("submit", (ev) => { ev.preventDefault(); lancerJumeau(); });

$("#btn-plan").onclick = async () => {
  try {
    planCourant = await api(`/api/jumeau/plan?${parametresJumeau()}`, { method: "POST" });
  } catch (e) { return toast(e.message, true); }
  const p = planCourant, t = p.timings;
  // compléter le pipeline avec les temps Neo4j et MongoDB
  const etapes = document.querySelectorAll("#pipeline .etape .ms");
  if (etapes.length === 5) {
    etapes[3].textContent = t.neo4j_appariement_ms != null ? `${nombre(t.neo4j_appariement_ms, 1)} ms` : p.appariement;
    etapes[4].textContent = `${nombre(t.mongo_enregistrement_ms, 1)} ms`;
    [3, 4].forEach((k, i) => setTimeout(() => {
      const el = etapes[k].closest(".etape");
      el.classList.add("allumee");
      el.querySelector(".barre-ms span").style.width = "100%";
      setTimeout(() => el.classList.remove("allumee"), 700);
    }, 250 * i));
  }
  $("#plan-info").textContent = `${p._id} · ${p.stations_secourues} stations secourues · ${p.velos_a_deplacer} vélos · ${nombre(p.distance_totale_km, 1)} km · appariement : ${p.appariement}`;
  $("#btn-executer").disabled = !p.etapes.length;
  remplirTable("#table-plan", p.etapes.map((e) =>
    `<tr><td><span class="num-etape">${e.ordre}</span></td><td>${echapper(e.donneur_nom)}</td><td>${echapper(e.receveur_nom)}</td>
     <td><b>${e.velos}</b></td><td>${nombre(e.distance_m / 1000, 1)} km</td><td>${e.flux_historique}</td>
     <td><span class="badge critique">${urgence(e.vide_dans_h)}</span></td></tr>`), 7, "Aucun transfert possible sur cet horizon");

  couchePlan.clearLayers();
  p.etapes.forEach((e) => {
    L.polyline([e.donneur_pos, e.receveur_pos], { color: "#111827", weight: 3, opacity: 0.85, className: "trace-camion" }).addTo(couchePlan)
      .bindTooltip(`${e.ordre}. ${echapper(e.donneur_nom)} → ${echapper(e.receveur_nom)} : ${e.velos} vélos`);
    L.marker(e.receveur_pos, { icon: L.divIcon({ className: "", html: `<span class="num-etape">${e.ordre}</span>`, iconSize: [20, 20] }) }).addTo(couchePlan);
  });
  if (p.etapes.length) carteJumeau.fitBounds(p.etapes.flatMap((e) => [e.donneur_pos, e.receveur_pos]), { padding: [30, 30] });
  chargerPlans();
  toast(`Plan ${p._id} enregistré dans MongoDB`);
};

$("#btn-executer").onclick = async () => {
  if (!planCourant) return;
  try {
    const r = await api(`/api/jumeau/plan/${planCourant._id}/executer`, { method: "POST" });
    toast(`${r.velos_deplaces} vélos déplacés (Redis, MongoDB, Cassandra, Neo4j)`);
    $("#btn-executer").disabled = true;
    lancerJumeau();
  } catch (e) { toast(e.message, true); }
};

async function chargerEco() {
  const e = await api("/api/jumeau/eco");
  $("#eco-top").innerHTML = e.classement.map((u) => `<li>${u.user_id} · <b>${u.points}</b> points</li>`).join("")
    || "<li>Personne encore : rendez un vélo dans une station bonus.</li>";
  $("#eco-stations").innerHTML = e.stations_bonus.slice(0, 10).map((s) => `<li>${echapper(s.nom)} <span class="aide">(${s.id})</span></li>`).join("") || "<li>Aucune</li>";
  $("#eco-ttl").textContent = e.expire_dans_sec > 0 ? `· expirent dans ${Math.round(e.expire_dans_sec / 60)} min (TTL Redis)` : "";
}

async function chargerPlans() {
  const plans = await api("/api/jumeau/plans");
  remplirTable("#table-plans", plans.map((p) =>
    `<tr><td>${p._id}</td><td>${p.stations_secourues}</td><td>${p.velos_deplaces ?? p.velos_a_deplacer}</td>
     <td>${nombre(p.distance_totale_km, 1)} km</td><td><span class="badge ${p.statut === "execute" ? "resolue" : "ouverte"}">${p.statut}</span></td></tr>`), 5,
    "Aucun plan pour l'instant");
}

// ================================================================ POWER BI
const BASES_POWERBI = { "stations": "MongoDB + Redis + Neo4j", "trajets-heure": "Cassandra", "revenus": "MongoDB",
  "pannes": "MongoDB", "flux": "Neo4j", "prevision": "Redis + Cassandra" };

async function chargerPowerBI() {
  const tables = await api("/api/powerbi");
  remplirTable("#table-powerbi", tables.map((t) =>
    `<tr><td><b>${t.table}</b></td><td>${BASES_POWERBI[t.table] || ""}</td><td id="pbi-n-${t.table}">…</td>
     <td><code>${location.origin}${t.json}</code></td><td><a href="${t.csv}">télécharger</a></td></tr>`), 5);
  for (const t of tables) {
    api(t.json).then((d) => { $(`#pbi-n-${t.table}`).textContent = nombre(d.length); })
      .catch(() => { $(`#pbi-n-${t.table}`).textContent = "indisponible"; });
  }
}

// ================================================================ POURQUOI CES SGBD
const ORDRE_SGBD = ["redis", "mongodb", "cassandra", "neo4j"];
const SYMBOLE = { C: "★", P: "●", X: "✕" };
const VERDICT = { C: "choisie", P: "possible, moins bonne", X: "inadaptée" };

function chargerChoix() {
  // 1) une fiche par base : rôle, données, forces, et pourquoi pas les 3 autres
  $("#fiches-sgbd").innerHTML = ORDRE_SGBD.map((id) => {
    const b = SGBD[id];
    const siens = BESOINS.filter((x) => x.choix === id);
    const autres = ORDRE_SGBD.filter((o) => o !== id).map((o) => {
      // l'argument le plus fort contre l'autre base : un besoin de CETTE base où l'autre est inadaptée
      const contre = siens.find((x) => x.raisons[o][0] === "X") || siens[0];
      return `<li><b>Pas ${SGBD[o].nom} :</b> ${echapper(contre.raisons[o][1])}</li>`;
    }).join("");
    return `<div class="fiche-sgbd" style="--c:${b.couleur}">
      <div class="entete"><span class="nom">${b.nom}</span><span class="type">${b.type}</span></div>
      <div class="role">${echapper(b.role)}</div>
      <div class="donnees"><code>${echapper(b.donnees)}</code></div>
      <ul class="forces">${b.forces.map((f) => `<li>${echapper(f)}</li>`).join("")}</ul>
      <ul class="pas-autre">${autres}</ul>
      <div class="compte">Choisie pour <b>${siens.length}</b> besoins sur ${BESOINS.length}</div></div>`;
  }).join("");

  // 2) la matrice besoins x bases
  let html = `<thead><tr><th>Besoin</th>${ORDRE_SGBD.map((id) => `<th style="color:${SGBD[id].couleur}">${SGBD[id].nom}</th>`).join("")}</tr></thead><tbody>`;
  let groupe = "";
  BESOINS.forEach((x, i) => {
    if (x.groupe !== groupe) { groupe = x.groupe; html += `<tr><td class="groupe" colspan="5">${groupe}</td></tr>`; }
    html += `<tr class="ligne" data-i="${i}"><td>${echapper(x.besoin)}</td>${ORDRE_SGBD.map((id) => {
      const v = x.raisons[id][0];
      return `<td><span class="cellule ${v}" style="--c:${SGBD[id].couleur}" title="${SGBD[id].nom} : ${VERDICT[v]}">${SYMBOLE[v]}</span></td>`;
    }).join("")}</tr>`;
  });
  $("#matrice").innerHTML = html + "</tbody>";
  $("#matrice").addEventListener("click", (ev) => {
    const tr = ev.target.closest("tr.ligne");
    if (tr) expliquer(+tr.dataset.i);
  });
  expliquer(0);

  // 3) le duel A contre B
  const options = ORDRE_SGBD.map((id) => `<option value="${id}">${SGBD[id].nom}</option>`).join("");
  $("#duel-a").innerHTML = options;
  $("#duel-b").innerHTML = options;
  $("#duel-a").value = "redis";
  $("#duel-b").value = "neo4j";
  $("#duel-a").onchange = duel;
  $("#duel-b").onchange = duel;
  duel();
}

function expliquer(i) {
  document.querySelectorAll("#matrice tr.ligne").forEach((tr) => tr.classList.toggle("active", +tr.dataset.i === i));
  const x = BESOINS[i];
  const ordre = [x.choix, ...ORDRE_SGBD.filter((id) => id !== x.choix)];
  $("#explication").innerHTML = ordre.map((id) => {
    const [v, texte] = x.raisons[id];
    return `<div class="raison ${v}" style="--c:${SGBD[id].couleur}"><div class="t">${SYMBOLE[v]} ${SGBD[id].nom}</div>
      <div class="v">${VERDICT[v]}</div><div>${echapper(texte)}</div></div>`;
  }).join("");
}

function duel() {
  const a = $("#duel-a").value, b = $("#duel-b").value;
  if (a === b) { $("#duel").innerHTML = `<p class="aide">Choisissez deux bases différentes.</p>`; return; }
  const colonne = (gagnant, perdant) => {
    const lignes = BESOINS.filter((x) => x.choix === gagnant);
    return `<div class="duel-col" style="--c:${SGBD[gagnant].couleur}">
      <h3>${SGBD[gagnant].nom} et pas ${SGBD[perdant].nom} (${lignes.length} besoins)</h3>
      <ul>${lignes.map((x) => `<li><b>${echapper(x.besoin)}</b><span>${SGBD[perdant].nom} : ${echapper(x.raisons[perdant][1])}</span></li>`).join("")
        || `<li><span>Aucun besoin n'est confié à ${SGBD[gagnant].nom} plutôt qu'à ${SGBD[perdant].nom}.</span></li>`}</ul></div>`;
  };
  $("#duel").innerHTML = colonne(a, b) + colonne(b, a);
}

// 4) banc d'essai : chaque scénario est lancé l'un après l'autre, les barres se remplissent
const COULEUR_SGBD = { redis: "var(--redis)", mongodb: "var(--mongo)", cassandra: "var(--cassandra)", neo4j: "var(--neo4j)" };
$("#btn-banc").onclick = async () => {
  const bouton = $("#btn-banc");
  bouton.disabled = true;
  let scenarios;
  try { scenarios = await api("/api/benchmark"); } catch (e) { bouton.disabled = false; return toast(e.message, true); }
  $("#banc").innerHTML = scenarios.map((sc) =>
    `<div class="scenario attente" id="sc-${sc.id}"><div class="q">${echapper(sc.question)}</div><div class="chargement"></div></div>`).join("");
  for (const [k, sc] of scenarios.entries()) {
    $("#banc-info").textContent = `Scénario ${k + 1} / ${scenarios.length} : 20 exécutions par base…`;
    try {
      const r = await api(`/api/benchmark/${sc.id}`);
      const mesures = r.resultats.filter((x) => x.statut === "mesuree");
      const max = Math.max(...mesures.map((x) => x.ms), 0.001);
      const el = $(`#sc-${sc.id}`);
      el.classList.remove("attente");
      el.innerHTML = `<div class="q">${echapper(r.question)}</div>` + r.resultats.map((x) => `<div class="mesure" style="--c:${COULEUR_SGBD[x.base]}">
          <span class="b">${x.nom}${x.choisie ? '<span class="etoile">★</span>' : ""}</span>
          ${x.statut === "mesuree"
            ? (() => { const l = Math.max(3, 100 * x.ms / max); const court = l < 25;   // barre courte : le temps s'écrit à droite
                return `<div class="piste${court ? " court" : ""}"><span data-largeur="${l}"></span><em style="${court ? `left:calc(${l}% + 8px)` : ""}">${nombre(x.ms, 2)} ms</em></div><span class="det">${echapper(x.detail)}</span>`; })()
            : `<span class="ecartee">${echapper(x.raison)}</span>`}</div>`).join("");
      requestAnimationFrame(() => el.querySelectorAll(".piste span").forEach((b) => { b.style.width = b.dataset.largeur + "%"; }));
    } catch (e) { toast(e.message, true); }
  }
  $("#banc-info").textContent = "Terminé : temps médian (20 exécutions, 5 pour les requêtes lourdes). ★ = base retenue pour cette question.";
  bouton.disabled = false;
};

// ------------------------------------------------------------ démarrage
chargerSante();
ouvrir("accueil");
setInterval(chargerSante, 30000);
