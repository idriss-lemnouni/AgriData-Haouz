"""API AgriData Lake : fonctionnalités F8 à F12 et clés Valkey de F6.

Chaque route lit son store : Valkey (dernières mesures, alertes, cache NDVI, GEOSEARCH), TimescaleDB
(agrégats capteurs, séries NDVI et LST, paramètres de variogrammes), Cassandra (brut à la minute),
Qdrant (profils phénologiques) et HDFS (GeoTIFF krigés, lus par WebHDFS). Pile Docker arrêtée, les
routes se replient sur les extraits gold locaux ; le champ « source » dit toujours d'où vient la donnée.
"""
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
import json
import math
import os
from pathlib import Path
import re
import threading

from flask import (Blueprint, Response, abort, current_app, jsonify, make_response, render_template, request,
                   send_file, stream_with_context)
import psycopg2
from psycopg2.extras import RealDictCursor
import redis
import requests

api = Blueprint("bigdata", __name__)
ROOT = Path(__file__).resolve().parents[1]
STATIC = Path(__file__).parent / "static"
GOLD = ROOT / "data/gold"
CARTES = GOLD / "cartes"
DSN = os.environ.get("TIMESCALE_DSN")
WEBHDFS = os.environ.get("WEBHDFS_URL")          # http://namenode:9870/webhdfs/v1
QDRANT = os.environ.get("QDRANT_URL")
CACHE = (redis.Redis.from_url(os.environ["VALKEY_URL"], decode_responses=True, socket_connect_timeout=2,
                              socket_timeout=5) if os.environ.get("VALKEY_URL") else None)
ZONES = {"Z6"}
CAPTEURS = ("t_air", "t_sol", "hum_sol", "pluie")
FICHIERS_CARTE = {"temperature.png": "image/png", "temperature.tif": "image/tiff", "incertitude.tif": "image/tiff"}
ORIGINE_DECADES = date(2000, 1, 3)               # origine de time_bucket dans TimescaleDB


@lru_cache(maxsize=16)
def read_at(path, modified):
    return json.loads(path.read_text(encoding="utf-8"))


def read(path, default):
    try:
        return read_at(path, path.stat().st_mtime_ns)
    except FileNotFoundError:
        return default


def refs():
    collection = read(STATIC / "data/parcelles_z6.geojson", {"type": "FeatureCollection", "features": []})
    return {f["properties"]["num_parcelle"]: f["properties"] for f in collection["features"]}


def refuser(message, code):
    abort(make_response(jsonify(error=message), code))


def parcel(num):
    if num not in refs():
        refuser("Parcelle absente du référentiel Z6.", 404)
    return refs()[num]


def query(sql, params=()):
    conn = psycopg2.connect(DSN, connect_timeout=3)
    try:
        with conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(sql, params)
            rows = cur.fetchall()
    finally:
        conn.close()
    return [{k: propre(v) for k, v in row.items()} for row in rows]


def propre(v):
    """Valeur sérialisable en JSON valide : dates en ISO, et None à la place d'un réel infini ou indéfini (la RMSSE
    d'un variogramme gaussien sans pépite peut être infinie ; jsonify écrirait Infinity, que JSON.parse refuse)."""
    if hasattr(v, "isoformat"):
        return v.isoformat()
    if isinstance(v, float) and not math.isfinite(v):
        return None
    return v


# ---------- F6 : clés de l'annexe H ----------

def ndvi_key(num, debut, fin):
    """ndvi:{num}:{debut}:{fin} : résultat F6 en JSON, TTL 24 h."""
    return f"ndvi:{num}:{debut}:{fin}"


def invalider_ndvi(num):
    """Efface les NDVI en cache d'une parcelle (contour redessiné, numéro libéré ou parcelle supprimée)."""
    if not CACHE:
        return 0
    try:
        motif = "ndvi:" + re.sub(r"([*?\[\]\\])", r"\\\1", num) + ":*"
        keys = list(CACHE.scan_iter(match=motif, count=500))
        return CACHE.delete(*keys) if keys else 0
    except redis.RedisError:
        current_app.logger.warning("Invalidation du cache F6 impossible pour %s", num)
        return 0


