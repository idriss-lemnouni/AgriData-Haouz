"""Réajustement du variogramme dans chaque pli de validation (module partagé).

Pour un ensemble de parcelles d'apprentissage q :
  1. valeurs = LST brute (ordinary) ou résidus MCO de la dérive (universal : X–Y ; external : X–Y + altitude)
     calculés sur q seulement ;
  2. variogramme expérimental de q : mêmes 10 classes que sur les données complètes, même purge des paires
     qui partagent un pixel MODIS, estimateur de Matheron ;
  3. ajustement du modèle par moindres carrés pondérés (poids = nombre de paires, pépite ≥ 0), en partant
     des paramètres ajustés sur les 100 parcelles (modeles.json) ;
  4. krigeage des cibles avec ces paramètres.

Lancement (contrôle rapide d'une variante, n'écrit rien) :
    .\.venv\Scripts\python.exe scripts\refit_par_pli.py exponential_external
"""
import sys
sys.dont_write_bytecode = True  # pas de __pycache__

import numpy as np

from commun import ajuster_modele, valeurs_methode, variogramme
from krigeage import donnees, krige, parametres


def sous_ensemble(p, garde):
    return {k: ([v[i] for i in np.flatnonzero(garde)] if isinstance(v, list) else v[garde]) for k, v in p.items()}


def parametres_pli(q, modele, methode, bornes, depart, portee_max):
    classes = variogramme(valeurs_methode(q, methode), q, bornes)
    return ajuster_modele(modele, classes, portee_max, depart)


def predire(p, garde, cibles, variante, bornes, portee_max, depart=None):
    """Prédiction et variance de krigeage des cibles (indices) à partir des parcelles `garde`."""
    modele, methode, sauve = parametres(variante)
    params = parametres_pli(sous_ensemble(p, garde), modele, methode, bornes, depart or sauve, portee_max)
    points = np.column_stack([p['x'], p['y']])
    e, v = krige(points[garde], p['z'][garde], points[cibles], modele, params, methode,
                 p['altitude'][garde], p['altitude'][cibles], p['altitude'].mean())
    return e, v, params


if __name__ == '__main__':
    from commun import classes_distance, paires
    from verifier_krigeage import voisins_pixel
    variante = sys.argv[1] if len(sys.argv) > 1 else 'exponential_external'
    _, z, p = donnees()
    partage = voisins_pixel(p)
    bornes = classes_distance(p)
    portee_max = float(paires(p)[2].max())
    err, portees = [], []
    for i in range(len(z)):
        garde = ~partage[i]
        garde[i] = False
        e, v, prm = predire(p, garde, [i], variante, bornes, portee_max)
        err.append(z[i] - e[0])
        portees.append(prm['range_km'] or 0)
    print(f'{variante} : RMSE LOO réajusté {np.sqrt(np.mean(np.square(err))):.3f} °C ; '
          f'portée {min(portees):.1f}–{max(portees):.1f} km')
