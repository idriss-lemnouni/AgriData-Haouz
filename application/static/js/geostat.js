"use strict";

// F7 — Géostatistique : couches krigées, lecture au survol et au clic, panneau statistique
const COUCHES = { temperature: "temperature_c", incertitude: "incertitude_c" };
const VARIOGRAMMES = { spherical: "sphérique", exponential: "exponentiel", gaussian: "gaussien", linear: "linéaire" };
const INDICATEURS = [["ME", "ME"], ["MAE", "MAE"], ["RMSE", "RMSE"], ["Mean_standardized_error", "MSE"],
                     ["RMS_standardized_error", "RMSSE"]];
const f7 = { ouvert: false, variante: null, retenue: null, couches: {}, comparaison: false, coupe: .5, cache: {} };
const panneau = $("geostat-panel");
const boutonF7 = $("ouvrir-geostat");

const nomCourt = (id) => {
    const [modele, methode] = id.split("_");
    return `${{ ordinary: "KO", universal: "KU", external: "KED" }[methode]} ${VARIOGRAMMES[modele]}`;
};
const classeDe = (classes, v) => classes.findIndex((c) => (c.min == null || v >= c.min) && (c.max == null || v < c.max));
const charger = (url) => f7.cache[url] ??= lire(url).catch((erreur) => { delete f7.cache[url]; throw erreur; });

// ---------- Couches et légendes ----------

for (const [pane, z] of [["f7-temperature", 350], ["f7-incertitude", 360], ["f7-contour", 410], ["f7-points", 450]]) {
    map.createPane(pane).style.zIndex = z;
}

function creerCouche(cle, meta) {
    const couche = {
        image: L.imageOverlay("/static/geostat/" + meta.image, meta.bounds,
            { pane: "f7-" + cle, opacity: .9, interactive: false, alt: meta.label }),
        visible: element("input"), curseur: element("span", "–", "curseur"), table: element("table", null, "classes"),
        opacite: element("input"), bloc: element("div", null, "couche"),
    };
    couche.visible.type = "checkbox";
    couche.visible.id = "f7-" + cle;
    couche.visible.checked = cle === "temperature";
    couche.visible.onchange = majCouches;
    const etiquette = element("label", null, "case");
    etiquette.append(couche.visible, meta.label + " (°C)");
    const titre = element("div", null, "couche-titre");
    titre.append(etiquette, couche.curseur);

    couche.opacite.type = "range";
    couche.opacite.min = 10;
    couche.opacite.max = 100;
    couche.opacite.value = 90;
    couche.opacite.id = "f7-opacite-" + cle;
    const sortie = element("output", "90 %");
    couche.opacite.oninput = () => {
        couche.image.setOpacity(couche.opacite.value / 100);
        sortie.textContent = couche.opacite.value + " %";
    };
    const reglage = element("label", "Opacité", "opacite");
    reglage.append(couche.opacite, sortie);
    couche.table.setAttribute("aria-label", "Légende : " + meta.label);
    couche.bloc.append(titre, reglage, couche.table);
    $("f7-couches").append(couche.bloc);
    couche.image.on("error", () => annoncer(`Image indisponible : ${meta.label}.`, true));
    return couche;
}

function remplirLegende(couche, meta) {
    couche.meta = meta;
    const maximum = Math.max(...meta.legend.map((c) => c.cellules));
    const total = meta.legend.reduce((somme, c) => somme + c.cellules, 0);
    couche.table.replaceChildren(...meta.legend.map((c) => {
        const ligne = element("tr");
        const [teinte, texte, barre, part] = [0, 1, 2, 3].map(() => ligne.insertCell());
        const i = element("i");
        i.style.background = c.color;
        teinte.append(i);
        texte.textContent = libelleClasse(c);
        const b = element("b");
        b.style.width = 100 * c.cellules / maximum + "%";
        barre.append(b);
        part.textContent = nombre(100 * c.cellules / total, 0) + " %";
        ligne.title = `${c.cellules} cellules de 500 m`;
        return ligne;
    }));
}

