# Rasters — AgriParcelles Z6 (groupe 8, province d’Al Haouz)

Résultats du krigeage de la température de surface diurne (LST) moyenne d’octobre 2026,
MODIS MOD11A2 v061. Valeurs lues dans les en-têtes des GeoTIFF, dans
`application/static/geostat/metadata.json` et `data/metadata/modeles.json`.

## Fichiers du modèle retenu

| Fichier | Contenu | Unité | Plage des valeurs |
|---|---|---|---|
| `temperature_estimee.tif` | LST diurne estimée (krigeage) | °C | 22,98 à 27,40 °C |
| `incertitude_krigeage.tif` | Écart-type de krigeage | °C | 0,45 à 1,15 °C |

Ces deux fichiers sont identiques, octet pour octet, à ceux de `modeles/gaussian_ordinary/` et aux livrables `5_Raster_*.tif`.

## Métadonnées communes

| Élément | Valeur |
|---|---|
| Système de référence | WGS 84 / UTM zone 29N — **EPSG:32629** (mètres) |
| Format | GeoTIFF, 1 bande, float32, compression deflate |
| Taille de la grille | 286 colonnes × 186 lignes |
| Résolution | 500 m × 500 m |
| Emprise (m) | X 536 500 à 679 500 ; Y 3 415 000 à 3 508 000 |
| Valeur nodata | −9999 (cellules hors de la province) |
| Masque | province d’Al Haouz (FAO GAUL 2025 niveau 2, 6 006,7 km²) ; cellule conservée si son centre est dans le polygone : 24 013 cellules valides |
| Période | octobre 2026 |
| Source des données | NASA LP DAAC MOD11A2.061 (LST_Day_1km), via Google Earth Engine ; altitude Copernicus DEM GLO-30 |
| Résolution des données sources | 926,625 m (MODIS) ; la grille de 500 m facilite la lecture sans ajouter d’information |

## Modèle utilisé

Krigeage ordinaire, variogramme gaussien isotrope, voisinage global :

    γ(h) = c₀ + c · [1 − exp(−3h² / a²)]   pour h > 0, γ(0) = 0

| Paramètre | Valeur |
|---|---|
| Pépite c₀ | 0,1938 °C² |
| Palier partiel c | 0,9716 °C² |
| Palier c₀ + c | 1,1655 °C² |
| Portée pratique a | 26,1 km |
| Dérive | constante inconnue (krigeage ordinaire) |

Validation croisée sur les 100 parcelles (parcelles partageant un pixel MODIS exclues de chaque pli) :
RMSE 0,625 °C, RMSSE 1,191 ; en 4 blocs (quadrants autour du point médian des parcelles) :
RMSE 0,771 °C, RMSSE 1,099.

Règle de choix : RMSSE entre 0,7 et 1,3 au point et en blocs, puis plus petite RMSE en blocs
(départage par la RMSE au point si l’écart est inférieur à 0,02 °C).

## Production

1. `scripts/extraction_gee.py` → `data/processed/parcels_temperatures.csv` (LST et altitude des 100 parcelles).
2. `scripts/recalcul_variogramme.py`, `scripts/validation_refit_par_pli.py` → `data/metadata/modeles.json`, `data/processed/model_comparison.csv`.
3. `scripts/krigeage.py --toutes --publier` → ce dossier, `modeles/` et les livrables ; contrôle : `scripts/verifier_krigeage.py`.

## Dossier `modeles/`

Les 12 variantes, une par sous-dossier `<variogramme>_<méthode>`, chacune avec `temperature_estimee.tif`
et `incertitude_krigeage.tif` (même grille, même CRS, même nodata).

| Variante | LST estimée (°C) | Écart-type (°C) | RMSE point / blocs (°C) | RMSSE point / blocs | Admissible | Rang |
|---|---|---|---|---|---|---|
| `gaussian_ordinary` (**retenu**) | 22,98 – 27,40 | 0,45 – 1,15 | 0,625 / 0,771 | 1,191 / 1,099 | oui | 1 |
| `exponential_ordinary` | 22,54 – 28,04 | 0,05 – 1,22 | 0,612 / 0,802 | 1,229 / 0,978 | oui | 2 |
| `linear_ordinary` | 23,79 – 27,29 | 0,64 – 1,59 | 0,632 / 0,814 | 0,869 / 0,884 | oui | 3 |
| `exponential_universal` | 20,54 – 28,04 | 0,05 – 1,72 | 0,570 / 1,011 | 1,154 / 1,235 | oui | 4 |
| `exponential_external` | 13,70 – 28,02 | 0,05 – 4,77 | 0,599 / 1,021 | 1,072 / 1,154 | oui | 5 |
| `linear_external` | 15,90 – 27,44 | 0,72 – 4,21 | 0,713 / 1,096 | 0,876 / 1,292 | oui | 6 |
| `gaussian_external` | 13,97 – 27,70 | 0,42 – 4,77 | 0,612 / 1,105 | 1,131 / 1,286 | oui | 7 |
| `spherical_ordinary` | 22,58 – 27,97 | 0,18 – 1,15 | 0,589 / 0,792 | 1,315 / 1,047 | non | 8 |
| `linear_universal` | 20,95 – 27,48 | 0,68 – 1,61 | 0,631 / 1,045 | 0,866 / 1,302 | non | 9 |
| `gaussian_universal` | 20,42 – 27,55 | 0,48 – 1,69 | 0,588 / 1,092 | 1,048 / 1,356 | non | 10 |
| `spherical_universal` | 20,33 – 27,71 | 0,41 – 1,71 | 0,560 / 1,108 | 0,994 / 1,364 | non | 11 |
| `spherical_external` | 13,99 – 27,91 | 0,23 – 4,72 | 0,588 / 1,120 | 1,159 / 1,303 | non | 12 |

## Utilisation

- Application : F7 lit ces fichiers avec rasterio (valeur au clic, `/api/geostat/valeur`) et en tire une grille JSON
  (`/api/geostat/grille`) ; l’affichage utilise des PNG rendus à partir des GeoTIFF (`application/static/geostat/variantes/`).
- WMS : `application/mapserver/geostat.map` publie les deux fichiers du modèle retenu.
- SIG : ouvrir directement dans QGIS ou ArcGIS.

**Interprétation.** La LST est une température de surface diurne, pas une température de l’air. Les 100 parcelles
sont situées entre 517 et 1 318 m (plaine du Haouz et piémonts) : dans le Haut Atlas, sans observation, le krigeage
ordinaire revient vers la moyenne et l’écart-type est maximal ; ces valeurs ne décrivent pas la température réelle
de la montagne.
