"use strict";
/* Observatoire AgriData Lake de la zone Z6 (page /haouz).
   F8  capteurs : dernières mesures (Valkey capteur:last), 24 h agrégées sur 5 min (TimescaleDB capteurs_5min),
       brut à la minute (Cassandra, partitions num_parcelle + jour) ;
   F9  séries NDVI et LST 2019-2026 de la parcelle contre la moyenne de sa culture (TimescaleDB) ;
   F10 dix profils phénologiques les plus proches et couche « Cultures suspectes » (Qdrant) ;
   F12 cartes krigées mensuelles (PNG et GeoTIFF lus dans HDFS) et paramètres des variogrammes (TimescaleDB) ;
   alertes du job Spark (Kafka alertes -> Valkey pub/sub -> SSE) qui recolorent les parcelles. */

const $ = id => document.getElementById(id);
const NS_SVG = "http://www.w3.org/2000/svg";
const ESRI = "https://server.arcgisonline.com/ArcGIS/rest/services/";
const CENTRE_ZONE = [31.31, -7.86];             // centre de la province (config.json), avant le contour
const JOUR = 86400000;
const CAMPAGNES = ["2025-2026", "2024-2025", "2023-2024", "2022-2023", "2021-2022", "2020-2021", "2019-2020"];
// Origine de la LST par parcelle-date (gold/lst_parcelles, colonne source_lst) : libellés lisibles.
const SOURCES_LST = {"MODIS": "MODIS", "VIIRS_calibre": "VIIRS calibrée", "MODIS+VIIRS": "MODIS et VIIRS mêlés"};
const CAPTEURS = {
    t_air: {libelle: "Température de l’air", unite: "°C", couleur: "#b0472b", decimales: 1},
    t_sol: {libelle: "Température du sol", unite: "°C", couleur: "#7a5c2e", decimales: 1},
    hum_sol: {libelle: "Humidité du sol", unite: "%", couleur: "#2b67b1", decimales: 1},
    pluie: {libelle: "Pluie", unite: "mm", couleur: "#56666a", decimales: 1},
};
const ALERTES = {
    gel: {libelle: "Gel", couleur: "#2b67b1"},
    stress_hydrique: {libelle: "Stress hydrique", couleur: "#b9620f"},
    capteur_muet: {libelle: "Capteur muet", couleur: "#6e5a8c"},
};
const TERMES = {exponential: "exponentiel", spherical: "sphérique", gaussian: "gaussien", linear: "linéaire",
                matern: "Matérn", ordinary: "ordinaire", universal: "universel", external: "à dérive externe"};
const BASE = {color: "#1d2a2e", weight: 1, opacity: 1, fillColor: "#f2dc5c", fillOpacity: .35, dashArray: null};
const ZOOM_POLYGONES = 13;                       // en deçà, chaque parcelle est aussi marquée d'un point

/* ---------- Formats ---------- */

const formats = new Map();
function nombre(valeur, decimales = 1) {
    if (!Number.isFinite(valeur)) return "—";
    if (!formats.has(decimales)) {
        formats.set(decimales, new Intl.NumberFormat("fr-FR", {minimumFractionDigits: decimales, maximumFractionDigits: decimales}));
    }
    return formats.get(decimales).format(valeur);
}
// Portée en km ; NaN quand le modèle n'en a pas (linéaire, portée nulle en base), car null / 1000 vaudrait 0.
const km = metres => (metres == null ? NaN : metres / 1000);
const petit = valeur => Number.isFinite(valeur) && valeur !== 0 && Math.abs(valeur) < .01
    ? valeur.toExponential(1).replace(".", ",") : nombre(valeur, 2);
const UTC = {timeZone: "UTC"};
const fmtJour = new Intl.DateTimeFormat("fr-FR", {...UTC, day: "numeric", month: "short", year: "numeric"});
const fmtJourCourt = new Intl.DateTimeFormat("fr-FR", {...UTC, day: "numeric", month: "short"});
const fmtInstant = new Intl.DateTimeFormat("fr-FR", {...UTC, day: "numeric", month: "short", hour: "2-digit", minute: "2-digit"});
const fmtInstantLong = new Intl.DateTimeFormat("fr-FR", {...UTC, day: "numeric", month: "short", year: "numeric",
                                                         hour: "2-digit", minute: "2-digit"});
const fmtMois = new Intl.DateTimeFormat("fr-FR", {...UTC, month: "long", year: "numeric"});
const fmtMoisCourt = new Intl.DateTimeFormat("fr-FR", {...UTC, month: "short"});
const instant = t => Number.isFinite(t) ? fmtInstant.format(t) + " UTC" : "—";
const instantLong = t => Number.isFinite(t) ? fmtInstantLong.format(t) + " UTC" : "—";
const debutMois = mois => Date.UTC(Number(mois.slice(0, 4)), Number(mois.slice(5, 7)) - 1, 1);
const nomModele = (modele, methode) => `${TERMES[modele] || modele}, krigeage ${TERMES[methode] || methode}`;

/* ---------- DOM et réseau ---------- */

function el(balise, attributs = {}, ...enfants) {
    const noeud = document.createElement(balise);
    for (const [nom, valeur] of Object.entries(attributs)) {
        if (valeur === null || valeur === undefined || valeur === false) continue;
        if (nom === "texte") noeud.textContent = valeur;
        else noeud.setAttribute(nom === "classe" ? "class" : nom, valeur === true ? "" : valeur);
    }
    noeud.append(...enfants.filter(enfant => enfant !== null && enfant !== undefined && enfant !== false));
    return noeud;
}
function svg(balise, attributs = {}) {
    const noeud = document.createElementNS(NS_SVG, balise);
    for (const [nom, valeur] of Object.entries(attributs)) noeud.setAttribute(nom, valeur);
    return noeud;
}
const message = (texte, classe = "discret") => el("p", {classe, texte});
const source = texte => el("p", {classe: "source", texte: "Source : " + texte});
const largeurDe = noeud => Math.round(noeud.getBoundingClientRect().width) || 360;

async function lire(url, options = {}) {
    const reponse = await fetch(url, {headers: {Accept: "application/json"}, ...options});
    let donnees = null;
    try {
        donnees = await reponse.json();
    } catch {
        /* corps vide ou non JSON : traité ci-dessous */
    }
    if (!reponse.ok || donnees === null) throw new Error(donnees?.error || `Donnée indisponible (HTTP ${reponse.status}).`);
    return donnees;
}

/* ---------- Carte ---------- */

