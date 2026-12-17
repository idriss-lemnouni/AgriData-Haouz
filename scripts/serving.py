"""Couche de service : publie le gold du lac dans TimescaleDB, Valkey et Qdrant.

  --stores      TimescaleDB/PostGIS : parcelles et cellules ERA5 (géométries), indices_parcelle
                (NDVI + LST fusionnée), variogrammes (M4), meteo_horaire (bronze ERA5-Land 2019-2026
                lu dans HDFS) puis rafraîchissement de meteo_1j ; Valkey parcelles:geo et parcelles:cultures ;
                copie locale data/gold/series_satellite.json (repli de F9 quand la pile est arrêtée).
  --phenologie  Qdrant : un point par parcelle et par campagne complète (36 composites NDVI de
                10 jours, septembre à août), puis contrôle de la culture déclarée par vote des 10
                plus proches profils déclarés (Euclid). Résultat dans Valkey phenologie:suspectes.
  --extraits    après le passage du flux : copie data/gold/capteurs_extrait.json de la réponse F8
                (Valkey capteur:last + 24 h de capteurs_5min) pour chaque parcelle, repli de
                /api/capteurs quand la pile est arrêtée.
Les lectures du lac passent par Spark (HDFS_ROOT) ; les volumes publiés sont petits.
"""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
import os
from time import perf_counter

import psycopg2
from psycopg2.extras import execute_values
import redis
import requests
from shapely.geometry import shape

from acquerir import ROOT

GEOJSON = ROOT / "application/static/data/parcelles_z6.geojson"
QDRANT = os.environ.get("QDRANT_URL", "http://qdrant:6333") + "/collections/phenologie"
CAPTEURS = ("t_air", "t_sol", "hum_sol", "pluie")


def register():
    return {f["properties"]["num_parcelle"]: f for f in json.loads(GEOJSON.read_text(encoding="utf-8"))["features"]}


def spark_session():
    from pyspark.sql import SparkSession
    spark = (SparkSession.builder.appName("AgriData-Z6-Serving").config("spark.sql.session.timeZone", "UTC")
             .getOrCreate())
    spark.sparkContext.setLogLevel("WARN")
    return spark


def point_id(num, campaign):
    """Identifiant entier (annexe G) unique dans le cluster commun : zone, numéro, année de début."""
    zone, serial = num.split("-")
    return int(f"{int(zone[1:])}{int(serial):04d}{int(campaign[:4])}")


