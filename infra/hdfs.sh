#!/usr/bin/env bash
# Chargement de la couche bronze et du référentiel dans HDFS, depuis le conteneur namenode :
#   docker compose exec -T namenode bash /imports/hdfs.sh
# Les fichiers restent compressés (gzip) : Spark les lit tels quels.
set -euo pipefail
hdfs dfsadmin -safemode wait
hdfs dfs -mkdir -p /agri/bronze /agri/reference /agri/gold
for source in lst viirs ndvi era5; do
  if compgen -G "/imports/data/bronze/$source/*.csv.gz" >/dev/null; then
    hdfs dfs -mkdir -p "/agri/bronze/$source"
    hdfs dfs -put -f /imports/data/bronze/"$source"/*.csv.gz "/agri/bronze/$source/"
  fi
done
hdfs dfs -put -f /imports/data/processed/support_modis.csv /agri/reference/support_modis.csv
echo "Répertoires, fichiers, octets, chemin :"
hdfs dfs -count -h /agri/bronze/* /agri/reference
hdfs dfs -du -s -h /agri/bronze