const map = L.map("carte", {zoomSnap: .5});
map.attributionControl.setPrefix('<a href="https://leafletjs.com">Leaflet</a>');
map.setView(CENTRE_ZONE, 9);
L.control.scale({imperial: false}).addTo(map);
for (const [nom, niveau] of [["contexte", 330], ["krigeage", 350], ["suspectes", 450], ["centres", 455], ["reperes", 460]]) {
    map.createPane(nom).style.zIndex = niveau;
}
map.getPane("suspectes").style.pointerEvents = "none";

const relief = L.tileLayer(ESRI + "World_Shaded_Relief/MapServer/tile/{z}/{y}/{x}",
    {maxNativeZoom: 13, maxZoom: 18, attribution: "Relief ombré : Copyright © 2014 Esri"}).addTo(map);
const imagerie = L.tileLayer(ESRI + "World_Imagery/MapServer/tile/{z}/{y}/{x}",
    {maxZoom: 19, attribution: "Images : Esri, Vantor, Earthstar Geographics et la communauté SIG"});

const couches = new Map();
const centres = new Map();                       // point de chaque parcelle, visible à l'échelle de la province
const groupeCentres = L.layerGroup();
const proprietes = new Map();
const etat = {selection: "", voisins: new Set(), alertes: new Map(), onglet: "capteurs", generation: 0};

// Zone Z6 = province d'Al Haouz (FAO GAUL 2025), le contour de F7
const zone = L.geoJSON(null, {interactive: false, style: {color: "#1f261e", weight: 1.5, dashArray: "6 5", fill: false}})
    .addTo(map);
const parcelles = L.geoJSON(null, {
    style: feature => style(feature.properties.num_parcelle),
    onEachFeature: (feature, couche) => {
        const num = feature.properties.num_parcelle;
        couches.set(num, couche);
        couche.bindTooltip(el("span", {texte: `${num}, ${feature.properties.culture}`}), {sticky: true});
        couche.on("click", () => choisir(num));
        const centre = L.circleMarker(couche.getBounds().getCenter(), {pane: "centres", radius: 5, ...styleCentre(num)});
        centre.bindTooltip(`${num}, ${feature.properties.culture}`);
        centre.on("click", () => choisir(num));
        centres.set(num, centre);
        groupeCentres.addLayer(centre);
    },
}).addTo(map);
const groupeKrige = L.layerGroup().addTo(map);
const contexte = L.layerGroup();
const suspectes = L.layerGroup();
const reperes = L.layerGroup().addTo(map);          // un rond par parcelle en alerte, visible à l'échelle de la zone
L.control.layers({"Relief ombré (Esri)": relief, "Imagerie (Esri)": imagerie}, {
    "Zone Z6 : province d’Al Haouz": zone,
    "Parcelles": parcelles,
    "Carte krigée du mois (F12)": groupeKrige,
    "Contexte MODIS par pixels, même mois": contexte,
    "Cultures suspectes (F10)": suspectes,
    "Repères des alertes": reperes,
}, {collapsed: matchMedia("(max-width: 1279px)").matches}).addTo(map);

function style(num) {
    const resultat = {...BASE};
    const alerte = etat.alertes.get(num);
    if (alerte) {
        const couleur = ALERTES[alerte.type]?.couleur || "#a1261c";
        Object.assign(resultat, {color: couleur, fillColor: couleur, weight: 3, fillOpacity: .55});
    }
    if (etat.voisins.has(num)) Object.assign(resultat, {color: "#0d6a78", weight: 3, dashArray: "5 3"});
    if (num === etat.selection) Object.assign(resultat, {color: "#1d2a2e", weight: 4, dashArray: null});
    return resultat;
}
function styleCentre(num) {
    const alerte = etat.alertes.get(num);
    const marquee = num === etat.selection || etat.voisins.has(num);
    return {color: etat.voisins.has(num) && num !== etat.selection ? "#0d6a78" : "#1d2a2e", weight: marquee ? 3 : 1.2,
            fillColor: alerte ? (ALERTES[alerte.type]?.couleur || "#a1261c") : "#f2dc5c", fillOpacity: .95};
}
function majCentres() {
    const voir = map.getZoom() < ZOOM_POLYGONES && map.hasLayer(parcelles);
    if (voir && !map.hasLayer(groupeCentres)) groupeCentres.addTo(map);
    if (!voir && map.hasLayer(groupeCentres)) groupeCentres.remove();
}
const marques = new Map();
function restyler(num) {
    const couche = couches.get(num);
    if (!couche) return;
    couche.setStyle(style(num));
    centres.get(num)?.setStyle(styleCentre(num)).setRadius(num === etat.selection ? 7 : 5);
    if (num === etat.selection) centres.get(num)?.bringToFront();
    const alerte = etat.alertes.get(num);
    let marque = marques.get(num);
    if (!alerte) {
        if (marque) reperes.removeLayer(marque);
        marques.delete(num);
        return;
    }
    const couleur = ALERTES[alerte.type]?.couleur || "#a1261c";
    if (!marque) {
        marque = L.circleMarker(couche.getBounds().getCenter(), {pane: "reperes", radius: 7, weight: 2, color: "#fff",
                                                                 fillOpacity: .95});
        marque.bindTooltip(() => `${num} : ${libelleAlerte(etat.alertes.get(num)?.type).toLowerCase()}`);
        marque.on("click", () => choisir(num));
        marques.set(num, marque);
        reperes.addLayer(marque);
    }
    marque.setStyle({fillColor: couleur});
}

function boutonParcelle(num) {
    const bouton = el("button", {type: "button", classe: "num", texte: num});
    bouton.addEventListener("click", () => choisir(num, {centrer: true}));
    return bouton;
}

/* ---------- Sélection d'une parcelle et onglets F8 / F9 ---------- */

function choisir(num, {centrer = false} = {}) {
    if (!couches.has(num)) num = "";
    const avant = [etat.selection, ...etat.voisins];
    etat.selection = num;
    etat.voisins = new Set();
    for (const n of [...avant, num]) if (n) restyler(n);
    $("parcelle").value = num;
    $("voisins").replaceChildren();
    $("etat-voisins").textContent = "";
    history.replaceState(null, "", num ? "#" + num : location.pathname);
    const couche = couches.get(num);
    if (couche && map.hasLayer(parcelles)) {
        couche.bringToFront();
        if (centrer && !map.getBounds().contains(couche.getBounds())) map.panTo(couche.getBounds().getCenter());
    }
    afficherFiche();
    chargerOnglet();
}

