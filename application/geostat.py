"""Services F7. Les valeurs sont lues dans les GeoTIFF, les CSV et les JSON produits par les scripts."""
from contextlib import closing
import csv
from functools import lru_cache
import json
import math
from pathlib import Path
import sqlite3

from flask import Blueprint, jsonify, request, send_from_directory
import numpy as np
from pyproj import Transformer
import rasterio
import shapely
from shapely.geometry import shape

from init_db import DATABASE_PATH

geostat = Blueprint('geostat', __name__)
ROOT = Path(__file__).resolve().parents[1]
DATA, META = ROOT / 'data' / 'processed', ROOT / 'data' / 'metadata'
WEB = Path(__file__).parent / 'static' / 'geostat'
CONFIG = json.loads((ROOT / 'config.json').read_text(encoding='utf-8'))   # source unique des paramètres de zone
EPSG = f"EPSG:{CONFIG['epsg']}"
UTM = Transformer.from_crs('EPSG:4326', EPSG, always_xy=True)
X0, Y0 = UTM.transform(CONFIG['centre_lon'], CONFIG['centre_lat'])
PAS_GRILLE = float(CONFIG['pas_grille_m'])
# zone d'étude : province d'Al Haouz, FAO GAUL 2025 niveau 2 (écrit par scripts/zone_etude.py)
ZONE = shape(json.loads((ROOT / 'data' / 'zone' / 'zone_z6_utm29n.geojson').read_text(encoding='utf-8'))['features'][0]['geometry'])
shapely.prepare(ZONE)
FILES = {'temperature_c': 'temperature_estimee.tif', 'incertitude_c': 'incertitude_krigeage.tif'}
FIGURES = {'dispersion': '01_repartition_parcelles.png', 'distribution': '02_histogramme_temperature.png',
           'variogrammes': '14_comparaison_variogrammes.png', 'validation': '18_comparaison_rmse.png'}
INDICATEURS = ('ME', 'MAE', 'RMSE', 'Mean_standardized_error', 'RMS_standardized_error', 'coverage_95')
FORMULES = {
    'spherical': 'γ(h) = {c0} + {c} × [1,5 (h/{a}) − 0,5 (h/{a})³] si h ≤ {a} km, {palier} au-delà',
    'exponential': 'γ(h) = {c0} + {c} × [1 − exp(−3h/{a})]',
    'gaussian': 'γ(h) = {c0} + {c} × [1 − exp(−3(h/{a})²)]',
    'linear': 'γ(h) = {c0} + {b} × h',
}
DERIVES = {
    'ordinary': 'Z(s) = m + ε(s), moyenne m constante inconnue',
    'universal': 'Z(s) = β₀ + β₁·u + β₂·v + ε(s), u, v = (X − X₀, Y − Y₀) en dizaines de km',
    'external': 'Z(s) = β₀ + β₁·u + β₂·v + β₃·a(s) + ε(s), u, v = (X − X₀, Y − Y₀) en dizaines de km, '
                'a = (altitude − altitude moyenne des parcelles) / 100 m',
}
CORRELATION = {
    'spherical': lambda u: 1.5 * np.minimum(u, 1) - .5 * np.minimum(u, 1) ** 3,
    'exponential': lambda u: 1 - np.exp(-3 * u),
    'gaussian': lambda u: 1 - np.exp(-3 * u ** 2),
}


@lru_cache
def lire_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


@lru_cache
def lire_csv(path):
    with path.open(encoding='utf-8', newline='') as fichier:
        return list(csv.DictReader(fichier))


def nombre(texte):
    return float(texte) if texte not in ('', None) else None


@lru_cache
def modeles():
    """Les 12 variantes : paramètres de modeles.json, indicateurs de model_comparison.csv."""
    rapport, carte = lire_json(META / 'modeles.json'), lire_json(WEB / 'metadata.json')
    retenu = (rapport['selected']['name'], rapport['selected']['method'])
    lignes = {}
    for ligne in lire_csv(DATA / 'model_comparison.csv'):
        ident = f"{ligne['Model']}_{ligne['method']}"
        parametres = next(m for m in rapport['models']
                          if (m['name'], m['method']) == (ligne['Model'], ligne['method']))
        lignes[ident] = dict(
            id=ident, nom=carte['variantes'][ident]['nom'], krigeage=ligne['Kriging_method'],
            retenu=retenu == (ligne['Model'], ligne['method']), admissible=ligne['admissible'] == 'True',
            rang=int(ligne['rang']),
            point={cle: float(ligne[cle]) for cle in INDICATEURS},
            blocs={cle: float(ligne[cle + '_blocks']) for cle in INDICATEURS},
            parametres={cle: parametres[cle] for cle in
                        ('nugget', 'partial_sill', 'sill', 'range_km', 'slope', 'boundary_fit')})
    return lignes


