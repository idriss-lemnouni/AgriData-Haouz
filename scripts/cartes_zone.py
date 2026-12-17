"""F12 : cartes mensuelles krigées de la zone Z6 (province d'Al Haouz), à partir des modèles M4 (gold/variogrammes).

Chaque mois modélisé a, dans gold/variogrammes (grain « mensuel »), les LST mensuelles des parcelles
(colonne valeurs : x, y, °C, altitude) et les 12 variantes ajustées et validées. La carte du mois utilise
la variante retenue par la règle du protocole final (RMSSE entre 0,7 et 1,3 au point et en blocs, puis
plus petite RMSE en blocs, départage à 0,02 °C par la RMSE au point) ; si aucune n'est admissible, la
variante classée première, signalée dans le manifeste (admissible = false).
Grille de F7 (scripts/krigeage.py) : EPSG:32629, pas de 500 m calé sur la province, cellule gardée si
son centre est dans le polygone ; altitude des cellules (dérive externe) lue dans
data/zone/mnt_grille_utm29n.tif (GLO-30 moyenné par cellule, déjà extrait ; jamais redemandé à GEE ici).

Sorties par mois : temperature.tif, incertitude.tif (écart-type de krigeage), temperature.png
(reprojeté en WGS 84 pour Leaflet) dans data/gold/cartes/Z6/AAAA-MM/, plus manifest.json ;
copie dans HDFS_ROOT/gold/geotiff/Z6/AAAA-MM/ quand le lac est sur HDFS.
"""
import argparse
import json
import os
from pathlib import Path

import numpy as np
from PIL import Image
import rasterio
from rasterio.warp import Resampling, calculate_default_transform, reproject

from geostat_parcelles import krige
from krigeage import MNT_GRILLE, NODATA, centres, masque_zone, profil_grille

ROOT = Path(__file__).resolve().parents[1]
SORTIE = ROOT / "data/gold/cartes/Z6"
PIXELS_PNG = 4                      # pixels PNG par cellule de 500 m (rendu WGS 84)
# RdYlBu inversé (ColorBrewer, 11 classes) : lisible pour les daltoniens, froid en bleu, chaud en rouge.
RAMPE = ["#313695", "#4575b4", "#74add1", "#abd9e9", "#e0f3f8", "#ffffbf", "#fee090", "#fdae61",
         "#f46d43", "#d73027", "#a50026"]
REGLE = ("Variante retenue chaque mois par la règle du protocole final : RMSSE entre 0,7 et 1,3 au point et en "
         "4 blocs, puis plus petite RMSE en blocs (départage à 0,02 °C par la RMSE au point) ; à défaut de "
         "variante admissible, la variante classée première")


class Grille:
    """Grille de F7 : profil rasterio, centres des cellules de la province et altitude GLO-30."""

    def __init__(self):
        self.profil = profil_grille()
        xs, ys = centres(self.profil)
        self.dedans = masque_zone(self.profil)
        self.cibles = np.column_stack([xs[self.dedans], ys[self.dedans]])
        if not MNT_GRILLE.is_file():
            raise SystemExit(f"{MNT_GRILLE} absent : altitude de la grille requise pour la dérive externe")
        with rasterio.open(MNT_GRILLE) as f:
            if f.transform != self.profil["transform"] or f.shape != self.dedans.shape:
                raise SystemExit("MNT de la grille non aligné sur la grille de F7")
            self.altitude = f.read(1).astype(float)[self.dedans]


def kriger(valeurs, ligne, grille):
    """valeurs : {num: [x, y, lst, altitude]} ; ligne : variante de gold/variogrammes."""
    nums = sorted(valeurs)
    points = np.array([valeurs[n][:2] for n in nums], dtype=float)
    z = np.array([valeurs[n][2] for n in nums], dtype=float)
    alt = np.array([valeurs[n][3] for n in nums], dtype=float)
    if ligne["modele"] == "linear":
        params = dict(nugget=ligne["pepite"], slope=ligne["pente"])
    else:
        params = dict(nugget=ligne["pepite"], partial_sill=ligne["palier"] - ligne["pepite"],
                      range_km=ligne["portee_m"] / 1000)
    estimation, variance = krige(points, z, grille.cibles, ligne["modele"], params, ligne["methode"], alt,
                                 grille.altitude, alt.mean())
    forme = grille.dedans.shape
    temperature = np.full(forme, NODATA, dtype=np.float32)
    ecart = np.full(forme, NODATA, dtype=np.float32)
    temperature[grille.dedans] = estimation
    ecart[grille.dedans] = np.sqrt(np.maximum(variance, 0))
    return temperature, ecart


