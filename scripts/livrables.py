"""Livrables PDF : rapport (25 pages au plus) et note de dimensionnement (3 pages au plus).

Toutes les valeurs viennent des mesures enregistrées par la pile dans data/gold (lac.json,
demo_mesures.json, demo_panne.json, qualite.json, defauts_injectes.json, m4_verification.json,
stores_verification.json, verification.json, mesures_pile.json, rattrapage_essai.json) et des fichiers de
référence du projet de géostatistique.
Les figures sont tracées en SVG (matplotlib) ; les documents sont composés en HTML puis imprimés en PDF
par Microsoft Edge sans interface. Le schéma du workflow (figure 3) est le SVG de scripts/schema_workflow.py,
imprimé sur une page à l'italienne. Exécution sur le poste hôte :

  python scripts/livrables.py           # Livrables/Rapport_AgriData_Al_Haouz.pdf et Note_dimensionnement_Z6.pdf
  python scripts/livrables.py --html    # garde aussi les pages HTML dans Livrables/html/

Le module sert aussi scripts/presentation.py (mêmes données, mêmes figures en PNG, même schéma).
"""
import argparse
from collections import Counter
from datetime import datetime, timedelta
import html
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.ticker import FuncFormatter

from acquerir import ROOT, BOUNDARY

OUT = ROOT / "Livrables"
FIG = OUT / "figures"
PHOTOS = OUT / "photos"
GOLD = ROOT / "data/gold"
EDGE = os.environ.get("EDGE", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")

# Identité : vert profond pour les titres, encre pour le texte ; séries validées par le script de la
# compétence dataviz (clarté, saturation, séparation daltonisme et vision normale, contraste sur blanc).
# Palette de l'application (schiste de l'Atlas, eau des seguias) ; séries S1 à S3 validées pour les daltonismes
# (scripts/validate_palette.js du guide dataviz : écart CVD minimal 16,3 entre voisines, toutes au-dessus de 3:1).
VERT, ENCRE, TERRE, GRIS, FILET, FOND = "#1d2a2e", "#1d2a2e", "#b5482b", "#56666a", "#c8d1cf", "#f4f6f5"
S1, S2, S3, CONTEXTE = "#0092a5", "#b5482b", "#5a5fc8", "#b4bfbd"


# ---------------------------------------------------------------- données

def lire(nom, defaut=None):
    chemin = GOLD / nom
    return json.loads(chemin.read_text(encoding="utf-8")) if chemin.exists() else defaut


def donnees():
    """Toutes les mesures, plus les valeurs dérivées utilisées par les deux documents et la présentation."""
    d = dict(lac=lire("lac.json", {}), demo=lire("demo_mesures.json", {}), panne=lire("demo_panne.json", {}),
             qualite=lire("qualite.json", {}), defauts=lire("defauts_injectes.json", {}),
             m4=lire("m4_verification.json", {}), stores=lire("stores_verification.json", {}),
             verif=lire("verification.json", {}), cartes=lire("cartes/Z6/manifest.json", {}),
             controle=lire("phenologie_controle.json", {}), pile=lire("mesures_pile.json", {}),
             continuite=lire("rattrapage_essai.json", {}), routes=lire("verification_routes.json", {}))
    geo = json.loads((ROOT / "application/static/data/parcelles_z6.geojson").read_text(encoding="utf-8"))
    d["parcelles"] = [f["properties"] for f in geo["features"]]
    d["geometries"] = [f["geometry"] for f in geo["features"]]
    d["modeles_ref"] = json.loads((ROOT / "data/metadata/modeles.json").read_text(encoding="utf-8"))
    era5 = ROOT / "data/bronze/era5_land.json"
    d["era5_cellules"] = len(json.loads(era5.read_text(encoding="utf-8")).get("cellules", [])) if era5.exists() else None
    d["zone"] = surface_zone()
    d["bronze"] = {s: sorted((ROOT / "data/bronze" / s).glob("*.csv.gz")) for s in ("lst", "viirs", "ndvi", "era5")}
    return d


def surface_zone():
    """Surface de la zone Z6 (province d'Al Haouz, FAO GAUL 2025) et de l'emprise LST (zone élargie de 2 km), en km²."""
    from pyproj import Transformer
    import shapely
    from shapely.geometry import shape
    utm = Transformer.from_crs(4326, 32629, always_xy=True)
    zone = shapely.transform(shape(json.loads(BOUNDARY.read_text(encoding="utf-8"))["features"][0]["geometry"]),
                             lambda xy: np.column_stack(utm.transform(xy[:, 0], xy[:, 1])))
    return dict(km2=zone.area / 1e6, emprise_km2=zone.buffer(2000).area / 1e6)


def manquant(quoi):
    """Valeur absente des mesures : visible dans le document pour qu'aucun trou ne passe inaperçu."""
    return f'<span class="manque">[{html.escape(quoi)} non mesuré]</span>'


def get(d, chemin, defaut=None):
    """d['a']['b'][0]... à partir de 'a.b.0' ; None si un maillon manque."""
    for cle in chemin.split("."):
        if isinstance(d, list) and cle.isdigit() and int(cle) < len(d):
            d = d[int(cle)]
        elif isinstance(d, dict) and cle in d:
            d = d[cle]
        else:
            return defaut
    return d


# ---------------------------------------------------------------- typographie française

NNBSP = "\u202f"


def fr(valeur, decimales=0, unite=""):
    """1234567.8 -> '1 234 568' (espace fine insécable, virgule décimale)."""
    if valeur is None:
        return "–"
    texte = f"{valeur:,.{decimales}f}".replace(",", NNBSP).replace(".", ",").replace("-", "−")
    return f"{texte}{NNBSP}{unite}" if unite else texte


def duree_ms(ms):
    """42 673 ms s'écrit « 42,7 s » ; sous la seconde, en millisecondes."""
    if not isinstance(ms, (int, float)):
        return manquant("durée")
    return fr(ms / 1000, 1, "s") if ms >= 1000 else fr(ms, 0, "ms")


def insecable(texte):
    """Identifiant (Z6-0079) jamais coupé au trait d'union en fin de ligne."""
    return f'<span style="white-space:nowrap">{html.escape(str(texte))}</span>'


def millions(n, decimales=1):
    return fr(n / 1e6, decimales, "M")


def typo(texte):
    """Espaces insécables de la ponctuation française dans un texte déjà échappé."""
    for avant, apres in ((" :", "\u00a0:"), (" ;", NNBSP + ";"), (" ?", NNBSP + "?"), (" !", NNBSP + "!"),
                         (" %", NNBSP + "%"), ("« ", "«\u00a0"), (" »", "\u00a0»")):
        texte = texte.replace(avant, apres)
    return texte


# ---------------------------------------------------------------- briques HTML

def p(texte, cls=""):
    return f'<p{f" class={cls!r}" if cls else ""}>{typo(texte)}</p>'


def liste(items):
    return "<ul>" + "".join(f"<li>{typo(i)}</li>" for i in items) + "</ul>"


def tableau(entetes, lignes, num=(), cls="", largeurs=None):
    """num : indices des colonnes numériques (alignées à droite)."""
    col = "".join(f'<col style="width:{w}">' for w in largeurs) if largeurs else ""
    tete = "".join(f'<th class="n">{typo(e)}</th>' if i in num else f"<th>{typo(e)}</th>" for i, e in enumerate(entetes))
    corps = "".join("<tr>" + "".join(f'<td class="n">{typo(str(c))}</td>' if i in num else f"<td>{typo(str(c))}</td>"
                                     for i, c in enumerate(l)) + "</tr>" for l in lignes)
    return f'<table class="{cls}"><colgroup>{col}</colgroup><thead><tr>{tete}</tr></thead><tbody>{corps}</tbody></table>'


def figure(contenu, legende, cls=""):
    return f'<figure class="{cls}">{contenu}<figcaption>{typo(legende)}</figcaption></figure>'


def tuiles(elements):
    """Chiffres clés : (valeur, libellé)."""
    return '<div class="tuiles">' + "".join(
        f'<div class="tuile"><b>{v}</b><span>{typo(l)}</span></div>' for v, l in elements) + "</div>"


def code(texte):
    return f"<pre>{html.escape(texte)}</pre>"


# ---------------------------------------------------------------- figures

def style(support="papier"):
    base = 8.0 if support == "papier" else 16
    plt.rcdefaults()
    plt.rcParams.update({
        "font.family": "Segoe UI" if support == "papier" else "Arial", "font.size": base, "axes.titlesize": base, "axes.labelsize": base,
        "xtick.labelsize": base * .92, "ytick.labelsize": base * .92, "legend.fontsize": base * .92,
        "axes.edgecolor": "#c9cfc8", "axes.linewidth": .6, "axes.labelcolor": ENCRE, "text.color": ENCRE,
        "xtick.color": GRIS, "ytick.color": GRIS, "xtick.major.size": 0, "ytick.major.size": 0,
        "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True, "axes.axisbelow": True,
        "grid.color": "#e7eae5", "grid.linewidth": .6, "legend.frameon": False, "lines.linewidth": 2,
        "svg.fonttype": "none", "figure.facecolor": "white", "axes.facecolor": "white", "savefig.facecolor": "white",
    })
    return base


def svg(fig):
    """Figure matplotlib -> SVG en ligne (texte conservé en texte, police du document)."""
    tampon = io.StringIO()
    fig.savefig(tampon, format="svg", bbox_inches="tight", pad_inches=.02)
    plt.close(fig)
    texte = tampon.getvalue()
    texte = texte[texte.index("<svg"):]
    return re.sub(r'<svg([^>]*?) width="[^"]+" height="[^"]+"', r'<svg\1 width="100%"', texte, count=1)


def png(fig, nom):
    FIG.mkdir(parents=True, exist_ok=True)
    chemin = FIG / nom
    fig.savefig(chemin, dpi=200, bbox_inches="tight", pad_inches=.05)
    plt.close(fig)
    return chemin


def fig_carte(d, support="papier", zoom=True):
    """Zone Z6 = province d'Al Haouz (FAO GAUL 2025) et ses 100 parcelles (EPSG:32629) : à gauche la province
    et les centres des parcelles, à droite l'emprise des 15 parcelles initiales. zoom=False : la province seule,
    pour le support de soutenance, dont la diapositive suivante montre les parcelles sur Sentinel-2."""
    from pyproj import Transformer
    import shapely
    from shapely.geometry import shape, box
    style(support)
    utm = Transformer.from_crs(4326, 32629, always_xy=True)

    def transform(g):
        return shapely.transform(g, lambda xy: np.column_stack(utm.transform(xy[:, 0], xy[:, 1])))
    province = transform(shape(json.loads(BOUNDARY.read_text(encoding="utf-8"))["features"][0]["geometry"]))
    parcelles = [transform(shape(g)) for g in d["geometries"]]
    initiale = [props.get("origine") == "initiale" for props in d["parcelles"]]
    x0, y0, x1, y1 = np.array([q.bounds for q, i in zip(parcelles, initiale) if i]).T
    emprise = box(x0.min() - 1500, y0.min() - 1500, x1.max() + 1500, y1.max() + 1500)
    if zoom:
        fig, (a, b) = plt.subplots(1, 2, figsize=(7.2, 3.3) if support == "papier" else (12, 5.4),
                                   gridspec_kw=dict(width_ratios=[1.35, 1]))
    else:
        fig, a = plt.subplots(figsize=(7.4, 4.6))
        b = None
    axes = (a, b) if zoom else (a,)
    for ax in axes:
        ax.set_aspect("equal"); ax.axis("off"); ax.set_anchor("N")     # titres alignés en haut
    for ax in axes:
        for g in getattr(province, "geoms", [province]):
            ax.fill(*g.exterior.xy, color="#eef1ec", lw=0); ax.plot(*g.exterior.xy, color=VERT, lw=.8)
    taille = 9 if support == "papier" else 26
    for q, i in sorted(zip(parcelles, initiale), key=lambda x: x[1]):   # parcelles de terrain par-dessus
        c = q.centroid
        a.scatter(c.x, c.y, s=taille * (1 if zoom or not i else 1.6), color=S1 if i else S2, edgecolor="white",
                  linewidth=.4, zorder=4 if i else 3)
    if zoom:
        a.plot(*emprise.exterior.xy, color=ENCRE, lw=1.3)
    a.set_title(f"Zone Z6 : province d'Al Haouz, {fr(province.area / 1e6, 0)} km²", loc="left", color=ENCRE)
    xa0, ya0, xa1, ya1 = province.bounds
    a.plot([xa1 - 22000, xa1 - 2000], [ya0 + 2000, ya0 + 2000], color=ENCRE, lw=1.5)
    a.text(xa1 - 12000, ya0 + 4000, "20 km", ha="center")
    for q, i in zip(parcelles, initiale):
        if zoom and q.intersects(emprise):
            for g in getattr(q, "geoms", [q]):
                b.fill(*g.exterior.xy, facecolor=S1 if i else S2, edgecolor=S1 if i else S2,
                       lw=1.2 if support == "papier" else 2.2)
    surface = sum(p["superficie_ha"] for p, i in zip(d["parcelles"], initiale) if i)
    if zoom:
        b.set_xlim(emprise.bounds[0], emprise.bounds[2]); b.set_ylim(emprise.bounds[1], emprise.bounds[3])
        b.set_title(f"{sum(initiale)} parcelles initiales, {fr(surface, 1)} ha", loc="left", color=ENCRE)
    autres = len(initiale) - sum(initiale)
    a.scatter([], [], s=taille * 2, color=S1, label=f"parcelles initiales, culture déclarée ({sum(initiale)})" if zoom
              else f"relevées sur le terrain ({sum(initiale)})")
    a.scatter([], [], s=taille * 2, color=S2, label=f"numérisées sur le NDVI, « Autre » ({autres})" if zoom
              else f"numérisées sur Sentinel-2 ({autres})")
    a.legend(loc="upper left", bbox_to_anchor=(0, .02), ncols=1 if zoom else 2, handlelength=1, borderaxespad=0)
    if zoom:
        x, y = emprise.bounds[2] - 500, emprise.bounds[1] + 900
        b.plot([x - 2000, x], [y, y], color=ENCRE, lw=1.5); b.text(x - 1000, y + 250, "2 km", ha="center")
    return fig


def fig_benchmark(d, support="papier"):
    """M2 : même requête sur le CSV bronze et sur le Parquet silver partitionné (médiane de 3 passages)."""
    bench = get(d, "lac.benchmark", {})
    requetes = sorted({k.split(" | ")[0] for k in bench})
    style(support)
    fig, ax = plt.subplots(figsize=(7.0, 2.2) if support == "papier" else (11.5, 4.4))
    y = np.arange(len(requetes))
    for decalage, (format_, couleur) in zip((-.19, .19), (("CSV bronze", S2), ("Parquet silver", S1))):
        valeurs = [float(np.median(bench[f"{r} | {format_}"]["ms"])) for r in requetes]
        ax.barh(y + decalage, valeurs, height=.34, color=couleur, label=format_)
        for yi, v in zip(y + decalage, valeurs):
            # Décalage en points et non en espaces : en SVG (svg.fonttype none), le navigateur supprime les
            # espaces de tête et l'étiquette collait à la barre dans le PDF.
            ax.annotate(f"{fr(v)} ms", (v, yi), xytext=(4, 0), textcoords="offset points", va="center",
                        fontsize=plt.rcParams["font.size"] * .92)
    gains = [np.median(bench[f"{r} | CSV bronze"]["ms"]) / max(np.median(bench[f"{r} | Parquet silver"]["ms"]), 1)
             for r in requetes]
    ax.set_yticks(y, [f"{r}\n(× {fr(g, 1)})" for r, g in zip(requetes, gains)])
    ax.invert_yaxis(); ax.grid(axis="y", visible=False)
    ax.set_xlabel("durée médiane de 3 passages (ms)")
    ax.set_xlim(0, max(np.median(v["ms"]) for v in bench.values()) * 1.25)
    ax.xaxis.set_major_formatter(FuncFormatter(lambda x, _: fr(x)))
    ax.legend(loc="lower left", bbox_to_anchor=(0, 1), ncols=2, borderaxespad=.3)
    return fig


QUALITE_TYPES = (("doublon", "Doublons", "id_message déjà vu"),
                 ("retard", "Retards de moins de 10 min", "horodatage antérieur au dernier reçu pour la parcelle"),
                 ("retard_long", "Retards de plus de 10 min", "idem, au-delà du watermark"),
                 ("hors_plage", "Valeurs hors plage", "bornes physiques par capteur"),
                 ("pic", "Pics", "écart de plus de 6 °C à la moyenne des voisins à ± 10 min"),
                 ("panne", "Pannes", "trou d'au moins 30 min dans la série"))


def comptes_qualite(q):
    """Par type de défaut : (injectés, détectés, communs), d'après les effectifs et non les taux arrondis."""
    out = {}
    for cle, _, _ in QUALITE_TYPES:
        x = q.get(cle) or {}
        if "injectes" in x:
            out[cle] = (x["injectes"], x["detectes"], x["communs"])
        elif "injectees" in x:                  # pannes : intervalles retrouvés, pas des identifiants
            out[cle] = (x["injectees"], x["detectees"], x["retrouvees"])
    return out


def bilan_qualite(q):
    c = comptes_qualite(q)
    return dict(comptes=c, injectes=sum(i for i, _, _ in c.values()), manques=sum(i - k for i, _, k in c.values()),
                faux=sum(dt - k for _, dt, k in c.values()),
                rappel_min=min((k / i for i, _, k in c.values() if i), default=None),
                precision_min=min((k / dt for _, dt, k in c.values() if dt), default=None),
                types_manques=[cle for cle, (i, _, k) in c.items() if k < i],
                types_faux=[cle for cle, (_, dt, k) in c.items() if dt > k])


SAISONS = (("printemps", (3, 4, 5), "de mars à mai"), ("été-automne", (6, 7, 8, 9, 10, 11), "de juin à novembre"),
           ("hiver", (12, 1, 2), "de décembre à février"))


def lecture_saison(saison):
    """Portée par saison : médiane des médianes mensuelles, extrêmes, ajustements arrêtés au plafond."""
    out = {}
    for nom, mois, libelle in SAISONS:
        lignes = [s for s in saison if s["mois"] in mois]
        if not lignes:
            continue
        huit = [s["portee_8j_mediane_km"] for s in lignes if s.get("portee_8j_mediane_km")]
        out[nom] = dict(libelle=libelle, mediane_km=float(np.median([s["portee_mediane_km"] for s in lignes])),
                        mediane_8j_km=float(np.median(huit)) if huit else None,
                        mois_min_km=min(s["portee_mediane_km"] for s in lignes),
                        mois_max_km=max(s["portee_mediane_km"] for s in lignes),
                        min_km=min(s["portee_min_km"] for s in lignes), max_km=max(s["portee_max_km"] for s in lignes),
                        annees=sum(s["annees"] for s in lignes),
                        au_plafond=sum(s["au_plafond"] for s in lignes) if all("au_plafond" in s for s in lignes) else None)
    return out


def fig_saison(d, support="papier"):
    """M4 : portée de la variante retenue en octobre 2026, réajustée chaque mois, par mois calendaire (2019-2026)."""
    saison = get(d, "m4.saison", [])
    style(support)
    fig, ax = plt.subplots(figsize=(7.0, 2.6) if support == "papier" else (11.5, 4.8))
    x = [s["mois"] for s in saison]
    ax.fill_between(x, [s["portee_min_km"] for s in saison], [s["portee_max_km"] for s in saison],
                    color=S1, alpha=.13, lw=0, label="étendue sur les années")
    ax.plot(x, [s["portee_mediane_km"] for s in saison], color=S1, marker="o", ms=4 if support == "papier" else 8,
            label="médiane des cartes mensuelles")
    huit = [(s["mois"], s["portee_8j_mediane_km"]) for s in saison if s.get("portee_8j_mediane_km")]
    if huit:
        ax.plot(*zip(*huit), color=S3, marker="D", ms=3.5 if support == "papier" else 7, lw=1.3,
                label="médiane des composites 8 jours")
    ref = d["modeles_ref"]["selected"]["range_km"]
    ax.axhline(ref, color=S2, lw=1.1)
    # Hors du cadre, à droite (x en fraction des axes) : en x = 12,3 le texte mordait sur décembre dans le PDF.
    ax.text(1.01, ref, f"géostatistique finale,\noctobre 2026 : {fr(ref, 2)} km", va="center", color=ENCRE,
            fontsize=plt.rcParams["font.size"] * .9, transform=ax.get_yaxis_transform(), clip_on=False)
    ax.set_xticks(range(1, 13), ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.",
                                 "nov.", "déc."])
    ax.set_ylabel("portée pratique (km)"); ax.set_xlim(.6, 12.4); ax.set_ylim(bottom=0)
    # Légende au-dessus du cadre : dans le cadre, elle masquait les pics de l'étendue (février, août, décembre).
    ax.legend(loc="lower left", bbox_to_anchor=(0, 1.0), ncols=3, borderaxespad=.3)
    return fig


