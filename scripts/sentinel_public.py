"""Bronze NDVI au pixel (10 m) des 100 parcelles, depuis les scènes Sentinel-2 L2A publiques.

Source : Microsoft Planetary Computer, collection sentinel-2-l2a (jeton SAS public, sans compte),
la même que la fonction F6. Le cahier des charges prévoit des tâches Earth Engine annuelles
(scripts/gee_exports.py) ; ce script en est l'équivalent sans projet GEE, découpé par mois.

Pour chaque date et chaque parcelle, une seule tuile MGRS est lue (la première qui contient
entièrement la parcelle) : les pixels des zones de recouvrement ne sont pas comptés deux fois.
Deux lectures, aux valeurs identiques au bit près (B04, B08 et SCL contrôlées sur Z6-0019 le 29 septembre 2025) :
- api (par défaut) : le service de données du Planetary Computer découpe côté serveur la fenêtre de chaque
  parcelle et ne renvoie que ses pixels, environ 4 ko par parcelle et par scène ;
- cog : GDAL lit les tuiles internes COG (512 px, environ 450 ko par bande) qui recoupent les parcelles.
  C'est la lecture des 15 parcelles initiales ; sur une ligne de 5 Mbit/s, elle demandait 20 min par mois.
Les requêtes traversent les coupures du réseau (reprises pendant 30 min au plus) et les mois en échec sont
relancés en fin de passe (--passes).

Sortie : data/bronze/ndvi/s2_AAAA-MM.csv.gz, une ligne par pixel et par date :
zone, num_parcelle, culture, date, mgrs, image, x, y, ndvi
x, y = centre du pixel en mètres EPSG:32629 ; ndvi = -9999 si le pixel est masqué
(SCL différent de 4 végétation et 5 sol nu, ou réflectance nulle).
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import date, timedelta
import gzip
import json
from pathlib import Path
import threading
import time

import numpy as np
from pyproj import Transformer
import rasterio
from rasterio.features import geometry_mask
from rasterio.io import MemoryFile
from rasterio.transform import Affine
from rasterio.windows import Window
import requests
from shapely import transform
from shapely.geometry import shape

from acquerir import ROOT

STAC = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
JETON = "https://planetarycomputer.microsoft.com/api/sas/v1/token/sentinel-2-l2a"
DONNEES = "https://planetarycomputer.microsoft.com/api/data/v1/item/crop"
UTM = 32629
PATIENCE = 1800   # s de reprises d'une requête avant d'abandonner le mois (coupure du Wi-Fi)
PAUSE = 120       # s entre deux passes sur les mois en échec
GDAL = dict(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif",
            GDAL_HTTP_MULTIRANGE="YES", GDAL_HTTP_MERGE_CONSECUTIVE_RANGES="YES",
            GDAL_HTTP_TIMEOUT="60", GDAL_HTTP_MAX_RETRY="4", GDAL_HTTP_RETRY_DELAY="2",
            VSI_CACHE="TRUE", GDAL_CACHEMAX=256)


def retry(call, attempts=4):
    for attempt in range(attempts):
        try:
            return call()
        except (requests.RequestException, rasterio.errors.RasterioIOError):
            if attempt == attempts - 1:
                raise
            time.sleep(2 ** attempt * 3)


_local = threading.local()
_verrou = threading.Lock()
REPRISES = {"n": 0}


def session():
    """Une session HTTP par fil : les connexions TLS sont réutilisées d'une requête à l'autre."""
    if not hasattr(_local, "session"):
        _local.session = requests.Session()
    return _local.session


def demander(methode, url, patience=PATIENCE, **kwargs):
    """Requête HTTP qui traverse les coupures : erreurs réseau, délais dépassés, 408, 429 et 5xx sont relancés avec
    une attente croissante (5 s à 2 min) pendant `patience` secondes au plus ; les autres erreurs HTTP sont levées."""
    attente, debut = 5, time.monotonic()
    while True:
        try:
            reponse = session().request(methode, url, **kwargs)
            if reponse.status_code not in (408, 429, 500, 502, 503, 504):
                reponse.raise_for_status()
                return reponse
            erreur = requests.HTTPError(f"HTTP {reponse.status_code}", response=reponse)
        except (requests.ConnectionError, requests.Timeout) as e:
            erreur = e
        if time.monotonic() - debut + attente > patience:
            raise erreur
        with _verrou:
            REPRISES["n"] += 1
        time.sleep(attente)
        attente = min(attente * 2, 120)


class Jeton:
    """Jeton SAS public de la collection, renouvelé après une erreur de lecture (validité limitée)."""
    def __init__(self):
        self.valeur = None

    def renouveler(self):
        self.valeur = demander("get", JETON, timeout=30).json()["token"]
        return self.valeur


def read_scene_robuste(item, nums, parcels, props, jeton, essais=4):
    """Relit une scène avec des fichiers rouverts et un jeton neuf : une tuile COG qui échoue (réseau,
    jeton expiré) ne fait plus échouer tout le mois."""
    for essai in range(essais):
        try:
            return read_scene(item, nums, parcels, props, jeton.valeur)
        except (requests.RequestException, rasterio.errors.RasterioIOError):
            if essai == essais - 1:
                raise
            time.sleep(10 * 2 ** essai)
            jeton.renouveler()


def month_bounds(month):
    start = date.fromisoformat(month + "-01")
    end = (start.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    return start, end


def catalog(box, month, max_cloud):
    start, end = month_bounds(month)
    body = {"collections": ["sentinel-2-l2a"], "bbox": box, "limit": 250,
            "datetime": f"{start}T00:00:00Z/{end}T23:59:59Z",
            "query": {"eo:cloud_cover": {"lt": max_cloud}}}
    scenes = {}
    while body:
        page = demander("post", STAC, json=body, timeout=60).json()
        for item in page["features"]:
            p = item["properties"]
            key = (p["s2:mgrs_tile"], p["datetime"][:10])
            old = scenes.get(key)
            if old is None or p["s2:generation_time"] > old["properties"]["s2:generation_time"]:
                scenes[key] = item
        body = next((link["body"] for link in page.get("links", []) if link["rel"] == "next"), None)
    return scenes


def assign(scenes, parcels):
    """(date, tuile) -> parcelles : chaque parcelle est lue dans une seule tuile par date."""
    jobs = {}
    for day in sorted({d for _, d in scenes}):
        tiles = sorted(t for t, d in scenes if d == day)
        for num, geom in parcels.items():
            for tile in tiles:
                if shape(scenes[(tile, day)]["geometry"]).contains(geom):
                    jobs.setdefault((tile, day), []).append(num)
                    break
    return jobs


def fenetre(local, c, f, largeur, hauteur):
    """Fenêtre (col, row, width, height) en pixels de 10 m, calée sur la grille de 20 m commune aux bandes 10 m
    et 20 m ; None si elle sort de la scène."""
    minx, miny, maxx, maxy = local.bounds
    col = int((np.floor((minx - c) / 20)) * 2)
    row = int((np.floor((f - maxy) / 20)) * 2)
    width = int(np.ceil((maxx - c) / 20) * 2) - col
    height = int(np.ceil((f - miny) / 20) * 2) - row
    if col < 0 or row < 0 or col + width > largeur or row + height > hauteur:
        return None
    return col, row, width, height


def decalage(item):
    """Décalage radiométrique BOA_ADD_OFFSET des scènes traitées en baseline 04.00 et suivantes."""
    return 1000 if float(item["properties"]["s2:processing_baseline"]) >= 4 else 0


def lignes(item, num, props, local, gtf, r, n, q):
    """Lignes bronze d'une parcelle sur une scène : rouge et PIR (décalage retiré) et SCL, sur la grille de 10 m."""
    height, width = r.shape
    inside = geometry_mask([local], (height, width), gtf, invert=True)
    if not inside.any():
        inside = geometry_mask([local], (height, width), gtf, invert=True, all_touched=True)
    ok = np.isin(q, (4, 5)) & (r > 0) & (n > 0)
    ndvi = np.where(ok, (n - r) / np.where(ok, n + r, 1), -9999.0)
    day = item["properties"]["datetime"][:10]
    tile = item["properties"]["s2:mgrs_tile"]
    rows = []
    for i, j in zip(*np.where(inside)):
        x = gtf.c + (j + .5) * 10
        y = gtf.f - (i + .5) * 10
        value = float(ndvi[i, j])
        rows.append(("Z6", num, props[num]["culture"], day, tile, item["id"], round(x, 1), round(y, 1),
                     round(value, 5) if value > -9999 else -9999))
    return rows


