"""Planifie les exports annuels Sentinel-2 et les séries ERA5-Land horaires."""
import argparse
from datetime import date
import json
import ee
from acquerir import BOUNDARY, ROOT

def ndvi(parcels,start,end):
    images = (ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED")
              .filterBounds(parcels.geometry()).filterDate(start,end))

    def pixels(img):
        scl = img.select("SCL")
        nd = img.normalizedDifference(["B8","B4"]).updateMask(scl.eq(4).Or(scl.eq(5)))
        nd = nd.unmask(-9999).rename("ndvi")
        stack = nd.addBands(ee.Image.pixelCoordinates(img.select("B8").projection()))
        sample = stack.sampleRegions(collection=parcels,properties=["num_parcelle","culture"],
                                     scale=10,geometries=False,tileScale=4)
        return sample.map(lambda f:f.set({"date":img.date().format("yyyy-MM-dd"),
                    "image":img.get("system:index"),"zone":"Z6","mgrs":img.get("MGRS_TILE")}))

    return ee.FeatureCollection(images.map(pixels)).flatten()

def era5(start,end,geom):
    images = ee.ImageCollection("ECMWF/ERA5_LAND/HOURLY").filterDate(start,end)
    bands = ["temperature_2m","soil_temperature_level_1","volumetric_soil_water_layer_1",
             "total_precipitation_hourly"]
    def sample(img):
        grid = img.select(bands)
        grid = grid.addBands(ee.Image.pixelLonLat())
        return grid.sample(region=geom,scale=11132,geometries=False).map(
             lambda f:f.set({"time":img.date().format("yyyy-MM-dd'T'HH:mm:ss'Z'"),"zone":"Z6"}))
    return ee.FeatureCollection(images.map(sample)).flatten()

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--project",required=True)
    p.add_argument("--year",type=int,required=True)
    p.add_argument("--source",choices=["ndvi","era5"],required=True)
    args=p.parse_args()
    ee.Initialize(project=args.project)
    start,end=f"{args.year}-01-01",min(date.today(),date(args.year+1,1,1)).isoformat()
    name=f"Z6_{args.source}_{args.year}"
    if args.source=="ndvi":
        data=ndvi(ee.FeatureCollection(json.loads((ROOT/"application/static/data/parcelles_z6.geojson").read_text(encoding="utf-8"))),start,end)
    else:
        raw=json.loads(BOUNDARY.read_text(encoding="utf-8"))    # zone Z6 = province d'Al Haouz (FAO GAUL 2025)
        data=era5(start,end,ee.Geometry(raw["features"][0]["geometry"]))
    task=ee.batch.Export.table.toDrive(collection=data,description=name,folder="AgriData_Z6",fileFormat="CSV")
    task.start()
    print(task.id)

if __name__=="__main__":
    main()
