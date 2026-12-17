"""Figures 02, 14, 18 et 19 à 27, 23b (dossier figures/), dans le style des figures existantes.

Lancement (depuis la racine du projet) :
    .\\.venv\\Scripts\\python.exe scripts\\figures_complementaires.py
Option : --seulement 02 19 23b 26   (ne refait que ces numéros)

Lit uniquement : data/processed/parcels_temperatures.csv, data/processed/cross_validation.csv,
data/processed/model_comparison.csv, data/processed/variogramme_experimental.csv,
data/metadata/exploration.json, data/metadata/modeles.json, rasters/*.tif,
application/static/geostat/zone_z6.geojson.
N'écrit que figures/02, 14, 18, 19 à 27 ; la figure 01 (assembler_parcelles.py) n'est jamais touchée.
Classes des cartes 26–27 : commun.classes_legende (mêmes classes que F7).
"""
import sys
sys.dont_write_bytecode = True  # pas de __pycache__

import argparse
import json

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.colors import BoundaryNorm, LinearSegmentedColormap, ListedColormap
from matplotlib.lines import Line2D
from matplotlib.ticker import MultipleLocator
import numpy as np
from pyproj import Transformer
import rasterio
from scipy import stats

from commun import (CSV_VALIDATION, CSV_VARIOGRAMME, JSON_EXPLORATION, JSON_MODELES, RACINE,
                    ajuster_mco, charger_parcelles, classes_distance, classes_legende, lire_csv, matrice_xy,
                    modele_gamma, valeurs_methode, variogramme)

FIGURES = RACINE / 'figures'
ORIGINALES = {'01_repartition_parcelles.png'}
ZONE = RACINE / 'application' / 'static' / 'geostat' / 'zone_z6.geojson'
NOMS_MODELES = {'spherical': 'Sphérique', 'exponential': 'Exponentiel', 'gaussian': 'Gaussien', 'linear': 'Linéaire'}
SIGLES = {'ordinary': 'KO', 'universal': 'KU', 'external': 'KED'}
TITRES_METHODES = {'ordinary': 'Krigeage ordinaire', 'universal': 'Krigeage universel X–Y',
                   'external': 'Krigeage à dérive externe (X–Y + altitude)'}
COULEURS_MODELES = {'spherical': '#1f77b4', 'exponential': '#ff7f0e', 'gaussian': '#2ca02c', 'linear': '#d62728'}
ECHELLE_KM = 20                      # barre d'échelle (province d'Al Haouz ≈ 143 × 93 km)
MARGE_KM = ECHELLE_KM * .25
PIED = 'AgriParcelles Z6 · MOD11A2.061 · octobre 2026'

# Couleurs relevées dans les figures existantes
FOND_AXES, TEXTE, GRILLE, PIED_COULEUR = '#fafaf5', '#1f261e', '#e7e8e8', '#5d6457'
OLIVE, ROUILLE, ARDOISE = '#56651f', '#a4552a', '#4a5d78'
DIRECTIONS = {0: ('0° (nord–sud)', '#1f77b4'), 45: ('45° (NE–SO)', '#ff7f0e'),
              90: ('90° (est–ouest)', '#2ca02c'), 135: ('135° (SE–NO)', '#d62728')}

plt.rcParams.update({
    'font.family': 'DejaVu Sans', 'font.size': 11, 'figure.dpi': 100, 'savefig.dpi': 300,
    'figure.facecolor': 'white', 'axes.facecolor': FOND_AXES, 'axes.edgecolor': 'black',
    'axes.titlesize': 16, 'axes.titlecolor': TEXTE, 'axes.labelsize': 12, 'axes.labelcolor': TEXTE,
    'axes.spines.top': False, 'axes.spines.right': False, 'axes.grid': True, 'axes.axisbelow': True,
    'grid.color': GRILLE, 'grid.linewidth': 1.0, 'xtick.labelsize': 11, 'ytick.labelsize': 11,
    'legend.fontsize': 10.5, 'legend.framealpha': .9, 'legend.edgecolor': '#d4d4d4', 'text.color': TEXTE,
})
UTM = Transformer.from_crs('EPSG:4326', 'EPSG:32629', always_xy=True)


