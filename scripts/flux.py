"""M3 et M5 : Spark Structured Streaming sur le topic capteurs.mesures.

Deux requêtes sur le même flux Kafka :
1. « brut », sans watermark, toutes les 2 s (foreachBatch) :
   - Cassandra agri.mesures_parcelle_jour : lots UNLOGGED par partition (num_parcelle, jour).
     La clé primaire (partition, ts, capteur) rend l'écriture idempotente : un doublon réécrit
     la même cellule, un message en retard prend sa place dans la partition du jour ;
   - Valkey : dernière valeur de chaque capteur (hash capteur:last:{num}, annexe H), horloge du flux ;
   - alertes à transition d'état, en temps événementiel : gel (air < 0 °C pendant 120 minutes
     consécutives), stress hydrique (humidité sous le seuil de la culture), capteur muet
     (aucun message pendant 30 min). Identifiant d'alerte déterministe : jamais deux fois la même.
   Publication dans le topic Kafka alertes et sur le canal pub/sub Valkey alertes (SSE de F8).
2. « agrégée » : watermark de 10 min, dropDuplicatesWithinWatermark(id_message), fenêtres de
   5 min -> TimescaleDB capteurs_5min, fenêtres de 1 h -> HDFS gold/capteurs_1h (Parquet).
Compteurs de qualité dans le hash Valkey qualite:flux.
"""
import argparse
from datetime import datetime, timezone
import json
import os
import threading
import time
from uuid import NAMESPACE_URL, uuid5

import pyspark
from pyspark.sql import SparkSession, Window, functions as F

SCHEMA = ("version_schema INT, num_parcelle STRING, capteur STRING, ts TIMESTAMP, valeur DOUBLE, "
          "unite STRING, id_message STRING")
RANGES = {"t_air": (-30, 55), "t_sol": (-20, 75), "hum_sol": (0, 100), "pluie": (0, 10)}
# Seuils de démonstration (teneur en eau volumique, %) : réserve facilement utilisable épuisée.
SEUILS = {"Olivier": 10, "Agrumes": 16, "Maraîchage": 18, "Luzerne": 17, "Maïs": 17, "Blé dur": 14,
          "Blé tendre": 14, "Orge": 13, "Betterave sucrière": 17}
GEL_MINUTES, MUET_MINUTES = 120, 30
REFERENTIEL = os.path.join(os.path.dirname(__file__), "..", "application/static/data/parcelles_z6.geojson")
LAST = """local field, epoch, value, iso = ARGV[1], tonumber(ARGV[2]), ARGV[3], ARGV[4]
local old = tonumber(redis.call('HGET', KEYS[1], field .. '_epoch') or '-1')
if epoch > old then
  redis.call('HSET', KEYS[1], field, value, field .. '_epoch', ARGV[2])
  local newest = tonumber(redis.call('HGET', KEYS[1], 'epoch') or '-1')
  if epoch > newest then redis.call('HSET', KEYS[1], 'ts', iso, 'epoch', ARGV[2]) end
  return old
end
return -2"""


def cultures():
    try:
        with open(REFERENTIEL, encoding="utf-8") as f:
            return {x["properties"]["num_parcelle"]: x["properties"]["culture"] for x in json.load(f)["features"]}
    except OSError:
        return {}


