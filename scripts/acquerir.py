"""Télécharge les sous-ensembles LST NASA ORNL (MOD11A2 MODIS Terra et VNP21A2 VIIRS S-NPP)
pour la zone Z6 : la province d'Al Haouz (contour FAO GAUL 2025 repris de l'application AgriParcelles)."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import gzip
import time
from urllib.parse import urlencode
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
BRONZE = ROOT / "data/bronze/modis"
# Zone Z6 = province d'Al Haouz, contour FAO GAUL 2025 niveau 2 (WGS 84), le même que F7 (config.json)
BOUNDARY = ROOT / "application/static/geostat/zone_z6.geojson"
ORNL = "https://modis.ornl.gov/rst/api/v1/{}/subset"
# Produit ORNL -> (dossier bronze, bandes LST et QC, dernier composite diffusé)
# VNP21A2 (VIIRS S-NPP, algorithme VNP21 identique à VJ121 sur NOAA-20) couvre le
# recouvrement 2019-2024 avec MODIS sans compte Earthdata ; il sert à la calibration.
PRODUCTS = {"MOD11A2": (BRONZE, ("LST_Day_1km", "QC_Day"), None),
            "VNP21A2": (ROOT / "data/bronze/viirs_ornl", ("LST_Day_1KM", "QC_Day"), "A2024113")}


def read_json(path):
    if path.suffix==".gz":
        with gzip.open(path,"rt",encoding="utf-8") as file:
            return json.load(file)
    return json.loads(path.read_text(encoding="utf-8"))

def fetch(url):
    with urlopen(url, timeout=150) as response:
        return json.load(response)


def save(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    temp.replace(path)


def subset(key):
    product, start, end, band = key
    folder = PRODUCTS[product][0]
    target = folder / f"{start}_{end}_{band}.json"
    if target.exists() or target.with_suffix('.json.gz').exists():
        return
    query = urlencode(dict(latitude=31.35, longitude=-7.94, band=band,
                           startDate=start, endDate=end, kmAboveBelow=78, kmLeftRight=90))
    for attempt in range(4):
        try:
            data = fetch(f"{ORNL.format(product)}?{query}")
            break
        except OSError:
            if attempt == 3:
                raise
            time.sleep(30 * (attempt + 1))
    if not data.get("subset"):
        raise RuntimeError(f"Sous-ensemble vide : {key}")
    save(target, data)
    print(target.name, len(data["subset"]), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--produit", choices=sorted(PRODUCTS), default="MOD11A2")
    parser.add_argument("--historique", action="store_true")
    parser.add_argument("--annee", type=int)
    args = parser.parse_args()
    folder, bands, last = PRODUCTS[args.produit]
    folder.mkdir(parents=True, exist_ok=True)
    if not BOUNDARY.exists():
        raise SystemExit(f"{BOUNDARY} manquant : copier le contour de la zone Z6 (FAO GAUL 2025) depuis "
                         "application/static/geostat/ de l'application AgriParcelles finale")
    periods = [("A2026001", "A2026025"), ("A2026097", "A2026121"),
               ("A2026193", "A2026217"), ("A2026273", "A2026297")]
    if args.historique or args.annee:
        # Fenêtres de 5 composites de 8 jours (limite ORNL de 10 dates par requête)
        final_year, final_day = (int(last[1:5]), int(last[5:])) if last else (2026, 329)
        periods = [(f"A{year}{start:03d}", f"A{year}{min(start+32, limit):03d}")
                   for year in ([args.annee] if args.annee else range(2019, final_year + 1))
                   for limit in [final_day if year == final_year else 361]
                   for start in range(1, limit+1, 40)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(subset, [(args.produit, start, end, band) for start, end in periods
                              for band in bands]))


if __name__ == "__main__":
    main()
