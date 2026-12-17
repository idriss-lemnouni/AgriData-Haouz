# Journal d'installation et de configuration, AgriData Lake Z6

Youssef Sabri et Idriss Lemnouni
Groupe 8, zone Z6 : Al Haouz (Marrakech)
Projet fédérateur Big Data & NoSQL 2026-2027
Mise à jour : 10 décembre 2026

Les heures sont en temps universel (UTC), comme dans les journaux Docker. Les durées viennent des journaux d'exécution et des fichiers `data/gold/*.json` ; le rapport et le support les relisent dans ces fichiers.

Les sections 2 à 8 racontent la première installation, les 8 et 9 décembre, sur les 100 parcelles initiales : un disque de 10 km autour de (31,55 ; −7,85), dont 40 débordaient la limite de la province. Le 10 décembre, toute la chaîne a été rejouée sur les 100 parcelles finales de l'application AgriParcelles, réparties dans toute la province (section 13). Le rapport, la note et le support reprennent les mesures de cette passe finale ; les sections 9 à 12 en sont à jour.

## 1. Environnement et versions

Poste : Windows 11 64 bits, 16 Go de mémoire, Docker Desktop avec le moteur WSL 2. La VM Docker dispose de 8 processeurs et de 7,6 Gio de mémoire, avec 2 Gio de swap. Son disque (`docker_data.vhdx`, 49 Go au départ) a été déplacé sur `D:\DockerData` avant la construction des images.

Les scripts hôtes tournent avec Python 3.13 (3.11 au minimum), leurs dépendances étant celles de `requirements.txt`. Microsoft Edge sert à imprimer les PDF et à prendre les captures.

| Services | Image | Version |
|---|---|---|
| `kafka1`, `kafka2`, `kafka3`, `kafka-init` | `apache/kafka` | 3.9.0, mode KRaft |
| `namenode`, `datanode` | `apache/hadoop` | 3.4.2 |
| `timescale` | `agridata-z6-timescale`, compilée sur `postgis/postgis:16-3.5-alpine` | TimescaleDB 2.17.2, PostGIS 3.5 |
| `valkey` | `valkey/valkey` | 8 (alpine) |
| `cassandra`, `cassandra-init` | `cassandra` | 5.0, tas de 1 Gio |
| `qdrant` | `qdrant/qdrant` | 1.15.5 |
| `web`, `outbox`, `jobs`, `flux`, `simulateur` | `agridata-z6-runtime` : `python:3.11-slim-bookworm`, avec Spark et le JRE 17 repris de `apache/spark:3.5.6` | Spark 3.5.6 |

Le connecteur `spark-sql-kafka-0-10_2.12` 3.5.6 est résolu par Ivy dans `data/ivy` au premier démarrage, puis réutilisé. Le pilote Python de Cassandra est en version 3.30.1.

L'image d'exécution copie tout le projet (`COPY . .`). Après chaque modification de code, il faut la reconstruire, puis recréer les services :

```powershell
docker compose --profile socle build web
docker compose --profile socle --profile flux --profile vecteurs up -d
```

Les traitements par lots tournent dans un conteneur éphémère :

```powershell
docker compose run --rm --no-deps -T jobs python scripts/<script>.py
```

Règle de mémoire : un seul driver Spark à la fois. Le flux en garde un en permanence (2 Gio de tas) ; les jobs par lots se lancent donc avant le flux ou quand il est arrêté.

## 2. Audit et reprise du projet (8 décembre 2026)

