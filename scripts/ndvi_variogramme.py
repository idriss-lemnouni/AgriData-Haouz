"""M4 : semi-variogramme expérimental au pixel NDVI (10 m) de la zone, par jointure Spark.

Tous les pixels valides des 100 parcelles à une date (environ 25 000) sont rangés dans des
cellules carrées de côté égal à la distance maximale. Chaque pixel n'est comparé qu'aux pixels
de sa cellule et des 8 cellules voisines : toutes les paires à moins de --max-m sont trouvées,
aucune paire plus lointaine n'est générée. Les paires sont comptées une seule fois (ordre x, y).
Avec --max-m 25000, la jointure couvre toutes les paires de la zone (environ 300 M).
"""
import argparse
import json
import os
from time import perf_counter

from pyspark.sql import SparkSession, functions as F

from acquerir import ROOT


def main():
    p = argparse.ArgumentParser()
    p.add_argument("date", help="Date d'acquisition AAAA-MM-JJ")
    p.add_argument("--max-m", type=float, default=5000, help="Distance maximale des paires (m)")
    p.add_argument("--pas-m", type=float, default=100, help="Largeur des classes de distance (m)")
    args = p.parse_args()
    if args.pas_m < 10 or args.max_m < 2 * args.pas_m:
        p.error("Classes d'au moins 10 m et distance maximale d'au moins deux classes.")
    root = os.environ.get("HDFS_ROOT", "file:///projet/data/lake")
    spark = (SparkSession.builder.appName("AgriData-Z6-Variogramme-NDVI")
             .config("spark.sql.shuffle.partitions", os.environ.get("SPARK_PARTITIONS", "16")).getOrCreate())
    spark.sparkContext.setLogLevel("WARN")
    year, month = int(args.date[:4]), int(args.date[5:7])
    pixels = (spark.read.parquet(root + "/silver/ndvi")
              .where((F.col("zone") == "Z6") & (F.col("annee") == year) & (F.col("mois") == month)
                     & (F.col("date") == args.date) & F.col("ndvi").isNotNull())
              .select("x", "y", F.col("ndvi").alias("z"))
              .withColumn("i", F.floor(F.col("x") / args.max_m)).withColumn("j", F.floor(F.col("y") / args.max_m))
              .cache())
    count = pixels.count()
    if not count:
        raise SystemExit(f"Aucun pixel valide le {args.date}.")
    offsets = spark.createDataFrame([(a, b) for a in (-1, 0, 1) for b in (-1, 0, 1)], ["di", "dj"])
    left = (pixels.crossJoin(F.broadcast(offsets))
            .select(F.col("x").alias("ax"), F.col("y").alias("ay"), F.col("z").alias("az"),
                    (F.col("i") + F.col("di")).alias("i"), (F.col("j") + F.col("dj")).alias("j")))
    pairs = (left.join(pixels, ["i", "j"])
             .where((F.col("ax") < F.col("x")) | ((F.col("ax") == F.col("x")) & (F.col("ay") < F.col("y"))))
             .withColumn("h", F.hypot(F.col("x") - F.col("ax"), F.col("y") - F.col("ay")))
             .where(F.col("h") <= args.max_m)
             .withColumn("classe_m", F.floor(F.col("h") / args.pas_m) * args.pas_m))
    started = perf_counter()
    result = (pairs.groupBy("classe_m")
              .agg(F.count("*").alias("paires"), F.avg("h").alias("distance_m"),
                   (.5 * F.avg(F.pow(F.col("az") - F.col("z"), 2))).alias("gamma"))
              .orderBy("classe_m").cache())
    rows = result.collect()
    elapsed = perf_counter() - started
    total = sum(r.paires for r in rows)
    print(f"{args.date} : {count} pixels, {total:,} paires <= {args.max_m:.0f} m, {elapsed:.1f} s".replace(",", " "))
    for r in rows[:15]:
        print(f"{r.classe_m:>7.0f} m  {r.paires:>12,}  h={r.distance_m:8.1f}  gamma={r.gamma:.5f}".replace(",", " "))
    result.write.mode("overwrite").parquet(f"{root}/gold/ndvi_variogramme/date={args.date}")
    resume = ROOT / "data/gold/lac.json"           # même fichier de résumés que lac.py
    data = json.loads(resume.read_text(encoding="utf-8")) if resume.exists() else {}
    data["ndvi_variogramme"] = dict(date=args.date, pixels=count, paires=total, max_m=args.max_m, pas_m=args.pas_m,
                                    duree_s=round(elapsed, 1),
                                    classes=[dict(classe_m=r.classe_m, paires=r.paires, distance_m=round(r.distance_m, 1),
                                                  gamma=round(r.gamma, 6)) for r in rows])
    resume.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    spark.stop()


if __name__ == "__main__":
    main()
