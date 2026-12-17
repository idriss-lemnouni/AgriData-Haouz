"""Schéma du workflow de l'application en une figure : des sources aux pages / et /haouz.

Sept étapes de gauche à droite (sources, ingestion, traitement, lac et publication, bases de service,
API Flask, pages) et un trait par flux : capteurs en rouge, lots satellite en bleu-vert, référentiel et
écritures de F5 en violet, lectures de l'API en gris. Chaque libellé reprend le code du projet
(scripts/, application/app.py, bigdata.py, geostat.py, infra/docker-compose.yml) ; aucune mesure.

Lancement (depuis la racine du projet) :
    python scripts/schema_workflow.py              SVG autonome (polices Barlow embarquées) et PNG en 2x
    python scripts/schema_workflow.py --sans-png    SVG seul
Écrit Livrables/figures/workflow_application.svg et .png ; le PNG est rendu par Edge sans interface
(variable EDGE pour un autre chemin, comme livrables.py).
Le rapport imprime le SVG en figure 3, sur une page à l'italienne ; le support recadre le PNG entre y = 118 et
y = 1118 (sans en-tête ni mention de source) pour sa diapositive d'annexe : garder ces deux bandes vides.
"""
import argparse
import base64
import os
import subprocess
import sys
import tempfile
from html import escape
from pathlib import Path

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
FONTS = ROOT / "application" / "static" / "fonts"
SORTIE = ROOT / "Livrables" / "figures" / "workflow_application.svg"
EDGE = os.environ.get("EDGE", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")

W, H = 1920, 1180
INK, BODY, MUTED, RULE = "#1d2a2e", "#3d4b51", "#5b6770", "#cfd6d8"
RED, TEAL, VIOLET, GREY, NEUTRAL = "#b5482b", "#0092a5", "#5a5fc8", "#6b787e", "#8d999e"
TINT = {RED: "#f8ece8", TEAL: "#e5f4f6", VIOLET: "#eeeefa", GREY: "#f0f3f4", NEUTRAL: "#eef1f2"}
MARK = {RED: "r", TEAL: "t", VIOLET: "v", GREY: "g"}
TAGFILL = "#e4eaec"
TAGTINT = {RED: "#f2d9d1", TEAL: "#cdeaee", VIOLET: "#dedff5"}

WIDTHS = [222, 192, 232, 204, 236, 284, 218]
GAP, LEFT = 44, 34
COLS = []
_x = LEFT
for _w in WIDTHS:
    COLS.append((_x, _w))
    _x += _w + GAP


def X(i):
    return COLS[i - 1][0]


def WD(i):
    return COLS[i - 1][1]


def R(i):
    return COLS[i - 1][0] + COLS[i - 1][1]


nodes, arrows, labels, deco = [], [], [], []


def runs(line, default):
    """`code` -> police des identifiants, *texte* -> sous-titre ; '!classe ' en tête change la classe par défaut."""
    if line.startswith("!"):
        default, line = line[1:].split(" ", 1)
    spans, buf, mode = [], "", None
    for ch in line:
        if ch in "`*":
            if buf:
                spans.append((buf, {"`": "id", "*": "st"}.get(mode, default)))
            buf = ""
            mode = None if mode == ch else ch
        else:
            buf += ch
    if buf:
        spans.append((buf, {"`": "id", "*": "st"}.get(mode, default)))
    return spans


def text(x, y, line, default="tx", anchor=None, cls=None):
    inner = "".join(f'<tspan class="{c}">{escape(t)}</tspan>' for t, c in runs(line, default))
    a = f' text-anchor="{anchor}"' if anchor else ""
    k = f' class="{cls}"' if cls else ""
    return f'<text x="{x:g}" y="{y:g}"{a}{k}>{inner}</text>'


def lines_at(x, y, lines, first="ti"):
    out = []
    for i, line in enumerate(lines):
        out.append(text(x, y, line, first if i == 0 else "tx"))
        y += 19 if i == 0 else 17
    return out


def rect(x, y, w, h, stroke=None, fill="#ffffff", rx=8, sw=1.4, dash=None):
    s = f' stroke="{stroke}" stroke-width="{sw}"' if stroke else ""
    d = f' stroke-dasharray="{dash}"' if dash else ""
    return f'<rect x="{x:g}" y="{y:g}" width="{w:g}" height="{h:g}" rx="{rx}" fill="{fill}"{s}{d}/>'


def cylinder(x, y, w, h, stroke, ry=6):
    side = f"M{x},{y + ry} V{y + h - ry} A{w / 2:g},{ry} 0 0 0 {x + w},{y + h - ry} V{y + ry}"
    return (f'<path d="{side}" fill="#ffffff" stroke="{stroke}" stroke-width="1.4"/>'
            f'<ellipse cx="{x + w / 2:g}" cy="{y + ry}" rx="{w / 2:g}" ry="{ry}" fill="{TINT[stroke]}" '
            f'stroke="{stroke}" stroke-width="1.4"/>')


def group(nid, box, inner, passable=False):
    x, y, w, h = box
    p = ' data-pass="1"' if passable else ""
    nodes.append(f'<g id="{nid}" data-box="{x:g} {y:g} {w:g} {h:g}"{p}>' + "".join(inner) + "</g>")


def proc(nid, x, y, w, h, color, lines, fill="#ffffff", sw=1.5, dash=None):
    group(nid, (x, y, w, h), [rect(x, y, w, h, color, fill, sw=sw, dash=dash)] + lines_at(x + 12, y + 21, lines))


def source(nid, x, y, w, h, color, lines):
    proc(nid, x, y, w, h, color, lines, fill=TINT[color], sw=1)


def store(nid, x, y, w, h, color, lines):
    group(nid, (x, y, w, h), [cylinder(x, y, w, h, color)] + lines_at(x + 12, y + 30, lines))


FLOW = {"F8": RED, "F9": TEAL, "F10": TEAL, "F12": TEAL, "F7": TEAL, "F2": VIOLET, "F5": VIOLET}


def tag(x, y_base, label):
    w = 10 + 6.2 * len(label)
    fill = TAGTINT[FLOW[label]] if label in FLOW else TAGFILL
    return (rect(x, y_base - 12, w, 16, None, fill, rx=4).replace("<rect ", '<rect class="tagr" ', 1)
            + f'<text x="{x + w / 2:.1f}" y="{y_base}" text-anchor="middle" class="tg">{escape(label)}</text>')


def tag_right(x_right, y_base, label):
    return tag(x_right - (10 + 6.2 * len(label)), y_base, label)


def route(x, w, y_base, path, note, label):
    s = f'<text x="{x + 12}" y="{y_base}"><tspan class="id">{escape(path)}</tspan>'
    if note:
        s += f'<tspan class="mu" dx="7">{escape(note)}</tspan>'
    return s + "</text>" + tag_right(x + w - 10, y_base, label)


def kafka(nid, x, y, w, h, color, head, topics, foot=None):
    inner = [rect(x, y, w, h, color, sw=1.5)] + lines_at(x + 12, y + 21, head)
    for ty, name in topics:
        inner.append(rect(x + 12, ty, w - 24, 26, color, TINT[color], rx=13, sw=1))
        inner.append(text(x + 24, ty + 17.5, f"`{name}`"))
        gx = x + w - 44
        for k in range(4):
            inner.append(f'<rect x="{gx + 6 * k}" y="{ty + 8}" width="3" height="10" rx="1" fill="{color}" '
                         f'opacity="{0.3 + 0.2 * k:.1f}"/>')
    if foot:
        inner.append(text(x + 12, y + h - 11, foot, "mu"))
    group(nid, (x, y, w, h), inner)


def page(nid, x, y, w, h, path, title, feats, foot=()):
    inner = [rect(x, y, w, h, GREY, sw=1.4),
             f'<path d="M{x + 0.7},{y + 30} V{y + 8} a8,8 0 0 1 8,-8 H{x + w - 8} a8,8 0 0 1 8,8 V{y + 30} Z" '
             f'fill="#e9eef0"/>',
             f'<line x1="{x}" y1="{y + 30}" x2="{x + w}" y2="{y + 30}" stroke="{GREY}" stroke-width="1"/>',
             rect(x + 10, y + 6, w - 20, 18, None, "#ffffff", rx=9),
             text(x + 20, y + 19.5, f"`{path}`"),
             text(x + 12, y + 53, title, "ti")]
    yy = y + 76
    for label, lines in feats:
        inner.append(tag(x + 12, yy, label))
        for k, line in enumerate(lines):
            inner.append(text(x + 58, yy + 17 * k, line))
        yy += 17 * len(lines) + 5
    for k, line in enumerate(foot):
        inner.append(text(x + 12, yy + 4 + 17 * k, line, "mu"))
    group(nid, (x, y, w, h), inner)


def path_d(pts, r=7):
    d = f"M{pts[0][0]:g},{pts[0][1]:g}"
    for i in range(1, len(pts) - 1):
        (x0, y0), (x1, y1), (x2, y2) = pts[i - 1], pts[i], pts[i + 1]
        l0, l1 = abs(x1 - x0) + abs(y1 - y0), abs(x2 - x1) + abs(y2 - y1)
        rr = min(r, l0 / 2, l1 / 2)
        ax, ay = x1 - (x1 - x0) / l0 * rr, y1 - (y1 - y0) / l0 * rr
        bx, by = x1 + (x2 - x1) / l1 * rr, y1 + (y2 - y1) / l1 * rr
        d += f" L{ax:g},{ay:g} Q{x1:g},{y1:g} {bx:g},{by:g}"
    return d + f" L{pts[-1][0]:g},{pts[-1][1]:g}"


def arrow(aid, pts, color, width=None, dash=None, halo=False):
    width = width or (1.6 if color == GREY else 2.2)
    d = path_d(pts)
    s = f'<path d="{d}" fill="none" stroke="#ffffff" stroke-width="{width + 6:g}"/>' if halo else ""
    da = f' stroke-dasharray="{dash}"' if dash else ""
    s += (f'<path id="{aid}" class="arrow" d="{d}" fill="none" stroke="{color}" stroke-width="{width:g}" '
          f'stroke-linejoin="round"{da} marker-end="url(#m{MARK[color]})"/>')
    arrows.append(s)


def label(x, y, line, anchor=None):
    labels.append(text(x, y, line, "lbt", anchor, cls="lb"))


# ---------------------------------------------------------------- en-tête, légende, étapes
deco.append(text(LEFT, 60, "Workflow de l’application AgriData Al Haouz", "h1"))
deco.append(text(LEFT, 91, "Zone Z6, province d’Al Haouz : des capteurs et des satellites jusqu’aux pages / et /haouz", "h2"))

legend = [(RED, "Flux capteurs en temps réel"), (TEAL, "Lots satellite et ERA5-Land"),
          (VIOLET, "Référentiel et écritures de F5"), (GREY, "Lectures de l’API, réponses aux pages")]
for k, (color, txt) in enumerate(legend):
    lx, ly = (1268, 1556)[k % 2], (40, 64)[k // 2]
    arrow(f"leg{k}", [(lx, ly), (lx + 36, ly)], color)
    deco.append(text(lx + 46, ly + 4.5, txt, "lg"))
sy = 92


def shape_icon(kind, sx):
    if kind == "source":
        return rect(sx, sy - 7, 24, 14, NEUTRAL, TINT[NEUTRAL], rx=3, sw=1)
    if kind == "traitement":
        return rect(sx, sy - 7, 24, 14, GREY, rx=3, sw=1.2)
    if kind == "stockage":
        return cylinder(sx + 3, sy - 8, 18, 16, NEUTRAL, ry=3)
    if kind == "topic Kafka":
        return rect(sx, sy - 6, 26, 12, NEUTRAL, TINT[NEUTRAL], rx=6, sw=1)
    return (rect(sx, sy - 8, 24, 16, GREY, rx=3, sw=1.2)
            + f'<rect x="{sx + 0.7}" y="{sy - 7.3}" width="22.6" height="4.6" fill="#e9eef0"/>')


sx = 1268
for name, width in [("source", 44), ("traitement", 64), ("stockage", 54), ("topic Kafka", 70), ("page web", 56)]:
    deco.append(shape_icon(name, sx))
    deco.append(text(sx + 32, sy + 4.5, name, "mu"))
    sx += 32 + width + 22

STAGES = [("Sources", "capteurs, satellites, réanalyse"), ("Ingestion", "journal Kafka, dépôt brut HDFS"),
          ("Traitement", "Spark et scripts Python"), ("Lac et publication", "silver et gold, chargements"),
          ("Bases de service", "lues par l’API"), ("API Flask", "Gunicorn, conteneur web"),
          ("Pages web", "dans le navigateur")]
for i, (name, sub) in enumerate(STAGES, 1):
    deco.append(text(X(i), 148, name, "sg"))
    deco.append(text(X(i), 167, sub, "mu"))
    deco.append(f'<line x1="{X(i)}" y1="178" x2="{R(i)}" y2="178" stroke="{RULE}" stroke-width="1.2"/>')

# ---------------------------------------------------------------- 1. sources
source("s-capteurs", X(1), 202, WD(1), 106, RED,
       ["Capteurs simulés", "`simulateur.py`", "4 capteurs × 100 parcelles", "`t_air, t_sol, hum_sol, pluie`",
        "rejeu de 30 jours, puis direct"])
source("s-era5", X(1), 342, WD(1), 72, TEAL, ["ERA5-Land horaire", "`era5.py`, API Open-Meteo",
                                              "maille de 0,1° la plus proche"])
source("s-lst", X(1), 470, WD(1), 88, TEAL, ["LST MODIS et VIIRS", "`MOD11A2`, `VNP21A2` : 1 km, 8 jours",
                                             "NASA ORNL DAAC", "`acquerir.py`, `bronze_lst.py`"])
source("s-ndvi", X(1), 586, WD(1), 72, TEAL, ["NDVI Sentinel-2 L2A", "10 m, Planetary Computer",
                                              "`sentinel_public.py`, mois par mois"])

# ---------------------------------------------------------------- 2. ingestion
kafka("k-capteurs", X(2), 198, WD(2), 140, RED, ["Kafka", "!mu 3 courtiers, mode KRaft"],
      [(249, "capteurs.mesures"), (287, "alertes")])
group("h-bronze", (X(2), 352, WD(2), 328),
      [cylinder(X(2), 352, WD(2), 328, TEAL), text(X(2) + 12, 382, "HDFS /agri/bronze", "ti"),
       text(X(2) + 12, 412, "`era5/`"), text(X(2) + 12, 517, "`lst/`"), text(X(2) + 12, 626, "`ndvi/`"),
       text(X(2) + 12, 662, "!mu chargé par `infra/hdfs.sh`")])
kafka("k-evenements", X(2), 930, WD(2), 88, VIOLET, ["Kafka"], [(962, "parcelles.evenements")],
      foot="journal des écritures de F5")

# ---------------------------------------------------------------- 3. traitement
group("p-flux", (X(3), 198, WD(3), 262),
      [rect(X(3), 198, WD(3), 262, RED, sw=1.5)] + lines_at(X(3) + 12, 219, ["Spark Structured Streaming", "`flux.py`"])
      + [rect(X(3) + 12, 250, WD(3) - 24, 88, RED, TINT[RED], rx=6, sw=1)]
      + lines_at(X(3) + 24, 268, ["Requête brute, toutes les 2 s", "chaque mesure, dernière valeur",
                                   "alertes : gel, stress hydrique,", "capteur muet"], first="st")
      + [rect(X(3) + 12, 348, WD(3) - 24, 104, RED, TINT[RED], rx=6, sw=1)]
      + lines_at(X(3) + 24, 366, ["Requête agrégée, filigrane 10 min", "dédoublonnage par `id_message`",
                                   "fenêtres de 5 min et d’1 h"], first="st"))
proc("p-lac", X(3), 478, WD(3), 106, TEAL,
     ["Spark batch", "`lac.py`", "`--lst` : QC, MODIS = a + b × VIIRS", "`--ndvi` : NDVI du jour, phénologie",
      "`--geostat` : 12 variantes (M4)"])
proc("p-geostat", X(3), 820, WD(3), 104, TEAL,
     ["Projet de géostatistique", "`krigeage.py` : 12 variantes", "sur une grille de 500 m",
      "`preparer_f7.py` : images de F7", "!mu LST MODIS des 100 parcelles"])

# ---------------------------------------------------------------- 4. lac et publication
store("h-lac", X(4), 470, WD(4), 118, TEAL,
      ["Lac HDFS, silver et gold", "`lst_fusion, lst_parcelles`", "`ndvi_jour, phenologie`",
       "`variogrammes, capteurs_1h`", "!mu en Parquet"])
group("p-publication", (X(4), 610, WD(4), 190),
      [rect(X(4), 610, WD(4), 190, None, "#eef7f8", rx=10), text(X(4) + 12, 629, "Publication du gold, Spark", "st"),
       rect(X(4) + 10, 638, WD(4) - 20, 72, TEAL, sw=1.4)]
      + lines_at(X(4) + 22, 656, ["serving.py", "`--stores` : TimescaleDB, Valkey", "`--phenologie` : Qdrant, Valkey"],
                 first="st")
      + [rect(X(4) + 10, 720, WD(4) - 20, 70, TEAL, sw=1.4)]
      + lines_at(X(4) + 22, 738, ["cartes_zone.py", "krigeage du mois, variante", "retenue : GeoTIFF, PNG"], first="st"),
      passable=True)
proc("p-outbox", X(4), 944, WD(4), 72, VIOLET, ["outbox.py", "relais de `event_outbox`", "producteur idempotent"])

# ---------------------------------------------------------------- 5. bases de service
store("d-cassandra", X(5), 200, WD(5), 82, RED,
      ["Cassandra", "`agri.mesures_parcelle_jour`", "!mu partition : parcelle, jour"])
store("d-valkey", X(5), 292, WD(5), 100, NEUTRAL,
      ["Valkey", "`capteur:last:{num}`", "`alertes:recentes`, canal `alertes`", "`phenologie:suspectes`, `parcelles:geo`"])
store("d-timescale", X(5), 404, WD(5), 100, NEUTRAL,
      ["TimescaleDB et PostGIS", "`capteurs_5min`", "`indices_parcelle` : NDVI, LST", "`variogrammes`, `parcelles`"])
store("d-qdrant", X(5), 516, WD(5), 82, TEAL,
      ["Qdrant", "collection `phenologie`", "!mu 36 composites NDVI par parcelle"])
store("d-geotiff", X(5), 706, WD(5), 84, TEAL,
      ["HDFS /agri/gold/geotiff", "cartes mensuelles krigées", "!mu copie locale : `data/gold/cartes`"])
store("d-f7", X(5), 832, WD(5), 84, TEAL,
      ["Fichiers de F7", "`rasters/modeles` : 12 variantes", "`static/geostat`, `data/processed`"])
store("d-sqlite", X(5), 934, WD(5), 98, VIOLET,
      ["SQLite et SpatiaLite", "`agriparcelles.sqlite`", "`parcelles` et `event_outbox`", "!mu dans la même transaction"])

# ---------------------------------------------------------------- 6. API Flask
bx, bw = X(6), WD(6)
inner = [rect(bx, 198, bw, 594, GREY, sw=1.4), text(bx + 12, 219, "bigdata.py", "ti"),
         text(bx + 12, 237, "routes de l’Observatoire", "mu")]
blocks = [
    (246, 26, [("/api/capteurs/<num>/brut", "mesures brutes", "F8")]),
    (294, 94, [("/api/capteurs/<num>", "dernière valeur", "F8"), ("/api/alertes", "alertes récentes", "F8"),
               ("/api/alertes/stream", "SSE", "F8"), ("/api/suspectes", "contrôle de culture", "F10"),
               ("/api/proximite", "GEOSEARCH", "M8")]),
    (406, 77, [("/api/capteurs/<num>", "24 h par 5 min", "F8"), ("/api/series/<num>", "NDVI et LST", "F9"),
               ("/api/krigeage/<zone>", "manifeste", "F12"),
               ("/api/krigeage/<zone>/<jour>", "12 variantes", "F12")]),
    (546, 26, [("/api/similaires/<num>", "voisins NDVI", "F10")]),
    (732, 26, [("/api/krigeage/<zone>/<mois>/<fichier>", None, "F12")]),
]
for top, height, rows in blocks:
    inner.append(rect(bx + 8, top, bw - 16, height, None, "#f2f5f6", rx=5))
    for k, (p, note, lab) in enumerate(rows):
        inner.append(route(bx, bw, top + 17 + 17 * k, p, note, lab))
inner += [text(bx + 12, 775, "GeoTIFF et PNG lus par WebHDFS", "mu"),
          text(bx + 12, 616, "Pile Docker arrêtée : chaque route", "mu"),
          text(bx + 12, 633, "répond avec l’extrait de `data/gold`", "mu"),
          text(bx + 12, 650, "et le signale dans le champ `source`.", "mu")]
group("a-bigdata", (bx, 198, bw, 594), inner)

group("a-geostat", (bx, 832, bw, 84),
      [rect(bx, 832, bw, 84, GREY, sw=1.4), text(bx + 12, 853, "geostat.py", "ti"),
       route(bx, bw, 873, "/api/geostat/…", None, "F7"),
       text(bx + 12, 891, "variantes, variogramme, grille, `export.xlsx`", "mu")])
group("a-app", (bx, 934, bw, 90),
      [rect(bx, 934, bw, 90, GREY, sw=1.4), text(bx + 12, 955, "app.py", "ti"),
       route(bx, bw, 974, "GET /api/parcelles", None, "F2"),
       route(bx, bw, 991, "POST, PUT, DELETE /api/parcelles", None, "F5"),
       route(bx, bw, 1008, "POST /api/ndvi", "cache Valkey 24 h", "F6")])
proc("x-planetary", bx, 1050, bw, 50, GREY, ["!st Planetary Computer", "!mu STAC Sentinel-2 L2A, appelé à la demande"],
     sw=1.2, dash="5 4")

# ---------------------------------------------------------------- 7. pages
page("w-haouz", X(7), 330, WD(7), 250, "/haouz", "Observatoire",
     [("F8", ["Capteurs en direct,", "alertes du flux"]), ("F9", ["NDVI et LST depuis 2019"]),
      ("F10", ["Parcelles au profil de", "végétation semblable"]), ("F12", ["Température de surface,", "mois par mois"])],
     foot=("F11 relève de la", "spécialisation C."))
page("w-parcelles", X(7), 822, WD(7), 240, "/", "Parcelles et géostatistique",
     [("F1–F4", ["Carte et fonds, couche", "des parcelles, emprise,", "coordonnées WGS84"]),
      ("F5", ["Nouvelle parcelle,", "édition, suppression"]), ("F6", ["NDVI Sentinel-2,", "fenêtre `/ndvi`"]),
      ("F7", ["Température de surface,", "12 variantes de krigeage"])])

# ---------------------------------------------------------------- bande du référentiel, encart de lecture, note
group("r-referentiel", (LEFT, 1056, R(5) - LEFT, 44),
      [rect(LEFT, 1056, R(5) - LEFT, 44, VIOLET, TINT[VIOLET], rx=8, sw=1),
       text(LEFT + 14, 1083, "*Référentiel des 100 parcelles* : `parcelles_z6.geojson`, lu par `simulateur.py`, "
                             "`era5.py`, `sentinel_public.py`, `flux.py`, `serving.py` et `bigdata.py` ; "
                             "`support_modis.csv`, lu par `lac.py`")])
group("n-lecture", (LEFT, 704, R(2) - LEFT, 130),
      [rect(LEFT, 704, R(2) - LEFT, 130, RULE, rx=8, sw=1.2)]
      + lines_at(LEFT + 14, 726, ["Lecture du schéma", "Chaque couleur suit un flux, de sa source jusqu’aux pages.",
                                  "Les codes F1 à F12 relient les routes de l’API aux pages ;",
                                  "leur teinte indique le flux qui alimente la fonction.",
                                  "Les écritures de F5 repartent à gauche : SQLite, outbox, Kafka.",
                                  "Pointillés : export ponctuel ou appel à la demande."], first="st"))
deco.append(text(LEFT, 1146, "!mu D’après le code du projet : `scripts/`, `application/app.py`, `application/bigdata.py`, "
                             "`application/geostat.py`, `infra/docker-compose.yml`."))

# ---------------------------------------------------------------- flèches
# capteurs (rouge)
arrow("r-sim-kafka", [(R(1), 262), (X(2), 262)], RED)
arrow("r-kafka-flux", [(R(2), 262), (X(3), 262)], RED)
arrow("r-flux-alertes", [(X(3), 300), (R(2), 300)], RED)
arrow("r-flux-cassandra", [(R(3), 258), (X(5), 258)], RED)
arrow("r-flux-valkey", [(R(3), 318), (X(5), 318)], RED)
arrow("r-flux-lac", [(R(3), 442), (X(4) + WD(4) / 2, 442), (X(4) + WD(4) / 2, 470)], RED)
# satellite (bleu-vert)
arrow("t-era5-sim", [(120, 342), (120, 308)], TEAL)
arrow("t-era5-bronze", [(R(1), 408), (X(2), 408)], TEAL)
arrow("t-lst-bronze", [(R(1), 513), (X(2), 513)], TEAL)
arrow("t-ndvi-bronze", [(R(1), 622), (X(2), 622)], TEAL)
arrow("t-bronze-lac", [(R(2), 566), (X(3), 566)], TEAL)
arrow("t-lac-hdfs", [(R(3), 528), (X(4), 528)], TEAL)
arrow("t-hdfs-publication", [(X(4) + WD(4) / 2, 588), (X(4) + WD(4) / 2, 610)], TEAL)
arrow("t-serving-valkey", [(R(4) - 10, 650), (R(4) + 6, 650), (R(4) + 6, 380), (X(5), 380)], TEAL)
arrow("t-serving-timescale", [(R(4) - 10, 664), (R(4) + 15, 664), (R(4) + 15, 488), (X(5), 488)], TEAL)
arrow("t-serving-qdrant", [(R(4) - 10, 678), (R(4) + 24, 678), (R(4) + 24, 572), (X(5), 572)], TEAL)
arrow("t-cartes-geotiff", [(R(4) - 10, 756), (X(5), 756)], TEAL)
arrow("t-geostat-f7", [(R(3), 868), (X(5), 868)], TEAL)
# le flux agrégé passe au-dessus du chargement de Valkey
arrow("r-flux-timescale", [(R(3), 426), (X(5), 426)], RED, halo=True)
# référentiel et F5 (violet)
arrow("v-page-app", [(X(7), 1004), (R(6), 1004)], VIOLET)
arrow("v-app-sqlite", [(X(6), 1004), (R(5), 1004)], VIOLET)
arrow("v-sqlite-outbox", [(X(5), 976), (R(4), 976)], VIOLET)
arrow("v-outbox-kafka", [(X(4), 976), (R(2), 976)], VIOLET)
arrow("v-sqlite-referentiel", [(1178, 1032), (1178, 1056)], VIOLET, dash="5 4")
# lectures de l'API et réponses (gris)
for aid, y in [("g-cassandra", 259), ("g-valkey", 340), ("g-timescale", 452), ("g-qdrant", 559), ("g-geotiff", 750),
               ("g-f7", 874), ("g-sqlite", 962)]:
    arrow(aid, [(R(5), y), (X(6), y)], GREY)
arrow("g-bigdata-page", [(R(6), 452), (X(7), 452)], GREY)
arrow("g-geostat-page", [(R(6), 874), (X(7), 874)], GREY)
arrow("g-app-page", [(R(6), 966), (X(7), 966)], GREY)
arrow("g-app-planetary", [(bx + bw / 2, 1024), (bx + bw / 2, 1050)], GREY, dash="5 4")

# étiquettes des flèches
label(X(4) + 12, 251, "mesures brutes")
label(X(4) + 12, 311, "dernière valeur, alertes")
label(X(4) + 12, 419, "agrégats de 5 min")
label(X(4) + WD(4) / 2 + 8, 461, "agrégats d’1 h")
label(128, 331, "calibre le simulateur")
label(X(4) + WD(4) / 2 + 8, 604, "gold")
label(X(4) + 12, 862, "rasters et images de F7")
label((R(2) + X(4)) / 2, 969, "un évènement par écriture", anchor="middle")
label(1170, 1049, "export par `ref_parcelles.py`", anchor="end")
label(bx + bw / 2 + 8, 1042, "F6")


def font_face(family, weight, file):
    data = base64.b64encode((FONTS / file).read_bytes()).decode()
    return (f"@font-face{{font-family:'{family}';font-weight:{weight};font-style:normal;"
            f"src:url(data:font/woff2;base64,{data}) format('woff2')}}")


css = "".join([
    font_face("Barlow", 400, "barlow-latin-400-normal.woff2"),
    font_face("Barlow", 500, "barlow-latin-500-normal.woff2"),
    font_face("Barlow", 600, "barlow-latin-600-normal.woff2"),
    font_face("Barlow Semi Condensed", 500, "barlow-semi-condensed-latin-500-normal.woff2"),
    font_face("Barlow Semi Condensed", 600, "barlow-semi-condensed-latin-600-normal.woff2"),
    f".h1{{font:600 31px 'Barlow Semi Condensed',sans-serif;fill:{INK}}}",
    f".h2{{font:400 16px 'Barlow',sans-serif;fill:{MUTED}}}",
    f".sg{{font:600 17px 'Barlow Semi Condensed',sans-serif;fill:{INK}}}",
    f".ti{{font:600 15.5px 'Barlow Semi Condensed',sans-serif;fill:{INK}}}",
    f".st{{font:600 13.5px 'Barlow Semi Condensed',sans-serif;fill:{INK}}}",
    f".tx{{font:400 13px 'Barlow',sans-serif;fill:{BODY}}}",
    f".id{{font:500 13px 'Barlow Semi Condensed',sans-serif;fill:{INK}}}",
    f".mu{{font:400 12.5px 'Barlow',sans-serif;fill:{MUTED}}}",
    f".tg{{font:600 11.5px 'Barlow Semi Condensed',sans-serif;fill:{INK}}}",
    f".lg{{font:400 13px 'Barlow',sans-serif;fill:{BODY}}}",
    ".lb{paint-order:stroke;stroke:#ffffff;stroke-width:4px;stroke-linejoin:round}",
    "text,tspan{font-variant-ligatures:none !important;"
    "font-feature-settings:'liga' 0,'calt' 0,'dlig' 0 !important}",
    f".lbt{{font:500 12px 'Barlow',sans-serif;fill:{BODY}}}",
])
markers = "".join(
    f'<marker id="m{key}" viewBox="0 0 10 10" refX="9.5" refY="5" markerWidth="9" markerHeight="9" '
    f'markerUnits="userSpaceOnUse" orient="auto"><path d="M0,0.8 L10,5 L0,9.2 z" fill="{color}"/></marker>'
    for color, key in MARK.items())

desc = ("Schéma en sept étapes, de gauche à droite : sources, ingestion, traitement, lac et publication, bases de "
        "service, API Flask, pages web. En rouge, le flux des capteurs simulés passe par Kafka et Spark Structured "
        "Streaming vers Cassandra, Valkey, TimescaleDB et le lac HDFS, puis vers F8. En bleu-vert, les lots MODIS, "
        "VIIRS, Sentinel-2 et ERA5-Land passent par HDFS bronze et Spark batch, puis serving.py et cartes_zone.py "
        "chargent TimescaleDB, Valkey, Qdrant et les cartes GeoTIFF lues par F9, F10 et F12. En violet, les écritures "
        "de F5 vont dans SQLite puis, par outbox.py, dans le topic Kafka parcelles.evenements ; le référentiel des "
        "100 parcelles est exporté de SQLite et lu par toutes les étapes. En gris, bigdata.py, geostat.py et app.py "
        "lisent les bases et servent les pages / et /haouz.")
svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" '
       f'aria-labelledby="titre description" lang="fr">'
       f'<title id="titre">Workflow de l’application AgriData Al Haouz (zone Z6)</title>'
       f'<desc id="description">{escape(desc)}</desc>'
       f'<defs><style>{css}</style>{markers}</defs>'
       f'<rect width="{W}" height="{H}" fill="#ffffff"/>'
       + "".join(deco) + "".join(nodes) + "".join(arrows) + "".join(labels) + "</svg>")


def exporter_png(svg_path, png_path):
    """PNG en 2x (3840 px de large) : capture de la figure par Edge sans interface, profil jetable."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profil:
        subprocess.run([EDGE, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
                        f"--user-data-dir={profil}", "--hide-scrollbars", "--force-device-scale-factor=2",
                        f"--window-size={W},{H}", f"--screenshot={png_path}", svg_path.resolve().as_uri()],
                       check=True, capture_output=True, timeout=120)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--sortie", type=Path, default=SORTIE, help="chemin du SVG (le PNG est écrit à côté)")
    parser.add_argument("--sans-png", action="store_true", help="n'écrit que le SVG")
    args = parser.parse_args()
    args.sortie.parent.mkdir(parents=True, exist_ok=True)
    args.sortie.write_text(svg, encoding="utf-8")
    print(f"{args.sortie} : {len(svg)} caractères")
    if not args.sans_png:
        png = args.sortie.with_suffix(".png")
        exporter_png(args.sortie, png)
        print(f"{png} : {png.stat().st_size} octets")


if __name__ == "__main__":
    main()
