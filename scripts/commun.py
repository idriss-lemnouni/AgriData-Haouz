"""Outils partagés par les scripts d'analyse AgriParcelles Z6.

Conventions (paramètres de zone dans config.json) :
- coordonnées : centroïdes UTM 29N (EPSG:32629) des parcelles, colonnes centroid_x / centroid_y ;
- tendance X–Y : z = b0 + b1·u + b2·v avec u = (x − X0)/10 km, v = (y − Y0)/10 km,
  (X0, Y0) = centre de la zone Z6, province d'Al Haouz (−7,86° ; 31,31°, centroïde arrondi) en UTM 29N ;
- altitude (tendance X–Y–altitude) : (altitude − moyenne des 100 parcelles)/100 m ;
- variogramme expérimental : estimateur de Matheron, 10 classes de largeur égale entre 0 et
  0,55 × distance maximale entre parcelles ; les paires de parcelles qui partagent
  au moins un pixel MODIS sont exclues (supports non indépendants) ; classe ]bas ; haut] ;
- méthodes : « ordinary » = LST brute (krigeage ordinaire) ; « universal » = résidus de la tendance X–Y
  (krigeage universel) ; « external » = résidus de la tendance X–Y + altitude (krigeage à dérive externe,
  l'altitude étant connue partout par le MNT).
"""
import csv
from pathlib import Path
import sys

sys.dont_write_bytecode = True  # ne rien écrire (pas de __pycache__)

import numpy as np
from pyproj import Transformer

RACINE = Path(__file__).resolve().parents[1]
CSV_PARCELLES = RACINE / 'data' / 'processed' / 'parcels_temperatures.csv'
CSV_VARIOGRAMME = RACINE / 'data' / 'processed' / 'variogramme_experimental.csv'
CSV_VALIDATION = RACINE / 'data' / 'processed' / 'cross_validation.csv'
JSON_EXPLORATION = RACINE / 'data' / 'metadata' / 'exploration.json'
JSON_MODELES = RACINE / 'data' / 'metadata' / 'modeles.json'

# Paramètres de zone : source unique config.json (aussi lu par application/geostat.py)
import json
CONFIG = json.loads((RACINE / 'config.json').read_text(encoding='utf-8'))
EPSG = f"EPSG:{CONFIG['epsg']}"
CENTRE_LON, CENTRE_LAT = CONFIG['centre_lon'], CONFIG['centre_lat']
PAS_GRILLE_M = float(CONFIG['pas_grille_m'])
X0, Y0 = Transformer.from_crs('EPSG:4326', EPSG, always_xy=True).transform(CENTRE_LON, CENTRE_LAT)
ECHELLE_XY_M = float(CONFIG['echelle_tendance_m'])    # coordonnées de tendance en dizaines de km
ECHELLE_ALT_M = float(CONFIG['echelle_altitude_m'])   # altitude de tendance en centaines de mètres
NB_CLASSES = int(CONFIG['nb_classes_variogramme'])
FRACTION_PORTEE = float(CONFIG['fraction_portee'])    # distance de coupure = fraction × distance maximale
ZONE_UTM_GEOJSON = RACINE / CONFIG['zone_polygone']   # province d'Al Haouz, EPSG:32629


def zone_polygone():
    """Polygone de la zone d'étude (province d'Al Haouz) en EPSG:32629."""
    from shapely.geometry import shape
    return shape(json.loads(ZONE_UTM_GEOJSON.read_text(encoding='utf-8'))['features'][0]['geometry'])


def emprise_zone():
    """(xmin, ymin, xmax, ymax) de la zone en EPSG:32629."""
    return zone_polygone().bounds


def lire_csv(chemin):
    with open(chemin, encoding='utf-8', newline='') as fichier:
        return list(csv.DictReader(fichier))


def charger_parcelles():
    """Dictionnaire de tableaux numpy : id, x, y, z (LST °C), altitude, pixels MODIS."""
    lignes = lire_csv(CSV_PARCELLES)
    return dict(
        id=np.array([l['parcel_id'] for l in lignes]),
        x=np.array([float(l['centroid_x']) for l in lignes]),
        y=np.array([float(l['centroid_y']) for l in lignes]),
        lon=np.array([float(l['longitude']) for l in lignes]),
        lat=np.array([float(l['latitude']) for l in lignes]),
        z=np.array([float(l['temperature_mean_c']) for l in lignes]),
        altitude=np.array([float(l['altitude_m']) for l in lignes]),
        pixels=[frozenset(l['modis_pixel_ids'].split()) for l in lignes],
        pixel_dominant=np.array([l['modis_dominant_pixel'] for l in lignes]),
    )


def coordonnees_tendance(p):
    return (p['x'] - X0) / ECHELLE_XY_M, (p['y'] - Y0) / ECHELLE_XY_M


def matrice_xy(p):
    u, v = coordonnees_tendance(p)
    return np.column_stack([np.ones_like(u), u, v])


