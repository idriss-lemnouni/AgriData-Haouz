"""M4 : protocole final de géostatistique de la zone Z6 (AgriParcelles), appliqué à chaque composite LST.

Reprise du protocole livré avec l'application AgriParcelles finale (scripts/commun.py, refit_par_pli.py,
verifier_krigeage.py, validation_refit_par_pli.py ; résultats dans data/metadata/modeles.json) :
- support : part de la surface de chaque parcelle dans chaque pixel MODIS de 1 km (grille sinusoïdale),
  contour densifié à 1e-4° avant la projection, comme dans l'extraction de référence ;
- valeur d'une parcelle pour un composite : moyenne de ses pixels valides pondérée par leur part de la
  parcelle, si ces pixels couvrent au moins la moitié de la parcelle ; valeur mensuelle : moyenne de ces
  valeurs pondérée par les jours de chaque composite dans le mois. Sur octobre 2026, les sous-ensembles
  ORNL redonnent ainsi exactement les 100 LST de référence (aucun pixel du support n'y est rejeté) ;
- 12 variantes : krigeage ordinaire, universel (dérive X-Y) et à dérive externe (X-Y + altitude), chacun
  avec les modèles sphérique, exponentiel, gaussien et linéaire. u, v = (X - X0, Y - Y0) / 10 km, où
  (X0, Y0) est le centre de config.json ; altitude centrée, en centaines de mètres ;
- variogramme de Matheron des valeurs (ordinaire) ou des résidus MCO de la dérive, 10 classes égales
  jusqu'à 0,55 x la distance maximale ; les paires qui partagent un pixel MODIS sont exclues ;
- ajustement par moindres carrés pondérés (poids = nombre de paires), pépite >= 0, portée <= distance
  maximale, neuf départs ;
- validation croisée au point (une parcelle retirée avec ses voisines du même pixel) et en 4 blocs
  (quadrants autour du point médian des parcelles), variogramme réajusté dans chaque pli en partant de
  l'ajustement sur toutes les parcelles ;
- règle de choix : RMSSE entre 0,7 et 1,3 au point et en blocs, puis plus petite RMSE en blocs ; si une
  autre variante admissible est à moins de 0,02 °C, départage par la RMSE au point.
scripts/verifier_m4.py compare octobre 2026 à modeles.json et model_comparison.csv.
Module sans pandas : il tourne dans les exécuteurs Spark comme en local.
"""
import csv
import json
from pathlib import Path

import numpy as np
from pyproj import Transformer
from scipy.optimize import least_squares

ROOT = Path(__file__).resolve().parents[1]
CONFIG = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
SUPPORT = ROOT / "data/processed/support_modis.csv"
SIN = "+proj=sinu +R=6371007.181 +units=m +no_defs +type=crs"
SINU = "+proj=sinu +lon_0=0 +x_0=0 +y_0=0 +R=6371007.181 +units=m +no_defs"     # chaîne de l'extraction de référence
STEP = 926.625433055833            # pixel MODIS 1 km : 1 200 pixels par tuile de 1 111 950,52 m
XMIN, YMAX = -20015109.354, 10007554.677
# Origine de la tendance (X0, Y0) : centre de la province dans config.json, en EPSG:32629
CX, CY = Transformer.from_crs(4326, 32629, always_xy=True).transform(CONFIG["centre_lon"], CONFIG["centre_lat"])
ECHELLE_XY = float(CONFIG["echelle_tendance_m"])
ECHELLE_ALT = float(CONFIG["echelle_altitude_m"])
NB_CLASSES = int(CONFIG["nb_classes_variogramme"])
FRACTION_PORTEE = float(CONFIG["fraction_portee"])
METHODES = ("ordinary", "universal", "external")
MODELES = ("spherical", "exponential", "gaussian", "linear")
RMSSE_ADMIS = (0.7, 1.3)
ECART_DEPARTAGE_C = 0.02
COUVERTURE_MIN = 0.5               # part minimale de la parcelle couverte par des pixels valides