- Relecture du cahier des charges et du code, module par module, contre la grille d'évaluation.
- Retour aux 100 parcelles de la zone Z6. Une version intermédiaire n'en gardait que 60, celles qui sont entièrement dans la limite ADM2. La limite n'est plus qu'un fond cartographique : `data/processed/parcelles_hors_province.json` liste les 40 parcelles qui la débordent, et `verifier_province.py` contrôle cette liste.
- Nouveau script `era5.py` (API historique d'Open-Meteo) : 30 jours horaires pour calibrer le simulateur, et l'historique depuis 2019.
- Job M4 dans `lac.py --geostat` : le protocole du rapport de géostatistique (`geostat_parcelles.py`) est appliqué à chaque composite et à chaque mois avec `applyInPandas`.
- Infrastructure réécrite : table Cassandra en compaction TWCS avec TTL, chargement HDFS du bronze compressé, création idempotente des topics, requêtes de démonstration M5 (`infra/demo.sql`, `infra/demo.cql`), Dockerfiles et Compose par profils.
- Connecteur Kafka de Spark aligné sur la version de Spark de l'image (3.5.6).
- AgriParcelles : la page d'accueil retrouve la zone Z6 (F1 à F7), la province devient une couche de contexte facultative, F5 et F6 sont corrigées. La page `/haouz` (F8 à F12) est refaite puis testée dans le navigateur.
- Douze cartes d'essai : octobre 2026 redonne la portée du rapport de géostatistique (5,04 km, RMSE 0,467).
- Scénario de gel : 520 messages, soit 130 minutes sous 0 °C qui se terminent à la minute courante.
- Démonstrations chronométrées écrites (`demo_mesures.py`, `demo_panne.py`). Les scripts devenus inutiles sont rangés dans `archive/`, chacun avec la raison de son retrait (`archive/LISEZMOI.md`).

## 3. Acquisition des données (8 et 9 décembre 2026)

Commandes sur le poste, depuis la racine du projet :

```powershell
python scripts/ref_parcelles.py
python scripts/acquerir.py --historique
python scripts/acquerir.py --produit VNP21A2 --historique
python scripts/bronze_lst.py
python scripts/era5.py --simulation
python scripts/era5.py --historique --depuis 2019
python scripts/sentinel_public.py 2026-09 2026-10 2026-11 --campagnes 2025 2024 2023 2022 2021 2020 2019 --fils 8
python scripts/sentinel_public.py 2019-01 2019-02 2019-03 2019-04 2019-05 2019-06 2019-07 2019-08 --fils 8
python scripts/province.py
```

| Source | Accès | Volume au bronze |
|---|---|---|
| Limite ADM2 Al Haouz | geoBoundaries (ODbL) | 1 contour |
| LST jour MOD11A2 v061 (Terra) et VNP21A2 v002 (VIIRS S-NPP) | sous-ensembles de l'ORNL DAAC | 362 composites MODIS et 244 composites VIIRS, en CSV gzip |
| NDVI Sentinel-2 L2A, pixels de 10 m, classes SCL 4 et 5 | COG publics de Microsoft Planetary Computer | 95 mois (janvier 2019 à novembre 2026), 14 400 205 lignes pixel-date, 84 Mo compressés |
| ERA5-Land horaire | API historique d'Open-Meteo | 8 fichiers annuels de 2019 à 2026 |

Le NDVI vient des COG publics, sans compte Earth Engine. Un mois demande de 1 à 14 minutes selon le nombre de scènes (mars 2026 : 25 scènes, 243 s). Le téléchargement, interrompu à 33 mois sur 95, a repris sur les mois manquants et s'est terminé le 9 décembre à 03:36.

## 4. Construction et démarrage de la pile (9 décembre 2026)

1. `docker compose --profile socle --profile flux --profile vecteurs build` construit l'image d'exécution et l'image `agridata-z6-timescale`, qui compile TimescaleDB 2.17.2. Ensuite, `build web` suffit après une modification du code.
2. Incident : au démarrage, `web` s'arrêtait sur l'import de rasterio, faute de la bibliothèque libexpat dans l'image `slim`. Elle est ajoutée au Dockerfile.
3. `docker compose --profile socle up -d`. Le service `kafka-init` crée les topics (`infra/topics.sh`) avec 6 partitions, réplication 3 et `min.insync.replicas=2`. La rétention est de 14 jours pour `capteurs.mesures`, de 30 jours pour `alertes` et illimitée pour `parcelles.evenements`.
4. Contrôle des topics :

```powershell
docker compose exec kafka1 /opt/kafka/bin/kafka-topics.sh --bootstrap-server kafka1:9092 --describe --topic capteurs.mesures
```

## 5. Chargement du lac (9 décembre 2026)

| Heure (UTC) | Étape | Commande | Durée et résultat |
|---|---|---|---|
| 03:49 | Bronze vers HDFS | `docker compose exec -T namenode bash /imports/hdfs.sh` | 5 min 49 s ; 150 Mo sous `/agri/bronze` (ERA5 8 fichiers, LST 362, NDVI 95, VIIRS 244) et le référentiel |
| 03:55 | Rejeu de 30 jours de capteurs | `... jobs python scripts/simulateur.py rejeu` | 17 293 964 messages en 357,9 s, soit 48 322 messages/s ; défauts injectés listés dans `data/gold/defauts_injectes.json` |
| 04:13 | Lac complet | `... jobs python scripts/lac.py --lst --geostat --ndvi --benchmark` | LST : 202,6 s ; 5 084 278 lignes silver ; calibrage VIIRS sur MODIS : R² 0,91, biais du backtest 2023-2024 ramené de −5,36 à −1,65 °C. Arrêté ensuite pendant M4 (AQE, voir plus bas) |
| 04:24 | Lac, reprise après la LST | `... jobs python scripts/lac.py --geostat --ndvi --benchmark` | M4 : 1 641 modèles en 1 064,9 s ; NDVI : 11 459 306 pixels-dates valides sur 14 400 205, 579 dates, 172,5 s ; benchmark CSV contre Parquet |
| 04:54 | Cartes krigées F12 | `... jobs python scripts/cartes_zone.py` | 2 min 36 s |
| 04:57 | Variogramme NDVI au pixel | `... jobs python scripts/ndvi_variogramme.py 2026-10-12 --max-m 25000 --pas-m 250` | 25 144 pixels, 316 097 796 paires, 42,7 s de calcul |
| 05:17 | Vérification M4 | `... jobs python scripts/verifier_m4.py` | 18 s ; les 6 variantes d'octobre 2026 retrouvées à 10⁻³ près ; carte de F7 retrouvée à 0,00027 °C près sur 1 257 cellules |

Les points de suspension remplacent `docker compose run --rm --no-deps -T`.

Incidents et corrections :

- **Topic rejoué deux fois.** Un premier rejeu, lancé pendant la construction de l'image, avait laissé 16 954 453 messages dans le topic au lieu de 17 293 964, et aucun manifeste des défauts. Le topic `capteurs.mesures` a été supprimé, recréé avec les mêmes réglages, puis rejoué en entier : c'est le rejeu de 03:55.
- **1 950 blocs HDFS sous-répliqués.** Spark écrivait avec la réplication par défaut du client (3), alors que la pile n'a qu'un DataNode. Correction : `HADOOP_CONF_DIR` pointe vers la configuration du NameNode (`dfs.replication=1`), les écritures sont regroupées par mois, et les fichiers déjà écrits sont ramenés à la réplication 1 (`hdfs dfs -setrep -R 1 /agri`). Le job a été arrêté à 04:10 (code 137, arrêt volontaire), puis relancé.
- **Étape M4 sur quelques cœurs seulement.** L'exécution adaptative de Spark (AQE) fusionnait les partitions du shuffle, si bien que les 1 641 ajustements tournaient sur une ou deux tâches. La fusion est désactivée pendant l'étape `geostat` : 32 tâches, 8 en parallèle. Le job a été arrêté à 04:24 (code 137, arrêt volontaire), puis relancé sans l'étape LST, déjà faite.

## 6. Stores de service et contrôle qualité (9 décembre 2026)

| Heure (UTC) | Étape | Commande | Durée et résultat |
|---|---|---|---|
| 05:16 | Valkey et TimescaleDB | `... jobs python scripts/serving.py --stores` | 87 s, dont 44,5 s pour TimescaleDB : 100 parcelles PostGIS, 85 542 lignes parcelle-date, 1 641 variogrammes, 624 888 heures-cellules ERA5 |
| 05:18 | Qualité des 17,3 M messages | `... jobs python scripts/qualite.py` | 663,1 s ; aucun rejet de schéma ; 3 défauts manqués et 1 faux positif sur 64 948 défauts injectés |
| 05:30 | Profils NDVI vers Qdrant | `... jobs python scripts/serving.py --phenologie` | 45 s ; 699 profils de 36 composites |

Incidents et corrections :

- **Rafraîchissement des agrégats continus.** `CALL refresh_continuous_aggregate` ne peut pas s'exécuter dans une transaction, alors que psycopg2 en ouvre une par défaut. Le premier passage de `serving.py --stores` s'est arrêté à 04:59 ; l'appel passe désormais en mode autocommit.
- **VM Docker saturée pendant `qualite.py`.** Avec un driver de 3 Gio et le JVM d'un client HDFS, la VM a atteint 6,9 Gio sur 7,6 : le moteur Docker ne répondait plus. Les processus ont été arrêtés depuis WSL. Correction : relecture persistée sur disque (`DISK_ONLY`), 48 partitions de shuffle, driver de 2 Gio, et HDFS arrêté pendant le job, qui ne lit que Kafka.
- **Contrôle de culture séparé du chargement.** `serving.py --controle` relit la collection Qdrant sans Spark. On peut ainsi refaire le contrôle de F10 pendant que le flux tourne. Il calcule aussi la part des voisins de même campagne et de même culture, comparée à un tirage au hasard.

## 7. Flux temps réel (9 décembre 2026)

```powershell
docker compose --profile socle --profile flux --profile vecteurs up -d
```

`cassandra-init` crée le keyspace `agri` (`infra/cassandra.cql`). Le facteur de réplication déclaré, 3, est celui du cluster commun ; sur le nœud unique du poste, les écritures se font en `LOCAL_ONE`. Le service `flux` démarre `flux.py --offset earliest` : sans point de reprise, il relit tout `capteurs.mesures`. Ses points de reprise sont sur HDFS, sous `/projet/data/checkpoints`. Le simulateur, lui, publie en temps réel (mode `direct`).

Le rattrapage traite des lots de 300 000 messages (`maxOffsetsPerTrigger`), soit environ 12 h 30 de mesures chacun.

Incidents et corrections :

- **Connexion à Cassandra refusée sous la charge** (05:35). La connexion de contrôle du pilote n'attendait que 5 s : `NoHostAvailable`, puis redémarrage du conteneur. Correction dans `write_cassandra` : délais de 30 s, ni lecture du schéma ni lecture de l'anneau, protocole v5, et cinq essais de connexion.
- **Contre-pression de Cassandra** (05:46). Saturé, le nœud cesse de lire le socket, et le pilote répond `Connection is overloaded`. Les INSERT étant idempotents (même clé, mêmes valeurs), les lots refusés sont renvoyés après une pause croissante, avec 16 puis 4 requêtes simultanées. Un lot de 300 000 lignes passe alors en 112 s, dont 66 s d'écriture dans Cassandra.
- **DNS de Docker sous pression mémoire** (06:06). La VM utilisait 1,35 Gio de swap. Le client HDFS, qui résolvait le nom `datanode` à chaque écriture de bloc, a reçu `UnknownHostException datanode:9866`. Correction dans `infra/hdfs-site.xml` : `dfs.client.use.datanode.hostname=false`, les clients utilisent l'adresse IP enregistrée du DataNode.
- **Démonstrations lancées pendant le rattrapage** (06:00). La première chaîne de mesures a pris un redémarrage automatique du flux pour un arrêt et a lancé `serving.py --extraits` et `demo_mesures.py tout` trop tôt. Or l'étape M5 de `infra/demo.sql` compresse les blocs de plus de 7 jours, y compris les blocs de novembre que le flux remplissait encore. Les upserts de `capteurs_5min` ont alors échoué (`deadlock detected`, `tuple decompression limit exceeded`), et le flux a redémarré en boucle. Corrections : les trois blocs ont été décompressés (`decompress_chunk`). L'écrivain trie ses clés, réessaie après un interblocage et lève la limite de décompression pour sa session. La nouvelle chaîne lit l'état du conteneur et attend l'horloge du flux. Les mesures de 06:00 sont remplacées par celles prises après le rattrapage.
- **Client d'administration Kafka détruit trop tôt** (`demo_mesures.py`). Écrit `kafka_admin().create_topics(...)[nom].result(60)`, l'appel détruisait le client dès le retour de `create_topics`, ce qui annulait la requête en cours (`KafkaError _DESTROY`). La mesure de débit M1 échouait, et la lecture de la rétention aussi. Le client est maintenant gardé dans une variable jusqu'à la réponse.
- **Image reconstruite pendant le rattrapage** (06:33). La construction de l'image d'exécution (`build web`) a chargé la VM. Le DNS de Docker n'a plus résolu `valkey` ni les brokers (`Temporary failure in name resolution`), et le flux s'est arrêté. Il a repris seul à son point de reprise : c'est le premier redémarrage du conteneur. Règle retenue : pas de construction d'image pendant un rattrapage.
- **Redémarrage du poste par Windows Update** (07:12, puis 07:15). Le flux en était au lot 65, avec 47 h de retard, et la chaîne de mesures s'est arrêtée avec lui. Au redémarrage, Docker Desktop s'arrêtait dès le lancement : deux sockets Unix de la session précédente ne pouvaient plus être supprimés (`The file cannot be accessed by the system`), `%LOCALAPPDATA%\Docker\run\dockerInference`, puis `%LOCALAPPDATA%\docker-secrets-engine\engine.sock`. À 14:11, l'option « Reset to factory defaults » de la fenêtre d'erreur a été choisie. Elle n'a rien réparé : elle a changé 2 réglages d'affichage sur 158 et supprimé les plugins de la CLI, l'état de buildx et l'historique des constructions. Le disque de données `D:\DockerData\docker_data.vhdx` (67 Go), qui porte les images et les volumes, est resté intact. Correction : les deux dossiers ont été renommés, puis Docker Desktop relancé. Le moteur était prêt en 85 s.
- **Reprise de la pile** (14:24 à 14:37). Le moteur a relancé seuls les conteneurs dotés d'une politique de redémarrage : les brokers, `flux`, `simulateur`, `outbox` et `web`. Les stores sont restés arrêtés (code 255). Le flux a donc été arrêté le temps de démarrer les stores, puis on a contrôlé l'état. HDFS était hors du mode sans échec, sans bloc manquant. Les points de reprise de chacune des trois requêtes ne contenaient qu'un lot planifié et non validé, que Spark rejoue. Le quorum KRaft, lui, a mis 7 minutes à se reformer. Les contrôleurs se refusaient leurs votes (`No controller appears to be active`, `DUPLICATE_BROKER_REGISTRATION`), et `kafka1` et `kafka2` ont redémarré trois fois, la dernière à 14:32:20. Relancé à 14:31:34, le flux a traité son lot 66 en 11,5 s et rattrapé son retard à 14:37:39 (lot 75). Enfin, `web` a été recréé à 14:36 sur l'image de 06:34.
- **Sept heures de mesures perdues** (07:13 à 14:27). À 14:25, le simulateur a repris à sa dernière minute notée (07:12) et mis en file 433 minutes d'historique, soit 173 200 messages. Les partitions n'avaient pas de leader, et Kafka a refusé l'identifiant de producteur idempotent (`Coordinator load in progress`) jusqu'à 14:32:29. Les messages ont donc expiré dans la file au bout de 5 min (`message.timeout.ms`). Or le simulateur avait déjà avancé son repère. `flush(60)` rendait le nombre de messages restants, que le code ne lisait pas, et les échecs de livraison n'étaient relus qu'à la fermeture, jamais atteinte en mode continu. À 14:34, le flux a émis 400 alertes `capteur_muet`, une par capteur, toutes sur un silence commencé à 07:12 : elles étaient justes. Correction du simulateur : il attend que chaque partition ait un leader et deux réplicas synchronisés. Il n'avance son repère qu'après l'accusé de réception de Kafka, et il s'arrête en erreur au premier échec ; le conteneur (`restart: on-failure`) repart alors du dernier repère confirmé. Le trou a été comblé à 15:06 par `scripts/rattrapage.py`, simulateur arrêté pour qu'aucune minute en temps réel ne tombe dans le même micro-lot. Le script a régénéré la plage et publié 173 190 messages en 0,8 s, en sautant les 460 mesures déjà présentes (scénario froid de Z6-0042). Le flux les a écrits dans Cassandra en 22 s. Ses requêtes fenêtrées ont écarté les 173 143 messages valides, arrivés 7 h après le watermark de 10 min. Les 35 100 fenêtres de 5 min de la plage ont donc été recalculées depuis Cassandra, en 6,5 s. Les 5 alertes `capteur_muet` du rattrapage correspondent aux pannes simulées de la parcelle Z6-0082. Les fenêtres horaires de HDFS gardent le trou : aucune route ne les lit, et le puits fichier de Spark ignore les fichiers qu'il n'a pas écrits.

Reprise après un arrêt brutal du poste ou de Docker Desktop :

```powershell
Rename-Item "$env:LOCALAPPDATA\Docker\run" "run.perime-$(Get-Date -Format yyyyMMddHHmmss)"
Rename-Item "$env:LOCALAPPDATA\docker-secrets-engine" "docker-secrets-engine.perime-$(Get-Date -Format yyyyMMddHHmmss)"
# Lancer Docker Desktop aussitôt (un lancement manqué laisse un nouveau socket : renommer de nouveau), attendre que « docker info » réponde, puis :
docker stop agridata-z6-flux-1 agridata-z6-simulateur-1
docker compose --profile socle --profile flux --profile vecteurs up -d --no-recreate namenode datanode timescale valkey cassandra qdrant
docker exec agridata-z6-namenode-1 hdfs dfsadmin -safemode get
# Rien en sortie = chaque partition a un leader. Un broker peut s'arrêter seul une minute après son lancement
# (DUPLICATE_BROKER_REGISTRATION, section 8) : Docker le relance, il suffit de reposer la question.
docker exec agridata-z6-kafka1-1 /opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:9092 --describe --unavailable-partitions
docker start agridata-z6-flux-1 agridata-z6-simulateur-1
# Mesures manquantes sur une plage, sans rien envoyer (retirer --essai pour combler le trou) :
docker compose run --rm --no-deps -T jobs python scripts/rattrapage.py --debut 2026-12-09T07:13 --fin 2026-12-09T14:27 --essai
```

## 8. Mesures et démonstrations chronométrées (9 décembre 2026)

Pile complète sur le poste, parcelles initiales. Chaque commande écrit son résultat, horodaté, dans `data/gold/`. La passe finale (section 13) a remplacé ces mesures dans `data/gold/` : ce sont les siennes que relisent le rapport, la note et le support.

| Heure (UTC) | Mesure | Commande | Durée et résultat |
|---|---|---|---|
| 14:39 | M1, débit | `... jobs python scripts/demo_mesures.py debit` | 576 056 messages (une journée simulée, défauts compris) produits en 9,3 s, soit 61 828 messages/s, puis relus à 152 534 messages/s ; 0 perte, 0 doublon, 0 inversion d'ordre par clé |
| 14:39 | M1, rejeu | `... jobs python scripts/demo_mesures.py rejeu` | 1 000 000 messages relus en 9,0 s (110 792 messages/s) par un consommateur neuf ; 20 930 556 messages conservés, rétention de 14 jours |
| 15:06 | Rattrapage du 9 décembre | `... jobs python scripts/rattrapage.py --debut 2026-12-09T07:13 --fin 2026-12-09T14:27` | 173 190 messages publiés en 0,8 s ; écrits dans Cassandra en 22 s ; 35 100 fenêtres de 5 min recalculées en 6,5 s |
| 15:13 | M5, Cassandra | `... jobs python scripts/demo_mesures.py cassandra` | 24 h de Z6-0042 sur deux partitions, sans `ALLOW FILTERING` : 5 760 lignes ; première lecture 303 ms, puis médiane 56,8 ms (p95 64,2 ms) |
| 15:13 | M5, TimescaleDB | `... jobs python scripts/demo_mesures.py timescale` | plan de F8 sur 24 h : 5 blocs sur 6 écartés, 19,4 ms d'exécution ; corrélation NDVI / degrés-jours : 72 lignes en 2,5 s ; compression de `capteurs_5min` 439 Mo → 48 Mo (× 9,1) |
| 15:19 | M3, alerte de gel | `... jobs python scripts/demo_mesures.py gel` | 130 minutes froides sur Z6-0001 envoyées en 0,5 s ; alerte reçue par la page `/haouz` (SSE) 3,8 s après l'envoi ; 92 fenêtres de 5 min recalculées |
| 15:28 | M8, caches | `... jobs python scripts/demo_mesures.py cache` | F6 : MISS 43,6 s, puis HIT 30,9 ms (Valkey) ; GEOSEARCH de 2 km : médiane 0,13 ms ; 10 plus proches profils Qdrant : médiane 44,1 ms |
| 15:31 | Volumes | `... jobs python scripts/demo_mesures.py volumes` | 41,3 M enregistrements ingérés, seuil de 30 M atteint ; 21 125 186 messages dans `capteurs.mesures`, 21 103 722 lignes Cassandra sur 3 700 partitions |
| 15:34 | Fenêtres des deux scénarios froids | `... jobs python scripts/rattrapage.py --debut 2026-12-09T12:33 --fin 2026-12-09T14:42 --parcelles Z6-0042 --fenetres`, puis de 13:09 à 15:18 pour Z6-0001 | 108 fenêtres de 5 min recalculées depuis Cassandra pour chaque parcelle (27 fenêtres × 4 capteurs), en 69 s puis 24 s, démarrage du conteneur compris |
| 15:36 | Pile | `python scripts/mesures_pile.py` (hôte) | Kafka 3,7 Go sur disque (1,2 Go par broker), Cassandra 233,4 Mo ; mémoire du flux 1,6 Gio ; routes en médiane sur 20 appels : F8 44,5 ms, F9 143,9 ms, F10 12,5 ms, F12 36,3 ms |
| 21:50 | M1, arrêt d'un broker | `python scripts/demo_panne.py` (hôte) | kafka3 arrêté 38,3 s au milieu de 90 s de production à 2 000 messages/s ; arrêt propre (code de sortie 143) ; 74 journaux rechargés en 17,7 s au redémarrage ; 180 000 messages acquittés, 0 échec d'envoi, 0 perte, 0 doublon ; ISR à 2 réplicas pendant l'arrêt, latence maximale 18,7 s pendant l'élection des leaders (médiane 21,6 ms) ; script complet en 2,0 min |

Les points de suspension remplacent `docker compose run --rm --no-deps -T`.

Incidents et corrections :

- **Alerte de gel mesurée sous charge** (14:42). Le scénario froid lancé juste après le comptage de Cassandra (`volumes`) donnait 13,4 s : les micro-lots du flux duraient alors 8 à 9 s. Mesure refaite pile au repos, à 15:19 : 3,8 s. Le délai suit la durée du micro-lot brut, déclenché toutes les 2 s.
- **Premier HIT de F6 lent.** Sur un processus gunicorn resté inactif, le premier appel prend 0,4 à 2,2 s (chargement de SpatiaLite), contre 20 à 30 ms ensuite. `demo_mesures.py cache` envoie d'abord 16 requêtes réparties sur les deux processus. Avant la soutenance, ouvrir `/haouz` et `/ndvi` (section 9).
- **F6 en échec sur une connexion lente** (15:17). Deux réponses 502 après 56 et 64 s : `TIFFFillTile: Read error ... got 443434 bytes, expected 476411`. GDAL coupait au bout de 30 s le transfert d'une tuile COG de 470 Ko, et la moindre scène illisible faisait échouer la moyenne. Correction dans `application/sentinel2.py` : abandon seulement si le débit reste sous 1 Ko/s pendant 30 s (plafond de 5 min). Une scène qui reste illisible après les reprises est écartée de la moyenne, et F6 ne répond 502 que si plus de la moitié manque. Essai sur Z6-0042, octobre 2026 : 14 images, NDVI 0,614, en 65,5 s avec 8 lectures simultanées (84,9 s avec 4).
- **Courbe F8 sans le froid de la démonstration.** Les 130 minutes froides arrivent après le watermark, avec les `id_message` de mesures déjà reçues : les fenêtres de 5 min les ignorent, alors que Cassandra les garde. `demo_mesures.py gel` recalcule maintenant depuis Cassandra les fenêtres déjà émises. `rattrapage.py --fenetres` recalcule les dernières une fois le watermark passé, ici pour Z6-0042 (scénario de 14:39) et Z6-0001 (15:19).
- **Comptage Cassandra incomplet** (`volumes`, 15:14). Une partition sur 3 700 a dépassé le délai de lecture sous 64 requêtes simultanées et manquait au total. Une partition en erreur est maintenant recomptée seule, avec un délai de 60 s.
- **Test de non-régression écrivant dans la vraie base** (14:52). `verifier_province.py` envoyait à F5 un polygone hors de la province et attendait un refus. Or F5 n'a plus ce contrôle depuis le retour aux 100 parcelles, dont 40 débordent la limite ADM2 : la parcelle Z6-9998 (618 248 ha) a été créée dans `agriparcelles.sqlite`, et son événement publié. Elle a été supprimée par l'API, ce qui a publié `parcelle.supprimee`. Le test n'écrit plus que dans une copie de la base, où il vérifie aussi le refus d'un contour qui se recoupe. Il exigeait en outre la valeur aberrante 9999, alors que le simulateur tire 9999 ou −99.
- **Quorum KRaft instable sur le disque dur** (15:49). La relance de `demo_panne.py` échouait dès la création du topic (délai de 60 s dépassé). Les journaux des brokers montraient un quorum sans leader stable : de 15:20 à 15:50, kafka1 s'est porté candidat 1 535 fois. Cause : la VM Docker est sur un disque dur de 5 400 tr/min (D:), où l'écriture synchronisée de l'état du quorum prenait 0,9 s en médiane et jusqu'à 5,4 s (819 transitions), sous une pression d'E/S de 43 % (`/proc/pressure/io`, full avg10). Or les délais par défaut supposent un SSD : élection en 1 s, lecture du leader en 2 s. Correction dans le bloc commun aux brokers de `docker-compose.yml` : élection 10 s, lecture du leader 20 s, requêtes du quorum 10 s, enregistrement NoOp toutes les 5 s, session des brokers 18 s. Après le redémarrage des brokers un par un (16:08 à 16:12, chacun attendant le retour de toutes ses répliques, 67 à 79 s), l'époque du leader n'a plus bougé de 16:11 à 16:16. À 21:31, pendant le rattrapage du flux, la pression d'E/S atteignait 58 % et le quorum gardait le même leader depuis 21:27 (époque 4 429, retard des suiveurs nul).
- **Brokers tués à l'arrêt** (16:11). Docker Desktop n'accorde ici qu'une seconde d'arrêt aux conteneurs (`StopTimeout = 1`, sur tous les conteneurs du poste). Un broker était donc tué avant la fin de son arrêt contrôlé, puis relisait tous ses journaux au redémarrage : 68 journaux en 31 s pour kafka3 à 16:11 (`unclean log dirs`). Correction : `stop_grace_period: 30s` sur les brokers.
- **Docker Desktop arrêté** (16:19). Pendant le second redémarrage des brokers, Docker Desktop a été arrêté depuis son interface (`monitor.log` : arrêt groupé du projet, puis fermeture), et les conteneurs ont été tués (codes 137 et 255). Relancé à 21:11, le moteur s'arrêtait dès le lancement sur les deux sockets décrits en section 7 : `dockerInference` (21:11), puis `engine.sock` (21:18), puis de nouveau `dockerInference` (21:19), recréé par l'essai précédent et indélébile lui aussi. Il a démarré à 21:21, une fois le dossier `run` renommé juste avant le lancement. Le moteur avait relancé seuls les brokers, `flux`, `outbox` et `simulateur` ; `flux` et `simulateur` ont été arrêtés, puis la pile reprise par étapes : TimescaleDB sain en 131 s, Cassandra 32 s plus tard, HDFS hors du mode sans échec. kafka1 s'est arrêté seul à 21:22:51 : le contrôleur gardait encore la session de son incarnation d'avant l'arrêt et refusait la nouvelle (`DUPLICATE_BROKER_REGISTRATION`) ; un broker qui ne s'est pas inscrit au bout de 60 s s'arrête, et Docker l'a relancé à 21:24:42. kafka3 a redémarré lui aussi vers 21:25, pour une cause non établie : ses journaux ont disparu avec son conteneur, recréé à 21:26. Toutes les partitions avaient leurs répliques à 21:27:13. Le simulateur a rejoué 308 minutes depuis son repère de 16:19 (123 200 messages) ; ce repère, qui n'avance qu'après l'acquittement de Kafka, était à 21:27 dès 21:28, et le flux avait traité ces minutes à 21:31. `rattrapage.py --essai` sur 16:20 à 21:27 retrouve dans Cassandra les 122 680 mesures de la plage et ne trouve rien à publier : les 122 804 messages régénérés comptent aussi les doublons injectés par le simulateur.
- **Panne provoquée trop tard** (21:41). Relancée sur la pile reprise, la démonstration a demandé l'arrêt de kafka3 à 86 s au lieu de 20 s : `kafka-topics.sh`, qui relisait l'état des partitions pendant la production, a mis 86 s à répondre sur le disque chargé. L'arrêt tombait à la fin des 90 s de production, hors de la fenêtre de 20 à 45 s où le script cherchait la latence maximale : 316 ms annoncés, 10,5 s réels à la 89e seconde (mesure conservée sur le poste dans `archive/data_gold/`, hors de l'archive livrée). Corrections dans `demo_panne.py` : état relevé avant la production, démonstration interrompue si l'arrêt part plus de 10 s en retard, latence prise entre la demande d'arrêt et celle de redémarrage. kafka3 avait mis 25 s à s'arrêter proprement, dont 13 s pour céder ses leaders : la démonstration lui laisse désormais 60 s (`docker compose stop -t 60`). Relancée à 21:50, elle demande l'arrêt à 20,0 s et donne un code de sortie 143 (arrêt terminé), 74 journaux rechargés en 17,7 s sans relecture et une latence maximale de 18,7 s pendant l'arrêt, contre 14,0 s à 14:43 avec un broker tué (mesure conservée au même endroit). L'arrêt propre évite la relecture des journaux, pas l'attente. La médiane de chaque seconde dépasse 1 s de la 25e à la 41e seconde (jusqu'à 16,0 s) : presque toute la production attend, et non les seules partitions que dirigeait kafka3. Les journaux des brokers situent cette attente entre l'ouverture de l'arrêt contrôlé de kafka3 (21:51:13) et la réception du nouvel état des partitions par les suiveurs (21:51:31) : sur ce disque, le changement de leaders et d'ISR a pris 18 s.