def retenu():
    return json.loads(JSON_MODELES.read_text(encoding='utf-8'))['selected']


def nom_retenu(court=False):
    r = retenu()
    if court:
        return f"{SIGLES[r['method']]} {NOMS_MODELES[r['name']].lower()}"
    return f"{TITRES_METHODES[r['method']].replace('Krigeage', 'krigeage')}, modèle {NOMS_MODELES[r['name']].lower()}"


def derive_retenue():
    return json.loads(JSON_EXPLORATION.read_text(encoding='utf-8'))['decision_derive']['retenue']


def nombre_fr(v, d=2):
    return f'{v:.{d}f}'.replace('.', ',').replace('-', '−')


def p_fr(p):
    return f'{p:.3f}'.replace('.', ',') if p >= 1e-3 else f'{p:.1e}'.replace('.', ',').replace('-', '−')


def enregistrer(fig, nom):
    if nom in ORIGINALES:
        raise RuntimeError(f'Refus d’écraser une figure d’origine : {nom}')
    fig.text(.5, .012, PIED, ha='center', va='bottom', fontsize=9, color=PIED_COULEUR)
    fig.tight_layout(rect=(0, .035, 1, 1))
    chemin = FIGURES / nom
    fig.savefig(chemin, facecolor='white')
    plt.close(fig)
    print('Créée :', chemin.relative_to(RACINE))


def contour_zone():
    geo = json.loads(ZONE.read_text(encoding='utf-8'))
    lon, lat = np.array(geo['features'][0]['geometry']['coordinates'][0]).T
    x, y = UTM.transform(lon, lat)
    return np.asarray(x) / 1000, np.asarray(y) / 1000


def habiller_carte(ax, xs, ys, echelle=True, nord=True):
    ax.plot(*contour_zone(), color=TEXTE, lw=1.3, zorder=3)
    ax.set_aspect('equal')
    ax.set_xlabel('Est (km) · WGS 84 / UTM 29N')
    ax.set_ylabel('Nord (km)')
    zx, zy = contour_zone()
    x0, x1 = min(xs.min(), zx.min()) - MARGE_KM, max(xs.max(), zx.max()) + MARGE_KM
    y0, y1 = min(ys.min(), zy.min()) - MARGE_KM, max(ys.max(), zy.max()) + MARGE_KM
    ax.set_xlim(x0, x1)
    ax.set_ylim(y0, y1)
    if echelle:
        bx, by = x0 + .06 * (x1 - x0), y0 + .05 * (y1 - y0)
        ax.plot([bx, bx + ECHELLE_KM], [by, by], color='#20271f', lw=4, solid_capstyle='butt', zorder=6)
        ax.text(bx + ECHELLE_KM / 2, by + .025 * (y1 - y0), f'{ECHELLE_KM} km', ha='center', va='bottom', fontsize=10, zorder=6)
    if nord:
        nx, ny = x1 - .06 * (x1 - x0), y1 - .17 * (y1 - y0)
        ax.annotate('', xy=(nx, ny + .1 * (y1 - y0)), xytext=(nx, ny),
                    arrowprops=dict(arrowstyle='-|>', color='#20271f', lw=1.6), zorder=6)
        ax.text(nx, ny - .015 * (y1 - y0), 'N', ha='center', va='top', fontsize=13, zorder=6)


