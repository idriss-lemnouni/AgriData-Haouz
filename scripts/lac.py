"""M2 et M4 : lac HDFS (bronze -> silver -> gold) et géostatistique distribuée Spark.

Étapes cumulables :
  --lst        bronze LST MODIS + VIIRS -> silver/lst (QC appliqué) ; gold/qualite_lst (rejets QC) ;
               calibration MODIS = a + b x VIIRS sur le recouvrement, avec backtest temporel ;
               série homogène gold/lst_fusion (indicateur de source) ; gold/lst_parcelles.
  --geostat    M4 : protocole final de géostatistique (geostat_parcelles.py : 12 variantes, validation au
               point et en 4 blocs, règle de choix) appliqué par applyInPandas à chaque composite de
               8 jours (zone, date) puis à chaque mois (zone, mois) -> gold/variogrammes.
  --ndvi       bronze NDVI -> silver/ndvi -> gold/ndvi_jour -> gold/phenologie (36 composites).
  --benchmark  même requête sur le CSV bronze et sur le Parquet partitionné, temps et plan.
Racine du lac : HDFS_ROOT (hdfs://namenode:8020/agri) ou file:///projet/data/lake.
Chaque étape résume ses volumes, durées et résultats dans data/gold/lac.json (rapport, note de dimensionnement).
"""
import argparse
import json
import os
import re
from time import perf_counter

from pyspark.sql import SparkSession, functions as F

from acquerir import ROOT

LST_SCHEMA = ("zone STRING, date DATE, x DOUBLE, y DOUBLE, pixel_id STRING, lst_c DOUBLE, qc INT, "
              "source STRING, version_schema INT")
NDVI_SCHEMA = ("zone STRING, num_parcelle STRING, culture STRING, date DATE, mgrs STRING, image STRING, "
               "x DOUBLE, y DOUBLE, ndvi DOUBLE")
# Masques QC (bits) : MOD11A2 et VNP21/VJ121 codent la précision d'émissivité et de LST à l'inverse.
QC = {"MODIS": "(qc & 3) <= 1 AND (shiftright(qc, 2) & 3) = 0 AND (shiftright(qc, 4) & 3) <= 1 "
               "AND (shiftright(qc, 6) & 3) <= 1",
      "VIIRS": "(qc & 3) <= 1 AND (shiftright(qc, 2) & 3) = 0 AND (shiftright(qc, 4) & 3) >= 1 "
               "AND (shiftright(qc, 6) & 3) >= 1"}
# Une ligne par variante (méthode x modèle) et par groupe ; palier et portée nuls pour le modèle linéaire
# (pente) ; portee_max_m : borne de l'ajustement (distance maximale entre parcelles) ; indicateurs de
# validation au point, puis en blocs (suffixe _blocs) ; valeurs : LST mensuelles
# des parcelles {num: [x, y, LST, altitude]}, lues par F12 (cartes_zone.py).
VARIO = ("zone string, date date, grain string, modele string, methode string, pepite double, "
         "palier double, portee_m double, portee_max_m double, pente double, wls_rmse double, borne boolean, me double, mae double, "
         "rmse double, rmse_std double, me_std double, couverture_95 double, me_blocs double, mae_blocs double, "
         "rmse_blocs double, rmse_std_blocs double, me_std_blocs double, couverture_95_blocs double, "
         "admissible boolean, rang int, retenu boolean, n_obs long, valeurs string")
MIN_PARCELLES = 30                  # en deçà, pas de variogramme pour le groupe
FIN_ENTRAINEMENT = "2023-01-01"     # backtest : calibration 2019-2022, test 2023-2024


def consigner(cle, valeur):
    """Résumé d'une étape dans data/gold/lac.json (une clé par étape, la dernière exécution l'emporte)."""
    chemin = ROOT / "data/gold/lac.json"
    data = json.loads(chemin.read_text(encoding="utf-8")) if chemin.exists() else {}
    data[cle] = valeur
    chemin.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str), encoding="utf-8")


def compter(frame, colonne):
    return {r[colonne]: r["count"] for r in frame.groupBy(colonne).count().collect()}


