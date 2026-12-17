"""Vignettes Sentinel-2 en couleurs naturelles de quelques parcelles, pour la diapositive des données.

Une grande vignette de 3,6 km montre les 15 parcelles relevées sur le terrain, qui tiennent dans un carré de 3 km ;
huit vignettes de 1,2 km montrent des parcelles numérisées sur Sentinel-2, aux octiles d'altitude, de la plus basse
à la plus haute. Pour chaque carré, le script cherche dans le catalogue STAC du Planetary Computer les scènes L2A du
mois demandé qui couvrent son centre, de la moins nuageuse à la plus nuageuse, et fait découper par le service de
données B04, B03, B02 et SCL. Il garde la première scène sans nuage ni vide sur le carré (classes SCL 0, 3, 8, 9 et
10), sinon la meilleure des cinq premières.

Les pixels de 10 m restent visibles (agrandis sans lissage) ; les contours des parcelles sont tracés par-dessus,
et une échelle de 500 m sur la grande vignette. Un seul étirement linéaire, commun aux trois bandes et à toutes les vignettes, garde des
couleurs naturelles et comparables. La provenance (scène, date, nuages) est écrite dans
data/gold/vignettes_sentinel2.json.

    python scripts/vignettes_parcelles.py --mois 2026-04
"""
import argparse
import json
import math

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from pyproj import Transformer
from rasterio.io import MemoryFile
from rasterio.transform import Affine
from shapely import transform, unary_union
from shapely.geometry import Point, shape

from acquerir import ROOT
from sentinel_public import DONNEES, STAC, UTM, decalage, demander, epsg, month_bounds

PARCELLES = ROOT / "application/static/data/parcelles_z6.geojson"
FIGURES = ROOT / "Livrables/figures"
GOLD = ROOT / "data/gold/vignettes_sentinel2.json"
COTE, COTE_TERRAIN = 1200, 3600       # m, côté du carré : parcelle numérisée, ensemble des parcelles de terrain
AGRANDI = {COTE: 4, COTE_TERRAIN: 2}   # chaque pixel de 10 m devient un carré de 4 x 4 (ou 2 x 2) pixels d'image
NUMERISEES = 8
EXCLUS_SCL = (0, 3, 8, 9, 10)        # vide, ombre de nuage, nuages moyens et denses, cirrus
ESSAIS = 5
CONTOUR, HALO = (245, 196, 81), (29, 42, 46)
POLICE = "C:/Windows/Fonts/arialbd.ttf"


def choisir(parcelles):
    """Les parcelles de terrain, et NUMERISEES parcelles numérisées aux octiles d'altitude (la plus basse et la plus
    haute comprises), triées par altitude."""
    terrain = sorted((f for f in parcelles if f["properties"].get("origine") == "initiale"),
                     key=lambda f: f["properties"]["num_parcelle"])
    numerisees = sorted((f for f in parcelles if f["properties"].get("origine") == "satellite"),
                        key=lambda f: (f["properties"]["altitude_m"], f["properties"]["num_parcelle"]))
    rangs = sorted({round(i * (len(numerisees) - 1) / (NUMERISEES - 1)) for i in range(NUMERISEES)})
    return terrain, [numerisees[r] for r in rangs]


def scenes(lon, lat, mois):
    debut, fin = month_bounds(mois)
    corps = {"collections": ["sentinel-2-l2a"], "intersects": {"type": "Point", "coordinates": [lon, lat]},
             "datetime": f"{debut}T00:00:00Z/{fin}T23:59:59Z", "limit": 100}
    items = [i for i in demander("post", STAC, json=corps, timeout=60).json()["features"] if epsg(i) == UTM]
    return sorted(items, key=lambda i: (i["properties"]["eo:cloud_cover"], i["properties"]["datetime"]))


