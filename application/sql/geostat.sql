CREATE TABLE IF NOT EXISTS geostat_observations (
    parcelle_id INTEGER PRIMARY KEY REFERENCES parcelles(id) ON DELETE CASCADE,
    parcel_id TEXT NOT NULL UNIQUE,
    centroid_x REAL NOT NULL, centroid_y REAL NOT NULL,
    longitude REAL NOT NULL, latitude REAL NOT NULL,
    altitude_m REAL, temperature_mean_c REAL, surface_m2 REAL NOT NULL CHECK(surface_m2>0),
    source_geometry TEXT NOT NULL, source_temperature TEXT NOT NULL, source_id TEXT NOT NULL,
    quality_flag TEXT NOT NULL, created_at TEXT NOT NULL,
    origin TEXT NOT NULL CHECK(origin IN ('initiale','terrain','satellite'))
);
