"""Tests reproductibles du périmètre, des GeoTIFF et des routes Flask."""
from collections import Counter
from datetime import datetime,timezone
import json
import sys
from time import perf_counter
import numpy as np
import rasterio
from shapely.geometry import shape
from acquerir import ROOT,BOUNDARY
from simulateur import inputs,messages

HORS_PLAGE=(9999.0,-99.0)   # valeurs aberrantes injectées par simulateur.stream, selon le tirage

sys.path.insert(0,str(ROOT/"application"))
from app import app

def confirm_creation(geometry):
    import sqlite3
    from contextlib import closing
    from shutil import copyfile
    from uuid import uuid4
    import app as entry
    original=entry.DATABASE_PATH
    temporary=ROOT/"application/data"/f"verification_{uuid4().hex}.sqlite"
    copyfile(original,temporary)
    try:
        entry.DATABASE_PATH=temporary
        payload=dict(num_parcelle="Z6-9998",agriculteur="Vérification locale",
                     culture="Olivier",production_t=2,geometry=geometry)
        with app.test_client() as client:
            response=client.post("/api/parcelles",json=payload)
            assert response.status_code==201,response.get_data(as_text=True)
            assert client.post("/api/parcelles",json=payload).status_code==409
            # Contour invalide (polygone qui se recoupe) : refusé, et aucun événement outbox de plus.
            invalide=dict(payload,num_parcelle="Z6-9997",
                          geometry={"type":"Polygon","coordinates":[[[0,0],[1,1],[1,0],[0,1],[0,0]]]})
            assert client.post("/api/parcelles",json=invalide).status_code==400
        with closing(sqlite3.connect(temporary)) as connection:
            entries=connection.execute("SELECT payload FROM event_outbox").fetchall()
            assert len(entries)==1
            event=json.loads(entries[0][0])
            assert event["type"]=="parcelle.creee" and event["num_parcelle"]=="Z6-9998"
            assert event["version_schema"]==1 and event["ts"]
    finally:
        entry.DATABASE_PATH=original
        temporary.unlink()

def main():
    province=shape(json.loads(BOUNDARY.read_text(encoding="utf-8"))["features"][0]["geometry"])
    assert province.is_valid
    ref=json.loads((ROOT/"application/static/data/parcelles_z6.geojson").read_text(encoding="utf-8"))
    # Zone Z6 = province d'Al Haouz (FAO GAUL 2025) : les 100 parcelles finales sont dans son contour et
    # parcelles_hors_province.json (écrit par ref_parcelles.py) liste exactement celles qui le débordent.
    excluded=set(json.loads((ROOT/"data/processed/parcelles_hors_province.json").read_text()))
    assert len(ref["features"])==100
    outside={f["properties"]["num_parcelle"] for f in ref["features"] if not province.covers(shape(f["geometry"]))}
    assert outside==excluded,sorted(outside^excluded)
    static=ROOT/"application/static/province"
    manifest=json.loads((static/"manifest.json").read_text())
    assert manifest["area_km2"]>6000 and len(manifest["cartes"])>=3
    for m in manifest["cartes"]:
        with rasterio.open(static/m["mois"]/"temperature.tif") as t,rasterio.open(static/m["mois"]/"incertitude.tif") as u:
            assert t.transform==u.transform and t.crs.to_epsg()==32629 and t.res==(500,500)
            a,b=t.read(1,masked=True),u.read(1,masked=True)
            assert a.count()==b.count()==m["cellules"] and np.array_equal(a.mask,b.mask)
            assert a.count()>20000 and bool(np.all(b.compressed()>=0))
            assert np.isfinite(a.compressed()).all() and m["rmse"]>0
    climate,fields=inputs()
    t=perf_counter()
    rows=list(messages(climate,fields[:5],180,freeze=True))
    gen_ms=(perf_counter()-t)*1000
    ids=Counter(r["id_message"] for r in rows)
    aberrants=sum(r["valeur"] in HORS_PLAGE for r in rows)
    assert any(n>1 for n in ids.values()) and aberrants
    assert any(r["ts"]<p["ts"] for p,r in zip(rows,rows[1:]))
    cold={r["ts"] for r in rows if r["capteur"]=="t_air" and r["num_parcelle"]==fields[1][0] and r["valeur"]<0}
    assert len(cold)>=120
    routes={}
    with app.test_client() as c:
        for route in ("/","/api/parcelles","/haouz","/api/krigeage/Z6",
                      "/api/krigeage/Z6/2026-10",f"/api/series/{fields[1][0]}",
                      f"/ndvi?num={fields[1][0]}","/static/geostat/zone_z6.geojson"):
            start=perf_counter()
            reply=c.get(route)
            assert reply.status_code==200,(route,reply.status_code)
            routes[route]=round((perf_counter()-start)*1000,2)
        assert len(c.get("/api/parcelles").json["features"])==100
        assert c.get(f"/api/series/{fields[1][0]}?debut=2026-12-01&fin=2026-01-01").status_code==400
        assert c.get("/api/series/Z6-9999").status_code==404
        # F8 : stores (Valkey + TimescaleDB) ou extrait local de serving.py --extraits, sinon 503 explicite
        f8=c.get(f"/api/capteurs/{fields[1][0]}")
        assert f8.status_code in (200,503),f8.status_code
        assert f8.status_code==503 or any(s in f8.json["source"] for s in ("Valkey","extrait"))
        # Les écritures de F5 se testent sur une copie de la base (confirm_creation), jamais sur la vraie.
        assert c.get("/api/krigeage/Z6/../").status_code==404
        assert c.get(f"/api/series/{fields[1][0]}").json["observations"]
    confirm_creation(ref["features"][0]["geometry"])
    # Écrit seulement si toutes les assertions passent : la date prouve un passage complet.
    report=dict(verifie_le=datetime.now(timezone.utc).isoformat(timespec="seconds"),f5_outbox=True,parcelles=len(fields),hors_province=len(excluded),f8_statut=f8.status_code,cartes=len(manifest["cartes"]),
                composites=len(manifest["dates_composites"]),temps_routes_ms=routes,
                composites_cartes=sum(d.startswith("2026-") for d in manifest["dates_composites"]),
                annees_modis=sorted({d[:4] for d in manifest["dates_composites"]}),
                evenements_simules=len(rows),simulation_ms=round(gen_ms,2),
                doublons=len(rows)-len(ids),aberrants=aberrants)
    (ROOT/"data/gold/verification.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
    print(json.dumps(report,indent=2))

if __name__=="__main__":
    main()
