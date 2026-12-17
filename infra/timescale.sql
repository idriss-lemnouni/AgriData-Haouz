-- TimescaleDB + PostGIS : séries consolidées de la zone Z6.
-- Noms de l'annexe C conservés ; colonnes et tables ajoutées signalées « ajout ».
CREATE EXTENSION IF NOT EXISTS timescaledb;
CREATE EXTENSION IF NOT EXISTS postgis;

-- Référentiel spatial (ajout). PostGIS rattache chaque parcelle à sa cellule ERA5-Land la plus proche.
CREATE TABLE parcelles (
  num_parcelle text PRIMARY KEY, zone text NOT NULL, culture text, superficie_ha real,
  geom geometry(MultiPolygon, 4326) NOT NULL, centre geometry(Point, 4326) NOT NULL
);
CREATE INDEX ON parcelles USING gist (geom);
CREATE TABLE meteo_cellules (
  zone text NOT NULL, cellule text NOT NULL, altitude_m real, geom geometry(Point, 4326) NOT NULL,
  PRIMARY KEY (zone, cellule)
);
CREATE VIEW parcelle_cellule AS
 SELECT p.num_parcelle, c.zone, c.cellule,
        round(ST_Distance(p.centre::geography, c.geom::geography)) AS distance_m
 FROM parcelles p CROSS JOIN LATERAL (
   SELECT m.zone, m.cellule, m.geom FROM meteo_cellules m
   ORDER BY p.centre::geography <-> m.geom::geography LIMIT 1) c;

-- Températures de base des degrés-jours (valeurs usuelles par culture) et seuil de stress hydrique
-- (humidité volumique du sol, %) repris par le job de flux. Jachère et Autre n'ont pas de seuil.
CREATE TABLE cultures_ref (culture text PRIMARY KEY, t_base real NOT NULL, seuil_hum_sol real NOT NULL);
INSERT INTO cultures_ref VALUES
 ('Blé dur', 0, 14), ('Blé tendre', 0, 14), ('Orge', 0, 13), ('Betterave sucrière', 3, 17),
 ('Luzerne', 5, 17), ('Maïs', 10, 17), ('Maraîchage', 10, 18), ('Olivier', 10, 10), ('Agrumes', 13, 16);

-- Agrégats capteurs 5 min, écrits par le job Spark Structured Streaming (watermark 10 min).
CREATE TABLE capteurs_5min (
  time timestamptz NOT NULL, num_parcelle text NOT NULL, capteur text NOT NULL,
  moy double precision, mini double precision, maxi double precision, n int,
  PRIMARY KEY (time, num_parcelle, capteur)
);
SELECT create_hypertable('capteurs_5min', 'time', chunk_time_interval => INTERVAL '7 days');
CREATE INDEX ON capteurs_5min (num_parcelle, time DESC);

-- Indices satellitaires par parcelle : NDVI Sentinel-2 et LST MODIS/VIIRS fusionnée.
CREATE TABLE indices_parcelle (
  time timestamptz NOT NULL, num_parcelle text NOT NULL, zone text NOT NULL,
  ndvi_moy real, ndvi_std real, part_valide real, lst_c real, source_lst text,
  culture text,                                            -- ajout : culture déclarée
  PRIMARY KEY (time, num_parcelle)
);
SELECT create_hypertable('indices_parcelle', 'time', chunk_time_interval => INTERVAL '1 year');
CREATE INDEX ON indices_parcelle (num_parcelle, time DESC);
CREATE INDEX ON indices_parcelle (culture, time);

