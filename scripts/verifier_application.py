"""Recette HTTP de l'application en marche (gunicorn dans le conteneur web) : les 29 routes Flask, en boîte noire.

Lancement (depuis la racine du projet, pile Docker démarrée) :
    python scripts/verifier_application.py [--base http://127.0.0.1:5000] [--ndvi]

Chaque contrôle envoie une requête valide ou invalide et compare le code HTTP obtenu au code attendu ; les
réponses JSON doivent être du JSON strict (ni NaN ni Infinity, que JSON.parse refuse). Les pages et leurs
ressources (CSS, JS, images) sont aussi chargées. Aucune écriture : les routes d'écriture de F5 ne reçoivent que
des requêtes que l'application doit refuser (400, 404, 409) ; les créations réelles sont rejouées par
scripts/verifier_province.py sur une copie de la base. --ndvi ajoute un calcul F6 réel (Planetary Computer, réseau).

Écrit data/gold/verification_routes.json.
"""
import argparse
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
import json
from pathlib import Path
import statistics
import sys
import time
from urllib.parse import urljoin, urlparse

import requests

ROOT = Path(__file__).resolve().parents[1]
SORTIE = ROOT / "data" / "gold" / "verification_routes.json"
ROUTES = (  # les 29 routes de application/app.py, bigdata.py et geostat.py
    "GET /", "GET /api/parcelles", "POST /api/parcelles/superficie", "POST /api/parcelles",
    "PUT /api/parcelles/<numero>", "PUT /api/parcelles/<numero>/geometrie", "DELETE /api/parcelles/<numero>",
    "GET /ndvi", "POST /api/ndvi",
    "GET /haouz", "GET /api/krigeage/<zone>", "GET /api/krigeage/<zone>/<jour>",
    "GET /api/krigeage/<zone>/<mois>/<fichier>", "GET /api/series/<num>", "GET /api/capteurs/<num>",
    "GET /api/capteurs/<num>/brut", "GET /api/alertes", "GET /api/alertes/stream", "GET /api/similaires/<num>",
    "GET /api/suspectes", "GET /api/proximite",
    "GET /api/geostat/resume", "GET /api/geostat/variantes", "GET /api/geostat/variogramme",
    "GET /api/geostat/parcelles", "GET /api/geostat/grille", "GET /api/geostat/valeur",
    "GET /api/geostat/figure/<name>", "GET /api/geostat/export.xlsx",
)
# Petit carré de 100 m sur 100 m dans la plaine du Haouz : géométrie valide, jamais enregistrée.
CARRE = {"type": "Polygon", "coordinates": [[[-7.9500, 31.5000], [-7.9489, 31.5000], [-7.9489, 31.5009],
                                             [-7.9500, 31.5009], [-7.9500, 31.5000]]]}
NOEUD_PAPILLON = {"type": "Polygon", "coordinates": [[[-7.95, 31.50], [-7.94, 31.51], [-7.94, 31.50],
                                                      [-7.95, 31.51], [-7.95, 31.50]]]}


def json_strict(texte):
    def refuser(constante):
        raise ValueError(f"constante JSON non standard : {constante}")
    return json.loads(texte, parse_constant=refuser)


class Ressources(HTMLParser):
    """URL locales des feuilles de style, scripts et images d'une page."""
    def __init__(self):
        super().__init__()
        self.urls = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        url = a.get("src") if tag in ("script", "img") else a.get("href") if tag == "link" else None
        if url and not urlparse(url).netloc and not url.startswith(("data:", "#")):
            self.urls.append(url)