def choisir_variante():
    """Variante demandée, ou la variante retenue. None si l'identifiant est inconnu."""
    demande = request.args.get('variante')
    if demande is None:
        return next(ident for ident, m in modeles().items() if m['retenu'])
    return demande if demande in modeles() else None


def variante_inconnue():
    return jsonify(error='Variante de krigeage inconnue.'), 404


def raster(ident, cle):
    return ROOT / 'rasters' / 'modeles' / ident / FILES[cle]


@lru_cache
def validation(ident):
    """Validation croisée au point d'une variante, par identifiant de parcelle."""
    modele, methode = ident.split('_')
    return {l['parcel_id']: dict(observe=float(l['observed']), predit=float(l['prediction']),
                                 ecart_type=math.sqrt(float(l['variance'])), residu=float(l['error']),
                                 residu_standardise=float(l['standardized']))
            for l in lire_csv(DATA / 'cross_validation.csv')
            if (l['Model'], l['method']) == (modele, methode)}


@geostat.get('/api/geostat/resume')
def resume():
    e = lire_json(META / 'exploration.json')
    valeurs = [float(l['temperature_mean_c']) for l in lire_csv(DATA / 'parcels_temperatures.csv')]
    classes = [dict(c, effectif=sum((c['min'] is None or v >= c['min']) and (c['max'] is None or v < c['max'])
                                    for v in valeurs))
               for c in lire_json(WEB / 'metadata.json')['temperature_classes']]
    return jsonify(
        n=e['n'], manquantes=e['missing'], moyenne=e['mean'], mediane=e['median'], ecart_type=e['sd'],
        minimum=e['min'], maximum=e['max'], q1=e['q1'], q3=e['q3'], asymetrie=e['skew'],
        shapiro=dict(W=e['normality']['W'], p=e['normality']['p'], p_residus=e['normality']['p_residual']),
        tendance=dict(r2=e['trend_xy']['r2'], est=e['trend_xy']['coefficients'][1],
                      nord=e['trend_xy']['coefficients'][2], p=e['trend_xy']['p_value']),
        tendance_altitude=dict(r2=e['trend_xy_altitude']['r2'], est=e['trend_xy_altitude']['coefficients'][1],
                               nord=e['trend_xy_altitude']['coefficients'][2],
                               altitude=e['trend_xy_altitude']['coefficients'][3],
                               p=e['trend_xy_altitude']['p_value'], vif=e['decision_derive']['vif_max'],
                               gain_r2=e['decision_derive']['gain_r2_altitude'],
                               p_residus=e['normality']['p_residual_xy_altitude']),
        altitude=dict(min=e['altitude_min'], max=e['altitude_max'], moyenne=e['altitude_mean']),
        suspectes=e['suspected_details'], seuils_suspectes=e['suspected_method'],
        pixels_dominants=e['dominant_pixels'], histogramme=classes)


@geostat.get('/api/geostat/variantes')
def variantes():
    s = lire_json(META / 'modeles.json')['selection']
    return jsonify(variantes=sorted(modeles().values(), key=lambda m: m['rang']),
                   regle=s['regle'], admissibles=s['admissibles'], ex_aequo=s['ex_aequo'], departage=s['departage'])


