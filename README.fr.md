# AgriData Lake, Al Haouz (zone Z6)

Projet fédérateur Big Data & NoSQL, groupe 8 : Youssef Sabri et Idriss Lemnouni.

AgriData Lake prolonge AgriParcelles. Il porte sur la zone Z6, la province d'Al Haouz entière (contour FAO GAUL 2025), et sur les 100 parcelles finales de l'application AgriParcelles, numérotées de `Z6-0001` à `Z6-0100` : 15 parcelles initiales à culture déclarée et 85 parcelles numérisées sur le NDVI Sentinel-2 dans toute la province. Chaque parcelle a quatre capteurs simulés qui mesurent chaque minute. Le lac contient la LST MODIS et VIIRS depuis 2019, le NDVI Sentinel-2 à 10 m et la météo ERA5-Land.

La pile comprend Kafka, HDFS et Spark, Cassandra, TimescaleDB avec PostGIS, Valkey et Qdrant. Nous avons pris le socle commun et deux spécialisations :

- A, le flux, avec Spark Structured Streaming et Cassandra ;
- D, les vecteurs, avec Qdrant.

## Livrables

| Livrable | Fichier |
|---|---|
| Rapport (25 pages au plus) | [Livrables/Rapport_AgriData_Al_Haouz.pdf](Livrables/Rapport_AgriData_Al_Haouz.pdf) |
| Note de dimensionnement (3 pages au plus) | [Livrables/Note_dimensionnement_Z6.pdf](Livrables/Note_dimensionnement_Z6.pdf) |
| Support de soutenance, PowerPoint 16:9 importable dans Canva, avec les notes de l'orateur | [Livrables/Soutenance_AgriData_Al_Haouz.pptx](Livrables/Soutenance_AgriData_Al_Haouz.pptx) |
| Schéma du workflow de l'application en une figure, des sources aux pages `/` et `/haouz` (SVG et PNG) | [Livrables/figures/workflow_application.png](Livrables/figures/workflow_application.png), [SVG](Livrables/figures/workflow_application.svg) |
| Journal d'installation, d'exploitation et de démonstration, avec les temps mesurés | [JOURNAL.md](JOURNAL.md) |
| Rôle et usage de chaque script | [scripts/README.md](scripts/README.md) |

`scripts/livrables.py` et `scripts/presentation.py` produisent ces documents à partir des mesures enregistrées dans `data/gold/*.json`. Aucun chiffre n'y est saisi à la main. Une valeur absente apparaît en rouge dans le PDF et « n. m. » dans le support.

`python scripts/emballer.py` rassemble le projet dans `final_resultat_de_travail.zip`, à côté de ce dossier, et contrôle que les fichiers indispensables y sont.

## Prérequis

- Windows 10 ou 11 et Docker Desktop avec le moteur WSL 2. La VM Docker doit avoir 8 Gio de mémoire. La note de dimensionnement donne l'espace disque par store.
- Un SSD pour le disque de la VM Docker. Sur un disque dur, le quorum KRaft perdait son leader : `docker-compose.yml` allonge ses délais et laisse 30 s d'arrêt aux brokers (JOURNAL.md, section 8).
- Python 3.11 ou plus récent sur le poste, pour les scripts hôtes : acquisition, panne d'un broker, mesures de la pile, contrôles, captures et livrables.
- Microsoft Edge, pour l'impression des PDF et les captures d'écran.

## Démarrer la pile

```powershell
docker compose --profile socle build web
docker compose --profile socle --profile flux --profile vecteurs up -d
```

Ouvrir ensuite **http://127.0.0.1:5000/haouz** pour F8 à F12. La racine sert AgriParcelles (F1 à F7). Deux services seulement sont publiés, sur 127.0.0.1 : Flask sur le port 5000 et l'interface du NameNode sur le port 9870. Les autres restent sur le réseau Docker.

Après un arrêt brutal du poste ou de Docker Desktop, reprendre comme dans `JOURNAL.md`, section 7 : les stores d'abord, puis Kafka (chaque partition doit avoir un leader), enfin le flux et le simulateur, qui rejoue les minutes manquées depuis son dernier repère. Si Docker Desktop ne démarre plus, la même section donne les deux dossiers de sockets à renommer.

| Profil | Services |
|---|---|
| `socle` | `kafka1`, `kafka2`, `kafka3` (KRaft), `kafka-init` (topics), `namenode`, `datanode`, `timescale` (TimescaleDB et PostGIS), `valkey`, `web` (Flask et Gunicorn), `outbox` (relais F5), `jobs` (image d'exécution des traitements par lots) |
| `flux` | `cassandra`, `cassandra-init`, `flux` (Spark Structured Streaming), `simulateur` (mode direct) |
| `vecteurs` | `qdrant` |

Les traitements par lots tournent dans l'image d'exécution :

```powershell
docker compose run --rm --no-deps -T jobs python scripts/<script>.py
```

L'image contient les scripts, les gabarits et le JavaScript. Après une modification, reconstruire avec `docker compose --profile socle build web`, puis relancer `up -d`.

## Vérifier l'application

Pile démarrée, depuis la racine du projet :

```powershell
python scripts/verifier_province.py
python scripts/verifier_application.py
```

`verifier_province.py` contrôle F1 à F7, les parcelles et le contour de la province ; il n'écrit son rapport (`data/gold/verification.json`) que si tout passe. `verifier_application.py` envoie aux 29 routes de l'application des requêtes valides et des requêtes qu'elle doit refuser (entrée invalide, parcelle absente ou verrouillée), compare chaque code HTTP au code attendu et relit les réponses en JSON strict. Il ne modifie rien et écrit son bilan dans `data/gold/verification_routes.json`.

## Reconstruire les données

[JOURNAL.md](JOURNAL.md) donne l'ordre complet : acquisition, chargement HDFS, lac Spark, stores de service, flux, vérifications et livrables. Il précise pour chaque étape la commande, la durée mesurée et les incidents rencontrés. Sa section 13 retrace la passe finale du 10 décembre sur les 100 parcelles d'AgriParcelles, dont les livrables citent les mesures.

## Données et licences

| Donnée | Licence et accès |
|---|---|
| Contour de la province d'Al Haouz | FAO, Global Administrative Unit Layers (GAUL) 2025, niveau 2, repris de l'application AgriParcelles finale |
| MOD11A2 v061 et VNP21A2 v002 | NASA LP DAAC, sous-ensembles de l'ORNL DAAC |
| Sentinel-2 L2A | ESA Copernicus, via Microsoft Planetary Computer |
| ERA5-Land | ECMWF, via l'API historique d'Open-Meteo |

Les capteurs sont simulés à partir d'ERA5-Land, car ces parcelles n'en ont pas. Les photos du support viennent de Wikimedia Commons ; leurs auteurs et licences figurent sur les diapositives et dans les références.