def partitioned(frame, path, mode="overwrite"):
    """Parquet partitionné zone/annee/mois, un fichier par partition : la répartition préalable sur les
    colonnes de partition évite les petits fichiers (un par tâche et par mois sans elle)."""
    (frame.withColumn("annee", F.year("date")).withColumn("mois", F.month("date"))
     .repartition("zone", "annee", "mois")
     .write.mode(mode).partitionBy("zone", "annee", "mois").parquet(path))


def lst(spark, root):
    started = perf_counter()
    raw = (spark.read.schema(LST_SCHEMA).option("header", True)
           .csv([root + "/bronze/lst", root + "/bronze/viirs"]))
    family = F.when(F.col("source") == "MODIS", "MODIS").otherwise("VIIRS")
    checked = (raw.withColumn("famille", family)
               .withColumn("valide", F.when(F.col("famille") == "MODIS", F.expr(QC["MODIS"]))
                           .otherwise(F.expr(QC["VIIRS"])) & F.col("lst_c").isNotNull()
                           & F.col("lst_c").between(-60, 80)))
    quality = (checked.groupBy("zone", "date", "source")
               .agg(F.count("*").alias("pixels"), F.sum(F.col("valide").cast("int")).alias("valides"),
                    F.sum(F.col("lst_c").isNull().cast("int")).alias("non_produits")))
    quality.write.mode("overwrite").parquet(root + "/gold/qualite_lst")
    clean = (checked.where("valide").drop("valide", "qc")
             .dropDuplicates(["zone", "date", "pixel_id", "source"]))
    partitioned(clean, root + "/silver/lst")
    silver = spark.read.parquet(root + "/silver/lst")
    modis = silver.where("famille='MODIS'").select("zone", "date", "pixel_id", F.col("lst_c").alias("m"))
    viirs = silver.where("famille='VIIRS'").select("zone", "date", "pixel_id", F.col("lst_c").alias("v"))
    pairs = modis.join(viirs, ["zone", "date", "pixel_id"])

    def regression(frame):
        return frame.groupBy("zone").agg(F.expr("regr_slope(m, v)").alias("b"),
                                         F.expr("regr_intercept(m, v)").alias("a"),
                                         F.expr("regr_r2(m, v)").alias("r2"), F.count("*").alias("n"))
    trained = regression(pairs.where(F.col("date") < FIN_ENTRAINEMENT))
    error = F.col("m") - (F.col("a") + F.col("b") * F.col("v"))
    backtest = (pairs.where(F.col("date") >= FIN_ENTRAINEMENT).join(trained, "zone")
                .groupBy("zone").agg(F.count("*").alias("n_test"),
                                     F.avg(F.col("m") - F.col("v")).alias("biais_brut"),
                                     F.sqrt(F.avg(F.pow(F.col("m") - F.col("v"), 2))).alias("rmse_brut"),
                                     F.avg(error).alias("biais_calibre"),
                                     F.sqrt(F.avg(F.pow(error, 2))).alias("rmse_calibre")))
    final = regression(pairs)
    report = (final.join(trained.select("zone", F.col("a").alias("a_entrainement"),
                                        F.col("b").alias("b_entrainement")), "zone")
              .join(backtest, "zone")
              .withColumn("periode", F.lit("recouvrement 2019-01 / 2024-04 ; backtest 2023-2024")))
    report.write.mode("overwrite").parquet(root + "/gold/calibrage_viirs")
    calibrage = [row.asDict() for row in report.collect()]
    for row in calibrage:
        print("Calibrage", row, flush=True)
    # Série homogène : MODIS quand le pixel est valide, sinon VIIRS recalé (version_schema 2).
    calibrated = (viirs.join(F.broadcast(final.where("n >= 1000")), "zone")
                  .select("zone", "date", "pixel_id", (F.col("a") + F.col("b") * F.col("v")).alias("vc")))
    coords = silver.select("zone", "pixel_id", "x", "y").dropDuplicates(["zone", "pixel_id"])
    fused = (modis.join(calibrated, ["zone", "date", "pixel_id"], "full")
             .select("zone", "date", "pixel_id", F.coalesce("m", "vc").alias("lst_c"),
                     F.when(F.col("m").isNotNull(), "MODIS").otherwise("VIIRS_calibre").alias("source"),
                     F.when(F.col("m").isNotNull(), 1).otherwise(2).alias("version_schema"))
             .join(coords, ["zone", "pixel_id"]))
    partitioned(fused, root + "/gold/lst_fusion")
    support = spark.read.option("header", True).option("inferSchema", True).csv(root + "/reference/support_modis.csv")
    parcels = (spark.read.parquet(root + "/gold/lst_fusion").join(F.broadcast(support), "pixel_id")
               .groupBy("zone", "date", "num_parcelle")
               .agg((F.sum(F.col("lst_c") * F.col("fraction")) / F.sum("fraction")).alias("lst_c"),
                    F.sum("fraction").alias("couverture"),
                    F.sum(F.when(F.col("source") == "MODIS", F.col("fraction")).otherwise(0)).alias("part_modis"))
               .where("couverture >= 0.5")
               .withColumn("source_lst", F.when(F.col("part_modis") >= F.col("couverture") - 1e-9, "MODIS")
                           .when(F.col("part_modis") <= 1e-9, "VIIRS_calibre").otherwise("MODIS+VIIRS")))
    partitioned(parcels, root + "/gold/lst_parcelles")
    qualite = (spark.read.parquet(root + "/gold/qualite_lst").groupBy("source")
               .agg(F.countDistinct("date").alias("composites"), F.sum("pixels").alias("pixels"),
                    F.sum("valides").alias("valides"), F.sum("non_produits").alias("non_produits")).collect())
    consigner("lst", dict(
        bronze={r.source: dict(composites=r.composites, pixels=r.pixels, valides=r.valides,
                               non_produits=r.non_produits) for r in qualite},
        silver_lignes=spark.read.parquet(root + "/silver/lst").count(), calibrage=calibrage,
        fusion=compter(spark.read.parquet(root + "/gold/lst_fusion"), "source"),
        parcelles=compter(spark.read.parquet(root + "/gold/lst_parcelles"), "source_lst"),
        duree_s=round(perf_counter() - started, 1)))