def write_cassandra(rows):
    from collections import defaultdict
    from cassandra.cluster import Cluster, NoHostAvailable
    from cassandra.concurrent import execute_concurrent
    from cassandra.query import BatchStatement, BatchType
    # Une connexion par partition et par lot. Sous la charge du rattrapage (17 M de lignes), le nœud unique
    # répondait trop lentement à la connexion de contrôle (5 s par défaut) : NoHostAvailable, puis
    # redémarrage du job. Délais de 30 s, pas de lecture du schéma ni de l'anneau (inutiles pour écrire),
    # protocole v5 sans négociation, et quelques reprises avant d'abandonner le lot.
    for essai in range(5):
        cluster = Cluster([os.environ.get("CASSANDRA_HOST", "cassandra")], protocol_version=5, connect_timeout=30,
                          control_connection_timeout=30, schema_metadata_enabled=False, token_metadata_enabled=False)
        try:
            session = cluster.connect("agri")
            break
        except NoHostAvailable:
            cluster.shutdown()
            if essai == 4:
                raise
            time.sleep(5 * (essai + 1))
    session.default_timeout = 60
    insert = session.prepare("INSERT INTO mesures_parcelle_jour (num_parcelle,jour,ts,capteur,valeur,qualite) "
                             "VALUES (?,?,?,?,?,?)")
    groups = defaultdict(list)
    for r in rows:
        groups[(r.num_parcelle, r.ts.date())].append((r.num_parcelle, r.ts.date(), r.ts, r.capteur, r.valeur, r.qualite))
    statements = []
    for values in groups.values():
        for start in range(0, len(values), 80):
            batch = BatchStatement(batch_type=BatchType.UNLOGGED)
            for v in values[start:start + 80]:
                batch.add(insert, v)
            statements.append((batch, ()))
    # Saturé, le nœud cesse de lire le socket (contre-pression du protocole natif) : le pilote répond
    # « Connection is overloaded » pour les requêtes suivantes. Les INSERT étant idempotents (même clé, mêmes
    # valeurs), les lots refusés sont renvoyés après une pause croissante, avec moins de requêtes en vol.
    try:
        for start in range(0, len(statements), 400):
            restants, concurrence = statements[start:start + 400], 16
            for essai in range(8):
                resultats = execute_concurrent(session, restants, concurrency=concurrence, raise_on_first_error=False)
                echecs = [(s, r) for s, (ok, r) in zip(restants, resultats) if not ok]
                if not echecs:
                    break
                if essai == 7:
                    raise echecs[0][1]
                restants, concurrence = [s for s, _ in echecs], 4
                time.sleep(min(2 ** (essai + 1), 30))
    finally:
        cluster.shutdown()


