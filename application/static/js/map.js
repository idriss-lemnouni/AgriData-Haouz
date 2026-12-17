"use strict";

const $ = (id) => document.getElementById(id);
const CENTRE_MAROC = [31.8, -7.1];
const EMPRISE_MAROC = [[20.77, -17.1], [35.92, -1.0]];   // [sud, ouest], [nord, est]
const EMPRISE_ZONE = [[30.8678, -8.6172], [31.6945, -7.1126]];   // province d'Al Haouz (zone Z6), [sud, ouest], [nord, est]
const ESRI = "https://server.arcgisonline.com/ArcGIS/rest/services/";
const ORIGINES = {
    initiale: "Contour historique du projet",
    satellite: "Champ vert repéré au NDVI Sentinel-2, contour contrôlé sur l’imagerie Esri",
};

function annoncer(texte, erreur = false) {
    $("message").textContent = texte;
    $("message").classList.toggle("erreur", erreur);
}

async function lire(url, options) {
    const reponse = await fetch(url, options);
    const json = await reponse.json();
    if (!reponse.ok) throw new Error(json.error || `réponse HTTP ${reponse.status}`);
    return json;
}

// F1 — Carte, fonds, échelle et coordonnées du curseur
const map = L.map("map", { maxZoom: 19 }).fitBounds(EMPRISE_MAROC);
// À l'échelle de la province, une parcelle de 3 ha ne couvre que quelques pixels : la classe zoom-faible
// épaissit son trait (style.css) pour qu'elle reste visible et cliquable.
const ajusterTrait = () => map.getContainer().classList.toggle("zoom-faible", map.getZoom() < 13);
map.on("zoomend", ajusterTrait);
ajusterTrait();
map.attributionControl.setPrefix('<a href="https://leafletjs.com">Leaflet</a>');
map.pm.setLang("fr");
L.control.scale({ imperial: false }).addTo(map);

const satellite = L.tileLayer(ESRI + "World_Imagery/MapServer/tile/{z}/{y}/{x}",
    { maxZoom: 19, attribution: "Images : Esri, Vantor, Earthstar Geographics et la communauté SIG" });

// Relief ombré Esri : aucune frontière ni aucun nom n'est dessiné dans ces tuiles
const terrain = L.tileLayer(ESRI + "World_Shaded_Relief/MapServer/tile/{z}/{y}/{x}", {
    maxZoom: 19,
    maxNativeZoom: 13,   // au-delà du niveau 13, Leaflet agrandit les tuiles
    attribution: "Relief ombré : Copyright © 2014 Esri",
});

// Fond local : papier, contour du Maroc et relief de Z6 calculé depuis le MNS Copernicus
const reliefLocal = L.layerGroup([], { attribution: "Relief : Copernicus DEM GLO-30" });
map.createPane("relief").style.zIndex = 150;
const metadonnees = lire("/static/geostat/metadata.json");
metadonnees.then((m) => L.imageOverlay("/static/geostat/" + m.relief.image, m.relief.bounds,
    { pane: "relief", interactive: false, alt: "" }).addTo(map)).catch(() => {});

const fonds = [satellite, terrain, reliefLocal];
let reseau = false;
let echecs = 0;

function choisirFond(fond) {
    for (const autre of fonds) if (autre !== fond) autre.remove();
    fond.addTo(map);
}

map.on("layeradd layerremove", (e) => {
    if (fonds.includes(e.layer)) document.body.classList.toggle("fond-local", map.hasLayer(reliefLocal));
});

function passerHorsLigne() {
    reseau = false;
    choisirFond(reliefLocal);
    annoncer("Hors ligne : fond de relief local.");
}

function testerReseau() {
    if (!navigator.onLine) return passerHorsLigne();
    const essai = new Image();
    essai.onload = () => {
        reseau = true;
        echecs = 0;
        if (map.hasLayer(reliefLocal) && !document.body.classList.contains("mode-geostat")) choisirFond(satellite);
    };
    essai.onerror = passerHorsLigne;
    essai.src = ESRI + "World_Imagery/MapServer/tile/5/13/15";
}

