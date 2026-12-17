<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner-dark.svg">
  <img src="docs/assets/banner-light.svg" width="100%" alt="AgriData Haouz: map of Al Haouz province with the 100 project parcels over the kriged October 2026 land surface temperature field">
</picture>

AgriData Haouz is a data platform for 100 agricultural parcels in Al Haouz province, Morocco. Simulated field sensors stream through Kafka and Spark Structured Streaming. Eight years of MODIS and VIIRS land surface temperature, Sentinel-2 NDVI and ERA5-Land weather land in an HDFS lake. Spark fits the geostatistical models for every composite and month, and a Flask and Leaflet observatory serves live readings, satellite series, similar parcels and monthly kriged maps.

I built it for the Big Data & NoSQL integrated project at IAV Hassan II, Rabat, in December 2026. It extends AgriParcelles, a web-mapping and geostatistics application on the same parcels, without breaking its seven original features.

[Architecture](#architecture) · [Measured results](#measured-results) · [Screenshots](#screenshots) · [Run it](#run-it) · [Data and licences](#data-and-licences) · [Original French documentation](README.fr.md)

## Architecture

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/architecture-dark.svg">
  <img src="docs/assets/architecture-light.svg" width="100%" alt="AgriData Haouz architecture: simulated sensors stream through Kafka and Spark Structured Streaming into Cassandra, Valkey and TimescaleDB; ERA5-Land, MODIS/VIIRS and Sentinel-2 batches land in HDFS and are processed by Spark into TimescaleDB, Qdrant, Valkey and HDFS gold; a Flask API serves the /haouz and / pages.">
</picture>

Sixteen services run in Docker Compose under three profiles: `socle` (core: three Kafka brokers, HDFS, TimescaleDB with PostGIS, Valkey, Flask, the outbox relay and the Spark job image), `flux` (streaming: Cassandra, the Structured Streaming job and the sensor simulator) and `vecteurs` (vectors: Qdrant). Only Flask (port 5000) and the HDFS NameNode UI (port 9870) are published, on `127.0.0.1`.

Each storage engine answers one access pattern. These are the choices worth defending:

| Choice | Reason | Where |
| --- | --- | --- |
| Cassandra partition key `(num_parcelle, jour)`, clustering `ts DESC, capteur` | The live panel reads the last 24 hours of one parcel: at most two partitions and one contiguous slice, without `ALLOW FILTERING`. A partition stays bounded at 5,760 rows. | [`infra/cassandra.cql`](infra/cassandra.cql) |
| Kafka: 6 partitions, replication 3, `min.insync.replicas=2`, key = parcel | Per-parcel ordering, six parallel Spark tasks, and an `acks=all` idempotent producer that survives a broker stop without loss or duplicates. | [`infra/topics.sh`](infra/topics.sh), [`scripts/simulateur.py`](scripts/simulateur.py) |
| 10-minute watermark with `dropDuplicatesWithinWatermark(id_message)` | Absorbs the injected 2–8 minute delays; drops duplicates with bounded state. | [`scripts/flux.py`](scripts/flux.py) |
| Frost alert after 120 consecutive minutes below 0 °C, `uuid5` id and `SET NX` | One alert per episode, never duplicated when Spark replays a micro-batch. | [`scripts/flux.py`](scripts/flux.py) |
| TimescaleDB: 7-day chunks, compression segmented by parcel and sensor, continuous daily aggregates | One parcel's series reads fast after compression; chunks outside the query window are excluded from the plan. | [`infra/timescale.sql`](infra/timescale.sql) |
| HDFS silver partitioned by `zone/annee/mois` | A job reads one month of one zone and Spark opens only that folder. | [`scripts/lac.py`](scripts/lac.py) |
| Qdrant: 36 NDVI composites per parcel and season, Euclidean distance | Cosine ignores NDVI amplitude, which separates an olive grove from a cereal field. | [`scripts/serving.py`](scripts/serving.py) |
| Kriging per composite and month with `applyInPandas` | Spark distributes thousands of independent fits; each group runs the reference 12-variant protocol. | [`scripts/geostat_parcelles.py`](scripts/geostat_parcelles.py) |

## Measured results

Final pass on 10 December 2026, on one laptop: Windows 11, 16 GB RAM, Docker Desktop on WSL 2 with 8 vCPUs and 7.6 GiB, VM disk on a 5,400 rpm hard drive. Each number is written by a script into [`data/gold/`](data/gold) and none is typed by hand. These are single-node figures, not cluster benchmarks.

| Measure | Result | Evidence |
| --- | --- | --- |
| Records ingested across the stores | **48,231,019**, above the 30 M project threshold | [`JOURNAL.md`](JOURNAL.md), section 13 |
| 30-day sensor replay into Kafka | 17,293,964 messages in 175.8 s, **98,373 messages/s** | [`JOURNAL.md`](JOURNAL.md), section 13 |
| Producer with `acks=all` and idempotence | 42,309 messages/s produced, 129,750 messages/s read back; 0 lost, 0 duplicated, 0 reordered | [`demo_mesures.json`](data/gold/demo_mesures.json) |
| Broker stopped mid-production | 180,000 acknowledged, **0 missing, 0 duplicated**; worst wait 22.5 s during leader election | [`demo_panne.json`](data/gold/demo_panne.json) |
| Data-quality checks against injected defects | Precision 1.000 and recall ≥ 0.9998 on duplicates, delays, out-of-range values, spikes and outages; 0 schema rejects in 17.29 M messages | [`qualite.json`](data/gold/qualite.json) |
| Distributed geostatistics | **5,448 variogram models in 896.6 s**; October 2026 reproduces the 12 reference variants within 10⁻³ | [`JOURNAL.md`](JOURNAL.md), section 13; [`m4_verification.json`](data/gold/m4_verification.json) |
| Silver Parquet vs bronze CSV | **40.4× and 40.9× faster**, median of 3 runs | [`lac.json`](data/gold/lac.json) |
| Cassandra, 24 h of one parcel (5,760 rows) | 44.4 ms median | [`demo_mesures.json`](data/gold/demo_mesures.json) |
| Frost alert, sensor to browser over SSE | 4.3 s | [`JOURNAL.md`](JOURNAL.md), section 10 |
| Sentinel-2 NDVI on demand, cache miss then hit | 13.5 s, then 155 ms from Valkey | [`JOURNAL.md`](JOURNAL.md), section 13 |
| 10 most similar NDVI profiles in Qdrant | 48 ms median | [`demo_mesures.json`](data/gold/demo_mesures.json) |
| HTTP acceptance test, 29 routes | **102 of 102 checks** pass, 47 of them expected refusals; 0 server errors | [`verification_routes.json`](data/gold/verification_routes.json) |
| October 2026 surface temperature map | Ordinary kriging, Gaussian variogram, range 26.1 km; RMSE 0.625 °C leave-one-out, 0.771 °C in four spatial blocks | [`model_comparison.csv`](data/processed/model_comparison.csv) |

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/figures/broker-failure-dark.svg">
  <img src="docs/figures/broker-failure-light.svg" width="100%" alt="Per-second acknowledgement latency while broker kafka3 is stopped: latency rises to 22.5 seconds during leader election, then returns to about 20 milliseconds; 180,000 messages acknowledged with none missing or duplicated">
</picture>

<table>
<tr>
<td width="50%"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/figures/kriging-variants-dark.svg"><img src="docs/figures/kriging-variants-light.svg" width="100%" alt="Point and block cross-validation RMSE for the twelve kriging variants; ordinary kriging with a Gaussian variogram is selected"></picture></td>
<td width="50%"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/figures/parquet-vs-csv-dark.svg"><img src="docs/figures/parquet-vs-csv-light.svg" width="100%" alt="Spark SQL query time: 5,090 ms on bronze CSV vs 126 ms on silver Parquet for LST, and 7,780 ms vs 190 ms for NDVI"></picture></td>
</tr>
</table>

## Screenshots

Captured from the running stack with headless Edge by [`scripts/captures.py`](scripts/captures.py). The interface is in French.

<table>
<tr>
<td width="50%"><a href="docs/screenshots/observatory-f12-kriged-maps.webp"><img src="docs/screenshots/observatory-f12-kriged-maps.webp" width="100%" alt="Observatory map of Al Haouz with the October 2026 kriged temperature, parcel markers and the ranked table of twelve kriging variants"></a><br><sub><b>Monthly kriged maps (F12).</b> October 2026 surface temperature, the twelve variants ranked, and the nearest NDVI profiles from Qdrant.</sub></td>
<td width="50%"><a href="docs/screenshots/observatory-f8-live-sensors.webp"><img src="docs/screenshots/observatory-f8-live-sensors.webp" width="100%" alt="Live sensor panel for parcel Z6-0042 with 24-hour air temperature, soil temperature and soil moisture curves"></a><br><sub><b>Live sensors (F8).</b> Last value from Valkey, 24 hours of 5-minute aggregates from TimescaleDB, raw minutes from Cassandra.</sub></td>
</tr>
<tr>
<td width="50%"><a href="docs/screenshots/observatory-f9-satellite-series.webp"><img src="docs/screenshots/observatory-f9-satellite-series.webp" width="100%" alt="NDVI and daytime LST series for one parcel since 2019 against the crop average"></a><br><sub><b>Satellite series since 2019 (F9).</b> For parcel Z6-0042: 440 Sentinel-2 dates, 359 MODIS and 4 calibrated VIIRS composites.</sub></td>
<td width="50%"><a href="docs/screenshots/agriparcelles-f7-geostatistics.webp"><img src="docs/screenshots/agriparcelles-f7-geostatistics.webp" width="100%" alt="AgriParcelles geostatistics panel with the kriged temperature map and class histogram"></a><br><sub><b>Geostatistics in AgriParcelles (F7).</b> The original application, kept free of regressions by <code>verifier_province.py</code>.</sub></td>
</tr>
</table>

<img src="docs/figures/sentinel2-surveyed-parcels-2026-04.webp" width="320" align="right" alt="Natural-colour Sentinel-2 image of irrigated fields with the 15 surveyed parcels outlined">

**The parcels.** Fifteen parcels have a declared crop. Eighty-five more were digitized from October 2026 Sentinel-2 NDVI across the province: compact green fields of 1.5 to 30 ha in cropland, away from buildings and water, on slopes under 12°. All 100 lie inside the FAO GAUL 2025 boundary of Al Haouz (6,007 km²). Each parcel carries four simulated sensors: air temperature, soil temperature, soil moisture and rain.

The image shows the 15 surveyed parcels in natural-colour Sentinel-2 L2A, April 2026. Contains modified Copernicus Sentinel data (2026).

<br clear="right">

## Run it

**Requirements.** Windows 10 or 11 with Docker Desktop on WSL 2, 8 GiB for the Docker VM, preferably on an SSD. Python 3.12 or later on the host for acquisition, checks and reports (`scripts/livrables.py` uses 3.12 f-string syntax; the API container runs 3.11).

```powershell
Copy-Item .env.example .env        # optional: database password, Earth Engine project
docker compose --profile socle build web
docker compose --profile socle --profile flux --profile vecteurs up -d
```

Open http://127.0.0.1:5000/haouz for the observatory and http://127.0.0.1:5000/ for AgriParcelles. Batch jobs run in the job image:

```powershell
docker compose run --rm --no-deps -T jobs python scripts/<script>.py
```

**Check a running stack.**

```powershell
python scripts/verifier_province.py      # F1–F7, the 100 parcels and the province boundary
python scripts/verifier_application.py   # 102 valid and invalid requests on all 29 routes
```

**AgriParcelles only, without Docker.** Needs a Python environment with `requirements.txt` and `mod_spatialite` (shipped with QGIS or OSGeo4W):

```powershell
.\lancer.ps1 -Demo
```

**Rebuild the data.** [`JOURNAL.md`](JOURNAL.md) lists every step in order with its command, measured duration and the incidents met on the way: acquisition, HDFS loading, Spark lake, serving stores, streaming, checks and reports. [`scripts/README.md`](scripts/README.md) describes each script. Steps that read Google Earth Engine need `GEE_PROJECT` and an authenticated account.

**Offline checks.** `pytest tests` validates the published artifacts (parcel reference, model selection and recorded results) without the stack. The same checks run in GitHub Actions on every push.

## Repository layout

```text
application/   Flask app, Leaflet pages, SpatiaLite parcel database, static rasters and GeoJSON
scripts/       acquisition, Spark lake and streaming jobs, serving, measurements, checks, report builders
infra/         Cassandra and TimescaleDB schemas, Kafka topics, HDFS configuration, demo queries
data/bronze/   raw ERA5-Land, MODIS, VIIRS and Sentinel-2 extracts (gzip), loaded into HDFS
data/gold/     measurement and verification outputs cited above
data/processed, data/metadata, data/zone   geostatistics inputs and outputs, study zone and parcels
rasters/       kriged temperature and kriging standard deviation, 12 variants, EPSG:32629, 500 m
figures/       geostatistics figures; Livrables/ holds the report, sizing note and slides (French)
references/    earlier geostatistics report on the same parcels
docs/          English figures, architecture diagram and screenshots for this README
tests/         offline checks of the published artifacts
```

## Data and licences

| Data | Source and licence |
| --- | --- |
| Province boundary | FAO Global Administrative Unit Layers (GAUL) 2025, level 2 |
| MOD11A2 v061, VNP21A2 v002 land surface temperature | NASA LP DAAC, subsets from the ORNL DAAC |
| Sentinel-2 L2A | ESA Copernicus, via Microsoft Planetary Computer. Contains modified Copernicus Sentinel data (2019–2026) |
| ERA5-Land | ECMWF Copernicus Climate Change Service, via the Open-Meteo historical API |
| Photographs in the slides | Wikimedia Commons, CC BY-SA 4.0 and CC BY 2.0; authors listed in [`Livrables/photos/CREDITS.md`](Livrables/photos/CREDITS.md) |
| Fonts and map library | Barlow and IBM Plex under the SIL Open Font License; Leaflet and Leaflet-Geoman under their own licences in `application/static/` |

The sensors are simulated from ERA5-Land because these parcels have no field instruments. Farmer names in the parcel database belong to the course's fictional cooperative.

## Limitations

- Sensor readings are simulated. The streaming results describe the pipeline, not field conditions.
- Every timing comes from one laptop with the Docker VM on a hard drive. Kafka's KRaft timeouts were raised for that disk ([`JOURNAL.md`](JOURNAL.md), section 8).
- The 85 digitized parcels have no declared crop ("Autre"), so crop-level comparisons rest on the 15 surveyed parcels.
- Terra stops science observations in December 2026. The lake calibrates VIIRS against MODIS to continue the series, and `scripts/viirs.py` prepares the switch to NOAA-20.
- F11 (graph analytics with Neo4j) belonged to a specialization the project did not take, and is not delivered.
- The application interface, scripts and the operations journal are in French. This README and the figures in `docs/` are in English.

## Author

Idriss Lemnouni, agricultural engineering student in applied data science, IAV Hassan II, Rabat. Built for the Big Data & NoSQL integrated project, group 8, December 2026. The original deliverables (report, sizing note, slides) are in [`Livrables/`](Livrables).

[GitHub](https://github.com/idriss-lemnouni) · [LinkedIn](https://www.linkedin.com/in/idrisslemnouni)
