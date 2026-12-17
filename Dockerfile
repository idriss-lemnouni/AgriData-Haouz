# Image d'exécution commune : API Flask (gunicorn), jobs Spark en mode local, simulateur, outbox.
# Spark 3.5.6 et son JRE 17 sont repris de l'image officielle apache/spark, déjà présente sur le poste :
# ni pyspark (environ 320 Mo) ni un second JRE ne sont téléchargés.
FROM apache/spark:3.5.6 AS spark

FROM python:3.11-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 TZ=UTC \
    JAVA_HOME=/opt/java/openjdk SPARK_HOME=/opt/spark
ENV PATH=/opt/java/openjdk/bin:/opt/spark/bin:$PATH
COPY --from=spark /opt/java/openjdk /opt/java/openjdk
COPY --from=spark /opt/spark /opt/spark
# libexpat1 : requise par la roue rasterio (GDAL embarqué), absente de l'image slim.
RUN apt-get update && apt-get install -y --no-install-recommends libsqlite3-mod-spatialite libexpat1 \
    && rm -rf /var/lib/apt/lists/* \
    && site="$(python -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')" \
    && { echo /opt/spark/python; ls /opt/spark/python/lib/py4j-*-src.zip; } > "$site/spark.pth"
WORKDIR /projet
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && python -c "import pyspark; print('PySpark', pyspark.__version__)"
# Journaux de jobs lisibles : pas de barre de progression Spark (retours chariot) dans les sorties.
RUN mkdir -p /opt/spark/conf && echo "spark.ui.showConsoleProgress false" >> /opt/spark/conf/spark-defaults.conf
COPY . .
ENV PYTHONPATH=/projet/scripts SPARK_LOCAL_IP=127.0.0.1 OPENBLAS_NUM_THREADS=1 PYSPARK_PYTHON=python3
CMD ["gunicorn", "-w", "2", "--threads", "8", "--timeout", "120", "-b", "0.0.0.0:5000", "--chdir", "application", "app:app"]