def read_scene(item, nums, parcels, props, token):
    """Lecture cog : fenêtres des parcelles d'une scène lues dans les COG ; renvoie les lignes bronze."""
    offset = decalage(item)
    rows = []
    with rasterio.Env(**GDAL), \
            rasterio.open(item["assets"]["B04"]["href"] + "?" + token) as red, \
            rasterio.open(item["assets"]["B08"]["href"] + "?" + token) as nir, \
            rasterio.open(item["assets"]["SCL"]["href"] + "?" + token) as scl:
        if red.crs.to_epsg() != UTM:
            return rows
        project = Transformer.from_crs(4326, UTM, always_xy=True).transform
        for num in nums:
            local = transform(parcels[num], project, interleaved=False)
            fen = fenetre(local, red.transform.c, red.transform.f, red.width, red.height)
            if fen is None:
                continue
            col, row, width, height = fen
            win = Window(col, row, width, height)
            gtf = red.window_transform(win)
            r = retry(lambda: red.read(1, window=win)).astype(float) - offset
            n = retry(lambda: nir.read(1, window=win)).astype(float) - offset
            q = retry(lambda: scl.read(1, window=Window(col // 2, row // 2, width // 2, height // 2)))
            q = q.repeat(2, axis=0).repeat(2, axis=1)
            rows += lignes(item, num, props, local, gtf, r, n, q)
    return rows


def epsg(item):
    p = item["properties"]
    return int(p.get("proj:epsg") or str(p.get("proj:code", "0")).split(":")[-1])


def read_parcel_api(item, num, local, props):
    """Lecture api : le service de données du Planetary Computer découpe B04, B08 et SCL (au plus proche, donc
    chaque pixel de 20 m répété 2 x 2 comme en lecture cog) sur la fenêtre de la parcelle et renvoie un GeoTIFF
    de quelques kilooctets."""
    if epsg(item) != UTM:
        return []
    asset = item["assets"]["B04"]
    c, f = asset["proj:transform"][2], asset["proj:transform"][5]
    hauteur, largeur = asset["proj:shape"]
    fen = fenetre(local, c, f, largeur, hauteur)
    if fen is None:
        return []
    col, row, width, height = fen
    x0, y1 = c + col * 10, f - row * 10
    x1, y0 = x0 + width * 10, y1 - height * 10
    params = [("collection", "sentinel-2-l2a"), ("item", item["id"]), ("assets", "B04"), ("assets", "B08"),
              ("assets", "SCL"), ("coord_crs", f"epsg:{UTM}"), ("dst_crs", f"epsg:{UTM}")]
    reponse = demander("get", f"{DONNEES}/{x0:.0f},{y0:.0f},{x1:.0f},{y1:.0f}/{width}x{height}.tif",
                       params=params, timeout=120)
    with MemoryFile(reponse.content) as memoire, memoire.open() as ds:
        bandes = ds.read()
        recu = ds.transform
    gtf = Affine(10, 0, x0, 0, -10, y1)
    if bandes.shape[1:] != (height, width) or not recu.almost_equals(gtf):
        raise ValueError(f"{item['id']} {num} : grille reçue {recu} {bandes.shape}, attendue {gtf} {height}x{width}")
    offset = decalage(item)
    return lignes(item, num, props, local, gtf, bandes[0].astype(float) - offset,
                  bandes[1].astype(float) - offset, bandes[2])


def telecharger_mois(month, bronze, box, parcels, locaux, props, args):
    """Télécharge un mois et l'écrit d'un bloc (fichier temporaire puis renommage) ; False si le mois échoue."""
    target = bronze / f"s2_{month}.csv.gz"
    started, reprises = time.perf_counter(), REPRISES["n"]
    try:
        scenes = catalog(box, month, args.nuages)
        jobs = assign(scenes, parcels)
        if args.lecture == "api":
            taches = [(key, num) for key, nums in jobs.items() for num in nums]
            with ThreadPoolExecutor(args.fils) as pool:
                results = list(pool.map(lambda t: read_parcel_api(scenes[t[0]], t[1], locaux[t[1]], props), taches))
        else:
            jeton = Jeton()
            jeton.renouveler()
            with ThreadPoolExecutor(args.fils) as pool:
                results = list(pool.map(lambda job: read_scene_robuste(scenes[job[0]], job[1], parcels, props, jeton),
                                        jobs.items()))
    except (requests.RequestException, rasterio.errors.RasterioIOError, ValueError) as erreur:
        print(f"{month} ÉCHEC après relectures ({type(erreur).__name__} : {str(erreur)[:160]}) : mois à relancer",
              flush=True)
        return False
    temp = target.with_suffix(".tmp")
    with gzip.open(temp, "wt", encoding="utf-8", newline="", compresslevel=6) as out:
        writer = csv.writer(out)
        writer.writerow(("zone", "num_parcelle", "culture", "date", "mgrs", "image", "x", "y", "ndvi"))
        for rows in results:
            writer.writerows(rows)
    temp.replace(target)
    total = sum(map(len, results))
    valid = sum(1 for rows in results for r in rows if r[-1] != -9999)
    dates = len({d for _, d in jobs})
    print(f"{month} {dates} dates {len(jobs)} scènes {total} pixels ({valid} valides) "
          f"{time.perf_counter() - started:.0f} s, {REPRISES['n'] - reprises} reprises", flush=True)
    return True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mois", nargs="*", help="AAAA-MM ; sinon --campagnes")
    parser.add_argument("--campagnes", nargs="*", type=int,
                        help="Années de début de campagne (septembre à août), ex. 2025 2024")
    parser.add_argument("--nuages", type=float, default=70, help="Couverture nuageuse maximale de la scène")
    parser.add_argument("--fils", type=int, default=6)
    parser.add_argument("--lecture", choices=("api", "cog"), default="api",
                        help="api : découpe côté serveur (Planetary Computer) ; cog : tuiles COG lues par GDAL")
    parser.add_argument("--passes", type=int, default=3, help="Passes supplémentaires sur les mois en échec")
    parser.add_argument("--parcelles", default=str(ROOT / "application/static/data/parcelles_z6.geojson"),
                        help="GeoJSON WGS 84 des parcelles (propriétés num_parcelle, culture, origine)")
    parser.add_argument("--origine", help="Ne lire que les parcelles de cette origine (initiale ou satellite)")
    parser.add_argument("--sortie", default=str(ROOT / "data/bronze/ndvi"), help="Dossier des CSV mensuels")
    args = parser.parse_args()
    months = list(args.mois)
    for year in args.campagnes or []:
        months += [f"{year + (m < 9)}-{m:02d}" for m in (*range(9, 13), *range(1, 9))]
    today = date.today()
    months = [m for m in months if date.fromisoformat(m + "-01") <= today]
    features = json.loads(Path(args.parcelles).read_text(encoding="utf-8"))["features"]
    if args.origine:
        features = [f for f in features if f["properties"].get("origine") == args.origine]
    parcels = {f["properties"]["num_parcelle"]: shape(f["geometry"]) for f in features}
    props = {f["properties"]["num_parcelle"]: f["properties"] for f in features}
    bounds = np.array([g.bounds for g in parcels.values()])
    box = [bounds[:, 0].min(), bounds[:, 1].min(), bounds[:, 2].max(), bounds[:, 3].max()]
    projeter = Transformer.from_crs(4326, UTM, always_xy=True).transform
    locaux = {num: transform(geom, projeter, interleaved=False) for num, geom in parcels.items()}
    bronze = Path(args.sortie)
    bronze.mkdir(parents=True, exist_ok=True)
    restants = [m for m in months if not (bronze / f"s2_{m}.csv.gz").exists()]
    for passe in range(1 + args.passes):
        if passe:
            print(f"Passe {passe + 1} : {len(restants)} mois en échec relancés après {PAUSE} s", flush=True)
            time.sleep(PAUSE)
        restants = [m for m in restants if not telecharger_mois(m, bronze, box, parcels, locaux, props, args)]
        if not restants:
            break
    if restants:
        raise SystemExit(f"Mois en échec, à relancer (les mois écrits sont conservés) : {' '.join(restants)}")


if __name__ == "__main__":
    main()
