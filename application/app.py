import hashlib
import json
import math
import os
import re
import sqlite3
import time
from contextlib import closing
from datetime import date, datetime, timedelta, timezone

from redis import RedisError

from flask import Flask, abort, jsonify, make_response, render_template, request

import sentinel2
from init_db import DATABASE_PATH, load_spatialite
from geostat import geostat
from bigdata import api, CACHE, invalider_ndvi, ndvi_key

app = Flask(__name__)
app.register_blueprint(geostat)
app.register_blueprint(api)

CULTURES = ("Blé dur", "Blé tendre", "Orge", "Maïs", "Betterave sucrière", "Olivier",
            "Agrumes", "Maraîchage", "Luzerne", "Jachère", "Autre")
DEBUT_SENTINEL2 = date(2019, 1, 1)
SOURCE_GEE = "Google Earth Engine, COPERNICUS/S2_SR_HARMONIZED"
SOURCE_PUBLIQUE = "Sentinel-2 L2A, Microsoft Planetary Computer"

CHAMPS = """SELECT p.id, p.num_parcelle, p.agriculteur, p.culture, p.superficie_ha, p.production_t,
                   p.date_saisie, g.parcel_id, g.origin AS origine, AsGeoJSON(p.geom) AS geom
            FROM parcelles p LEFT JOIN geostat_observations g ON g.parcelle_id = p.id"""


def ouvrir_base():
    connection = sqlite3.connect(DATABASE_PATH)
    load_spatialite(connection)
    connection.execute("PRAGMA foreign_keys = ON")
    connection.row_factory = sqlite3.Row
    return closing(connection)


def refuser(message, code):
    abort(make_response(jsonify(error=message), code))


def lire_corps():
    donnees = request.get_json(silent=True)
    if not isinstance(donnees, dict):
        refuser("Le corps de la requête doit être un objet JSON.", 400)
    return donnees


def trouver_parcelle(connection, numero):
    ligne = connection.execute(f"{CHAMPS} WHERE p.num_parcelle = ?", (numero,)).fetchone()
    if ligne is None:
        refuser("Parcelle introuvable.", 404)
    return ligne


def publier_evenement(connection, type_evenement, numero, feature=None):
    """Outbox transactionnelle : l'événement est écrit dans la même transaction SQLite que la
    modification ; scripts/outbox.py le relaie ensuite vers le topic Kafka parcelles.evenements."""
    connection.execute("CREATE TABLE IF NOT EXISTS event_outbox (id INTEGER PRIMARY KEY, payload TEXT NOT NULL)")
    horodatage = datetime.now(timezone.utc).isoformat()
    connection.execute("INSERT INTO event_outbox(payload) VALUES (?)", (json.dumps({
        "version_schema": 1, "type": type_evenement, "num_parcelle": numero,
        "id_message": hashlib.sha256(f"{type_evenement}:{numero}:{horodatage}".encode()).hexdigest(),
        "ts": horodatage, "parcelle": feature}, ensure_ascii=False),))


def vers_feature(ligne):
    proprietes = dict(ligne)
    geometrie = json.loads(proprietes.pop("geom"))
    return {"type": "Feature", "geometry": geometrie, "properties": proprietes}


def preparer_geometrie(connection, geojson):
    """GeoJSON -> géométrie SpatiaLite en EPSG:4326, validée, avec sa superficie (ha)."""
    geom, type_geom, valide, superficie, ouest, est, sud, nord = connection.execute(
        """SELECT g, GeometryType(g), ST_IsValid(g), ST_Area(g, 1) / 10000,
                  MbrMinX(g), MbrMaxX(g), MbrMinY(g), MbrMaxY(g)
           FROM (SELECT SetSRID(GeomFromGeoJSON(?), 4326) AS g)""",
        (json.dumps(geojson),),
    ).fetchone()
    if geom is None or type_geom != "POLYGON" or valide != 1:
        raise ValueError("Le contour doit être un polygone valide.")
    if ouest < -180 or est > 180 or sud < -90 or nord > 90 or not superficie:
        raise ValueError("Le contour doit être en longitude et latitude WGS84.")
    return geom, superficie


# ---------- Page et couche parcelles (F1, F2) ----------

@app.get("/")
def index():
    return render_template("index.html", cultures=CULTURES)


@app.get("/api/parcelles")
def lire_parcelles():
    with ouvrir_base() as connection:
        lignes = connection.execute(CHAMPS).fetchall()
    return jsonify(type="FeatureCollection", features=[vers_feature(l) for l in lignes])


# ---------- Digitalisation et enregistrement (F5) ----------

@app.post("/api/parcelles/superficie")
def calculer_superficie():
    """Superficie affichée en lecture seule dans le formulaire, avant l'enregistrement."""
    geojson = lire_corps().get("geometry")
    try:
        with ouvrir_base() as connection:
            _, superficie = preparer_geometrie(connection, geojson)
    except ValueError as erreur:
        return jsonify(error=str(erreur)), 400
    return jsonify(superficie_ha=superficie)


