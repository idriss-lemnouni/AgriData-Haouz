"""Audit qualité du flux capteurs : défauts injectés par le simulateur contre défauts détectés.

Lecture par lots du topic capteurs.mesures (du premier au dernier offset) et du manifeste
data/gold/defauts_injectes.json. Règles de détection, sans connaître le manifeste :
- doublon : id_message reçu plus d'une fois (la première occurrence est l'originale) ;
- retard : dans l'ordre d'arrivée d'une parcelle (offset Kafka), ts antérieur d'au moins 1 min
  au ts maximal déjà reçu (un message retardé de d minutes arrive avec d - 1 minutes de décalage) ; au-delà de 10 min (watermark), le message est perdu pour les fenêtres ;
- hors plage : valeur hors des plages physiques du capteur ;
- pic : écart de plus de 6 °C à la moyenne des mesures du même capteur dans +-10 min ;
- panne : trou d'au moins 30 min dans la série d'un capteur.
Résultat : précision et rappel par type de défaut, dans data/gold/qualite.json.
"""
from datetime import datetime, timedelta
import json
import os
from time import perf_counter

import pyspark
from pyspark import StorageLevel
from pyspark.sql import SparkSession, Window, functions as F

from acquerir import ROOT

SCHEMA = ("version_schema INT, num_parcelle STRING, capteur STRING, ts TIMESTAMP, valeur DOUBLE, "
          "unite STRING, id_message STRING")
RANGES = {"t_air": (-30, 55), "t_sol": (-20, 75), "hum_sol": (0, 100), "pluie": (0, 10)}


def score(detected, injected):
    detected, injected = set(detected), set(injected)
    hit = len(detected & injected)
    return dict(injectes=len(injected), detectes=len(detected), communs=hit,
                precision=round(hit / len(detected), 4) if detected else None,
                rappel=round(hit / len(injected), 4) if injected else None)


def main():
    started = perf_counter()
    manifest = json.loads((ROOT / "data/gold/defauts_injectes.json").read_text(encoding="utf-8"))
    begin = datetime.fromisoformat(manifest["debut"]).replace(tzinfo=None)
    spark = (SparkSession.builder.appName("AgriData-Z6-Qualite")
             .config("spark.sql.session.timeZone", "UTC").config("spark.sql.shuffle.partitions", "48")
             .config("spark.jars.packages", f"org.apache.spark:spark-sql-kafka-0-10_2.12:{pyspark.__version__}")
             .config("spark.jars.ivy", os.environ.get("IVY_DIR", "/projet/data/ivy")).getOrCreate())
    spark.sparkContext.setLogLevel("WARN")
    raw = (spark.read.format("kafka").option("kafka.bootstrap.servers", os.environ["KAFKA_BOOTSTRAP"])
           .option("subscribe", "capteurs.mesures").option("startingOffsets", "earliest")
           .option("endingOffsets", "latest").load())
    rows = (raw.select("partition", "offset", F.from_json(F.col("value").cast("string"), SCHEMA).alias("e"))
            .select("partition", "offset", "e.*").where("num_parcelle LIKE 'Z6-%'")
            .where(F.col("ts").between(F.lit(begin), F.lit(begin + timedelta(minutes=manifest["minutes"] + 60))))
            # 17 M de lignes relues par sept actions : cache sur disque, pas dans le tas du driver (VM de 8 Go
            # partagée avec Kafka, HDFS et TimescaleDB ; un cache en mémoire la faisait swapper).
            .persist(StorageLevel.DISK_ONLY))
    total = rows.count()
    rejected = rows.where("version_schema IS NULL OR version_schema <> 1 OR id_message IS NULL").count()
    order = Window.partitionBy("id_message").orderBy("partition", "offset")
    ranked = rows.withColumn("rang", F.row_number().over(order))
    duplicates = [r.id_message for r in ranked.where("rang > 1").select("id_message").distinct().collect()]
    first = ranked.where("rang = 1")
    arrival = Window.partitionBy("num_parcelle").orderBy("partition", "offset").rowsBetween(Window.unboundedPreceding, -1)
    lateness = first.withColumn("retard_s", F.unix_timestamp(F.max("ts").over(arrival)) - F.unix_timestamp("ts"))
    late = lateness.where("retard_s >= 60").select("id_message", "retard_s").collect()
    in_range = " OR ".join(f"(capteur='{k}' AND valeur BETWEEN {a} AND {b})" for k, (a, b) in RANGES.items())
    out_of_range = [r.id_message for r in first.where(f"NOT ({in_range})").select("id_message").collect()]
    temps = first.where(f"capteur IN ('t_air','t_sol') AND ({in_range})").withColumn("t", F.unix_timestamp("ts"))
    near = Window.partitionBy("num_parcelle", "capteur").orderBy("t").rangeBetween(-600, 600)
    spikes = [r.id_message for r in temps.withColumn("somme", F.sum("valeur").over(near))
              .withColumn("n", F.count("*").over(near))
              .withColumn("voisins", (F.col("somme") - F.col("valeur")) / (F.col("n") - 1))
              .where("n > 3 AND abs(valeur - voisins) > 6").select("id_message").collect()]
    series = first.select("num_parcelle", "capteur", "ts").distinct()
    step = Window.partitionBy("num_parcelle", "capteur").orderBy("ts")
    gaps = (series.withColumn("avant", F.lag("ts").over(step))
            .where((F.unix_timestamp("ts") - F.unix_timestamp("avant")) >= 1800).collect())
    detected_gaps = {(g.num_parcelle, g.capteur, g.avant, g.ts) for g in gaps}
    matched = 0
    for num, sensor, begin, end in manifest["pannes"]:
        b = begin[:19].replace("T", " ")
        e = end[:19].replace("T", " ")
        if any(n == num and s == sensor and str(a)[:19] < b and str(c)[:19] >= e for n, s, a, c in detected_gaps):
            matched += 1
    late_short = [i for i, s in ((r.id_message, r.retard_s) for r in late) if s <= 600]
    late_long = [i for i, s in ((r.id_message, r.retard_s) for r in late) if s > 600]
    report = dict(
        messages=total, rejets_schema=rejected, duree_s=None,
        doublon=score(duplicates, manifest["doublon"]),
        retard=score(late_short, [i for i, _ in manifest["retard"]]),
        retard_long=score(late_long, [i for i, _ in manifest["retard_long"]]),
        hors_plage=score(out_of_range, manifest["hors_plage"]),
        pic=score(spikes, manifest["pic"]),
        panne=dict(injectees=len(manifest["pannes"]), detectees=len(detected_gaps), retrouvees=matched,
                   rappel=round(matched / len(manifest["pannes"]), 4) if manifest["pannes"] else None,
                   precision=round(matched / len(detected_gaps), 4) if detected_gaps else None))
    report["duree_s"] = round(perf_counter() - started, 1)
    (ROOT / "data/gold/qualite.json").write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"{total} messages lus, {rejected} rejets de schéma, {report['duree_s']} s")
    for kind in ("doublon", "retard", "retard_long", "hors_plage", "pic", "panne"):
        print(f"{kind:<12} {report[kind]}")
    spark.stop()


if __name__ == "__main__":
    main()
