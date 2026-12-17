"use strict";

// Éléments HTML et graphiques SVG du panneau F7
function element(nom, texte, classe) {
    const e = document.createElement(nom);
    if (texte != null) e.textContent = texte;
    if (classe) e.className = classe;
    return e;
}

function svg(nom, attributs = {}, texte) {
    const e = document.createElementNS("http://www.w3.org/2000/svg", nom);
    for (const [cle, valeur] of Object.entries(attributs)) e.setAttribute(cle, valeur);
    if (texte != null) e.textContent = texte;
    return e;
}

function libelleClasse(classe) {
    if (classe.min == null) return `moins de ${nombre(classe.max, 1)}`;
    if (classe.max == null) return `${nombre(classe.min, 1)} et plus`;
    return `${nombre(classe.min, 1)} – ${nombre(classe.max, 1)}`;
}

function histogramme(classes) {
    const visibles = classes.filter((c) => c.effectif);
    const L = 360, H = 170, g = 28, b = 34, haut = 14;
    const largeur = (L - g) / visibles.length;
    const maximum = Math.max(...visibles.map((c) => c.effectif));
    const racine = svg("svg", { viewBox: `0 0 ${L} ${H}`, class: "graphique", role: "img",
        "aria-label": "Histogramme des 100 LST observées, par classe de 0,5 °C" });
    visibles.forEach((c, i) => {
        const h = c.effectif / maximum * (H - b - haut);
        racine.append(
            svg("rect", { x: g + i * largeur + 1, y: H - b - h, width: largeur - 2, height: h, fill: c.color }),
            svg("text", { x: g + (i + .5) * largeur, y: H - b - h - 4, class: "valeur", "text-anchor": "middle" }, c.effectif));
        if (c.min != null) {
            racine.append(svg("text", { x: g + i * largeur, y: H - b + 14, "text-anchor": "middle" }, nombre(c.min, 1)));
        }
    });
    racine.append(
        svg("line", { x1: g, x2: L, y1: H - b, y2: H - b, class: "axe" }),
        svg("text", { x: L, y: H - 4, "text-anchor": "end" }, "LST mesurée (°C)"),
        svg("text", { x: 0, y: 10 }, "Parcelles"));
    return racine;
}

function graphiqueVariogramme(v) {
    const L = 360, H = 230, g = 38, b = 36, haut = 16, d = 8;
    const hMax = Math.max(...v.courbe.map((p) => p[0]));
    const yMax = 1.1 * Math.max(...v.courbe.map((p) => p[1]), ...v.experimental.map((c) => c.gamma));
    const x = (h) => g + h / hMax * (L - g - d);
    const y = (gamma) => H - b - gamma / yMax * (H - b - haut);
    const racine = svg("svg", { viewBox: `0 0 ${L} ${H}`, class: "graphique", role: "img",
        "aria-label": `Variogramme expérimental et modèle ajusté, ${v.nom}` });
    for (let h = 0; h <= hMax; h += 2) {
        racine.append(svg("line", { x1: x(h), x2: x(h), y1: H - b, y2: H - b + 4, class: "axe" }),
            svg("text", { x: x(h), y: H - b + 16, "text-anchor": "middle" }, h));
    }
    for (let k = 0; k <= yMax; k += .2) {
        racine.append(svg("line", { x1: g, x2: L - d, y1: y(k), y2: y(k), class: k ? "maille" : "axe" }),
            svg("text", { x: g - 5, y: y(k) + 4, "text-anchor": "end" }, nombre(k, 1)));
    }
    if (v.parametres.range_km && v.parametres.range_km < hMax) {
        racine.append(svg("line", { x1: x(v.parametres.range_km), x2: x(v.parametres.range_km), y1: y(0),
            y2: y(v.parametres.sill), class: "repere" }));
    }
    if (v.parametres.sill) {
        racine.append(svg("line", { x1: g, x2: L - d, y1: y(v.parametres.sill), y2: y(v.parametres.sill), class: "repere" }));
    }
    const trace = [[0, v.parametres.nugget], ...v.courbe].map((p) => `${x(p[0]).toFixed(1)},${y(p[1]).toFixed(1)}`);
    racine.append(svg("polyline", { points: trace.join(" "), class: "courbe" }));
    const paires = Math.max(...v.experimental.map((c) => c.paires));
    for (const c of v.experimental) {
        const point = svg("circle", { cx: x(c.h), cy: y(c.gamma), r: 2.5 + 3.5 * Math.sqrt(c.paires / paires), class: "mesure" });
        point.append(svg("title", {}, `${nombre(c.h)} km, γ = ${nombre(c.gamma, 3)} °C², ${c.paires} paires`));
        racine.append(point);
    }
    racine.append(svg("text", { x: L - d, y: H - 4, "text-anchor": "end" }, "Distance h (km)"),
        svg("text", { x: 0, y: 10 }, "γ(h), °C²"));
    return racine;
}