def lire_attributs(d):
    """Attributs contrôlés du formulaire (création ou modification)."""
    numero = str(d.get("num_parcelle", "")).strip()
    agriculteur = str(d.get("agriculteur", "")).strip()
    production = d.get("production_t")
    if not numero or not agriculteur or max(len(numero), len(agriculteur)) > 80 \
            or d.get("culture") not in CULTURES or isinstance(production, bool) \
            or not isinstance(production, (int, float)) or not math.isfinite(production) or production < 0:
        refuser("Remplissez tous les champs (production ≥ 0, textes de 80 caractères au plus).", 400)
    if not re.fullmatch(r"Z6-[0-9]{4}", numero):   # format commun aux 8 groupes (Z<zone>-<numéro>)
        refuser("Utilisez le format Z6-0001.", 400)
    return numero, agriculteur, d["culture"], production


@app.post("/api/parcelles")
def enregistrer_parcelle():
    d = lire_corps()
    numero, agriculteur, culture, production = lire_attributs(d)

    with ouvrir_base() as connection:
        try:
            geom, superficie = preparer_geometrie(connection, d.get("geometry"))
            curseur = connection.execute(
                """INSERT INTO parcelles
                   (num_parcelle, agriculteur, culture, superficie_ha, production_t, geom)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (numero, agriculteur, culture, superficie, production, geom),
            )
        except ValueError as erreur:
            return jsonify(error=str(erreur)), 400
        except sqlite3.IntegrityError:  # contrainte UNIQUE sur num_parcelle
            return jsonify(error=f"Le numéro « {numero} » existe déjà."), 409

        ligne = connection.execute(f"{CHAMPS} WHERE p.id = ?", (curseur.lastrowid,)).fetchone()
        publier_evenement(connection, "parcelle.creee", numero, vers_feature(ligne))
        connection.commit()
    return jsonify(vers_feature(ligne)), 201


# Modification des attributs d'une parcelle (amélioration, hors sujet F1-F6)
@app.put("/api/parcelles/<numero>")
def modifier_parcelle(numero):
    attributs = lire_attributs(lire_corps())

    with ouvrir_base() as connection:
        if trouver_parcelle(connection, numero)["parcel_id"] and attributs[0] != numero:
            refuser(f"« {numero} » est une parcelle de l'étude : son numéro ne peut pas changer.", 409)
        try:
            connection.execute(
                """UPDATE parcelles SET num_parcelle = ?, agriculteur = ?, culture = ?, production_t = ?
                   WHERE num_parcelle = ?""",
                (*attributs, numero),
            )
        except sqlite3.IntegrityError:  # le nouveau numéro est déjà pris
            return jsonify(error=f"Le numéro « {attributs[0]} » existe déjà."), 409
        feature = vers_feature(trouver_parcelle(connection, attributs[0]))
        publier_evenement(connection, "parcelle.modifiee", attributs[0], feature)
        connection.commit()
    if attributs[0] != numero:
        invalider_ndvi(numero)        # le numéro libéré ne doit pas servir l'ancien NDVI
    return jsonify(feature)


# Nouveau tracé d'une parcelle saisie dans l'application, jamais d'une parcelle de l'étude
@app.put("/api/parcelles/<numero>/geometrie")
def redessiner_parcelle(numero):
    geojson = lire_corps().get("geometry")
    with ouvrir_base() as connection:
        if trouver_parcelle(connection, numero)["parcel_id"]:
            refuser(f"« {numero} » est une parcelle de l'étude : son contour ne peut pas changer.", 409)
        try:
            geom, superficie = preparer_geometrie(connection, geojson)
        except ValueError as erreur:
            return jsonify(error=str(erreur)), 400
        connection.execute("UPDATE parcelles SET geom = ?, superficie_ha = ? WHERE num_parcelle = ?",
                           (geom, superficie, numero))
        feature = vers_feature(trouver_parcelle(connection, numero))
        publier_evenement(connection, "parcelle.redessinee", numero, feature)
        connection.commit()
    invalider_ndvi(numero)            # le NDVI en cache portait sur l'ancien contour
    return jsonify(feature)


# Suppression d'une parcelle (amélioration, hors sujet F1-F6)
@app.delete("/api/parcelles/<numero>")
def supprimer_parcelle(numero):
    with ouvrir_base() as connection:
        if trouver_parcelle(connection, numero)["parcel_id"]:
            refuser(f"« {numero} » est une parcelle de l'étude : elle ne peut pas être supprimée.", 409)
        connection.execute("DELETE FROM parcelles WHERE num_parcelle = ?", (numero,))
        publier_evenement(connection, "parcelle.supprimee", numero)
        connection.commit()
    invalider_ndvi(numero)
    return "", 204


# ---------- NDVI Sentinel-2 : Earth Engine si un projet est configuré, images publiques sinon (F6) ----------

@app.get("/ndvi")
def page_ndvi():
    return render_template("ndvi.html", numero=request.args.get("num", ""),
                           aujourd_hui=date.today().isoformat(),
                           il_y_a_60_jours=(date.today() - timedelta(days=60)).isoformat(),
                           source=SOURCE_GEE if gee_configure() else SOURCE_PUBLIQUE)


def gee_configure():
    return bool(os.environ.get("GEE_PROJECT"))


def lire_periode(d):
    try:
        debut, fin = (date.fromisoformat(str(d.get(cle))) for cle in ("debut", "fin"))
    except ValueError:
        refuser("Les dates doivent être au format AAAA-MM-JJ.", 400)
    if debut < DEBUT_SENTINEL2 or fin > date.today() or (fin - debut).days < 10:
        refuser("La période va du 01/01/2019 à aujourd'hui et dure au moins 10 jours.", 400)
    return debut.isoformat(), fin.isoformat()


def ndvi_earth_engine(geojson, debut, fin):
    import ee  # importé ici : l'application démarre sans Earth Engine
    ee.Initialize(project=os.environ["GEE_PROJECT"])  # identifiant lu côté serveur uniquement
    parcelle = ee.Geometry(geojson)

    images = (ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED")                  # 1
              .filterBounds(parcelle)
              .filterDate(debut, ee.Date(fin).advance(1, "day"))                  # fin incluse
              .filter(ee.Filter.lt("CLOUDY_PIXEL_PERCENTAGE", 30)))               # 2

    def ndvi(image):
        scl = image.select("SCL")
        return (image.updateMask(scl.eq(4).Or(scl.eq(5)))                        # 3
                .normalizedDifference(["B8", "B4"]).rename("NDVI"))               # 4

    moyenne = (images.map(ndvi).mean()                                            # 5 temps
               .reduceRegion(ee.Reducer.mean(), parcelle, 10)                     # 5 espace
               .getInfo().get("NDVI"))
    return moyenne, images.size().getInfo()


def calculer_ndvi(geojson, debut, fin):
    if gee_configure():
        try:
            return *ndvi_earth_engine(geojson, debut, fin), SOURCE_GEE
        except Exception:
            app.logger.exception("Earth Engine indisponible, passage aux images publiques")
    return *sentinel2.calculer(geojson, debut, fin), SOURCE_PUBLIQUE


def repondre_ndvi(resultat, etat_cache, depart):
    """Réponse F6 inchangée ; l'état du cache et la durée passent par les en-têtes (démonstration M8)."""
    reponse = jsonify(resultat)
    reponse.headers["X-Cache"] = etat_cache
    reponse.headers["Server-Timing"] = f"ndvi;dur={(time.perf_counter() - depart) * 1000:.1f}"
    return reponse


@app.post("/api/ndvi")
def api_ndvi():
    depart = time.perf_counter()
    d = lire_corps()
    numero = str(d.get("num_parcelle", ""))
    with ouvrir_base() as connection:
        geojson = json.loads(trouver_parcelle(connection, numero)["geom"])
    debut, fin = lire_periode(d)
    cle = ndvi_key(numero, debut, fin)          # annexe H : ndvi:{num}:{debut}:{fin}, TTL 24 h
    if CACHE:
        try:
            enregistre = CACHE.get(cle)
            if enregistre:
                return repondre_ndvi(json.loads(enregistre), "HIT", depart)
            quota = f"gee:quota:{int(time.time()) // 60}"
            with CACHE.pipeline() as pipe:
                compte, _ = pipe.incr(quota).expire(quota, 60).execute()
            if compte > 15:
                return jsonify(error="Quota NDVI atteint pour cette minute."), 429
        except RedisError:
            app.logger.warning("Cache F6 inaccessible")
    try:
        ndvi_moyen, nb_images, source = calculer_ndvi(geojson, debut, fin)
    except sentinel2.PeriodeTropLongue as erreur:
        return jsonify(error=str(erreur)), 400
    except Exception:
        app.logger.exception("Erreur NDVI")
        return jsonify(error="Les images Sentinel-2 n'ont pas pu être lues. "
                             "Vérifiez la connexion Internet, puis recommencez."), 502

    if ndvi_moyen is None:
        return jsonify(error="Aucune image exploitable sur cette parcelle pour cette période."), 422

    resultat = dict(num_parcelle=numero, debut=debut, fin=fin, ndvi_moyen=ndvi_moyen,
                    nb_images=nb_images, source=source)
    if CACHE:
        try:
            CACHE.setex(cle, 86400, json.dumps(resultat))
        except RedisError:
            app.logger.warning("Écriture du cache F6 impossible")
    return repondre_ndvi(resultat, "MISS", depart)
