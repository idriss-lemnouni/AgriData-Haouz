"""Contrôle : scripts/krigeage.py et la validation reproduisent les résultats enregistrés du projet.

Pour chacune des 12 variantes :
 a) grille : scripts/sorties/<variante>/*.tif contre rasters/modeles/<variante>/*.tif
    (écart absolu maximal de l'estimation et de l'écart-type, même masque nodata) ;
 b) validation croisée « leave-one-out » avec purge (chaque parcelle est prédite sans elle-même et sans
    les parcelles qui partagent au moins un pixel MODIS avec elle) et réajustement du variogramme dans
    chaque pli (refit_par_pli.py) ; comparaison parcelle par parcelle avec data/processed/cross_validation.csv
    et des indicateurs avec data/processed/model_comparison.csv ;
 c) validation par blocs : 4 quadrants autour du point médian des parcelles, même purge, même réajustement ; effectifs
    comparés à modeles.json « block_counts », RMSE à la colonne RMSE_blocks.

Lancement (depuis la racine du projet, après scripts/krigeage.py --toutes) :
    .\\.venv\\Scripts\\python.exe scripts\\verifier_krigeage.py
N'écrit aucun fichier. Code de sortie 1 si une valeur dépasse la tolérance (1e-3).
"""
import sys
sys.dont_write_bytecode = True  # pas de __pycache__

import json

import numpy as np

from commun import CSV_VALIDATION, JSON_MODELES, RACINE, X0, Y0, classes_distance, lire_csv, paires
from krigeage import SORTIES, VARIANTES, donnees

TOLERANCE = 1e-3
INDICATEURS = ('ME', 'MAE', 'RMSE', 'Mean_standardized_error', 'RMS_standardized_error', 'coverage_95')


def statut(ecart):
    return 'OK' if ecart <= TOLERANCE else f'{ecart:.2e}'


# ---------------------------------------------------------------- a) grille
def comparer_grille(variante):
    import rasterio
    resultat = {}
    for cle, nom in (('est', 'temperature_estimee.tif'), ('sigma', 'incertitude_krigeage.tif')):
        chemin = SORTIES / variante / nom
        if not chemin.is_file():
            resultat[cle] = 'absent'
            continue
        with rasterio.open(chemin) as a, rasterio.open(RACINE / 'rasters' / 'modeles' / variante / nom) as b:
            x, y = a.read(1, masked=True), b.read(1, masked=True)
            meme_grille = a.transform == b.transform and a.shape == b.shape and a.crs == b.crs
        if not meme_grille or not np.array_equal(np.ma.getmaskarray(x), np.ma.getmaskarray(y)):
            resultat[cle] = 'grille ≠'
        else:
            resultat[cle] = float(np.abs(x - y).max())
    return resultat


# ---------------------------------------------------------------- b) et c) validation
def voisins_pixel(p):
    """partage[i, j] = True si les parcelles i et j ont au moins un pixel MODIS commun (i ≠ j)."""
    n = len(p['z'])
    return np.array([[i != j and bool(p['pixels'][i] & p['pixels'][j]) for j in range(n)] for i in range(n)])


def indicateurs(observe, predit, variance):
    erreur = observe - predit
    sigma = np.sqrt(np.maximum(variance, 1e-300))
    std = erreur / sigma
    return dict(N_valid=len(erreur), ME=erreur.mean(), MAE=np.abs(erreur).mean(), RMSE=np.sqrt((erreur ** 2).mean()),
                Mean_standardized_error=std.mean(), RMS_standardized_error=np.sqrt((std ** 2).mean()),
                coverage_95=np.mean(np.abs(erreur) <= 1.96 * sigma))


def contexte(p):
    return classes_distance(p), float(paires(p)[2].max())


def validation_croisee(variante, p, partage, purge=True, cibles=None, depart=None):
    """LOO avec réajustement par pli ; cibles = indices des parcelles prédites (toutes par défaut),
    l'apprentissage étant pris parmi `cibles` aussi (sous-échantillon)."""
    from refit_par_pli import predire
    bornes, portee_max = contexte(p)
    n = len(p['z'])
    cibles = np.arange(n) if cibles is None else np.asarray(cibles)
    dans = np.zeros(n, bool)
    dans[cibles] = True
    predit, variance, n_train = np.full(n, np.nan), np.full(n, np.nan), np.zeros(n, int)
    for i in cibles:
        garde = dans & ~partage[i] if purge else dans.copy()
        garde[i] = False
        e, v, _ = predire(p, garde, [i], variante, bornes, portee_max, depart)
        predit[i], variance[i], n_train[i] = e[0], v[0], garde.sum()
    return predit, variance, n_train