# ---------------------------------------------------------------------------------------------- 19
def figure_19(p):
    z = np.sort(p['z'])
    n = len(z)
    e = json.loads(JSON_EXPLORATION.read_text(encoding='utf-8'))
    fig, ax = plt.subplots(figsize=(7.4, 4.75))
    ax.step(z, np.arange(1, n + 1) / n, where='post', color=OLIVE, lw=2, label='Fonction de répartition empirique')
    t = np.linspace(z.min() - .5, z.max() + .5, 300)
    ax.plot(t, stats.norm.cdf(t, z.mean(), z.std(ddof=1)), color=ROUILLE, lw=1.8, ls='--',
            label=f'Loi normale (μ = {nombre_fr(z.mean())} °C, σ = {nombre_fr(z.std(ddof=1))} °C)')
    for q, nom in ((e['q1'], 'Q1'), (e['median'], 'Médiane'), (e['q3'], 'Q3')):
        ax.axvline(q, color=ARDOISE, lw=.9, ls=':')
        ax.text(q, 1.02, nom, ha='center', va='bottom', fontsize=9, color=ARDOISE,
                transform=ax.get_xaxis_transform())
    ax.set_ylim(0, 1.0)
    ax.set_xlabel('LST moyenne (°C)')
    ax.set_ylabel('Fréquence cumulée F(x)')
    ax.set_title('Fonction de répartition empirique de la LST diurne', pad=18)
    ax.legend(loc='lower right')
    enregistrer(fig, '19_repartition_empirique_lst.png')


# ---------------------------------------------------------------------------------------------- 20
def figure_20(p):
    derive = derive_retenue()
    residus = valeurs_methode(p, derive)
    titre_r = 'Résidus de la tendance X–Y + altitude' if derive == 'external' else 'Résidus de la tendance X–Y'
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.9))
    for ax, valeurs, titre, unite in ((axes[0], p['z'], 'LST des 100 parcelles', 'LST (°C)'),
                                      (axes[1], residus, titre_r, 'Résidu (°C)')):
        (theo, obs), (pente, ordonnee, _) = stats.probplot(valeurs, dist='norm')
        sw = stats.shapiro(valeurs)
        ax.scatter(theo, obs, s=22, color=OLIVE, edgecolor='white', lw=.4, zorder=3, label='Parcelles')
        ax.plot(theo, pente * theo + ordonnee, color=ROUILLE, lw=1.8, label='Droite de Henry')
        verdict = 'normalité rejetée' if sw.pvalue < .05 else 'normalité non rejetée'
        ax.text(.03, .97, f'Shapiro-Wilk : W = {nombre_fr(sw.statistic, 3)}\n'
                          f'p = {p_fr(sw.pvalue)} → {verdict} (α = 5 %)',
                transform=ax.transAxes, va='top', fontsize=10,
                bbox=dict(boxstyle='round,pad=.4', fc='white', ec='#d4d4d4'))
        ax.set_title(titre)
        ax.set_xlabel('Quantiles théoriques de la loi normale')
        ax.set_ylabel(f'Quantiles observés — {unite}')
        ax.legend(loc='lower right')
    enregistrer(fig, '20_qq_plot_shapiro.png')


# ---------------------------------------------------------------------------------------------- 21
def figure_21(p):
    fig, axes = plt.subplots(1, 3, figsize=(13, 4.6), sharey=True)
    for ax, x, etiquette in ((axes[0], p['x'] / 1000, 'X — Est (km, UTM 29N)'),
                             (axes[1], p['y'] / 1000, 'Y — Nord (km, UTM 29N)'),
                             (axes[2], p['altitude'], 'Altitude (m)')):
        reg = stats.linregress(x, p['z'])
        ax.scatter(x, p['z'], s=20, color=OLIVE, edgecolor='white', lw=.4, zorder=3)
        t = np.linspace(x.min(), x.max(), 50)
        unite = '°C/km' if 'km' in etiquette else '°C/100 m'
        pente = reg.slope if 'km' in etiquette else reg.slope * 100
        ax.plot(t, reg.intercept + reg.slope * t, color=ROUILLE, lw=2,
                label=f'R² = {nombre_fr(reg.rvalue ** 2, 3)}\npente = {nombre_fr(pente, 3)} {unite}\n'
                      f'p = {p_fr(reg.pvalue)}')
        ax.set_xlabel(etiquette)
        if 'km' in etiquette:
            ax.xaxis.set_major_locator(MultipleLocator(20))
        ax.set_ylim(p['z'].min() - 1, p['z'].max() + .25 * (p['z'].max() - p['z'].min()))
        ax.legend(loc='upper right', handlelength=1.2)
    axes[0].set_ylabel('LST moyenne (°C)')
    axes[0].set_title('LST selon X', fontsize=14)
    axes[1].set_title('LST selon Y', fontsize=14)
    axes[2].set_title('LST selon l’altitude', fontsize=14)
    fig.suptitle('Relations de la LST avec la position et l’altitude (régressions simples)', fontsize=16,
                 color=TEXTE)
    enregistrer(fig, '21_lst_selon_x_y_altitude.png')