def ecrire_tif(path, array, description, tags, profil):
    with rasterio.open(path, "w", **profil) as dst:
        dst.write(array, 1)
        dst.set_band_description(1, description)
        dst.update_tags(**tags)


def cadre_png(profil):
    """Grille WGS 84 du rendu PNG et ses bornes Leaflet [[sud, ouest], [nord, est]]."""
    t, w, h = profil["transform"], profil["width"], profil["height"]
    transform, width, height = calculate_default_transform(
        profil["crs"], "EPSG:4326", w, h, t.c, t.f + h * t.e, t.c + w * t.a, t.f,
        dst_width=w * PIXELS_PNG, dst_height=h * PIXELS_PNG)
    west, north = transform.c, transform.f
    east, south = west + width * transform.a, north + height * transform.e
    return transform, width, height, [[round(south, 6), round(west, 6)], [round(north, 6), round(east, 6)]]


def ecrire_png(path, array, vmin, vmax, profil):
    """Rendu RGBA reprojeté en EPSG:4326 (plus proche voisin), transparent hors de la province."""
    dst_transform, width, height, _ = cadre_png(profil)
    warped = np.full((height, width), NODATA, dtype=np.float32)
    reproject(array, warped, src_transform=profil["transform"], src_crs=profil["crs"], src_nodata=NODATA,
              dst_transform=dst_transform, dst_crs="EPSG:4326", dst_nodata=NODATA, resampling=Resampling.nearest)
    stops = np.array([[int(c[i:i + 2], 16) for i in (1, 3, 5)] for c in RAMPE], dtype=float)
    valid = (warped != NODATA) & np.isfinite(warped)
    t = np.clip((np.where(valid, warped, vmin) - vmin) / max(vmax - vmin, 1e-6), 0, 1) * (len(RAMPE) - 1)
    low = np.floor(t).astype(int).clip(0, len(RAMPE) - 2)
    frac = (t - low)[..., None]
    rgb = stops[low] * (1 - frac) + stops[low + 1] * frac
    rgba = np.dstack([rgb, np.where(valid, 230, 0)]).astype(np.uint8)
    Image.fromarray(rgba, "RGBA").save(path, optimize=True)


def choisir(lignes):
    """Variante retenue du mois ; à défaut (aucune admissible), la variante de rang 1."""
    return next((l for l in lignes if l["retenu"]), None) or min(lignes, key=lambda l: l["rang"])


def produire(mois, lignes, grille):
    """lignes : les variantes mensuelles du mois (dict). Retourne la fiche du manifeste."""
    retenu = choisir(lignes)
    temperature, ecart = kriger(json.loads(retenu["valeurs"]), retenu, grille)
    dossier = SORTIE / mois
    dossier.mkdir(parents=True, exist_ok=True)
    profil = dict(grille.profil, nodata=NODATA)
    tags = dict(period=mois, kriging=f"Krigeage {retenu['methode']}", variogram=retenu["modele"],
                variante=f"{retenu['modele']}_{retenu['methode']}", rang=str(retenu["rang"]),
                source="NASA LP DAAC MOD11A2.061 via ORNL DAAC TESViS ; modèle AgriData M4 (Spark)",
                mask="province d'Al Haouz (FAO GAUL 2025) ; centre de cellule dans le polygone")
    ecrire_tif(dossier / "temperature.tif", temperature, "LST diurne estimée (°C)", tags, profil)
    ecrire_tif(dossier / "incertitude.tif", ecart, "Écart-type de krigeage (°C)", tags, profil)
    valid = (temperature != NODATA) & np.isfinite(temperature)
    vmin, vmax = float(temperature[valid].min()), float(temperature[valid].max())
    ecrire_png(dossier / "temperature.png", temperature, vmin, vmax, profil)
    return dict(mois=mois, modele=retenu["modele"], methode=retenu["methode"], rang=retenu["rang"],
                admissible=bool(retenu["admissible"]), pepite=retenu["pepite"], palier=retenu["palier"],
                portee_m=retenu["portee_m"], pente=retenu["pente"], rmse=retenu["rmse"], rmsse=retenu["rmse_std"],
                rmse_blocs=retenu["rmse_blocs"], rmsse_blocs=retenu["rmse_std_blocs"], me=retenu["me"],
                n_obs=retenu["n_obs"], admissibles=sum(bool(l["admissible"]) for l in lignes),
                cellules=int(valid.sum()), min_c=round(vmin, 3), max_c=round(vmax, 3),
                moyenne_c=round(float(temperature[valid].mean()), 3),
                ecart_type_max=round(float(ecart[valid].max()), 3))