function afficherFiche() {
    const p = proprietes.get(etat.selection);
    $("fiche").textContent = p
        ? `${p.culture}, ${nombre(p.superficie_ha, 2)} ha, à ${nombre(p.altitude_m, 0)} m d’altitude ; ` +
          (p.origine === "satellite" ? "numérisée sur les images Sentinel-2." : "parcelle relevée sur le terrain.")
        : "Cliquez une parcelle sur la carte ou choisissez-la dans la liste.";
    afficherAlerteParcelle();
}

function afficherAlerteParcelle() {
    const alerte = etat.alertes.get(etat.selection);
    const boite = $("alerte-parcelle");
    boite.hidden = !alerte;
    if (!alerte) return;
    boite.dataset.type = alerte.type;
    boite.textContent = `${libelleAlerte(alerte.type)} : ${detailAlerte(alerte)}, ${instantLong(Date.parse(alerte.ts))}`;
}

const ONGLETS = ["capteurs", "series"];
function activerOnglet(nom, focus = false) {
    etat.onglet = nom;
    for (const n of ONGLETS) {
        const onglet = $("onglet-" + n);
        const actif = n === nom;
        onglet.setAttribute("aria-selected", String(actif));
        onglet.tabIndex = actif ? 0 : -1;
        $("vue-" + n).hidden = !actif;
        if (actif && focus) onglet.focus();
    }
    chargerOnglet();
}

function chargerOnglet() {
    const jeton = ++etat.generation;
    const vue = $("vue-" + etat.onglet);
    if (!etat.selection) {
        vue.replaceChildren(message("Aucune parcelle choisie."));
        return;
    }
    (etat.onglet === "capteurs" ? chargerCapteurs : chargerSeries)(etat.selection, vue, jeton);
}

/* F8 : tuiles des dernières valeurs, courbes 24 h (moyenne 5 min et bande min-max), brut Cassandra. */
async function chargerCapteurs(num, vue, jeton) {
    vue.replaceChildren(message("Lecture des capteurs…"));
    let d;
    try {
        d = await lire(`/api/capteurs/${encodeURIComponent(num)}`);
    } catch (erreur) {
        if (jeton === etat.generation) vue.replaceChildren(message(erreur.message, "erreur"), lectureBrute(num));
        return;
    }
    if (jeton !== etat.generation) return;
    const mesures = (d.observations || []).map(o => ({...o, t: Date.parse(o.time)})).filter(o => Number.isFinite(o.t));
    const derniere = Date.parse(d.horodatage) || (mesures.length ? Math.max(...mesures.map(o => o.t)) : NaN);
    const releve = el("dl", {classe: "releve"}, ...Object.entries(CAPTEURS).map(([code, c]) =>
        el("div", {}, el("dt", {texte: c.libelle}),
           el("dd", {texte: `${nombre(Number(d.dernieres?.[code]), c.decimales)} ${c.unite}`}))));
    const largeur = largeurDe(vue);
    const courbes = Object.entries(CAPTEURS).map(([code, c]) => {
        const lignes = mesures.filter(o => o.capteur === code);
        return courbe({titre: `${c.libelle} (${c.unite})`, decimales: c.decimales, largeur, series: [{
            couleur: c.couleur, trou: 20 * 60000,
            points: lignes.map(o => ({t: o.t, v: o.moy})),
            bande: lignes.map(o => ({t: o.t, bas: o.mini, haut: o.maxi}))}]});
    });
    vue.replaceChildren(releve,
        message(`Dernière mesure le ${instantLong(derniere)}. Courbes des 24 dernières heures : moyenne sur 5 min et bande min–max.`),
        ...courbes, source(d.source), lectureBrute(num));
}

function lectureBrute(num) {
    const choix = el("select", {"aria-label": "Capteur lu dans Cassandra"},
        ...Object.entries(CAPTEURS).map(([code, c]) => new Option(c.libelle, code)));
    const bouton = el("button", {type: "button", texte: "Brut à la minute (Cassandra)"});
    const sortie = el("div", {classe: "bloc-brut", "aria-live": "polite"});
    bouton.addEventListener("click", async () => {
        const capteur = choix.value;
        const c = CAPTEURS[capteur];
        const depart = performance.now();
        bouton.disabled = true;
        sortie.replaceChildren(message("Lecture des partitions (num_parcelle, jour)…"));
        try {
            const d = await lire(`/api/capteurs/${encodeURIComponent(num)}/brut?capteur=${capteur}`);
            const duree = performance.now() - depart;
            if (num !== etat.selection) return;
            const valides = d.observations.filter(o => o.qualite === "ok");
            const ecartees = d.observations.length - valides.length;
            sortie.replaceChildren(
                courbe({titre: `${c.libelle} (${c.unite}), brut`, decimales: c.decimales, largeur: largeurDe(sortie),
                        series: [{couleur: c.couleur, trou: 5 * 60000,
                                  points: valides.map(o => ({t: Date.parse(o.time), v: o.valeur}))}]}),
                source(`${d.source} ; ${d.observations.length} lignes en ${nombre(duree, 0)} ms, aller-retour complet` +
                       (ecartees ? ` ; ${ecartees} valeurs hors plage non tracées` : "")));
        } catch (erreur) {
            if (num === etat.selection) sortie.replaceChildren(message(erreur.message, "erreur"));
        } finally {
            bouton.disabled = false;
        }
    });
    return el("div", {classe: "bloc-brut"}, el("div", {classe: "ligne"}, choix, bouton), sortie);
}