# ---------- Page de l'observatoire ----------

@api.get("/haouz")
def dashboard():
    return render_template("haouz.html")


# ---------- F12 : cartes mensuelles krigées (M4) ----------

def zone_ou_404(zone):
    if zone not in ZONES:
        refuser("Zone inconnue.", 404)


def manifeste(zone):
    return read(CARTES / zone / "manifest.json", {"cartes": []})


@api.get("/api/krigeage/<zone>")
def cartes(zone):
    zone_ou_404(zone)
    m = manifeste(zone)
    fiches = {c["mois"]: dict(c) for c in m.get("cartes", [])}
    source = "manifeste des cartes (data/gold/cartes)"
    if DSN and fiches:
        try:
            # Variante de rang 1 du mois : la variante retenue, ou la mieux classée si aucune n'est admissible
            # (même choix que scripts/cartes_zone.py).
            for row in query("""SELECT to_char(time, 'YYYY-MM') AS mois, modele, methode, pepite, palier, portee_m,
                                       pente, rmse, rmse_std AS rmsse, rmse_blocs, rmse_std_blocs AS rmsse_blocs,
                                       admissible, me, n_obs
                                FROM variogrammes WHERE zone = %s AND grain = 'mensuel' AND rang = 1
                                ORDER BY time""", (zone,)):
                if row["mois"] in fiches:
                    fiches[row["mois"]].update(row)
            source = "TimescaleDB variogrammes + manifeste des cartes"
        except psycopg2.Error:
            current_app.logger.warning("TimescaleDB indisponible pour F12, manifeste local utilisé")
    province = [dict(mois=c["mois"], bounds=c["bounds"], portee_km=round(c["range_km"], 1))
                for c in read(STATIC / "province/manifest.json", {"cartes": []}).get("cartes", [])]
    return jsonify(zone=zone, source=source, bounds=m.get("bounds"), rampe=m.get("rampe"), regle=m.get("regle"),
                   cartes=[fiches[k] for k in sorted(fiches)], province=province)


@api.get("/api/krigeage/<zone>/<jour>")
def carte(zone, jour):
    zone_ou_404(zone)
    mois = jour[:7]
    if not re.fullmatch(r"\d{4}-\d{2}(-\d{2})?", jour):
        return jsonify(error="Date attendue : AAAA-MM ou AAAA-MM-JJ."), 400
    m = manifeste(zone)
    fiche = next((dict(c) for c in m.get("cartes", []) if c["mois"] == mois), None)
    if fiche is None:
        return jsonify(error="Pas de carte krigée pour ce mois."), 404
    fiche["source_parametres"] = "manifeste des cartes"
    if DSN:
        try:
            variantes = query("""SELECT rang, modele, methode, pepite, palier, portee_m, pente, rmse,
                                        rmse_std AS rmsse, rmse_blocs, rmse_std_blocs AS rmsse_blocs, admissible,
                                        retenu, me, n_obs
                                 FROM variogrammes WHERE zone = %s AND grain = 'mensuel' AND time = %s::date
                                 ORDER BY rang""", (zone, mois + "-01"))
            fiche["variantes"] = variantes
            retenue = next((v for v in variantes if (v["modele"], v["methode"]) == (fiche["modele"], fiche["methode"])), None)
            if retenue:
                fiche.update(retenue)
                fiche["source_parametres"] = "TimescaleDB variogrammes"
        except psycopg2.Error:
            current_app.logger.warning("TimescaleDB indisponible pour F12")
    base = f"/api/krigeage/{zone}/{mois}/"
    return jsonify(**fiche, bounds=m.get("bounds"), image=base + "temperature.png",
                   temperature=base + "temperature.tif", incertitude=base + "incertitude.tif")


