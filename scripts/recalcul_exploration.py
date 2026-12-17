"""Analyse exploratoire : calcule data/metadata/exploration.json à partir de
data/processed/parcels_temperatures.csv.

Lancement (depuis la racine du projet) :
    .\\.venv\\Scripts\\python.exe scripts\\recalcul_exploration.py            (écrit exploration.json)
    .\\.venv\\Scripts\\python.exe scripts\\recalcul_exploration.py --verifier (compare, n'écrit rien)

Contenu : statistiques descriptives ; Shapiro-Wilk (brut, log, Box-Cox, Yeo-Johnson, résidus des tendances) ;
tendances X–Y, X–Y + altitude et X–Y + altitude + distance à la côte (R², F, p, coefficients) ;
corrélations de l'altitude avec X, Y et la côte, facteurs d'inflation de variance (VIF), changement de signe ;
décision de dérive ; observations suspectes (boîte à moustaches et comparaison aux voisines).
"""
import sys
sys.dont_write_bytecode = True  # pas de __pycache__

import json

import numpy as np
from scipy import stats
from shapely.geometry import Point, shape

from commun import (ECHELLE_ALT_M, JSON_EXPLORATION, RACINE, ajuster_mco, charger_parcelles, comparer,
                    coordonnees_tendance, paires)

COTE = RACINE / 'data' / 'zone' / 'cote_maroc_utm29n.geojson'
NB_VOISINES = 5
GAIN_R2_MIN = 0.10      # gain net de R² exigé pour ajouter l'altitude à la dérive
VIF_MAX = 5.0           # au-delà : colinéarité forte


def distance_cote_km(p):
    cote = shape(json.loads(COTE.read_text(encoding='utf-8'))['features'][0]['geometry'])
    return np.array([cote.distance(Point(x, y)) for x, y in zip(p['x'], p['y'])]) / 1000


def vif(X):
    """Facteurs d'inflation de variance des colonnes de X (sans constante)."""
    r = []
    for k in range(X.shape[1]):
        autres = np.column_stack([np.ones(len(X)), np.delete(X, k, axis=1)])
        r.append(1 / (1 - ajuster_mco(autres, X[:, k])['r2']))
    return r


def resume_mco(m):
    return dict(coefficients=list(map(float, m['coefficients'])), r2=float(m['r2']), F=float(m['F']),
                p_value=float(m['p_value']), coefficient_p_values=list(map(float, m['coefficient_p_values'])))


def suspectes(p, residus):
    """(1) boîte à moustaches de la LST (au-delà de 1,5 × IQR) ; (2) comparaison aux voisines : écart entre la
    parcelle et la moyenne de ses 5 plus proches voisines à support MODIS indépendant, calculé sur les résidus
    de la dérive retenue (pour ne pas confondre une parcelle d'altitude avec une anomalie) et jugé atypique
    au-delà des moustaches (1,5 × IQR) de la distribution de ces écarts."""
    z = p['z']
    q1, q3 = np.percentile(z, [25, 75])
    bas, haut = q1 - 1.5 * (q3 - q1), q3 + 1.5 * (q3 - q1)
    n = len(z)
    d = np.hypot(p['x'][:, None] - p['x'][None], p['y'][:, None] - p['y'][None])
    ecarts, voisines = np.empty(n), []
    for i in range(n):
        candidates = [j for j in np.argsort(d[i]) if j != i and not (p['pixels'][i] & p['pixels'][j])][:NB_VOISINES]
        voisines.append(candidates)
        ecarts[i] = residus[i] - residus[candidates].mean()
    e1, e3 = np.percentile(ecarts, [25, 75])
    eb, eh = e1 - 1.5 * (e3 - e1), e3 + 1.5 * (e3 - e1)
    liste = []
    for i in range(n):
        boite = not bas <= z[i] <= haut
        locale = not eb <= ecarts[i] <= eh
        if boite or locale:
            liste.append(dict(parcel_id=str(p['id'][i]), temperature_c=float(z[i]), altitude_m=float(p['altitude'][i]),
                              hors_moustaches=bool(boite), ecart_voisines_c=float(ecarts[i]), ecart_atypique=bool(locale),
                              distance_voisines_km=float(d[i, voisines[i]].mean() / 1000),
                              voisines=[str(p['id'][j]) for j in voisines[i]]))
    return dict(moustaches=[float(bas), float(haut)], ecarts_seuils=[float(eb), float(eh)], parcelles=liste)