/* F9 : NDVI et LST de la parcelle contre la moyenne des autres parcelles de la même culture. */
async function chargerSeries(num, vue, jeton) {
    vue.replaceChildren(message("Lecture des séries satellite…"));
    let d;
    try {
        d = await lire(`/api/series/${encodeURIComponent(num)}`);
    } catch (erreur) {
        if (jeton === etat.generation) vue.replaceChildren(message(erreur.message, "erreur"));
        return;
    }
    if (jeton !== etat.generation) return;
    const propres = d.observations.map(o => ({...o, t: Date.parse(o.time)}));
    const pairs = d.culture_moyenne.map(o => ({...o, t: Date.parse(o.time)}));
    const serie = (lignes, champ) => lignes.filter(o => Number.isFinite(o[champ])).map(o => ({t: o.t, v: o[champ]}));
    const largeur = largeurDe(vue);
    const moyenne = `Moyenne ${d.culture}`;
    const sources = {};
    for (const o of propres) {
        if (Number.isFinite(o.lst_c)) sources[o.source_lst || "?"] = (sources[o.source_lst || "?"] || 0) + 1;
    }
    vue.replaceChildren(
        courbe({titre: "NDVI Sentinel-2", decimales: 2, largeur, series: [
            {libelle: "Parcelle", couleur: "#5f7426", trou: 45 * JOUR, points: serie(propres, "ndvi_moy")},
            {libelle: moyenne, couleur: "#56666a", pointille: true, trou: 30 * JOUR, points: serie(pairs, "ndvi_moy")}]}),
        courbe({titre: "LST diurne (°C)", decimales: 1, largeur, series: [
            {libelle: "Parcelle", couleur: "#b0472b", trou: 24 * JOUR, points: serie(propres, "lst_c")},
            {libelle: moyenne, couleur: "#56666a", pointille: true, trou: 30 * JOUR, points: serie(pairs, "lst_c")}]}),
        message(`${serie(propres, "ndvi_moy").length} dates NDVI (au moins 50 % de pixels valides). LST : ` +
                (Object.entries(sources).map(([nom, n]) => `${n} ${SOURCES_LST[nom] || nom}`).join(", ") || "aucune") +
                ". Moyenne de la culture par pas de 10 jours, sans la parcelle."),
        source(d.source));
}

/* ---------- F10 : similarité phénologique et cultures suspectes ---------- */

$("similaires").addEventListener("click", async () => {
    const num = etat.selection;
    const campagne = $("campagne").value;
    if (!num) {
        $("etat-voisins").textContent = "Choisissez d'abord une parcelle.";
        return;
    }
    $("etat-voisins").textContent = "Recherche des 10 profils les plus proches…";
    $("voisins").replaceChildren();
    const depart = performance.now();
    try {
        const d = await lire(`/api/similaires/${encodeURIComponent(num)}?campagne=${campagne}`);
        const duree = performance.now() - depart;
        if (num !== etat.selection) return;
        const anciens = [...etat.voisins];
        etat.voisins = new Set(d.voisins.map(v => v.num_parcelle));
        for (const n of [...anciens, ...etat.voisins]) restyler(n);
        const culture = proprietes.get(num)?.culture;
        $("voisins").replaceChildren(...d.voisins.map(v => el("li", {}, boutonParcelle(v.num_parcelle),
            el("span", {classe: v.culture === culture ? "meme" : null, texte: v.culture}),
            el("span", {classe: "chiffre discret", texte: "distance " + nombre(v.distance, 3)}))));
        const memes = d.voisins.filter(v => v.culture === culture).length;
        $("etat-voisins").textContent = `${memes} voisins sur ${d.voisins.length} déclarent « ${culture} ». ` +
            `Point ${d.point}, réponse en ${nombre(duree, 0)} ms (${d.source}).`;
    } catch (erreur) {
        if (num === etat.selection) $("etat-voisins").textContent = erreur.message;
    }
});

suspectes.on("add", async () => {
    $("case-suspectes").checked = true;
    $("suspectes").replaceChildren(message("Lecture du contrôle de culture…"));
    let d;
    try {
        d = await lire("/api/suspectes");
    } catch (erreur) {
        $("suspectes").replaceChildren(message(erreur.message, "erreur"));
        return;
    }
    if (map.hasLayer(suspectes)) dessinerSuspectes(d);
});
suspectes.on("remove", () => {
    $("case-suspectes").checked = false;
    suspectes.clearLayers();
    $("suspectes").replaceChildren();
});
$("case-suspectes").addEventListener("change", e => e.target.checked ? suspectes.addTo(map) : suspectes.remove());

function dessinerSuspectes(d) {
    suspectes.clearLayers();
    const parParcelle = new Map();
    for (const s of d.suspectes) {
        if (!parParcelle.has(s.num_parcelle)) parParcelle.set(s.num_parcelle, []);
        parParcelle.get(s.num_parcelle).push(s);
    }
    for (const num of parParcelle.keys()) {
        const couche = couches.get(num);
        if (couche) {
            L.geoJSON(couche.feature, {pane: "suspectes", interactive: false,
                                       style: {color: "#a3221b", weight: 3, dashArray: "2 4", fill: false}}).addTo(suspectes);
        }
    }
    const lignes = [...parParcelle].sort((a, b) => a[0].localeCompare(b[0])).map(([num, liste]) => el("li", {},
        boutonParcelle(num),
        el("span", {texte: `déclarée ${liste[0].culture}, profil de ` + liste.map(s =>
            `${s.culture_majoritaire} (${s.votes}/${s.voisins} voisins, ${s.campagne})`).join(" ; ")})));
    const accord = Object.entries(d.accord || {}).map(([culture, a]) => el("tr", {},
        el("th", {scope: "row", texte: culture}),
        el("td", {classe: "chiffre", texte: `${a.accord}/${a.evalues}`}),
        el("td", {classe: "chiffre", texte: nombre(100 * a.taux, 0) + " %"})));
    const table = el("table", {classe: "table"},
        el("caption", {texte: "Accord du vote des 10 plus proches voisins avec la culture déclarée"}),
        el("thead", {}, el("tr", {}, el("th", {scope: "col", texte: "Culture"}),
                            el("th", {scope: "col", classe: "chiffre", texte: "Accord"}),
                            el("th", {scope: "col", classe: "chiffre", texte: "Taux"}))),
        el("tbody", {}, ...accord));
    $("suspectes").replaceChildren(
        message(`${parParcelle.size} parcelles suspectes (${d.suspectes.length} profils sur ${d.profils} comparés), ` +
                `requête Qdrant médiane de ${nombre(d.requete_ms_mediane, 1)} ms.`),
        el("ol", {classe: "liste"}, ...lignes),
        table,
        d.suggestions?.length ? message(`${d.suggestions.length} profils déclarés « Autre » ont une culture probable.`) : null,
        source(d.source));
}

/* ---------- Alertes : liste Valkey alertes:recentes puis flux SSE ---------- */

const alertesVues = new Set();
const libelleAlerte = type => ALERTES[type]?.libelle || String(type).replaceAll("_", " ");
function detailAlerte(a) {
    const capteur = (CAPTEURS[a.capteur]?.libelle || a.capteur || "capteur").toLowerCase();
    switch (a.type) {
        case "gel":
            return a.debut_froid ? `sous 0 °C depuis ${instant(Date.parse(a.debut_froid))}` : "2 h sous 0 °C";
        case "stress_hydrique":
            return `humidité ${nombre(a.valeur, 1)} % sous le seuil de ${nombre(a.seuil, 0)} % (${a.culture || "culture inconnue"})`;
        case "capteur_muet":
            return a.en_cours ? `aucune mesure « ${capteur} » depuis plus de 30 min`
                : `aucune mesure « ${capteur} » pendant ${a.silence_min} min`;
        default:
            return "";
    }
}