def load_timescale(spark, root, fields):
    from pyspark.sql import functions as F
    ndvi = spark.read.parquet(root + "/gold/ndvi_jour").select("zone", "num_parcelle", "date", "ndvi_moy", "ndvi_std",
                                                               "part_valide")
    lst = spark.read.parquet(root + "/gold/lst_parcelles").select("zone", "num_parcelle", "date", "lst_c", "source_lst")
    rows = ndvi.join(lst, ["zone", "num_parcelle", "date"], "full").orderBy("date").collect()
    vario = (spark.read.parquet(root + "/gold/variogrammes")
             .select("date", "zone", "modele", "methode", "grain", "pepite", "palier", "portee_m", "pente", "rmse",
                     "rmse_std", "rmse_blocs", "rmse_std_blocs", "admissible", "rang", "retenu", "me", "n_obs",
                     F.col("valeurs").isNotNull().alias("cartographiable")).collect())
    culture = {n: f["properties"]["culture"] for n, f in fields.items()}
    era5 = (spark.read.option("header", True)
            .schema("zone STRING, cellule STRING, lat DOUBLE, lon DOUBLE, altitude_m DOUBLE, time TIMESTAMP, "
                    "t2m DOUBLE, tsol DOUBLE, hsol DOUBLE, pluie DOUBLE")
            .csv(root + "/bronze/era5"))
    cells = era5.select("zone", "cellule", "lat", "lon", "altitude_m").dropDuplicates(["zone", "cellule"]).collect()
    started = perf_counter()
    with psycopg2.connect(os.environ["TIMESCALE_DSN"]) as conn, conn.cursor() as cur:
        execute_values(cur, """INSERT INTO parcelles (num_parcelle, zone, culture, superficie_ha, geom, centre)
            VALUES %s ON CONFLICT (num_parcelle) DO UPDATE SET culture = excluded.culture,
            superficie_ha = excluded.superficie_ha, geom = excluded.geom, centre = excluded.centre""",
                       [(n, "Z6", f["properties"]["culture"], f["properties"]["superficie_ha"],
                         json.dumps(f["geometry"]), json.dumps(f["geometry"])) for n, f in fields.items()],
                       template="(%s, %s, %s, %s, ST_Multi(ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326)), "
                                "ST_PointOnSurface(ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326)))")
        execute_values(cur, """INSERT INTO meteo_cellules (zone, cellule, altitude_m, geom) VALUES %s
            ON CONFLICT (zone, cellule) DO UPDATE SET altitude_m = excluded.altitude_m, geom = excluded.geom""",
                       [(c.zone, c.cellule, c.altitude_m, c.lon, c.lat) for c in cells],
                       template="(%s, %s, %s, ST_SetSRID(ST_MakePoint(%s, %s), 4326))")
        execute_values(cur, """INSERT INTO indices_parcelle
            (time,num_parcelle,zone,culture,ndvi_moy,ndvi_std,part_valide,lst_c,source_lst) VALUES %s
            ON CONFLICT (time,num_parcelle) DO UPDATE SET culture=excluded.culture, ndvi_moy=excluded.ndvi_moy,
            ndvi_std=excluded.ndvi_std, part_valide=excluded.part_valide, lst_c=excluded.lst_c,
            source_lst=excluded.source_lst""",
                       [(r.date, r.num_parcelle, r.zone, culture.get(r.num_parcelle), r.ndvi_moy, r.ndvi_std,
                         r.part_valide, r.lst_c, r.source_lst) for r in rows], page_size=5000)
        execute_values(cur, """INSERT INTO variogrammes
            (time,zone,modele,methode,grain,pepite,palier,portee_m,pente,rmse,rmse_std,rmse_blocs,rmse_std_blocs,
             admissible,rang,retenu,me,n_obs) VALUES %s
            ON CONFLICT (time,zone,modele,methode,grain) DO UPDATE SET pepite=excluded.pepite,
            palier=excluded.palier, portee_m=excluded.portee_m, pente=excluded.pente, rmse=excluded.rmse,
            rmse_std=excluded.rmse_std, rmse_blocs=excluded.rmse_blocs, rmse_std_blocs=excluded.rmse_std_blocs,
            admissible=excluded.admissible, rang=excluded.rang, retenu=excluded.retenu, me=excluded.me,
            n_obs=excluded.n_obs""",
                       [(r.date, r.zone, r.modele, r.methode, r.grain, r.pepite, r.palier, r.portee_m, r.pente, r.rmse,
                         r.rmse_std, r.rmse_blocs, r.rmse_std_blocs, r.admissible, r.rang, r.retenu, r.me, r.n_obs)
                        for r in vario], page_size=2000)
        weather, batch = 0, []
        for r in era5.toLocalIterator():
            batch.append((r.time, r.zone, r.cellule, r.altitude_m, r.t2m, r.tsol, r.hsol, r.pluie))
            if len(batch) == 20000:
                execute_values(cur, """INSERT INTO meteo_horaire (time,zone,cellule,altitude_m,t2m,tsol,hsol,pluie)
                    VALUES %s ON CONFLICT (time,zone,cellule) DO NOTHING""", batch, page_size=20000)
                weather, batch = weather + len(batch), []
        if batch:
            execute_values(cur, """INSERT INTO meteo_horaire (time,zone,cellule,altitude_m,t2m,tsol,hsol,pluie)
                VALUES %s ON CONFLICT (time,zone,cellule) DO NOTHING""", batch, page_size=20000)
            weather += len(batch)
    # CALL refresh_continuous_aggregate refuse les transactions. « with connexion » en ouvre une même en
    # autocommit (psycopg2 >= 2.9) : connexion gérée à la main.
    conn = psycopg2.connect(os.environ["TIMESCALE_DSN"])
    try:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("CALL refresh_continuous_aggregate('meteo_1j', NULL, NULL)")
    finally:
        conn.close()
    print(f"TimescaleDB : {len(fields)} parcelles PostGIS, {len(rows)} lignes parcelle-date, {len(vario)} "
          f"variogrammes, {weather} heures-cellules ERA5 en {perf_counter() - started:.1f} s")
    series = defaultdict(list)
    for r in rows:
        item = dict(time=r.date.isoformat(), culture=culture.get(r.num_parcelle))
        for key in ("ndvi_moy", "ndvi_std", "part_valide", "lst_c", "source_lst"):
            if getattr(r, key) is not None:
                item[key] = getattr(r, key)
        series[r.num_parcelle].append(item)
    (ROOT / "data/gold/series_satellite.json").write_text(json.dumps(series, ensure_ascii=False), encoding="utf-8")


def load_valkey(fields):
    cache = redis.Redis.from_url(os.environ["VALKEY_URL"])
    with cache.pipeline() as pipe:
        for num, f in fields.items():
            lon, lat = shape(f["geometry"]).representative_point().coords[0]
            pipe.geoadd("parcelles:geo", (lon, lat, num))
            pipe.hset("parcelles:cultures", num, f["properties"]["culture"])
        pipe.execute()
    print(f"Valkey : {cache.zcard('parcelles:geo')} parcelles géoréférencées")