@api.get("/api/krigeage/<zone>/<mois>/<fichier>")
def fichier_carte(zone, mois, fichier):
    zone_ou_404(zone)
    if fichier not in FICHIERS_CARTE or not re.fullmatch(r"\d{4}-\d{2}", mois):
        abort(404)
    if WEBHDFS:
        try:
            r = requests.get(f"{WEBHDFS}/agri/gold/geotiff/{zone}/{mois}/{fichier}", params={"op": "OPEN"}, timeout=6)
            if r.status_code == 200:
                return Response(r.content, mimetype=FICHIERS_CARTE[fichier],
                                headers={"X-Source": "HDFS gold/geotiff (WebHDFS)", "Cache-Control": "max-age=3600"})
        except requests.RequestException:
            current_app.logger.warning("WebHDFS indisponible, copie locale de la carte")
    path = CARTES / zone / mois / fichier
    if not path.exists():
        abort(404)
    response = send_file(path, mimetype=FICHIERS_CARTE[fichier], max_age=3600)
    response.headers["X-Source"] = "data/gold/cartes (copie locale)"
    return response


# ---------- F9 : séries NDVI et LST pluriannuelles contre la moyenne de la culture ----------

def periode():
    try:
        begin = date.fromisoformat(request.args.get("debut", "2019-01-01"))
        end = date.fromisoformat(request.args.get("fin", date.today().isoformat()))
    except ValueError:
        refuser("Période invalide.", 400)
    if end < begin:
        refuser("Période invalide.", 400)
    return begin, end


def decade(day):
    return day - timedelta(days=(day - ORIGINE_DECADES).days % 10)


@api.get("/api/series/<num>")
def series(num):
    p = parcel(num)
    begin, end = periode()
    if DSN:
        try:
            own = query("""SELECT time, CASE WHEN part_valide >= 0.5 THEN ndvi_moy END AS ndvi_moy, lst_c, source_lst
                           FROM indices_parcelle
                           WHERE num_parcelle = %s AND time >= %s AND time < %s::date + 1
                             AND (part_valide >= 0.5 OR lst_c IS NOT NULL)
                           ORDER BY time""", (num, begin, end))
            peers = query("""SELECT time_bucket('10 days', time) AS time,
                                    avg(ndvi_moy) FILTER (WHERE part_valide >= 0.5) AS ndvi_moy, avg(lst_c) AS lst_c,
                                    count(DISTINCT num_parcelle) AS parcelles
                             FROM indices_parcelle
                             WHERE culture = %s AND num_parcelle <> %s AND time >= %s AND time < %s::date + 1
                             GROUP BY 1 ORDER BY 1""", (p["culture"], num, begin, end))
            if own:
                return jsonify(source="TimescaleDB indices_parcelle", culture=p["culture"], observations=own,
                               culture_moyenne=peers)
        except psycopg2.Error:
            current_app.logger.warning("TimescaleDB indisponible pour F9, extraits locaux utilisés")
    local = read(GOLD / "series_satellite.json", {})
    own, peers = [], defaultdict(lambda: defaultdict(list))
    for other, values in local.items():
        for v in values:
            day = date.fromisoformat(v["time"][:10])
            if not begin <= day <= end:
                continue
            ndvi = v.get("ndvi_moy") if v.get("part_valide", 0) >= .5 else None
            if other == num:
                if ndvi is not None or v.get("lst_c") is not None:
                    own.append(dict(time=v["time"], ndvi_moy=ndvi, lst_c=v.get("lst_c"), source_lst=v.get("source_lst")))
            elif v.get("culture") == p["culture"]:
                bucket = decade(day).isoformat()
                for key, value in (("ndvi_moy", ndvi), ("lst_c", v.get("lst_c"))):
                    if value is not None:
                        peers[bucket][key].append(value)
                peers[bucket]["parcelles"].append(other)
    culture = [dict(time=t, ndvi_moy=sum(d["ndvi_moy"]) / len(d["ndvi_moy"]) if d["ndvi_moy"] else None,
                    lst_c=sum(d["lst_c"]) / len(d["lst_c"]) if d["lst_c"] else None, parcelles=len(set(d["parcelles"])))
               for t, d in sorted(peers.items())]
    return jsonify(source="extraits gold locaux (Sentinel-2, MODIS/VIIRS)", culture=p["culture"],
                   observations=sorted(own, key=lambda r: r["time"]), culture_moyenne=culture)


# ---------- F8 : capteurs (Valkey, TimescaleDB, Cassandra) et alertes ----------