function recevoirAlerte(a, {direct = false, colorer = true} = {}) {
    if (!a?.num_parcelle || alertesVues.has(a.id_message)) return;
    alertesVues.add(a.id_message);
    if (colorer) {
        const precedente = etat.alertes.get(a.num_parcelle);
        if (!precedente || Date.parse(a.ts) >= Date.parse(precedente.ts)) etat.alertes.set(a.num_parcelle, a);
        restyler(a.num_parcelle);
    }
    const ligne = el("li", {"data-type": a.type},
        el("strong", {classe: "type", texte: libelleAlerte(a.type)}), boutonParcelle(a.num_parcelle),
        el("time", {datetime: a.ts, texte: instant(Date.parse(a.ts))}), el("span", {classe: "detail", texte: detailAlerte(a)}));
    const liste = $("alertes");
    if (direct) {
        liste.prepend(ligne);
        ligne.classList.add("nouvelle");
        signaler(a.num_parcelle);
    } else {
        liste.append(ligne);
    }
    while (liste.children.length > 80) liste.lastElementChild.remove();
    if (a.num_parcelle === etat.selection) {
        afficherAlerteParcelle();
        if (direct && etat.onglet === "capteurs") chargerOnglet();
    }
}

function signaler(num) {
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    for (const chemin of [couches.get(num)?.getElement(), marques.get(num)?.getElement()]) {
        if (!chemin) continue;
        chemin.classList.remove("signal");
        void chemin.getBoundingClientRect();
        chemin.classList.add("signal");
    }
}

async function chargerAlertes() {
    try {
        const d = await lire("/api/alertes");
        const horloge = Math.max(...d.alertes.map(a => Date.parse(a.ts)).filter(Number.isFinite));
        // À l'ouverture, seules les alertes des 24 h précédant la plus récente colorent la carte.
        for (const a of d.alertes) recevoirAlerte(a, {colorer: Date.parse(a.ts) >= horloge - JOUR});
    } catch {
        /* Valkey arrêté : l'état du flux le signale dans la barre */
    }
}

let fluxAlertes = null;
function ecouterAlertes() {
    const statut = $("etat-flux");
    fluxAlertes = new EventSource("/api/alertes/stream");
    fluxAlertes.onopen = () => {
        statut.dataset.etat = "ouvert";
        statut.textContent = "Flux d'alertes connecté";
    };
    fluxAlertes.onmessage = evenement => {
        try {
            recevoirAlerte(JSON.parse(evenement.data), {direct: true});
        } catch {
            /* message illisible ignoré */
        }
    };
    fluxAlertes.onerror = () => {
        if (fluxAlertes.readyState === EventSource.CLOSED) {
            statut.dataset.etat = "coupe";
            statut.textContent = "Flux d'alertes indisponible";
            setTimeout(ecouterAlertes, 30000);
        } else {
            statut.dataset.etat = "attente";
            statut.textContent = "Flux d'alertes : reconnexion…";
        }
    };
}

$("effacer-alertes").addEventListener("click", () => {
    const nums = [...etat.alertes.keys()];
    etat.alertes.clear();
    nums.forEach(restyler);
    afficherAlerteParcelle();
});

/* ---------- F12 : cartes krigées mensuelles ---------- */

let cartes = [];
let indice = 0;
let lecture = null;
let image = null;
let minuterieVariantes = null;
let contexteParMois = new Map();
const urlCarte = (mois, fichier) => `/api/krigeage/Z6/${mois}/${fichier}`;

function preparerCartes(m) {
    cartes = m.cartes || [];
    contexteParMois = new Map((m.province || []).map(p => [p.mois, p]));
    $("regle").textContent = m.regle ? m.regle + "." : "";
    $("source-parametres").textContent = "Paramètres : " + m.source;
    if (!cartes.length || !m.bounds) {
        $("parametres").textContent = "Aucune carte krigée : lancer scripts/cartes_zone.py après le calcul des variogrammes (M4).";
        return;
    }
    $("degrade").style.background = `linear-gradient(90deg, ${(m.rampe || []).join(", ")})`;
    dessinerBandes(m.rampe || []);
    const derniere = cartes.at(-1).mois;
    image = L.imageOverlay(urlCarte(derniere, "temperature.png"), m.bounds,
                           {pane: "krigeage", opacity: .78, interactive: false, alt: ""}).addTo(groupeKrige);
    $("mois").max = String(cartes.length - 1);
    $("mois").disabled = false;
    $("lecture").disabled = cartes.length < 2;
    afficherMois(cartes.length - 1);
    fetch(urlCarte(derniere, "temperature.png"), {method: "HEAD"})
        .then(r => { $("source-images").textContent = "Images : " + (r.headers.get("X-Source") || "inconnue"); })
        .catch(() => {});
}

function afficherMois(i) {
    const c = cartes[i];
    if (!c) return;
    indice = i;
    const libelle = fmtMois.format(debutMois(c.mois));
    $("mois").value = String(i);
    $("mois").setAttribute("aria-valuetext", libelle);
    $("date-carte").textContent = libelle;
    image.setUrl(urlCarte(c.mois, "temperature.png"));
    image.getElement()?.setAttribute("alt", `LST diurne krigée de la zone Z6, ${libelle}`);
    $("vmin").textContent = nombre(c.min_c) + " °C";
    $("vmax").textContent = nombre(c.max_c) + " °C";
    const termes = [["Variante cartographiée", nomModele(c.modele, c.methode)],
        ...(Number.isFinite(c.portee_m)
            ? [["Portée", `${nombre(km(c.portee_m), 2)} km`], ["Palier", `${nombre(c.palier, 2)} °C²`]]
            : [["Pente", `${nombre(c.pente, 4)} °C²/km`]]),
        ["Pépite", `${petit(c.pepite)} °C²`],
        ["RMSE au point, en blocs", `${nombre(c.rmse, 2)} et ${nombre(c.rmse_blocs, 2)} °C`],
        ["RMSSE au point, en blocs", `${nombre(c.rmsse, 2)} et ${nombre(c.rmsse_blocs, 2)}`],
        ["Moyenne de la carte", `${nombre(c.moyenne_c)} °C`],
        ["Parcelles observées", String(c.n_obs ?? "—")]];
    $("parametres").replaceChildren(...termes.map(([terme, valeur]) =>
        el("div", {}, el("dt", {texte: terme}), el("dd", {texte: valeur}))));
    for (const [id, fichier] of [["lien-tif", "temperature.tif"], ["lien-incertitude", "incertitude.tif"]]) {
        const lien = $(id);
        lien.href = urlCarte(c.mois, fichier);
        lien.download = `Z6_${c.mois}_${fichier}`;
        lien.hidden = false;
    }
    $("meilleur").textContent = c.admissible === false
        ? "Aucune variante admissible ce mois (RMSSE hors de 0,7–1,3 au point ou en blocs) : la carte utilise la variante classée première."
        : `Variante retenue par la règle de choix, parmi ${c.admissibles ?? "—"} variantes admissibles sur 12.`;
    majContexte();
    dessinerPortees();
    if ($("variantes").open) planifierVariantes();
}