function majCouches() {
    for (const couche of Object.values(f7.couches)) {
        const montrer = f7.ouvert && (couche.visible.checked || f7.comparaison);
        if (montrer) couche.image.addTo(map);
        else couche.image.remove();
        couche.visible.disabled = f7.comparaison;
        couche.opacite.disabled = !montrer;
    }
    const montrer = (couche, oui) => { if (oui) couche?.addTo(map); else couche?.remove(); };
    montrer(f7.contour, f7.ouvert && $("f7-contour").checked);
    montrer(f7.points, f7.ouvert && $("f7-points").checked);
}

$("f7-contour").onchange = $("f7-points").onchange = majCouches;

function majPoints() {
    f7.points?.remove();
    f7.points = L.layerGroup(f7.parcelles.map((p) => {
        const classes = f7.meta.temperature_classes;
        const point = L.circleMarker([p.lat, p.lon], { pane: "f7-points", radius: 6, color: "#fff", weight: 1.5,
            fillColor: classes[classeDe(classes, p.temperature_c)].color, fillOpacity: 1, pmIgnore: true, snapIgnore: true });
        point.bindTooltip(`${p.parcel_id} : ${nombre(p.temperature_c)} °C`);
        point.on("click", (e) => {
            L.DomEvent.stopPropagation(e);
            if (!modeSelection && !map.pm.globalDrawModeEnabled()) lireParcelle(p);
        });
        return point;
    }));
}

// ---------- Variante affichée ----------

async function choisirVariante(id) {
    const question = "?variante=" + id;
    f7.variante = id;
    const [grille, variogramme, donnees] = await Promise.all(["grille", "variogramme", "parcelles"]
        .map((nom) => charger(`/api/geostat/${nom}${question}`)));
    if (f7.variante !== id) return;
    f7.grille = grille;
    f7.parcelles = donnees.parcelles;
    const meta = f7.meta.variantes[id];
    for (const cle in COUCHES) {
        f7.couches[cle] ??= creerCouche(cle, meta[cle]);
        f7.couches[cle].image.setUrl("/static/geostat/" + meta[cle].image).setBounds(meta[cle].bounds);
        remplirLegende(f7.couches[cle], meta[cle]);
    }
    const retenue = id === f7.retenue;
    $("f7-variante-nom").textContent = `${meta.nom}${retenue ? " (modèle retenu)" : " (variante)"}`;
    $("f7-variante-retenue").hidden = retenue;
    majPoints();
    majCouches();
    remplirDonnees();
    remplirModele(variogramme);
    remplirValidation();
    map.closePopup();
}

$("f7-variante-retenue").onclick = () => choisirVariante(f7.retenue);

// ---------- Rubriques ----------

function mesures(lignes) {
    const liste = element("dl", null, "mesures");
    for (const [nom, valeur] of lignes) liste.append(element("dt", nom), element("dd", valeur));
    return liste;
}

function listeParcelles(parcelles, valeur) {
    const liste = element("ul", null, "liste-parcelles");
    for (const p of parcelles) {
        const bouton = element("button", p.parcel_id);
        bouton.type = "button";
        bouton.append(element("span", valeur(p)));
        bouton.onclick = () => centrerParcelle(p);
        const item = element("li");
        item.append(bouton);
        liste.append(item);
    }
    return liste;
}