def decouper(item, centre, cote):
    """B04, B03, B02 et SCL sur le carré de cote m centré en centre, aligné sur la grille de 10 m de la scène."""
    t = item["assets"]["B04"]["proj:transform"]
    c, f = t[2], t[5]
    x0 = c + math.floor((centre.x - cote / 2 - c) / 10) * 10
    y1 = f - math.floor((f - centre.y - cote / 2) / 10) * 10
    n = cote // 10
    x1, y0 = x0 + cote, y1 - cote
    params = [("collection", "sentinel-2-l2a"), ("item", item["id"]), ("assets", "B04"), ("assets", "B03"),
              ("assets", "B02"), ("assets", "SCL"), ("coord_crs", f"epsg:{UTM}"), ("dst_crs", f"epsg:{UTM}")]
    reponse = demander("get", f"{DONNEES}/{x0:.0f},{y0:.0f},{x1:.0f},{y1:.0f}/{n}x{n}.tif", params=params,
                       timeout=120)
    with MemoryFile(reponse.content) as memoire, memoire.open() as ds:
        bandes = ds.read()
        recu = ds.transform
    if bandes.shape[1:] != (n, n) or not recu.almost_equals(Affine(10, 0, x0, 0, -10, y1)):
        raise ValueError(f"{item['id']} : grille reçue {recu} {bandes.shape}, attendue {n}x{n} en ({x0}, {y1})")
    reflectance = (bandes[:3].astype(float) - decalage(item)) / 10000
    exclus = np.isin(bandes[3], EXCLUS_SCL)
    return reflectance, exclus, (x0, y0, x1, y1)


def meilleure_scene(geometries, mois, versus, cote):
    """geometries : polygones en WGS 84 ; le carré est centré sur le centre de leur emprise."""
    lon, lat = unary_union(geometries).envelope.centroid.coords[0]
    centre = transform(Point(lon, lat), versus)
    meilleure = None
    for item in scenes(lon, lat, mois)[:ESSAIS]:
        reflectance, exclus, emprise = decouper(item, centre, cote)
        part = float(exclus.mean())
        if meilleure is None or part < meilleure[1]:
            meilleure = (item, part, reflectance, emprise)
        if part == 0:
            break
    if meilleure is None:
        raise SystemExit(f"aucune scène en {mois} autour de ({lon:.4f}, {lat:.4f})")
    return meilleure


