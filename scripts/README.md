# Scripts d'AgriData Lake et d'AgriParcelles Z6

Il y a deux familles de scripts :

- les scripts de la pile Big Data (AgriData Lake), décrits juste après ;
- les scripts d'analyse de l'application AgriParcelles finale (géostatistique à 12 variantes), repris tels quels, plus bas.

## Pile Big Data

Les scripts marqués « conteneur » tournent dans l'image d'exécution :
`docker compose run --rm --no-deps -T jobs python scripts/<script>.py`.
Les scripts marqués « hôte » tournent sur le poste, à côté de `docker compose`, avec Python 3.11 ou plus récent.
[JOURNAL.md](../JOURNAL.md) donne l'ordre d'exécution, les durées mesurées et les incidents.

| Étape | Script | Où | Rôle | Sortie |
|---|---|---|---|---|
| Acquisition | `acquerir.py` | hôte | Sous-ensembles LST de l'ORNL sur la zone Z6 (province d'Al Haouz, contour FAO GAUL 2025 de l'application) : MOD11A2 (`--historique`) et VNP21A2 (`--produit VNP21A2`) | `data/bronze/modis/`, `data/bronze/viirs_ornl/` |
| | `era5.py` | hôte | ERA5-Land horaire via Open-Meteo : 30 jours pour le simulateur (`--simulation`), historique depuis 2019 (`--historique`) | `data/bronze/era5_land.json`, `data/bronze/era5/` |
| | `sentinel_public.py` | hôte | NDVI au pixel de 10 m des 100 parcelles, depuis les scènes Sentinel-2 L2A de Planetary Computer : découpe côté serveur par son service de données (`--lecture api`, par défaut, environ 4 ko par parcelle et par scène) ou tuiles COG lues par GDAL (`--lecture cog`), aux valeurs identiques ; requêtes reprises pendant une coupure du réseau et mois en échec relancés (`--passes`) ; `--campagnes 2019 … 2025` ou des mois ; `--origine satellite --sortie …` pour les 85 parcelles numérisées | `data/bronze/ndvi/` |
| | `bronze_lst.py` | hôte | Sous-ensembles ORNL aplatis en CSV par composite, au format bronze commun | `data/bronze/lst/`, `data/bronze/viirs/` |
| | `viirs.py` | hôte | Relève prévue pour NOAA-20 (VJ121A2), Terra s'arrêtant en décembre 2026 ; non utilisé dans les livrables | `data/bronze/viirs/` |
| | `compacter.py`, `ref_parcelles.py` | hôte | Compression gzip vérifiée des bruts ; référentiel des 100 parcelles finales au format `Z6-0001` et support MODIS (part de chaque pixel de 1 km dans chaque parcelle) | `data/` (bruts compressés), `application/static/data/parcelles_z6.geojson`, `data/processed/support_modis.csv`, `data/processed/correspondance_parcelles.csv` |
| Lac (M2, M4) | `infra/hdfs.sh` | namenode | Chargement du bronze dans HDFS : `docker compose exec -T namenode bash /imports/hdfs.sh` | `/agri/bronze` |
| | `lac.py --lst --geostat --ndvi --benchmark` | conteneur | Silver Parquet partitionné, calibrage MODIS/VIIRS, variogrammes par composite et par mois (`applyInPandas`), phénologie NDVI, benchmark CSV/Parquet | `/agri/silver`, `/agri/gold`, `data/gold/lac.json` |
| | `geostat_parcelles.py` | module | Protocole final de géostatistique d'AgriParcelles (12 variantes, validation au point et en 4 blocs, règle de choix), appliqué à chaque groupe par `lac.py --geostat` | — |
| | `cartes_zone.py` | conteneur | F12 : cartes krigées mensuelles de la province, sur la grille de 500 m de F7, avec la variante retenue chaque mois dans `gold/variogrammes` | `data/gold/cartes/Z6/` |
| | `province.py` | hôte | Fond de carte provincial de la LST pour 2026 | `application/static/province/` |
| | `ndvi_variogramme.py 2026-10-12 --max-m 25000 --pas-m 250` | conteneur | Semi-variogramme NDVI au pixel, par jointure Spark | `data/gold/lac.json` |
| | `verifier_m4.py` | conteneur | Compare octobre 2026 à la géostatistique finale (paramètres, validation, rang et variante retenue des 12 variantes), les cartes aux rasters de F7, et lit la portée par saison | `data/gold/m4_verification.json` |
| Flux (M1, M3, M5) | `simulateur.py rejeu` | conteneur | 30 jours de capteurs, défauts injectés et listés dans un manifeste | topic `capteurs.mesures`, `data/gold/defauts_injectes.json` |
| | `simulateur.py direct`, `flux.py` | services `simulateur`, `flux` | Temps réel ; Spark Structured Streaming vers Cassandra, Valkey, TimescaleDB et HDFS | stores |
| | `qualite.py` | conteneur | Défauts détectés contre défauts injectés, sur tout le topic | `data/gold/qualite.json` |
| | `outbox.py` | service `outbox` | Relais transactionnel F5 : SpatiaLite vers `parcelles.evenements` | topic |
| | `rattrapage.py --debut … --fin …` | conteneur | Comble une plage de mesures perdue : ne republie que les messages absents de Cassandra, puis recalcule les fenêtres de 5 min que le watermark écarte ; `--fenetres` recalcule seulement les fenêtres après une démonstration du gel ; `--essai` compte sans rien publier et dresse le bilan de continuité (avec `--historique-direct`, les pannes simulées par le mode direct comptent comme des silences voulus) | topic, `capteurs_5min`, `data/gold/rattrapage.json`, `data/gold/rattrapage_essai.json` |
| Service (M8) | `serving.py --stores`, `--phenologie`, `--extraits` | conteneur | Valkey et TimescaleDB ; profils NDVI vers Qdrant ; copie locale de F8 | stores, `data/gold/series_satellite.json` |
| Mesures | `demo_mesures.py tout` | conteneur | Démonstrations chronométrées : débit, rejeu, gel, Cassandra, TimescaleDB, caches, volumes | `data/gold/demo_mesures.json` |
| | `demo_panne.py` | hôte | Arrêt d'un broker pendant une production continue, puis relecture complète ; note aussi le code de sortie du broker (143 : arrêt propre) et le rechargement de ses journaux au redémarrage | `data/gold/demo_panne.json` |
| | `mesures_pile.py` | hôte | Disque par store, mémoire des conteneurs, temps de réponse des routes F8 à F12 | `data/gold/mesures_pile.json` |
| | `test_stores.py`, `diagnostic.py` | hôte, conteneur | Contrôle des schémas et chronométrage des accès aux services | `data/gold/stores_verification.json` |
| Contrôles | `verifier_province.py` | hôte | Non-régression de F1 à F7 et des routes Flask ; n'écrit son rapport que si tout passe | `data/gold/verification.json` |
| | `verifier_application.py` | hôte | Recette HTTP des 29 routes de l'application en marche : requêtes valides et requêtes à refuser, codes attendus, JSON strict, pages et ressources ; aucune écriture | `data/gold/verification_routes.json` |
| | `captures.py` | hôte | Captures d'écran de F7 à F12 avec Edge sans interface | `Livrables/captures/` |
| | `vignettes_parcelles.py --mois 2026-04` | hôte | Vignettes Sentinel-2 en couleurs naturelles pour le support : les 15 parcelles de terrain, puis huit parcelles numérisées aux octiles d'altitude ; scène sans nuage choisie au catalogue STAC | `Livrables/figures/s2_*.png`, `data/gold/vignettes_sentinel2.json` |
| Livrables | `livrables.py`, `presentation.py`, `emballer.py` | hôte | Rapport et note en PDF, support PowerPoint, archive vérifiée | `Livrables/`, `../final_resultat_de_travail.zip` |
| | `schema_workflow.py` | hôte | Schéma du workflow de l'application en une figure, des sources aux pages `/` et `/haouz` ; PNG rendu par Edge sans interface ; repris par le rapport (figure 3) et le support (annexe) | `Livrables/figures/workflow_application.svg`, `.png` |