function remplirDonnees() {
    const r = f7.resume;
    const exporter = element("button", "Exporter les parcelles (Excel)");
    exporter.type = "button";
    exporter.onclick = () => { location.href = "/api/geostat/export.xlsx"; };
    $("rubrique-donnees").replaceChildren(
        element("h3", "LST des 100 parcelles"),
        mesures([["Nombre d’observations", r.n], ["Moyenne", nombre(r.moyenne) + " °C"],
                 ["Écart-type", nombre(r.ecart_type) + " °C"], ["Minimum", nombre(r.minimum) + " °C"],
                 ["Médiane", nombre(r.mediane) + " °C"], ["Maximum", nombre(r.maximum) + " °C"]]),
        histogramme(r.histogramme),
        element("h3", "Tendance : X–Y puis X–Y + altitude"),
        mesures([["R² de la tendance X–Y", nombre(r.tendance.r2, 3)],
                 ["R² de la tendance X–Y + altitude", nombre(r.tendance_altitude.r2, 3)],
                 ["Gain de R² apporté par l’altitude", "+ " + nombre(r.tendance_altitude.gain_r2, 3)],
                 ["Effet de l’altitude (à X–Y fixés)", `${nombre(r.tendance_altitude.altitude)} °C / 100 m`],
                 ["Gradient vers l’est (avec altitude)", `${nombre(r.tendance_altitude.est)} °C / 10 km`],
                 ["Gradient vers le nord (avec altitude)", `${nombre(r.tendance_altitude.nord)} °C / 10 km`],
                 ["VIF maximal (X, Y, altitude)", nombre(r.tendance_altitude.vif)],
                 ["Altitude des parcelles", `${nombre(r.altitude.min, 0)} à ${nombre(r.altitude.max, 0)} m`]]),
        element("h3", "Normalité (Shapiro–Wilk)"),
        mesures([["LST brute", "p = " + nombre(r.shapiro.p, 3)],
                 ["Résidus de la tendance X–Y", "p = " + nombre(r.shapiro.p_residus, 3)],
                 ["Résidus de la tendance X–Y + altitude", "p = " + nombre(r.tendance_altitude.p_residus, 3)]]),
        element("h3", `Parcelles suspectes (${r.suspectes.length}), conservées`),
        listeParcelles(r.suspectes.map((s) => ({ ...f7.parcelles.find((p) => p.parcel_id === s.parcel_id), s })),
            (p) => `${nombre(p.temperature_c)} °C · ${nombre(p.altitude_m, 0)} m · ` +
                   (p.s.hors_moustaches ? "hors moustaches" : `écart aux voisines ${nombre(p.s.ecart_voisines_c)} °C`)),
        element("p", "Suspecte = LST hors des moustaches (1,5 × IQR) ou écart atypique aux 5 voisines, calculé sur " +
            "les résidus de la tendance X–Y + altitude. Cliquez une parcelle pour la centrer.", "note"),
        exporter);
}

function remplirModele(v) {
    const p = v.parametres;
    const lignes = [["Type de krigeage", v.krigeage], ["Variogramme", VARIOGRAMMES[v.id.split("_")[0]]],
                    ["Pépite c₀", `${nombre(p.nugget, 4)} °C²`]];
    if (p.slope == null) {
        lignes.push(["Palier partiel c", `${nombre(p.partial_sill, 4)} °C²`], ["Palier c₀ + c", `${nombre(p.sill, 4)} °C²`],
                    ["Portée pratique a", `${nombre(p.range_km)} km`]);
    } else {
        lignes.push(["Pente b", `${nombre(p.slope, 4)} °C²/km`]);
    }
    const notes = [element("p", "Points : variogramme expérimental, surface selon le nombre de paires. Les paires de " +
        "parcelles qui partagent un pixel MODIS sont exclues.", "note")];
    if (p.boundary_fit) {
        notes.push(element("p", "Un paramètre au moins atteint sa borne d’ajustement : la pépite n’est pas résolue " +
            "par les données, ou la portée dépasse l’étendue étudiée.", "note"));
    }
    const formule = element("p", v.formule, "formule");
    notes.push(element("p", `Variogramme des résidus de la dérive, distance de coupure ${nombre(v.distance_coupure_km, 0)} km.`, "note"));
    $("rubrique-modele").replaceChildren(element("h3", "Variogramme"), graphiqueVariogramme(v), formule,
        mesures(lignes), ...notes, element("h3", "Modèle de krigeage"), element("p", v.derive, "formule"),
        element("p", "Estimation : Z*(s₀) = Σ λᵢ Z(sᵢ), sans biais pour la dérive (Σ λᵢ fₖ(sᵢ) = fₖ(s₀)) et de " +
            "variance minimale. L’altitude a(s₀) de chaque cellule vient du MNT Copernicus moyenné sur la cellule de 500 m.", "note"));
}