def realtime(frame, batch_id):
    import redis
    from confluent_kafka import Producer
    cache = redis.Redis.from_url(os.environ["VALKEY_URL"], decode_responses=True)
    frame = frame.persist()
    stats = frame.agg(F.count("*").alias("n"), F.sum((F.col("qualite") == "hors_plage").cast("int")).alias("hp"),
                      F.sum((F.col("qualite") == "rejet").cast("int")).alias("rejet"), F.max("ts").alias("horloge")).first()
    if not stats.n:
        frame.unpersist()
        return
    started = time.perf_counter()
    if os.environ.get("USE_CASSANDRA", "1") == "1":
        frame.where("qualite <> 'rejet'").repartition(4, "num_parcelle").foreachPartition(write_cassandra)
    cassandra_s = time.perf_counter() - started
    ok = frame.where("qualite = 'ok'")
    latest = (ok.groupBy("num_parcelle", "capteur")
              .agg(F.max_by("valeur", "ts").alias("valeur"), F.max("ts").alias("ts")).collect())
    series = (ok.where("capteur IN ('t_air','hum_sol')")
              .select("num_parcelle", "capteur", "valeur", (F.unix_timestamp("ts") / 60).cast("long").alias("minute"))
              .dropDuplicates(["num_parcelle", "capteur", "minute"]).collect())
    gaps = (frame.where("qualite <> 'rejet'").select("num_parcelle", "capteur", "ts").distinct()
            .withColumn("avant", F.lag("ts").over(Window.partitionBy("num_parcelle", "capteur").orderBy("ts")))
            .groupBy("num_parcelle", "capteur").agg(F.min("ts").alias("premier"), F.max("ts").alias("dernier"),
                                                    F.collect_list(F.when((F.unix_timestamp("ts") - F.unix_timestamp("avant"))
                                                                          >= MUET_MINUTES * 60,
                                                                          F.struct("avant", "ts"))).alias("trous"))
            .collect())
    frame.unpersist()
    broker = Producer({"bootstrap.servers": os.environ["KAFKA_BOOTSTRAP"], "enable.idempotence": True, "acks": "all"})
    published = []

    def alert(kind, num, ts, **detail):
        stamp = ts.replace(tzinfo=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        ident = str(uuid5(NAMESPACE_URL, f"{num}:{kind}:{detail.get('capteur', '')}:{detail.pop('cle', stamp)}"))
        if not cache.set(f"alerte:vue:{ident}", 1, nx=True, ex=7 * 86400):
            return
        event = json.dumps(dict(version_schema=1, type=kind, num_parcelle=num, ts=stamp, id_message=ident,
                                detecte_le=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"), **detail),
                           ensure_ascii=False)
        broker.produce("alertes", key=num, value=event)
        cache.publish("alertes", event)
        cache.lpush("alertes:recentes", event)
        cache.ltrim("alertes:recentes", 0, 199)
        published.append(kind)

    clock = stats.horloge.replace(tzinfo=timezone.utc)
    with cache.pipeline() as pipe:
        for r in latest:
            ts = r.ts.replace(tzinfo=timezone.utc)
            pipe.eval(LAST, 1, f"capteur:last:{r.num_parcelle}", r.capteur, int(ts.timestamp()),
                      round(r.valeur, 3), ts.strftime("%Y-%m-%dT%H:%M:%SZ"))
        pipe.execute()
    previous_clock = float(cache.get("flux:horloge") or 0)
    if clock.timestamp() > previous_clock:
        cache.set("flux:horloge", clock.timestamp())
    clock_epoch = max(clock.timestamp(), previous_clock)
    # Gel : minutes froides dans un ensemble trié par parcelle ; une minute tiède en sort.
    by_parcel = {}
    for r in series:
        if r.capteur == "t_air":
            by_parcel.setdefault(r.num_parcelle, ([], []))[0 if r.valeur < 0 else 1].append(r.minute)
    for num, (cold, warm) in by_parcel.items():
        key = f"gel:minutes:{num}"
        if cold:
            cache.zadd(key, {str(m): m for m in cold})
        if warm:
            cache.zrem(key, *map(str, warm))
        cache.zremrangebyscore(key, "-inf", clock_epoch // 60 - 6 * 60)
        if not cold:
            continue
        minutes = sorted(int(m) for m in cache.zrangebyscore(key, min(cold) - GEL_MINUTES, max(cold)))
        run_start = None
        for i, m in enumerate(minutes):
            if i == 0 or m != minutes[i - 1] + 1:
                run_start = m
            if m - run_start + 1 >= GEL_MINUTES:
                alert("gel", num, datetime.fromtimestamp(m * 60, timezone.utc).replace(tzinfo=None),
                      cle=str(run_start), debut_froid=datetime.fromtimestamp(run_start * 60, timezone.utc).isoformat())
    # Stress hydrique : transition sous le seuil de la culture, hystérésis de 1 point.
    crops = cultures()
    for num in sorted({r.num_parcelle for r in series if r.capteur == "hum_sol"}):
        threshold = SEUILS.get(crops.get(num, "Autre"))
        if threshold is None:
            continue
        state = cache.hgetall(f"stress:{num}")
        etat, last = int(state.get("etat", 0)), int(state.get("minute", 0))
        for r in sorted((r for r in series if r.num_parcelle == num and r.capteur == "hum_sol"), key=lambda r: r.minute):
            if r.minute <= last:
                continue
            last = r.minute
            if not etat and r.valeur < threshold:
                etat = 1
                alert("stress_hydrique", num, datetime.fromtimestamp(r.minute * 60, timezone.utc).replace(tzinfo=None),
                      culture=crops.get(num), seuil=threshold, valeur=r.valeur)
            elif etat and r.valeur >= threshold + 1:
                etat = 0
        cache.hset(f"stress:{num}", mapping=dict(etat=etat, minute=last))
    # Capteur muet : trou d'au moins 30 min entre deux messages (dans le lot ou depuis le lot précédent),
    # ou silence en cours par rapport à l'horloge du flux.
    for r in gaps:
        stored = cache.hget(f"capteur:vu:{r.num_parcelle}", r.capteur)
        holes = [(h.avant, h.ts) for h in r.trous if h is not None]
        if stored and r.premier.replace(tzinfo=timezone.utc).timestamp() - float(stored) >= MUET_MINUTES * 60:
            holes.append((datetime.fromtimestamp(float(stored), timezone.utc).replace(tzinfo=None), r.premier))
        for before, after in holes:
            alert("capteur_muet", r.num_parcelle, before, capteur=r.capteur,
                  cle=before.strftime("%Y-%m-%dT%H:%M:%SZ"),
                  silence_min=round((after - before).total_seconds() / 60))
        seen = r.dernier.replace(tzinfo=timezone.utc).timestamp()
        if not stored or seen > float(stored):
            cache.hset(f"capteur:vu:{r.num_parcelle}", r.capteur, seen)
    for key in cache.scan_iter("capteur:vu:*", count=200):
        num = key.split(":")[-1]
        for sensor, seen in cache.hgetall(key).items():
            if clock_epoch - float(seen) >= MUET_MINUTES * 60:
                before = datetime.fromtimestamp(float(seen), timezone.utc)
                alert("capteur_muet", num, before.replace(tzinfo=None), capteur=sensor,
                      cle=before.strftime("%Y-%m-%dT%H:%M:%SZ"), en_cours=True)
    if broker.flush(15):
        raise RuntimeError("Alertes Kafka non confirmées")
    with cache.pipeline() as pipe:
        pipe.hincrby("qualite:flux", "messages_lus", stats.n)
        pipe.hincrby("qualite:flux", "hors_plage", stats.hp or 0)
        pipe.hincrby("qualite:flux", "rejets_schema", stats.rejet or 0)
        for kind in published:
            pipe.hincrby("qualite:flux", "alertes_" + kind, 1)
        pipe.hset("flux:dernier_lot", mapping=dict(lot=batch_id, lignes=stats.n, cassandra_s=round(cassandra_s, 2),
                                                   duree_s=round(time.perf_counter() - started, 2),
                                                   horloge=clock.isoformat()))
        pipe.execute()
    cache.close()


def save_windows(frame, batch_id):
    def write(rows):
        import psycopg2
        from psycopg2 import errors
        from psycopg2.extras import execute_values
        # Clés triées : deux tâches qui touchent le même bloc verrouillent leurs lignes dans le même ordre.
        data = sorted(((r.debut.replace(tzinfo=timezone.utc), r.num_parcelle, r.capteur, r.moy, r.mini, r.maxi, r.n)
                       for r in rows), key=lambda v: v[:3])
        if not data:
            return
        for essai in range(6):
            try:
                with psycopg2.connect(os.environ["TIMESCALE_DSN"]) as conn, conn.cursor() as cur:
                    # Pendant un rattrapage, une fenêtre peut tomber dans un bloc déjà compressé (politique de
                    # 7 jours, démonstration M5) : TimescaleDB le décompresse pour l'upsert, sans plafond de lignes.
                    cur.execute("SET timescaledb.max_tuples_decompressed_per_dml_transaction = 0")
                    execute_values(cur, """INSERT INTO capteurs_5min (time,num_parcelle,capteur,moy,mini,maxi,n) VALUES %s
                        ON CONFLICT (time,num_parcelle,capteur) DO UPDATE SET moy=excluded.moy, mini=excluded.mini,
                        maxi=excluded.maxi, n=excluded.n""", data, page_size=2000)
                return
            except (errors.DeadlockDetected, errors.SerializationFailure):
                if essai == 5:
                    raise
                time.sleep(1 + 2 * essai)
    frame.foreachPartition(write)


def monitor(queries):
    """Relève les métriques Spark (lignes écartées par le watermark, doublons) dans Valkey."""
    import redis
    cache = redis.Redis.from_url(os.environ["VALKEY_URL"], decode_responses=True)
    seen = set()
    while any(q.isActive for q in queries):
        for q in queries:
            for p in q.recentProgress:
                key = (q.name, p["batchId"])
                if key in seen:
                    continue
                seen.add(key)
                for op in p.get("stateOperators", []):
                    cache.hincrby("qualite:flux", f"{q.name}_tardifs_ecartes", op.get("numRowsDroppedByWatermark", 0))
                    custom = op.get("customMetrics", {})
                    if "numDroppedDuplicateRows" in custom:
                        cache.hincrby("qualite:flux", f"{q.name}_doublons_ecartes", custom["numDroppedDuplicateRows"])
                cache.hset("flux:debit", q.name, json.dumps(dict(lot=p["batchId"], lignes=p["numInputRows"],
                                                                 lignes_s=p.get("processedRowsPerSecond"))))
        time.sleep(5)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--offset", default="earliest", choices=["earliest", "latest"])
    parser.add_argument("--max-offsets", type=int, default=300000, help="Messages Kafka par micro-lot")
    parser.add_argument("--sans-agregats", action="store_true")
    args = parser.parse_args()
    root = os.environ.get("HDFS_ROOT", "file:///projet/data/lake")
    checkpoint = os.environ.get("CHECKPOINTS", root + "/checkpoints")
    spark = (SparkSession.builder.appName("AgriData-Z6-Flux")
             .config("spark.sql.session.timeZone", "UTC")
             .config("spark.sql.shuffle.partitions", "8")
             .config("spark.jars.packages", f"org.apache.spark:spark-sql-kafka-0-10_2.12:{pyspark.__version__}")
             .config("spark.jars.ivy", os.environ.get("IVY_DIR", "/projet/data/ivy"))
             .getOrCreate())
    spark.sparkContext.setLogLevel("WARN")
    source = (spark.readStream.format("kafka").option("kafka.bootstrap.servers", os.environ["KAFKA_BOOTSTRAP"])
              .option("subscribe", "capteurs.mesures").option("startingOffsets", args.offset)
              .option("maxOffsetsPerTrigger", args.max_offsets).option("failOnDataLoss", "false").load())
    parsed = (source.select(F.from_json(F.col("value").cast("string"), SCHEMA).alias("e")).select("e.*")
              .where("num_parcelle LIKE 'Z6-%'"))
    valid = ("version_schema = 1 AND ts IS NOT NULL AND valeur IS NOT NULL AND id_message IS NOT NULL "
             "AND num_parcelle RLIKE '^Z6-[0-9]{4}$' AND capteur IN ('t_air','t_sol','hum_sol','pluie')")
    in_range = " OR ".join(f"(capteur='{k}' AND valeur BETWEEN {a} AND {b})" for k, (a, b) in RANGES.items())
    checked = parsed.withColumn("qualite", F.when(~F.expr(valid), "rejet")
                                .when(F.expr(in_range), "ok").otherwise("hors_plage"))
    queries = [checked.writeStream.queryName("brut").option("checkpointLocation", checkpoint + "/brut")
               .trigger(processingTime="2 seconds").foreachBatch(realtime).start()]
    if not args.sans_agregats:
        clean = (checked.where("qualite = 'ok'").withWatermark("ts", "10 minutes")
                 .dropDuplicatesWithinWatermark(["id_message"]))
        for duration, name in (("5 minutes", "fenetres_5min"), ("1 hour", "fenetres_1h")):
            windows = (clean.groupBy(F.window("ts", duration), "num_parcelle", "capteur")
                       .agg(F.avg("valeur").alias("moy"), F.min("valeur").alias("mini"),
                            F.max("valeur").alias("maxi"), F.count("*").alias("n"))
                       .select(F.col("window.start").alias("debut"), "num_parcelle", "capteur", "moy", "mini", "maxi", "n"))
            writer = (windows.writeStream.queryName(name).outputMode("append")
                      .option("checkpointLocation", checkpoint + "/" + name).trigger(processingTime="10 seconds"))
            if name == "fenetres_5min":
                queries.append(writer.foreachBatch(save_windows).start())
            else:
                queries.append(writer.format("parquet").option("path", root + "/gold/capteurs_1h").start())
    threading.Thread(target=monitor, args=(queries,), daemon=True).start()
    spark.streams.awaitAnyTermination()


if __name__ == "__main__":
    main()