/* Ruban F12 : une bande par mois, teintée par la moyenne de sa carte krigée sur la rampe des cartes. */
function couleurRampe(rampe, t) {
    const rgb = rampe.map(h => [1, 3, 5].map(i => parseInt(String(h).slice(i, i + 2), 16)));
    if (!rgb.length || rgb.some(c => c.some(Number.isNaN))) return "#c8d1cf";
    if (rgb.length === 1) return `rgb(${rgb[0].join(", ")})`;
    const x = Math.min(Math.max(t, 0), 1) * (rgb.length - 1);
    const i = Math.min(Math.floor(x), rgb.length - 2);
    return `rgb(${rgb[i].map((v, k) => Math.round(v + (rgb[i + 1][k] - v) * (x - i))).join(", ")})`;
}
const moyenneCarte = c => Number.isFinite(c.moyenne_c) ? c.moyenne_c : (c.min_c + c.max_c) / 2;
function dessinerBandes(rampe) {
    const valeurs = cartes.map(moyenneCarte);
    const finies = valeurs.filter(Number.isFinite);
    const bas = Math.min(...finies), haut = Math.max(...finies);
    $("ruban").style.setProperty("--n", String(cartes.length));
    $("bandes").replaceChildren(...cartes.map((c, i) => el("span", {
        classe: i && c.mois.endsWith("-01") ? "janvier" : null,
        style: Number.isFinite(valeurs[i]) ? `background: ${couleurRampe(rampe, (valeurs[i] - bas) / ((haut - bas) || 1))}` : null})));
    $("annees").replaceChildren(...cartes.flatMap((c, i) => i === 0 || c.mois.endsWith("-01")
        ? [el("span", {style: `left: ${(100 * i / cartes.length).toFixed(3)}%`, texte: c.mois.slice(0, 4)})] : []));
}
$("mois").addEventListener("mousemove", evenement => {
    const cadre = evenement.target.getBoundingClientRect();
    const c = cartes[Math.min(cartes.length - 1, Math.max(0, Math.floor((evenement.clientX - cadre.left) / cadre.width * cartes.length)))];
    if (c) evenement.target.title = `${fmtMois.format(debutMois(c.mois))} : moyenne ${nombre(moyenneCarte(c))} °C, ` +
                                    `de ${nombre(c.min_c)} à ${nombre(c.max_c)} °C`;
});

function majContexte() {
    contexte.clearLayers();
    const c = cartes[indice];
    const p = c && contexteParMois.get(c.mois);
    if (p) {
        L.imageOverlay(`/static/province/${p.mois}/temperature.png`, p.bounds,
                       {pane: "contexte", opacity: .6, interactive: false, alt: ""}).addTo(contexte);
    }
    $("etat-contexte").textContent = !map.hasLayer(contexte) ? ""
        : p ? `Contexte MODIS par pixels : portée ${nombre(p.portee_km, 1)} km` : "Pas de carte MODIS par pixels pour ce mois";
}
contexte.on("add remove", majContexte);

function dessinerPortees() {
    if (!cartes.length) return;
    // Portée de la variante retenue chaque mois ; le modèle linéaire n'en a pas (mois absent de la courbe).
    const points = cartes.map((c, i) => ({t: debutMois(c.mois) + 14 * JOUR, v: km(c.portee_m), i}))
        .filter(p => Number.isFinite(p.v));
    $("portees").replaceChildren(courbe({
        titre: "Portée de la variante cartographiée, mois par mois (km) ; vide quand le modèle retenu est linéaire, "
            + "donc sans portée. Cliquer la courbe pour changer de mois", decimales: 1,
        largeur: largeurDe($("portees")), hauteur: 96, marqueur: debutMois(cartes[indice].mois) + 14 * JOUR,
        series: [{couleur: "#56651f", trou: 40 * JOUR, points, ronds: true}],
        surChoix: point => afficherMois(point.i)}));
}

function planifierVariantes() {
    clearTimeout(minuterieVariantes);
    minuterieVariantes = setTimeout(chargerVariantes, 250);
}

async function chargerVariantes() {
    const c = cartes[indice];
    if (!c) return;
    const boite = $("table-variantes");
    try {
        const d = await lire(`/api/krigeage/Z6/${c.mois}`);
        if (cartes[indice]?.mois !== c.mois) return;
        const lignes = (d.variantes || []).map(v => el("tr", {classe: v.modele === d.modele && v.methode === d.methode ? "retenue" : null},
            el("td", {classe: "chiffre", texte: String(v.rang)}),
            el("td", {texte: nomModele(v.modele, v.methode)}),
            el("td", {classe: "chiffre", texte: nombre(km(v.portee_m), 2)}),
            el("td", {classe: "chiffre", texte: nombre(v.rmse, 3)}),
            el("td", {classe: "chiffre", texte: nombre(v.rmse_blocs, 3)}),
            el("td", {classe: "chiffre", texte: nombre(v.rmsse, 3)}),
            el("td", {classe: "chiffre", texte: nombre(v.rmsse_blocs, 3)}),
            el("td", {texte: v.admissible ? "oui" : "non"})));
        boite.replaceChildren(lignes.length
            ? el("table", {classe: "table"},
                 el("caption", {texte: `Validation croisée au point et en 4 blocs, ${fmtMois.format(debutMois(c.mois))} ` +
                                       "(variante cartographiée en surbrillance)"}),
                 el("thead", {}, el("tr", {}, ...["Rang", "Variante", "Portée (km)", "RMSE (°C)", "RMSE blocs (°C)", "RMSSE",
                                                  "RMSSE blocs", "Admissible"].map((t, k) =>
                     el("th", {scope: "col", classe: k !== 1 && k !== 7 ? "chiffre" : null, texte: t})))),
                 el("tbody", {}, ...lignes))
            : message("Les 12 variantes ne sont servies que par TimescaleDB (pile arrêtée)."),
            source(d.source_parametres));
    } catch (erreur) {
        boite.replaceChildren(message(erreur.message, "erreur"));
    }
}