def vignette(rgb8, geometries, emprise, agrandi, trait, barre):
    """Pixels de 10 m agrandis sans lissage, contours des parcelles et, si barre, échelle de 500 m, tracés en
    sur-échantillonné. Les petites vignettes n'ont pas de barre : à leur taille sur la diapositive, son libellé
    serait illisible, et la légende donne le côté du carré."""
    x0, _, _, y1 = emprise
    taille = rgb8.shape[0] * agrandi
    image = Image.fromarray(rgb8).resize((taille, taille), Image.NEAREST).convert("RGBA")
    sur = 2
    calque = Image.new("RGBA", (taille * sur, taille * sur), (0, 0, 0, 0))
    dessin = ImageDraw.Draw(calque)
    echelle = agrandi * sur / 10              # pixels de calque par mètre
    for geometrie in geometries:
        anneaux = [geometrie.exterior] if geometrie.geom_type == "Polygon" else [g.exterior for g in geometrie.geoms]
        for anneau in anneaux:
            points = [((x - x0) * echelle, (y1 - y) * echelle) for x, y in anneau.coords]
            dessin.line(points, fill=HALO + (230,), width=(trait + 4) * sur, joint="curve")
            dessin.line(points, fill=CONTOUR + (255,), width=trait * sur, joint="curve")
    marge, long = 14 * sur, 500 * echelle
    yb = taille * sur - marge
    if not barre:
        return Image.alpha_composite(image, calque.resize((taille, taille), Image.LANCZOS)).convert("RGB")
    dessin.rectangle((marge - 2 * sur, yb - 5 * sur, marge + long + 2 * sur, yb + 2 * sur), fill=HALO + (200,))
    dessin.rectangle((marge, yb - 3 * sur, marge + long, yb), fill=(255, 255, 255, 255))
    police = ImageFont.truetype(POLICE, 15 * sur)
    dessin.text((marge, yb - 9 * sur), "500 m", font=police, fill=(255, 255, 255, 255), anchor="ls",
                stroke_width=3 * sur, stroke_fill=HALO + (230,))
    calque = calque.resize((taille, taille), Image.LANCZOS)
    return Image.alpha_composite(image, calque).convert("RGB")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--mois", default="2026-04", help="mois des scènes, AAAA-MM (défaut : avril 2026)")
    args = parser.parse_args()
    parcelles = json.loads(PARCELLES.read_text(encoding="utf-8"))["features"]
    projeter = Transformer.from_crs(4326, UTM, always_xy=True).transform
    versus = lambda xy: np.column_stack(projeter(*xy.T))
    terrain, numerisees = choisir(parcelles)
    carres = [("terrain", terrain, COTE_TERRAIN)] + [(f["properties"]["num_parcelle"], [f], COTE) for f in numerisees]
    retenus = []
    for nom, groupe, cote in carres:
        item, part, reflectance, emprise = meilleure_scene([shape(f["geometry"]) for f in groupe], args.mois, versus,
                                                           cote)
        retenus.append((nom, groupe, cote, item, part, reflectance, emprise))
        print(f"{nom} {item['properties']['datetime'][:10]} {item['properties']['s2:mgrs_tile']} : "
              f"{100 * part:.1f} % du carré exclu")
    # Un étirement pour toutes : percentiles 1 et 99,5 des trois bandes réunies, sur l'ensemble des vignettes, puis
    # gamma 0,85 ; la même borne pour les trois bandes garde le rapport rouge, vert, bleu, donc la couleur du sol.
    tout = np.concatenate([r[5].ravel() for r in retenus])
    bas, haut = (float(np.percentile(tout, q)) for q in (1, 99.5))
    FIGURES.mkdir(parents=True, exist_ok=True)
    sortie = {}
    for nom, groupe, cote, item, part, reflectance, emprise in retenus:
        rgb = np.clip((reflectance - bas) / (haut - bas), 0, 1) ** 0.85
        rgb8 = (255 * rgb).round().astype(np.uint8).transpose(1, 2, 0)
        geometries = [transform(shape(f["geometry"]), versus) for f in groupe]
        fichier = f"s2_{nom}.png"
        vignette(rgb8, geometries, emprise, AGRANDI[cote], 3 if cote == COTE else 2,
                 barre=cote == COTE_TERRAIN).save(FIGURES / fichier, optimize=True)
        commun = {"item": item["id"], "date": item["properties"]["datetime"][:10],
                  "mgrs": item["properties"]["s2:mgrs_tile"], "nuages_scene_pct": item["properties"]["eo:cloud_cover"],
                  "exclus_carre_pct": round(100 * part, 2), "emprise_utm": [round(v) for v in emprise],
                  "cote_m": cote, "fichier": f"Livrables/figures/{fichier}"}
        if nom == "terrain":
            x0, y0, x1, y1 = unary_union(geometries).bounds
            sortie["terrain"] = {"parcelles": [f["properties"]["num_parcelle"] for f in groupe],
                                 "cultures": sorted({f["properties"]["culture"] for f in groupe}),
                                 "emprise_parcelles_m": [round(x1 - x0), round(y1 - y0)], **commun}
        else:
            p = groupe[0]["properties"]
            sortie.setdefault("numerisees", []).append(
                {"num_parcelle": p["num_parcelle"], "superficie_ha": round(p["superficie_ha"], 2),
                 "altitude_m": p["altitude_m"], **commun})
    alt = sorted(f["properties"]["altitude_m"] for f in parcelles if f["properties"].get("origine") == "satellite")
    GOLD.write_text(json.dumps({"mois": args.mois, "source": "Sentinel-2 L2A, ESA Copernicus, via Microsoft "
                                "Planetary Computer (couleurs naturelles B04, B03, B02)",
                                "etirement": {"bas": round(bas, 4), "haut": round(haut, 4), "gamma": 0.85},
                                "numerisees_total": len(alt), "altitude_numerisees_m": [alt[0], alt[-1]],
                                **sortie}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(retenus)} vignettes -> {FIGURES} ; provenance -> {GOLD}")


if __name__ == "__main__":
    main()