## 9. Démonstration en soutenance

Dix minutes en direct, dont une panne provoquée. Les commandes se lancent dans PowerShell, à la racine du projet. Les temps sont ceux de la passe finale du 10 décembre (section 13).

Avant la séance, un quart d'heure plus tôt :

```powershell
docker compose --profile socle --profile flux --profile vecteurs up -d
docker ps --format "table {{.Names}}\t{{.Status}}"
docker exec agridata-z6-valkey-1 valkey-cli HGET flux:dernier_lot horloge
docker exec agridata-z6-kafka1-1 /opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:9092 --describe --unavailable-partitions
docker exec agridata-z6-kafka1-1 /opt/kafka/bin/kafka-metadata-quorum.sh --bootstrap-server localhost:9092 describe --status
```

L'horloge du flux doit afficher la minute courante (UTC), et l'avant-dernière commande ne rien afficher. La dernière, relancée une minute plus tard, doit donner le même `LeaderEpoch` : un quorum qui change de leader fait échouer la création du topic du geste 1 (section 8). Ouvrir ensuite http://127.0.0.1:5000/haouz, cliquer Z6-0042 et parcourir F8, F9 et F10. Ouvrir aussi http://127.0.0.1:5000/ndvi?num=Z6-0042 et calculer septembre 2026 (du 1er au 30 septembre) : les deux processus gunicorn chargent SpatiaLite, et cette période reste en cache 24 h.

