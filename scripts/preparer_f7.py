"""Données de F7 (application/static/geostat) à partir des rasters krigés des 12 variantes.

Lancement (depuis la racine du projet, après krigeage.py --toutes --publier et validation_refit_par_pli.py) :
    .\\.venv\\Scripts\\python.exe scripts\\preparer_f7.py
Écrit :
    application/static/geostat/variantes/<variante>_temperature.png et _incertitude.png (24 images)
    application/static/geostat/relief_z6.png   (ombrage du MNT 1 km de la grille)
    application/static/geostat/metadata.json   (emprises, grille, légendes, noms des variantes)
Les images sont reprojetées en Web Mercator (EPSG:3857, plus proche voisin) pour se superposer exactement
au fond Leaflet ; les valeurs lues au survol et au clic restent celles des GeoTIFF en EPSG:32629.
La zone (application/static/geostat/zone_z6.geojson) est écrite par zone_etude.py.
"""
import sys
sys.dont_write_bytecode = True

import json

import numpy as np
from PIL import Image
import rasterio
from rasterio.warp import Resampling, calculate_default_transform, reproject, transform_bounds

from commun import CONFIG, JSON_MODELES, METHODES, MODELES, NOMS_METHODES, RACINE, classes_legende

WEB = RACINE / 'application' / 'static' / 'geostat'
MODELES_DIR = RACINE / 'rasters' / 'modeles'
MNT = RACINE / 'data' / 'zone' / 'mnt_1km_utm29n.tif'
FICHIERS = {'temperature': 'temperature_estimee.tif', 'incertitude': 'incertitude_krigeage.tif'}
LIBELLES = {'temperature': 'LST diurne estimée', 'incertitude': 'Écart-type de krigeage'}
NOMS_VARIO = {'spherical': 'sphérique', 'exponential': 'exponentiel', 'gaussian': 'gaussien', 'linear': 'linéaire'}
SUR_ECHANTILLON = 2          # pixels Web Mercator par cellule de 1 km (bords nets)


def lire(chemin):
    with rasterio.open(chemin) as s:
        return s.read(1, masked=True).astype('float64'), s.profile


def vers_mercator(valeurs, profil):
    """Reprojection EPSG:32629 → EPSG:3857 (plus proche voisin). Renvoie (tableau masqué, bornes Leaflet)."""
    hauteur, largeur = valeurs.shape
    gauche, haut = profil['transform'].c, profil['transform'].f
    bornes = (gauche, haut - hauteur * profil['transform'].a, gauche + largeur * profil['transform'].a, haut)
    t, l, h = calculate_default_transform(profil['crs'], 'EPSG:3857', largeur, hauteur, *bornes)
    t = t * t.scale(1 / SUR_ECHANTILLON)
    l, h = l * SUR_ECHANTILLON, h * SUR_ECHANTILLON
    sortie = np.full((h, l), np.nan)
    reproject(valeurs.filled(np.nan), sortie, src_transform=profil['transform'], src_crs=profil['crs'],
              src_nodata=np.nan, dst_transform=t, dst_crs='EPSG:3857', dst_nodata=np.nan,
              resampling=Resampling.nearest)
    o, s, e, n = transform_bounds('EPSG:3857', 'EPSG:4326', t.c, t.f + h * t.e, t.c + l * t.a, t.f)
    return np.ma.masked_invalid(sortie), [[s, o], [n, e]]


def couleurs(classes):
    return np.array([[int(c['color'][i:i + 2], 16) for i in (1, 3, 5)] for c in classes], dtype=np.uint8)


def image_classes(valeurs, classes, chemin):
    bas = np.array([c['min'] for c in classes])
    rang = np.clip(np.searchsorted(bas, valeurs.filled(np.nan), side='right') - 1, 0, len(classes) - 1)
    rgba = np.zeros(valeurs.shape + (4,), np.uint8)
    rgba[..., :3] = couleurs(classes)[rang]
    rgba[..., 3] = np.where(valeurs.mask, 0, 255)
    Image.fromarray(rgba, 'RGBA').save(chemin, optimize=True)


def legende(valeurs, classes):
    v = valeurs.compressed()
    sortie = []
    for k, c in enumerate(classes):
        dernier = k == len(classes) - 1
        n = int(((v >= c['min']) & ((v <= c['max']) if dernier else (v < c['max']))).sum())
        if n:
            sortie.append(dict(c, cellules=n))
    return sortie


