-- Démonstrations M5 et M4 sur TimescaleDB + PostGIS :
--   Get-Content -Raw infra/demo.sql | docker compose exec -T timescale psql -U agri -d agri
-- Chaque requête est précédée d'une ligne « -- @nom » : scripts/demo_mesures.py timescale les exécute
-- une à une, les chronomètre et range les résultats dans data/gold/demo_mesures.json.
\timing on

-- Hypertables et état de la compression.
-- @hypertables
SELECT hypertable_name, num_chunks, compression_enabled
  FROM timescaledb_information.hypertables ORDER BY 1;

-- F8 : 24 dernières heures d'une parcelle. Élagage des chunks par time, index (num_parcelle, time DESC).
-- @explain_f8_24h
EXPLAIN (ANALYZE, BUFFERS, COSTS OFF)
SELECT time, capteur, moy FROM capteurs_5min
 WHERE num_parcelle = 'Z6-0042'
   AND time >= (SELECT max(time) FROM capteurs_5min) - INTERVAL '24 hours'
 ORDER BY time;

-- Agrégat continu journalier (moyenne pondérée par le nombre de mesures de chaque fenêtre de 5 min).
-- @capteurs_1j
SELECT jour::date, capteur, round(moy::numeric, 2) AS moy, round(mini::numeric, 2) AS mini,
       round(maxi::numeric, 2) AS maxi, n
  FROM capteurs_1j WHERE num_parcelle = 'Z6-0042' ORDER BY jour DESC, capteur LIMIT 8;

-- PostGIS : cellule ERA5-Land la plus proche de chaque parcelle (opérateur KNN sur geography).
-- @postgis_cellules
SELECT cellule, count(*) AS parcelles, round(avg(distance_m)) AS distance_moyenne_m
  FROM parcelle_cellule GROUP BY cellule ORDER BY cellule;

-- (b) Corrélation NDVI / degrés-jours cumulés, par culture et par campagne (septembre -> août).
-- Degré-jour quotidien : max((Tmin + Tmax) / 2 - Tbase, 0), Tbase propre à la culture (cultures_ref).
-- r_campagne couvre toute la campagne ; r_croissance s'arrête au pic de NDVI de la parcelle.
-- @correlation_ndvi_degres_jours
WITH dj AS (
  SELECT pc.num_parcelle, p.culture, m.jour::date AS jour,
         extract(year FROM m.jour - INTERVAL '8 months')::int AS campagne,
         greatest((m.t_min + m.t_max) / 2 - r.t_base, 0) AS dj
    FROM meteo_1j m
    JOIN parcelle_cellule pc ON pc.zone = m.zone AND pc.cellule = m.cellule
    JOIN parcelles p ON p.num_parcelle = pc.num_parcelle
    JOIN cultures_ref r ON r.culture = p.culture
), cumul AS (
  SELECT *, sum(dj) OVER (PARTITION BY num_parcelle, campagne ORDER BY jour) AS dj_cumul FROM dj
), obs AS (
  SELECT c.culture, c.campagne, c.num_parcelle, c.jour, i.ndvi_moy, c.dj_cumul,
         first_value(c.jour) OVER (PARTITION BY c.num_parcelle, c.campagne ORDER BY i.ndvi_moy DESC) AS jour_pic
    FROM indices_parcelle i
    JOIN cumul c ON c.num_parcelle = i.num_parcelle AND c.jour = i.time::date
   WHERE i.ndvi_moy IS NOT NULL AND i.part_valide >= 0.5
)
SELECT culture, campagne || '-' || (campagne + 1) AS campagne, count(DISTINCT num_parcelle) AS parcelles,
       count(*) AS dates, round(corr(ndvi_moy, dj_cumul)::numeric, 2) AS r_campagne,
       round((corr(ndvi_moy, dj_cumul) FILTER (WHERE jour <= jour_pic))::numeric, 2) AS r_croissance
  FROM obs GROUP BY culture, campagne HAVING count(*) >= 8 ORDER BY culture, campagne;

-- (c) Compression au-delà de 7 jours : chunks éligibles compressés, puis taux obtenu.
-- @compression_capteurs
SELECT count(compress_chunk(c, if_not_compressed => true)) AS chunks_compresses
  FROM show_chunks('capteurs_5min', older_than => INTERVAL '7 days') c;
-- @compression_meteo
SELECT count(compress_chunk(c, if_not_compressed => true)) AS chunks_compresses
  FROM show_chunks('meteo_horaire', older_than => INTERVAL '7 days') c;
-- @compression_taux
SELECT h AS hypertable, pg_size_pretty(s.before_compression_total_bytes) AS avant,
       pg_size_pretty(s.after_compression_total_bytes) AS apres,
       round(s.before_compression_total_bytes::numeric / NULLIF(s.after_compression_total_bytes, 0), 1) AS taux
  FROM unnest(ARRAY['capteurs_5min', 'meteo_horaire']) AS h,
       LATERAL hypertable_compression_stats(h::regclass) s;

-- M4 : évolution saisonnière de la portée. Famille fixe (gaussienne en krigeage ordinaire, variante retenue
-- en octobre 2026 par le protocole final) pour que les portées restent comparables d'un mois à l'autre.
-- @portee_saison
SELECT extract(month FROM time)::int AS mois, count(*) AS annees,
       round((percentile_cont(0.5) WITHIN GROUP (ORDER BY portee_m))::numeric / 1000, 1) AS portee_km_mediane,
       round(min(portee_m)::numeric / 1000, 1) AS min_km, round(max(portee_m)::numeric / 1000, 1) AS max_km
  FROM variogrammes
 WHERE zone = 'Z6' AND grain = 'mensuel' AND methode = 'ordinary' AND modele = 'gaussian'
 GROUP BY 1 ORDER BY 1;
-- @octobre_2026
SELECT time::date, rang, modele, methode, round(pepite::numeric, 4) AS pepite, round(palier::numeric, 4) AS palier,
       round(portee_m::numeric) AS portee_m, round(pente::numeric, 5) AS pente, round(rmse::numeric, 4) AS rmse,
       round(rmse_std::numeric, 3) AS rmsse, round(rmse_blocs::numeric, 4) AS rmse_blocs,
       round(rmse_std_blocs::numeric, 3) AS rmsse_blocs, admissible, retenu
  FROM variogrammes WHERE zone = 'Z6' AND grain = 'mensuel' AND time = '2026-10-01' ORDER BY rang;
