"""Démonstration : contrôle les fichiers, travaille sur une copie de la base et ouvre F7."""
import argparse
from contextlib import closing
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import sys
import tempfile
from threading import Timer
import webbrowser

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'application'
BASE = APP / 'data' / 'agriparcelles.sqlite'


def fichiers_attendus():
    for variogramme in ('spherical', 'exponential', 'gaussian', 'linear'):
        for methode in ('ordinary', 'universal'):
            nom = f'{variogramme}_{methode}'
            for tif in ('temperature_estimee', 'incertitude_krigeage'):
                yield ROOT / 'rasters' / 'modeles' / nom / f'{tif}.tif'
            for couche in ('temperature', 'incertitude'):
                yield APP / 'static' / 'geostat' / 'variantes' / f'{nom}_{couche}.png'
    for tif in ('temperature_estimee', 'incertitude_krigeage'):
        yield ROOT / 'rasters' / f'{tif}.tif'
    for nom in ('metadata.json', 'relief_z6.png', 'zone_z6.geojson'):
        yield APP / 'static' / 'geostat' / nom
    for nom in ('modeles.json', 'exploration.json'):
        yield ROOT / 'data' / 'metadata' / nom
    for nom in ('parcels_temperatures', 'model_comparison', 'cross_validation', 'variogramme_experimental'):
        yield ROOT / 'data' / 'processed' / f'{nom}.csv'
    for nom in ('01_repartition_parcelles', '02_histogramme_temperature', '14_comparaison_variogrammes',
                '18_comparaison_rmse'):
        yield ROOT / 'figures' / f'{nom}.png'
    yield BASE


def controler(port):
    problemes = [f'Fichier absent : {p.relative_to(ROOT)}' for p in fichiers_attendus() if not p.is_file()]
    try:
        from init_db import trouver_spatialite
        print('SpatiaLite :', trouver_spatialite())
    except RuntimeError as erreur:
        problemes.append(str(erreur))
    if BASE.is_file():
        with closing(sqlite3.connect(BASE.as_uri() + '?mode=ro', uri=True)) as db:
            try:
                nombre = db.execute('SELECT count(*) FROM geostat_observations').fetchone()[0]
            except sqlite3.DatabaseError as erreur:
                problemes.append(f'Base illisible : {erreur}')
            else:
                if nombre != 100:
                    problemes.append(f'La base contient {nombre} observations au lieu de 100.')
    with socket.socket() as essai:
        if essai.connect_ex(('127.0.0.1', port)) == 0:
            problemes.append(f'Le port {port} est déjà utilisé. Fermez l’autre serveur ou ajoutez -Port {port + 1}.')
    return problemes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=5000)
    parser.add_argument('--sans-navigateur', action='store_true')
    options = parser.parse_args()
    problemes = controler(options.port)
    if problemes:
        sys.exit('Démonstration impossible :\n- ' + '\n- '.join(problemes))
    copie = Path(tempfile.mkdtemp(prefix='agriparcelles_')) / 'demo.sqlite'
    shutil.copyfile(BASE, copie)
    os.environ['AGRIPARCELLES_DB'] = str(copie)
    from app import app
    url = f'http://127.0.0.1:{options.port}/#f7'
    print(f'Fichiers et base contrôlés. La base de travail est une copie : {copie}')
    print(f'Application : {url}\nArrêt : Ctrl+C')
    if not options.sans_navigateur:
        Timer(1.5, webbrowser.open, [url]).start()
    app.run(host='127.0.0.1', port=options.port, debug=False, threaded=True)


if __name__ == '__main__':
    main()