def qc_modis(qc, raw):
    qc, raw = np.asarray(qc), np.asarray(raw)
    return (((qc & 3) <= 1) & (((qc >> 2) & 3) == 0) & (((qc >> 4) & 3) <= 1)
            & (((qc >> 6) & 3) <= 1) & (raw >= 7500) & (raw <= 65535))


def qc_viirs(qc, raw):
    """VNP21A2 / VJ121A2 (QC 8 bits, guide VNP21) : bits 0-1 <= 1, bits 2-3 = 0, précision
    d'émissivité (bits 4-5) <= 0,02 et précision LST (bits 6-7) <= 2 K, codées à l'inverse de MODIS."""
    qc, raw = np.asarray(qc), np.asarray(raw)
    return (((qc & 3) <= 1) & (((qc >> 2) & 3) == 0) & (((qc >> 4) & 3) >= 1)
            & (((qc >> 6) & 3) >= 1) & (raw >= 7500) & (raw <= 65535))


def pixel_ids(meta):
    """Lignes et colonnes globales de la grille sinusoïdale pour un sous-ensemble ORNL."""
    rows, cols = np.indices((int(meta["nrows"]), int(meta["ncols"])))
    top = float(meta["yllcorner"]) + int(meta["nrows"]) * float(meta["cellsize"])
    r0 = int(round((YMAX - top) / STEP))
    c0 = int(round((float(meta["xllcorner"]) - XMIN) / STEP))
    return (rows.ravel() + r0), (cols.ravel() + c0)


def pixel_centres(rows, cols):
    """Centres des pixels en EPSG:32629."""
    x = XMIN + (np.asarray(cols) + .5) * STEP
    y = YMAX - (np.asarray(rows) + .5) * STEP
    return Transformer.from_crs(SIN, 32629, always_xy=True).transform(x, y)


# ---------------------------------------------------------------- support et valeurs des parcelles