# ---------------------------------------------------------------------------------------------- 22
def figure_22(p):
    suspectes = json.loads(JSON_EXPLORATION.read_text(encoding='utf-8'))['suspected']
    masque = np.isin(p['id'], suspectes)
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.5, 5.6), gridspec_kw=dict(width_ratios=[1, 1.45]))
    ax1.boxplot(p['z'], orientation='vertical', widths=.45, patch_artist=True, showfliers=False,
                boxprops=dict(facecolor='#87915f', edgecolor=TEXTE), medianprops=dict(color=ROUILLE, lw=2),
                whiskerprops=dict(color=TEXTE), capprops=dict(color=TEXTE))
    gigue = np.random.default_rng(6).uniform(-.12, .12, len(p['z']))
    ax1.scatter(1 + gigue[~masque], p['z'][~masque], s=12, color=ARDOISE, alpha=.55, zorder=3)
    ax1.scatter(1 + gigue[masque], p['z'][masque], s=60, color=ROUILLE, edgecolor=TEXTE, zorder=4)
    if masque.sum() <= 6:
        for xg, zv, ident in zip(1 + gigue[masque], p['z'][masque], p['id'][masque]):
            ax1.annotate(f'{ident}\n{nombre_fr(zv)} °C', (xg, zv), xytext=(30, 0), textcoords='offset points',
                         va='center', fontsize=9.5,
                         bbox=dict(boxstyle='round,pad=.2', fc='white', ec='none', alpha=.85))
    ax1.set_xticks([1], ['100 parcelles'])
    ax1.set_xlim(.55, 1.95)
    ax1.set_ylabel('LST moyenne (°C)')
    ax1.set_title('Boîte à moustaches', fontsize=14)
    xs, ys = p['x'] / 1000, p['y'] / 1000
    ax2.scatter(xs[~masque], ys[~masque], s=16, color=ARDOISE, zorder=4, label='Autres parcelles')
    ax2.scatter(xs[masque], ys[masque], s=80, color=ROUILLE, edgecolor=TEXTE, zorder=5,
                label='Parcelles suspectes')
    for xv, yv, ident in zip(xs[masque], ys[masque], p['id'][masque]):
        ax2.annotate(ident[3:], (xv, yv), xytext=(5, 4), textcoords='offset points', fontsize=8, zorder=6,
                     bbox=dict(boxstyle='round,pad=.2', fc='white', ec='none', alpha=.8))
    habiller_carte(ax2, xs, ys)
    ax2.set_title('Localisation', fontsize=14)
    ax2.legend(loc='upper left', fontsize=9.5)
    fig.suptitle(f'Parcelles suspectes ({len(suspectes)}) : boîte à moustaches et localisation', fontsize=16,
                 color=TEXTE)
    enregistrer(fig, '22_parcelles_suspectes.png')