def fig_variogramme_ndvi(d, support="papier"):
    """M4 : semi-variogramme expérimental NDVI au pixel (10 m), toutes les paires de la zone."""
    v = get(d, "lac.ndvi_variogramme", {})
    classes = v.get("classes", [])
    style(support)
    fig, ax = plt.subplots(figsize=(7.0, 2.4) if support == "papier" else (11.5, 4.6))
    h = np.array([c["distance_m"] for c in classes]) / 1000
    g = np.array([c["gamma"] for c in classes])
    ax.plot(h, g, color=S1, marker="o", ms=2.5 if support == "papier" else 5, lw=1.4)
    ax.set_xlabel("distance h (km)"); ax.set_ylabel("γ(h) (NDVI²)"); ax.set_ylim(bottom=0)
    return fig


MODELES_FR = {"spherical": "sphérique", "exponential": "exponentiel", "gaussian": "gaussien", "linear": "linéaire"}
METHODES_FR = {"ordinary": "ordinaire", "universal": "universel", "external": "dérive externe"}


def variante(methode, modele):
    """« ordinaire, gaussien » : méthode de krigeage et modèle de variogramme, en français."""
    return f"{METHODES_FR.get(methode, methode)}, {MODELES_FR.get(modele, modele)}"


def secondes_lentes_panne(panne):
    """Secondes de production, entre la demande d'arrêt et celle de redémarrage, dont la latence médiane dépasse 1 s."""
    arret, reprise = fenetre_panne(panne.get("chronologie"))
    if arret is None or reprise is None:
        return []
    return [s["t"] for s in get(panne, "production.secondes") or []
            if int(arret) <= s["t"] < reprise and (s.get("p50_ms") or 0) >= 1000]


def attente_panne(panne):
    """Phrase du rapport : l'attente touche toute la production, pas seulement les partitions du broker arrêté."""
    lentes = secondes_lentes_panne(panne)
    if not lentes:
        return ""
    return (f"De la {lentes[0]}<sup>e</sup> à la {lentes[-1]}<sup>e</sup> seconde, la médiane de chaque seconde dépasse "
            "1 s : avec acks=all, toutes les partitions attendent que leur ISR exclue le broker arrêté, et non les seules "
            "partitions qu'il dirigeait. ")


def enumerer(elements, singulier, pluriel):
    """[2, 4] -> « les partitions 2 et 4 » ; [3] -> « la partition 3 » ; [] -> « – »."""
    elements = [str(e) for e in elements]
    if not elements:
        return "–"
    if len(elements) == 1:
        return f"{singulier} {elements[0]}"
    return f"{pluriel} {', '.join(elements[:-1])} et {elements[-1]}"


def nouveaux_leaders(leaders):
    """{"0": 1, "5": 2} -> « le broker 1 (partition 0) et le broker 2 (partition 5) » ; un seul : « le broker 1 »."""
    par_broker = {}
    for partition, broker in sorted(leaders.items(), key=lambda x: int(x[0])):
        par_broker.setdefault(broker, []).append(partition)
    if not par_broker:
        return "–"
    if len(par_broker) == 1:
        return f"le broker {next(iter(par_broker))}"
    return " et ".join(f"le broker {b} (partition{'s' if len(ps) > 1 else ''} {' et '.join(ps)})"
                       for b, ps in sorted(par_broker.items()))


def arret_propre(resume):
    """Phrase sur l'arrêt du broker : code de sortie et rechargement de ses journaux, s'ils ont été mesurés."""
    code, journaux = resume.get("code_sortie_broker"), resume.get("rechargement_journaux") or {}
    if code is None:
        return ""
    texte = ("Le broker termine son arrêt contrôlé (code de sortie 143) : il cède ses leaders avant de s'arrêter"
             if code == 143 else f"Le broker est tué avant la fin de son arrêt (code {code})")
    if journaux.get("journaux"):
        texte += (f" ; au redémarrage, il recharge ses {fr(journaux['journaux'])} journaux en "
                  f"{fr(journaux['duree_ms'] / 1000, 1, 's')}"
                  + (", sans les relire" if journaux.get("arret_precedent_propre") else ", en les relisant"))
    return texte + ". "


def fenetre_panne(chronologie):
    """Début et fin de l'arrêt du broker (s) : demandes de docker compose stop et start, sinon leurs retours
    (anciennes mesures, qui ne notaient que la fin de chaque commande)."""
    ev = {e["evenement"]: e["t_s"] for e in chronologie or []}

    def premier(*motifs):
        return next((x for motif in motifs for k, x in ev.items() if motif in k), None)

    return premier("arrêt de", "arrêté"), premier("redémarrage de", "redémarré")


def fig_panne(d, support="papier"):
    """M1 : latence d'acquittement, seconde par seconde, pendant l'arrêt d'un broker (production continue)."""
    panne = d["panne"]
    secondes = get(panne, "production.secondes") or []
    arret, reprise = fenetre_panne(panne.get("chronologie"))
    style(support)
    fig, ax = plt.subplots(figsize=(7.0, 2.3) if support == "papier" else (11.5, 4.6))
    t = [s["t"] for s in secondes]
    ax.plot(t, [s["max_ms"] if s["max_ms"] is not None else np.nan for s in secondes], color=S2, lw=1.2,
            label="latence maximale de la seconde")
    ax.plot(t, [s["p50_ms"] if s["p50_ms"] is not None else np.nan for s in secondes], color=S1, lw=1.8,
            label="latence médiane de la seconde")
    ax.set_yscale("log")
    if arret is not None and reprise is not None:
        ax.axvspan(arret, reprise, color=CONTEXTE, alpha=.22, lw=0)
        ax.text((arret + reprise) / 2, .97, f"{panne.get('broker_arrete', 'broker')} arrêté", transform=ax.get_xaxis_transform(),
                ha="center", va="top", color=ENCRE)
    ax.set_xlabel("secondes depuis le début de la production")
    ax.set_ylabel("latence d'acquittement (ms)")
    ax.set_xlim(0, max(t) if t else 1)
    ax.legend(loc="upper right", ncols=2, bbox_to_anchor=(1, 1.16))
    return fig


def recette_http(d):
    """Phrase du rapport sur scripts/verifier_application.py (data/gold/verification_routes.json)."""
    r = d.get("routes") or {}
    if not r.get("controles"):
        return "Recette HTTP : " + manquant("passage de verifier_application.py")
    bilan = ("toutes reçoivent le code attendu" if r["reussis"] == r["controles"]
             else f"{r['reussis']} reçoivent le code attendu, {r['controles'] - r['reussis']} non")
    return (f"Recette HTTP : <code>scripts/verifier_application.py</code> envoie {r['controles']} requêtes aux "
            f"{r['routes_couvertes']} routes de l'application en marche, dont {r['refus_attendus']} doivent être refusées "
            f"(entrée invalide, parcelle absente ou verrouillée) : {bilan}, et "
            f"{'aucune ne renvoie' if not r['erreurs_500'] else str(r['erreurs_500']) + ' renvoient'} d'erreur serveur. "
            f"Les réponses JSON sont relues en JSON strict, sans NaN ni Infinity. Passage du "
            f"{date_fr(datetime.fromisoformat(r['verifie_le']))}.")


def continuite(c):
    """Paragraphe du rapport sur la continuité du flux (data/gold/rattrapage_essai.json, rattrapage.py --essai)."""
    if c.get("absentes_hors_pannes") is None:
        return manquant("rattrapage_essai.json")
    debut, fin = datetime.fromisoformat(c["debut"]), datetime.fromisoformat(c["fin"])
    flux = (f"l'historique de {fr(c['historique_direct_min'])} minutes que le simulateur envoie à son démarrage, "
            "puis le temps réel" if c.get("historique_direct_min") else "le flux temps réel de la passe finale")
    bilan = ("toutes des pannes de capteur simulées, donc des silences voulus : rien n'est à republier"
             if c["absentes_hors_pannes"] == 0 else
             f"pour {fr(c['absentes_pannes_direct'])} des pannes simulées ; les {fr(c['absentes_hors_pannes'])} autres "
             "sont des pertes, à republier")
    return ("Une plage de mesures perdue se comble avec <code>scripts/rattrapage.py</code> : il régénère la plage avec "
            "la graine du simulateur, ne republie que les messages absents de Cassandra, puis recalcule depuis Cassandra "
            "les fenêtres de 5 minutes que le watermark a écartées. Son mode d'essai ne publie rien. La plage contrôlée "
            f"va du {date_fr(debut)} à {debut:%H:%M} au {date_fr(fin)} à {fin:%H:%M} UTC, soit {fr(c['minutes'])} minutes : "
            f"{flux}. Cassandra y contient {fr(c['presentes'])} mesures sur les {fr(c['grille'])} de la grille complète "
            f"(parcelles × capteurs × minutes). Les {fr(c['absentes'])} absentes sont {bilan}.")


def figures_rapport(d):
    """Figures SVG du rapport (les mesures absentes donnent une note à la place de la figure)."""
    out = {}
    for nom, fonction, condition in (
            ("carte", fig_carte, True), ("benchmark", fig_benchmark, bool(get(d, "lac.benchmark"))),
            ("panne", fig_panne, bool(get(d, "panne.production.secondes"))),
            ("saison", fig_saison, bool(get(d, "m4.saison"))),
            ("variogramme_ndvi", fig_variogramme_ndvi, bool(get(d, "lac.ndvi_variogramme.classes")))):
        out[nom] = svg(fonction(d)) if condition else manquant(f"figure {nom}")
    return out


# ---------------------------------------------------------------- schéma d'architecture (rapport et présentation)

# Boîtes : identifiant -> (colonne, ligne, libellé, détail, famille). Colonnes : sources, ingestion,
# traitement, stockage, service. Familles : flux (capteurs), lots (satellite), service, référentiel.
ARCHI_COLONNES = ["Sources", "Ingestion", "Traitement", "Stockage", "Service"]
ARCHI_BOITES = {
    "capteurs": (0, 0, "Capteurs simulés", "100 parcelles × 4, 1/min", "flux"),
    "f5": (0, 1, "AgriParcelles F5", "SpatiaLite + outbox", "ref"),
    "sat": (0, 2.6, "Sentinel-2, MODIS, VIIRS", "NDVI 10 m, LST 1 km", "lots"),
    "era5": (0, 3.6, "ERA5-Land", "horaire 2019-2026", "lots"),
    "kafka": (1, .5, "Kafka", "3 brokers, RF 3", "flux"),
    "bronze": (1, 3.1, "HDFS bronze", "CSV gz bruts", "lots"),
    "stream": (2, .5, "Spark Streaming", "watermark 10 min", "flux"),
    "batch": (2, 3.1, "Spark lots", "fusion LST, NDVI, M4", "lots"),
    "cassandra": (3, 0, "Cassandra", "brut, TTL 90 j", "flux"),
    "valkey": (3, 1, "Valkey", "dernière valeur, pub/sub", "service"),
    "timescale": (3, 2, "TimescaleDB", "séries, PostGIS", "service"),
    "gold": (3, 3, "HDFS silver/gold", "Parquet partitionné", "lots"),
    "qdrant": (3, 4, "Qdrant", "profils NDVI, Euclid", "lots"),
    "flask": (4, 2, "API Flask", "F1-F12, SSE", "service"),
}
ARCHI_FLECHES = [("capteurs", "kafka", "flux"), ("f5", "kafka", "ref"), ("kafka", "stream", "flux"),
                 ("stream", "cassandra", "flux"), ("stream", "valkey", "flux"), ("stream", "timescale", "flux"),
                 ("sat", "bronze", "lots"), ("era5", "bronze", "lots"), ("bronze", "batch", "lots"),
                 ("batch", "gold", "lots"), ("batch", "timescale", "lots"), ("batch", "qdrant", "lots"),
                 ("cassandra", "flask", "service"), ("valkey", "flask", "service"), ("timescale", "flask", "service"),
                 ("gold", "flask", "service"), ("qdrant", "flask", "service")]
