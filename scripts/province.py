"""MODIS ORNL : krigeage universel par mois sur la province."""
import csv
import gzip
from collections import defaultdict
from datetime import date, timedelta
import json

import numpy as np
from PIL import Image
from pyproj import Transformer
import rasterio
from rasterio.transform import from_origin
from rasterio.warp import reproject, Resampling, calculate_default_transform
from scipy.optimize import least_squares
from scipy.spatial import cKDTree
from scipy.spatial.distance import pdist
from shapely import contains_xy
from shapely.geometry import shape
from shapely.ops import transform

from acquerir import ROOT, BOUNDARY, BRONZE, read_json
from krigeage import krige, variogram
from geostat_parcelles import qc_modis

SIN = "+proj=sinu +R=6371007.181 +units=m +no_defs"
UTM = "EPSG:32629"
STATIC = ROOT / "application/static/province"


def fit(points, values):
    indices = np.random.default_rng(42).choice(len(points), min(320, len(points)), replace=False)
    xy, z = points[indices], values[indices]
    mid = np.median(xy, axis=0)
    terms = np.column_stack((np.ones(len(xy)), (xy-mid)/10000))
    bins = np.linspace(0, np.quantile(pdist(xy)/1000, .65), 16)
    blocks = (xy[:, 0] > mid[0]).astype(int) + 2*(xy[:, 1] > mid[1])
    models = []
    for model in ("spherical", "exponential", "gaussian"):
        def adjust(train):
            design = terms[train]
            res = z[train] - design @ np.linalg.lstsq(design, z[train], rcond=None)[0]
            lag, gamma = pdist(xy[train])/1000, .5*pdist(res[:, None])**2
            group = np.digitize(lag, bins)-1
            classes = [group == i for i in range(len(bins)-1) if np.count_nonzero(group == i) >= 8]
            h = np.array([lag[k].mean() for k in classes])
            g = np.array([gamma[k].mean() for k in classes])
            weights = np.sqrt([k.sum() for k in classes])
            var = max(float(np.var(res)), .01)
            def params(p):
                return dict(nugget=p[0], partial_sill=p[1], range_km=p[2])
            result = least_squares(lambda p: (variogram(h, model, params(p))-g)*weights,
                                   [var*.1, var, 12], bounds=([1e-5, .001, 1], [var*8, var*20, 150]))
            return params(result.x)

        errors, standardized = [], []
        for block in np.unique(blocks):
            train = blocks != block
            pred, variance = krige(xy[train], z[train], xy[~train], model, adjust(train), "universal")
            error = pred-z[~train]
            errors.extend(error)
            standardized.extend(error / np.sqrt(np.maximum(variance, 1e-5)))
        models.append(dict(modele=model, **adjust(np.ones(len(z), dtype=bool)),
                           me=float(np.mean(errors)), rmse=float(np.sqrt(np.mean(np.square(errors)))),
                           rmse_std=float(np.sqrt(np.mean(np.square(standardized)))),
                           n_obs=len(points), n_ajustement=len(xy)))
    return models


def observations():
    geom = shape(json.loads(BOUNDARY.read_text(encoding="utf-8"))["features"][0]["geometry"])
    region = transform(Transformer.from_crs(4326, UTM, always_xy=True).transform, geom)
    convert = Transformer.from_crs(SIN, UTM, always_xy=True)
    dates = {}
    for path in sorted([*BRONZE.glob("*_LST_Day_1km.json"),*BRONZE.glob("*_LST_Day_1km.json.gz")]):
        qcpath = path.with_name(path.name.replace("LST_Day_1km", "QC_Day"))
        if not qcpath.exists() and qcpath.suffix==".gz":
            qcpath=qcpath.with_suffix("")
        if not qcpath.exists() and qcpath.suffix==".json" and qcpath.with_suffix(".json.gz").exists():
            qcpath=qcpath.with_suffix(".json.gz")
        if not qcpath.exists():
            print(f"Qualité en cours d'acquisition : {path.name}",flush=True)
            continue
        raw, qc = [read_json(p) for p in (path,qcpath)]
        fields = ("nrows", "ncols", "xllcorner", "yllcorner", "cellsize")
        if any(raw[k] != qc[k] for k in fields):
            raise ValueError(f"Grilles incompatibles : {path}")
        row, col = np.indices((raw["nrows"], raw["ncols"]))
        cell = raw["cellsize"]
        x, y = convert.transform(float(raw["xllcorner"])+(col.ravel()+.5)*cell,
                                 float(raw["yllcorner"])+(raw["nrows"]-row.ravel()-.5)*cell)
        inside = contains_xy(region,x,y)
        xy=np.column_stack((x[inside],y[inside]))
        quality = {q["calendar_date"]: np.array(q["data"]) for q in qc["subset"]}
        for item in raw["subset"]:
            d = item["calendar_date"]
            values, q = np.array(item["data"]), quality[d]
            ok = inside & qc_modis(q, values)
            dates[d]=(xy,np.where(ok[inside],values[inside]*.02-273.15,np.nan))
    return region, dates


