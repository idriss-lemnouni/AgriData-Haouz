"""Variogrammes expérimentaux et ajustement des modèles.

Écrit data/processed/variogramme_experimental.csv (méthodes ordinary, universal, external) et, dans
data/metadata/modeles.json, les blocs « models » (4 modèles × 3 méthodes, moindres carrés pondérés)
et « experimental » (coupure, classes, variogrammes directionnels). Les blocs de validation et le
modèle retenu sont ajoutés ensuite par validation_modeles.py.

- ordinary  : variogramme de la LST brute (krigeage ordinaire) ;
- universal : résidus de la tendance X–Y (krigeage universel) ;
- external  : résidus de la tendance X–Y + altitude (krigeage à dérive externe).
Classes : 10 classes égales de 0 à 0,55 × distance maximale, Matheron, purge des paires qui partagent
un pixel MODIS. Directionnels : 0°, 45°, 90°, 135° (azimut depuis le nord, sens horaire, ±22,5°).

Lancement (depuis la racine du projet) :
    .\.venv\Scripts\python.exe scripts\recalcul_variogramme.py
"""
import sys
sys.dont_write_bytecode = True  # pas de __pycache__

import csv
import json

import numpy as np

from commun import (CSV_VARIOGRAMME, JSON_MODELES, METHODES, MODELES, RACINE, ajuster_modele, charger_parcelles,
                    classes_distance, paires, valeurs_methode, variogramme)

DIRECTIONS = (0, 45, 90, 135)
MIN_PAIRES = 30


def resume_directionnel(valeurs, p, bornes):
    r = {}
    for angle in DIRECTIONS:
        dv = variogramme(valeurs, p, bornes, direction=float(angle), tolerance=22.5)
        fiables = [c['gamma_c2'] for c in dv if c['pairs'] >= MIN_PAIRES]
        r[str(angle)] = dict(pairs=int(sum(c['pairs'] for c in dv[1:])), short_gamma=dv[1]['gamma_c2'],
                             mean_gamma=float(np.mean(fiables)) if fiables else None,
                             pairs_per_class=[c['pairs'] for c in dv], gamma=[c['gamma_c2'] for c in dv])
    moyennes = [d['mean_gamma'] for d in r.values() if d['mean_gamma'] is not None]
    return r, float(max(moyennes) / min(moyennes))


def calculer():
    p = charger_parcelles()
    bornes = classes_distance(p)
    _, _, d_km, _, independantes = paires(p)
    portee_max = float(d_km.max())
    exp, modeles, directions = {}, [], {}
    for methode in METHODES:
        valeurs = valeurs_methode(p, methode)
        exp[methode] = variogramme(valeurs, p, bornes)
        for m in MODELES:
            modeles.append(dict(ajuster_modele(m, exp[methode], portee_max), method=methode))
        directions[methode] = resume_directionnel(valeurs, p, bornes)
    o = exp['ordinary']
    experimental = dict(
        maxlag_km=float(bornes[-1]), max_distance_km=portee_max, n_pairs=int(len(d_km)),
        n_pairs_purged=int((~independantes).sum()), class_width_km=float(bornes[1]),
        range_upper_bound_km=portee_max,
        first_pairs=o[0]['pairs'], first_gamma=o[0]['gamma_c2'], last_gamma=o[-1]['gamma_c2'],
        min_pairs_from_class_2={k: int(min(c['pairs'] for c in v[1:])) for k, v in exp.items()},
        directions=directions['ordinary'][0], direction_ratio=directions['ordinary'][1],
        directions_residus={k: directions[k][0] for k in ('universal', 'external')},
        direction_ratio_residus={k: directions[k][1] for k in ('universal', 'external')})
    return p, exp, modeles, experimental


def main():
    p, exp, modeles, experimental = calculer()
    with CSV_VARIOGRAMME.open('w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=['lower_km', 'upper_km', 'pairs', 'h_km', 'gamma_c2', 'method'])
        w.writeheader()
        for methode, classes in exp.items():
            for c in classes:
                w.writerow(dict(c, method=methode))
    meta = json.loads(JSON_MODELES.read_text(encoding='utf-8')) if JSON_MODELES.exists() else {}
    meta['models'] = modeles
    meta['experimental'] = experimental
    meta['variance'] = float(np.var(p['z'], ddof=1))
    meta['variance_residus'] = {m: float(np.var(valeurs_methode(p, m), ddof=1)) for m in ('universal', 'external')}
    JSON_MODELES.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding='utf-8')
    e = experimental
    print(f"Distance max {e['max_distance_km']:.2f} km ; coupure {e['maxlag_km']:.2f} km ; classes de "
          f"{e['class_width_km']:.2f} km ; paires {e['n_pairs']} dont {e['n_pairs_purged']} purgées ; "
          f"min paires dès la classe 2 : {e['min_pairs_from_class_2']}")
    for methode, classes in exp.items():
        print(f'\n{methode}')
        for c in classes:
            print(f"  {c['lower_km']:7.2f}–{c['upper_km']:7.2f}  N={c['pairs']:4d}  h={c['h_km']:7.2f}  γ={c['gamma_c2']:.3f}")
    print(f"\nRapport des moyennes directionnelles : brut {e['direction_ratio']:.2f} ; résidus {e['direction_ratio_residus']}")
    for m in modeles:
        print(f"{m['name']:<12}{m['method']:<10} c0={m['nugget']:.4f} c={m['partial_sill'] or 0:.4f} "
              f"a={m['range_km'] or 0:.1f} pente={m['slope'] or 0:.5f} wrmse={m['weighted_rmse']:.4f} borne={m['boundary_fit']}")
    print('écrit :', CSV_VARIOGRAMME.relative_to(RACINE), '|', JSON_MODELES.relative_to(RACINE))


if __name__ == '__main__':
    main()