# ---------------------------------------------------------------------------------------------- 23
def variogrammes_directionnels(p, valeurs, titre, fichier, moyennes_legende=False, ymax=None):
    """Omnidirectionnel + 0/45/90/135° (±22,5°), mêmes classes et même purge des pixels partagés.
    Affiche, par direction, la semi-variance moyenne des classes d'au moins 30 paires."""
    bornes = classes_distance(p)
    omni = variogramme(valeurs, p, bornes)
    fig, ax = plt.subplots(figsize=(8.6, 5.2))
    moy_omni = np.mean([c['gamma_c2'] for c in omni if c['pairs'] >= 30])
    ax.plot([c['h_km'] for c in omni], [c['gamma_c2'] for c in omni], color='#9a9a94', lw=1.5, ls='--',
            marker='o', ms=4, zorder=2,
            label='Omnidirectionnel' + (f' · moy. {nombre_fr(moy_omni, 3)}' if moyennes_legende else ''))
    print(f'  {titre} — semi-variance moyenne des classes ≥ 30 paires (°C²) :')
    print(f'    {"omnidirectionnel":<18} {moy_omni:.4f}')
    for angle, (nom, couleur) in DIRECTIONS.items():
        dv = variogramme(valeurs, p, bornes, direction=angle, tolerance=22.5)
        h = np.array([c['h_km'] for c in dv])
        g = np.array([c['gamma_c2'] for c in dv])
        n = np.array([c['pairs'] for c in dv])
        fiable = n >= 30
        moyenne = g[fiable].mean()
        print(f'    {nom:<18} {moyenne:.4f}  ({fiable.sum()} classes, {n[fiable].sum()} paires)')
        if moyennes_legende:
            nom = f'{nom} · moy. {nombre_fr(moyenne, 3)}'
        ax.plot(h[fiable], g[fiable], color=couleur, lw=1.8, marker='o', ms=6, label=nom, zorder=3)
        ax.scatter(h[~fiable & (n > 0)], g[~fiable & (n > 0)], s=36, facecolor='white', edgecolor=couleur,
                   lw=1.5, zorder=4)
    ax.scatter([], [], s=36, facecolor='white', edgecolor=TEXTE, label='Classe < 30 paires')
    ax.set_xlim(0, bornes[-1] * 1.02)
    ax.set_ylim(0, ymax)
    ax.set_xlabel('Distance (km)')
    ax.set_ylabel('Semi-variance (°C²)')
    ax.set_title(titre)
    ax.legend(loc='upper left', ncol=2, fontsize=9.5 if not moyennes_legende else 8.5)
    ax.text(.99, .03, f'Tolérance ±22,5° · 10 classes de {nombre_fr(bornes[1], 2)} km · '
                      f'coupure {nombre_fr(bornes[-1], 2)} km\nAzimut compté depuis le nord, sens horaire',
            transform=ax.transAxes, ha='right', va='bottom', fontsize=8.5, color=PIED_COULEUR)
    enregistrer(fig, fichier)


def figure_23(p):
    variogrammes_directionnels(p, p['z'], 'Variogrammes directionnels de la LST',
                               '23_variogrammes_directionnels.png')


def figure_23b(p):
    derive = derive_retenue()
    residus = valeurs_methode(p, derive)
    titre = 'de la tendance X–Y + altitude' if derive == 'external' else 'de la tendance X–Y'
    variogrammes_directionnels(p, residus, f'Variogrammes directionnels des résidus {titre}',
                               '23b_variogrammes_directionnels_residus.png', moyennes_legende=True)


# ---------------------------------------------------------------------------------- validation croisée
def validation_retenue():
    r = retenu()
    lignes = [l for l in lire_csv(CSV_VALIDATION) if (l['Model'], l['method']) == (r['name'], r['method'])]
    cv = {k: np.array([float(l[k]) for l in lignes]) for k in ('observed', 'prediction', 'variance', 'error',
                                                                  'standardized')}
    cv['parcel_id'] = np.array([l['parcel_id'] for l in lignes])
    return r, cv