Le dossier `archive/` à la racine garde les scripts retirés de la chaîne, avec la raison de chaque retrait (`archive/LISEZMOI.md`).

## Analyse géostatistique de l'application AgriParcelles finale

Les scripts `commun.py`, `recalcul_exploration.py`, `recalcul_variogramme.py`, `krigeage.py`, `verifier_krigeage.py`, `refit_par_pli.py`, `validation_parametres_fixes.py`, `validation_refit_par_pli.py`, `figures_complementaires.py` et `preparer_f7.py` sont copiés sans modification de l'application AgriParcelles finale (`AgriParcelles_Application_Z6/scripts/`). Les scripts qui construisent la zone et les parcelles ou qui lisent Google Earth Engine (`zone_etude.py`, `digitalisation_parcelles.py`, `assembler_parcelles.py`, `verification_digitalisation.py`, `extraction_gee.py`) restent dans l'application : le lac réutilise leurs sorties. La documentation de l'application suit, telle quelle.

Chaîne complète qui reproduit les données, les 12 variantes de krigeage, la validation, les cartes et les
figures. Toutes les commandes se lancent **depuis la racine du projet** (le dossier qui contient `lancer.ps1`),
avec l'environnement `.venv` (`requirements.txt`, dont `scipy`, `rasterio`, `earthengine-api`).
Les étapes qui lisent Google Earth Engine demandent `GEE_PROJECT` défini et un compte authentifié.
Sous Windows, définir au préalable `$env:PYTHONUTF8 = "1"`.

Paramètres de zone : `config.json` (source unique, aussi lue par `application/geostat.py`) —
province d'Al Haouz (polygone `data/zone/zone_z6_utm29n.geojson`, EPSG:32629), grille de 500 m,
origine de la tendance (X0, Y0) = centroïde arrondi de la province (−7,86 ; 31,31).

### Ordre de lancement