-- Paramètres des variogrammes LST produits par M4 (composites 8 jours et mois) : 12 variantes par date,
-- krigeage ordinaire, universel (dérive X-Y) ou à dérive externe (X-Y + altitude) x 4 modèles.
-- Réels en double précision : un modèle gaussien sans pépite rend le système de krigeage presque singulier, et sa
-- RMSSE atteint 1e152, voire l'infini (3 composites de 8 jours sur 5 448 modèles, le 10 décembre 2026), hors de la
-- plage d'un real. Ces lignes restent stockées telles quelles : elles sont non admissibles et la règle de choix les
-- écarte.
CREATE TABLE variogrammes (
  time timestamptz NOT NULL, zone text NOT NULL, modele text NOT NULL,
  pepite double precision, palier double precision, portee_m double precision, rmse double precision,
  rmse_std double precision, n_obs int,
  methode text NOT NULL DEFAULT 'universal',               -- ajout : ordinary, universal ou external
  grain text NOT NULL DEFAULT 'mensuel',                   -- ajout : '8j' ou 'mensuel'
  me double precision,                                     -- ajout : erreur moyenne de validation croisée
  pente double precision,                                  -- ajout : modèle linéaire (palier et portée nuls)
  rmse_blocs double precision, rmse_std_blocs double precision,  -- ajout : validation croisée en 4 blocs
  admissible boolean, rang smallint, retenu boolean,       -- ajout : règle de choix du protocole final
  PRIMARY KEY (time, zone, modele, methode, grain)
);
SELECT create_hypertable('variogrammes', 'time', chunk_time_interval => INTERVAL '1 year');

-- Météo horaire ERA5-Land 2019-2026 sur les 23 cellules des parcelles (ajout) : base des degrés-jours de la
-- démonstration M5 (b).
CREATE TABLE meteo_horaire (
  time timestamptz NOT NULL, zone text NOT NULL, cellule text NOT NULL, altitude_m real,
  t2m real, tsol real, hsol real, pluie real,
  PRIMARY KEY (time, zone, cellule)
);
SELECT create_hypertable('meteo_horaire', 'time', chunk_time_interval => INTERVAL '90 days');

-- Agrégats continus journaliers. materialized_only = false : le jour en cours reste visible.
CREATE MATERIALIZED VIEW capteurs_1j WITH (timescaledb.continuous, timescaledb.materialized_only = false) AS
 SELECT time_bucket('1 day', time) AS jour, num_parcelle, capteur,
        sum(moy * n) / NULLIF(sum(n), 0) AS moy, min(mini) AS mini, max(maxi) AS maxi, sum(n) AS n
 FROM capteurs_5min GROUP BY 1, 2, 3 WITH NO DATA;
SELECT add_continuous_aggregate_policy('capteurs_1j', start_offset => INTERVAL '90 days',
 end_offset => INTERVAL '1 hour', schedule_interval => INTERVAL '15 minutes');
CREATE MATERIALIZED VIEW meteo_1j WITH (timescaledb.continuous, timescaledb.materialized_only = false) AS
 SELECT time_bucket('1 day', time) AS jour, zone, cellule,
        avg(t2m) AS t_moy, min(t2m) AS t_min, max(t2m) AS t_max, sum(pluie) AS pluie_mm, avg(hsol) AS hsol
 FROM meteo_horaire GROUP BY 1, 2, 3 WITH NO DATA;
SELECT add_continuous_aggregate_policy('meteo_1j', start_offset => NULL,
 end_offset => INTERVAL '1 hour', schedule_interval => INTERVAL '1 hour');

-- Compression au-delà de 7 jours, segmentée par série.
ALTER TABLE capteurs_5min SET (timescaledb.compress,
 timescaledb.compress_segmentby = 'num_parcelle, capteur', timescaledb.compress_orderby = 'time DESC');
SELECT add_compression_policy('capteurs_5min', INTERVAL '7 days');
ALTER TABLE meteo_horaire SET (timescaledb.compress,
 timescaledb.compress_segmentby = 'zone, cellule', timescaledb.compress_orderby = 'time DESC');
SELECT add_compression_policy('meteo_horaire', INTERVAL '7 days');
ALTER TABLE indices_parcelle SET (timescaledb.compress,
 timescaledb.compress_segmentby = 'num_parcelle', timescaledb.compress_orderby = 'time DESC');
SELECT add_compression_policy('indices_parcelle', INTERVAL '400 days');