class Recette:
    def __init__(self, base):
        self.base, self.session, self.resultats = base.rstrip("/"), requests.Session(), []

    def controle(self, route, nom, methode, chemin, attendu, corps=None, brut=None, verifier=None, flux=False):
        """Une requête ; ok si le code est attendu, le JSON strict et la vérification complémentaire vraie."""
        url = self.base + chemin
        depart = time.perf_counter()
        detail, code, donnees = "", None, None
        try:
            r = self.session.request(methode, url, json=corps, data=brut, timeout=60, stream=flux,
                                     headers={"Content-Type": "application/json"} if brut is not None else None)
            code = r.status_code
            if flux:
                premier = next(r.iter_content(chunk_size=64), b"")
                r.close()
                donnees = premier.decode("utf-8", "replace")
            elif "json" in r.headers.get("Content-Type", ""):
                donnees = json_strict(r.text)
            else:
                donnees = r
            ok = code in (attendu if isinstance(attendu, tuple) else (attendu,))
            if ok and verifier:
                resultat = verifier(donnees)
                ok = resultat is True
                if not ok:
                    detail = resultat if isinstance(resultat, str) else "vérification du contenu en échec"
            elif not ok and isinstance(donnees, dict):
                detail = str(donnees.get("error", ""))[:120]
        except (requests.RequestException, ValueError, KeyError, TypeError) as erreur:
            ok, detail = False, f"{type(erreur).__name__} : {erreur}"[:160]
        ms = round((time.perf_counter() - depart) * 1000, 1)
        self.resultats.append(dict(route=route, nom=nom, methode=methode, chemin=chemin,
                                   attendu=list(attendu) if isinstance(attendu, tuple) else attendu,
                                   obtenu=code, ms=ms, ok=ok, detail=detail))
        print(f"{'ok ' if ok else 'ÉCHEC'} {code if code else '---'} {ms:8.1f} ms  {methode:6} {chemin[:70]:70} {nom}"
              + (f"  [{detail}]" if detail else ""))
        return donnees if ok else None