function remplirValidation() {
    const table = element("table", null, "tableau");
    const tete = table.createTHead().insertRow();
    for (const titre of ["Rang", "Variante", "RMSE", "RMSSE", "RMSE blocs", "RMSSE blocs", "Couv. 95 %", "Admissible"]) {
        const th = element("th", titre);
        th.scope = "col";
        tete.append(th);
    }
    const corps = table.createTBody();
    for (const v of f7.variantes) {
        const ligne = corps.insertRow();
        ligne.classList.toggle("retenu", v.retenu);
        ligne.classList.toggle("affiche", v.id === f7.variante);
        const bouton = element("button", nomCourt(v.id));
        bouton.type = "button";
        bouton.setAttribute("aria-pressed", v.id === f7.variante);
        ligne.insertCell().textContent = v.rang;
        ligne.insertCell().append(bouton);
        for (const valeur of [v.point.RMSE, v.point.RMS_standardized_error, v.blocs.RMSE, v.blocs.RMS_standardized_error]) {
            ligne.insertCell().textContent = nombre(valeur, 3);
        }
        ligne.insertCell().textContent = nombre(100 * v.point.coverage_95, 0) + " %";
        ligne.insertCell().textContent = v.admissible ? "oui" : "non";
        ligne.onclick = () => choisirVariante(v.id);
    }
    const fortes = [...f7.parcelles].sort((a, b) => Math.abs(b.residu_standardise) - Math.abs(a.residu_standardise)).slice(0, 8);
    $("rubrique-validation").replaceChildren(
        element("h3", `Validation croisée des ${f7.variantes.length} variantes`), table,
        element("p", "RMSE en °C ; RMSSE sans unité (cible 1). Au point : une parcelle retirée à la fois (avec ses " +
            "voisines du même pixel MODIS) ; en blocs : 4 quadrants. Variogramme réajusté dans chaque pli. Trait " +
            "olive : modèle retenu. Cliquez une ligne pour afficher ses rasters.", "note"),
        element("h3", "Règle de choix"),
        element("p", "Admissible : RMSSE entre 0,7 et 1,3 au point ET en blocs. Parmi les admissibles, la plus petite " +
            "RMSE en blocs ; si une autre est à moins de 0,02 °C, départage par la RMSE au point."),
        element("p", f7.departage
            ? `Ex aequo en blocs : ${f7.exAequo.map(nomCourt).join(" et ")} → départage par la RMSE au point : ` +
              `${nomCourt(f7.retenue)} retenu.`
            : `${nomCourt(f7.retenue)} retenu.`, "note"),
        element("h3", `Plus forts résidus standardisés, ${nomCourt(f7.variante)}`),
        listeParcelles(fortes, (p) => nombre(p.residu_standardise)),
        element("p", "Résidu = LST mesurée − LST prédite sans la parcelle.", "note"));
}

const onglets = [...panneau.querySelectorAll('[role="tab"]')];

function choisirOnglet(onglet, focus) {
    for (const o of onglets) {
        o.setAttribute("aria-selected", o === onglet);
        o.tabIndex = o === onglet ? 0 : -1;
        $(o.getAttribute("aria-controls")).hidden = o !== onglet;
    }
    if (focus) onglet.focus();
}

onglets.forEach((onglet, i) => {
    onglet.onclick = () => choisirOnglet(onglet);
    onglet.onkeydown = (e) => {
        const saut = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: onglets.length - 1 }[e.key];
        if (saut === undefined) return;
        e.preventDefault();
        choisirOnglet(onglets.at(saut % onglets.length), true);
    };
});

// ---------- Lecture au survol : grille JSON, même convention que les GeoTIFF ----------

function lireGrille(latlng) {
    const g = f7.grille;
    const [x, y] = UTM29(latlng.lat, latlng.lng);   // cellules hors de la province : null
    const colonne = Math.floor((x - g.ouest) / g.pas_m), ligne = Math.floor((g.nord - y) / g.pas_m);
    if (colonne < 0 || ligne < 0 || colonne >= g.colonnes || ligne >= g.lignes) return null;
    const rang = ligne * g.colonnes + colonne;
    return g.temperature_c[rang] == null ? null
        : { temperature_c: g.temperature_c[rang], incertitude_c: g.incertitude_c[rang] };
}

function afficherLecture(valeurs, vide = "–") {
    $("lecture-t").textContent = `LST ${valeurs ? nombre(valeurs.temperature_c) + " °C" : vide}`;
    $("lecture-s").textContent = `Écart-type ${valeurs ? nombre(valeurs.incertitude_c) + " °C" : "–"}`;
    for (const [cle, champ] of Object.entries(COUCHES)) {
        const couche = f7.couches[cle];
        couche.curseur.textContent = valeurs ? nombre(valeurs[champ]) + " °C" : "–";
        const rang = valeurs ? classeDe(couche.meta.legend, valeurs[champ]) : -1;
        [...couche.table.rows].forEach((ligne, i) => ligne.classList.toggle("courant", i === rang));
    }
}