def calculer():
    p = charger_parcelles()
    z = p['z']
    q1, mediane, q3 = np.percentile(z, [25, 50, 75])
    u, v = coordonnees_tendance(p)
    alt = (p['altitude'] - p['altitude'].mean()) / ECHELLE_ALT_M
    un = np.ones_like(u)
    dc = distance_cote_km(p)
    xy = ajuster_mco(np.column_stack([un, u, v]), z)
    xya = ajuster_mco(np.column_stack([un, u, v, alt]), z)
    xyac = ajuster_mco(np.column_stack([un, u, v, alt, dc / 100]), z)
    simple_alt = stats.linregress(p['altitude'] / ECHELLE_ALT_M, z)
    vifs = vif(np.column_stack([u, v, alt]))
    gain = xya['r2'] - xy['r2']
    externe = gain >= GAIN_R2_MIN and max(vifs) < VIF_MAX and xya['coefficient_p_values'][3] < 0.05
    derive = 'external' if externe else 'universal'
    residus_retenus = (xya if externe else xy)['residus']
    _, _, d_km, _, _ = paires(p)
    sp = stats.spearmanr(p['altitude'], z)
    e = {
        'n': len(z), 'missing': int(np.isnan(z).sum()),
        'mean': z.mean(), 'median': mediane, 'min': z.min(), 'max': z.max(),
        'spread': z.max() - z.min(), 'var': z.var(ddof=1), 'sd': z.std(ddof=1),
        'q1': q1, 'q3': q3, 'iqr': q3 - q1,
        'skew': stats.skew(z, bias=False), 'excess_kurtosis': stats.kurtosis(z, bias=False),
        'normality': {
            'h0': 'Distribution marginale normale sous indépendance', 'alpha': 0.05,
            'W': stats.shapiro(z).statistic, 'p': stats.shapiro(z).pvalue,
            'W_residual': stats.shapiro(xy['residus']).statistic, 'p_residual': stats.shapiro(xy['residus']).pvalue,
            'W_residual_xy_altitude': stats.shapiro(xya['residus']).statistic,
            'p_residual_xy_altitude': stats.shapiro(xya['residus']).pvalue,
            'transformations': {'log': stats.shapiro(np.log(z)).pvalue,
                                'box_cox': stats.shapiro(stats.boxcox(z)[0]).pvalue,
                                'yeo_johnson': stats.shapiro(stats.yeojohnson(z)[0]).pvalue}},
        'dominant_pixels': len(set(p['pixel_dominant'])),
        'independent_support_count': len(set().union(*p['pixels'])),
        'altitude_min': p['altitude'].min(), 'altitude_max': p['altitude'].max(),
        'altitude_mean': p['altitude'].mean(),
        'trend_xy': resume_mco(xy), 'trend_xy_altitude': resume_mco(xya), 'trend_xy_altitude_cote': resume_mco(xyac),
        'altitude_simple': dict(slope_per_100m=simple_alt.slope, intercept=simple_alt.intercept,
                                r2=simple_alt.rvalue ** 2, p_value=simple_alt.pvalue),
        'correlations': dict(altitude_x=stats.pearsonr(p['altitude'], p['x'])[0],
                             altitude_y=stats.pearsonr(p['altitude'], p['y'])[0],
                             altitude_cote=stats.pearsonr(p['altitude'], dc)[0],
                             lst_cote=stats.pearsonr(z, dc)[0]),
        'vif_xy_altitude': dict(u=vifs[0], v=vifs[1], altitude=vifs[2]),
        'changement_signe': dict(
            b_x=bool(np.sign(xy['coefficients'][1]) != np.sign(xya['coefficients'][1])),
            b_y=bool(np.sign(xy['coefficients'][2]) != np.sign(xya['coefficients'][2])),
            altitude=bool(np.sign(simple_alt.slope) != np.sign(xya['coefficients'][3]))),
        'distance_cote_km': dict(min=float(dc.min()), max=float(dc.max())),
        'decision_derive': dict(retenue=derive, gain_r2_altitude=gain, seuil_gain=GAIN_R2_MIN, vif_max=max(vifs),
                                seuil_vif=VIF_MAX, cote_retenue=False,
                                p_cote=float(xyac['coefficient_p_values'][4])),
        'spearman_altitude': [sp.statistic, sp.pvalue],
        'min_pair_m': d_km.min() * 1000, 'max_pair_m': d_km.max() * 1000,
    }
    s = suspectes(p, residus_retenus)
    e['suspected_method'] = dict(moustaches_c=s['moustaches'], ecarts_voisines_seuils_c=s['ecarts_seuils'],
                                 voisines=NB_VOISINES, residus=derive)
    e['suspected_details'] = s['parcelles']
    e['suspected'] = [x['parcel_id'] for x in s['parcelles']]
    return json.loads(json.dumps(e, default=float))