ARCHI_COULEURS = {"flux": S2, "lots": S1, "service": GRIS, "ref": S3}


def archi_geometrie(largeur=1000, hauteur=440, marge=6, boite=(162, 52)):
    """Positions (x, y, w, h) des boîtes dans un repère largeur x hauteur (y vers le bas)."""
    w, h = boite
    pas_x = (largeur - 2 * marge - w) / (len(ARCHI_COLONNES) - 1)
    haut, bas = 34, hauteur - marge - h - 22
    return {k: (marge + c * pas_x, haut + l * (bas - haut) / 4, w, h) for k, (c, l, *_r) in ARCHI_BOITES.items()}


def fig_architecture():
    """Schéma SVG écrit à la main : texte net à l'impression, couleurs des deux chemins."""
    L, H = 1000, 440
    pos = archi_geometrie(L, H)
    morceaux = [f'<svg viewBox="0 0 {L} {H}" width="100%" xmlns="http://www.w3.org/2000/svg" '
                f'font-family="Segoe UI" font-size="13">',
                '<defs>' + "".join(
                    f'<marker id="m{k}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" '
                    f'orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="{c}"/></marker>'
                    for k, c in ARCHI_COULEURS.items()) + '</defs>']
    x0 = pos["capteurs"][0]
    pas = (pos["flask"][0] - x0) / (len(ARCHI_COLONNES) - 1)
    for i, titre in enumerate(ARCHI_COLONNES):
        morceaux.append(f'<text x="{x0 + i * pas + pos['capteurs'][2] / 2:.1f}" y="16" text-anchor="middle" fill="{GRIS}" '
                        f'font-size="12" letter-spacing=".6">{titre.upper()}</text>')
    for a, b, famille in ARCHI_FLECHES:
        xa, ya, wa, ha = pos[a]
        xb, yb, wb, hb = pos[b]
        x1, y1, x2, y2 = xa + wa, ya + ha / 2, xb - 4, yb + hb / 2
        xm = (x1 + x2) / 2
        morceaux.append(f'<path d="M{x1:.1f},{y1:.1f} C{xm:.1f},{y1:.1f} {xm:.1f},{y2:.1f} {x2:.1f},{y2:.1f}" '
                        f'fill="none" stroke="{ARCHI_COULEURS[famille]}" stroke-width="1.6" '
                        f'marker-end="url(#m{famille})"/>')
    for k, (x, y, w, h) in pos.items():
        _, _, titre, detail, famille = ARCHI_BOITES[k]
        morceaux.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{w}" height="{h}" rx="6" fill="white" '
                        f'stroke="{ARCHI_COULEURS[famille]}" stroke-width="1.4"/>'
                        f'<text x="{x + w / 2:.1f}" y="{y + 22:.1f}" text-anchor="middle" font-weight="600" '
                        f'fill="{ENCRE}">{html.escape(titre)}</text>'
                        f'<text x="{x + w / 2:.1f}" y="{y + 40:.1f}" text-anchor="middle" fill="{GRIS}" '
                        f'font-size="11.5">{html.escape(detail)}</text>')
    legende = [("flux capteurs (A)", "flux"), ("lots satellite", "lots"), ("service", "service"), ("référentiel F5", "ref")]
    for i, (libelle, famille) in enumerate(legende):
        x = 10 + i * 170
        morceaux.append(f'<line x1="{x}" y1="{H - 8}" x2="{x + 26}" y2="{H - 8}" stroke="{ARCHI_COULEURS[famille]}" '
                        f'stroke-width="2.4"/><text x="{x + 32}" y="{H - 4}" fill="{ENCRE}" font-size="12">{libelle}</text>')
    return "".join(morceaux) + "</svg>"


def fig_workflow():
    """Schéma du workflow (scripts/schema_workflow.py), en SVG pour rester vectoriel dans le PDF ; refait s'il manque."""
    chemin = FIG / "workflow_application.svg"
    if not chemin.exists():
        subprocess.run([sys.executable, str(ROOT / "scripts" / "schema_workflow.py"), "--sans-png"], check=True)
    return (f'<img src="{chemin.resolve().as_uri()}" '
            'alt="Workflow de l\'application, des sources aux pages / et /haouz : un trait de couleur par flux">')


# ---------------------------------------------------------------- impression

CSS = f"""
@page {{ size: A4; margin: 16mm 16mm 18mm 16mm;
  @bottom-left {{ content: "AgriData Lake, zone Z6, groupe 8"; font: 7.5pt "Segoe UI"; color: {GRIS}; }}
  @bottom-right {{ content: counter(page) " / " counter(pages); font: 7.5pt "Segoe UI"; color: {GRIS}; }} }}
@page couverture {{ margin: 0; @bottom-left {{ content: none; }} @bottom-right {{ content: none; }} }}
@page paysage {{ size: A4 landscape; margin: 12mm 14mm 16mm 14mm; }}
* {{ box-sizing: border-box; }}
html {{ -webkit-print-color-adjust: exact; print-color-adjust: exact; }}
body {{ margin: 0; font: 9.4pt/1.42 "Segoe UI", sans-serif; color: {ENCRE}; hyphens: auto; }}
h1 {{ font: 600 17pt/1.15 Bahnschrift, "Segoe UI", sans-serif; color: {VERT}; margin: 0 0 7pt; break-after: avoid; }}
h2 {{ font: 600 11.5pt/1.2 Bahnschrift, "Segoe UI", sans-serif; color: {VERT}; margin: 11pt 0 4pt; break-after: avoid; }}
h3 {{ font-size: 9.6pt; font-weight: 600; margin: 8pt 0 2pt; break-after: avoid; }}
p {{ margin: 0 0 5pt; text-align: justify; }}
ul {{ margin: 0 0 6pt; padding-left: 13pt; }} li {{ margin-bottom: 2pt; }}
.chapitre {{ break-before: page; }}
.paysage {{ page: paysage; }}
.paysage figure {{ margin: 0; }}
table {{ border-collapse: collapse; width: 100%; margin: 3pt 0 8pt; font-size: 8pt; line-height: 1.3;
  font-variant-numeric: tabular-nums; break-inside: avoid; }}
th {{ text-align: left; font-weight: 600; border-bottom: 1pt solid {VERT}; padding: 2.5pt 4pt; vertical-align: bottom; }}
td {{ border-bottom: .4pt solid {FILET}; padding: 2.5pt 4pt; vertical-align: top; }}
.n {{ text-align: right; white-space: nowrap; }}
table.dense {{ font-size: 7.4pt; }}
figure {{ margin: 4pt 0 8pt; break-inside: avoid; }}
figure svg, figure img {{ display: block; width: 100%; height: auto; }}
figcaption {{ font-size: 7.8pt; color: {GRIS}; margin-top: 2pt; }}
pre {{ font: 7.3pt/1.35 "Cascadia Mono", Consolas, monospace; background: {FOND}; padding: 5pt 7pt; margin: 3pt 0 7pt;
  border-radius: 3pt; white-space: pre-wrap; break-inside: avoid; }}
code {{ font: 8pt "Cascadia Mono", Consolas, monospace; }}
.encadre {{ background: {FOND}; padding: 6pt 9pt; border-radius: 3pt; margin: 4pt 0 8pt; break-inside: avoid; }}
.encadre p:last-child {{ margin-bottom: 0; }}
.tuiles {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 7pt; margin: 6pt 0 10pt; }}
.tuile {{ background: {FOND}; border-radius: 3pt; padding: 6pt 8pt; }}
.tuile b {{ display: block; font: 600 15pt/1.1 Bahnschrift, "Segoe UI", sans-serif; color: {VERT}; }}
.tuile span {{ font-size: 7.8pt; line-height: 1.25; display: block; margin-top: 2pt; }}
.deux {{ display: grid; grid-template-columns: 1fr 1fr; gap: 12pt; }}
.manque {{ background: #fde3d4; color: #8a2f00; font-weight: 600; }}
.note {{ font-size: 7.8pt; color: {GRIS}; }}
.couverture {{ page: couverture; height: 297mm; position: relative; }}
.couverture img {{ width: 210mm; height: 150mm; object-fit: cover; display: block; }}
.couverture .bloc {{ padding: 16mm 18mm 0; }}
.couverture h1 {{ font-size: 30pt; margin-bottom: 5pt; }}
.couverture .sous {{ font: 400 14pt/1.3 Bahnschrift, "Segoe UI"; color: {ENCRE}; margin-bottom: 18pt; }}
.couverture .meta {{ font-size: 10.5pt; line-height: 1.6; }}
.couverture .credit {{ position: absolute; bottom: 12mm; left: 18mm; right: 18mm; font-size: 7.5pt; color: {GRIS}; }}
"""


def document(titre, corps):
    return (f'<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8"><title>{html.escape(titre)}</title>'
            f"<style>{CSS}</style></head><body>{corps}</body></html>")


def imprimer(page_html, pdf, garder_html=False):
    """HTML -> PDF par Edge sans interface ; renvoie le nombre de pages."""
    dossier = OUT / "html"
    dossier.mkdir(parents=True, exist_ok=True)
    source = dossier / (pdf.stem + ".html")
    source.write_text(page_html, encoding="utf-8")
    subprocess.run([EDGE, "--headless=new", "--disable-gpu", "--no-pdf-header-footer", "--no-first-run",
                    f"--print-to-pdf={pdf}", source.resolve().as_uri()], check=True, capture_output=True, timeout=180)
    pages = len(re.findall(rb"/Type\s*/Page[^s]", pdf.read_bytes()))
    if not garder_html:
        source.unlink()
    return pages


# ---------------------------------------------------------------- valeurs mises en forme

def val(d, chemin, decimales=0, unite="", facteur=1):
    """Valeur mesurée mise en forme, ou marque visible si la mesure manque."""
    x = get(d, chemin)
    if isinstance(x, bool):
        return "oui" if x else "non"
    if isinstance(x, (int, float)):
        return fr(x * facteur, decimales, unite)
    if x is None or isinstance(x, (dict, list)):
        return manquant(chemin.split(".")[-1])
    return html.escape(str(x))


def mediane(valeurs):
    return float(np.median(valeurs)) if valeurs else None


def gain_parquet(d, requete):
    b = get(d, "lac.benchmark", {})
    csv_, pq = b.get(f"{requete} | CSV bronze"), b.get(f"{requete} | Parquet silver")
    return mediane(csv_["ms"]) / max(mediane(pq["ms"]), 1) if csv_ and pq else None


def octets(n, decimales=1):
    if n is None:                               # taille non relevée : signalée, comme toute mesure absente
        return manquant("taille")
    for unite, taille in (("Go", 1e9), ("Mo", 1e6), ("ko", 1e3)):
        if n >= taille:
            return fr(n / taille, decimales, unite)
    return fr(n, 0, "o")


def periode_rejeu(d):
    debut = get(d, "defauts.debut")
    if not debut:
        return None, None
    a = datetime.fromisoformat(debut)
    b = a + timedelta(minutes=get(d, "defauts.minutes", 0))
    return a, b


MOIS_LONGS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
              "novembre", "décembre"]


def date_fr(x):
    return f"{x.day} {MOIS_LONGS[x.month - 1]} {x.year}" if x else "–"


# ---------------------------------------------------------------- rapport : sections

def couverture():
    photo = (PHOTOS / "ouirgane_oliviers.jpg").resolve().as_uri()
    return f"""<section class="couverture"><img src="{photo}" alt="">
<div class="bloc"><h1>AgriData Lake, Al Haouz</h1>
<div class="sous">{typo("Zone Z6 : flux de capteurs, lac satellite et géostatistique distribuée au service d'AgriParcelles")}</div>
<div class="meta">Projet fédérateur Big Data &amp; NoSQL, rapport technique<br>
Groupe 8 : Youssef Sabri et Idriss Lemnouni<br>
{typo("Socle commun, spécialisations A (flux) et D (vecteurs)")}<br>Décembre 2026</div></div>
<div class="credit">{typo("Photo : oliveraies et village d'Ouirgane, province d'Al Haouz. Timothy A. Gonsalves, Wikimedia Commons, licence CC BY-SA 4.0.")}</div></section>"""


def synthese(d):
    vol = get(d, "demo.volumes", {})
    gel = get(d, "demo.m3_gel", {})
    visible = gel.get("sse_apres_envoi_s", gel.get("valkey_apres_envoi_s"))
    variantes = get(d, "m4.octobre_2026.variantes") or []
    gain = gain_parquet(d, "LST octobre 2026")
    appels = get(d, "demo.m8_cache.f6_ndvi.appels") or []
    chiffres = [
        (millions(vol["enregistrements_ingeres"]) if vol.get("enregistrements_ingeres") else manquant("volume"),
         "enregistrements ingérés, pour un seuil de 30 M"),
        (val(d, "defauts.debit_msg_s"), "messages/s soutenus pendant le rejeu de 30 jours (acks=all, RF 3)"),
        (f"{val(d, 'panne.resume.manquants')} et {val(d, 'panne.resume.doublons')}",
         "message perdu et doublon pendant l'arrêt d'un broker"),
        (fr(visible, 1, "s") if visible is not None else manquant("gel"),
         "entre la fin du scénario froid et l'alerte de gel dans le navigateur"),
        (f"{sum(v['conforme'] for v in variantes)} sur {len(variantes)}" if variantes else manquant("M4"),
         "variantes d'octobre 2026 identiques à la géostatistique finale"),
        (val(d, "demo.m5_cassandra.mediane_ms", 1, "ms"), "médiane de lecture des 24 h d'une parcelle dans Cassandra"),
        (f"× {fr(gain, 1)}" if gain else manquant("benchmark"), "Parquet partitionné contre CSV, même requête"),
        (f"{fr(appels[0]['client_ms'] / 1000, 1, 's')} → {fr(appels[1]['client_ms'], 0, 'ms')}"
         if len(appels) == 2 and "client_ms" in appels[1] else manquant("F6"),
         "réponse NDVI de F6 sans puis avec le cache Valkey"),
    ]
    grille = [("Architecture et choix de chaque store par son motif d'accès", "4", "2"),
              ("Modélisation et requêtes des stores", "4", "7, 8"),
              ("Ingestion Kafka et flux : doublons, retards, alertes", "3", "3, 5"),
              ("Géostatistique distribuée M4", "3", "6"),
              ("Lac de données et lots Spark", "2", "4"),
              ("Qualité des données et mesures de performance", "2", "5, 10"),
              ("Intégration de F8 à F12 dans AgriParcelles", "2", "9")]
    n, surface = len(d["parcelles"]), sum(p["superficie_ha"] for p in d["parcelles"])
    return f"""<section class="chapitre"><h1>Synthèse</h1>
{p(f"AgriData Lake prolonge AgriParcelles : les mêmes parcelles et les mêmes écrans, alimentés désormais par des flux continus et des séries longues. La zone Z6 regroupe {n} parcelles ({fr(surface, 1)} ha) de la province d'Al Haouz. Chacune porte quatre capteurs simulés (température de l'air et du sol, humidité du sol, pluie) qui émettent une mesure par minute ; les images Sentinel-2, MODIS et VIIRS de 2019 à 2026 alimentent le lac.")}
{p("Deux chemins se partagent la pile. Le <b>flux</b> va des capteurs à Kafka puis à Spark Structured Streaming, qui écrit le brut dans Cassandra, les fenêtres de 5 minutes dans TimescaleDB et la dernière valeur dans Valkey. Les <b>lots</b> partent des exports bruts déposés dans HDFS (bronze, silver, gold) ; Spark y fusionne la LST, agrège le NDVI et ajuste les variogrammes, puis la couche de service publie les résultats dans TimescaleDB et Qdrant. Le navigateur ne parle qu'à l'API Flask.")}
{tuiles(chiffres)}
{p("Toutes les valeurs de ce rapport sont lues dans les fichiers de mesures que les scripts écrivent dans <code>data/gold/</code> ; le générateur (<code>scripts/livrables.py</code>) n'en saisit aucune à la main.", "note")}
<h2>Où trouver chaque critère de la grille</h2>
{tableau(["Critère", "Points", "Section"], grille, num=(1, 2), largeurs=["70%", "12%", "18%"])}</section>"""