map.on("mousemove", (e) => { if (f7.ouvert && f7.grille) afficherLecture(lireGrille(e.latlng), "hors zone"); });
map.on("mouseout", () => { if (f7.ouvert && f7.grille) afficherLecture(null); });

// ---------- Lecture au clic : GeoTIFF côté serveur ----------

async function lireValeur(latlng, parcelle) {
    const requete = f7.requete = new AbortController();
    const parametres = new URLSearchParams({ lon: latlng.lng, lat: latlng.lat, variante: f7.variante });
    if (parcelle) parametres.set("parcelle", parcelle.id);
    try {
        const d = await lire("/api/geostat/valeur?" + parametres, { signal: requete.signal });
        if (f7.ouvert && f7.requete === requete) {
            L.popup({ minWidth: 230 }).setLatLng(latlng).setContent(popupF7(d)).openOn(map);
        }
    } catch (erreur) {
        if (erreur.name !== "AbortError") annoncer("Lecture impossible : " + erreur.message, true);
    }
}

function popupF7(d) {
    const boite = element("div", null, "fiche");
    boite.append(element("h3", d.parcelle ? "Parcelle " + d.parcelle.parcel_id : "Point de la carte"));
    if (d.temperature_c == null) {
        boite.append(element("p", "Hors zone : en dehors de la province d’Al Haouz (zone krigée)."));
    } else {
        boite.append(element("div", `${nombre(d.temperature_c)} ± ${nombre(d.incertitude_c)} °C`, "estimation"),
            element("div", "LST krigée ± écart-type, cellule de 500 m", "note"));
    }
    const p = d.parcelle;
    if (p) {
        const liste = element("dl", null, "chiffres");
        const lignes = [["LST mesurée", nombre(p.temperature_mean_c) + " °C"],
            ["Prédite en validation croisée", nombre(p.predit) + " °C"], ["Résidu", nombre(p.residu) + " °C"],
            ["Résidu standardisé", nombre(p.residu_standardise)], ["Altitude", nombre(p.altitude_m, 0) + " m"]];
        for (const [nom, valeur] of lignes) liste.append(element("dt", nom), element("dd", valeur));
        liste.append(element("dd", ORIGINES[p.origin], "texte"));
        boite.append(liste);
    }
    return boite;
}

function proprietesParcelle(parcelId) {
    return parcelles.getLayers().map((c) => c.feature.properties).find((p) => p.parcel_id === parcelId);
}

const lireParcelle = (p) => lireValeur(L.latLng(p.lat, p.lon), proprietesParcelle(p.parcel_id));

function centrerParcelle(p) {
    map.setView([p.lat, p.lon], 14, { animate: false });
    lireParcelle(p);
}

map.on("click", (e) => {
    if (f7.ouvert && f7.grille && !modeSelection && !map.pm.globalDrawModeEnabled()) lireValeur(e.latlng);
});

window.parcelleGeostat = (e, parcelle) => {
    if (!f7.ouvert || !f7.grille || map.pm.globalDrawModeEnabled()) return false;
    lireValeur(e.latlng, parcelle.parcel_id ? parcelle : null);
    return true;
};

// ---------- Comparaison côte à côte ----------

const volet = element("div", null, "volet");
volet.tabIndex = 0;
volet.setAttribute("role", "slider");
volet.setAttribute("aria-label", "Limite entre température et incertitude");
volet.append(element("span", "Température"), element("span", "Incertitude"));
L.DomEvent.disableClickPropagation(volet);

function majCoupe() {
    const taille = map.getSize();
    const no = map.containerPointToLayerPoint([0, 0]), se = map.containerPointToLayerPoint(taille);
    const limite = no.x + taille.x * f7.coupe;
    const rectangle = (a, b) => `polygon(${a}px ${no.y}px, ${b}px ${no.y}px, ${b}px ${se.y}px, ${a}px ${se.y}px)`;
    map.getPane("f7-temperature").style.clipPath = f7.comparaison ? rectangle(no.x, limite) : "";
    map.getPane("f7-incertitude").style.clipPath = f7.comparaison ? rectangle(limite, se.x) : "";
    volet.style.left = taille.x * f7.coupe + "px";
    volet.setAttribute("aria-valuenow", Math.round(100 * f7.coupe));
}

function deplacerVolet(fraction) {
    f7.coupe = Math.min(.97, Math.max(.03, fraction));
    majCoupe();
}