def aplatir(d, prefixe=''):
    r = {}
    for k, v in d.items():
        cle = f'{prefixe}{k}'
        if isinstance(v, dict):
            r.update(aplatir(v, cle + '.'))
        elif isinstance(v, (int, float)) and not isinstance(v, bool):
            r[cle] = v
        elif isinstance(v, list) and all(isinstance(x, (int, float)) for x in v):
            r.update({f'{cle}[{i}]': x for i, x in enumerate(v)})
    return r


def main():
    e = calculer()
    if '--verifier' in sys.argv:
        ref = aplatir(json.loads(JSON_EXPLORATION.read_text(encoding='utf-8')))
        calc = aplatir(e)
        sys.exit(1 if comparer([(k, calc[k], ref[k]) for k in calc if k in ref]) else 0)
    JSON_EXPLORATION.write_text(json.dumps(e, indent=2, ensure_ascii=False), encoding='utf-8')
    t, ta = e['trend_xy'], e['trend_xy_altitude']
    print(f"n = {e['n']}, LST {e['min']:.2f}–{e['max']:.2f} °C, moyenne {e['mean']:.2f}, écart-type {e['sd']:.2f}")
    print(f"Shapiro : brut p = {e['normality']['p']:.2e} ; résidus X–Y p = {e['normality']['p_residual']:.3f} ; "
          f"résidus X–Y+alt p = {e['normality']['p_residual_xy_altitude']:.3f} ; transfo {e['normality']['transformations']}")
    print(f"Tendance X–Y : R² {t['r2']:.3f} ; X–Y+alt : R² {ta['r2']:.3f} ; coef {np.round(ta['coefficients'], 3)}")
    print(f"Corrélations {e['correlations']} ; VIF {e['vif_xy_altitude']}")
    print(f"Changement de signe : {e['changement_signe']} ; décision : {e['decision_derive']}")
    print(f"Suspectes : {e['suspected']}")
    for s in e['suspected_details']:
        print(f"  {s['parcel_id']} {s['temperature_c']:.2f} °C alt {s['altitude_m']:.0f} m moustaches {s['hors_moustaches']} "
              f"écart voisines {s['ecart_voisines_c']:+.2f} ({s['ecart_atypique']})")
    print('écrit :', JSON_EXPLORATION.relative_to(RACINE))


if __name__ == '__main__':
    main()