def section_donnees(d, figs):
    parcelles = d["parcelles"]
    surface = sum(q["superficie_ha"] for q in parcelles)
    autres = sum(q["culture"] == "Autre" for q in parcelles)
    lst = get(d, "lac.lst.bronze", {})
    modis, viirs = lst.get("MODIS", {}), lst.get("VIIRS_SNPP", {})
    ndvi = get(d, "lac.ndvi", {})
    vol = get(d, "demo.volumes", {})
    debut, fin = periode_rejeu(d)
    px_parcelle = ndvi.get("bronze_lignes", 0) / max(ndvi.get("dates", 1), 1) / len(parcelles)
    meteo = get(vol, "timescale_lignes.meteo_horaire")
    lignes = [
        ["Capteurs simulés (t_air, t_sol, hum_sol, pluie)", "4 × 100 parcelles, 1 mesure par minute",
         f"30 jours rejoués du {date_fr(debut)} au {date_fr(fin)}, puis flux direct", val(d, "defauts.messages"),
         "Kafka → Cassandra, TimescaleDB, Valkey"],
        ["NDVI Sentinel-2 L2A au pixel, masque SCL", f"10 m, {fr(px_parcelle)} pixels par parcelle et par date",
         f"2019 à 2026, {val(d, 'lac.ndvi.dates')} dates", val(d, "lac.ndvi.bronze_lignes"), "HDFS → TimescaleDB, Qdrant"],
        ["LST jour MODIS Terra MOD11A2 v061", "1 km, composites de 8 jours",
         f"2019 à 2026, {fr(modis.get('composites'))} composites", fr(modis.get("pixels")), "HDFS → Spark (M4)"],
        ["LST jour VIIRS S-NPP VNP21A2 v002", "1 km, composites de 8 jours",
         f"2019 à avril 2024, {fr(viirs.get('composites'))} composites", fr(viirs.get("pixels")), "HDFS → calibration MODIS"],
        ["ERA5-Land horaire (pluie ERA5)", f"0,1°, 1 heure, {fr(d.get('era5_cellules')) if d.get('era5_cellules') else manquant('cellules')} cellules",
         "2019 à 2026", fr(meteo) if meteo else manquant("météo"),
         "HDFS → TimescaleDB (degrés-jours)"],
    ]
    total = vol.get("enregistrements_ingeres")
    return f"""<section><h1>1. Zone, sources et volumes</h1>
{figure(figs["carte"], "Figure 1. La zone Z6, province d'Al Haouz (contour FAO GAUL 2025), et ses 100 parcelles, en UTM 29N.")}
{p(f"Les 100 contours sont ceux de l'application AgriParcelles finale, numérotés de Z6-0001 à Z6-0100 selon le format imposé. La zone Z6 est la province d'Al Haouz entière (contour FAO GAUL 2025) ; {'toutes les parcelles y sont' if all(q.get('dans_province', True) for q in parcelles) else str(sum(not q.get('dans_province', True) for q in parcelles)) + ' parcelles débordent son contour'}. La parcelle moyenne mesure {fr(surface / len(parcelles), 2)} ha, proche de l'hypothèse de 3 ha du cahier des charges. Les {len(parcelles) - autres} parcelles saisies au départ portent une culture ; les {autres} autres, numérisées sur le NDVI Sentinel-2 dans toute la province pour le krigeage, portent « Autre ». Le contrôle de culture (F10) et les corrélations par culture (M5) ne reposent donc que sur {len(parcelles) - autres} parcelles. Cette limite revient aux sections 7 et 8.")}
{tableau(["Source", "Granularité", "Période", "Lignes", "Destination"], lignes, num=(3,), largeurs=["25%", "21%", "23%", "11%", "20%"])}
{p(f"Au total, la pile a ingéré <b>{millions(total, 2) if total else manquant('total')}</b> enregistrements : messages capteurs, pixels LST et NDVI du bronze, heures ERA5-Land. Le seuil de 30 millions par groupe est {'atteint' if vol.get('seuil_30_millions_atteint') else manquant('seuil')}. Les capteurs sont simulés ; les valeurs satellite et climatiques proviennent des sources citées en fin de rapport.")}</section>"""


def section_architecture(d):
    stores = [
        ["<b>Kafka 3.9</b> (KRaft, 3 brokers)", "mesures capteurs, événements parcelle (F5), alertes",
         "écriture continue, lecture ordonnée par parcelle, relecture depuis un offset",
         "journal répliqué ; l'ordre n'est garanti que dans une partition, d'où la clé num_parcelle",
         "6 partitions, RF 3, min.insync 2"],
        ["<b>HDFS 3.4</b> + Parquet", "exports bruts (bronze), séries nettoyées (silver), indicateurs (gold)",
         "lecture massive d'une zone sur une période, réécriture complète par les jobs",
         "fichiers immuables, format en colonnes, élagage par répertoire", "zone / annee / mois"],
        ["<b>Cassandra 5.0</b>", "brut capteurs sur 90 jours",
         "écriture intensive ; lecture des 24 h d'une parcelle",
         "écriture sans lecture préalable, partition bornée, TTL natif", "((num_parcelle, jour), ts DESC, capteur)"],
        ["<b>TimescaleDB 2.17</b> + PostGIS 3.5", "agrégats 5 min, NDVI et LST par parcelle, variogrammes, météo",
         "SQL temporel et spatial : fenêtres, jointures cultures et cellules ERA5, corrélations",
         "hypertables, agrégats continus, compression en colonnes, index spatiaux", "chunks de 7 j, 90 j ou 1 an"],
        ["<b>Valkey 8</b>", "dernière valeur, cache F6, index géographique, quota, alertes",
         "lecture par clé en moins d'une milliseconde, poussée vers le navigateur",
         "mémoire, TTL par clé, GEOSEARCH, pub/sub", "clés de l'annexe H"],
        ["<b>Qdrant 1.15</b>", "profils NDVI de 36 composites par parcelle et campagne",
         "10 plus proches voisins filtrés par campagne", "index HNSW, filtres sur le payload", "distance euclidienne"],
        ["<b>SpatiaLite</b> (F5)", "saisie des parcelles", "transaction locale de l'application web",
         "reste la base de saisie ; la table outbox publie parcelle.creee", "une base par application"],
    ]
    profils = [["socle", "kafka1-3, kafka-init, namenode, datanode, timescale, valkey, web, outbox ; jobs à la demande"],
               ["flux", "cassandra, cassandra-init, flux (Spark Streaming), simulateur"],
               ["vecteurs", "qdrant"]]
    return f"""<section class="chapitre"><h1>2. Architecture : un store par motif d'accès</h1>
{figure(fig_architecture(), "Figure 2. Les deux chemins de la donnée. Rouge brique : flux capteurs (spécialisation A) ; bleu-vert : lots satellite ; gris : service ; violet : référentiel F5. La figure 3 détaille ces chemins script par script, jusqu'aux pages de l'application.")}
{p("La parcelle est la clé pivot. Le même <code>num_parcelle</code> sert de clé de message Kafka, de partition Cassandra, de colonne de segmentation TimescaleDB, de champ du payload Qdrant et de membre de l'index géographique Valkey. Une parcelle se suit donc d'un store à l'autre sans table de correspondance.")}
{p("Chaque store a été retenu pour une requête précise, et non pour la technologie elle-même. Le tableau suivant part du motif d'accès et en déduit le store et sa clé.")}
{tableau(["Store", "Données", "Motif d'accès", "Pourquoi ce store", "Clé, partition"], stores, cls="dense", largeurs=["14%", "21%", "23%", "24%", "18%"])}
{p("MongoDB, YugabyteDB et Neo4j relèvent des spécialisations B et C, que le groupe n'a pas prises : F11 n'est pas livrée et les données de F10 viennent de Qdrant et du référentiel F5. SpatiaLite garde son rôle de base de saisie. La route Flask de F5 écrit la parcelle et l'événement dans la même transaction (table outbox) ; le service <code>outbox</code> relaie ensuite l'événement vers <code>parcelles.evenements</code>, avec une remise au moins une fois et un producteur idempotent.")}
<div class="paysage">{figure(fig_workflow(), "Figure 3. Workflow de l'application, des sources aux pages <code>/</code> et <code>/haouz</code>, d'après le code du projet. Rouge brique : flux capteurs ; bleu-vert : lots satellite et ERA5-Land ; violet : référentiel et écritures de F5 ; gris : lectures de l'API. Les codes F1 à F12 relient chaque route de l'API à sa fonction sur la page. Schéma : scripts/schema_workflow.py.")}</div>
<h2>Déploiement</h2>
{p("Un seul <code>docker-compose.yml</code>, organisé en profils, ne démarre que les services utiles. Le poste de développement (WSL 2, 8 cœurs, 7,6 Gio alloués à Docker) héberge toute la pile ; les jobs Spark tournent en mode local dans le conteneur <code>jobs</code>, un à la fois.")}
{tableau(["Profil", "Services"], profils, largeurs=["14%", "86%"])}</section>"""


def accord(n, singulier, pluriel=None):
    """« 0 manquant », « 1 doublon », « 3 doublons » (zéro et un au singulier, comme en français)."""
    if not isinstance(n, (int, float)) or isinstance(n, bool):
        return manquant(singulier)
    return f"{fr(n)} {singulier if abs(n) < 2 else (pluriel or singulier + 's')}"


def section_m1(d, figs):
    debit = get(d, "demo.m1_debit", {})
    rejeu = get(d, "demo.m1_rejeu", {})
    panne = get(d, "panne.resume", {})
    topics = [["capteurs.mesures", "6", "3", "2", "14 jours", "mesure (annexe A)"],
              ["parcelles.evenements", "6", "3", "2", "illimitée", "parcelle.creee (outbox F5)"],
              ["alertes", "6", "3", "2", "30 jours", "gel, stress hydrique, capteur muet"]]
    mesures = [
        ["Rejeu de 30 jours dans capteurs.mesures", f"{val(d, 'defauts.messages')} messages en {val(d, 'defauts.duree_s', 1, 's')}",
         f"<b>{val(d, 'defauts.debit_msg_s')} msg/s</b>"],
        ["Débit sur un topic temporaire (6 partitions, RF 3)",
         f"{fr(debit.get('messages'))} messages, {fr(debit.get('production_mo_s'), 1, 'Mo/s')}",
         f"<b>{fr(debit.get('production_msg_s'))} msg/s</b>, {accord(debit.get('erreurs_envoi'), 'erreur')}"],
        ["Contrôle par relecture du même topic", f"{fr(debit.get('relus'))} relus, {accord(debit.get('manquants'), 'manquant')}",
         f"{accord(debit.get('doublons'), 'doublon')}, {accord(debit.get('inversions_ordre_par_cle'), 'inversion')} d'ordre par clé"],
        ["Relecture depuis un offset passé", f"depuis {html.escape(str(rejeu.get('depuis', '–')))}",
         f"{fr(rejeu.get('relus'))} messages à {fr(rejeu.get('relecture_msg_s'))} msg/s"],
    ]
    chronologie = get(d, "panne.chronologie") or []
    arret, reprise = fenetre_panne(chronologie)
    etapes = "".join(f"<li><b>t = {fr(e['t_s'], 1)} s</b> : {typo(html.escape(e['evenement']))}</li>" for e in chronologie)
    leaders = panne.get("leaders_pendant_panne") or {}
    return f"""<section><h1>3. Ingestion Kafka (M1)</h1>
{p("Le script <code>infra/topics.sh</code> crée les trois topics, avec la clé <code>num_parcelle</code> pour tous. Avec trois réplicas et <code>min.insync.replicas = 2</code>, un producteur en <code>acks=all</code> continue d'écrire quand un broker tombe et ne perd aucun message acquitté.")}
{tableau(["Topic", "Partitions", "RF", "min.insync", "Rétention", "Contenu"], topics, num=(1, 2, 3), largeurs=["22%", "11%", "7%", "11%", "13%", "36%"])}
{p("Le simulateur (<code>scripts/simulateur.py</code>) part de la série ERA5-Land horaire des 30 derniers jours, prise dans la maille de 0,1° la plus proche de chaque parcelle. Il y ajoute le cycle diurne modulé par parcelle, le gradient d'altitude, un bruit de capteur et une pluie répartie à la minute. L'identifiant <code>id_message</code> est un UUID v5 déterministe (parcelle, capteur, minute) : rejouer un scénario redonne les mêmes identifiants, ce qui rend les doublons détectables. Les défauts injectés (doublons, retards, pannes, valeurs hors plage, pics) sont listés dans <code>data/gold/defauts_injectes.json</code> ; la section 5 les compare à ce que la chaîne détecte. Le producteur fonctionne en <code>acks=all</code> avec idempotence, compression lz4, <code>linger.ms</code> de 20 et des lots de 256 Kio. Chaque message porte <code>version_schema</code> : le bronze VIIRS l'utilise déjà (version 2) pour le passage de MODIS à VIIRS.")}
<h2>Débit, relecture et panne d'un broker</h2>
{tableau(["Démonstration", "Volume", "Résultat"], mesures, largeurs=["36%", "32%", "32%"])}
{p(f"Le rejeu de 30 jours passe avant le démarrage du flux, sans en-tête par message. Le test de débit numérote chaque message (en-tête <code>seq</code>) pour en relire les pertes, les doublons et l'ordre, pendant que le flux consomme : il donne le débit le plus bas, {val(d, 'demo.m1_debit.production_msg_s')} msg/s, mais c'est aussi le seul qui prouve qu'aucun message acquitté ne manque.")}
{p(f"Pour la panne, <code>scripts/demo_panne.py</code> produit {val(d, 'panne.cadence')} messages/s pendant {val(d, 'panne.duree_s')} s et arrête <code>{val(d, 'panne.broker_arrete')}</code> au bout de {fr(arret, 0, 's') if arret is not None else manquant('arrêt')}, pendant {fr(reprise - arret, 0, 's') if arret is not None and reprise is not None else manquant('reprise')}. Le broker dirigeait {enumerer(panne.get('partitions_dirigees_par_le_broker_arrete', []), 'la partition', 'les partitions')} ; pendant la panne, leurs leaders passent sur {nouveaux_leaders(leaders)} et l'ISR descend à {', '.join(map(str, panne.get('tailles_isr_pendant_panne', []))) or '–'} réplicas. La latence d'acquittement atteint au plus {fr(panne.get('latence_max_pendant_panne_ms'), 0, 'ms')}, contre une médiane de {fr(panne.get('latence_p50_globale_ms'), 1, 'ms')} sur l'ensemble de l'essai. {attente_panne(d.get('panne') or {})}{arret_propre(panne)}Sur {fr(panne.get('messages_acquittes'))} messages acquittés, la relecture complète ne trouve <b>{accord(panne.get('manquants'), 'manquant')}</b>, {accord(panne.get('doublons'), 'doublon')} et {accord(panne.get('inversions_ordre_par_cle'), 'inversion')} d'ordre par parcelle.")}
{figure(figs["panne"], "Figure 4. Latence d'acquittement (acks=all) de chaque seconde de production ; la bande grise couvre l'arrêt du broker.")}
<ul class="note">{etapes}</ul></section>"""


