"""Validation des 12 variantes (4 variogrammes × krigeage ordinaire, universel X–Y, à dérive externe
X–Y + altitude) et choix du modèle.

Protocole (identique pour toutes les variantes) :
- leave-one-out avec purge des parcelles partageant un pixel MODIS avec la parcelle prédite ;
- 4 quadrants autour du point médian des parcelles, même purge ;
- dans chaque pli / bloc : variogramme expérimental des parcelles d'apprentissage (mêmes classes),
  réajustement MCP (poids = N, pépite ≥ 0), puis krigeage (refit_par_pli.py).
Références : « moyenne seule » et « tendance seule » (MCO X–Y, et X–Y + altitude), mêmes plis.
Sensibilités du modèle retenu : sans purge ; sans les parcelles signalées (exploration.json → suspected),
modèle réajusté, comparé au modèle complet sur les mêmes cibles.
Règle de choix (pas de score composite) : parmi les variantes admissibles, dont le RMSSE est compris entre
0,7 et 1,3 au point ET en blocs, on retient la plus petite RMSE en blocs ; si d'autres admissibles sont à
moins de 0,02 °C de celle-ci, on départage par la RMSE au point. Contrôle de cohérence avec l'exploration
(méthode = dérive retenue dans exploration.json).

Lancement :  .\\.venv\\Scripts\\python.exe scripts\\validation_refit_par_pli.py
Écrit data/processed/model_comparison.csv, data/processed/cross_validation.csv et les blocs selected,
expression, validation, validation_block, sensitivities, min_training_points, block_counts, baseline,
selection de data/metadata/modeles.json.
"""
import sys
sys.dont_write_bytecode = True  # pas de __pycache__

import csv
import json

import numpy as np

from commun import (CSV_VALIDATION, JSON_EXPLORATION, JSON_MODELES, NOMS_METHODES, RACINE, ajuster_mco,
                    ajuster_modele, classes_distance, matrice_derive, paires, valeurs_methode, variogramme)
from krigeage import VARIANTES, donnees
from refit_par_pli import sous_ensemble
from verifier_krigeage import indicateurs, quadrants, validation_blocs, validation_croisee, voisins_pixel

CSV_COMPARAISON = RACINE / 'data' / 'processed' / 'model_comparison.csv'
RMSSE_ADMIS = (0.7, 1.3)
ECART_DEPARTAGE_C = 0.02
CLES = ('N_valid', 'ME', 'MAE', 'RMSE', 'Mean_standardized_error', 'RMS_standardized_error', 'coverage_95')
EXPRESSIONS = {'spherical': 'h > 0 : c₀ + c·[1,5 h/a − 0,5 (h/a)³] si h ≤ a, c₀ + c sinon.',
               'exponential': 'h > 0 : c₀ + c·[1 − exp(−3h/a)].',
               'gaussian': 'h > 0 : c₀ + c·[1 − exp(−3h²/a²)].',
               'linear': 'h > 0 : c₀ + b·h.'}


def flottants(d):
    return {k: (int(v) if k == 'N_valid' else float(v)) for k, v in d.items()}


def reference(p, partage, bloc, methode):
    """Moyenne seule (methode = ordinary) ou tendance MCO seule, LOO purgé et blocs."""
    z = p['z']
    a_moy = p['altitude'].mean()

    def prevoir(garde, cibles):
        F = matrice_derive(p['x'][garde], p['y'][garde], p['altitude'][garde], methode, a_moy)
        b = ajuster_mco(F, z[garde])['coefficients']
        return matrice_derive(p['x'][cibles], p['y'][cibles], p['altitude'][cibles], methode, a_moy) @ b
    pt = np.empty(len(z))
    for i in range(len(z)):
        garde = ~partage[i]
        garde[i] = False
        pt[i] = prevoir(garde, [i])[0]
    pb = np.empty(len(z))
    for b in range(4):
        test = bloc == b
        garde = ~test & ~partage[test].any(axis=0)
        pb[test] = prevoir(garde, np.flatnonzero(test))
    rmse = lambda e: float(np.sqrt(np.mean(e ** 2)))  # noqa: E731
    return dict(point=rmse(z - pt), blocks=rmse(z - pb))