| Geste | Commande ou action | Résultat attendu | Mesuré le 10 décembre |
|---|---|---|---|
| 1. Arrêt d'un broker pendant la production | `python scripts/demo_panne.py --broker kafka3` | les partitions de kafka3 changent de leader et l'ISR tombe à 2 (`min.insync.replicas` 2) ; la production attend pendant ce changement, puis reprend sans erreur ; à la relecture, aucune perte ni aucun doublon | 180 000 messages acquittés, 0 perte, 0 doublon ; latence maximale 22,5 s ; 2,7 min au total |
| 2. Scénario froid | `docker compose run --rm --no-deps -T jobs python scripts/demo_mesures.py gel` | sur `/haouz`, la parcelle choisie par le script (Z6-0042, ou une autre si Z6-0042 a eu des minutes froides dans les 6 dernières heures) change de couleur et l'alerte « gel » arrive en tête de liste, sans recharger la page | alerte en 4,3 s sur Z6-0042 |
| 3. F6 appelée deux fois | `docker compose run --rm --no-deps -T jobs python scripts/demo_mesures.py cache` | `X-Cache: MISS` (calcul Sentinel-2), puis `X-Cache: HIT` (Valkey), avec `Server-Timing` | MISS 13,5 s, HIT 155 ms |
| 4. Parcelles similaires (F10) | `/haouz`, Z6-0042, bouton « Parcelles similaires » du bloc F10 | 10 parcelles surlignées, avec leur distance | route en 15,2 ms |
| 5. Animation des cartes krigées (F12) | `/haouz`, bouton « Lire » du bandeau F12 | une carte par mois, avec la portée du variogramme | route mensuelle en 25,9 ms |