for (const fond of [satellite, terrain]) {
    fond.on("tileload", () => { echecs = 0; });
    fond.on("tileerror", () => { if (++echecs === 6) passerHorsLigne(); });
}
window.addEventListener("online", testerReseau);
window.addEventListener("offline", passerHorsLigne);
choisirFond(reliefLocal);
testerReseau();

map.on("mousemove", (e) => {
    const { lat, lng } = e.latlng;
    $("coordonnees").textContent = `Lat ${nombre(lat, 5)}  Lon ${nombre(lng, 5)}`;
    const [x, y] = UTM29(lat, lng);
    $("coordonnees-utm").textContent = lng < -12 || lng > -6 ? "Hors du fuseau UTM 29N"
        : `UTM 29N  X ${nombre(x, 0)} m  Y ${nombre(y, 0)} m`;
});

// Traits de repère, ignorés par les clics, le dessin et l'aimantation
const INERTE = { interactive: false, pmIgnore: true, snapIgnore: true };
const contourMaroc = L.geoJSON(null, { ...INERTE, style: { className: "contour-maroc", weight: 1.5, fill: false } }).addTo(map);
lire("/static/data/maroc.geojson").then((data) => contourMaroc.addData(data));

const cercleZone = L.geoJSON(null, { ...INERTE, style: { className: "zone-z6", weight: 2, fill: false } }).addTo(map);
const zoneChargee = lire("/static/geostat/zone_z6.geojson").then((data) => cercleZone.addData(data)).catch(() => {});
const cadrerZoneZ6 = () => map.fitBounds(cercleZone.getLayers().length ? cercleZone.getBounds()
    : EMPRISE_ZONE, { padding: [10, 10] });

// F2 — Couche parcelles : style, popup des attributs, contrôle de couches
let modeSelection = false;

function ficheParcelle(couche) {
    const p = couche.feature.properties;
    const fiche = element("div", null, "fiche");
    fiche.append(element("h3", "Parcelle " + p.num_parcelle));
    const liste = element("dl");
    const lignes = {
        Identifiant: p.id,
        Agriculteur: p.agriculteur,
        Culture: p.culture,
        Superficie: `${nombre(p.superficie_ha)} ha`,
        Production: p.production_t == null ? "Non renseignée" : `${nombre(p.production_t, 1)} t`,
        Saisie: new Date(p.date_saisie.replace(" ", "T")).toLocaleDateString("fr-FR"),
    };
    if (p.parcel_id) lignes.Origine = ORIGINES[p.origine];
    for (const [nom, valeur] of Object.entries(lignes)) liste.append(element("dt", nom), element("dd", valeur));
    const actions = element("div", null, "actions");
    const bouton = (texte, action) => {
        const b = element("button", texte);
        b.onclick = () => { if (!modeSelection && !map.pm.globalDrawModeEnabled()) action(); };
        actions.append(b);
    };
    bouton("Modifier", () => ouvrirModification(couche));
    if (p.parcel_id) {
        fiche.append(liste, element("p", "Parcelle de l’étude : numéro et contour verrouillés."));
    } else {
        fiche.append(liste);
        bouton("Redessiner", () => commencerDessin(couche));
        bouton("Supprimer", async () => {
            if (!confirm(`Supprimer la parcelle ${p.num_parcelle} ?`)) return;
            const reponse = await fetch("/api/parcelles/" + encodeURIComponent(p.num_parcelle), { method: "DELETE" });
            if (!reponse.ok) return annoncer((await reponse.json()).error, true);
            parcelles.removeLayer(couche);
            map.closePopup();
            annoncer(`Parcelle ${p.num_parcelle} supprimée.`);
        });
    }
    fiche.append(actions);
    return fiche;
}

const parcelles = L.geoJSON(null, {
    style: { className: "parcelle", weight: 2, fillOpacity: .2 },
    onEachFeature: (feature, couche) => couche.on("click", (e) => {
        if (modeSelection) {
            ouvrirNdvi(couche, feature.properties.num_parcelle);
        } else if (window.parcelleGeostat?.(e, feature.properties)) {
            L.DomEvent.stopPropagation(e);
        } else if (!map.pm.globalDrawModeEnabled()) {
            L.popup().setLatLng(e.latlng).setContent(ficheParcelle(couche)).openOn(map);
        }
    }),
}).addTo(map);