volet.onpointerdown = (e) => {
    volet.setPointerCapture(e.pointerId);
    map.dragging.disable();
    volet.onpointermove = (m) => {
        const cadre = map.getContainer().getBoundingClientRect();
        deplacerVolet((m.clientX - cadre.left) / cadre.width);
    };
};
volet.onpointerup = volet.onpointercancel = () => {
    volet.onpointermove = null;
    map.dragging.enable();
};
volet.onkeydown = (e) => {
    const pas = { ArrowLeft: -.03, ArrowRight: .03 }[e.key];
    if (pas) { e.preventDefault(); e.stopPropagation(); deplacerVolet(f7.coupe + pas); }
};

function comparer(oui) {
    f7.comparaison = oui;
    $("f7-comparer").setAttribute("aria-pressed", oui);
    if (oui) map.getContainer().append(volet);
    else volet.remove();
    majCouches();
    majCoupe();
}

$("f7-comparer").onclick = () => comparer(!f7.comparaison);
map.on("move zoomend resize viewreset", () => { if (f7.comparaison) majCoupe(); });

// ---------- Ouverture, fermeture, présentation ----------

function cadrerZone() {
    map.options.zoomSnap = .25;
    map.invalidateSize({ animate: false });
    map.fitBounds(f7.contour ? f7.contour.getBounds() : EMPRISE_ZONE,
        { padding: [14, 14], animate: false });
}

async function ouvrirF7() {
    if (f7.ouvert) return;
    f7.ouvert = true;
    f7.avant = { centre: map.getCenter(), zoom: map.getZoom(), fond: fonds.find((f) => map.hasLayer(f)) };
    map.closePopup();
    map.pm.disableDraw();
    fermerNdvi();
    marqueur.remove();
    panneau.hidden = false;
    document.body.classList.add("mode-geostat");
    boutonF7.setAttribute("aria-expanded", "true");
    choisirFond(reliefLocal);
    cadrerZone();
    annoncer("Chargement de la carte krigée…");
    try {
        const [meta, contour, variantes, resume] = await Promise.all([metadonnees,
            charger("/static/geostat/zone_z6.geojson"), charger("/api/geostat/variantes"), charger("/api/geostat/resume")]);
        Object.assign(f7, { meta, variantes: variantes.variantes, resume, exAequo: variantes.ex_aequo,
                            departage: variantes.departage });
        f7.retenue = f7.variantes.find((v) => v.retenu).id;
        f7.contour ??= L.geoJSON(contour, { ...INERTE, pane: "f7-contour", style: { className: "contour-f7", fill: false } });
        await choisirVariante(f7.variante ?? f7.retenue);
        if (!f7.ouvert) return;
        cadrerZone();
        annoncer("Survolez la carte pour lire les valeurs, cliquez pour le détail.");
    } catch (erreur) {
        annoncer("Résultats géostatistiques indisponibles : " + erreur.message, true);
    }
}

function fermerF7() {
    f7.requete?.abort();
    presenter(false);
    if (f7.comparaison) comparer(false);
    f7.ouvert = false;
    panneau.hidden = true;
    document.body.classList.remove("mode-geostat");
    boutonF7.setAttribute("aria-expanded", "false");
    map.closePopup();
    majCouches();
    map.options.zoomSnap = 1;
    map.invalidateSize({ animate: false });
    if (f7.avant.fond && f7.avant.fond !== reliefLocal && reseau) choisirFond(f7.avant.fond);
    map.setView(f7.avant.centre, f7.avant.zoom, { animate: false });
    annoncer("");
    boutonF7.focus();
}

function presenter(oui) {
    if (document.body.classList.contains("presentation") === oui) return;
    document.body.classList.toggle("presentation", oui);
    map.closePopup();
    $("presentation").setAttribute("aria-pressed", oui);
    $("presentation").querySelector("span").textContent = oui ? "Quitter (Échap)" : "Présentation";
    cadrerZone();
}

$("presentation").onclick = () => presenter(!document.body.classList.contains("presentation"));
document.addEventListener("keydown", (e) => { if (e.key === "Escape") presenter(false); });
boutonF7.onclick = () => (f7.ouvert ? fermerF7() : ouvrirF7());
$("fermer-geostat").onclick = fermerF7;
if (location.hash === "#f7") parcellesChargees.then(ouvrirF7);