Le MISS du geste 3 télécharge les tuiles Sentinel-2 de la période : 13,5 s le 10 décembre à 05:44, de 44 à 65 s le 9 décembre, selon la connexion. Pendant ce calcul, commenter la couche de service : clé `ndvi:{num}:{debut}:{fin}`, TTL de 24 h, quota de 15 calculs par minute.

Sans `--parcelle`, le scénario prend Z6-0042, ou à défaut la première parcelle sans minute froide dans les 6 dernières heures : une série déjà signalée ne l'est jamais une seconde fois. Une répétition faite moins de 6 heures avant la séance fait donc passer la démonstration sur une autre parcelle. Dix minutes plus tard, une fois le watermark passé, les dernières fenêtres de 5 min du scénario se recalculent avec les champs `debut_froid`, `fin_froid` et `parcelle` que le geste 2 affiche :

```powershell
docker compose run --rm --no-deps -T jobs python scripts/rattrapage.py --debut <debut_froid> --fin <fin_froid> --parcelles <parcelle> --fenetres
```

Si un service manque :

- **Pas d'Internet.** F6 répond 502 avec un message explicite. Dans `/ndvi`, relancer septembre 2026, mis en cache pendant la chauffe : la réponse vient de Valkey. Le fond de carte Esri manque aussi ; les parcelles, les cartes krigées et les alertes restent affichées.
- **TimescaleDB ou Valkey arrêté.** F8 se replie sur l'extrait local écrit par `serving.py --extraits`, et le champ `source` de la réponse le dit.
- **Docker Desktop ne démarre plus après un arrêt.** Le fermer, renommer ensemble les deux dossiers de sockets, puis le relancer (section 7) : chaque lancement manqué laisse un nouveau socket qu'on ne peut plus supprimer. Le moteur relance seuls les brokers, `flux`, `outbox` et `simulateur`, avant les stores : arrêter `flux` et `simulateur`, puis suivre la même procédure.