def modeles_groupe(zone, date, grain, observations, payload=None):
    """Lignes VARIO des 12 variantes d'un groupe (composite de 8 jours ou mois) : paramètres, validation
    au point et en 4 blocs, admissibilité, rang et variante retenue (geostat_parcelles.modeliser)."""
    import pandas as pd
    from geostat_parcelles import modeliser
    columns = [c.split()[0] for c in VARIO.split(", ")]
    if len(observations) < MIN_PARCELLES:
        return pd.DataFrame(columns=columns)
    rows = []
    for m in modeliser(observations):
        p, b = m["point"], m["blocs"]
        rows.append(dict(
            zone=zone, date=date, grain=grain, modele=m["name"], methode=m["method"], pepite=m["nugget"],
            palier=m["sill"], portee_m=None if m["range_km"] is None else m["range_km"] * 1000,
            portee_max_m=m["portee_max_km"] * 1000, pente=m["slope"],
            wls_rmse=m["weighted_rmse"], borne=m["boundary_fit"], me=p["ME"], mae=p["MAE"], rmse=p["RMSE"],
            rmse_std=p["RMS_standardized_error"], me_std=p["Mean_standardized_error"], couverture_95=p["coverage_95"],
            me_blocs=b["ME"], mae_blocs=b["MAE"], rmse_blocs=b["RMSE"], rmse_std_blocs=b["RMS_standardized_error"],
            me_std_blocs=b["Mean_standardized_error"], couverture_95_blocs=b["coverage_95"],
            admissible=m["admissible"], rang=m["rang"], retenu=m["retenu"], n_obs=m["n_obs"], valeurs=payload))
    return pd.DataFrame(rows, columns=columns)


