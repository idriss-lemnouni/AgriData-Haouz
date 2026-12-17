"""Preuves M4 : la chaîne Spark redonne la géostatistique finale (AgriParcelles), puis lecture saisonnière.
1. Octobre 2026 : paramètres et validation croisée, au point et en 4 blocs, des 12 variantes de
   gold/variogrammes comparés à data/metadata/modeles.json et data/processed/model_comparison.csv, avec le
   rang, l'admissibilité et la variante retenue.
2. Carte d'octobre 2026 de F12 (data/gold/cartes/Z6/2026-10) comparée aux rasters F7 (rasters/).
3. Évolution saisonnière : portée de la variante retenue en octobre 2026 (modeles.json, « selected »),
   réajustée chaque mois et chaque composite de 8 jours, par mois calendaire ; variantes retenues par la
   règle de choix, mois par mois. Résumé dans data/gold/m4_verification.json.
4. Variogramme NDVI au pixel (gold/ndvi_variogramme), s'il a été calculé.
"""
import csv
import json
import os
from collections import Counter
from pathlib import Path
from statistics import median

import numpy as np
import rasterio

ROOT = Path(__file__).resolve().parents[1]
TOLERANCE = dict(pepite=1e-3, palier=1e-3, portee_m=5.0, pente=1e-4, rmse=1e-3, me=1e-3, rmse_std=1e-3,
                 couverture_95=1e-9, rmse_blocs=1e-3, me_blocs=1e-3, rmse_std_blocs=1e-3, couverture_95_blocs=1e-9)
MOIS = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."]


def reference():
    """Variantes de la référence finale {(méthode, modèle): valeurs} et variante retenue (méthode, modèle)."""
    meta = json.loads((ROOT / "data/metadata/modeles.json").read_text(encoding="utf-8"))
    scores = {(r["method"], r["Model"]): r for r in csv.DictReader(
        (ROOT / "data/processed/model_comparison.csv").open(encoding="utf-8-sig"))}
    out = {}
    for m in meta["models"]:
        key = (m["method"], m["name"])
        s = scores[key]
        out[key] = dict(pepite=m["nugget"], palier=m["sill"],
                        portee_m=None if m["range_km"] is None else m["range_km"] * 1000, pente=m["slope"],
                        rmse=float(s["RMSE"]), me=float(s["ME"]), rmse_std=float(s["RMS_standardized_error"]),
                        couverture_95=float(s["coverage_95"]), rmse_blocs=float(s["RMSE_blocks"]),
                        me_blocs=float(s["ME_blocks"]), rmse_std_blocs=float(s["RMS_standardized_error_blocks"]),
                        couverture_95_blocs=float(s["coverage_95_blocks"]), rang=int(s["rang"]),
                        admissible=s["admissible"] == "True")
    return out, (meta["selected"]["method"], meta["selected"]["name"])


def comparer_parametres(rows):
    ref, retenue = reference()
    lignes, ok = [], True
    for r in sorted(rows, key=lambda r: r["rang"]):
        key = (r["methode"], r["modele"])
        if key not in ref:
            continue
        attendu = ref[key]
        nuls = all((r[k] is None) == (attendu[k] is None) for k in TOLERANCE)
        ecarts = {k: abs(r[k] - attendu[k]) for k in TOLERANCE if r[k] is not None and attendu[k] is not None}
        classement = (r["rang"] == attendu["rang"] and bool(r["admissible"]) == attendu["admissible"]
                      and bool(r["retenu"]) == (key == retenue))
        conforme = nuls and classement and all(ecarts[k] <= TOLERANCE[k] for k in ecarts)
        ok &= conforme
        lignes.append(dict(methode=key[0], modele=key[1], rang=r["rang"], admissible=bool(r["admissible"]),
                           retenu=bool(r["retenu"]), conforme=conforme,
                           spark={k: r[k] for k in [*TOLERANCE, "rang", "admissible"]},
                           rapport={k: attendu[k] for k in [*TOLERANCE, "rang", "admissible"]}, ecarts=ecarts))
        forme = (f"portée {r['portee_m'] / 1000:.3f} km" if r["portee_m"] is not None else f"pente {r['pente']:.5f}")
        print(f"{r['rang']:>2} {key[0]:<9} {key[1]:<11} pépite {r['pepite']:.4g} {forme} RMSE {r['rmse']:.4f} / blocs "
              f"{r['rmse_blocs']:.4f} RMSSE {r['rmse_std']:.3f} / {r['rmse_std_blocs']:.3f} "
              f"{'admissible' if r['admissible'] else 'non admissible'}{' RETENUE' if r['retenu'] else ''} "
              f"{'conforme' if conforme else 'ÉCART'} (rang du rapport {attendu['rang']})")
    return lignes, ok and len(lignes) == len(ref), retenue