@api.get("/api/capteurs/<num>")
def sensors(num):
    parcel(num)
    if DSN and CACHE:
        try:
            last = CACHE.hgetall(f"capteur:last:{num}")
            rows = query("""SELECT time, capteur, moy, mini, maxi, n FROM capteurs_5min
                            WHERE num_parcelle = %s
                              AND time > (SELECT max(time) FROM capteurs_5min WHERE num_parcelle = %s) - INTERVAL '24 hours'
                            ORDER BY time DESC, capteur""", (num, num))
            return jsonify(source="Valkey capteur:last + TimescaleDB capteurs_5min (24 h avant la dernière mesure)",
                           dernieres={k: float(last[k]) for k in CAPTEURS if k in last}, horodatage=last.get("ts"),
                           observations=rows)
        except (psycopg2.Error, redis.RedisError):
            current_app.logger.warning("Stores capteurs indisponibles, extrait local utilisé pour F8")
    snapshot = read(GOLD / "capteurs_extrait.json", {}).get(num)    # serving.py --extraits
    if snapshot:
        return jsonify(snapshot)
    return jsonify(error="Flux arrêté et aucun extrait local pour cette parcelle (serving.py --extraits)."), 503


_cassandra = None
_verrou = threading.Lock()


def cassandra():
    """Session Cassandra ouverte à la première demande, dans chaque processus gunicorn."""
    global _cassandra
    with _verrou:
        if _cassandra is None:
            from cassandra.cluster import Cluster
            from cassandra.policies import DCAwareRoundRobinPolicy
            cluster = Cluster([os.environ["CASSANDRA_HOST"]], connect_timeout=3, protocol_version=5,
                              load_balancing_policy=DCAwareRoundRobinPolicy(local_dc="dc1"))
            session = cluster.connect("agri")
            session.default_timeout = 5
            _cassandra = session, session.prepare(
                "SELECT ts, capteur, valeur, qualite FROM mesures_parcelle_jour WHERE num_parcelle = ? AND jour = ? AND ts > ?")
        return _cassandra


@api.get("/api/capteurs/<num>/brut")
def raw_sensor(num):
    parcel(num)
    sensor = request.args.get("capteur", "t_air")
    if sensor not in CAPTEURS:
        return jsonify(error="Capteur inconnu."), 400
    if not os.environ.get("CASSANDRA_HOST"):
        return jsonify(error="Cassandra non configurée (profil flux)."), 503
    try:
        epoch = CACHE.hget(f"capteur:last:{num}", "epoch") if CACHE else None
        end = datetime.fromtimestamp(float(epoch), timezone.utc) if epoch else datetime.now(timezone.utc)
        start = end - timedelta(hours=24)
        session, statement = cassandra()
        rows = []
        for day in sorted({start.date(), end.date()}):          # deux partitions (num_parcelle, jour) au plus
            rows += [r for r in session.execute(statement, (num, day, start)) if r.capteur == sensor]
    except Exception:                                           # NoHostAvailable, délai dépassé, pilote absent
        current_app.logger.exception("Lecture Cassandra impossible")
        return jsonify(error="Cassandra indisponible."), 503
    rows.sort(key=lambda r: r.ts)
    return jsonify(source="Cassandra mesures_parcelle_jour, deux partitions, sans ALLOW FILTERING", capteur=sensor,
                   observations=[dict(time=r.ts.replace(tzinfo=timezone.utc).isoformat(), valeur=r.valeur,
                                      qualite=r.qualite) for r in rows])


@api.get("/api/alertes")
def recent_alerts():
    if not CACHE:
        return jsonify(source="Valkey non configuré", alertes=[])
    try:
        return jsonify(source="Valkey alertes:recentes",
                       alertes=[json.loads(item) for item in CACHE.lrange("alertes:recentes", 0, 99)])
    except (redis.RedisError, ValueError):
        return jsonify(error="Valkey indisponible."), 503