@geostat.get('/api/geostat/variogramme')
def variogramme():
    ident = choisir_variante()
    if ident is None:
        return variante_inconnue()
    m, (modele, methode) = modeles()[ident], ident.split('_')
    p = m['parametres']
    classes = [dict(h=nombre(l['h_km']), gamma=nombre(l['gamma_c2']), paires=int(l['pairs']))
               for l in lire_csv(DATA / 'variogramme_experimental.csv')
               if l['method'] == methode and l['h_km']]
    h = np.linspace(0, float(lire_json(META / 'modeles.json')['experimental']['maxlag_km']), 81)[1:]
    if modele == 'linear':
        gamma = p['nugget'] + p['slope'] * h
    else:
        gamma = p['nugget'] + p['partial_sill'] * CORRELATION[modele](h / p['range_km'])
    ecrire = lambda v: None if v is None else f'{v:.3f}'.replace('.', ',')
    formule = FORMULES[modele].format(c0=ecrire(p['nugget']), c=ecrire(p['partial_sill']), b=ecrire(p['slope']),
                                      a=ecrire(p['range_km']), palier=ecrire(p['sill']))
    return jsonify(id=ident, nom=m['nom'], krigeage=m['krigeage'], parametres=p, formule=formule,
                   derive=DERIVES[methode], distance_coupure_km=float(h[-1]),
                   experimental=classes, courbe=np.column_stack((h, gamma)).round(5).tolist())


@geostat.get('/api/geostat/parcelles')
def parcelles():
    ident = choisir_variante()
    if ident is None:
        return variante_inconnue()
    suspectes = set(lire_json(META / 'exploration.json')['suspected'])
    cv = validation(ident)
    return jsonify(variante=ident, parcelles=[dict(
        parcel_id=l['parcel_id'], lon=float(l['longitude']), lat=float(l['latitude']),
        temperature_c=float(l['temperature_mean_c']), altitude_m=float(l['altitude_m']), origine=l['origin'],
        suspecte=l['parcel_id'] in suspectes, **cv[l['parcel_id']])
        for l in lire_csv(DATA / 'parcels_temperatures.csv')])


@geostat.get('/api/geostat/grille')
def grille():
    """Les deux couches d'une variante en un seul JSON, pour la lecture au survol."""
    ident = choisir_variante()
    if ident is None:
        return variante_inconnue()
    couches = {}
    for cle in FILES:
        with rasterio.open(raster(ident, cle)) as source:
            image = source.read(1, masked=True)
            couches[cle] = [None if np.ma.is_masked(v) else round(float(v), 2) for v in image.ravel()]
            transform, forme = source.transform, image.shape
    return jsonify(variante=ident, crs='EPSG:32629', ouest=transform.c, nord=transform.f, pas_m=transform.a,
                   lignes=forme[0], colonnes=forme[1], **couches)


@geostat.get('/api/geostat/valeur')
def valeur():
    lon, lat = (request.args.get(key, type=float) for key in ('lon', 'lat'))
    if (lon is None or lat is None or not math.isfinite(lon) or not math.isfinite(lat)
            or not (-180 <= lon <= 180 and -90 <= lat <= 90)):
        return jsonify(error='Coordonnées WGS84 invalides.'), 400
    ident = choisir_variante()
    if ident is None:
        return variante_inconnue()
    values = {key: None for key in FILES}
    x, y = UTM.transform(lon, lat)
    inside = bool(shapely.contains_xy(ZONE, x, y))
    if inside:
        for key in FILES:
            path = raster(ident, key)
            if not path.is_file():
                return jsonify(error='Les rasters de l’étude sont indisponibles.'), 503
            with rasterio.open(path) as source:
                number = next(source.sample([(x, y)], masked=True))[0]
                if not np.ma.is_masked(number) and np.isfinite(number):
                    values[key] = float(number)
    parcel = None
    row_key = request.args.get('parcelle', type=int)
    if row_key is not None:
        with closing(sqlite3.connect(DATABASE_PATH)) as db:
            db.row_factory = sqlite3.Row
            record = db.execute(
                '''SELECT g.parcel_id, p.num_parcelle, g.temperature_mean_c, g.altitude_m,
                          g.quality_flag, g.origin, g.source_geometry
                   FROM geostat_observations g JOIN parcelles p ON p.id=g.parcelle_id
                   WHERE p.id=?''', (row_key,)).fetchone()
            if record:
                parcel = dict(record, **validation(ident)[record['parcel_id']])
    return jsonify(**values, variante=ident, x=x, y=y, dans_zone=inside, parcelle=parcel)


@geostat.get('/api/geostat/figure/<name>')
def figure(name):
    if name not in FIGURES:
        return jsonify(error='Figure introuvable.'), 404
    return send_from_directory(ROOT / 'figures', FIGURES[name])