| # | Commande | Rôle | Écrit |
|---|---|---|---|
| 1 | `scripts\zone_etude.py` (GEE) | Contour FAO GAUL 2025 niveau 2 de la province d'Al Haouz | `data/zone/zone_z6_utm29n.geojson`, `application/static/geostat/zone_z6.geojson` |
| 2 | `scripts\digitalisation_parcelles.py ndvi [Nxxxx …] [Sc-l …]` (GEE) | Champs verts au NDVI Sentinel-2 d'octobre 2026 (cultures/vergers WorldCover, loin du bâti et de l'eau, pente < 12°), blocs compacts et rectangulaires de 1,5 à 30 ha, répartis par secteur à ≥ 1,5 km. Arguments : `Nxxxx` = champ refusé au contrôle visuel, `Sc-l` = secteur écarté | `data/zone/champs_ndvi.json` (cache GEE), `data/zone/nouvelles_parcelles_utm29n.geojson` |
| 3 | `scripts\verification_digitalisation.py` | Planches de contrôle Esri (contour en rouge, zoom 17 ou 16) | `../travail/verification_finale/` |
| 4 | `scripts\assembler_parcelles.py` | 15 initiales + 85 nouvelles → base SQLite, couche livrable, Clark-Evans, figure 01 | base, `data/zone/parcelles_100.csv`, `../livrables/1_Couche_100_parcelles.geojson`, `data/metadata/repartition.json` |
| 5 | `scripts\extraction_gee.py` (GEE) | LST MOD11A2.061 d'octobre 2026 (pondération jours × part de pixel) et altitude GLO-30 | `data/processed/parcels_temperatures.csv`, `../livrables/2_Donnees_100_parcelles.xlsx` |
| 6 | `scripts\recalcul_exploration.py` | Statistiques, normalité, tendances X–Y et X–Y–altitude, test de la dérive en altitude (gain R² ≥ 0,10, VIF < 5, p < 0,05), parcelles suspectes | `data/metadata/exploration.json` |
| 7 | `scripts\recalcul_variogramme.py` | Variogramme expérimental (Matheron, 10 classes jusqu'à 0,55 × la distance maximale, paires partageant un pixel MODIS exclues), ajustement des 12 variantes | `data/processed/variogramme_experimental.csv`, `data/metadata/modeles.json` |
| 8 | `scripts\validation_refit_par_pli.py` | Validation croisée au point (pli individuel, purge des parcelles partageant un pixel MODIS, variogramme réajusté par pli) et en 4 blocs ; règle de choix | `data/processed/model_comparison.csv`, `data/processed/cross_validation.csv`, `modeles.json` (`selected`) |
| 9 | `scripts\krigeage.py --toutes --publier` (GEE pour le MNT de la grille, une fois) | Krigeage des 12 variantes sur la grille de 500 m masquée à la province | `rasters/modeles/<variante>/`, `rasters/` et `../livrables/5_*` (variante retenue) |
| 10 | `scripts\krigeage.py --toutes` puis `scripts\verifier_krigeage.py` | Contrôle : rasters, validation croisée et blocs recalculés comparés aux fichiers publiés | `scripts/sorties/` seulement |
| 11 | `scripts\preparer_f7.py` | PNG des 12 variantes, classes de légende (1 °C ; 0,25 °C), `metadata.json` de F7 | `application/static/geostat/` |
| 12 | `scripts\figures_complementaires.py [--seulement …]` | Figures 02, 14, 18 et 19 à 27 | `figures/` |

### Conventions

- **Tendance X–Y** : u = (x − X0)/10 km, v = (y − Y0)/10 km ; **altitude** centrée, en centaines de mètres.
- **Méthodes** : `ordinary` (krigeage ordinaire), `universal` (dérive linéaire X–Y), `external`
  (dérive X–Y + altitude ; altitude de la grille = GLO-30 moyenné sur la cellule de 500 m,
  `data/zone/mnt_grille_utm29n.tif`). **Variogrammes** : sphérique, exponentiel, gaussien, linéaire ;
  portée pratique ; voisinage global.
- **Blocs** : 4 quadrants autour du point médian des parcelles (médiane des X, médiane des Y). Autour du
  centre de la province, le quadrant sud-est serait vide (les champs irrigués sont au nord).
- **Règle de choix** : admissibles = RMSSE entre 0,7 et 1,3 au point **et** en blocs ; parmi elles, la plus
  petite RMSE en blocs ; si une autre admissible est à moins de 0,02 °C, départage par la RMSE au point.
- Écart-type, variance : ddof = 1 ; quartiles : interpolation linéaire ; asymétrie, aplatissement : corrigés du biais.

Autres scripts : `refit_par_pli.py` (outil de `validation_refit_par_pli.py`), `validation_parametres_fixes.py`
(même validation sans réajustement par pli, pour comparaison ; n'écrit rien).

L'ancienne version de cette section (projet de géostatistique sur les parcelles initiales, 8 variantes) est gardée dans `archive/parcelles_initiales_20261209/scripts/README.md`.