const parcellesChargees = lire("/api/parcelles").then((data) => {
    parcelles.addData(data);
    annoncer(`${data.features.length} parcelles chargées.`);
}).catch((erreur) => annoncer("Parcelles indisponibles : " + erreur.message, true));

L.control.layers({ Satellite: satellite, "Terrain (relief Esri)": terrain, "Relief local (hors ligne)": reliefLocal },
    { "Contour du Maroc": contourMaroc, "Zone Z6 (province d’Al Haouz)": cercleZone, Parcelles: parcelles },
    { collapsed: matchMedia("(max-width: 1279px)").matches }).addTo(map);   // même seuil que l'observatoire

// F3 — Retour à l'emprise initiale
$("vue-maroc").onclick = () => {
    map.closePopup();
    fermerNdvi();
    map.fitBounds(EMPRISE_MAROC);
};

$("vue-zone").onclick = () => {
    map.closePopup();
    fermerNdvi();
    cadrerZoneZ6();   // toute la zone : province d’Al Haouz
};

// F4 — Positionnement par coordonnées WGS84 (X = longitude, Y = latitude)
const marqueur = L.marker(CENTRE_MAROC);

$("form-coordonnees").onsubmit = (e) => {
    e.preventDefault();
    const lireNombre = (id) => Number($(id).value.trim().replace(",", ".").replace("−", "-") || NaN);
    const x = lireNombre("longitude");
    const y = lireNombre("latitude");

    const erreur = !(x >= -17.5 && x <= -0.9) ? "Longitude : nombre entre −17,5 et −0,9."
                 : !(y >= 20.5 && y <= 36.1) ? "Latitude : nombre entre 20,5 et 36,1."
                 : "";
    $("erreur-coordonnees").textContent = erreur;
    if (erreur) return;

    if (reseau) choisirFond(satellite);
    map.setView([y, x], 17);
    marqueur.setLatLng([y, x]).addTo(map);
};

// F5 — Digitalisation et enregistrement d'une parcelle
const envoyer = (url, donnees, methode = "POST") => lire(url, {
    method: methode,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(donnees),
});

const dialogue = $("dialogue-parcelle");
let dessin = null;
let enModification = null;   // couche dont on modifie les attributs, ou null pour une création
let aRedessiner = null;      // couche dont on remplace le contour

function commencerDessin(couche = null) {
    fermerNdvi();
    map.closePopup();
    aRedessiner = couche;
    map.pm.enableDraw("Polygon", { allowSelfIntersection: false });
    annoncer(couche ? `Tracez le nouveau contour de ${couche.feature.properties.num_parcelle}.`
                    : "Cliquez les sommets, puis le premier sommet pour fermer le contour.");
}

$("nouvelle-parcelle").onclick = () => commencerDessin();
$("annuler-dessin").onclick = () => {     // efface le tracé en cours et quitte la sélection
    map.pm.disableDraw();
    aRedessiner = null;
    changerMode(false);
    annoncer("");
};
$("annuler-parcelle").onclick = () => dialogue.close();

function remplacerCouche(ancienne, parcelle) {
    parcelles.removeLayer(ancienne);
    parcelles.addData(parcelle);
}

async function enregistrerContour(couche, trace) {
    const numero = couche.feature.properties.num_parcelle;
    try {
        remplacerCouche(couche, await envoyer(`/api/parcelles/${encodeURIComponent(numero)}/geometrie`,
            { geometry: trace.toGeoJSON().geometry }, "PUT"));
        annoncer(`Contour de ${numero} enregistré.`);
    } catch (err) {
        annoncer(err.message, true);
    }
    trace.remove();
}

