"""NDVI moyen d'une parcelle depuis les images Sentinel-2 L2A publiques (Microsoft Planetary Computer).

Même calcul que la version Earth Engine : scènes à moins de 30 % de nuages, pixels SCL 4 et 5
(végétation, sol nu), NDVI par image, moyenne temporelle par pixel puis moyenne spatiale.
Aucun compte n'est nécessaire : le jeton de lecture est public et temporaire.
"""
import logging
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import rasterio
import requests
import shapely
from pyproj import Transformer
from rasterio.errors import RasterioIOError
from rasterio.features import geometry_mask
from rasterio.windows import Window
from shapely.geometry import mapping, shape

journal = logging.getLogger(__name__)
STAC = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
JETON = "https://planetarycomputer.microsoft.com/api/sas/v1/token/sentinel-2-l2a"
NUAGES_MAX = 30
IMAGES_MAX = 400
BANDES = ("B04", "B08", "SCL")
# Une tuile COG pèse environ 470 Ko. Sur une connexion lente, un délai total de 30 s coupait le transfert
# (« got 443434 bytes, expected 476411 », 9 décembre 2026) : la requête n'est plus abandonnée que si le débit
# reste sous 1 Ko/s pendant 30 s, avec un plafond de 5 min.
GDAL = dict(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_TIMEOUT="300",
            GDAL_HTTP_LOW_SPEED_TIME="30", GDAL_HTTP_LOW_SPEED_LIMIT="1024",
            GDAL_HTTP_MAX_RETRY="3", GDAL_HTTP_RETRY_DELAY="2")
LECTEURS = 8                 # lectures simultanées (octobre 2026, Z6-0042 : 65 s à 8, 85 s à 4, même résultat)


class PeriodeTropLongue(ValueError):
    pass


def chercher_scenes(parcelle, debut, fin):
    """Scènes peu nuageuses qui touchent la parcelle, dans la dernière version de traitement."""
    demande = {"collections": ["sentinel-2-l2a"], "intersects": mapping(parcelle), "limit": 250,
               "datetime": f"{debut}T00:00:00Z/{fin}T23:59:59Z",
               "query": {"eo:cloud_cover": {"lt": NUAGES_MAX}}}
    scenes = {}
    while demande:
        reponse = avec_reprise(lambda: requests.post(STAC, json=demande, timeout=30))
        reponse.raise_for_status()
        page = reponse.json()
        for scene in page["features"]:
            p = scene["properties"]
            cle = (p["s2:mgrs_tile"], p["datetime"])
            ancienne = scenes.get(cle)
            if ancienne is None or p["s2:generation_time"] > ancienne["properties"]["s2:generation_time"]:
                scenes[cle] = scene
        if len(scenes) > IMAGES_MAX:
            raise PeriodeTropLongue("Trop d'images sur cette période. Choisissez un an au plus.")
        demande = next((lien["body"] for lien in page.get("links", []) if lien["rel"] == "next"), None)
    return list(scenes.values())


def epsg(scene):
    p = scene["properties"]
    return int(p.get("proj:epsg") or p["proj:code"].split(":")[1])


def avec_reprise(lire, essais=3):
    """Une coupure réseau brève ne doit pas perdre tout le calcul."""
    for essai in range(essais):
        try:
            return lire()
        except (RasterioIOError, requests.ConnectionError, requests.Timeout):
            if essai == essais - 1:
                raise
            time.sleep(2 ** essai)


