"""Référentiel pivot du groupe Z6 : les 100 parcelles finales de la géostatistique.

Le cahier des charges impose que les 100 parcelles digitalisées pour la géostatistique
soient les entités partagées par toutes les bases. Ce sont les 15 parcelles initiales et les
85 champs repérés au NDVI Sentinel-2 d'octobre 2026, répartis par secteur dans toute la
province d'Al Haouz (base finale d'AgriParcelles). Ce script :
- migre les identifiants historiques Z6-001 vers le format imposé Z6-0001 (annexe 8) ;
- exporte les 100 contours en GeoJSON WGS 84 (application/static/data/parcelles_z6.geojson),
  sans le nom de l'agriculteur, avec l'altitude du projet de géostatistique ;
- signale par l'attribut dans_province si le contour est entièrement dans la zone Z6
  (polygone FAO GAUL 2025 de la province, information d'affichage : aucune parcelle n'est exclue) ;
- écrit data/processed/support_modis.csv : part de chaque parcelle dans chaque pixel MODIS de 1 km
  (grille sinusoïdale), lue par le lac pour la valeur LST des parcelles (M2, M4).
"""
import csv
import json
import sys

from shapely.geometry import shape
from acquerir import ROOT, BOUNDARY
sys.path.insert(0, str(ROOT / "application"))
from app import ouvrir_base, CHAMPS, vers_feature  # noqa: E402


def main():
    boundary = shape(json.loads(BOUNDARY.read_text(encoding="utf-8"))["features"][0]["geometry"])
    mapping = []
    with ouvrir_base() as conn, conn:
        for row in conn.execute("SELECT id,num_parcelle FROM parcelles ORDER BY id").fetchall():
            old = row["num_parcelle"]
            zone, serial = old.split("-")
            if zone != "Z6":
                raise ValueError(old)
            new = f"Z6-{int(serial):04d}"
            mapping.append((int(row["id"]), f"Z6-{int(serial):03d}", new))
            if new != old:
                conn.execute("UPDATE parcelles SET num_parcelle=? WHERE id=?", (new, row["id"]))
        altitudes = {r[0]: r[1] for r in conn.execute(
            "SELECT parcelle_id, altitude_m FROM geostat_observations")}
        features = [vers_feature(row) for row in conn.execute(CHAMPS + " ORDER BY p.id")]
        ids = {row["num_parcelle"]: row["id"] for row in conn.execute("SELECT id,num_parcelle FROM parcelles")}
    outside = []
    for feature in features:
        p = feature["properties"]
        geom = shape(feature["geometry"])
        p.pop("agriculteur", None)
        p["altitude_m"] = round(float(altitudes.get(ids[p["num_parcelle"]], 0) or 0), 1)
        p["dans_province"] = bool(boundary.covers(geom))
        centre = geom.representative_point()
        p["lon"], p["lat"] = round(centre.x, 6), round(centre.y, 6)
        if not p["dans_province"]:
            outside.append(p["num_parcelle"])
    (ROOT / "application/static/data/parcelles_z6.geojson").write_text(
        json.dumps({"type": "FeatureCollection", "features": features}, ensure_ascii=False), encoding="utf-8")
    (ROOT / "data/processed/parcelles_hors_province.json").write_text(json.dumps(outside), encoding="utf-8")
    with (ROOT / "data/processed/correspondance_parcelles.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(("id", "ancien", "num_parcelle"))
        writer.writerows(mapping)
    from geostat_parcelles import ecrire_support
    from shapely import wkt
    # Support MODIS calculé sur les contours de l'étude (data/zone/parcelles_100.csv, 6 décimales), ceux de
    # l'extraction LST de référence ; à défaut, sur le contour de la base (double précision).
    reference = {}
    etude = ROOT / "data/zone/parcelles_100.csv"
    if etude.exists():
        with etude.open(encoding="utf-8", newline="") as file:
            reference = {r["parcel_id"]: wkt.loads(r["geometrie_wkt_wgs84"]) for r in csv.DictReader(file)}
    contours = [dict(f, geometry=reference[f["properties"]["parcel_id"]].__geo_interface__)
                if f["properties"].get("parcel_id") in reference else f for f in features]
    exactes = {num: float(altitudes[i]) for num, i in ids.items() if altitudes.get(i) is not None}
    support = ecrire_support(contours, exactes)        # altitude GLO-30 non arrondie (dérive externe)
    print(f"{len(features)} parcelles exportées ({len(outside)} débordent le contour de la province, conservées) ; "
          f"{len(support)} couples parcelle-pixel MODIS dans support_modis.csv")


if __name__ == "__main__":
    main()