map.on("pm:create", async ({ layer }) => {
    if (aRedessiner) {
        const couche = aRedessiner;
        aRedessiner = null;
        return enregistrerContour(couche, layer);
    }
    dessin = layer;
    $("titre-parcelle").textContent = "Nouvelle parcelle";
    $("form-parcelle").reset();
    $("num-parcelle").readOnly = false;
    $("erreur-parcelle").textContent = "";
    dialogue.showModal();
    try {
        const r = await envoyer("/api/parcelles/superficie", { geometry: layer.toGeoJSON().geometry });
        $("superficie").value = r.superficie_ha.toFixed(4);
    } catch (err) {
        $("erreur-parcelle").textContent = err.message;
    }
});

// Modification : le même formulaire, pré-rempli avec les attributs de la parcelle
function ouvrirModification(couche) {
    const p = couche.feature.properties;
    map.closePopup();
    dessin = null;
    enModification = couche;
    $("titre-parcelle").textContent = "Modifier la parcelle " + p.num_parcelle;
    $("num-parcelle").value = p.num_parcelle;
    $("num-parcelle").readOnly = Boolean(p.parcel_id);
    $("agriculteur").value = p.agriculteur;
    $("culture").value = p.culture;
    $("superficie").value = p.superficie_ha.toFixed(4);
    $("production").value = p.production_t ?? "";
    $("erreur-parcelle").textContent = "";
    dialogue.showModal();
}

// Fermeture du formulaire (Annuler, Échap ou après enregistrement) : le tracé provisoire disparaît
dialogue.onclose = () => {
    if (dessin) dessin.remove();
    dessin = enModification = null;
};

$("form-parcelle").onsubmit = async (e) => {
    e.preventDefault();
    const donnees = {
        num_parcelle: $("num-parcelle").value,
        agriculteur: $("agriculteur").value,
        culture: $("culture").value,
        production_t: $("production").valueAsNumber,
    };
    try {
        if (enModification) {
            const ancien = enModification.feature.properties.num_parcelle;
            remplacerCouche(enModification, await envoyer("/api/parcelles/" + encodeURIComponent(ancien), donnees, "PUT"));
        } else {
            donnees.geometry = dessin.toGeoJSON().geometry;
            parcelles.addData(await envoyer("/api/parcelles", donnees)).addTo(map);
        }
        dialogue.close();
        annoncer(`Parcelle ${donnees.num_parcelle} enregistrée.`);
    } catch (err) {
        $("erreur-parcelle").textContent = err.message;   // ex. 409 : le dessin est conservé
    }
};

// F6 — Sélection d'une parcelle et fenêtre NDVI (iframe)
const fenetre = $("fenetre-ndvi");
let selection = null;

function changerMode(actif) {
    modeSelection = actif;
    map.getContainer().classList.toggle("selection", actif);   // curseur en croix
}

$("selectionner").onclick = () => {
    map.pm.disableDraw();                                      // dessin et sélection s'excluent
    fermerNdvi();
    changerMode(true);
    annoncer("Cliquez une parcelle pour calculer son NDVI.");
};

function ouvrirNdvi(couche, numero) {
    changerMode(false);
    annoncer("");
    selection = couche;
    couche.getElement()?.classList.add("choisie");
    $("cadre-ndvi").src = "/ndvi?num=" + encodeURIComponent(numero);
    fenetre.hidden = false;
}

function fermerNdvi() {
    selection?.getElement()?.classList.remove("choisie");
    selection = null;
    changerMode(false);
    fenetre.hidden = true;
}

$("fermer-ndvi").onclick = fermerNdvi;

// Déplacement de la fenêtre en la tirant par sa barre de titre
const poignee = $("poignee-ndvi");

poignee.onpointerdown = (e) => {
    if (e.target.closest("button")) return;
    const dx = e.clientX - fenetre.offsetLeft;
    const dy = e.clientY - fenetre.offsetTop;
    poignee.setPointerCapture(e.pointerId);
    poignee.onpointermove = (m) => {
        fenetre.style.left = m.clientX - dx + "px";
        fenetre.style.top = m.clientY - dy + "px";
    };
};
poignee.onpointerup = () => (poignee.onpointermove = null);