def phenologie(spark, root, fields):
    rows = spark.read.parquet(root + "/gold/phenologie").collect()
    profiles = defaultdict(dict)
    filled = defaultdict(int)
    for r in rows:
        if r.ndvi_moy is not None and r.num_parcelle in fields:
            profiles[(r.num_parcelle, r.campagne)][int(r.indice)] = float(r.ndvi_moy)
            filled[(r.num_parcelle, r.campagne)] += bool(r.comble)
    complete = {k: [v[i] for i in range(36)] for k, v in profiles.items() if len(v) == 36}
    response = requests.get(QDRANT, timeout=8)
    if response.status_code == 200:
        requests.delete(QDRANT, timeout=30).raise_for_status()
    requests.put(QDRANT, json={"vectors": {"size": 36, "distance": "Euclid"}}, timeout=30).raise_for_status()
    for key in ("culture", "campagne", "num_parcelle"):
        requests.put(QDRANT + "/index", json={"field_name": key, "field_schema": "keyword"}, timeout=30).raise_for_status()
    points = []
    for (num, campaign), vector in sorted(complete.items()):
        p = fields[num]["properties"]
        points.append(dict(id=point_id(num, campaign), vector=vector,
                           payload=dict(num_parcelle=num, zone="Z6", campagne=campaign, culture=p["culture"],
                                        superficie_ha=p["superficie_ha"], composites_combles=filled[(num, campaign)])))
    for start in range(0, len(points), 256):
        requests.put(QDRANT + "/points?wait=true", json={"points": points[start:start + 256]}, timeout=60).raise_for_status()
    print(f"Qdrant : {len(points)} profils complets sur {len(profiles)} parcelle-campagnes")
    controle()


def points_qdrant():
    """Tous les points de la collection, payload compris, dans l'ordre (parcelle, campagne)."""
    points, offset = [], None
    while True:
        body = {"limit": 256, "with_payload": True, "with_vector": False}
        if offset is not None:
            body["offset"] = offset
        reply = requests.post(QDRANT + "/points/scroll", json=body, timeout=30)
        reply.raise_for_status()
        result = reply.json()["result"]
        points += result["points"]
        offset = result.get("next_page_offset")
        if offset is None:
            return sorted(points, key=lambda q: (q["payload"]["num_parcelle"], q["payload"]["campagne"]))


