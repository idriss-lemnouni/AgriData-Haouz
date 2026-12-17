"""ERA5-Land horaire de la zone Z6 via l'API historique Open-Meteo (sans compte).

Mailles : les points de grille ERA5-Land (pas 0,1°) les plus proches des 100 parcelles
(application/static/data/parcelles_z6.geojson), réparties dans toute la province.

Deux usages :
- --simulation : les 30 derniers jours complets sur chaque maille, écrits dans
  data/bronze/era5_land.json. Ils calibrent le simulateur IoT (règle du § 3) : chaque parcelle
  suit la maille la plus proche.
- --historique : 2019 à aujourd'hui sur les mêmes mailles, écrits par année dans
  data/bronze/era5/era5_AAAA.csv.gz (zone, cellule, lat, lon, altitude_m, time, t2m, tsol, hsol,
  pluie). Ils servent au calcul des degrés-jours (M5) et au calibrage multi-cellules.

Open-Meteo ne diffuse pas les précipitations d'ERA5-Land : la pluie vient d'ERA5 (0,25°),
au même point. La source de chaque variable est inscrite dans les métadonnées.
L'équivalent Earth Engine (ECMWF/ERA5_LAND/HOURLY) est scripts/gee_exports.py.
"""
import argparse
import csv
from datetime import date, datetime, timedelta, timezone
import gzip
import json
import time

import requests

from acquerir import ROOT

API = "https://archive-api.open-meteo.com/v1/archive"
LAND = ["temperature_2m", "soil_temperature_0_to_7cm", "soil_moisture_0_to_7cm"]
PARCELLES = ROOT / "application/static/data/parcelles_z6.geojson"


def mailles():
    """Points de grille ERA5-Land (multiples de 0,1°) les plus proches des parcelles, triés."""
    features = json.loads(PARCELLES.read_text(encoding="utf-8"))["features"]
    return sorted({(round(f["properties"]["lat"], 1), round(f["properties"]["lon"], 1)) for f in features})


def fetch(points, start, end, variables, model):
    params = dict(latitude=",".join(str(p[0]) for p in points), longitude=",".join(str(p[1]) for p in points),
                  start_date=str(start), end_date=str(end), hourly=",".join(variables), models=model,
                  timezone="GMT")
    for attempt in range(6):
        try:
            response = requests.get(API, params=params, timeout=180)
        except requests.RequestException:
            time.sleep(10 * (attempt + 1))
            continue
        if response.status_code == 429:
            time.sleep(65)
            continue
        if response.status_code >= 500:
            time.sleep(10 * (attempt + 1))
            continue
        response.raise_for_status()
        data = response.json()
        return data if isinstance(data, list) else [data]
    raise RuntimeError("Open-Meteo indisponible")


def simulation(days):
    """Une série par maille : hourly[variable] est une liste de séries, dans l'ordre de cellules."""
    today = date.today()
    points = mailles()
    land = fetch(points, today - timedelta(days=days + 20), today, LAND, "era5_land")
    rain = fetch(points, today - timedelta(days=days + 20), today, ["precipitation"], "era5")
    hours = land[0]["hourly"]["time"]
    if any(a["hourly"]["time"] != hours for a in land):
        raise RuntimeError("Mailles ERA5 sur des horloges différentes")
    rain_by_hour = [dict(zip(r["hourly"]["time"], r["hourly"]["precipitation"])) for r in rain]
    complete = {i for i, t in enumerate(hours)
                if all(a["hourly"][v][i] is not None for a in land for v in LAND)
                and all(r.get(t) is not None for r in rain_by_hour)}
    last = max(i for i in complete if hours[i].endswith("23:00"))
    first = last - days * 24 + 1
    if first < 0 or any(i not in complete for i in range(first, last + 1)):
        raise RuntimeError("Série ERA5 incomplète sur la période demandée")
    hourly = {"time": hours[first:last + 1]}
    for v in LAND:
        hourly[v] = [a["hourly"][v][first:last + 1] for a in land]
    hourly["precipitation"] = [[r[t] for t in hourly["time"]] for r in rain_by_hour]
    cellules = [dict(cellule=f"C{k}", latitude=a["latitude"], longitude=a["longitude"], elevation=a["elevation"])
                for k, a in enumerate(land)]
    out = dict(cellules=cellules,
               timezone="GMT", hourly_units=dict(land[0]["hourly_units"], precipitation="mm"),
               sources={"temperature_2m": "ERA5-Land", "soil_temperature_0_to_7cm": "ERA5-Land",
                        "soil_moisture_0_to_7cm": "ERA5-Land", "precipitation": "ERA5 0,25°"},
               fournisseur="Open-Meteo Historical Weather API",
               extrait_le=datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
               hourly=hourly)
    (ROOT / "data/bronze/era5_land.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    pluie = [sum(serie) for serie in hourly["precipitation"]]
    altitudes = [c["elevation"] for c in cellules]
    print(f"Simulation : {hourly['time'][0]} -> {hourly['time'][-1]} ({len(hourly['time'])} h) sur "
          f"{len(cellules)} mailles ERA5-Land, altitude {min(altitudes):.0f} à {max(altitudes):.0f} m, "
          f"pluie {min(pluie):.1f} à {max(pluie):.1f} mm selon la maille")


def historique(first_year):
    folder = ROOT / "data/bronze/era5"
    folder.mkdir(parents=True, exist_ok=True)
    today = date.today()
    for year in range(first_year, today.year + 1):
        target = folder / f"era5_{year}.csv.gz"
        if target.exists() and year < today.year:
            continue
        end = min(date(year, 12, 31), today)
        land = fetch(mailles(), date(year, 1, 1), end, LAND, "era5_land")
        time.sleep(30)
        rain = fetch(mailles(), date(year, 1, 1), end, ["precipitation"], "era5")
        temp = target.with_suffix(".tmp")
        count = 0
        with gzip.open(temp, "wt", encoding="utf-8", newline="") as file:
            writer = csv.writer(file)
            writer.writerow(("zone", "cellule", "lat", "lon", "altitude_m", "time", "t2m", "tsol", "hsol", "pluie"))
            for k, (a, b) in enumerate(zip(land, rain)):
                h = a["hourly"]
                p = dict(zip(b["hourly"]["time"], b["hourly"]["precipitation"]))
                for i, t in enumerate(h["time"]):
                    if h["temperature_2m"][i] is None:
                        continue
                    writer.writerow(("Z6", f"C{k}", a["latitude"], a["longitude"], a["elevation"], t + ":00Z",
                                     h["temperature_2m"][i], h["soil_temperature_0_to_7cm"][i],
                                     h["soil_moisture_0_to_7cm"][i], p.get(t)))
                    count += 1
        temp.replace(target)
        print(f"{year} : {count} lignes heure-cellule", flush=True)
        time.sleep(30)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--simulation", action="store_true")
    parser.add_argument("--jours", type=int, default=30)
    parser.add_argument("--historique", action="store_true")
    parser.add_argument("--depuis", type=int, default=2019)
    args = parser.parse_args()
    if args.simulation:
        simulation(args.jours)
    if args.historique:
        historique(args.depuis)


if __name__ == "__main__":
    main()