# ---------------------------------------------------------------------------------------------- 24
def figure_24(p):
    _, cv = validation_retenue()
    obs, pred = cv['observed'], cv['prediction']
    suspectes = json.loads(JSON_EXPLORATION.read_text(encoding='utf-8'))['suspected']
    masque = np.isin(cv['parcel_id'], suspectes)
    erreur = cv['error']  # convention du projet : observé − prédit
    me, rmse, mae = erreur.mean(), np.sqrt((erreur ** 2).mean()), np.abs(erreur).mean()
    r2 = np.corrcoef(obs, pred)[0, 1] ** 2
    fig, ax = plt.subplots(figsize=(6.6, 6.2))
    marge = .05 * (obs.max() - obs.min())
    lim = (min(obs.min(), pred.min()) - marge, max(obs.max(), pred.max()) + marge)
    ax.plot(lim, lim, color=TEXTE, lw=1.2, ls='--', label='Droite 1:1')
    ax.scatter(obs[~masque], pred[~masque], s=26, color=OLIVE, edgecolor='white', lw=.4, zorder=3,
               label='Parcelles')
    ax.scatter(obs[masque], pred[masque], s=60, color=ROUILLE, edgecolor=TEXTE, zorder=4,
               label='Parcelles suspectes')
    for o, pr, ident in zip(obs[masque], pred[masque], cv['parcel_id'][masque]):
        ax.annotate(ident, (o, pr), xytext=(6, -12), textcoords='offset points', fontsize=9)
    ax.set_xlim(lim)
    ax.set_ylim(lim)
    ax.set_aspect('equal')
    ax.set_xlabel('LST observée (°C)')
    ax.set_ylabel('LST prédite en validation croisée (°C)')
    ax.set_title('Validation croisée — ' + nom_retenu().replace(', ', ',\n'), fontsize=13)
    ax.text(.97, .03, f'n = {len(obs)}\nME (obs. − préd.) = {nombre_fr(me, 3)} °C\nMAE = {nombre_fr(mae, 3)} °C\n'
                      f'RMSE = {nombre_fr(rmse, 3)} °C\nR² = {nombre_fr(r2, 3)}',
            transform=ax.transAxes, ha='right', va='bottom', fontsize=10,
            bbox=dict(boxstyle='round,pad=.4', fc='white', ec='#d4d4d4'))
    ax.legend(loc='upper left')
    enregistrer(fig, '24_validation_croisee_retenu.png')


# ---------------------------------------------------------------------------------------------- 25
def figure_25(p):
    _, cv = validation_retenue()
    r = cv['standardized']
    ordre = {ident: k for k, ident in enumerate(p['id'])}
    idx = np.array([ordre[i] for i in cv['parcel_id']])
    xs, ys = p['x'][idx] / 1000, p['y'][idx] / 1000
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12, 5.6), gridspec_kw=dict(width_ratios=[1, 1.25]))
    ax1.hist(r, bins=np.arange(-3, 3.01, .5), density=True, color='#87915f', edgecolor='white',
             label='Résidus standardisés')
    t = np.linspace(-3.5, 3.5, 200)
    ax1.plot(t, stats.norm.pdf(t), color=ROUILLE, lw=2, label='Loi normale N(0 ; 1)')
    ax1.set_xlabel('Résidu standardisé (observé − prédit) / σ')
    ax1.set_ylabel('Densité')
    ax1.set_title('Distribution', fontsize=14)
    ax1.text(.03, .97, f'Moyenne = {nombre_fr(r.mean(), 3)}\nRMS = {nombre_fr(np.sqrt((r ** 2).mean()), 3)}\n'
                       f'|r| > 2 : {(np.abs(r) > 2).sum()} parcelle(s)',
             transform=ax1.transAxes, va='top', fontsize=10,
             bbox=dict(boxstyle='round,pad=.4', fc='white', ec='#d4d4d4'))
    ax1.legend(loc='upper right', fontsize=9.5)
    carte = LinearSegmentedColormap.from_list('residus', [ARDOISE, '#f4f4ee', ROUILLE])
    nuage = ax2.scatter(xs, ys, c=r, cmap=carte, vmin=-2.5, vmax=2.5, s=48, edgecolor=TEXTE, lw=.5, zorder=4)
    fort = np.abs(r) > 2
    for xv, yv, ident in zip(xs[fort], ys[fort], cv['parcel_id'][fort]):
        ax2.annotate(ident, (xv, yv), xytext=(6, 6), textcoords='offset points', fontsize=9, zorder=6)
    habiller_carte(ax2, xs, ys)
    barre = fig.colorbar(nuage, ax=ax2, shrink=.85, extend='both')
    barre.set_label('Résidu standardisé')
    ax2.set_title('Répartition spatiale', fontsize=14)
    fig.suptitle(f'Résidus standardisés du modèle retenu ({nom_retenu(court=True)})', fontsize=16,
                 color=TEXTE)
    enregistrer(fig, '25_residus_standardises_retenu.png')