def controle():
    """F10 : vote des 10 plus proches profils déclarés. Lit seulement Qdrant (sans Spark) : --controle."""
    points = points_qdrant()
    suspects, suggestions, votes_by_crop = [], [], defaultdict(lambda: [0, 0])
    timings = []
    # Voisins des profils déclarés : même campagne (même année climatique) ou même culture ? Comparé à la part
    # attendue si les 10 voisins étaient tirés au hasard parmi les profils déclarés des autres parcelles.
    declares = [q["payload"] for q in points if q["payload"]["culture"] != "Autre"]
    partage = defaultdict(lambda: [0, 0, 0, 0.0, 0.0, 0])  # culture -> [voisins, même campagne, même culture,
    #                                                          hasard campagne, hasard culture, profils]
    for point in points:
        meta = point["payload"]
        started = perf_counter()
        reply = requests.post(QDRANT + "/points/query", json={
            "query": point["id"], "limit": 10, "with_payload": True,
            "filter": {"must_not": [{"key": "num_parcelle", "match": {"value": meta["num_parcelle"]}},
                                    {"key": "culture", "match": {"value": "Autre"}}]}}, timeout=10)
        reply.raise_for_status()
        timings.append((perf_counter() - started) * 1000)
        neighbours = reply.json()["result"]["points"]
        votes = Counter(n["payload"]["culture"] for n in neighbours)
        if not votes:
            continue
        crop, count = votes.most_common(1)[0]
        detail = dict(num_parcelle=meta["num_parcelle"], campagne=meta["campagne"], culture=meta["culture"],
                      culture_majoritaire=crop, votes=count, voisins=len(neighbours),
                      distance_moyenne=round(sum(n["score"] for n in neighbours) / len(neighbours), 4))
        if meta["culture"] == "Autre":
            if count >= 6:
                suggestions.append(detail)
            continue
        autres = [q for q in declares if q["num_parcelle"] != meta["num_parcelle"]]
        for cle in ("*", meta["culture"]):
            partage[cle][0] += len(neighbours)
            partage[cle][1] += sum(n["payload"]["campagne"] == meta["campagne"] for n in neighbours)
            partage[cle][2] += sum(n["payload"]["culture"] == meta["culture"] for n in neighbours)
            partage[cle][3] += sum(q["campagne"] == meta["campagne"] for q in autres) / len(autres)
            partage[cle][4] += sum(q["culture"] == meta["culture"] for q in autres) / len(autres)
            partage[cle][5] += 1
        votes_by_crop[meta["culture"]][1] += 1
        votes_by_crop[meta["culture"]][0] += crop == meta["culture"]
        if crop != meta["culture"] and count >= 6:
            suspects.append(detail)
    agreement = {c: dict(accord=a, evalues=n, taux=round(a / n, 3)) for c, (a, n) in sorted(votes_by_crop.items())}
    voisinage = {c: dict(voisins=v, meme_campagne=round(a / v, 3), meme_culture=round(b / v, 3),
                         hasard_campagne=round(hc / n, 3), hasard_culture=round(hk / n, 3))
                 for c, (v, a, b, hc, hk, n) in sorted(partage.items()) if v}
    result = dict(suspectes=suspects, accord=agreement, suggestions=suggestions, voisinage=voisinage,
                  profils=len(points), requete_ms_mediane=round(sorted(timings)[len(timings) // 2], 2) if timings else None)
    redis.Redis.from_url(os.environ["VALKEY_URL"]).set("phenologie:suspectes", json.dumps(result, ensure_ascii=False))
    (ROOT / "data/gold/phenologie_controle.json").write_text(json.dumps(result, ensure_ascii=False, indent=1),
                                                             encoding="utf-8")
    print(f"Contrôle de culture : {len(suspects)} profils suspects, {len(suggestions)} suggestions pour « Autre »")
    for crop, a in agreement.items():
        print(f"  {crop:<20} accord {a['accord']}/{a['evalues']} ({a['taux']:.0%})")
    if "*" in voisinage:
        v = voisinage["*"]
        print(f"Voisins des profils déclarés : {v['meme_campagne']:.0%} de la même campagne "
              f"({v['hasard_campagne']:.0%} au hasard), {v['meme_culture']:.0%} de la même culture "
              f"({v['hasard_culture']:.0%} au hasard)")


def extraits(fields):
    """Repli hors ligne de F8 : pour chaque parcelle, la réponse que /api/capteurs sert pile démarrée."""
    cache = redis.Redis.from_url(os.environ["VALKEY_URL"], decode_responses=True)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    out = {}
    conn = psycopg2.connect(os.environ["TIMESCALE_DSN"])
    try:
        with conn, conn.cursor() as cur:
            for num in sorted(fields):
                cur.execute("""SELECT time, capteur, moy, mini, maxi, n FROM capteurs_5min
                               WHERE num_parcelle = %s
                                 AND time > (SELECT max(time) FROM capteurs_5min WHERE num_parcelle = %s) - INTERVAL '24 hours'
                               ORDER BY time DESC, capteur""", (num, num))
                rows = cur.fetchall()
                last = cache.hgetall(f"capteur:last:{num}")
                if not rows and not last:
                    continue
                out[num] = dict(source=f"extrait du {stamp} (pile arrêtée) : Valkey capteur:last + TimescaleDB capteurs_5min",
                                dernieres={k: float(last[k]) for k in CAPTEURS if k in last}, horodatage=last.get("ts"),
                                observations=[dict(time=t.isoformat(), capteur=c, moy=round(m, 3), mini=round(lo, 3),
                                                   maxi=round(hi, 3), n=n) for t, c, m, lo, hi, n in rows])
    finally:
        conn.close()
    path = ROOT / "data/gold/capteurs_extrait.json"
    path.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Extrait F8 : {len(out)} parcelles, {sum(len(v['observations']) for v in out.values())} agrégats de 5 min "
          f"({path.stat().st_size / 1e6:.1f} Mo)")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--stores", action="store_true")
    parser.add_argument("--phenologie", action="store_true")
    parser.add_argument("--extraits", action="store_true", help="copie locale de F8 après le passage du flux")
    parser.add_argument("--controle", action="store_true", help="contrôle de culture F10 sur la collection existante")
    args = parser.parse_args()
    fields = register()
    root = os.environ.get("HDFS_ROOT", "file:///projet/data/lake")
    spark = spark_session() if (args.stores or args.phenologie) else None
    try:
        if args.stores:
            load_valkey(fields)
            load_timescale(spark, root, fields)
        if args.phenologie:
            phenologie(spark, root, fields)
        if args.extraits:
            extraits(fields)
        if args.controle and not args.phenologie:
            controle()
    finally:
        if spark:
            spark.stop()


if __name__ == "__main__":
    main()