def relief(chemin):
    z, profil = lire(MNT)
    gy, gx = np.gradient(z.filled(np.nan), profil['transform'].a)
    pente = np.arctan(np.hypot(gx, gy) * 2)          # exagération × 2 (relief lisible à 1 km)
    aspect = np.arctan2(-gx, gy)
    az, el = np.radians(315), np.radians(45)
    ombre = np.sin(el) * np.cos(pente) + np.cos(el) * np.sin(pente) * np.cos(az - aspect)
    o, bornes = vers_mercator(np.ma.masked_invalid(ombre), profil)
    gris = np.clip(150 + 105 * o.filled(0.7), 0, 255).astype(np.uint8)
    rgba = np.dstack([gris, gris, (gris * .97).astype(np.uint8), np.where(o.mask, 0, 255).astype(np.uint8)])
    Image.fromarray(rgba, 'RGBA').save(chemin, optimize=True)
    return bornes


def main():
    rapport = json.loads(JSON_MODELES.read_text(encoding='utf-8'))
    retenue = f"{rapport['selected']['name']}_{rapport['selected']['method']}"
    variantes = [f'{m}_{k}' for k in METHODES for m in MODELES]
    donnees = {v: {c: lire(MODELES_DIR / v / f) for c, f in FICHIERS.items()} for v in variantes}
    etendue = {c: (min(float(donnees[v][c][0].min()) for v in variantes),
                   max(float(donnees[v][c][0].max()) for v in variantes)) for c in FICHIERS}
    # classes communes aux 12 variantes (1 °C pour la température, 0,25 °C pour l'écart-type)
    classes = {c: classes_legende(c, max(0.0, etendue[c][0]) if c == 'incertitude' else etendue[c][0],
                                  etendue[c][1]) for c in FICHIERS}
    (WEB / 'variantes').mkdir(parents=True, exist_ok=True)
    meta_variantes = {}
    for v in variantes:
        modele, methode = v.split('_')
        entree = dict(nom=f'{NOMS_METHODES[methode]}, {NOMS_VARIO[modele]}', retenu=v == retenue)
        for c in FICHIERS:
            valeurs, profil = donnees[v][c]
            merc, bornes = vers_mercator(valeurs, profil)
            image = f'variantes/{v}_{c}.png'
            image_classes(merc, classes[c], WEB / image)
            entree[c] = dict(file=FICHIERS[c], image=image, label=LIBELLES[c], unit='°C', bounds=bornes,
                             legend=legende(valeurs, classes[c]), min=float(valeurs.min()), max=float(valeurs.max()))
        meta_variantes[v] = entree
        print(f"{v:<24} T {entree['temperature']['min']:.2f}–{entree['temperature']['max']:.2f} °C ; "
              f"σ {entree['incertitude']['min']:.2f}–{entree['incertitude']['max']:.2f} °C")
    t = classes['temperature']
    classes_points = [dict(t[0], min=None)] + t[1:-1] + [dict(t[-1], max=None)]
    profil = donnees[retenue]['temperature'][1]
    meta = dict(
        name=meta_variantes[retenue]['nom'], zone=CONFIG['zone'], period='Octobre 2026',
        layers={c: meta_variantes[retenue][c] for c in FICHIERS},
        crs='EPSG:32629', resolution_m=float(CONFIG['pas_grille_m']),
        grille=dict(ouest=profil['transform'].c, nord=profil['transform'].f, pas_m=profil['transform'].a,
                    lignes=profil['height'], colonnes=profil['width'],
                    cellules_zone=int((~donnees[retenue]['temperature'][0].mask).sum())),
        source='NASA LP DAAC MOD11A2.061 (LST_Day_1km) ; Copernicus DEM GLO-30',
        rms_cv=rapport['validation']['RMSE'], rms_blocks=rapport['validation_block']['RMSE'],
        n=rapport['validation']['N_valid'], temperature_classes=classes_points,
        incertitude_classes=classes['incertitude'],
        relief=dict(image='relief_z6.png', bounds=relief(WEB / 'relief_z6.png')),
        variantes=meta_variantes)
    (WEB / 'metadata.json').write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding='utf-8')
    print(f"Classes : température {len(t)} × 1 °C ({t[0]['min']}–{t[-1]['max']}) ; "
          f"écart-type {len(classes['incertitude'])} × 0,25 °C")
    print(f'Retenue : {retenue} ; écrit : {WEB.relative_to(RACINE)}')


if __name__ == '__main__':
    main()
