"""Bronze LST : sous-ensembles ORNL (MOD11A2 et VNP21A2) aplatis en CSV par composite.

Une ligne par pixel 1 km et par composite de 8 jours, QC brut conservé : le filtre qualité
s'applique en silver (Spark), ce qui permet de compter les pixels rejetés par date.
Emprise : zone Z6 = province d'Al Haouz (FAO GAUL 2025) élargie de 2 km : les 100 parcelles sont dans
la province et chaque pixel qui touche une parcelle a son centre à moins de 700 m d'elle.

Sorties :
- data/bronze/lst/AAAA-MM-JJ.csv.gz    MODIS Terra MOD11A2.061, version_schema 1
- data/bronze/viirs/AAAA-MM-JJ.csv.gz  VIIRS S-NPP VNP21A2.002, version_schema 2
Colonnes : zone, date, x, y, pixel_id, lst_c, qc, source, version_schema
(x, y = centre du pixel en EPSG:32629 ; lst_c vide si le DN vaut 0).
"""
import argparse
import csv
import gzip
import json

import numpy as np
from pyproj import Transformer
from shapely import contains_xy
from shapely.geometry import shape
from shapely.ops import transform

from acquerir import BOUNDARY, PRODUCTS, ROOT, read_json
from geostat_parcelles import pixel_centres, pixel_ids

SOURCES = {"MOD11A2": ("lst", "MODIS", 1), "VNP21A2": ("viirs", "VIIRS_SNPP", 2)}


def footprint():
    geom = shape(json.loads(BOUNDARY.read_text(encoding="utf-8"))["features"][0]["geometry"])
    utm = transform(Transformer.from_crs(4326, 32629, always_xy=True).transform, geom)
    return utm.buffer(2000)


def convert(product, force=False):
    folder, (lst_band, qc_band), _ = PRODUCTS[product]
    target_name, source, version = SOURCES[product]
    target = ROOT / "data/bronze" / target_name
    target.mkdir(parents=True, exist_ok=True)
    area = footprint()
    written = rows = 0
    for path in sorted([*folder.glob(f"*_{lst_band}.json"), *folder.glob(f"*_{lst_band}.json.gz")]):
        qpath = path.with_name(path.name.replace(lst_band, qc_band))
        if not qpath.exists():
            print(f"QC absent : {path.name}")
            continue
        lst, qc = read_json(path), read_json(qpath)
        if any(lst[k] != qc[k] for k in ("nrows", "ncols", "xllcorner", "yllcorner", "cellsize")):
            raise ValueError(f"Grilles LST et QC différentes : {path.name}")
        r, c = pixel_ids(lst)
        x, y = pixel_centres(r, c)
        inside = contains_xy(area, x, y)
        ids = [f"{a}:{b}" for a, b in zip(r[inside], c[inside])]
        xs, ys = np.round(x[inside], 1), np.round(y[inside], 1)
        quality = {q["calendar_date"]: np.asarray(q["data"]) for q in qc["subset"]}
        for item in lst["subset"]:
            day = item["calendar_date"]
            out = target / f"{day}.csv.gz"
            if out.exists() and not force:
                continue
            raw = np.asarray(item["data"])[inside]
            q = quality[day][inside]
            temp = out.with_suffix(".tmp")
            with gzip.open(temp, "wt", encoding="utf-8", newline="", compresslevel=6) as file:
                writer = csv.writer(file)
                writer.writerow(("zone", "date", "x", "y", "pixel_id", "lst_c", "qc", "source", "version_schema"))
                for i, pid in enumerate(ids):
                    value = "" if raw[i] <= 0 else round(raw[i] * .02 - 273.15, 2)
                    writer.writerow(("Z6", day, xs[i], ys[i], pid, value, int(q[i]), source, version))
            temp.replace(out)
            written += 1
            rows += len(ids)
    print(f"{product} : {written} composites écrits, {rows} lignes pixel-date")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--produit", choices=sorted(SOURCES), nargs="*", default=sorted(SOURCES))
    parser.add_argument("--forcer", action="store_true", help="Réécrire les composites existants")
    args = parser.parse_args()
    for product in args.produit:
        convert(product, args.forcer)


if __name__ == "__main__":
    main()
