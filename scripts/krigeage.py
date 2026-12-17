"""Krigeage ordinaire, universel (dérive linéaire X–Y) et à dérive externe (X–Y + altitude) sur la grille
de 500 m de la zone Z6 (province d’Al Haouz), avec les paramètres de data/metadata/modeles.json (jamais réajustés ici).

Lancement (depuis la racine du projet) :
    .\\.venv\\Scripts\\python.exe scripts\\krigeage.py --variante exponential_external
    .\\.venv\\Scripts\\python.exe scripts\\krigeage.py --toutes             (écrit dans scripts/sorties/)
    .\\.venv\\Scripts\\python.exe scripts\\krigeage.py --toutes --publier   (écrit dans rasters/modeles/, copie
                                                                          la variante retenue à la racine de
                                                                          rasters/ et dans ../livrables/)
Écrit temperature_estimee.tif et incertitude_krigeage.tif (float32, deflate, nodata −9999) par variante.

Conventions (identiques à scripts/commun.py) :
- distances en km ; portée a = portée pratique ; voisinage global ;
- dérive : 1 (ordinaire) ; 1, u, v (universel) ; 1, u, v, (altitude − moyenne des parcelles)/100 m (externe),
  u = (x − X0)/10 km, v = (y − Y0)/10 km ;
- grille : pas de 500 m (config.json) en EPSG:32629, calée sur les multiples du pas et couvrant l'emprise du
  polygone de la zone ; cellule gardée si son centre est dans le polygone (province d’Al Haouz) ;
- altitude de la grille (dérive externe) : Copernicus DEM GLO-30 moyenné sur chaque cellule de la grille (500 m)
  (Google Earth Engine), enregistré dans data/zone/mnt_grille_utm29n.tif ;
- le raster « incertitude » est l'écart-type de krigeage.
"""
import sys
sys.dont_write_bytecode = True  # pas de __pycache__

import argparse
import json
import math
import os
import shutil
from pathlib import Path

import numpy as np

from commun import (CONFIG, EPSG, JSON_MODELES, METHODES, MODELES, PAS_GRILLE_M, RACINE, ZONE_UTM_GEOJSON,
                    charger_parcelles, matrice_derive, modele_gamma)

SORTIES = Path(__file__).resolve().parent / 'sorties'
VARIANTES = [f'{m}_{k}' for k in METHODES for m in MODELES]
MNT_GRILLE = RACINE / 'data' / 'zone' / 'mnt_grille_utm29n.tif'
NODATA = -9999.0
LIVRABLES = RACINE.parent / 'livrables'


# ---------------------------------------------------------------- variogramme
def variogram(h_km, model, params):
    return modele_gamma(h_km, model, params)


# ---------------------------------------------------------------- krigeage
def distances_km(a, b):
    return np.hypot(a[:, None, 0] - b[None, :, 0], a[:, None, 1] - b[None, :, 1]) / 1000


def krige(points, values, targets, model, params, method, alt_points=None, alt_targets=None, alt_moy=None):
    """Krigeage en voisinage global, écrit avec le variogramme (forme « γ »).

    points (n, 2) et targets (m, 2) en mètres EPSG:32629 ; values (n,).
    Système :  [Γ  F] [λ]   [γ0]
               [Fᵀ 0] [μ] = [f0]
    F = fonctions de base de la dérive de la méthode (voir matrice_derive).
    Variance de krigeage σ² = λ·γ0 + μ·f0. Retourne (estimation, variance)."""
    n = len(points)
    F = matrice_derive(points[:, 0], points[:, 1], alt_points, method, alt_moy)
    f0 = matrice_derive(targets[:, 0], targets[:, 1], alt_targets, method, alt_moy)
    p = F.shape[1]
    A = np.zeros((n + p, n + p))
    A[:n, :n] = variogram(distances_km(points, points), model, params)
    A[:n, n:] = F
    A[n:, :n] = F.T
    estimation, variance = np.empty(len(targets)), np.empty(len(targets))
    for debut in range(0, len(targets), 20000):
        t = slice(debut, debut + 20000)
        B = np.vstack([variogram(distances_km(points, targets[t]), model, params), f0[t].T])
        solution = np.linalg.solve(A, B)          # (n + p, m) : une colonne par cible
        lam, mu = solution[:n], solution[n:]
        estimation[t] = lam.T @ values
        variance[t] = np.sum(lam * B[:n], axis=0) + np.sum(mu * f0[t].T, axis=0)
    return estimation, variance


# ---------------------------------------------------------------- paramètres
def parametres(variante):
    """Paramètres enregistrés dans modeles.json (aucun réajustement)."""
    modele, methode = variante.split('_')
    meta = json.loads(JSON_MODELES.read_text(encoding='utf-8'))
    p = next(m for m in meta['models'] if (m['name'], m['method']) == (modele, methode))
    return modele, methode, p


def donnees():
    p = charger_parcelles()
    return np.column_stack([p['x'], p['y']]), p['z'], p


# ---------------------------------------------------------------- grille
def zone():
    from shapely.geometry import shape
    return shape(json.loads(ZONE_UTM_GEOJSON.read_text(encoding='utf-8'))['features'][0]['geometry'])


def profil_grille():
    from rasterio.transform import from_origin
    x0, y0, x1, y1 = zone().bounds
    pas = PAS_GRILLE_M
    gauche, bas = math.floor(x0 / pas) * pas, math.floor(y0 / pas) * pas
    droite, haut = math.ceil(x1 / pas) * pas, math.ceil(y1 / pas) * pas
    largeur, hauteur = int(round((droite - gauche) / pas)), int(round((haut - bas) / pas))
    return dict(driver='GTiff', width=largeur, height=hauteur, count=1, dtype='float32', crs=EPSG,
                transform=from_origin(gauche, haut, pas, pas), nodata=NODATA, compress='deflate')


