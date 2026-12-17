"""Robustesse du choix de modèle : validation des 8 variantes à paramètres fixes (modeles.json,
aucun réajustement), avec purge des parcelles partageant un pixel MODIS.

Indicateurs leave-one-out (ME, MAE, RMSE, erreur standardisée moyenne, RMSSE, couverture 95 %)
et RMSE en 4 quadrants autour du point médian des parcelles, affichés à côté des valeurs de model_comparison.csv.

Lancement :  .\\.venv\\Scripts\\python.exe scripts\\validation_parametres_fixes.py
Écrit scripts/sorties/validation_parametres_fixes.csv.
"""
import sys
sys.dont_write_bytecode = True  # pas de __pycache__

import csv

from commun import RACINE, lire_csv
from krigeage import SORTIES, VARIANTES, donnees
from verifier_krigeage import INDICATEURS, indicateurs, quadrants, validation_blocs, validation_croisee, voisins_pixel

COURTS = {'ME': 'ME', 'MAE': 'MAE', 'RMSE': 'RMSE', 'Mean_standardized_error': 'MSE_std',
          'RMS_standardized_error': 'RMSSE', 'coverage_95': 'Couv95'}


def main():
    points, valeurs, p = donnees()
    partage = voisins_pixel(p)
    bloc = quadrants(points)
    sauve = {f"{l['Model']}_{l['method']}": l for l in lire_csv(RACINE / 'data' / 'processed' / 'model_comparison.csv')}
    lignes = []
    for variante in VARIANTES:
        pred, var, _ = validation_croisee(variante, points, valeurs, partage)
        r = indicateurs(valeurs, pred, var)
        pb, vb = validation_blocs(variante, points, valeurs, partage, bloc)
        r['RMSE_blocks'] = indicateurs(valeurs, pb, vb)['RMSE']
        ligne = {'variante': variante}
        for k in (*INDICATEURS, 'RMSE_blocks'):
            ligne[f'{k}_fixe'] = float(r[k])
            ligne[f'{k}_publie'] = float(sauve[variante][k])
        lignes.append(ligne)

    SORTIES.mkdir(exist_ok=True)
    sortie = SORTIES / 'validation_parametres_fixes.csv'
    with open(sortie, 'w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(lignes[0]))
        w.writeheader()
        w.writerows(lignes)

    cles = (*INDICATEURS, 'RMSE_blocks')
    noms = [COURTS.get(k, 'RMSE_blocs') for k in cles]
    print('Paramètres fixes (recalculé) / publié (model_comparison.csv), purge pixel\n')
    print(f"{'Variante':<22} " + ' '.join(f'{n:>17}' for n in noms))
    for l in sorted(lignes, key=lambda l: l['RMSE_blocks_fixe']):
        print(f"{l['variante']:<22} " + ' '.join(f"{l[k + '_fixe']:>7.3f} / {l[k + '_publie']:<7.3f}" for k in cles))
    print('\nClassement par RMSE blocs (fixe) :',
          ', '.join(l['variante'] for l in sorted(lignes, key=lambda l: l['RMSE_blocks_fixe'])))
    print('Classement par RMSE LOO (fixe)   :',
          ', '.join(l['variante'] for l in sorted(lignes, key=lambda l: l['RMSE_fixe'])))
    print(f'\nécrit : {sortie.relative_to(RACINE)}')


if __name__ == '__main__':
    main()