def render(region, xy, z, best, month):
    west, south, east, north = region.bounds
    step = 500
    width, height = int(np.ceil((east-west)/step)), int(np.ceil((north-south)/step))
    affine = from_origin(west, north, step, step)
    r, c = np.indices((height, width))
    x, y = west+(c.ravel()+.5)*step, north-(r.ravel()+.5)*step
    mask = contains_xy(region, x, y)
    targets = np.column_stack((x[mask], y[mask]))
    _, neighbors = cKDTree(xy).query(targets, k=16)
    vals = np.array([krige(xy[ii], z[ii], target[None], best["modele"], best, "universal")
                     for ii, target in zip(neighbors, targets)])[:, :, 0]
    outputs = []
    folder = STATIC / month
    folder.mkdir(parents=True, exist_ok=True)
    for field, values in (("temperature", vals[:, 0]), ("incertitude", np.sqrt(np.maximum(vals[:, 1], 0)))):
        grid = np.full(width*height, -9999., dtype=np.float32)
        grid[mask] = values
        grid = grid.reshape(height, width)
        outputs.append(grid)
        with rasterio.open(folder / f"{field}.tif", "w", driver="GTiff", width=width, height=height,
                           count=1, dtype="float32", crs=UTM, transform=affine, nodata=-9999,
                           compress="deflate") as out:
            out.write(grid, 1)
            out.update_tags(zone="Al Haouz ADM2", source="MODIS/061/MOD11A2 ORNL", mois=month)
    dst, w, h = calculate_default_transform(UTM, "EPSG:4326", width, height, west, north-height*step,
                                            west+width*step, north)
    display = np.empty((h,w), dtype=np.float32)
    reproject(outputs[0], display, src_transform=affine, src_crs=UTM, src_nodata=-9999,
              dst_transform=dst, dst_crs="EPSG:4326", dst_nodata=-9999, resampling=Resampling.bilinear)
    good = display != -9999
    rgba = np.zeros((h,w,4), dtype=np.uint8)
    scale = np.clip((display[good]+10)/65, 0, 1)
    for j, ramp in enumerate(((40,235,169), (105,210,53), (172,109,38))):
        rgba[:,:,j][good] = np.interp(scale, [0,.55,1], ramp)
    rgba[:,:,3][good] = 220
    Image.fromarray(rgba).save(folder / "temperature.png")
    return dict(mois=month, bounds=[[dst.f+h*dst.e,dst.c],[dst.f,dst.c+w*dst.a]],
                cellules=int(mask.sum()), min_c=float(vals[:,0].min()), max_c=float(vals[:,0].max()), **best)


def main():
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("--annee-cartes",type=int,help="Limiter le rendu mensuel, en conservant tous les composites CSV.")
    parser.add_argument("--reprendre-cartes",action="store_true",help="Réutiliser les cartes et modèles mensuels déjà vérifiés.")
    args=parser.parse_args()
    region, dates = observations()
    if not dates:
        raise SystemExit("Exécuter scripts/acquerir.py.")
    monthly = defaultdict(list)
    for day, (xy, z) in sorted(dates.items()):
        dt = date.fromisoformat(day)
        span = min(8, (date(dt.year+1,1,1)-dt).days)
        days = [str(dt+timedelta(days=i))[:7] for i in range(span)]
        for month in sorted(set(days)):
            monthly[month].append((xy,z,days.count(month)))
    cards, records = [], []
    if args.reprendre_cartes:
        old=read_json(STATIC/"manifest.json")
        cards,records=old["cartes"],old["modeles"]
        monthly.clear()
    for month, samples in sorted(monthly.items()):
        if args.annee_cartes and not month.startswith(str(args.annee_cartes)):
            continue
        duration = sum(n for _,_,n in samples)
        if duration < 23:
            continue
        xy = samples[0][0]
        if any(not np.array_equal(xy,g) for g,_,_ in samples):
            raise ValueError(f"Grilles incompatibles : {month}")
        stack = np.array([v for _,v,_ in samples])
        weights = np.array([n for _,_,n in samples])[:,None]
        count = np.sum(np.isfinite(stack)*weights, axis=0)
        valid = count >= 8
        z = np.nansum(stack*weights, axis=0)[valid] / count[valid]
        models = fit(xy[valid],z)
        best = min(models,key=lambda m:m["rmse"])
        cards.append(dict(jours_couverts=duration, **render(region,xy[valid],z,best,month)))
        records.extend(dict(mois=month,**m) for m in models)
        print(month,len(z),best["modele"],round(best["rmse"],3),flush=True)
    STATIC.mkdir(parents=True,exist_ok=True)
    (STATIC/"manifest.json").write_text(json.dumps(dict(zone="Z6",province="Al Haouz",
       area_km2=region.area/1e6, dates_composites=sorted(dates), cartes=cards, modeles=records),indent=2),
       encoding="utf-8")


if __name__ == "__main__":
    main()