def calculer_support(features, altitudes=None):
    """Parcelle -> lignes (num, pixel_id, part de la surface, centroïde UTM 29N, altitude)."""
    import shapely
    from shapely.geometry import box, shape
    from shapely.ops import transform
    to_sin = Transformer.from_crs("EPSG:4326", SINU, always_xy=True)
    to_utm = Transformer.from_crs(4326, 32629, always_xy=True).transform
    rows_out = []
    for f in features:
        num = f["properties"]["num_parcelle"]
        geom = shape(f["geometry"])
        sin = shapely.transform(geom.segmentize(1e-4),
                                lambda xy: np.column_stack(to_sin.transform(xy[:, 0], xy[:, 1])))
        centre = transform(to_utm, geom).centroid
        altitude = (altitudes or {}).get(num, f["properties"].get("altitude_m"))
        x0, y0, x1, y1 = sin.bounds
        for r in range(int((YMAX - y1) // STEP), int((YMAX - y0) // STEP) + 1):
            for c in range(int((x0 - XMIN) // STEP), int((x1 - XMIN) // STEP) + 1):
                cell = box(XMIN + c * STEP, YMAX - (r + 1) * STEP, XMIN + (c + 1) * STEP, YMAX - r * STEP)
                area = sin.intersection(cell).area
                if area > 0:
                    rows_out.append((num, f"{r}:{c}", area / sin.area, centre.x, centre.y, altitude))
    return rows_out


def ecrire_support(features, altitudes=None, path=SUPPORT):
    rows = calculer_support(features, altitudes)
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(("num_parcelle", "pixel_id", "fraction", "centroid_x", "centroid_y", "altitude_m"))
        writer.writerows(rows)
    return rows


def lire_support(path=SUPPORT):
    """-> support {num: [(pixel_id, part)]}, centres {num: (x, y)}, altitudes {num: m}."""
    support, centres, altitudes = {}, {}, {}
    with path.open(encoding="utf-8", newline="") as file:
        for row in csv.DictReader(file):
            num = row["num_parcelle"]
            support.setdefault(num, []).append((row["pixel_id"], float(row["fraction"])))
            centres[num] = (float(row["centroid_x"]), float(row["centroid_y"]))
            altitudes[num] = float(row["altitude_m"])
    return support, centres, altitudes


def valeurs_composite(pixels, support, couverture_min=COUVERTURE_MIN):
    """Valeur de chaque parcelle pour un composite : moyenne de ses pixels valides pondérée par leur part.
    pixels : {pixel_id: °C ou nan}. Renvoie {num: (valeur, part valide)}, part valide >= couverture_min."""
    out = {}
    for num, parts in support.items():
        valid = [(p, f) for p, f in parts if np.isfinite(pixels.get(p, np.nan))]
        part = sum(f for _, f in valid)
        if part > 0 and part >= couverture_min:
            out[num] = (sum(pixels[p] * f for p, f in valid) / part, part)
    return out


def jours_dans(debut, mois):
    """Jours du composite de 8 jours commençant à debut (AAAA-MM-JJ) compris dans le mois AAAA-MM ; le
    dernier composite de l'année (jour 361) s'arrête au 31 décembre, comme MOD11A2."""
    from datetime import date, timedelta
    d = date.fromisoformat(str(debut))
    fin = min(d + timedelta(days=7), date(d.year, 12, 31))
    premier = date.fromisoformat(mois + "-01")
    dernier = (premier.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    return max(0, (min(fin, dernier) - max(d, premier)).days + 1)


def moyenne_mensuelle(composites, support, mois):
    """composites : [(date de début, {pixel: °C ou nan})]. Renvoie ({num: LST mensuelle},
    jours du mois couverts par les composites, {num: jours avec une valeur})."""
    somme, jours = {}, {}
    couverts = 0
    for debut, pixels in sorted(composites, key=lambda c: str(c[0])):
        w = jours_dans(debut, mois)
        if w <= 0:
            continue
        couverts += w
        for num, (valeur, _) in valeurs_composite(pixels, support).items():
            somme[num] = somme.get(num, 0.0) + w * valeur
            jours[num] = jours.get(num, 0) + w
    return {n: somme[n] / jours[n] for n in somme}, couverts, jours


def charger_ornl(folder, lst_band, qc_band, rule):
    """Composites ORNL -> {date: {pixel_id: valeur °C ou nan}} (QC appliqué), pour les contrôles locaux."""
    import gzip

    def read(path):
        if path.suffix == ".gz":
            with gzip.open(path, "rt", encoding="utf-8") as f:
                return json.load(f)
        return json.loads(path.read_text(encoding="utf-8"))
    out = {}
    for path in sorted([*folder.glob(f"*_{lst_band}.json"), *folder.glob(f"*_{lst_band}.json.gz")]):
        qpath = path.with_name(path.name.replace(lst_band, qc_band))
        if not qpath.exists():
            continue
        lst, qc = read(path), read(qpath)
        rows, cols = pixel_ids(lst)
        ids = np.char.add(np.char.add(rows.astype(str), ":"), cols.astype(str))
        quality = {q["calendar_date"]: np.asarray(q["data"]) for q in qc["subset"]}
        for item in lst["subset"]:
            raw = np.asarray(item["data"])
            ok = rule(quality[item["calendar_date"]], raw)
            out[item["calendar_date"]] = dict(zip(ids, np.where(ok, raw * .02 - 273.15, np.nan)))
    return out


# ---------------------------------------------------------------- dérive, variogramme, ajustement

def matrice_derive(x, y, altitude, methode, alt_moy):
    """Fonctions de base de la dérive : 1 (ordinary) ; 1, u, v (universal) ; 1, u, v, a (external)."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    un = np.ones_like(x)
    if methode == "ordinary":
        return un[:, None]
    u, v = (x - CX) / ECHELLE_XY, (y - CY) / ECHELLE_XY
    if methode == "universal":
        return np.column_stack([un, u, v])
    return np.column_stack([un, u, v, (np.asarray(altitude, float) - alt_moy) / ECHELLE_ALT])


def valeurs_methode(z, x, y, altitude, methode):
    """LST brute (ordinary) ou résidus MCO de la dérive de la méthode."""
    if methode == "ordinary":
        return z
    a = matrice_derive(x, y, altitude, methode, np.mean(altitude))
    coef, *_ = np.linalg.lstsq(a, z, rcond=None)
    return z - a @ coef


def classes_distance(d):
    return np.linspace(0.0, FRACTION_PORTEE * d.max(), NB_CLASSES + 1)


def variogramme(valeurs, i, j, d, garde, bornes):
    """Semi-variogramme de Matheron sur les paires gardées : [{pairs, h_km, gamma_c2}] par classe."""
    demi_carre = (valeurs[i] - valeurs[j]) ** 2 / 2
    classes = []
    for bas, haut in zip(bornes[:-1], bornes[1:]):
        m = garde & (d > bas) & (d <= haut)
        n = int(m.sum())
        classes.append(dict(lower_km=float(bas), upper_km=float(haut), pairs=n,
                            h_km=float(d[m].mean()) if n else float("nan"),
                            gamma_c2=float(demi_carre[m].mean()) if n else float("nan")))
    return classes


def modele_gamma(h_km, model, params):
    """γ(h) des quatre modèles (portée pratique) ; γ(0) = 0, la pépite ne s'applique que pour h > 0."""
    h = np.asarray(h_km, dtype=float)
    c0 = params["nugget"]
    if model == "linear":
        g = c0 + params["slope"] * h
    else:
        c, a = params["partial_sill"], params["range_km"]
        r = h / a
        if model == "spherical":
            r = np.minimum(r, 1.0)
            g = c0 + c * (1.5 * r - 0.5 * r ** 3)
        elif model == "exponential":
            g = c0 + c * (1 - np.exp(-3 * r))
        else:
            g = c0 + c * (1 - np.exp(-3 * r ** 2))
    return np.where(h > 0, g, 0.0)


def ajuster_modele(model, classes, portee_max_km, depart=None):
    """Moindres carrés pondérés (poids = nombre de paires), pépite >= 0, portée <= portee_max_km ;
    neuf départs, ou le seul jeu `depart` (réajustement dans un pli)."""
    classes = [c for c in classes if c["pairs"] > 0]
    if len(classes) < 3:
        raise ValueError("Moins de trois classes de distance renseignées.")
    h = np.array([c["h_km"] for c in classes])
    g = np.array([c["gamma_c2"] for c in classes])
    w = np.array([c["pairs"] for c in classes], float)
    if model == "linear":
        cles, bas, haut = ("nugget", "slope"), [0, 0], [np.inf, np.inf]
        departs = [[g[0], max((g[-1] - g[0]) / h[-1], 1e-6)]]
    else:
        cles, bas, haut = ("nugget", "partial_sill", "range_km"), [0, 1e-9, 1e-3], [np.inf, np.inf, portee_max_km]
        departs = [[f * g.max(), (1 - f) * g.max(), a * portee_max_km] for f in (0.05, 0.3, 0.6) for a in (0.1, 0.3, 0.7)]
    if depart is not None:
        departs = [[depart[k] for k in cles]]

    def ecarts(t):
        return np.sqrt(w) * (modele_gamma(h, model, dict(zip(cles, t))) - g)

    meilleur = None
    for x0 in departs:
        x0 = np.clip(np.array(x0, float), np.array(bas) + 1e-9, np.minimum(haut, 1e12) - 1e-9)
        r = least_squares(ecarts, x0, bounds=(bas, haut))
        if meilleur is None or r.cost < meilleur.cost:
            meilleur = r
    p = dict(zip(cles, map(float, meilleur.x)))
    wrmse = float(np.sqrt(np.sum(w * (modele_gamma(h, model, p) - g) ** 2) / w.sum()))
    if model == "linear":
        borne = p["nugget"] < 1e-4 * max(g.max(), 1e-12) or p["slope"] < 1e-9
        return dict(name=model, nugget=p["nugget"], partial_sill=None, range_km=None, slope=p["slope"],
                    weighted_rmse=wrmse, boundary_fit=bool(borne), sill=None)
    borne = (p["nugget"] < 1e-4 * p["partial_sill"] or p["range_km"] > 0.999 * portee_max_km
             or p["range_km"] < 1.01e-3)
    return dict(name=model, nugget=p["nugget"], partial_sill=p["partial_sill"], range_km=p["range_km"], slope=None,
                weighted_rmse=wrmse, boundary_fit=bool(borne), sill=p["nugget"] + p["partial_sill"])


# ---------------------------------------------------------------- krigeage et validation

def distances_km(a, b):
    return np.hypot(a[:, None, 0] - b[None, :, 0], a[:, None, 1] - b[None, :, 1]) / 1000


def krige(points, values, targets, model, params, method, alt_points=None, alt_targets=None, alt_moy=None):
    """Krigeage en voisinage global (forme γ) ; retourne (estimation, variance de krigeage)."""
    n = len(points)
    f = matrice_derive(points[:, 0], points[:, 1], alt_points, method, alt_moy)
    f0 = matrice_derive(targets[:, 0], targets[:, 1], alt_targets, method, alt_moy)
    p = f.shape[1]
    a = np.zeros((n + p, n + p))
    a[:n, :n] = modele_gamma(distances_km(points, points), model, params)
    a[:n, n:] = f
    a[n:, :n] = f.T
    estimation, variance = np.empty(len(targets)), np.empty(len(targets))
    for debut in range(0, len(targets), 20000):
        t = slice(debut, debut + 20000)
        b = np.vstack([modele_gamma(distances_km(points, targets[t]), model, params), f0[t].T])
        solution = np.linalg.solve(a, b)
        lam, mu = solution[:n], solution[n:]
        estimation[t] = lam.T @ values
        variance[t] = np.sum(lam * b[:n], axis=0) + np.sum(mu * f0[t].T, axis=0)
    return estimation, variance


def indicateurs(observe, predit, variance):
    erreur = observe - predit
    sigma = np.sqrt(np.maximum(variance, 1e-300))
    std = erreur / sigma
    return dict(N_valid=int(len(erreur)), ME=float(erreur.mean()), MAE=float(np.abs(erreur).mean()),
                RMSE=float(np.sqrt((erreur ** 2).mean())), Mean_standardized_error=float(std.mean()),
                RMS_standardized_error=float(np.sqrt((std ** 2).mean())),
                coverage_95=float(np.mean(np.abs(erreur) <= 1.96 * sigma)))


def quadrants(points):
    """0 = NE, 1 = NO, 2 = SO, 3 = SE autour du point médian (médiane des X, médiane des Y)."""
    est, nord = points[:, 0] >= np.median(points[:, 0]), points[:, 1] >= np.median(points[:, 1])
    return np.select([est & nord, ~est & nord, ~est & ~nord], [0, 1, 2], 3)


class Jeu:
    """Parcelles d'un composite : coordonnées, valeurs, altitudes, supports, classes et voisinages."""

    def __init__(self, observations):
        self.nums = sorted(observations)
        obs = [observations[n] for n in self.nums]
        self.x = np.array([o[0] for o in obs], float)
        self.y = np.array([o[1] for o in obs], float)
        self.z = np.array([o[2] for o in obs], float)
        self.alt = np.array([o[3] for o in obs], float)
        self.pixels = [o[4] for o in obs]
        self.points = np.column_stack([self.x, self.y])
        n = len(self.z)
        # partage[i, j] : les supports de i et j ont un pixel MODIS commun (paire exclue, voisine purgée)
        self.partage = np.array([[i != j and bool(self.pixels[i] & self.pixels[j]) for j in range(n)]
                                 for i in range(n)])
        self.d = distances_km(self.points, self.points)
        d = self.d[np.triu_indices(n, 1)]
        self.bornes, self.portee_max = classes_distance(d), float(d.max())
        self.bloc = quadrants(self.points)

    def ajuster(self, garde, modele, methode, depart=None):
        """Variogramme des parcelles gardées (paires à supports indépendants), classes et portée maximale
        de l'ensemble complet, puis ajustement."""
        q = np.flatnonzero(garde)
        i, j = np.triu_indices(len(q), 1)
        d, indep = self.d[q[i], q[j]], ~self.partage[q[i], q[j]]
        valeurs = valeurs_methode(self.z[q], self.x[q], self.y[q], self.alt[q], methode)
        return ajuster_modele(modele, variogramme(valeurs, i, j, d, indep, self.bornes), self.portee_max, depart)

    def predire(self, garde, cibles, modele, methode, depart):
        params = self.ajuster(garde, modele, methode, depart)
        return krige(self.points[garde], self.z[garde], self.points[cibles], modele, params, methode,
                     self.alt[garde], self.alt[cibles], self.alt.mean())

    def validation_point(self, modele, methode, params):
        n = len(self.z)
        predit, variance = np.empty(n), np.empty(n)
        for k in range(n):
            garde = ~self.partage[k]
            garde[k] = False
            e, v = self.predire(garde, [k], modele, methode, params)
            predit[k], variance[k] = e[0], v[0]
        return indicateurs(self.z, predit, variance)

    def validation_blocs(self, modele, methode, params):
        predit, variance = np.empty(len(self.z)), np.empty(len(self.z))
        for b in np.unique(self.bloc):
            test = self.bloc == b
            garde = ~test & ~self.partage[test].any(axis=0)
            e, v = self.predire(garde, np.flatnonzero(test), modele, methode, params)
            predit[test], variance[test] = e, v
        return indicateurs(self.z, predit, variance)


def classer(lignes):
    """Règle de choix finale : admissibilité, rang et variante retenue (retenu=True pour une seule ligne)."""
    for l in lignes:
        l["admissible"] = all(RMSSE_ADMIS[0] <= l[k]["RMS_standardized_error"] <= RMSSE_ADMIS[1]
                              for k in ("point", "blocs"))
    admis = sorted((l for l in lignes if l["admissible"]), key=lambda l: l["blocs"]["RMSE"])
    autres = sorted((l for l in lignes if not l["admissible"]), key=lambda l: l["blocs"]["RMSE"])
    choisi = None
    if admis:
        ex_aequo = [l for l in admis if l["blocs"]["RMSE"] - admis[0]["blocs"]["RMSE"] < ECART_DEPARTAGE_C]
        choisi = min(ex_aequo, key=lambda l: l["point"]["RMSE"])
    for rang, l in enumerate(([choisi] if choisi else []) + [l for l in admis if l is not choisi] + autres, 1):
        l["rang"], l["retenu"] = rang, l is choisi
    return choisi


def modeliser(observations, methodes=METHODES, modeles=MODELES, validation=True):
    """observations : {num: (x, y, valeur, altitude, frozenset des pixels du support)}.
    Une ligne par variante : paramètres ajustés sur toutes les parcelles ; avec validation, indicateurs
    au point et en blocs (variogramme réajusté dans chaque pli), admissibilité, rang et variante retenue."""
    jeu = Jeu(observations)
    toutes = np.ones(len(jeu.z), dtype=bool)
    lignes = []
    for methode in methodes:
        for modele in modeles:
            try:
                params = jeu.ajuster(toutes, modele, methode)
                ligne = dict(params, method=methode, n_obs=len(jeu.z), portee_max_km=jeu.portee_max)
                if validation:
                    ligne["point"] = jeu.validation_point(modele, methode, params)
                    ligne["blocs"] = jeu.validation_blocs(modele, methode, params)
            except (ValueError, np.linalg.LinAlgError):
                continue
            lignes.append(ligne)
    if validation and lignes:
        classer(lignes)
    return lignes