## 10. Vérification de F1 à F12 (10 décembre 2026)

| Fonction | Contrôle | Résultat |
|---|---|---|
| F1 à F7 | `python scripts/verifier_province.py` (hôte) | Passage complet le 10/12 à 07:28 UTC. Les 100 parcelles sont dans la province (0 hors du contour FAO GAUL 2025). Les routes `/`, `/api/parcelles`, `/haouz`, `/ndvi` et `/api/series` répondent 200, avec les 100 parcelles ; une période inversée donne 400 et une parcelle inconnue 404. F5, sur une copie de la base : création (201), numéro en double refusé (409), contour invalide refusé (400), un seul événement outbox `parcelle.creee`. Les 11 cartes MODIS de la province, couche de contexte de F12, sont relues : température et incertitude sur la même grille (EPSG:32629, 500 m). |
| Toutes les routes | `python scripts/verifier_application.py` (hôte) | Passage du 10/12 à 08:18 UTC, sur l'image reconstruite : 102 requêtes sur les 29 routes de l'application, dont 47 doivent être refusées (entrée invalide, parcelle absente ou verrouillée). 102 reçoivent le code attendu, 0 renvoie une erreur serveur. Les réponses JSON sont relues en JSON strict, sans NaN ni Infinity. Le script n'écrit rien : F5 ne reçoit que des requêtes qui doivent être refusées. |
| F7 | capture `05_f7_geostatistique.png` | panneau de géostatistique de la page AgriParcelles : LST d'octobre 2026 krigée avec la variante retenue, classes de 1 °C, tableau des 12 variantes |
| F8 | `mesures_pile.py`, capture `01_f8_capteurs.png` | `/api/capteurs/Z6-0042` répond 200 en 85,4 ms (médiane de 20 appels) ; l'alerte de gel arrive par SSE en 4,3 s (M3) |
| F9 | capture `02_f9_series.png` | `/api/series/Z6-0042` répond 200 en 125,4 ms |
| F10 | capture `03_f10_similaires.png` | `/api/similaires/Z6-0042` en 15,2 ms, `/api/suspectes` en 4,8 ms |
| F11 | aucun | non livrée : elle relève de la spécialisation C (Neo4j), que le groupe 8 n'a pas retenue |
| F12 | capture `04_f12_octobre_2026.png` | `/api/krigeage/Z6` en 43,5 ms, `/api/krigeage/Z6/2026-10` en 25,9 ms |

## 11. Livrables

| Livrable (cahier des charges, section 7) | Fichier | Produit par |
|---|---|---|
| 1. Archive du projet | `final_resultat_de_travail.zip`, à côté du dossier du projet | `python scripts/emballer.py` |
| 2. Note de dimensionnement, 3 pages au plus | `Livrables/Note_dimensionnement_Z6.pdf` (2 pages) | `python scripts/livrables.py` |
| 3. Rapport, 25 pages au plus | `Livrables/Rapport_AgriData_Al_Haouz.pdf` (18 pages) | `python scripts/livrables.py` |
| 4. Journal d'installation et de configuration | `JOURNAL.md` | tenu pendant l'installation |
| 5. Scripts des requêtes de démonstration, avec les temps mesurés | `scripts/demo_mesures.py`, `scripts/demo_panne.py`, `infra/demo.sql`, `infra/demo.cql` ; résultats dans `data/gold/demo_mesures.json` et `data/gold/demo_panne.json` (section 8) | |
| 6. AgriParcelles avec F8 à F12, sans régression sur F1 à F7 | `application/` | contrôlé par `scripts/verifier_province.py` et `scripts/verifier_application.py` |
| Support de soutenance, avec les notes de l'orateur | `Livrables/Soutenance_AgriData_Al_Haouz.pptx` (20 diapositives, transitions Morph), importable dans Canva | `python scripts/presentation.py` |
| Schéma du workflow de l'application, des sources aux pages `/` et `/haouz` | `Livrables/figures/workflow_application.svg` et `.png` ; figure 3 du rapport, diapositive 18 du support | `python scripts/schema_workflow.py` |

## 12. Règle IA : les choix à savoir expliquer

Le cahier des charges autorise l'IA générative pour le code. En revanche, toute fonctionnalité ou tout choix de modélisation que le binôme ne sait pas expliquer en soutenance voit sa note divisée par deux. Une clé de partition Cassandra non justifiée compte comme un choix non expliqué. Le tableau reprend chaque choix, sa raison et le fichier où il se lit.

| Choix | Raison | Fichier |
|---|---|---|
| Cassandra : clé de partition `(num_parcelle, jour)`, clustering `ts DESC, capteur` | F8 lit les 24 dernières heures d'une parcelle : deux partitions au plus, puis une tranche contiguë de `ts`, sans `ALLOW FILTERING`. Une partition reste bornée à 5 760 lignes (4 capteurs × 1 440 minutes). Avec `num_parcelle` seul, la partition grossirait sans fin. Avec `jour` seul, les 100 parcelles du jour iraient sur le même nœud. | `infra/cassandra.cql`, `infra/demo.cql` |
| Cassandra : TTL de 90 jours, compaction TWCS d'un jour | Le brut ne sert que trois mois. Avec des fenêtres d'un jour, chaque SSTable expire en entier, sans compaction des pierres tombales. | `infra/cassandra.cql` |
| Cassandra : `NetworkTopologyStrategy`, dc1 : 3 | C'est le facteur du cluster commun. Sur le nœud unique du poste, les écritures passent au niveau par défaut du pilote, `LOCAL_ONE`. Le code ne change pas sur 3 nœuds. | `infra/cassandra.cql` |
| Kafka : 6 partitions, réplication 3, `min.insync.replicas=2`, clé `num_parcelle` | La clé garde l'ordre des mesures de chaque parcelle, et les 6 partitions donnent 6 tâches Spark en parallèle. Le producteur écrit avec `acks=all` et l'idempotence. L'arrêt d'un broker ne doit donc perdre ni doubler aucun message, ce que vérifie `demo_panne.py` (section 8). | `infra/topics.sh`, `scripts/simulateur.py` |
| Rétentions de 14 jours, 30 jours et illimitée | `capteurs.mesures` se rejoue sur deux semaines, `alertes` garde l'historique de F8, et `parcelles.evenements` reste le journal complet des créations de F5. | `infra/topics.sh` |
| Filigrane de 10 minutes, `dropDuplicatesWithinWatermark(id_message)` | Le filigrane absorbe les retards injectés de 2 à 8 minutes. Ceux de 15 à 40 minutes arrivent après la fermeture des fenêtres et en sont écartés. Le dédoublonnage par identifiant supprime les doublons injectés, avec un état borné par le filigrane. | `scripts/flux.py`, `scripts/simulateur.py` |
| Gel : 120 minutes consécutives sous 0 °C, alerte à la transition | On émet une alerte par épisode, et non par minute. L'identifiant `uuid5` de l'alerte et la clé `alerte:vue:{id}` (NX, 7 jours) empêchent un doublon quand Spark rejoue un lot. | `scripts/flux.py` |
| TimescaleDB : blocs de 7 jours pour `capteurs_5min`, compression `segmentby num_parcelle, capteur` | Le bloc courant tient en mémoire. Segmentée par parcelle et capteur, la série d'une parcelle se relit vite après compression, et un bloc entier sort du plan quand la requête ne le couvre pas. | `infra/timescale.sql`, `infra/demo.sql` |
| Agrégats continus `capteurs_1j` et `meteo_1j` | F8 et F9 lisent des moyennes journalières déjà calculées, rafraîchies par une politique. | `infra/timescale.sql` |
| HDFS : partitions `zone / annee / mois` | Un traitement lit un mois d'une zone, et Spark n'ouvre que ce dossier. L'écriture regroupée par mois évite les petits fichiers. | `scripts/lac.py` |
| Valkey : `capteur:last:{num}` sans TTL, `ndvi:{num}:{debut}:{fin}` 24 h, `gee:quota:{minute}` 60 s | La dernière valeur de F8 se lit en une commande. Le calcul F6, coûteux, est servi depuis le cache pendant 24 h, et le quota se compte par minute. | `scripts/flux.py`, `application/app.py`, `application/bigdata.py` |
| Qdrant : 36 composites NDVI, distance euclidienne | Le cosinus ignore l'amplitude du NDVI, qui distingue pourtant un olivier d'une céréale ; la distance euclidienne la conserve. La collection a un point par parcelle et par campagne complète. | `scripts/serving.py` |
| M4 : protocole final de géostatistique d'AgriParcelles (12 variantes), par composite et par mois | Spark distribue les groupes (`applyInPandas`), et chaque groupe suit le module de la géostatistique finale. Octobre 2026 retrouve ses 12 variantes à 10⁻³ près, rang et variante retenue compris. | `scripts/geostat_parcelles.py`, `scripts/verifier_m4.py` |