@geostat.get('/api/geostat/export.xlsx')
def export_parcelles():
    """Toutes les parcelles de la base (étude + ajoutées dans l'application) en classeur Excel."""
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font
    except ImportError:
        return jsonify(error='Export Excel indisponible : le module openpyxl n’est pas installé.'), 503
    from io import BytesIO
    from flask import send_file
    from init_db import load_spatialite

    with closing(sqlite3.connect(DATABASE_PATH)) as db:
        load_spatialite(db)
        db.row_factory = sqlite3.Row
        lignes = db.execute(
            '''SELECT p.id, p.num_parcelle, g.parcel_id, g.centroid_x, g.centroid_y, g.altitude_m,
                      g.temperature_mean_c, X(ST_Centroid(p.geom)) AS lon, Y(ST_Centroid(p.geom)) AS lat
               FROM parcelles p LEFT JOIN geostat_observations g ON g.parcelle_id = p.id
               ORDER BY g.parcel_id IS NULL, g.parcel_id, p.id''').fetchall()

    def lire_raster(source, x, y):
        nombre_lu = next(source.sample([(x, y)], masked=True))[0]
        return None if np.ma.is_masked(nombre_lu) or not np.isfinite(nombre_lu) else float(nombre_lu)

    classeur = Workbook()
    feuille = classeur.active
    feuille.title = 'Parcelles'
    feuille.append(['Identifiant', 'X (m) — EPSG:32629', 'Y (m) — EPSG:32629', 'Altitude (m)',
                    'Température moyenne (°C)', 'Écart-type de krigeage (°C)', 'Source'])
    with rasterio.open(ROOT / 'rasters' / FILES['temperature_c']) as temperature, \
            rasterio.open(ROOT / 'rasters' / FILES['incertitude_c']) as incertitude:
        for l in lignes:
            if l['parcel_id'] is not None:
                feuille.append([l['parcel_id'], l['centroid_x'], l['centroid_y'], l['altitude_m'],
                                l['temperature_mean_c'], None, 'Mesurée (MODIS)'])
                continue
            x, y = UTM.transform(l['lon'], l['lat'])
            t = e = None
            if shapely.contains_xy(ZONE, x, y):
                t, e = lire_raster(temperature, x, y), lire_raster(incertitude, x, y)
            source = 'Estimée (krigeage)' if t is not None else 'Hors zone krigée'
            feuille.append([l['num_parcelle'], x, y, None, t, e, source])
    for cellule in feuille[1]:
        cellule.font = Font(bold=True)
    feuille.freeze_panes = 'A2'
    for colonne, largeur in zip('ABCDEFG', (16, 22, 22, 14, 26, 28, 22)):
        feuille.column_dimensions[colonne].width = largeur

    meta = classeur.create_sheet('Métadonnées')
    meta.append(['Élément', 'Description'])
    for ligne in (
            ('Système de référence', 'WGS 84 / UTM 29N (EPSG:32629)'),
            ('Température', 'LST diurne MODIS MOD11A2 v061 (LST_Day_1km), octobre 2026, 1 km, valeur × 0,02 − 273,15, '
                            'moyenne pondérée par les jours d’octobre et la part de chaque pixel'),
            ('Altitude', 'Copernicus DEM GLO-30 (parcelles de l’étude uniquement)'),
            ('Zone', 'Z6 : province d’Al Haouz (région Marrakech-Safi), contour FAO GAUL 2025 niveau 2, '
                     + f'{ZONE.area / 1e6:,.1f}'.replace(',', ' ').replace('.', ',') + ' km²'),
            ('Parcelles ajoutées dans l’application', 'température et écart-type lus sur la carte krigée du modèle '
                                                      'retenu : ' + modeles()[next(i for i, m in modeles().items()
                                                                                   if m['retenu'])]['nom'])):
        meta.append(ligne)
    for cellule in meta[1]:
        cellule.font = Font(bold=True)
    meta.freeze_panes = 'A2'
    meta.column_dimensions['A'].width, meta.column_dimensions['B'].width = 38, 120

    tampon = BytesIO()
    classeur.save(tampon)
    tampon.seek(0)
    return send_file(tampon, as_attachment=True, download_name='AgriParcelles_Z6_parcelles.xlsx',
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