@api.get("/api/alertes/stream")
def alerts():
    if not CACHE:
        return jsonify(error="Valkey indisponible."), 503
    try:
        CACHE.ping()
    except redis.RedisError:
        return jsonify(error="Valkey indisponible."), 503

    @stream_with_context
    def events():
        yield "retry: 3000\n\n"
        with CACHE.pubsub(ignore_subscribe_messages=True) as channel:
            channel.subscribe("alertes")
            while True:
                message = channel.get_message(timeout=12)
                yield f"data: {message['data']}\n\n" if message else ": maintien\n\n"
    return Response(events(), mimetype="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---------- F10 : similarité phénologique (Qdrant) ----------

def point_id(num, campagne):
    """Identifiant entier de l'annexe G : chiffres de la zone, numéro sur 4 chiffres, année de début."""
    zone, serial = num.split("-")
    return int(f"{int(zone[1:])}{int(serial):04d}{int(campagne[:4])}")


@api.get("/api/similaires/<num>")
def similar(num):
    parcel(num)
    campaign = request.args.get("campagne", "2025-2026")
    if not re.fullmatch(r"(\d{4})-(\d{4})", campaign) or int(campaign[5:]) != int(campaign[:4]) + 1:
        return jsonify(error="Campagne invalide (AAAA-AAAA)."), 400
    if not QDRANT:
        return jsonify(error="Qdrant non configuré (profil vecteurs)."), 503
    ident = point_id(num, campaign)
    try:
        found = requests.get(f"{QDRANT}/collections/phenologie/points/{ident}", timeout=4)
        if found.status_code == 404:
            return jsonify(error="Profil NDVI incomplet pour cette campagne."), 404
        found.raise_for_status()
        result = requests.post(f"{QDRANT}/collections/phenologie/points/query", json={
            "query": ident, "limit": 10, "with_payload": True,
            "filter": {"must": [{"key": "campagne", "match": {"value": campaign}}],
                       "must_not": [{"key": "num_parcelle", "match": {"value": num}}]}}, timeout=4)
        result.raise_for_status()
        points = result.json()["result"]["points"]
    except (requests.RequestException, KeyError, ValueError):
        return jsonify(error="Qdrant indisponible."), 503
    voisins = [dict(num_parcelle=p["payload"]["num_parcelle"], culture=p["payload"]["culture"],
                    superficie_ha=p["payload"].get("superficie_ha"), distance=round(p["score"], 4)) for p in points]
    return jsonify(source="Qdrant phenologie (36 composites NDVI, distance euclidienne)", campagne=campaign,
                   point=ident, voisins=voisins)


@api.get("/api/suspectes")
def suspects():
    data, source = None, None
    if CACHE:
        try:
            saved = CACHE.get("phenologie:suspectes")
            if saved:
                data, source = json.loads(saved), "Valkey phenologie:suspectes"
        except (redis.RedisError, ValueError):
            current_app.logger.warning("Valkey indisponible pour F10")
    if data is None:
        data, source = read(GOLD / "phenologie_controle.json", None), "data/gold/phenologie_controle.json"
    if data is None:
        return jsonify(error="Aucune campagne phénologique évaluée."), 404
    return jsonify(source=source, **data)


# ---------- Valkey GEOSEARCH : parcelles proches d'un point ----------

@api.get("/api/proximite")
def proximity():
    try:
        lon, lat = float(request.args["lon"]), float(request.args["lat"])
        radius = float(request.args.get("rayon_km", 2))
    except (KeyError, ValueError):
        return jsonify(error="Paramètres lon, lat (degrés) et rayon_km attendus."), 400
    if not (-180 <= lon <= 180 and -90 <= lat <= 90 and 0 < radius <= 50):
        return jsonify(error="Coordonnées ou rayon hors limites."), 400
    if not CACHE:
        return jsonify(error="Valkey non configuré."), 503
    try:
        hits = CACHE.geosearch("parcelles:geo", longitude=lon, latitude=lat, radius=radius, unit="km",
                               withdist=True, sort="ASC", count=20)
        cultures = CACHE.hmget("parcelles:cultures", [h[0] for h in hits]) if hits else []
    except redis.RedisError:
        return jsonify(error="Valkey indisponible."), 503
    return jsonify(source="Valkey GEOSEARCH parcelles:geo",
                   parcelles=[dict(num_parcelle=h[0], distance_km=round(float(h[1]), 3), culture=c)
                              for h, c in zip(hits, cultures)])