def ajuster_mco(A, z):
    """Moindres carrés ordinaires : coefficients, résidus, R², F global, p global, p des coefficients."""
    from scipy import stats
    n, k = A.shape
    coef, *_ = np.linalg.lstsq(A, z, rcond=None)
    residus = z - A @ coef
    sce, sct = residus @ residus, (z - z.mean()) @ (z - z.mean())
    r2 = 1 - sce / sct
    ddl = n - k
    F = (r2 / (k - 1)) / ((1 - r2) / ddl)
    p_F = stats.f.sf(F, k - 1, ddl)
    s2 = sce / ddl
    se = np.sqrt(np.diag(s2 * np.linalg.inv(A.T @ A)))
    p_coef = 2 * stats.t.sf(np.abs(coef / se), ddl)
    return dict(coefficients=coef, residus=residus, r2=r2, F=F, p_value=p_F, coefficient_p_values=p_coef)


def paires(p):
    """Indices des paires i<j, distances (km), angle (degrés, 0° = nord, sens horaire, modulo 180)
    et masque des paires à supports indépendants (aucun pixel MODIS commun)."""
    n = len(p['z'])
    i, j = np.triu_indices(n, 1)
    dx, dy = p['x'][j] - p['x'][i], p['y'][j] - p['y'][i]
    distance_km = np.hypot(dx, dy) / 1000
    azimut = np.degrees(np.arctan2(dx, dy)) % 180
    independantes = np.array([not (p['pixels'][a] & p['pixels'][b]) for a, b in zip(i, j)])
    return i, j, distance_km, azimut, independantes


def classes_distance(p):
    _, _, d, _, _ = paires(p)
    coupure = FRACTION_PORTEE * d.max()
    return np.linspace(0.0, coupure, NB_CLASSES + 1)


def variogramme(valeurs, p, bornes=None, direction=None, tolerance=22.5):
    """Semi-variogramme de Matheron. direction en degrés (0 = nord–sud, 90 = est–ouest),
    None = omnidirectionnel. Retourne une liste de dicts (lower_km, upper_km, pairs, h_km, gamma_c2)."""
    i, j, d, azimut, indep = paires(p)
    if bornes is None:
        bornes = classes_distance(p)
    garde = indep.copy()
    if direction is not None:
        ecart = np.abs((azimut - direction + 90) % 180 - 90)
        garde &= ecart <= tolerance
    demi_carre = (valeurs[i] - valeurs[j]) ** 2 / 2
    resultat = []
    for bas, haut in zip(bornes[:-1], bornes[1:]):
        m = garde & (d > bas) & (d <= haut)
        n = int(m.sum())
        resultat.append(dict(lower_km=bas, upper_km=haut, pairs=n,
                             h_km=float(d[m].mean()) if n else float('nan'),
                             gamma_c2=float(demi_carre[m].mean()) if n else float('nan')))
    return resultat


def comparer(lignes, tolerance_rel=1e-8):
    """Affiche un tableau recalculé / existant / écart. Retourne le nombre de différences."""
    largeur = max(len(n) for n, _, _ in lignes)
    print(f"{'Indicateur':<{largeur}}  {'Recalculé':>22}  {'Existant':>22}  {'Écart':>10}  Statut")
    print('-' * (largeur + 72))
    differences = 0
    for nom, recalc, existant in lignes:
        recalc, existant = float(recalc), float(existant)
        ecart = recalc - existant
        ok = abs(ecart) <= tolerance_rel * max(1.0, abs(existant))
        differences += not ok
        print(f"{nom:<{largeur}}  {recalc:>22.15g}  {existant:>22.15g}  {ecart:>10.2e}  "
              f"{'identique' if ok else 'DIFFÉRENT'}")
    print('-' * (largeur + 72))
    print(f'{len(lignes)} valeurs comparées, {differences} différence(s) '
          f'(tolérance relative {tolerance_rel:g}).')
    return differences


METHODES = ('ordinary', 'universal', 'external')
NOMS_METHODES = {'ordinary': 'Krigeage ordinaire', 'universal': 'Krigeage universel X–Y',
                 'external': 'Krigeage à dérive externe (X–Y + altitude)'}
MODELES = ('spherical', 'exponential', 'gaussian', 'linear')


def altitude_moyenne():
    return float(charger_parcelles()['altitude'].mean())