$("mois").addEventListener("input", e => afficherMois(Number(e.target.value)));
$("variantes").addEventListener("toggle", () => { if ($("variantes").open) planifierVariantes(); });
$("lecture").addEventListener("click", () => {
    if (lecture) {
        clearInterval(lecture);
        lecture = null;
    } else if (cartes.length > 1) {
        lecture = setInterval(() => {
            const suivant = (indice + 1) % cartes.length;
            afficherMois(suivant);
            new Image().src = urlCarte(cartes[(suivant + 1) % cartes.length].mois, "temperature.png");
        }, 900);
    }
    $("lecture").textContent = lecture ? "Pause" : "Lire";
    $("lecture").setAttribute("aria-pressed", String(Boolean(lecture)));
});
let minuterieTaille = null;
addEventListener("resize", () => {
    clearTimeout(minuterieTaille);
    minuterieTaille = setTimeout(dessinerPortees, 200);
});

/* ---------- Courbes SVG (axes, trous de série, bande, lecture au survol) ---------- */

function pasRond(brut) {
    const puissance = 10 ** Math.floor(Math.log10(brut));
    const r = brut / puissance;
    return (r <= 1 ? 1 : r <= 2 ? 2 : r <= 2.5 ? 2.5 : r <= 5 ? 5 : 10) * puissance;
}

function graduations(min, max, intervalles) {
    if (!(max > min)) {
        const marge = Math.abs(min) * .1 || 1;
        min -= marge;
        max += marge;
    }
    const pas = pasRond((max - min) / intervalles);
    const bas = Math.floor(min / pas) * pas;
    const haut = Math.ceil(max / pas) * pas;
    const valeurs = [];
    for (let k = 0; bas + k * pas <= haut + pas / 1e6; k++) valeurs.push(bas + k * pas);
    const decimales = (pas.toFixed(6).replace(/0+$/, "").split(".")[1] || "").length;
    return {bas, haut, valeurs, decimales};
}

function graduationsTemps(t0, t1) {
    const etendue = t1 - t0;
    const marques = [];
    if (etendue <= 3 * JOUR) {
        const pas = (etendue <= 1.5 * JOUR ? 6 : 12) * 3600000;
        for (let t = Math.ceil(t0 / pas) * pas; t <= t1; t += pas) {
            const heure = new Date(t).getUTCHours();
            marques.push({t, libelle: heure === 0 ? fmtJourCourt.format(t) : `${heure} h`});
        }
    } else if (etendue <= 400 * JOUR) {
        const debut = new Date(t0);
        for (let k = 0; ; k++) {
            const t = Date.UTC(debut.getUTCFullYear(), debut.getUTCMonth() + k, 1);
            if (t > t1) break;
            if (t >= t0) marques.push({t, libelle: fmtMoisCourt.format(t)});
        }
    } else {
        const pasAns = etendue > 12 * 365 * JOUR ? 2 : 1;
        for (let annee = new Date(t0).getUTCFullYear(); ; annee++) {
            const t = Date.UTC(annee, 0, 1);
            if (t > t1) break;
            if (t >= t0 && annee % pasAns === 0) marques.push({t, libelle: String(annee)});
        }
    }
    return marques;
}

function indexPlusProche(points, t) {
    if (!points.length) return -1;
    let bas = 0;
    let haut = points.length - 1;
    while (haut - bas > 1) {
        const milieu = (bas + haut) >> 1;
        if (points[milieu].t < t) bas = milieu;
        else haut = milieu;
    }
    return Math.abs(points[bas].t - t) <= Math.abs(points[haut].t - t) ? bas : haut;
}

function tracer(points, trou, X, Y) {
    return points.map((p, i) => (i && p.t - points[i - 1].t <= trou ? "L" : "M") + X(p.t).toFixed(1) + " " + Y(p.v).toFixed(1)).join("");
}

function tracerBande(bande, trou, X, Y) {
    const tri = bande.filter(b => Number.isFinite(b.t) && Number.isFinite(b.bas) && Number.isFinite(b.haut)).sort((a, b) => a.t - b.t);
    const morceaux = [[]];
    tri.forEach((b, i) => {
        if (i && b.t - tri[i - 1].t > trou) morceaux.push([]);
        morceaux.at(-1).push(b);
    });
    return morceaux.filter(m => m.length > 1).map(m =>
        "M" + m.map(b => `${X(b.t).toFixed(1)} ${Y(b.haut).toFixed(1)}`).join("L") + "L" +
        [...m].reverse().map(b => `${X(b.t).toFixed(1)} ${Y(b.bas).toFixed(1)}`).join("L") + "Z").join("");
}

const isoles = (points, trou) => points.filter((p, i) =>
    !(i > 0 && p.t - points[i - 1].t <= trou) && !(i < points.length - 1 && points[i + 1].t - p.t <= trou));