def fonctions_m4(support, centres, altitudes):
    """Fonctions applyInPandas de M4. Le support complet des parcelles (149 couples parcelle-pixel) voyage
    dans leur fermeture : la purge des voisines retire toute parcelle qui partage un pixel du support,
    même si ce pixel est rejeté par le QC ce jour-là."""
    import calendar
    from datetime import date as jour_civil
    pixels = {n: frozenset(p for p, _ in parts) for n, parts in support.items()}

    def observations(valeurs):
        return {n: (*centres[n], v, altitudes[n], pixels[n]) for n, v in valeurs.items()}

    def composite(pdf):
        from geostat_parcelles import valeurs_composite
        valeurs = valeurs_composite(dict(zip(pdf.pixel_id, pdf.lst_c)), support)
        return modeles_groupe(pdf.zone.iat[0], pdf.date.iat[0], "8j",
                              observations({n: v for n, (v, _) in valeurs.items()}))

    def mensuel(pdf):
        from geostat_parcelles import moyenne_mensuelle
        mois = str(pdf.mois.iat[0])
        an, m = int(mois[:4]), int(mois[5:])
        jours_mois = calendar.monthrange(an, m)[1]
        composites = [(str(jour), dict(zip(g.pixel_id, g.lst_c))) for jour, g in pdf.groupby("date")]
        moyennes, couverts, jours = moyenne_mensuelle(composites, support, mois)
        # Mois modélisé si ses composites en couvrent tous les jours ; parcelle gardée si ses valeurs
        # couvrent plus de la moitié du mois.
        obs = observations({n: v for n, v in moyennes.items() if 2 * jours[n] > jours_mois}
                           if couverts >= jours_mois else {})
        payload = json.dumps({n: list(o[:4]) for n, o in obs.items()})      # x, y, LST, altitude (F12)
        return modeles_groupe(pdf.zone.iat[0], jour_civil(an, m, 1), "mensuel", obs, payload)
    return composite, mensuel


def geostat(spark, root):
    # Peu de lignes (≈ 45 000 pixels-dates sur le support des parcelles) mais un calcul lourd par groupe :
    # l'AQE fusionnerait le shuffle en une partition par branche et les ajustements tourneraient sur 2 cœurs.
    spark.conf.set("spark.sql.adaptive.coalescePartitions.enabled", "false")
    support, centres, altitudes = {}, {}, {}
    for r in spark.read.option("header", True).csv(root + "/reference/support_modis.csv").collect():
        support.setdefault(r.num_parcelle, []).append((r.pixel_id, float(r.fraction)))
        centres[r.num_parcelle] = (float(r.centroid_x), float(r.centroid_y))
        altitudes[r.num_parcelle] = float(r.altitude_m)
    composite, mensuel = fonctions_m4(support, centres, altitudes)
    pixels = spark.createDataFrame(sorted({(p,) for parts in support.values() for p, _ in parts}), "pixel_id string")
    modis = (spark.read.parquet(root + "/silver/lst").where("source='MODIS'")
             .select("zone", "date", "pixel_id", "lst_c").join(F.broadcast(pixels), "pixel_id"))
    started = perf_counter()
    eight = modis.groupBy("zone", "date").applyInPandas(composite, schema=VARIO)
    # Un composite de 8 jours compte pour chaque mois qu'il recouvre (pondération par jours) ; le dernier
    # composite de l'année s'arrête au 31 décembre.
    fin = F.expr("least(date_add(date, 7), make_date(year(date), 12, 31))")
    months = modis.withColumn("mois", F.explode(F.array_distinct(F.array(
        F.date_format("date", "yyyy-MM"), F.date_format(fin, "yyyy-MM")))))
    monthly = months.groupBy("zone", "mois").applyInPandas(mensuel, schema=VARIO)
    partitioned(eight.unionByName(monthly), root + "/gold/variogrammes")
    saved = spark.read.parquet(root + "/gold/variogrammes")
    total, duree = saved.count(), perf_counter() - started
    print(f"M4 : {total} modèles en {duree:.0f} s", flush=True)
    groupes = {r.grain: r.dates for r in saved.groupBy("grain").agg(F.countDistinct("date").alias("dates")).collect()}
    variantes = (saved.groupBy("grain", "methode", "modele")
                 .agg(F.count("*").alias("dates"), F.sum(F.col("admissible").cast("int")).alias("admissible"),
                      F.sum(F.col("retenu").cast("int")).alias("retenue"),
                      F.expr("percentile_approx(portee_m, 0.5)").alias("portee_mediane_m"),
                      F.avg("rmse").alias("rmse_moyen"), F.avg("rmse_blocs").alias("rmse_blocs_moyen"))
                 .orderBy("grain", "methode", "modele"))
    octobre = (saved.where("grain='mensuel' AND date='2026-10-01'")
               .select("rang", "methode", "modele", "pepite", "palier", "portee_m", "pente", "rmse", "rmse_std",
                       "rmse_blocs", "rmse_std_blocs", "admissible", "retenu", "n_obs")
               .orderBy("rang"))
    variantes.show(30)
    octobre.show(truncate=False)
    consigner("geostat", dict(modeles=total, duree_s=round(duree, 1), groupes=groupes,
                              composites_modis=modis.select("date").distinct().count(),
                              variantes=[r.asDict() for r in variantes.collect()],
                              octobre_2026=[r.asDict() for r in octobre.collect()]))
    spark.conf.set("spark.sql.adaptive.coalescePartitions.enabled", "true")