## 13. Passe finale sur les 100 parcelles d'AgriParcelles (10 décembre 2026)

Les 100 parcelles finales de l'application AgriParcelles remplacent les parcelles initiales : les 15 parcelles relevées sur le terrain, à culture déclarée, et 85 champs numérisés sur le NDVI Sentinel-2 d'octobre 2026, répartis par secteur dans toute la province. La zone Z6 devient la province d'Al Haouz, au contour FAO GAUL 2025 de l'application (6 007 km²), au lieu de la limite ADM2 de geoBoundaries (6 086 km²). La géostatistique de référence est celle d'AgriParcelles finale, à 12 variantes (`config.json`, `data/metadata/modeles.json`). L'ancienne arborescence est rangée dans `archive/parcelles_initiales_20261209/` : rien n'a été supprimé.

La pile repart sur des volumes neufs, nommés `agridata-z6-finales_*` dans `docker-compose.yml` : Kafka, HDFS, TimescaleDB, Valkey, Cassandra et Qdrant sont rechargés de zéro. Les volumes de la première installation (`agridata-z6_*`) restent sur le disque de Docker.

| Heure (UTC) | Étape | Commande | Durée et résultat |
|---|---|---|---|
| 00:49 | Géostatistique de référence | copie depuis l'application AgriParcelles finale | `config.json`, `data/metadata/modeles.json`, `exploration.json`, `repartition.json` et les CSV de `data/processed/` : 12 variantes et variante retenue d'octobre 2026 |
| 01:11 à 04:29 | NDVI des 85 parcelles numérisées | `python scripts/sentinel_public.py … --origine satellite --sortie data/bronze/ndvi_nouvelles` | 95 mois : 15 en lecture COG, puis 80 en lecture api à partir de 03:56, de 17 à 36 s par mois (incident plus bas) |
| 01:14 | ERA5-Land, 30 jours pour le simulateur | `python scripts/era5.py --simulation` | mailles ERA5-Land les plus proches des 100 parcelles |
| 01:28 | ERA5-Land depuis 2019 | `python scripts/era5.py --historique --depuis 2019` | 23 mailles, 201 480 heures-mailles par année pleine |
| 02:12 | Référentiel | `python scripts/ref_parcelles.py` | 100 parcelles `Z6-0001` à `Z6-0100`, toutes dans la province ; part de chaque parcelle dans chaque pixel MODIS de 1 km |
| 02:31 | Bronze LST | `python scripts/bronze_lst.py` | 362 composites MODIS et 244 composites VIIRS sur la province élargie de 2 km |
| 02:33 | Rejeu de 30 jours de capteurs | `... jobs python scripts/simulateur.py rejeu` | 17 293 964 messages en 175,8 s, soit 98 373 messages/s ; défauts injectés listés dans `data/gold/defauts_injectes.json` |
| 02:41 | Bronze vers HDFS | `docker compose exec -T namenode bash /imports/hdfs.sh` | LST, VIIRS et ERA5 sous `/agri/bronze` à 02:46 |
| 02:54 | Lac : LST et M4 | `... jobs python scripts/lac.py --lst --geostat` | LST : 268,8 s, 4 875 786 lignes silver ; M4 : 5 448 modèles en 896,6 s |
| 03:17 | Cartes MODIS de la province | `python scripts/province.py` | 11 cartes mensuelles de 2026 (couche de contexte de F12) |
| 03:18 | Cartes krigées F12 | `... jobs python scripts/cartes_zone.py` | 93 cartes mensuelles, variante retenue chaque mois |
| 03:23 | Qualité | `... jobs python scripts/qualite.py` | 17 293 964 messages en 571,3 s, 0 rejet de schéma |
| 03:34 | Flux, Cassandra, simulateur, Qdrant | `docker compose --profile socle --profile flux --profile vecteurs up -d` | flux démarré à 03:41, après l'incident de `cassandra-init` (plus bas) |
| 03:41 | Rattrapage du flux | service `flux` | 30 jours de rejeu et 5 jours d'historique du simulateur ; à jour à 04:51, après trois redémarrages du conteneur |
| 04:51 | M1, M3, M5 | `... demo_mesures.py debit`, `rejeu`, `cassandra`, `gel`, puis `python scripts/demo_panne.py` | Cassandra : 24 h de Z6-0042 (5 760 lignes) en 44,4 ms (médiane) ; alerte de gel sur Z6-0042 en 4,3 s ; débit et panne remesurés plus tard, pile au calme |
| 05:15 | NDVI : fusion et HDFS | fusion des CSV mensuels, puis `hdfs dfs -put` | 21 366 344 lignes pixel-date : les 15 parcelles initiales reprises du bronze précédent et les 85 parcelles numérisées |
| 05:21 | Lac : NDVI | `... jobs python scripts/lac.py --ndvi --benchmark` | 699,6 s ; 17 271 077 pixels valides, 579 dates, 55 643 jours-parcelles ; benchmark rejoué seul à 07:05 (incident plus bas) |
| 05:31 | Vérification M4 | `... jobs python scripts/verifier_m4.py` | les 12 variantes d'octobre 2026 retrouvées à 10⁻³ près, rang et variante retenue compris (krigeage ordinaire, modèle gaussien, portée 26,08 km) |
| 05:39 | Profils NDVI vers Qdrant | `... jobs python scripts/serving.py --phenologie` | 698 profils complets sur 900 parcelles-campagnes |
| 05:44 | M8, caches | `... jobs python scripts/demo_mesures.py cache` | F6 : MISS 13,5 s, puis HIT 155 ms ; GEOSEARCH de 2 km : 0,19 ms ; 10 profils voisins dans Qdrant : 48 ms |
| 07:05 | Benchmark CSV contre Parquet | `... jobs python scripts/lac.py --benchmark` | LST d'octobre 2026 : le Parquet silver répond 40,4 fois plus vite que le CSV bronze (médianes) |
| 07:10 | Variogramme NDVI au pixel | `... jobs python scripts/ndvi_variogramme.py 2026-10-12 --max-m 25000 --pas-m 250` | 38 418 pixels, 488 860 416 paires, 74,6 s de calcul |
| 07:14 | Valkey et TimescaleDB | `... jobs python scripts/serving.py --stores` | 315,7 s : 100 parcelles PostGIS, 84 224 lignes parcelle-date, 5 448 variogrammes, 1 598 040 heures-mailles ERA5 |
| 07:19 | Vignettes Sentinel-2 du support | `python scripts/vignettes_parcelles.py --mois 2026-04` | une vignette de 3,6 km des 15 parcelles de terrain, huit de 1,2 km aux octiles d'altitude des parcelles numérisées |
| 07:25 | M5, TimescaleDB | `... jobs python scripts/demo_mesures.py timescale` | plan de F8 sur 24 h : 5 blocs sur 6 jamais exécutés, 3,3 ms d'exécution |
| 07:26 | Volumes | `... jobs python scripts/demo_mesures.py volumes` | 48 231 019 enregistrements ingérés, seuil de 30 M atteint |
| 07:27 | Pile | `python scripts/mesures_pile.py` | routes en médiane sur 20 appels : F8 85,4 ms, F9 125,4 ms, F10 15,2 ms, F12 25,9 ms |
| 07:28 | Non-régression de F1 à F7 | `python scripts/verifier_province.py` | passage complet (section 10) |
| 07:35 | Recette HTTP | `python scripts/verifier_application.py` | 102 contrôles conformes sur 102, 29 routes (section 10) |
| 07:43 | M1, débit et rejeu, pile au calme | `... demo_mesures.py debit`, puis `rejeu` | 576 056 messages produits à 42 309 messages/s, relus à 129 750 messages/s : 0 perte, 0 doublon, 0 inversion d'ordre ; 1 000 000 messages relus depuis un offset passé à 172 878 messages/s |
| 07:57 | M1, arrêt d'un broker, pile au calme | `python scripts/demo_panne.py` | kafka3 arrêté proprement en 49 s (code 143) ; 180 000 messages acquittés, 0 perte, 0 doublon, 0 inversion ; latence maximale 22,5 s pendant le changement de leaders, médiane 19,4 ms ; 74 journaux rechargés en 16,8 s au redémarrage |
| 08:08 | Image d'exécution reconstruite | `docker compose --profile socle build web`, puis `docker compose --profile socle up -d --no-deps web` | 94 s de construction, sans le dossier `archive/` ; les corrections de l'application entrent dans l'image |
| 08:14 | Continuité du flux | `... jobs python scripts/rattrapage.py --debut 2026-12-05T00:00 --fin 2026-12-10T07:55 --essai --historique-direct 7416` | 3 069 637 mesures dans Cassandra sur les 3 070 400 de la grille ; les 763 absentes sont toutes des pannes simulées |
| 08:18 | Recette HTTP sur l'image reconstruite | `python scripts/verifier_application.py` | 102 contrôles conformes sur 102, aucune erreur serveur ; `/`, `/haouz` et `/ndvi` sans erreur dans la console du navigateur |