function courbe({titre, series, decimales = 1, largeur = 360, hauteur = 130, marqueur = null, surChoix = null}) {
    const figure = el("figure", {classe: "courbe"});
    figure.append(el("figcaption", {}, el("strong", {texte: titre}), ...series.filter(s => s.libelle).map(s => {
        const cle = el("span", {classe: "cle" + (s.pointille ? " tirets" : ""), texte: s.libelle});
        cle.style.setProperty("--c", s.couleur);
        return cle;
    })));
    const toutes = series.map(s => ({...s, trou: s.trou ?? Infinity,
        points: s.points.filter(p => Number.isFinite(p.t) && Number.isFinite(p.v)).sort((a, b) => a.t - b.t)}));
    const temps = toutes.flatMap(s => s.points.map(p => p.t));
    if (!temps.length) {
        figure.append(message("Aucune donnée sur la période."));
        return figure;
    }
    const valeurs = toutes.flatMap(s => [...s.points.map(p => p.v),
        ...(s.bande || []).flatMap(b => [b.bas, b.haut]).filter(Number.isFinite)]);
    let t0 = Math.min(...temps);
    let t1 = Math.max(...temps);
    if (t1 === t0) {
        t0 -= JOUR / 2;
        t1 += JOUR / 2;
    }
    const [G, D, H, B] = [38, 8, 6, 16];
    const y = graduations(Math.min(...valeurs), Math.max(...valeurs), hauteur < 110 ? 2 : 4);
    const X = t => G + (largeur - G - D) * (t - t0) / (t1 - t0);
    const Y = v => H + (hauteur - H - B) * (y.haut - v) / (y.haut - y.bas);
    const dessin = svg("svg", {viewBox: `0 0 ${largeur} ${hauteur}`, role: "img",
        "aria-label": `${titre} : ${temps.length} valeurs, du ${fmtJour.format(t0)} au ${fmtJour.format(t1)}`});
    const grille = svg("g", {class: "grille"});
    const axe = svg("g", {class: "axe"});
    for (const v of y.valeurs) {
        grille.append(svg("line", {x1: G, x2: largeur - D, y1: Y(v), y2: Y(v)}));
        const texte = svg("text", {x: G - 5, y: Y(v) + 3.5, "text-anchor": "end"});
        texte.textContent = nombre(v, y.decimales);
        axe.append(texte);
    }
    for (const m of graduationsTemps(t0, t1)) {
        grille.append(svg("line", {x1: X(m.t), x2: X(m.t), y1: H, y2: hauteur - B}));
        const texte = svg("text", {x: X(m.t), y: hauteur - 3, "text-anchor": "middle"});
        texte.textContent = m.libelle;
        axe.append(texte);
    }
    dessin.append(grille, axe);
    for (const s of toutes) {
        if (s.bande?.length) dessin.append(svg("path", {d: tracerBande(s.bande, s.trou, X, Y), fill: s.couleur, "fill-opacity": .16}));
        dessin.append(svg("path", {d: tracer(s.points, s.trou, X, Y), fill: "none", stroke: s.couleur, "stroke-width": 1.6,
                                   "stroke-dasharray": s.pointille ? "4 3" : "none", "stroke-linejoin": "round"}));
        for (const p of s.ronds ? s.points : isoles(s.points, s.trou)) {
            dessin.append(svg("circle", {cx: X(p.t), cy: Y(p.v), r: s.ronds ? 2.2 : 1.8, fill: s.couleur}));
        }
    }
    if (Number.isFinite(marqueur)) {
        dessin.append(svg("line", {class: "marqueur", x1: X(marqueur), x2: X(marqueur), y1: H, y2: hauteur - B}));
        const p = toutes[0].points[indexPlusProche(toutes[0].points, marqueur)];
        if (p) dessin.append(svg("circle", {cx: X(p.t), cy: Y(p.v), r: 4, fill: "#fff", stroke: toutes[0].couleur, "stroke-width": 2}));
    }
    const lecture = el("p", {classe: "lecture", "aria-hidden": "true"});
    const regle = svg("line", {class: "regle", y1: H, y2: hauteur - B, visibility: "hidden"});
    const surface = svg("rect", {x: G, y: H, width: largeur - G - D, height: hauteur - H - B, fill: "transparent"});
    dessin.append(regle, surface);
    const tempsSous = evenement => {
        const cadre = dessin.getBoundingClientRect();
        const x = (evenement.clientX - cadre.left) * largeur / cadre.width;
        return t0 + (x - G) / (largeur - G - D) * (t1 - t0);
    };
    const quand = t => t1 - t0 <= 3 * JOUR ? instant(t) : fmtJour.format(t);
    surface.addEventListener("pointermove", evenement => {
        const t = tempsSous(evenement);
        const reference = toutes.find(s => s.points.length).points;
        const proche = reference[indexPlusProche(reference, t)];
        const valeursLues = toutes.map(s => {
            const p = s.points[indexPlusProche(s.points, proche.t)];
            return p ? `${s.libelle ? s.libelle + " " : ""}${nombre(p.v, decimales)}` : null;
        }).filter(Boolean);
        regle.setAttribute("x1", X(proche.t));
        regle.setAttribute("x2", X(proche.t));
        regle.setAttribute("visibility", "visible");
        lecture.textContent = `${quand(proche.t)} : ${valeursLues.join(", ")}`;
    });
    surface.addEventListener("pointerleave", () => {
        regle.setAttribute("visibility", "hidden");
        lecture.textContent = "";
    });
    if (surChoix) {
        surface.style.cursor = "pointer";
        surface.addEventListener("click", evenement => {
            const p = toutes[0].points[indexPlusProche(toutes[0].points, tempsSous(evenement))];
            if (p) surChoix(p);
        });
    }
    figure.append(dessin, lecture);
    return figure;
}

/* ---------- Démarrage ---------- */

for (const c of CAMPAGNES) $("campagne").add(new Option(c.replace("-", "–"), c));
for (const n of ONGLETS) $("onglet-" + n).addEventListener("click", () => activerOnglet(n));
$("onglets").addEventListener("keydown", evenement => {
    if (evenement.key !== "ArrowRight" && evenement.key !== "ArrowLeft") return;
    const i = ONGLETS.indexOf(etat.onglet);
    activerOnglet(ONGLETS[(i + (evenement.key === "ArrowRight" ? 1 : ONGLETS.length - 1)) % ONGLETS.length], true);
    evenement.preventDefault();
});
$("parcelle").addEventListener("change", e => choisir(e.target.value, {centrer: true}));
map.on("zoomend overlayadd overlayremove", majCentres);
addEventListener("hashchange", () => choisir(decodeURIComponent(location.hash.slice(1)), {centrer: true}));

Promise.allSettled([lire("/static/data/parcelles_z6.geojson"), lire("/static/geostat/zone_z6.geojson"), lire("/api/krigeage/Z6")])
    .then(([champs, limite, manifeste]) => {
        if (champs.status === "fulfilled") {
            const tri = [...champs.value.features].sort((a, b) =>
                a.properties.num_parcelle.localeCompare(b.properties.num_parcelle));
            for (const f of tri) {
                proprietes.set(f.properties.num_parcelle, f.properties);
                $("parcelle").add(new Option(`${f.properties.num_parcelle}, ${f.properties.culture}`, f.properties.num_parcelle));
            }
            parcelles.addData(champs.value);
            majCentres();
        } else {
            $("fiche").textContent = champs.reason.message;
        }
        if (limite.status === "fulfilled") {
            zone.addData(limite.value);
            map.fitBounds(zone.getBounds(), {padding: [10, 10]});
        }
        if (manifeste.status === "fulfilled") preparerCartes(manifeste.value);
        else $("parametres").textContent = manifeste.reason.message;
        choisir(decodeURIComponent(location.hash.slice(1)));
        chargerAlertes();
        ecouterAlertes();
    });