def lancer(base, avec_ndvi):
    t = Recette(base)
    c = t.controle

    # ---------- Pages et ressources ----------
    for chemin, titre in (("/", "AgriParcelles"), ("/haouz", "Observatoire"), ("/ndvi?num=Z6-0002", "NDVI")):
        route = "GET /ndvi" if chemin.startswith("/ndvi") else f"GET {chemin}"
        page = c(route, f"page {titre}", "GET", chemin, 200,
                 verifier=lambda r, titre=titre: titre in r.text or f"« {titre} » absent de la page")
        if page is not None:
            lecteur = Ressources()
            lecteur.feed(page.text)
            for url in dict.fromkeys(lecteur.urls):
                chemin_ressource = urlparse(urljoin(base + chemin, url)).path
                c(None, f"ressource de {titre}", "GET", chemin_ressource, 200)
    c("GET /ndvi", "page NDVI sans numéro", "GET", "/ndvi", 200)
    c(None, "adresse inconnue", "GET", "/inexistante", 404)

    # ---------- F1, F2 : couche des parcelles ----------
    couche = c("GET /api/parcelles", "100 parcelles en GeoJSON", "GET", "/api/parcelles", 200,
               verifier=lambda d: (d.get("type") == "FeatureCollection" and len(d["features"]) >= 100
                                   and all(f["geometry"]["type"] == "Polygon" for f in d["features"]))
               or "collection incomplète")
    numeros = {f["properties"]["num_parcelle"]: f["properties"] for f in (couche or {}).get("features", [])}
    verrouillee = next((n for n, p in sorted(numeros.items()) if p.get("parcel_id")), None)
    absente = next(f"Z6-{k:04d}" for k in range(9999, 0, -1) if f"Z6-{k:04d}" not in numeros)

    # ---------- F5 : calcul de superficie et refus des saisies invalides (aucune écriture) ----------
    c("POST /api/parcelles/superficie", "superficie d'un carré de 1 ha environ", "POST", "/api/parcelles/superficie",
      200, corps={"geometry": CARRE}, verifier=lambda d: 0.9 < d["superficie_ha"] < 1.2 or f"{d['superficie_ha']} ha")
    c("POST /api/parcelles/superficie", "contour en nœud papillon refusé", "POST", "/api/parcelles/superficie", 400,
      corps={"geometry": NOEUD_PAPILLON})
    c("POST /api/parcelles/superficie", "corps non JSON refusé", "POST", "/api/parcelles/superficie", 400,
      brut="pas du JSON")
    valide = dict(num_parcelle=absente, agriculteur="Recette", culture="Orge", production_t=3.5, geometry=CARRE)
    for nom, modification in (("champs manquants", {"agriculteur": ""}),
                              ("numéro hors format", {"num_parcelle": "Z6-12"}),
                              ("production négative", {"production_t": -1}),
                              ("production booléenne", {"production_t": True}),
                              ("culture hors liste", {"culture": "Riz"}),
                              ("contour invalide", {"geometry": NOEUD_PAPILLON})):
        c("POST /api/parcelles", f"création refusée : {nom}", "POST", "/api/parcelles", 400,
          corps=dict(valide, **modification))
    c("POST /api/parcelles", "création refusée : corps JSON non objet", "POST", "/api/parcelles", 400, corps=[1, 2])
    if verrouillee:
        c("POST /api/parcelles", f"création refusée : numéro {verrouillee} déjà pris", "POST", "/api/parcelles", 409,
          corps=dict(valide, num_parcelle=verrouillee))
        attributs = dict(num_parcelle=absente, agriculteur="Recette", culture="Orge", production_t=1)
        c("PUT /api/parcelles/<numero>", "numéro d'une parcelle de l'étude verrouillé", "PUT",
          f"/api/parcelles/{verrouillee}", 409, corps=attributs)
        c("PUT /api/parcelles/<numero>/geometrie", "contour d'une parcelle de l'étude verrouillé", "PUT",
          f"/api/parcelles/{verrouillee}/geometrie", 409, corps={"geometry": CARRE})
        c("DELETE /api/parcelles/<numero>", "suppression d'une parcelle de l'étude refusée", "DELETE",
          f"/api/parcelles/{verrouillee}", 409)
    c("PUT /api/parcelles/<numero>", "modification d'une parcelle absente", "PUT", f"/api/parcelles/{absente}", 404,
      corps=dict(num_parcelle=absente, agriculteur="Recette", culture="Orge", production_t=1))
    c("PUT /api/parcelles/<numero>/geometrie", "contour d'une parcelle absente", "PUT",
      f"/api/parcelles/{absente}/geometrie", 404, corps={"geometry": CARRE})
    c("DELETE /api/parcelles/<numero>", "suppression d'une parcelle absente", "DELETE", f"/api/parcelles/{absente}", 404)

    # ---------- F6 : NDVI d'une parcelle ----------
    hier = (date.today() - timedelta(days=1)).isoformat()
    c("POST /api/ndvi", "parcelle absente", "POST", "/api/ndvi", 404,
      corps=dict(num_parcelle=absente, debut="2026-01-01", fin="2026-03-01"))
    for nom, periode in (("dates hors format", ("01/01/2026", "2026-03-01")),
                         ("période de moins de 10 jours", ("2026-03-01", "2026-03-05")),
                         ("fin avant début", ("2026-03-01", "2026-01-01")),
                         ("début avant 2019", ("2018-06-01", "2018-09-01")),
                         ("fin dans le futur", ("2026-01-01", (date.today() + timedelta(days=30)).isoformat()))):
        c("POST /api/ndvi", f"période refusée : {nom}", "POST", "/api/ndvi", 400,
          corps=dict(num_parcelle="Z6-0002", debut=periode[0], fin=periode[1]))
    if avec_ndvi:
        c("POST /api/ndvi", "NDVI moyen sur 60 jours (Planetary Computer ou cache Valkey)", "POST", "/api/ndvi",
          (200, 422), corps=dict(num_parcelle="Z6-0002", debut=(date.today() - timedelta(days=60)).isoformat(),
                                 fin=hier),
          verifier=lambda d: (isinstance(d, dict) and ("error" in d or -1 <= d["ndvi_moyen"] <= 1)) or "NDVI hors [-1, 1]")

    # ---------- F7 : géostatistique ----------
    c("GET /api/geostat/resume", "statistiques des 100 parcelles", "GET", "/api/geostat/resume", 200,
      verifier=lambda d: d["n"] == 100 or f"n = {d['n']}")
    variantes = c("GET /api/geostat/variantes", "12 variantes, une retenue", "GET", "/api/geostat/variantes", 200,
                  verifier=lambda d: (len(d["variantes"]) == 12 and sum(v["retenu"] for v in d["variantes"]) == 1)
                  or "variantes incomplètes")
    autre = next((v["id"] for v in (variantes or {}).get("variantes", []) if not v["retenu"]), "spherical_ordinary")
    c("GET /api/geostat/variogramme", "variogramme de la variante retenue", "GET", "/api/geostat/variogramme", 200,
      verifier=lambda d: len(d["courbe"]) == 80 or "courbe incomplète")
    c("GET /api/geostat/variogramme", f"variogramme de {autre}", "GET", f"/api/geostat/variogramme?variante={autre}", 200)
    c("GET /api/geostat/variogramme", "variante inconnue", "GET", "/api/geostat/variogramme?variante=cubique_ordinary", 404)
    c("GET /api/geostat/parcelles", "100 parcelles et leur validation croisée", "GET", "/api/geostat/parcelles", 200,
      verifier=lambda d: len(d["parcelles"]) == 100 or f"{len(d['parcelles'])} parcelles")
    c("GET /api/geostat/grille", "grille complète des deux couches", "GET", "/api/geostat/grille", 200,
      verifier=lambda d: (len(d["temperature_c"]) == len(d["incertitude_c"]) == d["lignes"] * d["colonnes"])
      or "grille incohérente")
    c("GET /api/geostat/valeur", "valeur dans la province", "GET", "/api/geostat/valeur?lon=-7.9&lat=31.3", 200,
      verifier=lambda d: (d["dans_zone"] and d["temperature_c"] is not None) or "valeur absente dans la zone")
    c("GET /api/geostat/valeur", "point hors de la province", "GET", "/api/geostat/valeur?lon=-5&lat=34", 200,
      verifier=lambda d: (not d["dans_zone"] and d["temperature_c"] is None) or "valeur hors zone")
    c("GET /api/geostat/valeur", "fiche de la parcelle 1", "GET", "/api/geostat/valeur?lon=-7.9&lat=31.3&parcelle=1", 200,
      verifier=lambda d: d["parcelle"] is not None or "fiche absente")
    for nom, requete in (("longitude non numérique", "lon=abc&lat=31"), ("NaN refusé", "lon=nan&lat=31"),
                         ("latitude manquante", "lon=-7.9"), ("hors bornes WGS84", "lon=-200&lat=31")):
        c("GET /api/geostat/valeur", nom, "GET", f"/api/geostat/valeur?{requete}", 400)
    c("GET /api/geostat/figure/<name>", "figure de dispersion", "GET", "/api/geostat/figure/dispersion", 200,
      verifier=lambda r: r.headers["Content-Type"].startswith("image/png") or r.headers["Content-Type"])
    c("GET /api/geostat/figure/<name>", "figure inconnue", "GET", "/api/geostat/figure/inconnue", 404)
    c("GET /api/geostat/export.xlsx", "classeur Excel des parcelles", "GET", "/api/geostat/export.xlsx", 200,
      verifier=lambda r: "spreadsheetml" in r.headers["Content-Type"] or r.headers["Content-Type"])

    # ---------- F12 : cartes mensuelles krigées ----------
    cartes = c("GET /api/krigeage/<zone>", "manifeste des cartes de la zone", "GET", "/api/krigeage/Z6", 200,
               verifier=lambda d: len(d["cartes"]) > 0 or "aucune carte")
    mois = cartes["cartes"][-1]["mois"] if cartes else "2026-10"
    c("GET /api/krigeage/<zone>", "zone inconnue", "GET", "/api/krigeage/Z9", 404)
    c("GET /api/krigeage/<zone>/<jour>", f"carte de {mois} et ses 12 variantes", "GET", f"/api/krigeage/Z6/{mois}", 200,
      verifier=lambda d: len(d.get("variantes", [])) == 12 or f"{len(d.get('variantes', []))} variantes")
    c("GET /api/krigeage/<zone>/<jour>", "jour du mois", "GET", f"/api/krigeage/Z6/{mois}-12", 200)
    c("GET /api/krigeage/<zone>/<jour>", "date hors format", "GET", "/api/krigeage/Z6/octobre", 400)
    c("GET /api/krigeage/<zone>/<jour>", "mois sans carte", "GET", "/api/krigeage/Z6/1990-01", 404)
    for fichier, type_mime in (("temperature.png", "image/png"), ("temperature.tif", "image/tiff"),
                               ("incertitude.tif", "image/tiff")):
        c("GET /api/krigeage/<zone>/<mois>/<fichier>", f"{fichier} ({mois})", "GET",
          f"/api/krigeage/Z6/{mois}/{fichier}", 200,
          verifier=lambda r, t=type_mime: (r.headers["Content-Type"].startswith(t) and len(r.content) > 1000)
          or r.headers["Content-Type"])
    c("GET /api/krigeage/<zone>/<mois>/<fichier>", "fichier non publié", "GET", f"/api/krigeage/Z6/{mois}/notes.txt", 404)

    # ---------- F9 : séries satellitaires ----------
    c("GET /api/series/<num>", "séries NDVI et LST depuis 2019", "GET", "/api/series/Z6-0002", 200,
      verifier=lambda d: (len(d["observations"]) > 100 and len(d["culture_moyenne"]) > 0) or "séries courtes")
    c("GET /api/series/<num>", "parcelle absente", "GET", f"/api/series/{absente}", 404)
    c("GET /api/series/<num>", "période inversée", "GET", "/api/series/Z6-0002?debut=2025-01-01&fin=2024-01-01", 400)
    c("GET /api/series/<num>", "date hors format", "GET", "/api/series/Z6-0002?debut=hier", 400)

    # ---------- F8 : capteurs et alertes ----------
    c("GET /api/capteurs/<num>", "dernières mesures et agrégats 5 min", "GET", "/api/capteurs/Z6-0002", 200,
      verifier=lambda d: (len(d.get("dernieres", {})) == 4 and len(d.get("observations", [])) > 0)
      or "mesures incomplètes")
    c("GET /api/capteurs/<num>", "parcelle absente", "GET", f"/api/capteurs/{absente}", 404)
    c("GET /api/capteurs/<num>/brut", "mesures brutes Cassandra sur 24 h", "GET", "/api/capteurs/Z6-0002/brut?capteur=hum_sol",
      200, verifier=lambda d: len(d["observations"]) > 0 or "aucune mesure brute")
    c("GET /api/capteurs/<num>/brut", "capteur inconnu", "GET", "/api/capteurs/Z6-0002/brut?capteur=vent", 400)
    c("GET /api/capteurs/<num>/brut", "parcelle absente", "GET", f"/api/capteurs/{absente}/brut", 404)
    c("GET /api/alertes", "100 dernières alertes", "GET", "/api/alertes", 200,
      verifier=lambda d: isinstance(d["alertes"], list) or "liste absente")
    c("GET /api/alertes/stream", "flux SSE des alertes", "GET", "/api/alertes/stream", 200, flux=True,
      verifier=lambda texte: texte.startswith("retry:") or f"début du flux : {texte[:30]!r}")

    # ---------- F10 : similarité phénologique ----------
    c("GET /api/similaires/<num>", "10 parcelles au profil proche", "GET", "/api/similaires/Z6-0042", (200, 404),
      verifier=lambda d: "error" in d or len(d["voisins"]) == 10 or f"{len(d['voisins'])} voisins")
    c("GET /api/similaires/<num>", "campagne de deux ans refusée", "GET", "/api/similaires/Z6-0042?campagne=2024-2026", 400)
    c("GET /api/similaires/<num>", "campagne hors format", "GET", "/api/similaires/Z6-0042?campagne=2025", 400)
    c("GET /api/similaires/<num>", "parcelle absente", "GET", f"/api/similaires/{absente}", 404)
    c("GET /api/suspectes", "cultures déclarées douteuses", "GET", "/api/suspectes", 200)

    # ---------- Valkey GEOSEARCH ----------
    c("GET /api/proximite", "parcelles à moins de 5 km", "GET", "/api/proximite?lon=-7.95&lat=31.5&rayon_km=5", 200,
      verifier=lambda d: isinstance(d["parcelles"], list) or "liste absente")
    for nom, requete in (("paramètres manquants", ""), ("rayon nul", "lon=-7.95&lat=31.5&rayon_km=0"),
                         ("rayon de 100 km", "lon=-7.95&lat=31.5&rayon_km=100"),
                         ("longitude hors bornes", "lon=200&lat=31.5"), ("NaN refusé", "lon=nan&lat=31.5")):
        c("GET /api/proximite", nom, "GET", f"/api/proximite?{requete}".rstrip("?"), 400)
    return t.resultats


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", default="http://127.0.0.1:5000")
    parser.add_argument("--ndvi", action="store_true", help="ajouter un calcul NDVI réel (réseau)")
    args = parser.parse_args()
    resultats = lancer(args.base, args.ndvi)
    couvertes = sorted({r["route"] for r in resultats if r["route"]})
    manquantes = [r for r in ROUTES if r not in couvertes]
    echecs = [r for r in resultats if not r["ok"]]
    rapport = dict(
        verifie_le=datetime.now(timezone.utc).isoformat(timespec="seconds"), base=args.base,
        routes_flask=len(ROUTES), routes_couvertes=len(couvertes), routes_non_couvertes=manquantes,
        controles=len(resultats), reussis=len(resultats) - len(echecs),
        refus_attendus=sum(1 for r in resultats if r["ok"] and isinstance(r["attendu"], int) and r["attendu"] >= 400),
        erreurs_500=sum(1 for r in resultats if (r["obtenu"] or 0) >= 500),
        mediane_ms=statistics.median(r["ms"] for r in resultats), echecs=echecs, details=resultats)
    SORTIE.write_text(json.dumps(rapport, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n{rapport['reussis']}/{rapport['controles']} contrôles réussis ; {len(couvertes)}/{len(ROUTES)} routes "
          f"couvertes ; {rapport['refus_attendus']} refus attendus ; {rapport['erreurs_500']} réponse(s) 5xx.")
    if manquantes:
        print("Routes non couvertes :", ", ".join(manquantes))
    print(f"Écrit : {SORTIE.relative_to(ROOT)}")
    return 1 if echecs or manquantes else 0


if __name__ == "__main__":
    sys.exit(main())