def vers_hdfs(spark, root, mois_list):
    jvm = spark._jvm
    conf = spark._jsc.hadoopConfiguration()
    for mois in mois_list:
        dest = jvm.org.apache.hadoop.fs.Path(f"{root}/gold/geotiff/Z6/{mois}")
        fs = dest.getFileSystem(conf)
        fs.mkdirs(dest)
        for fichier in sorted((SORTIE / mois).iterdir()):
            fs.copyFromLocalFile(False, True, jvm.org.apache.hadoop.fs.Path(fichier.resolve().as_uri()),
                                 jvm.org.apache.hadoop.fs.Path(f"{root}/gold/geotiff/Z6/{mois}/{fichier.name}"))
    dest = jvm.org.apache.hadoop.fs.Path(f"{root}/gold/geotiff/Z6/manifest.json")
    dest.getFileSystem(conf).copyFromLocalFile(False, True, jvm.org.apache.hadoop.fs.Path(
        (SORTIE / "manifest.json").resolve().as_uri()), dest)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mois", nargs="*", help="AAAA-MM (tous les mois modélisés par défaut)")
    args = parser.parse_args()
    from pyspark.sql import SparkSession
    spark = SparkSession.builder.appName("AgriData-Z6-Cartes").config("spark.sql.session.timeZone", "UTC").getOrCreate()
    spark.sparkContext.setLogLevel("WARN")
    root = os.environ.get("HDFS_ROOT", "file:///projet/data/lake")
    rows = (spark.read.parquet(root + "/gold/variogrammes")
            .where("grain = 'mensuel' AND zone = 'Z6' AND valeurs IS NOT NULL").collect())
    par_mois = {}
    for r in rows:
        par_mois.setdefault(r.date.strftime("%Y-%m"), []).append(r.asDict())
    wanted = sorted(set(args.mois) & set(par_mois)) if args.mois else sorted(par_mois)
    grille = Grille()
    cartes = [produire(m, par_mois[m], grille) for m in wanted]
    manifest_path = SORTIE / "manifest.json"
    previous = json.loads(manifest_path.read_text(encoding="utf-8"))["cartes"] if manifest_path.exists() and args.mois else []
    merged = {c["mois"]: c for c in previous} | {c["mois"]: c for c in cartes}
    t = grille.profil["transform"]
    manifest = dict(zone="Z6", crs=str(grille.profil["crs"]), bounds=cadre_png(grille.profil)[3], rampe=RAMPE,
                    grille=dict(x0=t.c, y1=t.f, pas_m=t.a, colonnes=grille.profil["width"],
                                lignes=grille.profil["height"], cellules_valides=int(grille.dedans.sum())),
                    regle=REGLE, cartes=[merged[m] for m in sorted(merged)])
    SORTIE.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    if root.startswith("hdfs://"):
        vers_hdfs(spark, root, wanted)
    print(f"F12 : {len(cartes)} cartes mensuelles ({wanted[0] if wanted else '-'} à {wanted[-1] if wanted else '-'}), "
          f"{int(grille.dedans.sum())} cellules de 500 m dans la province")
    for c in cartes[-3:]:
        portee = f"portée {c['portee_m'] / 1000:.1f} km" if c["portee_m"] else f"pente {c['pente']:.4f}"
        print(f"  {c['mois']} {c['modele']} {c['methode']} (rang {c['rang']}), {portee}, RMSE blocs "
              f"{c['rmse_blocs']:.3f}, {c['min_c']:.1f} à {c['max_c']:.1f} °C")
    spark.stop()


if __name__ == "__main__":
    main()