def centres(profil):
    t = profil['transform']
    colonnes, lignes = np.meshgrid(np.arange(profil['width']), np.arange(profil['height']))
    return t.c + (colonnes + .5) * t.a, t.f + (lignes + .5) * t.e


def masque_zone(profil):
    import shapely
    xs, ys = centres(profil)
    return shapely.contains_xy(zone(), xs, ys)


def mnt_grille(profil):
    """Altitude moyenne GLO-30 de chaque cellule (téléchargée une fois depuis GEE, puis lue du cache)."""
    import rasterio
    if not MNT_GRILLE.is_file():
        import ee
        ee.Initialize(project=os.environ['GEE_PROJECT'])
        t = profil['transform']
        mnt = ee.ImageCollection('COPERNICUS/DEM/GLO30').select('DEM').mosaic()
        mnt = (mnt.setDefaultProjection(ee.Projection('EPSG:4326').atScale(30))
               .reduceResolution(ee.Reducer.mean(), maxPixels=4096))
        tableau = np.full((profil['height'], profil['width']), np.nan, dtype='float32')
        for l0 in range(0, profil['height'], 64):          # requêtes de 64 × 64 cellules (limite GEE)
            for c0 in range(0, profil['width'], 64):
                nl, nc = min(64, profil['height'] - l0), min(64, profil['width'] - c0)
                requete = dict(expression=mnt, fileFormat='NUMPY_NDARRAY',
                               grid=dict(dimensions=dict(width=nc, height=nl),
                                         affineTransform=dict(scaleX=t.a, shearX=0, translateX=t.c + c0 * t.a,
                                                              shearY=0, scaleY=t.e, translateY=t.f + l0 * t.e),
                                         crsCode=EPSG))
                tableau[l0:l0 + nl, c0:c0 + nc] = np.asarray(ee.data.computePixels(requete)['DEM'], 'float32')
        with rasterio.open(MNT_GRILLE, 'w', **dict(profil, nodata=NODATA)) as f:
            f.write(tableau, 1)
            f.update_tags(source='COPERNICUS/DEM/GLO30 (Google Earth Engine), moyenne par cellule de 1 km')
    with rasterio.open(MNT_GRILLE) as f:
        return f.read(1).astype(float)


def kriger_grille(variante):
    """Retourne (estimation, écart-type, profil rasterio) ; hors zone = nodata."""
    profil = profil_grille()
    xs, ys = centres(profil)
    dedans = masque_zone(profil)
    points, valeurs, p = donnees()
    modele, methode, params = parametres(variante)
    alt_cibles = mnt_grille(profil)[dedans] if methode == 'external' else None
    cibles = np.column_stack([xs[dedans], ys[dedans]])
    est, var = krige(points, valeurs, cibles, modele, params, methode, p['altitude'], alt_cibles,
                     p['altitude'].mean())
    estimation = np.full(dedans.shape, NODATA)
    ecart_type = np.full(dedans.shape, NODATA)
    estimation[dedans], ecart_type[dedans] = est, np.sqrt(np.maximum(var, 0))
    return estimation, ecart_type, profil


def ecrire_grille(variante, dossier):
    import rasterio
    estimation, ecart_type, profil = kriger_grille(variante)
    dossier.mkdir(parents=True, exist_ok=True)
    modele, methode = variante.split('_')
    tags = dict(variante=variante, modele=modele, methode=methode, unite='degC',
                source='MODIS MOD11A2.061 LST_Day_1km, moyenne d’octobre 2026 ; krigeage AgriParcelles Z6')
    for nom, tableau in (('temperature_estimee.tif', estimation), ('incertitude_krigeage.tif', ecart_type)):
        with rasterio.open(dossier / nom, 'w', **profil) as sortie:
            sortie.write(tableau.astype('float32'), 1)
            sortie.update_tags(**tags)
    v = estimation[estimation != NODATA]
    s = ecart_type[ecart_type != NODATA]
    print(f'{variante:<24} {v.size} cellules ; estimation {v.min():.2f}–{v.max():.2f} °C ; '
          f'écart-type {s.min():.2f}–{s.max():.2f} °C → {dossier.relative_to(RACINE.parent)}')


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    groupe = parser.add_mutually_exclusive_group(required=True)
    groupe.add_argument('--variante', choices=VARIANTES)
    groupe.add_argument('--toutes', action='store_true', help=f'les {len(VARIANTES)} variantes')
    parser.add_argument('--publier', action='store_true', help='écrire dans rasters/modeles et copier la retenue')
    options = parser.parse_args()
    racine = RACINE / 'rasters' / 'modeles' if options.publier else SORTIES
    for variante in (VARIANTES if options.toutes else [options.variante]):
        ecrire_grille(variante, racine / variante)
    if options.publier:
        meta = json.loads(JSON_MODELES.read_text(encoding='utf-8'))
        retenue = f"{meta['selected']['name']}_{meta['selected']['method']}"
        for nom in ('temperature_estimee.tif', 'incertitude_krigeage.tif'):
            shutil.copyfile(racine / retenue / nom, RACINE / 'rasters' / nom)
            shutil.copyfile(racine / retenue / nom, LIVRABLES / f'5_Raster_{nom}')
        print(f'variante retenue {retenue} copiée dans rasters/ et livrables/')


if __name__ == '__main__':
    main()