def matrice_derive(x, y, altitude, methode, alt_moy):
    """Fonctions de base de la dérive : 1 (ordinary) ; 1, u, v (universal) ; 1, u, v, a (external)."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    un = np.ones_like(x)
    if methode == 'ordinary':
        return un[:, None]
    u, v = (x - X0) / ECHELLE_XY_M, (y - Y0) / ECHELLE_XY_M
    if methode == 'universal':
        return np.column_stack([un, u, v])
    return np.column_stack([un, u, v, (np.asarray(altitude, float) - alt_moy) / ECHELLE_ALT_M])


def valeurs_methode(p, methode, alt_moy=None):
    """LST brute (ordinary) ou résidus MCO de la dérive de la méthode."""
    if methode == 'ordinary':
        return p['z']
    alt_moy = p['altitude'].mean() if alt_moy is None else alt_moy
    return ajuster_mco(matrice_derive(p['x'], p['y'], p['altitude'], methode, alt_moy), p['z'])['residus']


# ---------------------------------------------------------------- modèles de variogramme et ajustement
def modele_gamma(h_km, model, params):
    """γ(h) des quatre modèles (portée pratique) ; γ(0) = 0, la pépite ne s'applique que pour h > 0."""
    h = np.asarray(h_km, dtype=float)
    c0 = params['nugget']
    if model == 'linear':
        g = c0 + params['slope'] * h
    else:
        c, a = params['partial_sill'], params['range_km']
        r = h / a
        if model == 'spherical':
            r = np.minimum(r, 1.0)
            g = c0 + c * (1.5 * r - 0.5 * r ** 3)
        elif model == 'exponential':
            g = c0 + c * (1 - np.exp(-3 * r))
        else:
            g = c0 + c * (1 - np.exp(-3 * r ** 2))
    return np.where(h > 0, g, 0.0)


def ajuster_modele(model, classes, portee_max_km, depart=None):
    """Moindres carrés pondérés (poids = nombre de paires), pépite ≥ 0, portée ≤ portee_max_km.
    Plusieurs départs (ou le jeu `depart`) ; retourne les paramètres, le critère
    weighted_rmse = √(Σ N (γ̂ − γ)² / Σ N) et boundary_fit (un paramètre à sa borne)."""
    from scipy.optimize import least_squares
    classes = [c for c in classes if c['pairs'] > 0]
    h = np.array([c['h_km'] for c in classes])
    g = np.array([c['gamma_c2'] for c in classes])
    w = np.array([c['pairs'] for c in classes], float)
    if model == 'linear':
        cles, bas, haut = ('nugget', 'slope'), [0, 0], [np.inf, np.inf]
        departs = [[g[0], max((g[-1] - g[0]) / h[-1], 1e-6)]]
    else:
        cles, bas, haut = ('nugget', 'partial_sill', 'range_km'), [0, 1e-9, 1e-3], [np.inf, np.inf, portee_max_km]
        departs = [[f * g.max(), (1 - f) * g.max(), a * portee_max_km] for f in (0.05, 0.3, 0.6) for a in (0.1, 0.3, 0.7)]
    if depart is not None:
        departs = [[depart[k] for k in cles]]

    def ecarts(t):
        return np.sqrt(w) * (modele_gamma(h, model, dict(zip(cles, t))) - g)
    meilleur = None
    for x0 in departs:
        x0 = np.clip(np.array(x0, float), np.array(bas) + 1e-9, np.minimum(haut, 1e12) - 1e-9)
        r = least_squares(ecarts, x0, bounds=(bas, haut))
        if meilleur is None or r.cost < meilleur.cost:
            meilleur = r
    p = dict(zip(cles, map(float, meilleur.x)))
    wrmse = float(np.sqrt(np.sum(w * (modele_gamma(h, model, p) - g) ** 2) / w.sum()))
    if model == 'linear':
        borne = p['nugget'] < 1e-4 * max(g.max(), 1e-12) or p['slope'] < 1e-9
        return dict(name=model, nugget=p['nugget'], partial_sill=None, range_km=None, slope=p['slope'],
                    weighted_rmse=wrmse, boundary_fit=bool(borne), sill=None)
    borne = (p['nugget'] < 1e-4 * p['partial_sill'] or p['range_km'] > 0.999 * portee_max_km
             or p['range_km'] < 1.01e-3)
    return dict(name=model, nugget=p['nugget'], partial_sill=p['partial_sill'], range_km=p['range_km'], slope=None,
                weighted_rmse=wrmse, boundary_fit=bool(borne), sill=p['nugget'] + p['partial_sill'])


# ---------------------------------------------------------------- classes de légende (figures 26–27 et F7)
PAS_LEGENDE = {'temperature': 1.0, 'incertitude': 0.25}


def classes_legende(couche, vmin, vmax):
    """Classes régulières (2 °C pour la température, 0,25 °C pour l'incertitude) couvrant [vmin, vmax] ;
    couleurs : palette « inferno » (température) et dégradé ardoise de F7 (incertitude)."""
    import math
    from matplotlib import colormaps
    from matplotlib.colors import LinearSegmentedColormap, to_hex
    pas = PAS_LEGENDE[couche]
    bas, haut = math.floor(vmin / pas) * pas, math.ceil(vmax / pas) * pas
    n = max(1, int(round((haut - bas) / pas)))
    if couche == 'temperature':
        cmap, t = colormaps['inferno'], np.linspace(.08, .9, n)
    else:
        cmap, t = LinearSegmentedColormap.from_list('ardoise', ['#d3dade', '#314a63']), np.linspace(0, 1, n)
    return [dict(min=round(bas + k * pas, 2), max=round(bas + (k + 1) * pas, 2), color=to_hex(cmap(t[k])))
            for k in range(n)]