Les points de suspension remplacent `docker compose run --rm --no-deps -T`.

Incidents et corrections :

- **`cassandra-init` en échec** (03:35). La création de la table a dépassé le délai de 10 s de cqlsh, pendant que Cassandra démarrait sous la charge de la pile, et le flux ne pouvait pas partir. Correction dans `docker-compose.yml` : cqlsh attend jusqu'à 120 s par requête (`--request-timeout=120`). Relancé, le service a créé la table et le flux est parti à 03:41.
- **NDVI des 85 parcelles sur la ligne du poste.** La lecture COG, celle des 15 parcelles initiales, télécharge les tuiles internes de 512 pixels (environ 450 Ko par bande) qui recoupent les parcelles. Avec 85 parcelles dans toute la province, 61 mois sur 76 ont échoué après les reprises (`ConnectionError`). `sentinel_public.py` a reçu une lecture `api` : le service de données du Planetary Computer découpe côté serveur la fenêtre de chaque parcelle et ne renvoie que ses pixels, environ 4 Ko par parcelle et par scène. Les valeurs sont identiques au bit près (B04, B08 et SCL contrôlées sur Z6-0019, scène du 29 septembre 2025). Les 80 mois restants sont passés en 17 à 36 s chacun. Les CSV des 85 parcelles, une fois fusionnés au bronze, sont rangés dans `archive/ndvi_telechargement_20261210/`.
- **Moteur Docker injoignable.** Deux fois pendant le rattrapage du flux, puis à 05:26:37 : le client Docker a perdu la connexion au conteneur de `lac.py` (`error waiting for container: unexpected EOF`), et la commande suivante a reçu `502 Bad Gateway` du moteur. Le conteneur, lui, a continué : silver NDVI écrit à 05:27, gold à 05:32. La chaîne était déjà passée à l'étape suivante : le variogramme NDVI au pixel a échoué, et le benchmark a été rejoué seul à 07:05.
- **Variogrammes hors de la plage d'un `real`** (05:39). `serving.py --stores` s'est arrêté sur `NumericValueOutOfRange` : sur un composite, une variante mal posée donne un critère de l'ordre de 10¹⁵², hors de la plage d'un `real` (3,4 × 10³⁸). Les colonnes numériques de la table `variogrammes` passent en double précision (`infra/timescale.sql`) ; le chargement de 07:14 a réussi.
- **Débit M1 mesuré sous charge** (04:51). À la sortie du rattrapage, la VM traitait encore les derniers lots du flux et le téléchargement NDVI tournait sur le poste : 7 705 messages/s. Remesuré à 07:43, flux à jour et aucun job par lots : 42 309 messages/s, avec le même producteur (acks=all, idempotence). La relecture passe de 167 181 à 172 878 messages/s.
- **Panne de broker mesurée pendant les coupures du moteur** (lancée à 05:08). L'arrêt de kafka3 a duré 140 s et s'est terminé par un SIGKILL (code 137) ; au redémarrage, 74 journaux ont été relus en 81,5 s. La production n'a rien perdu (180 000 messages acquittés, 0 perte, 0 doublon), mais la latence maximale a atteint 33,6 s. Remesurée à 07:57, pile au calme : arrêt propre en 49 s, latence maximale 22,5 s. La mesure de 05:08 est gardée dans `archive/data_gold/demo_panne_20261210_0508.json`.
- **Contrôle de continuité.** `rattrapage.py --essai` régénère la plage avec la graine du simulateur et compte les mesures absentes de Cassandra. Sur la plage du 5 décembre à 00:00 au 10 décembre à 07:55, il en annonçait 720 à republier. Or le simulateur en direct tire ses pannes sur la fenêtre de son historique (7 416 minutes jusqu'à 03:35, d'après son journal), et non sur celle du contrôle (7 676 minutes) : mêmes durées, autres dates. Les 720 mesures sont exactement les pannes du simulateur que la fenêtre du contrôle ne prévoit pas. L'option `--historique-direct` les compte désormais comme des silences voulus, et le bilan est écrit dans `data/gold/rattrapage_essai.json`.
- **F8 lent juste après le rattrapage.** Les premiers appels de `/api/capteurs` ont pris 3,8 s, puis 12,9 s pour Z6-0087. EXPLAIN ANALYZE donnait 0,2 ms pour la dernière mesure et 276 ms à froid pour toute la requête ; les autres parcelles froides répondaient en 40 à 440 ms. C'était la charge passagère de la VM : la médiane mesurée à 07:27 est de 85,4 ms. Pas de correction du code.
- **Application.** À 1 440 px, l'en-tête de la page AgriParcelles débordait (1 665 px de contenu) : la saisie de coordonnées de F4 passe dans la barre d'état, à droite, comme dans un SIG. Le contrôle des couches est replié sous 1 280 px, comme dans l'observatoire, car il couvrait la carte sur un téléphone. Dans l'observatoire, 30 des 93 cartes mensuelles ont un modèle linéaire retenu, sans portée : la courbe des portées les tirait à 0 km (`null / 1000` vaut 0 en JavaScript). Elle laisse maintenant un vide à ces mois, et le tableau des 12 variantes affiche « — ».
- **Image d'exécution.** Le dossier `archive/` (246 Mo) entrait dans l'image par `COPY . .` sans servir : il est exclu dans `.dockerignore`.