def quadrants(points):
    """Numéro de quadrant autour du point médian des parcelles (médiane des X, médiane des Y) :
    0 = NE, 1 = NO, 2 = SO, 3 = SE. Le centre de la province laisserait le quadrant SE vide (les champs
    irrigués sont au nord) ; les médianes donnent 4 blocs d'effectifs voisins."""
    est, nord = points[:, 0] >= np.median(points[:, 0]), points[:, 1] >= np.median(points[:, 1])
    return np.select([est & nord, ~est & nord, ~est & ~nord], [0, 1, 2], 3)


def validation_blocs(variante, p, partage, bloc):
    """Chaque bloc est prédit à partir des autres blocs, sans les parcelles qui partagent
    un pixel MODIS avec une parcelle du bloc ; variogramme réajusté sur les parcelles d'apprentissage."""
    from refit_par_pli import predire
    bornes, portee_max = contexte(p)
    predit, variance = np.empty(len(p['z'])), np.empty(len(p['z']))
    for b in np.unique(bloc):
        test = bloc == b
        garde = ~test & ~partage[test].any(axis=0)
        e, v, _ = predire(p, garde, np.flatnonzero(test), variante, bornes, portee_max)
        predit[test], variance[test] = e, v
    return predit, variance


# ---------------------------------------------------------------- programme
def main():
    points, valeurs, p = donnees()
    ids = list(p['id'])
    partage = voisins_pixel(p)
    meta = json.loads(JSON_MODELES.read_text(encoding='utf-8'))
    cv_ref = {}
    for l in lire_csv(CSV_VALIDATION):
        cv_ref.setdefault(f"{l['Model']}_{l['method']}", {})[l['parcel_id']] = l
    comparaison = {f"{l['Model']}_{l['method']}": l for l in lire_csv(RACINE / 'data' / 'processed' /
                                                                      'model_comparison.csv')}
    bloc = quadrants(points)
    tailles = [int((bloc == b).sum()) for b in range(4)]
    print(f"Blocs : 4 quadrants autour du point médian [NE, NO, SO, SE] = {tailles} ; "
          f"modeles.json block_counts = {meta['block_counts']}\n")
    echec = tailles != meta['block_counts']
    lignes, details = [], []
    for variante in VARIANTES:
        grille = comparer_grille(variante)
        predit, variance, n_train = validation_croisee(variante, p, partage)
        ref = cv_ref[variante]
        d_pred = max(abs(predit[ids.index(k)] - float(l['prediction'])) for k, l in ref.items())
        d_var = max(abs(variance[ids.index(k)] - float(l['variance'])) for k, l in ref.items())
        n_ok = all(n_train[ids.index(k)] == int(l['n_train']) for k, l in ref.items())
        calc = indicateurs(valeurs, predit, variance)
        d_ind = max(abs(calc[k] - float(comparaison[variante][k])) for k in INDICATEURS)
        pb, vb = validation_blocs(variante, p, partage, bloc)
        d_blocs = abs(indicateurs(valeurs, pb, vb)['RMSE'] - float(comparaison[variante]['RMSE_blocks']))
        cellules = []
        for cle in ('est', 'sigma'):
            v = grille[cle]
            cellules.append(statut(v) if isinstance(v, float) else v)
            echec |= not isinstance(v, float) or v > TOLERANCE
        echec |= max(d_pred, d_var, d_ind, d_blocs) > TOLERANCE or not n_ok
        lignes.append((variante, *cellules, statut(d_pred), statut(d_var), statut(d_ind), statut(d_blocs),
                       'oui' if n_ok else 'NON'))
        details.append(f'{variante:<24} max |Δ| : raster est. {grille["est"]}, σ {grille["sigma"]}, '
                       f'préd. VC {d_pred:.2e}, var. VC {d_var:.2e}, indicateurs {d_ind:.2e}, RMSE blocs {d_blocs:.2e}')
        print(f'  {variante} contrôlée', flush=True)
    entetes = ('Variante', 'Raster est.', 'Raster σ', 'VC préd.', 'VC var.', 'Indicateurs', 'Blocs', 'n_train')
    largeurs = [max(len(str(x)) for x in col) for col in zip(entetes, *lignes)]
    print(' | '.join(f'{h:<{w}}' for h, w in zip(entetes, largeurs)))
    print('-+-'.join('-' * w for w in largeurs))
    for l in lignes:
        print(' | '.join(f'{str(x):<{w}}' for x, w in zip(l, largeurs)))
    print(f'\n« OK » = écart absolu maximal ≤ {TOLERANCE:g}. Détail des écarts maximaux :')
    for d in details:
        print('  ' + d)
    sys.exit(1 if echec else 0)


if __name__ == '__main__':
    main()
