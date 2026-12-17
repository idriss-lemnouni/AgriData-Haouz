"""Bronze VIIRS NOAA-20 : GeoTIFF VJ121A2.002 (LST_Day_1KM + QC_Day) vers le format bronze commun.

À partir du 1er décembre 2026, Terra n'acquiert plus et la série LST passe sur VIIRS NOAA-20.
Les GeoTIFF (export AppEEARS ou Earth Engine, produit NASA VJ121A2.002) doivent porter leur SCR.
Le script échantillonne LST et QC brut au centre de chaque pixel de la grille sinusoïdale MODIS
de l'emprise (même pixel_id que MOD11A2 et VNP21A2) ; le filtre qualité reste en silver (lac.py).

Sortie : data/bronze/viirs/vj121_AAAA-MM-JJ.csv.gz, colonnes
zone, date, x, y, pixel_id, lst_c, qc, source, version_schema (source VIIRS_NOAA20, version 2).
Exemple : python scripts/viirs.py 2026-12-03 VJ121A2_LST_Day_1KM.tif VJ121A2_QC_Day.tif
"""
import argparse
import csv
from datetime import date
import gzip

import numpy as np
import rasterio
from rasterio.warp import transform
from shapely import contains_xy

from acquerir import PRODUCTS, ROOT, read_json
from bronze_lst import footprint
from geostat_parcelles import SIN, STEP, XMIN, YMAX, pixel_centres, pixel_ids


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("date", help="Date de début du composite VJ121A2 (AAAA-MM-JJ)")
    parser.add_argument("lst", help="GeoTIFF LST_Day_1KM (DN bruts)")
    parser.add_argument("qc", help="GeoTIFF QC_Day (8 bits bruts)")
    parser.add_argument("--echelle", type=float, default=.02, help="1 si le GeoTIFF est déjà en kelvins")
    args = parser.parse_args()
    day = date.fromisoformat(args.date).isoformat()
    folder, (lst_band, _), _ = PRODUCTS["MOD11A2"]
    template = read_json(next(iter([*folder.glob(f"*_{lst_band}.json"), *folder.glob(f"*_{lst_band}.json.gz")])))
    rows, cols = pixel_ids(template)
    x, y = pixel_centres(rows, cols)
    inside = contains_xy(footprint(), x, y)
    rows, cols, x, y = rows[inside], cols[inside], x[inside], y[inside]
    sx = XMIN + (cols + .5) * STEP
    sy = YMAX - (rows + .5) * STEP
    target = ROOT / "data/bronze/viirs" / f"vj121_{day}.csv.gz"
    target.parent.mkdir(parents=True, exist_ok=True)
    kept = 0
    with rasterio.open(args.lst) as lst, rasterio.open(args.qc) as qc, \
            gzip.open(target, "wt", encoding="utf-8", newline="") as file:
        lx, ly = transform(SIN, lst.crs, sx, sy)
        qx, qy = transform(SIN, qc.crs, sx, sy)
        values = np.array([v[0] for v in lst.sample(zip(lx, ly), masked=True)], dtype=object)
        flags = np.array([q[0] for q in qc.sample(zip(qx, qy), masked=True)], dtype=object)
        writer = csv.writer(file)
        writer.writerow(("zone", "date", "x", "y", "pixel_id", "lst_c", "qc", "source", "version_schema"))
        for i in range(len(rows)):
            raw, flag = values[i], flags[i]
            produced = not np.ma.is_masked(raw) and float(raw) > 0
            lst_c = round(float(raw) * args.echelle - 273.15, 2) if produced else ""
            writer.writerow(("Z6", day, round(x[i], 1), round(y[i], 1), f"{rows[i]}:{cols[i]}", lst_c,
                             "" if np.ma.is_masked(flag) else int(flag), "VIIRS_NOAA20", 2))
            kept += produced
    print(f"{target.name} : {len(rows)} pixels de l'emprise, {kept} produits")


if __name__ == "__main__":
    main()