def section_m2(d, figs):
    lst = get(d, "lac.lst", {})
    cal = (lst.get("calibrage") or [{}])[0]
    ndvi = get(d, "lac.ndvi", {})
    hdfs = get(d, "demo.volumes.hdfs", {})
    zones = [["bronze/lst, bronze/viirs", "CSV gzip", "un fichier par composite", "pixels LST 1 km et QC, tels qu'exportés",
              octets(get(hdfs, "bronze/lst.octets", 0) + get(hdfs, "bronze/viirs.octets", 0)) if hdfs else "–"],
             ["bronze/ndvi, bronze/era5", "CSV gzip", "un fichier par mois ou par an", "pixels NDVI 10 m, heures ERA5-Land",
              octets(get(hdfs, "bronze/ndvi.octets", 0) + get(hdfs, "bronze/era5.octets", 0)) if hdfs else "–"],
             ["silver/lst, silver/ndvi", "Parquet", "zone / annee / mois", "valeurs filtrées par QC, unités homogènes", octets(get(hdfs, "silver.octets"))],
             ["gold/…", "Parquet", "zone / annee / mois", "LST fusionnée, NDVI par parcelle, phénologie, variogrammes, fenêtres 1 h", octets(get(hdfs, "gold.octets"))]]
    plan = []
    for cle, res in get(d, "lac.benchmark", {}).items():
        if cle.endswith("Parquet silver"):
            plan += [f"-- {cle.split(' | ')[0]}"] + [re.sub(r"\s+", " ", l)[:150] for l in res.get("plan", [])
                                                     if re.search(r"PartitionFilters|PushedFilters", l)][:2]
    bench_lignes = []
    for requete in sorted({k.split(" | ")[0] for k in get(d, "lac.benchmark", {})}):
        b = get(d, "lac.benchmark", {})
        c, q = b[f"{requete} | CSV bronze"], b[f"{requete} | Parquet silver"]
        bench_lignes.append([requete, fr(c["n"]), " ; ".join(fr(x) for x in c["ms"]), " ; ".join(fr(x) for x in q["ms"]),
                             f"× {fr(gain_parquet(d, requete), 1)}"])
    campagnes = ndvi.get("campagnes") or []
    complets = sum(c.get("complets", 0) for c in campagnes)
    profils = sum(c.get("profils", 0) for c in campagnes)
    return f"""<section><h1>4. Lac de données et lots Spark (M2)</h1>
{tableau(["Dossier HDFS", "Format", "Partitionnement", "Contenu", "Taille"], zones, num=(4,), largeurs=["22%", "11%", "18%", "37%", "12%"])}
{p("Spark écrit chaque partition <code>zone/annee/mois</code> en un seul fichier : les données sont d'abord réparties sur les colonnes de partition. Sans cette étape, chaque tâche écrivait un fichier par mois rencontré et le silver comptait des milliers de petits fichiers. Le client HDFS des conteneurs Spark lit la même configuration que le NameNode (<code>HADOOP_CONF_DIR</code>), avec une réplication de 1 sur l'unique DataNode du poste.")}
<h2>Fusion LST MODIS et VIIRS</h2>
{p(f"Sur les pixels et les dates communs aux deux capteurs, le job ajuste par zone la régression MODIS = a + b × VIIRS : a = {fr(cal.get('a'), 2)} °C, b = {fr(cal.get('b'), 3)}, R² = {fr(cal.get('r2'), 3)} sur {fr(cal.get('n'))} paires (période : {html.escape(str(cal.get('periode', '–')))}). Un backtest calibre sur 2019-2022 et teste sur 2023-2024 ({fr(cal.get('n_test'))} paires) : le biais passe de {fr(cal.get('biais_brut'), 2)} à {fr(cal.get('biais_calibre'), 2)} °C et la RMSE de {fr(cal.get('rmse_brut'), 2)} à {fr(cal.get('rmse_calibre'), 2)} °C. Le biais résiduel indique une dérive entre les deux périodes ; chaque valeur de la série homogène <code>lst_c</code> garde donc sa source.")}
{p(f"La série gold compte {fr(get(lst, 'fusion.MODIS'))} pixels MODIS et {fr(get(lst, 'fusion.VIIRS_calibre'))} pixels VIIRS calibrés, qui comblent les absences de MODIS. Par parcelle, {fr(get(lst, 'parcelles.MODIS'))} valeurs viennent de MODIS seul, {fr(get(lst, 'parcelles.MODIS+VIIRS'))} d'un mélange et {fr(get(lst, 'parcelles.VIIRS_calibre'))} de VIIRS calibré seul.")}
<h2>NDVI au pixel</h2>
{p(f"Le job NDVI lit {val(d, 'lac.ndvi.bronze_lignes')} pixels bronze, dont {val(d, 'lac.ndvi.silver_valides')} valides après le masque SCL (végétation et sol nu). Il agrège ensuite par parcelle et par date (moyenne, écart-type, part de pixels valides), soit {val(d, 'lac.ndvi.jours_parcelle')} lignes. Les composites de 10 jours forment des profils de 36 valeurs par campagne (septembre à août). Un trou d'au plus trois composites est comblé par interpolation linéaire ; un profil doit compter au moins 18 composites observés. Résultat : {fr(complets)} profils complets sur {fr(profils)} parcelle-campagnes.")}
<h2>Parquet partitionné contre CSV</h2>
{figure(figs["benchmark"], "Figure 5. Même agrégat (nombre de lignes et moyenne) sur le bronze CSV et sur le silver Parquet ; médiane de 3 passages après la première lecture.")}
{tableau(["Requête", "Lignes lues", "CSV (ms)", "Parquet (ms)", "Gain"], bench_lignes, num=(1, 4), largeurs=["28%", "13%", "23%", "23%", "13%"])}
{p("Le plan physique de la requête Parquet montre l'élagage : <code>PartitionFilters</code> ne garde que le répertoire du mois demandé et <code>PushedFilters</code> confie les filtres de colonnes au lecteur Parquet.")}
{code(chr(10).join(plan) if plan else "plan non mesuré")}</section>"""


def section_m3(d, figs):
    gel = get(d, "demo.m3_gel", {})
    q = d["qualite"]
    regles = [["Gel", "t_air &lt; 0 °C pendant 120 minutes consécutives",
               "minutes froides dans l'ensemble trié Valkey <code>gel:minutes:{num}</code> ; alerte au passage du seuil"],
              ["Stress hydrique", "hum_sol sous le seuil de la culture", "seuils de <code>cultures_ref</code>, hystérésis d'un point"],
              ["Capteur muet", "aucun message depuis 30 minutes", "trou entre deux messages ou depuis le lot précédent"]]
    bq = bilan_qualite(q)
    lignes_q = []
    for cle, libelle, regle in QUALITE_TYPES:
        i, dt, k = bq["comptes"].get(cle, (None, None, None))
        lignes_q.append([libelle, regle, fr(i), fr(i - k) if i is not None else "–", fr(dt - k) if i is not None else "–",
                         fr(100 * k / i, 2) if i else "–", fr(100 * k / dt, 2) if dt else "–"])
    noms_q = {cle: libelle.lower() for cle, libelle, _ in QUALITE_TYPES}
    lecture_q = (f"Sur {fr(bq['injectes'])} défauts injectés, les règles en manquent {fr(bq['manques'])}"
                 + (f" ({' et '.join(noms_q[x] for x in bq['types_manques'])})" if bq["types_manques"] else "")
                 + f" et signalent {fr(bq['faux'])} message{'s' if bq['faux'] > 1 else ''} à tort"
                 + (f" ({' et '.join(noms_q[x] for x in bq['types_faux'])})" if bq["types_faux"] else "")
                 + f". Le rappel ne descend pas sous {fr(100 * bq['rappel_min'], 2)} % et la précision sous "
                 f"{fr(100 * bq['precision_min'], 2)} %. Ces règles ne connaissent pas le manifeste : il ne sert qu'à "
                 "compter les défauts communs, après la détection.") if bq["comptes"] else manquant("qualite.py")
    alerte = gel.get("alerte") or {}
    rattrapage = continuite(d.get("continuite") or {})
    return f"""<section><h1>5. Flux, alertes et qualité des données (M3)</h1>
{p("Le job <code>scripts/flux.py</code> lance deux requêtes Structured Streaming sur le même topic. La requête <b>brute</b> s'exécute toutes les 2 secondes (<code>foreachBatch</code>). Elle écrit chaque message dans Cassandra, met à jour la dernière valeur dans Valkey et évalue les règles d'alerte en temps événementiel. La clé primaire Cassandra rend ces écritures idempotentes : un doublon réécrit la même cellule et un message en retard rejoint sa partition. La requête <b>agrégée</b> applique un watermark de 10 minutes et <code>dropDuplicatesWithinWatermark(id_message)</code>, puis calcule les fenêtres de 5 minutes, écrites dans TimescaleDB, et d'une heure, écrites dans HDFS (<code>gold/capteurs_1h</code>). Un message plus en retard que le watermark n'entre plus dans les fenêtres, mais il reste dans le brut.")}
{p(rattrapage)}
{tableau(["Règle", "Condition", "Mise en œuvre"], regles, largeurs=["16%", "34%", "50%"])}
{p("Chaque alerte reçoit un identifiant déterministe, ce qui empêche de la publier deux fois. Elle part dans le topic <code>alertes</code> et sur le canal pub/sub Valkey <code>alertes</code>, que la route SSE <code>/api/alertes/stream</code> pousse au navigateur.")}
<h2>Alerte de gel en direct</h2>
{p(f"La démonstration (<code>demo_mesures.py gel</code>) envoie {fr(gel.get('minutes_froides'))} minutes d'air sous 0 °C pour <code>{html.escape(str(gel.get('parcelle', '–')))}</code>, soit {fr(gel.get('messages'))} messages, qui se terminent à l'instant présent. Le flux détecte le gel {fr(gel.get('detection_apres_envoi_s'), 2, 's')} après le dernier message ; " + (f"l'alerte atteint le canal Valkey et le flux SSE du navigateur dans le même centième de seconde, soit <b>{fr(gel.get('sse_apres_envoi_s'), 2, 's')}</b> de bout en bout." if gel.get('detection_apres_envoi_s') == gel.get('valkey_apres_envoi_s') == gel.get('sse_apres_envoi_s') else f"l'alerte arrive sur le canal Valkey après {fr(gel.get('valkey_apres_envoi_s'), 2, 's')} et dans le flux SSE du navigateur après <b>{fr(gel.get('sse_apres_envoi_s'), 2, 's')}</b>.") + f" L'objectif de 10 secondes est {'tenu' if gel.get('objectif_moins_de_10_s') else manquant('objectif')}.")}
{code(json.dumps(alerte, ensure_ascii=False)) if alerte else ""}
<h2>Défauts injectés et défauts détectés</h2>
{p(f"Le script <code>scripts/qualite.py</code> relit tout le topic ({val(d, 'qualite.messages')} messages) dans un job Spark par lots. Il applique les règles de détection et compare les identifiants trouvés à ceux du manifeste du simulateur.")}
{tableau(["Défaut", "Règle", "Injectés", "Manqués", "Faux positifs", "Rappel %", "Précision %"], lignes_q, num=(2, 3, 4, 5, 6), cls="dense", largeurs=["17%", "31%", "10%", "9%", "11%", "11%", "11%"])}
{p(lecture_q)}</section>"""


def section_m4(d, figs):
    geo = get(d, "lac.geostat", {})
    variantes = get(d, "m4.octobre_2026.variantes") or []
    cartes = get(d, "m4.cartes_f7", {})
    nv = get(d, "lac.ndvi_variogramme", {})
    famille = get(d, "m4.famille", {})
    lignes = []
    for v in sorted(variantes, key=lambda v: v.get("rang", 0)):
        s, r = v["spark"], v["rapport"]
        portee = (lambda x: fr(x / 1000, 3) if x is not None else "–")
        lignes.append([fr(v.get("rang")), variante(v["methode"], v["modele"]), portee(s["portee_m"]), portee(r["portee_m"]),
                       fr(s["rmse"], 4), fr(s["rmse_blocs"], 4), fr(s["rmse_std"], 3), fr(s["rmse_std_blocs"], 3),
                       "oui" if v.get("admissible") else "non", "oui" if v["conforme"] else "<b>non</b>"])
    retenue = next((v for v in variantes if v.get("retenu")), None)
    saison = get(d, "m4.saison") or []
    texte_saison = ""
    ls = lecture_saison(saison)
    if "printemps" in ls and "été-automne" in ls:
        pr, ea, hv = ls["printemps"], ls["été-automne"], ls.get("hiver")
        texte_saison = (f"De mars à mai, la portée médiane des cartes mensuelles vaut {fr(pr['mediane_km'], 1)} km ; de juin à "
                        f"novembre, {fr(ea['mediane_km'], 1)} km (de {fr(ea['mois_min_km'], 1)} à {fr(ea['mois_max_km'], 1)} km "
                        "selon le mois). ")
        if pr.get("mediane_8j_km") and ea.get("mediane_8j_km"):
            texte_saison += (f"Les composites de 8 jours donnent {fr(pr['mediane_8j_km'], 1)} km au printemps et "
                             f"{fr(ea['mediane_8j_km'], 1)} km de juin à novembre. ")
        if hv:
            texte_saison += (f"De décembre à février, la médiane mensuelle va de {fr(hv['mois_min_km'], 1)} à "
                             f"{fr(hv['mois_max_km'], 1)} km selon le mois"
                             + (f", et les composites de 8 jours donnent {fr(hv['mediane_8j_km'], 1)} km"
                                if hv.get("mediane_8j_km") else ""))
            texte_saison += (f" ; {hv['au_plafond']} cartes d'hiver sur {hv['annees']} s'arrêtent au plafond de l'ajustement "
                             "(la distance maximale entre parcelles), faute de palier dans la province. "
                             if hv.get("au_plafond") else ". ")
    retenues = get(d, "m4.retenues_mensuelles", {}) or {}
    texte_choix = ""
    if retenues.get("mois"):
        rangees = sorted((retenues.get("variantes") or {}).items(), key=lambda kv: -kv[1])
        texte_choix = (f"Sur les {fr(retenues['mois'])} mois modélisés, la règle de choix retient "
                       + ", ".join(f"{variante(*reversed(k.rsplit('_', 1)))} {fr(n)} fois" for k, n in rangees[:4])
                       + (f" ; {fr(retenues.get('sans_variante_admissible'))} mois n'ont aucune variante admissible et leur "
                          "carte utilise la variante classée première. " if retenues.get("sans_variante_admissible")
                          else ". "))
    octo = next((s for s in saison if s["mois"] == 10), None)
    ref = get(d, "modeles_ref.selected.range_km")
    texte_octobre = (f" Octobre 2026 ({fr(ref, 2)} km) se place sous la médiane des {octo['annees']} mois d'octobre "
                     f"({fr(octo['portee_mediane_km'], 1)} km ; de {fr(octo['portee_min_km'], 1)} à {fr(octo['portee_max_km'], 1)} km)."
                     if octo and ref and ref < octo["portee_mediane_km"] else
                     f" Octobre 2026 ({fr(ref, 2)} km) se place au-dessus de la médiane des {octo['annees']} mois d'octobre "
                     f"({fr(octo['portee_mediane_km'], 1)} km)." if octo and ref else "")
    carte_lignes = [[k, "oui" if v.get("grille_identique") else "non", "oui" if v.get("masque_identique") else "non",
                     fr(v.get("ecart_max_c"), 6), fr(v.get("cellules"))] for k, v in cartes.items() if isinstance(v, dict)]
    duree = geo.get("duree_s")
    nom_famille = variante(famille.get("methode"), famille.get("modele")) if famille else manquant("famille")
    return f"""<section class="chapitre"><h1>6. Géostatistique distribuée (M4)</h1>
{p(f"Le job <code>lac.py --geostat</code> regroupe la LST MODIS du silver par (zone, date) et confie chaque groupe à <code>applyInPandas</code>. Pour chaque composite de 8 jours, il calcule la valeur de chaque parcelle : moyenne de ses pixels valides de 1 km pondérée par leur part de la parcelle, si ces pixels en couvrent au moins la moitié. Il applique ensuite le protocole final de géostatistique d'AgriParcelles : 12 variantes, soit le krigeage ordinaire, universel (dérive X-Y) et à dérive externe (X-Y et altitude GLO-30), chacun avec les modèles sphérique, exponentiel, gaussien et linéaire. Le variogramme de Matheron écarte les paires de parcelles qui partagent un pixel MODIS ; l'ajustement se fait par moindres carrés pondérés par le nombre de paires. La validation croisée retire une parcelle et ses voisines de pixel (au point), puis un quadrant entier (4 blocs), en réajustant le variogramme dans chaque pli. Chaque mois, le même travail porte sur la moyenne mensuelle, où chaque composite pèse ses jours dans le mois. Au total, <b>{val(d, 'lac.geostat.modeles')} modèles</b> sont ajustés et validés en {fr(duree / 60, 1, 'min') if duree else manquant('durée')} et stockés dans <code>gold/variogrammes</code>, puis dans l'hypertable TimescaleDB <code>variogrammes</code>.")}
{p("Les données sont petites (les pixels du support des 100 parcelles), mais chaque groupe coûte cher : chaque variante demande un ajustement par parcelle retirée et par bloc. L'exécution adaptative de Spark regroupait le shuffle en une partition par branche, si bien que seulement 2 cœurs travaillaient. Le job désactive ce regroupement pendant l'étape M4 et répartit ainsi les groupes sur les 8 cœurs.")}
<h2>Octobre 2026 : les 12 variantes de la géostatistique finale</h2>
{p("Le calcul par parcelle et l'ajustement reprennent le protocole livré avec l'application AgriParcelles (<code>scripts/commun.py</code>, <code>data/metadata/modeles.json</code>) dans le module Spark <code>geostat_parcelles.py</code> : pour octobre 2026, Spark doit retrouver les paramètres, la validation croisée, le classement et la variante retenue. <code>scripts/verifier_m4.py</code> compare chaque variante avec des tolérances de 10⁻³ (pépite, palier, RMSE, RMSSE, au point et en blocs) et de 5 m (portée), et exige le même rang.")}
{tableau(["Rang", "Variante", "Portée Spark (km)", "Portée réf. (km)", "RMSE (°C)", "RMSE blocs (°C)", "RMSSE", "RMSSE blocs", "Admissible", "Conforme"], lignes, num=(0, 2, 3, 4, 5, 6, 7), cls="dense", largeurs=["6%", "21%", "10%", "10%", "9%", "10%", "8%", "9%", "8%", "9%"])}
{p((f"La règle de choix (RMSSE entre 0,7 et 1,3 au point et en blocs, puis plus petite RMSE en blocs ; départage à 0,02 °C par la RMSE au point) retient <b>{variante(retenue['methode'], retenue['modele'])}</b>, comme la référence finale. " if retenue else manquant("variante retenue") + " ") + "Les cartes d'octobre 2026 produites par <code>cartes_zone.py</code> sur la grille de F7 (province entière, cellules de 500 m) sont confrontées aux rasters de F7 :")}
{tableau(["Raster", "Grille identique", "Masque identique", "Écart max. (°C)", "Cellules"], carte_lignes, num=(3, 4), largeurs=["28%", "17%", "17%", "20%", "18%"])}
<h2>Évolution saisonnière de la portée</h2>
{figure(figs["saison"], f"Figure 6. Portée pratique de la variante retenue en octobre 2026 ({nom_famille}), réajustée chaque mois, par mois calendaire, de 2019 à 2026.")}
{p(texte_choix + texte_saison + "La portée mesure la distance au-delà de laquelle deux parcelles n'ont plus de température de surface corrélée. Une portée courte signale une LST gouvernée par des contrastes locaux (irrigation, exposition, relief) ; une portée longue, une température organisée à l'échelle de la province." + texte_octobre)}
<h2>Variogramme au pixel NDVI</h2>
{figure(figs["variogramme_ndvi"], f"Figure 7. Semi-variogramme expérimental du NDVI au {html.escape(str(nv.get('date', '–')))} : toutes les paires de pixels valides des parcelles, classes de {fr(nv.get('pas_m'), 0, 'm')}.")}
{p(f"<code>scripts/ndvi_variogramme.py</code> range les {fr(nv.get('pixels'))} pixels valides d'une date dans des cellules carrées de côté égal à la distance maximale. Chaque pixel n'est comparé qu'à sa cellule et aux 8 voisines, ce qui produit toutes les paires à moins de {fr((nv.get('max_m') or 0) / 1000, 0, 'km')}, soit <b>{millions(nv['paires']) if nv.get('paires') else manquant('paires')} paires</b>, et aucune paire inutile. " + lecture_variogramme_ndvi(nv))}</section>"""