def gap_fill(pdf):
    """Comble les composites manquants : interpolation linéaire si le trou fait au plus 3 composites
    (30 jours), prolongement aux bords sur 2 composites ; exige au moins 18 composites observés."""
    import numpy as np
    import pandas as pd
    first = pdf.iloc[0]
    series = np.full(36, np.nan)
    series[pdf.indice.to_numpy(int)] = pdf.ndvi_moy.to_numpy(float)
    known = np.flatnonzero(np.isfinite(series))
    filled = np.zeros(36, dtype=bool)
    if len(known) >= 18:
        for k in range(36):
            if np.isfinite(series[k]):
                continue
            before, after = known[known < k], known[known > k]
            if len(before) and len(after) and after[0] - before[-1] <= 4:
                a, b = before[-1], after[0]
                series[k] = series[a] + (series[b] - series[a]) * (k - a) / (b - a)
                filled[k] = True
            elif len(before) and not len(after) and k - before[-1] <= 2:
                series[k], filled[k] = series[before[-1]], True
            elif len(after) and not len(before) and after[0] - k <= 2:
                series[k], filled[k] = series[after[0]], True
    return pd.DataFrame(dict(zone=first.zone, num_parcelle=first.num_parcelle, campagne=first.campagne,
                             debut=first.debut, indice=np.arange(36), ndvi_moy=series, comble=filled))


def ndvi(spark, root):
    started = perf_counter()
    raw = (spark.read.schema(NDVI_SCHEMA).option("header", True).csv(root + "/bronze/ndvi")
           .where("zone='Z6' AND num_parcelle RLIKE '^Z6-[0-9]{4}$'"))
    pixels = (raw.withColumn("ndvi", F.when(F.col("ndvi").between(-1, 1), F.col("ndvi")))
              .dropDuplicates(["num_parcelle", "date", "x", "y"]).drop("culture", "image"))
    partitioned(pixels, root + "/silver/ndvi")
    silver = spark.read.parquet(root + "/silver/ndvi")
    daily = (silver.groupBy("zone", "num_parcelle", "date")
             .agg(F.avg("ndvi").alias("ndvi_moy"), F.stddev_pop("ndvi").alias("ndvi_std"),
                  (F.count("ndvi") / F.count("*")).alias("part_valide"), F.count("*").alias("pixels")))
    partitioned(daily, root + "/gold/ndvi_jour")
    usable = spark.read.parquet(root + "/gold/ndvi_jour").where("part_valide >= 0.5")
    start_year = F.when(F.month("date") >= 9, F.year("date")).otherwise(F.year("date") - 1)
    bins = (usable.withColumn("debut", F.to_date(F.concat_ws("-", start_year, F.lit("09"), F.lit("01"))))
            .withColumn("campagne", F.concat_ws("-", start_year, start_year + 1))
            .withColumn("indice", F.least(F.floor(F.datediff("date", "debut") / 10), F.lit(35)).cast("int"))
            .groupBy("zone", "num_parcelle", "campagne", "debut", "indice")
            .agg(F.avg("ndvi_moy").alias("ndvi_moy")))
    schema = ("zone string, num_parcelle string, campagne string, debut date, indice int, "
              "ndvi_moy double, comble boolean")
    profiles = bins.groupBy("zone", "num_parcelle", "campagne").applyInPandas(gap_fill, schema=schema)
    profiles.write.mode("overwrite").partitionBy("zone", "campagne").parquet(root + "/gold/phenologie")
    campagnes = (spark.read.parquet(root + "/gold/phenologie").groupBy("campagne", "num_parcelle")
                 .agg(F.sum(F.col("ndvi_moy").isNotNull().cast("int")).alias("remplis"),
                      F.sum(F.col("comble").cast("int")).alias("combles"))
                 .groupBy("campagne").agg(F.count("*").alias("profils"),
                                          F.sum((F.col("remplis") == 36).cast("int")).alias("complets"),
                                          F.avg("combles").alias("combles_moyens"))
                 .orderBy("campagne"))
    campagnes.show(20, truncate=False)
    consigner("ndvi", dict(
        bronze_lignes=raw.count(), silver_lignes=silver.count(), silver_valides=silver.where("ndvi IS NOT NULL").count(),
        dates=silver.select("date").distinct().count(),
        jours_parcelle=spark.read.parquet(root + "/gold/ndvi_jour").count(),
        campagnes=[r.asDict() for r in campagnes.collect()], duree_s=round(perf_counter() - started, 1)))