def main():
    points, z, p = donnees()
    ids = list(p['id'])
    partage = voisins_pixel(p)
    bloc = quadrants(points)
    meta = json.loads(JSON_MODELES.read_text(encoding='utf-8'))
    explo = json.loads(JSON_EXPLORATION.read_text(encoding='utf-8'))
    derive_retenue = explo['decision_derive']['retenue']
    params = {f"{m['name']}_{m['method']}": m for m in meta['models']}

    comparaison, cv, resultats = [], [], {}
    for variante in VARIANTES:
        modele, methode = variante.split('_')
        pred, var, n_train = validation_croisee(variante, p, partage)
        pb, vb = validation_blocs(variante, p, partage, bloc)
        r, rb = flottants(indicateurs(z, pred, var)), flottants(indicateurs(z, pb, vb))
        resultats[variante] = dict(point=r, blocks=rb, pred=pred, var=var, n_train=n_train)
        m = params[variante]
        admissible = all(RMSSE_ADMIS[0] <= x['RMS_standardized_error'] <= RMSSE_ADMIS[1] for x in (r, rb))
        ligne = dict(Model=modele, Kriging_method=NOMS_METHODES[methode], method=methode)
        ligne.update({k: r[k] for k in CLES})
        ligne.update({f'{k}_blocks': rb[k] for k in CLES})
        ligne.update(Nugget=m['nugget'], Partial_sill=m['partial_sill'], Range=m['range_km'], Anisotropy='Isotrope',
                     Sill=m['sill'], Slope=m['slope'], WLS_RMSE=m['weighted_rmse'], Boundary_fit=m['boundary_fit'],
                     admissible=admissible)
        comparaison.append(ligne)
        for i in range(len(z)):
            e = z[i] - pred[i]
            cv.append(dict(i=i, fold=i + 1, n_train=int(n_train[i]), observed=z[i], prediction=pred[i],
                           variance=var[i], error=e, standardized=e / np.sqrt(var[i]), Model=modele,
                           method=methode, parcel_id=ids[i]))
        print(f"  {variante:<24} RMSE {r['RMSE']:.3f}  blocs {rb['RMSE']:.3f}  RMSSE {r['RMS_standardized_error']:.3f}"
              f"  RMSSE blocs {rb['RMS_standardized_error']:.3f}  couv {r['coverage_95']:.2f}  admissible {admissible}", flush=True)
    admis = sorted((l for l in comparaison if l['admissible']), key=lambda l: l['RMSE_blocks'])
    if not admis:
        sys.exit('aucune variante admissible (RMSSE hors [0,7 ; 1,3])')
    ex_aequo = [l for l in admis if l['RMSE_blocks'] - admis[0]['RMSE_blocks'] < ECART_DEPARTAGE_C]
    choisi = min(ex_aequo, key=lambda l: l['RMSE'])
    departage = len(ex_aequo) > 1
    autres = sorted((l for l in comparaison if not l['admissible']), key=lambda l: l['RMSE_blocks'])
    comparaison = [choisi] + [l for l in admis if l is not choisi] + autres
    for k, l in enumerate(comparaison, 1):
        l['rang'] = k
    retenue = f"{choisi['Model']}_{choisi['method']}"
    modele, methode = retenue.split('_')

    # ------------------------------------------------ sensibilités du modèle retenu
    bornes, portee_max = classes_distance(p), float(paires(p)[2].max())
    sp, sv, _ = validation_croisee(retenue, p, partage, purge=False)
    suspects = [ids.index(s) for s in explo['suspected']]
    cibles = np.array([i for i in range(len(z)) if i not in suspects])
    garde = np.zeros(len(z), bool)
    garde[cibles] = True
    q = sous_ensemble(p, garde)
    prm_sans = ajuster_modele(modele, variogramme(valeurs_methode(q, methode), q, bornes), portee_max,
                              params[retenue])
    ssp, ssv, _ = validation_croisee(retenue, p, partage, cibles=cibles, depart=prm_sans)
    full = resultats[retenue]
    sensibilites = dict(
        loo_sans_purge=flottants(indicateurs(z, sp, sv)),
        sans_signalements=flottants(indicateurs(z[cibles], ssp[cibles], ssv[cibles])),
        modele_complet_memes_cibles=flottants(indicateurs(z[cibles], full['pred'][cibles], full['var'][cibles])),
        parametres_sans_signalements=dict(prm_sans, method=methode))

    meta['selected'] = dict(params[retenue])
    meta['expression'] = EXPRESSIONS[modele]
    meta['validation'] = full['point']
    meta['validation_block'] = full['blocks']
    meta['sensitivities'] = sensibilites
    meta['min_training_points'] = int(full['n_train'].min())
    meta['block_counts'] = [int((bloc == b).sum()) for b in range(4)]
    meta['baseline'] = {'mean': reference(p, partage, bloc, 'ordinary'),
                        'ols_xy': reference(p, partage, bloc, 'universal'),
                        'ols_xy_altitude': reference(p, partage, bloc, 'external')}
    meta['selection'] = dict(regle='RMSSE dans [0,7 ; 1,3] au point et en blocs ; plus petite RMSE en blocs ; '
                                   'départage par la RMSE au point si écart < 0,02 °C', retenue=retenue,
                             admissibles=[f"{l['Model']}_{l['method']}" for l in admis],
                             ex_aequo=[f"{l['Model']}_{l['method']}" for l in ex_aequo], departage=departage,
                             derive_exploration=derive_retenue, coherent_exploration=methode == derive_retenue,
                             classement=[f"{l['Model']}_{l['method']}" for l in comparaison])
    JSON_MODELES.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding='utf-8')
    with CSV_COMPARAISON.open('w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(comparaison[0]))
        w.writeheader()
        w.writerows(comparaison)
    with CSV_VALIDATION.open('w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(cv[0]))
        w.writeheader()
        w.writerows(cv)
    print(f'\nRetenu : {retenue} (cohérent avec l’exploration : {methode == derive_retenue})')
    print('Références :', meta['baseline'])
    print('Sensibilités :', json.dumps(sensibilites, ensure_ascii=False, default=float))
    print('écrit :', CSV_COMPARAISON.relative_to(RACINE), '|', CSV_VALIDATION.relative_to(RACINE), '|',
          JSON_MODELES.relative_to(RACINE))


if __name__ == '__main__':
    main()