def lecture_variogramme_ndvi(nv):
    """Lecture du variogramme NDVI au pixel : niveau au-delà de 3 km, distance à 70 % et 90 % de ce niveau."""
    classes = nv.get("classes") or []
    loin = [c["gamma"] for c in classes if c["distance_m"] > 3000]
    if not classes or not loin:
        return manquant("lecture du variogramme NDVI")
    niveau = float(np.median(loin))
    seuil = lambda part: next((c["distance_m"] for c in classes if c["gamma"] >= part * niveau), None)
    d70, d90 = seuil(.7), seuil(.9)
    premier = classes[0]
    return (f"La semi-variance ne vaut que {fr(premier['gamma'], 3)} dans la première classe : à moins de "
            f"{fr(nv.get('pas_m'), 0, 'm')}, les deux pixels sont le plus souvent dans la même parcelle, les 100 "
            f"parcelles étant dispersées sur la zone. Au-delà de 3 km, elle oscille autour de {fr(niveau, 3)} ; elle "
            f"en atteint 70 % à {fr(d70, 0, 'm')} et 90 % à {fr(d90 / 1000, 1, 'km')}. Le NDVI varie donc surtout "
            "d'une parcelle à l'autre, et deux pixels distants de plus de 1 à 2 km ne sont plus liés. Les oscillations "
            "au-delà ne suivent pas de structure régulière ; une seule date ne permet pas de les interpréter.")


def taille_fr(texte):
    """Taille de pg_size_pretty ou de Valkey (« 216 MB », « 8944 kB », « 1.76M ») en unités françaises."""
    m = re.fullmatch(r"\s*([\d.]+)\s*(bytes|[kKMGT]i?B?)?\s*", str(texte or ""))
    if not m:
        return html.escape(str(texte or "–"))
    nombre, unite = float(m.group(1)), (m.group(2) or "").upper().rstrip("B").rstrip("I")
    unites = {"": "octets", "BYTES": "octets", "K": "ko", "M": "Mo", "G": "Go", "T": "To"}
    return fr(nombre, 0 if nombre >= 100 or nombre.is_integer() else 1, unites.get(unite, unite))


def synthese_correlation(corr):
    """Corrélation NDVI / degrés-jours par culture, sur les campagnes complètes : la première et la dernière de la
    série (janvier à août 2019, septembre à novembre 2026) ne couvrent que quelques mois."""
    lignes = corr.get("lignes") or []
    annees = sorted({int(str(r[1])[:4]) for r in lignes})
    completes = set(annees[1:-1]) if len(annees) > 2 else set(annees)
    cultures = {}
    for culture, campagne, parcelles, _, r_campagne, r_croissance in lignes:
        if int(str(campagne)[:4]) not in completes:
            continue
        x = cultures.setdefault(culture, dict(parcelles=parcelles, campagnes=0, campagne=[], croissance=[]))
        x["campagnes"] += 1
        x["campagne"] += [float(r_campagne)] if r_campagne is not None else []
        x["croissance"] += [float(r_croissance)] if r_croissance is not None else []
    for x in cultures.values():
        for cle in ("campagne", "croissance"):
            x[cle + "_med"] = float(np.median(x[cle])) if x[cle] else None
    return cultures, (min(completes), max(completes)) if completes else (None, None)


ARTICLES = {"Agrumes": "les agrumes", "Blé dur": "le blé dur", "Blé tendre": "le blé tendre", "Jachère": "la jachère",
            "Luzerne": "la luzerne", "Maraîchage": "le maraîchage", "Maïs": "le maïs", "Olivier": "l'olivier",
            "Orge": "l'orge", "Betterave sucrière": "la betterave sucrière"}
ANNUELLES = {"Blé dur", "Blé tendre", "Orge", "Maïs", "Maraîchage", "Betterave sucrière"}


def nommer(cultures, valeurs):
    """« le blé tendre (−0,64) et l'orge (−0,31) »."""
    noms = [f"{ARTICLES.get(c, c.lower())} ({fr(valeurs[c], 2)})" for c in cultures]
    return noms[0] if len(noms) == 1 else ", ".join(noms[:-1]) + " et " + noms[-1]


def texte_correlation(cultures, tronque):
    avec = {c: x for c, x in cultures.items() if x["croissance_med"] is not None and x["campagne_med"] is not None}
    if not avec:
        return manquant("corrélation par culture")
    tri = sorted(avec, key=lambda c: avec[c]["croissance_med"])
    positives = [c for c in tri if avec[c]["croissance_med"] > 0]
    plus_faibles = [c for c in tri if avec[c]["campagne_med"] < avec[c]["croissance_med"]]
    campagne = {c: avec[c]["campagne_med"] for c in avec}
    negatives = sorted((c for c in avec if campagne[c] < 0), key=campagne.get)
    n = len(avec)
    texte = (f"Jusqu'au pic de NDVI, la corrélation médiane est positive pour "
             f"{f'les {n} cultures' if len(positives) == n else f'{len(positives)} cultures sur {n}'}, de "
             f"{fr(avec[tri[0]]['croissance_med'], 2)} ({tri[0].lower()}) à {fr(avec[tri[-1]]['croissance_med'], 2)} "
             f"({tri[-1].lower()}) : le NDVI monte avec la chaleur accumulée. Sur la campagne entière, elle est plus "
             f"faible pour {len(plus_faibles)} cultures sur {n}.")
    annuelles = [c for c in negatives if c in ANNUELLES]
    perennes = [c for c in negatives if c not in ANNUELLES]
    if annuelles:
        texte += (f" Elle devient négative pour {nommer(annuelles, campagne)} : la culture sèche en fin de cycle alors "
                  "que les degrés-jours continuent de s'accumuler.")
    if perennes and all(abs(campagne[c]) < .2 for c in perennes):
        texte += (f" Pour {nommer(perennes, campagne)}, culture pérenne, elle est négative mais proche de zéro : "
                  "le NDVI varie peu d'un bout à l'autre de la campagne.")
    elif perennes:
        texte += f" Elle devient aussi négative pour {nommer(perennes, campagne)}."
    texte += (" Avec une à quatre parcelles déclarées par culture, ces valeurs sont des ordres de grandeur. La "
              "jachère n'a pas de température de base dans <code>cultures_ref</code> et n'entre pas dans le calcul.")
    if tronque:
        texte += " " + manquant("corrélation complète")
    return texte


def section_m5(d):
    cas = get(d, "demo.m5_cassandra", {})
    ts = get(d, "demo.m5_timescale", {})
    hyper = get(ts, "hypertables.lignes") or []
    expl = ts.get("explain_f8_24h", {})
    corr = get(ts, "correlation_ndvi_degres_jours", {})
    comp = get(ts, "compression_taux.lignes") or []
    vol = get(d, "demo.volumes.timescale_lignes", {})
    lignes_h = [[h[0], fr(vol.get(h[0])) if vol.get(h[0]) is not None else "–", fr(h[1]), "oui" if h[2] else "non"]
                for h in hyper]
    lignes_c = [[c[0], taille_fr(c[1]), taille_fr(c[2]), fr(float(c[3]), 1) if c[3] is not None else "–"] for c in comp]
    cultures, (premiere, derniere) = synthese_correlation(corr)
    intervalle = lambda v: f"{fr(min(v), 2)} à {fr(max(v), 2)}" if v else "–"
    corr_lignes = [[c, fr(x["parcelles"]), fr(x["campagnes"]), fr(x["croissance_med"], 2), intervalle(x["croissance"]),
                    fr(x["campagne_med"], 2), intervalle(x["campagne"])]
                   for c, x in sorted(cultures.items(), key=lambda cx: -(cx[1]["croissance_med"] or -9))]
    tronque = (corr.get("nb_lignes") or 0) > len(corr.get("lignes") or [])
    trace = "".join(f"<li>{typo(html.escape(e))}</li>" for e in (cas.get("trace") or [])[:6])
    cql = ("CREATE TABLE agri.mesures_parcelle_jour (\n  num_parcelle text, jour date, ts timestamp, capteur text,\n"
           "  valeur double, qualite text,\n  PRIMARY KEY ((num_parcelle, jour), ts, capteur)\n"
           ") WITH CLUSTERING ORDER BY (ts DESC, capteur ASC)\n  AND default_time_to_live = 7776000  -- 90 jours\n"
           "  AND compaction = {'class': 'TimeWindowCompactionStrategy',\n"
           "                    'compaction_window_unit': 'DAYS', 'compaction_window_size': 1};")
    return f"""<section class="chapitre"><h1>7. Séries temporelles (M5)</h1>
<h2>Cassandra : le brut, modélisé par la requête</h2>
{code(cql)}
{p("La requête à servir est : « les 24 dernières heures d'une parcelle ». La partition <code>(num_parcelle, jour)</code> la ramène à une ou deux partitions connues d'avance, et le tri <code>ts DESC</code> rend les mesures récentes en tête. Une partition contient au plus 4 × 1 440 = 5 760 lignes, quelques centaines de kilo-octets : elle reste bornée, quelle que soit la durée du flux. Une clé <code>num_parcelle</code> seule ferait grossir la partition sans fin ; une clé <code>(num_parcelle, capteur, jour)</code> obligerait à quatre lectures pour afficher F8. Le TTL de 90 jours s'applique à l'écriture, et la compaction TWCS par jour regroupe les données d'une même journée : une SSTable entière expire d'un bloc, sans réécriture des données mortes.")}
{p(f"Mesure sur <code>{html.escape(str(cas.get('parcelle', '–')))}</code> : {fr(cas.get('lignes'))} lignes réparties sur {len(cas.get('partitions') or [])} partitions, première lecture en {fr(cas.get('premiere_lecture_ms'), 1, 'ms')}, puis une médiane de <b>{fr(cas.get('mediane_ms'), 1, 'ms')}</b> et un 95ᵉ centile de {fr(cas.get('p95_ms'), 1, 'ms')} sur {fr(cas.get('repetitions'))} répétitions. Le TTL restant de la ligne la plus récente vaut {fr(cas.get('ttl_restant_jours'), 2)} jours. La trace de la requête montre une lecture limitée à la partition demandée :")}
<ul class="note">{trace}</ul>
{p(f"Une requête sur <code>capteur</code> et <code>ts</code> sans la clé de partition est refusée par Cassandra : « {html.escape(str(cas.get('sans_allow_filtering', '–'))[:180])} ». Aucune requête du projet n'utilise <code>ALLOW FILTERING</code>.")}
<h2>TimescaleDB et PostGIS : les séries consolidées</h2>
{tableau(["Hypertable", "Lignes", "Chunks", "Compression"], lignes_h, num=(1, 2), largeurs=["40%", "22%", "18%", "20%"])}
{p(f"Les agrégats continus <code>capteurs_1j</code> et <code>meteo_1j</code> calculent les moyennes, minima et maxima journaliers. Le premier pondère chaque fenêtre de 5 minutes par son nombre de mesures. Pour les 24 dernières heures de F8, le planificateur ne parcourt que {accord(expl.get('chunks_dans_le_plan'), 'chunk')} de <code>capteurs_5min</code> sur l'index <code>(num_parcelle, time DESC)</code> ; l'exécution prend {fr(expl.get('execution_ms'), 2, 'ms')}.")}
<h3>Corrélation NDVI et degrés-jours, par culture et par campagne</h3>
{p(f"Le degré-jour vaut max((Tmin + Tmax) / 2 − Tbase, 0) ; la température de base dépend de la culture (<code>cultures_ref</code>). Le cumul part du 1ᵉʳ septembre, et chaque parcelle est reliée à sa cellule ERA5-Land la plus proche par l'opérateur KNN de PostGIS. La requête <code>@correlation_ndvi_degres_jours</code> de <code>infra/demo.sql</code> calcule r par culture et par campagne, sur toute la campagne et jusqu'au pic de NDVI ({fr(corr.get('nb_lignes'))} couples culture-campagne). Le tableau les résume sur les campagnes complètes{f', de {premiere}-{premiere + 1} à {derniere}-{derniere + 1}' if premiere else ''}.")}
{tableau(["Culture", "Parcelles", "Campagnes", "r jusqu'au pic", "étendue", "r sur la campagne", "étendue"], corr_lignes, num=(1, 2, 3, 4, 5, 6), largeurs=["17%", "11%", "12%", "15%", "15%", "15%", "15%"]) if corr_lignes else p(manquant("corrélation"))}
{p(texte_correlation(cultures, tronque))}
<h3>Compression au-delà de 7 jours</h3>
{tableau(["Hypertable", "Avant", "Après", "Taux"], lignes_c, num=(1, 2, 3), largeurs=["40%", "20%", "20%", "20%"]) if lignes_c else p(manquant("compression"))}
{p("La segmentation par <code>(num_parcelle, capteur)</code> et le tri <code>time DESC</code> rangent ensemble les valeurs d'une même série : elles se compressent bien (delta et dictionnaire) et la lecture d'une parcelle ne décompresse que ses segments.")}</section>"""