def benchmark(spark, root):
    results = {}
    queries = {
        "LST octobre 2026": (
            spark.read.schema(LST_SCHEMA).option("header", True).csv(root + "/bronze/lst")
            .where("zone='Z6' AND date >= '2026-10-01' AND date < '2026-11-01' AND lst_c IS NOT NULL"),
            spark.read.parquet(root + "/silver/lst").where("zone='Z6' AND annee=2026 AND mois=10"), "lst_c"),
        "NDVI Z6-0042 mars 2026": (
            spark.read.schema(NDVI_SCHEMA).option("header", True).csv(root + "/bronze/ndvi")
            .where("num_parcelle='Z6-0042' AND date >= '2026-03-01' AND date < '2026-04-01' AND ndvi > -9999"),
            spark.read.parquet(root + "/silver/ndvi")
            .where("zone='Z6' AND annee=2026 AND mois=3 AND num_parcelle='Z6-0042' AND ndvi IS NOT NULL"), "ndvi"),
    }
    for name, (csv_frame, parquet_frame, column) in queries.items():
        for label, frame in (("CSV bronze", csv_frame), ("Parquet silver", parquet_frame)):
            samples = []
            for _ in range(3):
                start = perf_counter()
                row = frame.agg(F.count("*").alias("n"), F.avg(column).alias("moyenne")).first()
                samples.append(round((perf_counter() - start) * 1000))
            results[f"{name} | {label}"] = dict(ms=samples, n=row.n, moyenne=row.moyenne)
            print(name, "|", label, samples, "ms", row.asDict(), flush=True)
            # Plan physique : filtres de partition (élagage annee/mois) et filtres poussés au lecteur
            compte = frame.agg(F.count("*"))
            plan = spark._jvm.PythonSQLUtils.explainString(compte._jdf.queryExecution(), "formatted")
            if label.startswith("Parquet"):
                print(plan, flush=True)
            results[f"{name} | {label}"]["plan"] = [
                ligne.strip() for ligne in plan.splitlines()
                if re.search(r"PartitionFilters|PushedFilters|Location|Format", ligne)]
    print(json.dumps(results, ensure_ascii=False, indent=1))
    consigner("benchmark", results)


def main():
    parser = argparse.ArgumentParser()
    for flag in ("lst", "geostat", "ndvi", "benchmark"):
        parser.add_argument("--" + flag, action="store_true")
    args = parser.parse_args()
    root = os.environ.get("HDFS_ROOT", "file:///projet/data/lake")
    spark = (SparkSession.builder.appName("AgriData-Z6-Lac")
             .config("spark.sql.session.timeZone", "UTC")
             .config("spark.sql.shuffle.partitions", os.environ.get("SPARK_PARTITIONS", "16"))
             .config("spark.sql.execution.arrow.pyspark.enabled", "true")
             .getOrCreate())
    spark.sparkContext.setLogLevel("WARN")
    try:
        if args.lst:
            lst(spark, root)
        if args.geostat:
            geostat(spark, root)
        if args.ndvi:
            ndvi(spark, root)
        if args.benchmark:
            benchmark(spark, root)
    finally:
        spark.stop()


if __name__ == "__main__":
    main()