def comparer_cartes():
    out = {}
    for mine, ref in (("temperature.tif", "temperature_estimee.tif"), ("incertitude.tif", "incertitude_krigeage.tif")):
        path = ROOT / "data/gold/cartes/Z6/2026-10" / mine
        if not path.exists():
            out[mine] = "carte absente : lancer scripts/cartes_zone.py"
            continue
        with rasterio.open(path) as a, rasterio.open(ROOT / "rasters" / ref) as b:
            x, y = a.read(1, masked=True), b.read(1, masked=True)
            out[mine] = dict(masque_identique=bool((x.mask == y.mask).all()), grille_identique=a.transform == b.transform,
                             ecart_max_c=round(float(np.abs(x - y).max()), 6), cellules=int(x.count()),
                             variante=a.tags().get("variante"))
        print(f"Carte {mine} contre F7 : {out[mine]}")
    return out


def saison(rows, famille):
    """Portée de la famille retenue en octobre 2026, par mois calendaire, et variantes retenues chaque mois."""
    def de_famille(r):
        return (r["methode"], r["modele"]) == famille and r["portee_m"] is not None
    mensuel = [r for r in rows if r["grain"] == "mensuel" and de_famille(r)]
    huit = [r for r in rows if r["grain"] == "8j" and de_famille(r)]
    choix = [r for r in rows if r["grain"] == "mensuel" and r["rang"] == 1]

    def plafond(r):                  # ajustement arrêté à la borne : distance maximale entre parcelles
        return r["portee_m"] >= 0.999 * r["portee_max_m"]
    table = []
    for m in range(1, 13):
        portees = [r["portee_m"] / 1000 for r in mensuel if r["date"].month == m]
        courtes = [r["portee_m"] / 1000 for r in huit if r["date"].month == m]
        premiers = [r for r in choix if r["date"].month == m]
        if portees:
            table.append(dict(
                mois=m, libelle=MOIS[m - 1], annees=len(portees), portee_mediane_km=round(median(portees), 2),
                portee_min_km=round(min(portees), 2), portee_max_km=round(max(portees), 2),
                au_plafond=sum(plafond(r) for r in mensuel if r["date"].month == m),
                plafond_median_km=round(median(r["portee_max_m"] for r in mensuel if r["date"].month == m) / 1000, 2),
                composites_8j=len(courtes), au_plafond_8j=sum(plafond(r) for r in huit if r["date"].month == m),
                portee_8j_mediane_km=round(median(courtes), 2) if courtes else None,
                retenues=dict(Counter(f"{r['modele']}_{r['methode']}" for r in premiers if r["retenu"])),
                sans_variante_admissible=sum(not r["retenu"] for r in premiers)))
    print(f"Portée de la famille {famille[1]} {famille[0]} par mois calendaire (km) :")
    for t in table:
        print(f"  {t['libelle']:<6} médiane {t['portee_mediane_km']:>6.2f} [{t['portee_min_km']:.2f} ; "
              f"{t['portee_max_km']:.2f}] sur {t['annees']} ans, {t['au_plafond']} au plafond ; composites 8 j : "
              f"{t['portee_8j_mediane_km']} ; retenues {t['retenues']}")
    return table, dict(Counter(f"{r['modele']}_{r['methode']}" for r in choix if r["retenu"])), \
        sum(not r["retenu"] for r in choix), len(choix)


def main():
    from pyspark.sql import SparkSession
    spark = SparkSession.builder.appName("AgriData-Z6-Verification-M4").getOrCreate()
    spark.sparkContext.setLogLevel("WARN")
    root = os.environ.get("HDFS_ROOT", "file:///projet/data/lake")
    rows = [r.asDict() for r in spark.read.parquet(root + "/gold/variogrammes").where("zone = 'Z6'")
            .drop("valeurs").collect()]
    octobre = [r for r in rows if r["grain"] == "mensuel" and str(r["date"]) == "2026-10-01"]
    print(f"{len(rows)} modèles dans gold/variogrammes ; octobre 2026 : {len(octobre)} variantes")
    lignes, conforme, famille = comparer_parametres(octobre)
    table, retenues, sans, mois = saison(rows, famille)
    resultat = dict(octobre_2026=dict(conforme=conforme, variantes=lignes), cartes_f7=comparer_cartes(),
                    famille=dict(methode=famille[0], modele=famille[1]), saison=table,
                    retenues_mensuelles=dict(mois=mois, variantes=retenues, sans_variante_admissible=sans))
    try:
        ndvi = spark.read.parquet(root + "/gold/ndvi_variogramme").orderBy("date", "classe_m").collect()
        resultat["ndvi_pixel"] = [r.asDict() for r in ndvi]
        print(f"Variogramme NDVI au pixel : {len(ndvi)} classes")
    except Exception:                                      # étape facultative (scripts/ndvi_variogramme.py)
        resultat["ndvi_pixel"] = None
    (ROOT / "data/gold/m4_verification.json").write_text(json.dumps(resultat, ensure_ascii=False, indent=1, default=str),
                                                           encoding="utf-8")
    print(f"Variantes retenues sur {mois} mois : {retenues} ; sans variante admissible : {sans}")
    print("Octobre 2026 identique à la référence finale :", "oui" if conforme else "NON")
    spark.stop()


if __name__ == "__main__":
    main()