def section_m8(d):
    m8 = get(d, "demo.m8_cache", {})
    appels = get(m8, "f6_ndvi.appels") or []
    geo = m8.get("geosearch", {})
    qd = m8.get("qdrant", {})
    prefixes = get(m8, "valkey.par_prefixe", {})
    cles = [["ndvi:{num}:{debut}:{fin}", "chaîne (JSON F6)", "24 h", "cache des calculs NDVI", fr(prefixes.get("ndvi"))],
            ["capteur:last:{num}", "hash (4 capteurs, ts)", "aucun", "dernière valeur pour F8", fr(prefixes.get("capteur:last"))],
            ["parcelles:geo", "ensemble géographique", "aucun", "GEOSEARCH autour d'un point", fr(prefixes.get("parcelles:geo"))],
            ["gee:quota:{minute}", "compteur INCR", "60 s", "limite des appels NDVI par minute", fr(prefixes.get("gee:quota"))],
            ["alertes", "canal pub/sub", "–", "poussée des alertes vers F8 (SSE)", "–"],
            ["gel:minutes:{num}, qualite:flux", "ensemble trié, hash", "aucun", "état du flux et compteurs de qualité",
             fr((prefixes.get("gel:minutes") or 0) + (prefixes.get("qualite:flux") or 0))]]
    f6 = [[f"appel {i + 1}", html.escape(str(a.get("x_cache", "–"))), fr(a.get("client_ms"), 1, "ms"),
           html.escape(str(a.get("server_timing", "–")))[:70]] for i, a in enumerate(appels)]
    controle = d["controle"]
    declarees = Counter(q["culture"] for q in d["parcelles"] if q["culture"] != "Autre")
    lignes_accord = [[c, fr(declarees.get(c)), fr(a["evalues"]), fr(a["accord"]), fr(100 * a["taux"], 0, "%")]
                     for c, a in (controle.get("accord") or {}).items()]
    seules = sorted(c for c in (controle.get("accord") or {}) if declarees.get(c) == 1)
    olivier = (controle.get("accord") or {}).get("Olivier") or {}
    vois = (controle.get("voisinage") or {}).get("*")
    suspectes = controle.get("suspectes") or []
    voisins = ", ".join(f"{insecable(n)} ({html.escape(str(c))})" for n, c, _ in (qd.get("voisins") or [])[:5])
    point = str(qd.get("point") or "")
    requete = (f"le profil de {insecable(f'Z{point[0]}-{point[1:5]}')} en {html.escape(str(qd.get('campagne', '–')))} "
               f"(point <code>{point}</code> : zone, parcelle et année de début)" if len(point) == 9 else manquant("point"))
    return f"""<section><h1>8. Couche de service : Valkey et Qdrant (M8)</h1>
<h2>Valkey</h2>
{tableau(["Clé", "Type", "TTL", "Usage", "Clés"], cles, num=(4,), cls="dense", largeurs=["27%", "19%", "8%", "34%", "12%"])}
{p(f"Valkey occupe {taille_fr(get(m8, 'valkey.memoire', '–'))} pour {fr(get(m8, 'valkey.cles'))} clés. Une dernière valeur de capteur pèse {fr(get(m8, 'valkey.octets_capteur_last'))} octets. La politique d'éviction est <code>{html.escape(str(get(m8, 'valkey.politique', '–')))}</code> : toutes ces clés se reconstruisent à partir des autres stores.")}
{tableau(["F6 (NDVI d'une parcelle)", "X-Cache", "Temps client", "Server-Timing"], f6, num=(2,), largeurs=["22%", "13%", "17%", "48%"]) if f6 else p(manquant("F6"))}
{p(f"Le premier appel calcule le NDVI à partir des COG Sentinel-2 et consomme une unité du quota de la minute ; le second lit la clé <code>{html.escape(str(get(m8, 'f6_ndvi.cle', '–')))}</code> (TTL restant {fr(get(m8, 'f6_ndvi.ttl_s'))} s). GEOSEARCH trouve {fr(geo.get('trouvees'))} parcelles dans un rayon de {fr(geo.get('rayon_km'), 0, 'km')} parmi {fr(geo.get('membres'))}, avec une médiane de <b>{fr(geo.get('mediane_ms'), 2, 'ms')}</b> sur {fr(geo.get('repetitions'))} requêtes ; la route <code>/api/proximite</code> répond en {fr(geo.get('api_ms'), 1, 'ms')}.")}
<h2>Qdrant : similarité phénologique</h2>
{p(f"La collection <code>phenologie</code> contient {fr(qd.get('points'))} points de dimension {fr(qd.get('dimension'))}, un par parcelle et par campagne complète, avec le payload num_parcelle, zone, campagne, culture et superficie_ha. La distance choisie est euclidienne (<code>{html.escape(str(qd.get('distance', 'Euclid')))}</code>). Le cosinus normalise chaque vecteur et ne compare que la forme du profil. Or l'amplitude compte ici : un olivier reste vert toute l'année autour d'un NDVI modéré, alors qu'une céréale passe d'un sol nu à un pic marqué. Deux profils de même forme mais d'amplitudes différentes doivent rester éloignés.")}
{p(f"Pour {requete}, les 10 voisins de la même campagne sont obtenus en {fr(qd.get('mediane_ms'), 2, 'ms')} (médiane) ; les plus proches sont {voisins or '–'}.")}
<h3>Contrôle de la culture déclarée (F10)</h3>
{p(f"Pour chaque profil déclaré, les 10 plus proches profils déclarés des autres parcelles votent. Quand une autre culture réunit au moins 6 des 10 voix, le profil est signalé comme suspect. Sur {fr(controle.get('profils'))} profils, {len(suspectes)} sont suspects ; {len(controle.get('suggestions') or [])} profils de parcelles « Autre » reçoivent une suggestion de culture.")}
{tableau(["Culture déclarée", "Parcelles", "Profils évalués", "Accords", "Taux"], lignes_accord, num=(1, 2, 3, 4), largeurs=["36%", "16%", "16%", "16%", "16%"]) if lignes_accord else p(manquant("contrôle"))}
{p(f"Ce contrôle ne conclut pas sur nos données. {len(seules)} cultures sur {len(lignes_accord)} ({', '.join(seules).lower()}) n'ont qu'une parcelle déclarée : les autres campagnes de cette parcelle étant exclues du vote, leurs profils n'ont aucun voisin de la même culture, et leur taux d'accord est nul par construction. " + (f"L'olivier, avec {fr(declarees.get('Olivier'))} parcelles, n'atteint que {fr(100 * olivier['taux'], 0, '%')}. " if olivier.get('taux') is not None else "") + (f"Sur l'ensemble des profils déclarés, {fr(100 * vois['meme_campagne'], 0, '%')} des voisins appartiennent à la même campagne, contre {fr(100 * vois.get('hasard_campagne'), 0, '%')} pour des voisins tirés au hasard, et {fr(100 * vois['meme_culture'], 0, '%')} à la même culture, contre {fr(100 * vois.get('hasard_culture'), 0, '%')} au hasard : la distance entre profils sépare les années climatiques, pas les cultures. " if vois and vois.get('hasard_campagne') is not None else "") + "Le mécanisme est en place ; il faudrait plusieurs parcelles déclarées par culture pour que le vote ait un sens.") if seules else ""}</section>"""


def section_app(d):
    pile = get(d, "pile.routes", {})
    fonctions = [["F8", "Capteurs en temps réel", "/api/capteurs/&lt;num&gt;, /api/alertes/stream", "Valkey (dernière valeur, pub/sub), TimescaleDB (24 h)"],
                 ["F9", "Séries NDVI et LST", "/api/series/&lt;num&gt;?debut=&amp;fin=", "TimescaleDB (indices_parcelle, moyenne de la culture)"],
                 ["F10", "Parcelles similaires, cultures suspectes", "/api/similaires/&lt;num&gt;, /api/suspectes", "Qdrant, Valkey"],
                 ["F11", "Voisinage et risque", "–", "non livrée : spécialisation C non choisie"],
                 ["F12", "Animation des cartes krigées", "/api/krigeage/&lt;zone&gt;/&lt;date&gt;", "HDFS (GeoTIFF), TimescaleDB (portée)"]]
    temps = [[html.escape(r), fr(v.get("mediane_ms"), 1, "ms"), fr(v.get("p95_ms"), 1, "ms"), str(v.get("statut", "–"))]
             for r, v in pile.items()]
    legendes = {
        "05_f7_geostatistique": "F7 dans AgriParcelles : LST diurne d'octobre 2026 krigée sur la province avec la variante "
                                "retenue, classes de 1 °C et part de la surface dans chacune.",
        "01_f8_capteurs": "F8 sur Z6-0042 : dernières valeurs (Valkey) et courbes 24 h (TimescaleDB), à côté de la carte "
                          "krigée F12 d'octobre 2026 et de la portée de chaque mois.",
        "03_f10_similaires": "F10 : les 10 profils phénologiques les plus proches de Z6-0042 (Qdrant, distance euclidienne), "
                             "surlignés sur la carte."}
    images = "".join(figure(f'<img src="{(OUT / "captures" / (nom + ".png")).resolve().as_uri()}" alt="">',
                            f"Figure {8 + i}. {legende} Capture : scripts/captures.py.")
                     for i, (nom, legende) in enumerate(legendes.items()) if (OUT / "captures" / (nom + ".png")).exists())
    return f"""<section class="chapitre"><h1>9. AgriParcelles : F8 à F12</h1>
{p("La pile cliente reste celle du projet Web-Mapping : Flask, JavaScript sans framework et Leaflet. Le navigateur n'appelle que l'API Flask, et aucun identifiant de base n'apparaît dans le JavaScript. Les nouvelles routes sont regroupées dans <code>application/bigdata.py</code>.")}
{tableau(["", "Fonction", "Routes", "Stores"], fonctions, largeurs=["6%", "26%", "34%", "34%"])}
{tableau(["Route (pile démarrée)", "Médiane", "95ᵉ centile", "Statut"], temps, num=(1, 2, 3), largeurs=["52%", "16%", "16%", "16%"]) if temps else ""}
{images}
{p(f"Non-régression : <code>scripts/verifier_province.py</code> rejoue les parcours F1 à F7. Sur une copie de la base, il crée une parcelle de test par F5, vérifie l'événement outbox et le refus d'un contour invalide. Il relit aussi les {val(d, 'verif.cartes')} cartes MODIS au pixel de la province (GeoTIFF à 500 m, couche de contexte de F12) et interroge F8 et F9. " + (f"Le dernier passage complet, sans échec, date du {date_fr(datetime.fromisoformat(get(d, 'verif.verifie_le')))}." if get(d, "verif.verifie_le") else manquant("passage de verifier_province.py")))}
{p(recette_http(d))}</section>"""


def section_perf(d):
    vol = get(d, "demo.volumes", {})
    m8 = get(d, "demo.m8_cache", {})
    appels = get(m8, "f6_ndvi.appels") or [{}, {}]
    lignes = [
        ["M1", "Rejeu de 30 jours, acks=all", f"{val(d, 'defauts.debit_msg_s')} msg/s", "3 brokers, 6 partitions"],
        ["M1", "Débit, topic temporaire", f"{val(d, 'demo.m1_debit.production_msg_s')} msg/s", "acks=all, lz4"],
        ["M1", "Panne d'un broker", f"{accord(get(d, 'panne.resume.manquants'), 'perte')}, {accord(get(d, 'panne.resume.doublons'), 'doublon')}",
         f"{val(d, 'panne.cadence')} msg/s"],
        ["M1", "Relecture depuis un offset", f"{val(d, 'demo.m1_rejeu.relecture_msg_s')} msg/s", "consommateur neuf"],
        ["M2", "LST octobre 2026, CSV puis Parquet", f"× {fr(gain_parquet(d, 'LST octobre 2026'), 1)}", "médiane de 3"],
        ["M2", "NDVI d'une parcelle, CSV puis Parquet", f"× {fr(gain_parquet(d, 'NDVI Z6-0042 mars 2026'), 1)}", "médiane de 3"],
        ["M3", "Alerte de gel visible dans F8", val(d, "demo.m3_gel.sse_apres_envoi_s", 2, "s"), "objectif : moins de 10 s"],
        ["M4", "Modèles de variogramme ajustés",f"{val(d, 'lac.geostat.modeles')} en {val(d, 'lac.geostat.duree_s', 0, 's')}", "8 cœurs, applyInPandas"],
        ["M4", "Variogramme NDVI au pixel", f"{millions(get(d, 'lac.ndvi_variogramme.paires') or 0)} paires en "
         f"{val(d, 'lac.ndvi_variogramme.duree_s', 0, 's')}", "jointure par cellules"],
        ["M5", "Cassandra, 24 h d'une parcelle", val(d, "demo.m5_cassandra.mediane_ms", 1, "ms"), "médiane"],
        ["M5", "TimescaleDB, 24 h de F8", val(d, "demo.m5_timescale.explain_f8_24h.execution_ms", 2, "ms"), "EXPLAIN ANALYZE"],
        ["M5", "Compression capteurs_5min", f"× {val(d, 'demo.m5_timescale.compression_taux.lignes.0.3', 1)}", "chunks de plus de 7 j"],
        ["M8", "F6 sans cache, puis avec", f"{duree_ms(appels[0].get('client_ms'))} → {duree_ms(appels[-1].get('client_ms'))}", "même parcelle"],
        ["M8", "GEOSEARCH Valkey", val(d, "demo.m8_cache.geosearch.mediane_ms", 2, "ms"), "médiane"],
        ["M8", "Qdrant, 10 voisins", val(d, "demo.m8_cache.qdrant.mediane_ms", 2, "ms"), "médiane, filtre campagne"],
        ["Volumes", "Enregistrements ingérés", millions(vol["enregistrements_ingeres"], 2) if vol.get("enregistrements_ingeres") else manquant("volumes"), "tous stores"],
    ]
    return f"""<section><h1>10. Performances mesurées</h1>
{p("Le tableau suivant reprend toutes les démonstrations chronométrées. <code>scripts/demo_mesures.py tout</code> les rejoue et les enregistre dans <code>data/gold/demo_mesures.json</code>. La panne de broker se lance depuis le poste avec <code>scripts/demo_panne.py</code>. Toutes ces mesures ont été prises sur le poste de développement décrit en section 2.")}
{tableau(["Module", "Démonstration", "Mesure", "Conditions"], lignes, largeurs=["11%", "41%", "24%", "24%"])}</section>"""


def suspension_panne(d, renvoi="M1"):
    """« ; même un arrêt propre d'un broker y suspend presque toute la production pendant 19 s », si mesuré."""
    panne = d.get("panne") or {}
    lat = get(panne, "resume.latence_max_pendant_panne_ms")
    if not secondes_lentes_panne(panne) or not isinstance(lat, (int, float)):
        return ""
    propre = get(panne, "resume.code_sortie_broker") == 143
    return (f" ; {'même un arrêt propre' if propre else 'l’arrêt'} d'un broker y suspend presque toute la production pendant "
            f"{fr(lat / 1000, 0, 's')} ({renvoi})")