def lire_bande(url, gauche, haut, largeur, hauteur, pas):
    """Pixels de la fenêtre, 0 hors de la tuile."""
    valeurs = np.zeros((hauteur // pas, largeur // pas), np.uint16)
    with rasterio.open(url) as image:
        col, lig = round((gauche - image.transform.c) / pas), round((image.transform.f - haut) / pas)
        c0, l0 = max(col, 0), max(lig, 0)
        c1, l1 = min(col + valeurs.shape[1], image.width), min(lig + valeurs.shape[0], image.height)
        if c1 > c0 and l1 > l0:
            valeurs[l0 - lig:l1 - lig, c0 - col:c1 - col] = image.read(1, window=Window(c0, l0, c1 - c0, l1 - l0))
    return valeurs


def ndvi_scene(scene, cadre, jeton):
    with rasterio.Env(**GDAL):
        rouge, infrarouge, classes = (
            avec_reprise(lambda: lire_bande(f"{scene['assets'][bande]['href']}?{jeton}", *cadre,
                                            20 if bande == "SCL" else 10))
            for bande in BANDES)
    classes = classes.repeat(2, axis=0).repeat(2, axis=1)
    # À partir de la version 04.00, les réflectances sont décalées de +1000.
    decalage = 1000 if float(scene["properties"]["s2:processing_baseline"]) >= 4 else 0
    r = np.maximum(rouge.astype(float) - decalage, 0)
    n = np.maximum(infrarouge.astype(float) - decalage, 0)
    utile = np.isin(classes, (4, 5)) & (r + n > 0)
    return np.where(utile, (n - r) / np.where(utile, r + n, 1), np.nan)


def ndvi_ou_rien(scene, cadre, jeton):
    """NDVI de la scène, ou None si elle reste illisible après les reprises : une scène coupée par le réseau
    est écartée de la moyenne au lieu de faire échouer tout le calcul."""
    try:
        return ndvi_scene(scene, cadre, jeton)
    except RasterioIOError:
        return None


def calculer(geojson, debut, fin):
    """Renvoie (NDVI moyen ou None, nombre d'images)."""
    parcelle = shape(geojson)
    scenes = chercher_scenes(parcelle, debut, fin)
    if not scenes:
        return None, 0
    reponse = avec_reprise(lambda: requests.get(JETON, timeout=30))
    reponse.raise_for_status()
    jeton = reponse.json()["token"]

    zone_utm = epsg(scenes[0])
    scenes = [s for s in scenes if epsg(s) == zone_utm]
    vers_utm = Transformer.from_crs(4326, zone_utm, always_xy=True).transform
    locale = shapely.transform(parcelle, vers_utm, interleaved=False)
    # Cadre calé sur la grille de 20 m, commune aux trois bandes
    x0, y0 = (int(v // 20) * 20 for v in locale.bounds[:2])
    x1, y1 = (int(-(-v // 20)) * 20 for v in locale.bounds[2:])
    cadre = (x0, y1, x1 - x0, y1 - y0)
    forme = ((y1 - y0) // 10, (x1 - x0) // 10)
    grille = rasterio.transform.from_origin(x0, y1, 10, 10)
    dehors = geometry_mask([locale], forme, grille)
    if dehors.all():
        dehors = geometry_mask([locale], forme, grille, all_touched=True)

    with ThreadPoolExecutor(LECTEURS) as lecteurs:
        lues = list(lecteurs.map(lambda s: ndvi_ou_rien(s, cadre, jeton), scenes))
    pile = [ndvi for ndvi in lues if ndvi is not None]
    if len(pile) < len(lues) / 2:        # moins de la moitié lisible : F6 répond 502, rien n'est mis en cache
        raise RasterioIOError(f"{len(lues) - len(pile)} scènes Sentinel-2 illisibles sur {len(lues)}")
    if len(pile) < len(lues):
        journal.warning("NDVI : %d scènes illisibles écartées sur %d", len(lues) - len(pile), len(lues))
    pile = np.stack(pile)
    valides = np.isfinite(pile) & ~dehors
    par_pixel = valides.sum(axis=0)
    vus = par_pixel > 0
    if not vus.any():
        return None, len(pile)
    # nb_images : scènes réellement moyennées
    return float((np.where(valides, pile, 0).sum(axis=0)[vus] / par_pixel[vus]).mean()), len(pile)