# ------------------------------------------------------------------------------------------ 26 et 27
def carte_raster(p, fichier, cle_meta, titre, nom):
    with rasterio.open(RACINE / 'rasters' / fichier) as source:
        assert source.crs.to_epsg() == 32629
        image = source.read(1, masked=True)
        b = source.bounds
        pas_m = source.res[0]
    classes = classes_legende(cle_meta, float(image.min()), float(image.max()))
    meta = {'label': 'LST diurne estimée' if cle_meta == 'temperature' else 'Écart-type de krigeage'}
    bornes = [classes[0]['min']] + [c['max'] for c in classes]
    cmap = ListedColormap([c['color'] for c in classes])
    norm = BoundaryNorm(bornes, cmap.N)
    fig, ax = plt.subplots(figsize=(8.4, 7.6))
    im = ax.imshow(image, extent=(b.left / 1000, b.right / 1000, b.bottom / 1000, b.top / 1000), cmap=cmap,
                   norm=norm, interpolation='nearest', zorder=2)
    ax.scatter(p['x'] / 1000, p['y'] / 1000, s=8, color='white', edgecolor=TEXTE, lw=.5, zorder=5)
    xs = np.array([b.left, b.right]) / 1000
    ys = np.array([b.bottom, b.top]) / 1000
    habiller_carte(ax, xs, ys)
    ax.grid(False)
    graduations = bornes[::max(1, len(bornes) // 12)]
    barre = fig.colorbar(im, ax=ax, ticks=graduations, shrink=.82, pad=.03, spacing='uniform')
    barre.set_label(f'{meta["label"]} (°C)')
    barre.ax.set_yticklabels([nombre_fr(v, 2 if cle_meta == 'incertitude' else 0) for v in graduations])
    ax.set_title(titre, fontsize=15)
    poignees = [Line2D([], [], color=TEXTE, lw=1.3,
                       label='Zone Z6 (province d’Al Haouz, FAO GAUL 2025)'),
                Line2D([], [], ls='', marker='o', ms=4, mfc='white', mec=TEXTE, label='Parcelles (100)')]
    ax.legend(handles=poignees, loc='lower right', fontsize=9.5)
    ax.text(.01, .995, f'Min {nombre_fr(float(image.min()))} °C · max {nombre_fr(float(image.max()))} °C · '
                       f'pixels {pas_m / 1000:g} km · EPSG:32629', transform=ax.transAxes, ha='left', va='top',
            fontsize=8.5, color=PIED_COULEUR)
    enregistrer(fig, nom)


def figure_26(p):
    carte_raster(p, 'temperature_estimee.tif', 'temperature',
                 f'LST diurne estimée — {nom_retenu(court=True)}', '26_carte_temperature_estimee.png')


def figure_27(p):
    carte_raster(p, 'incertitude_krigeage.tif', 'incertitude',
                 f'Incertitude du krigeage (écart-type) — {nom_retenu(court=True)}',
                 '27_carte_incertitude_krigeage.png')


# ---------------------------------------------------------------------------------------------- 02
def figure_02(p):
    z = p['z']
    fig, ax = plt.subplots(figsize=(7.4, 4.75))
    ax.hist(z, bins='auto', density=True, color='#87915f', edgecolor='#f0f0e8', lw=.8)
    t = np.linspace(z.min() - .1 * (z.max() - z.min()), z.max() + .1 * (z.max() - z.min()), 300)
    ax.plot(t, stats.gaussian_kde(z)(t), color=ROUILLE, lw=2, label='Densité noyau gaussien')
    ax.set_xlabel('LST moyenne (°C)')
    ax.set_ylabel('Densité (°C⁻¹)')
    ax.set_title('Distribution de la LST diurne')
    ax.legend(loc='upper left')
    enregistrer(fig, '02_histogramme_temperature.png')


# ---------------------------------------------------------------------------------------------- 14
def figure_14(p):
    meta = json.loads(JSON_MODELES.read_text(encoding='utf-8'))
    exp = {}
    for l in lire_csv(CSV_VARIOGRAMME):
        exp.setdefault(l['method'], []).append(l)
    methodes = [m for m in ('ordinary', 'universal', 'external') if m in exp]
    fig, axes = plt.subplots(1, len(methodes), figsize=(5.6 * len(methodes), 4.6))
    for ax, methode in zip(axes, methodes):
        h = np.array([float(l['h_km']) for l in exp[methode]])
        g = np.array([float(l['gamma_c2']) for l in exp[methode]])
        ax.scatter(h, g, color=TEXTE, s=26, zorder=4, label='Expérimental')
        t = np.linspace(0, float(exp[methode][-1]['upper_km']), 300)
        for m in ('spherical', 'exponential', 'gaussian', 'linear'):
            prm = next(x for x in meta['models'] if (x['name'], x['method']) == (m, methode))
            courbe = modele_gamma(t, m, prm)
            courbe[0] = prm['nugget']                      # tracé : valeur à l'origine = pépite
            ax.plot(t, courbe, color=COULEURS_MODELES[m], lw=1.8, label=NOMS_MODELES[m])
        ax.set_xlabel('Distance (km)')
        ax.set_ylabel('Semi-variance (°C²)')
        ax.set_title(TITRES_METHODES[methode].replace(' (X–Y + altitude)', '\n(X–Y + altitude)'), fontsize=14)
        ax.legend(loc='best', fontsize=9)
    enregistrer(fig, '14_comparaison_variogrammes.png')


# ---------------------------------------------------------------------------------------------- 18
def figure_18(p):
    lignes = lire_csv(RACINE / 'data' / 'processed' / 'model_comparison.csv')   # trié par rang (règle de choix)
    noms = [f"{NOMS_MODELES[l['Model']]} · {SIGLES[l['method']]}" for l in lignes]
    pt = [float(l['RMSE']) for l in lignes]
    bl = [float(l['RMSE_blocks']) for l in lignes]
    y = np.arange(len(lignes))
    fig, ax = plt.subplots(figsize=(8, .45 * len(lignes) + 1.6))
    ax.barh(y - .17, pt, height=.32, color=OLIVE, label='Pli individuel avec purge')
    ax.barh(y + .17, bl, height=.32, color=ROUILLE, label='4 blocs avec purge')
    ax.set_yticks(y, noms)
    ax.invert_yaxis()
    ax.set_xlabel('RMSE (°C)')
    ax.set_title('Erreurs des modèles en validation')
    ax.legend(loc='lower right')
    enregistrer(fig, '18_comparaison_rmse.png')


FONCTIONS = {'02': figure_02, '14': figure_14, '18': figure_18, '19': figure_19, '20': figure_20, '21': figure_21, '22': figure_22, '23': figure_23,
             '23b': figure_23b, '24': figure_24, '25': figure_25, '26': figure_26, '27': figure_27}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--seulement', nargs='+', choices=list(FONCTIONS))
    options = parser.parse_args()
    p = charger_parcelles()
    for numero in options.seulement or FONCTIONS:
        FONCTIONS[numero](p)


if __name__ == '__main__':
    main()