def section_limites(d):
    autres = sum(q["culture"] == "Autre" for q in d["parcelles"])
    cal = (get(d, "lac.lst.calibrage") or [{}])[0]
    return f"""<section><h1>11. Limites et suites</h1>
{liste([
        f"Un seul poste héberge toute la pile. Les trois brokers Kafka partagent un disque, ici un disque dur de 5 400 tr/min : ses écritures synchronisées faisaient perdre son leader au quorum KRaft, dont les délais ont dû être allongés (journal, section 8){suspension_panne(d)}. Un SSD est recommandé. HDFS n'a qu'un DataNode (réplication 1) et Cassandra un seul nœud : le keyspace déclare le facteur 3 du cluster commun, mais les écritures se font en LOCAL_ONE. La note de dimensionnement donne la configuration cible.",
        "Les capteurs sont simulés. Leur réalisme vient du calibrage ERA5-Land, et les défauts suivent les lois choisies dans le simulateur.",
        f"{autres} parcelles sur {len(d['parcelles'])} n'ont pas de culture déclarée. Les corrélations par culture portent donc sur {len(d['parcelles']) - autres} parcelles, et le contrôle de culture par Qdrant ne conclut pas (section 8) : il demande plusieurs parcelles déclarées par culture. Les suggestions de Qdrant pour les parcelles « Autre » seraient à confirmer sur le terrain.",
        f"Au backtest 2023-2024, la calibration VIIRS ramène le biais de {fr(cal.get('biais_brut'), 2, '°C')} à {fr(cal.get('biais_calibre'), 2, '°C')} : ce biais résiduel justifie l'indicateur de source de la série fusionnée. Le produit NOAA-20 VJ121A2 (même algorithme VNP21) pourra prendre le relais de S-NPP pour les composites postérieurs à 2026.",
        "Ni le bonus Sedona ni les spécialisations B et C ne sont traités. La jointure de paires de M4 pourrait passer à Apache Sedona, et le graphe VOISINE de M7 reprendrait directement la structure de paires du variogramme NDVI.",
    ])}</section>"""


def section_sources():
    sources = [
        "Cahier des charges du projet fédérateur Big Data &amp; NoSQL : extension AgriParcelles (AgriData Lake).",
        "Application AgriParcelles finale du groupe 8, zone Z6 : 100 parcelles, protocole de géostatistique à 12 variantes et rasters de F7 (<code>data/metadata/modeles.json</code>, <code>config.json</code>).",
        "Wan, Z., Hook, S., Hulley, G. MOD11A2 v061, MODIS/Terra LST/Emissivity 8-Day L3 Global 1 km. NASA LP DAAC, via le service de sous-ensembles de l'ORNL DAAC.",
        "Hulley, G., Hook, S. VNP21A2 v002, VIIRS/NPP LST/Emissivity 8-Day L3 Global 1 km. NASA LP DAAC, via l'ORNL DAAC.",
        "ESA Copernicus, Sentinel-2 niveau 2A, collection <code>sentinel-2-l2a</code> de Microsoft Planetary Computer.",
        "Muñoz-Sabater, J. et al. (2021). ERA5-Land: a state-of-the-art global reanalysis dataset for land applications. <i>Earth System Science Data</i>, 13, 4349-4383. Données servies par l'API historique d'Open-Meteo.",
        "FAO, Global Administrative Unit Layers (GAUL) 2025, niveau 2 : contour de la province d'Al Haouz (zone Z6).",
        "Logiciels : Apache Kafka 3.9.0, Apache Spark 3.5.6, Apache Hadoop 3.4.2, Apache Cassandra 5.0, PostgreSQL 16, TimescaleDB 2.17.2, PostGIS 3.5, Valkey 8, Qdrant 1.15.5, Flask, Leaflet.",
        "Photographie de couverture : Timothy A. Gonsalves, Wikimedia Commons, CC BY-SA 4.0.",
    ]
    return f"""<section><h1>Sources</h1><ol class="note">{''.join(f'<li>{typo(s)}</li>' for s in sources)}</ol></section>"""


def rapport(d):
    figs = figures_rapport(d)
    corps = "".join([couverture(), synthese(d), section_donnees(d, figs), section_architecture(d), section_m1(d, figs),
                     section_m2(d, figs), section_m3(d, figs), section_m4(d, figs), section_m5(d), section_m8(d),
                     section_app(d), section_perf(d), section_limites(d), section_sources()])
    return document("AgriData Lake, Al Haouz : rapport technique", corps)


# ---------------------------------------------------------------- note de dimensionnement

def note(d):
    vol = get(d, "demo.volumes", {})
    disques = get(d, "pile.disques", {})
    debit = get(d, "demo.m1_debit", {})
    jour = 4 * 100 * 1440
    messages = get(d, "defauts.messages")
    taille_json = debit["octets_json"] / debit["messages"] if debit.get("messages") else None
    kafka = get(disques, "kafka", {})
    kafka_capteurs = kafka.get("capteurs.mesures", {}).get("octets")       # nom de topic avec un point : pas de get()
    conserves = (vol.get("kafka_messages") or {}).get("capteurs.mesures")
    par_message = kafka_capteurs / 3 / conserves if kafka_capteurs and conserves else None
    cas = get(disques, "cassandra", {})
    ts = get(disques, "timescale", {})
    hdfs = get(disques, "hdfs", {})
    ndvi = get(d, "lac.ndvi", {})
    lst = get(d, "lac.lst.bronze", {})
    lst_pixels = sum(v.get("pixels", 0) for v in lst.values())
    tl = vol.get("timescale_lignes", {})
    campagnes = ndvi.get("campagnes") or []
    debut, fin = periode_rejeu(d)
    jours_meteo = (datetime(2026, 12, 1) - datetime(2019, 1, 1)).days
    cellules = d.get("era5_cellules")
    pixels_1km = get(d, "zone.emprise_km2", 0) / 0.926625433 ** 2          # pixel MODIS sinusoïdal : 926,6 m
    composites = sum(v.get("composites", 0) for v in lst.values())
    composites_modis = get(lst, "MODIS.composites") or 0
    mois_m4 = 12 * 8 - 1                                                     # janvier 2019 à novembre 2026
    volumes = [
        ["Messages capteurs, 30 jours", "4 × 100 × 1 440 × 30", fr(jour * 30), fr(messages),
         f"Kafka : {octets(kafka_capteurs)} (3 réplicas)"],
        ["Brut Cassandra, 90 jours de TTL", "576 000 lignes/jour × 90", fr(jour * 90), fr(get(vol, "cassandra.lignes")),
         f"{octets(cas.get('espace_vivant'))} vivants"],
        ["capteurs_5min (TimescaleDB)", "100 × 4 × 288 fenêtres/jour", f"{fr(100 * 4 * 288)}/jour", fr(tl.get("capteurs_5min")),
         octets(ts.get("capteurs_5min"))],
        ["NDVI au pixel (bronze)", "≈ 300 pixels × 100 × 580 dates", fr(300 * 100 * 580), fr(ndvi.get("bronze_lignes")),
         f"HDFS : {octets(get(hdfs, 'bronze/ndvi.octets'))}"],
        ["LST MODIS et VIIRS (bronze)", f"≈ {fr(pixels_1km)} pixels de 1 km × {fr(composites)} composites",
         fr(pixels_1km * composites) if pixels_1km and composites else "–", fr(lst_pixels),
         f"HDFS : {octets(get(hdfs, 'bronze/lst.octets') + get(hdfs, 'bronze/viirs.octets') if get(hdfs, 'bronze/lst.octets') is not None and get(hdfs, 'bronze/viirs.octets') is not None else None)}"],
        ["ERA5-Land horaire", f"{fr(cellules)} cellules × 24 h × {fr(jours_meteo)} jours",
         fr(cellules * 24 * jours_meteo) if cellules else "–", fr(tl.get("meteo_horaire")),
         octets(ts.get("meteo_horaire"))],
        ["Modèles de variogramme (M4)", f"12 variantes × ({fr(composites_modis)} composites + {mois_m4} mois)",
         fr(12 * (composites_modis + mois_m4)) if composites_modis else "–", fr(get(d, "lac.geostat.modeles")),
         octets(ts.get("variogrammes"))],
        ["Profils phénologiques (Qdrant)", "parcelles × campagnes complètes", fr(100 * len(campagnes)),
         fr(vol.get("qdrant_points") if isinstance(vol.get("qdrant_points"), int) else None), "36 flottants par point"],
    ]
    partitions = [
        ["Kafka capteurs.mesures", "hachage de num_parcelle, 6 partitions",
         f"≈ 17 parcelles et {fr(jour / 6)} messages par jour et par partition",
         "ordre garanti par parcelle ; 6 tâches Spark lisent en parallèle ; extensible aux 8 zones du cluster commun"],
        ["Cassandra", "(num_parcelle, jour)",
         f"5 760 lignes ; moyenne mesurée {octets(cas.get('partition_moyenne_octets'))}, max. {octets(cas.get('partition_max_octets'))}",
         "partition bornée ; 24 h = 2 partitions ; aucun point chaud, 100 parcelles écrivent en même temps"],
        ["HDFS silver et gold", "zone / annee / mois, un fichier par partition",
         f"silver : {fr(get(hdfs, 'silver.fichiers'))} fichiers pour {octets(get(hdfs, 'silver.octets'))}",
         "élagage au mois demandé ; pas de petits fichiers"],
        ["TimescaleDB", "temps (chunks), segmentation num_parcelle, capteur",
         "capteurs : 7 jours (≈ 806 400 lignes) ; indices et variogrammes : 1 an ; météo : 90 jours",
         "le chunk actif tient en mémoire ; un chunk entier se compresse ou s'exclut du plan"],
        ["Valkey, Qdrant", "une clé par parcelle ; une collection", f"{fr(vol.get('valkey_cles'))} clés ; {fr(vol.get('qdrant_points') if isinstance(vol.get('qdrant_points'), int) else None)} points",
         "volumes faibles, une seule instance suffit"],
    ]
    replication = [
        ["Kafka", "RF 3 sur 3 brokers, min.insync 2, acks=all", "identique", "1 broker (démontré : 0 perte)"],
        ["HDFS", "1 DataNode, dfs.replication = 1", "3 DataNodes, réplication 3", "2 DataNodes"],
        ["Cassandra", "1 nœud ; keyspace NTS dc1 : 3 ; LOCAL_ONE", "3 nœuds, LOCAL_QUORUM", "1 nœud sur 3"],
        ["TimescaleDB", "instance unique, volume Docker", "réplique en flux (streaming replication)", "bascule sur la réplique"],
        ["Valkey, Qdrant", "instance unique", "réplique facultative", "reconstruits par serving.py depuis les stores"],
    ]
    retention = [
        ["capteurs.mesures", "14 jours", "retention.ms : rejeu possible pendant deux semaines"],
        ["parcelles.evenements", "illimitée", "retention.ms = -1 : journal complet des créations F5"],
        ["alertes", "30 jours", "retention.ms : historique des alertes de F8"],
        ["Cassandra mesures_parcelle_jour", "90 jours", "default_time_to_live 7 776 000 s ; TWCS d'un jour : expiration par SSTable entière"],
        ["capteurs_5min, meteo_horaire", "conservées", "compression au-delà de 7 jours"],
        ["indices_parcelle", "conservée", "compression au-delà de 400 jours (séries relues par F9)"],
        ["capteurs_1j, meteo_1j", "conservés", "agrégats continus rafraîchis par politique (90 jours glissants pour capteurs_1j)"],
        ["Valkey ndvi:*, gee:quota:*", "24 h ; 60 s", "EXPIRE à l'écriture"],
        ["HDFS bronze", "conservé", "source de rejeu ; silver et gold se recalculent"],
    ]
    memoire = get(d, "pile.memoire", {})
    total_mem = sum(v.get("octets", 0) for v in memoire.values())
    zones = 8
    return document("Note de dimensionnement, zone Z6", f"""
<h1>Note de dimensionnement, zone Z6</h1>
{p(f"Hypothèses du cahier des charges : parcelles de 3 ha en moyenne ({fr(sum(q['superficie_ha'] for q in d['parcelles']) / len(d['parcelles']), 2)} ha mesurés sur nos 100 parcelles), 4 capteurs à la minute, NDVI au pixel de 10 m depuis 2019, LST de 1 km en composites de 8 jours. Chaque volume est recalculé puis confronté à la pile en fonctionnement ; le rejeu couvre la période du {date_fr(debut)} au {date_fr(fin)}.")}
<h2>1. Volumes recalculés et mesurés</h2>
{tableau(["Données", "Calcul", "Théorique", "Mesuré", "Disque"], volumes, num=(2, 3), cls="dense", largeurs=["22%", "24%", "16%", "14%", "24%"])}
{p(f"Un message JSON pèse {fr(taille_json, 0, 'octets') if taille_json else manquant('taille d’un message')} en moyenne. Sur disque, Kafka en stocke {fr(par_message, 0, 'octets') if par_message else manquant('octets par message')} par réplica, grâce à la compression lz4 des lots. L'écart entre les messages théoriques et mesurés vient des défauts injectés : {fr(len(get(d, 'defauts.doublon', [])))} doublons ajoutés, et des minutes retirées par les {fr(len(get(d, 'defauts.pannes', [])))} pannes. Le total ingéré, {millions(vol['enregistrements_ingeres'], 2) if vol.get('enregistrements_ingeres') else manquant('total')}, dépasse le seuil de 30 M.")}
<h2>2. Partitionnement</h2>
{tableau(["Store", "Clé", "Taille d'une partition", "Justification"], partitions, cls="dense", largeurs=["17%", "22%", "30%", "31%"])}
<h2>3. Réplication</h2>
{tableau(["Store", "Poste de développement", "Cluster cible", "Panne tolérée"], replication, cls="dense", largeurs=["14%", "33%", "27%", "26%"])}
{p("Sur le poste, HDFS déclare une réplication de 1 : avec un seul DataNode, le défaut de 3 laissait 73 % des blocs sous-répliqués. Le keyspace Cassandra garde le facteur 3 du cluster commun ; un seul nœud répond en LOCAL_ONE. Les deux valeurs passent à 3 sur le cluster commun sans modifier le code.")}
<h2>4. TTL et rétention</h2>
{tableau(["Données", "Durée", "Mécanisme"], retention, cls="dense", largeurs=["29%", "14%", "57%"])}
<h2>5. Passage aux 8 zones du cluster commun</h2>
{p(f"Avec 8 zones, le flux atteint {fr(jour * zones / 1e6, 2)} M messages par jour, soit {fr(jour * zones * 30 / 1e6, 0)} M sur 30 jours. Kafka conserve 14 jours, soit environ {octets(par_message * 3 * jour * zones * 14) if par_message else manquant('octets par message')} sur 3 réplicas. Cassandra garde en régime permanent {fr(jour * 90 * zones / 1e6, 0)} M lignes. Le débit de rejeu mesuré, {val(d, 'defauts.debit_msg_s')} msg/s, représente {fr((get(d, 'defauts.debit_msg_s') or 0) * 60 / (jour * zones / 1440), 0)} fois le rythme réel des 8 zones (3 200 messages par minute). Les 6 partitions restent suffisantes.")}
{p(f"Mémoire mesurée des conteneurs en fonctionnement : {octets(total_mem)} ({len(memoire)} conteneurs), plus les jobs Spark lancés un par un (pilote de 3 Go). La recommandation de 16 Go de RAM du cahier des charges laisse donc la marge d'un job Spark et du système.") if memoire else ""}
{p(f"Disque : la VM Docker du poste est sur un disque dur de 5 400 tr/min, dont les écritures synchronisées faisaient perdre son leader au quorum KRaft (délais allongés, journal, section 8){suspension_panne(d, renvoi='rapport, M1')}. Un SSD est recommandé pour le cluster commun.")}""")


# ---------------------------------------------------------------- point d'entrée

def nombre_de_pages(pdf):
    contenu = pdf.read_bytes()
    comptes = [int(n) for n in re.findall(rb"/Count (\d+)", contenu)]
    return max(comptes) if comptes else len(re.findall(rb"/Type\s*/Page[^s]", contenu))


def main():
    parser = argparse.ArgumentParser(description="Rapport et note de dimensionnement (PDF) depuis les mesures.")
    parser.add_argument("--html", action="store_true", help="garder les pages HTML dans Livrables/html/")
    args = parser.parse_args()
    d = donnees()
    OUT.mkdir(exist_ok=True)
    bilan = 0
    for nom, page, limite in (("Rapport_AgriData_Al_Haouz.pdf", rapport(d), 25), ("Note_dimensionnement_Z6.pdf", note(d), 3)):
        imprimer(page, OUT / nom, args.html)
        pages = nombre_de_pages(OUT / nom)
        manques = re.findall(r'class="manque">\[([^\]]+)\]', page)
        print(f"{nom} : {pages} pages (limite {limite}) ; valeurs manquantes : {len(manques)} {sorted(set(manques))[:12]}")
        bilan |= pages > limite
    if args.html is False and (OUT / "html").exists() and not any((OUT / "html").iterdir()):
        (OUT / "html").rmdir()
    raise SystemExit(1 if bilan else 0)


if __name__ == "__main__":
    main()
