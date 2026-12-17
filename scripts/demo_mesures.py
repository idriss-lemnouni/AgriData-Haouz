"""Démonstrations chronométrées : M1 (Kafka), M3 (alerte de gel), M5 (Cassandra, TimescaleDB), M8 (caches).

Dans le conteneur d'exécution, pile démarrée (profils socle, flux, vecteurs) :
  docker compose run --rm jobs python scripts/demo_mesures.py <démonstration> [options]

  debit      M1 : une journée simulée de la zone (100 parcelles x 4 capteurs x 1 440 min, défauts du
             simulateur compris) produite puis relue sur un topic temporaire (6 partitions, réplication 3,
             min.insync.replicas 2) ; contrôle : ni perte ni doublon, ordre conservé par clé num_parcelle.
  rejeu      M1 : relecture de capteurs.mesures par un consommateur neuf, depuis le début du topic ou
             depuis --depuis (offsets_for_times) ; bornes d'offsets par partition et période relue.
  gel        M3 : scénario froid de 130 min (simulateur.scenario_gel) sur une parcelle sans minute froide
             en cours ; délai entre la fin de l'envoi et l'arrivée de l'alerte, sur le canal Valkey et
             dans le flux SSE que reçoit la page /haouz.
  cassandra  M5 (a) : 24 h d'une parcelle lues sur deux partitions (num_parcelle, jour), sans
             ALLOW FILTERING ; première lecture puis médiane, TTL restant, trace de la requête.
  timescale  M5 : requêtes balisées « -- @nom » de infra/demo.sql, exécutées et chronométrées
             (plan de F8, corrélation NDVI / degrés-jours, compression, portées M4).
  cache      M8 : F6 en MISS puis en HIT (en-têtes X-Cache et Server-Timing), GEOSEARCH Valkey,
             10 plus proches profils Qdrant (F10), mémoire et clés Valkey par préfixe.
  volumes    enregistrements par store (offsets Kafka, HDFS, TimescaleDB, Cassandra partition par
             partition, Qdrant, Valkey) et contrôle du seuil de 30 M enregistrements ingérés.
  tout       les démonstrations ci-dessus (gel en dernier, seulement si le flux tourne).
Briques de scripts/demo_panne.py (arrêt d'un broker, piloté depuis l'hôte) : creer, produire, verifier.

Chaque résultat est ajouté, horodaté, à data/gold/demo_mesures.json (une clé par démonstration).
"""
import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import os
import queue
import re
import statistics
import threading
import time
import uuid

from acquerir import ROOT

SORTIE = ROOT / "data/gold/demo_mesures.json"
KAFKA = os.environ.get("KAFKA_BOOTSTRAP", "kafka1:9092,kafka2:9092,kafka3:9092")
WEB = os.environ.get("WEB_URL", "http://web:5000")
QDRANT = os.environ.get("QDRANT_URL", "http://qdrant:6333")
PARCELLE = "Z6-0042"
# Segment variable d'une clé Valkey : parcelle, UUID, nombre ou date.
VARIABLE = re.compile(r"Z\d+-\d{4}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}|[\d.-]+")


class Echec(Exception):
    """Démonstration en échec dont le constat est déjà enregistré."""


# ---------- utilitaires ----------

def instant():
    return datetime.now(timezone.utc)


def serialiser(objet):
    return float(objet) if isinstance(objet, Decimal) else str(objet)


def enregistrer(cle, resultat):
    """Ajoute le résultat d'une démonstration à data/gold/demo_mesures.json et l'affiche.
    Un échec garde le dernier résultat réussi sous « precedent »."""
    data = json.loads(SORTIE.read_text(encoding="utf-8")) if SORTIE.exists() else {}
    resultat = {"mesure_le": instant().isoformat(timespec="seconds"), **resultat}
    ancien = data.get(cle)
    if "erreur" in resultat and ancien:
        precedent = ancien.get("precedent") if "erreur" in ancien else ancien
        if precedent:
            resultat["precedent"] = precedent
    data[cle] = resultat
    SORTIE.parent.mkdir(parents=True, exist_ok=True)
    SORTIE.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=serialiser), encoding="utf-8")
    print(json.dumps({cle: resultat}, ensure_ascii=False, indent=1, default=serialiser), flush=True)
    return resultat


def centile(valeurs, q):
    valeurs = sorted(valeurs)
    return valeurs[min(len(valeurs) - 1, round(q * (len(valeurs) - 1)))] if valeurs else None


def ms(secondes):
    return None if secondes is None else round(secondes * 1000, 2)


def chrono(fonction, repetitions):
    """repetitions appels de fonction : (dernier résultat, médiane en ms, 95e centile en ms)."""
    durees, resultat = [], None
    for _ in range(repetitions):
        debut = time.perf_counter()
        resultat = fonction()
        durees.append(time.perf_counter() - debut)
    return resultat, ms(statistics.median(durees)), ms(centile(durees, .95))


def prefixe(cle):
    """capteur:last:Z6-0042 -> capteur:last ; ndvi:Z6-0042:2026-10-01:2026-10-31 -> ndvi."""
    morceaux = []
    for morceau in cle.split(":"):
        if VARIABLE.fullmatch(morceau):
            break
        morceaux.append(morceau)
    return ":".join(morceaux) or cle


# ---------- Kafka ----------

def kafka_admin():
    from confluent_kafka.admin import AdminClient
    return AdminClient({"bootstrap.servers": KAFKA})


def creer_topic(nom):
    """Topic temporaire aux réglages des topics du projet (infra/topics.sh)."""
    from confluent_kafka.admin import NewTopic
    # Le client doit vivre jusqu'à la réponse : détruit au retour de create_topics, il annule la requête
    # en cours (KafkaError _DESTROY, « Broker handle destroyed for termination »).
    admin = kafka_admin()
    admin.create_topics([NewTopic(nom, num_partitions=6, replication_factor=3,
                                  config={"min.insync.replicas": "2"})])[nom].result(60)


def supprimer_topic(nom):
    admin = kafka_admin()
    admin.delete_topics([nom])[nom].result(60)


def producteur():
    from confluent_kafka import Producer
    from simulateur import PRODUCTEUR
    return Producer({"bootstrap.servers": KAFKA, **PRODUCTEUR})


def consommateur():
    """Partitions assignées explicitement : ni rééquilibrage de groupe ni offsets engagés."""
    from confluent_kafka import Consumer
    return Consumer({"bootstrap.servers": KAFKA, "group.id": f"z6-demo-{uuid.uuid4().hex[:8]}",
                     "enable.auto.commit": False, "auto.offset.reset": "earliest"})


def envoyer(prod, topic, cle, valeur, seq, rappel):
    while True:
        try:
            prod.produce(topic, key=cle, value=valeur, headers={"seq": str(seq)}, on_delivery=rappel)
            return
        except BufferError:                     # file locale pleine : servir les accusés de réception
            prod.poll(.05)


def relire(topic, produits, exclus=(), delai=180):
    """Relit tout le topic et contrôle l'en-tête seq posé à l'envoi : messages acquittés manquants,
    doublons, inversions d'ordre pour une même clé. exclus : envois en échec, présents ou non."""
    from confluent_kafka import TopicPartition
    consumer = consommateur()
    partitions = sorted(consumer.list_topics(topic, timeout=10).topics[topic].partitions)
    bornes = {p: consumer.get_watermark_offsets(TopicPartition(topic, p), timeout=10) for p in partitions}
    consumer.assign([TopicPartition(topic, p, bornes[p][0]) for p in partitions])
    restant = {p: haut for p, (bas, haut) in bornes.items() if haut > bas}
    vus = bytearray(produits)
    par_partition, dernier = Counter(), {}
    lus = doublons = inversions = sans_seq = 0
    premier = fin = None
    limite = time.monotonic() + delai
    while restant and time.monotonic() < limite:
        for message in consumer.consume(10000, 1.0):
            if message.error():
                continue
            fin = time.perf_counter()
            premier = premier or fin
            lus += 1
            partition = message.partition()
            par_partition[partition] += 1
            if message.offset() + 1 >= restant.get(partition, 0):
                restant.pop(partition, None)
            entetes = dict(message.headers() or ())
            seq = int(entetes["seq"]) if "seq" in entetes else -1
            if not 0 <= seq < produits:
                sans_seq += 1
                continue
            doublons += vus[seq]
            vus[seq] = 1
            cle = message.key()
            if seq < dernier.get(cle, -1):
                inversions += 1
            else:
                dernier[cle] = seq
    consumer.close()
    exclus = set(exclus)
    manquants = [s for s in range(produits) if not vus[s] and s not in exclus]
    duree = fin - premier if premier else 0
    return dict(messages_dans_topic=sum(haut - bas for bas, haut in bornes.values()), relus=lus,
                relecture_complete=not restant, manquants=len(manquants), premiers_manquants=manquants[:20],
                doublons=doublons, inversions_ordre_par_cle=inversions, sans_seq=sans_seq,
                par_partition={str(p): par_partition[p] for p in partitions},
                consommation_s=round(duree, 2), consommation_msg_s=round(lus / duree) if duree > 0 else None)


def debit(args):
    """M1 : débit de production (acks=all) et de consommation, sans perte ni doublon."""
    import simulateur
    era, parcelles = simulateur.inputs()
    debut = time.perf_counter()
    messages = list(simulateur.stream(era, parcelles, int(args.heures * 60), era["start"], seed=args.graine))
    generation = time.perf_counter() - debut
    octets = sum(len(valeur) for _, valeur in messages)
    topic = f"Z6.demo.debit.{uuid.uuid4().hex[:8]}"
    creer_topic(topic)
    try:
        prod, erreurs = producteur(), []

        def accuse(erreur, _):
            if erreur:
                erreurs.append(str(erreur))

        debut = time.perf_counter()
        for seq, (cle, valeur) in enumerate(messages):
            envoyer(prod, topic, cle, valeur, seq, accuse)
            if seq % 10000 == 0:
                prod.poll(0)
        non_confirmes = prod.flush(120)
        duree = time.perf_counter() - debut
        controle = relire(topic, len(messages))
    finally:
        supprimer_topic(topic)
    n = len(messages)
    return enregistrer("m1_debit", dict(
        topic=topic, configuration="6 partitions, réplication 3, min.insync.replicas 2 ; supprimé après la mesure",
        producteur="acks=all, idempotence, lz4, linger.ms 20, batch.size 256 Kio (simulateur.PRODUCTEUR)",
        messages=n, heures_simulees=args.heures, parcelles=len(parcelles), octets_json=octets,
        remarque="les défauts injectés (doublons, retards, valeurs hors plage) sont des messages ordinaires pour Kafka",
        generation_s=round(generation, 1), production_s=round(duree, 2), production_msg_s=round(n / duree),
        production_mo_s=round(octets / duree / 1e6, 2), erreurs_envoi=len(erreurs), premieres_erreurs=erreurs[:5],
        non_confirmes=non_confirmes, **controle))


def creer(args):
    creer_topic(args.topic)
    print(f"Topic {args.topic} créé : 6 partitions, réplication 3, min.insync.replicas 2", flush=True)


def produire(args):
    """Production cadencée (--cadence messages/s pendant --duree s) et latence d'acquittement par seconde.
    Le fichier --sortie est écrit dès le démarrage (état « en cours »), puis complété à la fin."""
    sortie = ROOT / args.sortie
    prod = producteur()
    nums = [f"Z6-{i:04d}" for i in range(1, 101)]
    secondes, echecs = {}, []
    debut_epoch, debut = time.time(), time.perf_counter()
    sortie.write_text(json.dumps(dict(etat="en cours", topic=args.topic, debut_epoch=debut_epoch)), encoding="utf-8")

    def accuse(seq, case, envoi):
        def rappel(erreur, _):
            if erreur:
                case["erreurs"].append(str(erreur))
                echecs.append(seq)
            else:
                case["latences"].append(time.perf_counter() - envoi)
        return rappel

    total = int(args.cadence * args.duree)
    for seq in range(total):
        cible = debut + seq / args.cadence
        while (attente := cible - time.perf_counter()) > 0:
            prod.poll(min(attente, .01))
        case = secondes.setdefault(int(time.perf_counter() - debut), dict(envoyes=0, latences=[], erreurs=[]))
        case["envoyes"] += 1
        num = nums[seq % len(nums)]
        valeur = json.dumps(dict(seq=seq, num_parcelle=num, envoye=round(time.time(), 3)))
        envoyer(prod, args.topic, num, valeur, seq, accuse(seq, case, time.perf_counter()))
        prod.poll(0)
    non_confirmes = prod.flush(180)
    duree = time.perf_counter() - debut
    latences = [l for case in secondes.values() for l in case["latences"]]
    resultat = dict(
        etat="terminé", topic=args.topic, debut_epoch=debut_epoch, cadence=args.cadence, duree_s=round(duree, 1),
        produits=total, acquittes=len(latences), echecs=len(echecs), seq_en_echec=sorted(echecs),
        non_confirmes=non_confirmes,
        latence_ms=dict(p50=ms(centile(latences, .5)), p99=ms(centile(latences, .99)), max=ms(max(latences, default=None))),
        secondes=[dict(t=t, envoyes=c["envoyes"], acquittes=len(c["latences"]), erreurs=len(c["erreurs"]),
                       premiere_erreur=c["erreurs"][0] if c["erreurs"] else None,
                       p50_ms=ms(centile(c["latences"], .5)), max_ms=ms(max(c["latences"], default=None)))
                  for t, c in sorted(secondes.items())])
    sortie.write_text(json.dumps(resultat, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{total} messages produits en {duree:.1f} s : {len(latences)} acquittés, {len(echecs)} en échec ; "
          f"latence p50 {resultat['latence_ms']['p50']} ms, max {resultat['latence_ms']['max']} ms", flush=True)


def verifier(args):
    production = json.loads((ROOT / args.production).read_text(encoding="utf-8"))
    try:
        controle = relire(args.topic, production["produits"], production.get("seq_en_echec", ()))
    finally:
        if args.supprimer:
            supprimer_topic(args.topic)
    return enregistrer("m1_panne_verification", dict(
        topic=args.topic, produits=production["produits"], acquittes=production["acquittes"],
        echecs_envoi=production["echecs"], topic_supprime=args.supprimer, **controle))


def rejeu(args):
    """M1 : un consommateur neuf relit capteurs.mesures depuis le début ou depuis un instant."""
    from confluent_kafka import KafkaException, TopicPartition
    from confluent_kafka.admin import ConfigResource
    topic = "capteurs.mesures"
    consumer = consommateur()
    partitions = sorted(consumer.list_topics(topic, timeout=10).topics[topic].partitions)
    bornes = {p: consumer.get_watermark_offsets(TopicPartition(topic, p), timeout=10) for p in partitions}
    if args.depuis:
        depuis = datetime.fromisoformat(args.depuis.replace("Z", "+00:00"))
        depuis = depuis if depuis.tzinfo else depuis.replace(tzinfo=timezone.utc)
        demandes = [TopicPartition(topic, p, int(depuis.timestamp() * 1000)) for p in partitions]
        # offset -1 : aucun message postérieur dans cette partition, reprise à la fin
        departs = {t.partition: t.offset if t.offset >= 0 else bornes[t.partition][1]
                   for t in consumer.offsets_for_times(demandes, timeout=10)}
    else:
        departs = {p: bornes[p][0] for p in partitions}
    a_lire = min(args.messages, sum(bornes[p][1] - departs[p] for p in partitions))
    consumer.assign([TopicPartition(topic, p, departs[p]) for p in partitions])
    lus = invalides = 0
    premier = fin = ts_min = ts_max = None
    parcelles, capteurs = set(), Counter()
    limite = time.monotonic() + args.delai
    while lus < a_lire and time.monotonic() < limite:
        for message in consumer.consume(10000, 1.0):
            if message.error():
                continue
            fin = time.perf_counter()
            premier = premier or fin
            lus += 1
            try:
                evenement = json.loads(message.value())
                ts = evenement["ts"]
            except (ValueError, KeyError, TypeError):
                invalides += 1
                continue
            if isinstance(ts, str):
                ts_min = ts if ts_min is None or ts < ts_min else ts_min
                ts_max = ts if ts_max is None or ts > ts_max else ts_max
            parcelles.add(evenement.get("num_parcelle"))
            capteurs[evenement.get("capteur")] += 1
            if lus >= a_lire:
                break
    consumer.close()
    try:
        ressource = ConfigResource("topic", topic)
        admin = kafka_admin()                       # gardé en vie jusqu'à la réponse (voir creer_topic)
        retention = admin.describe_configs([ressource])[ressource].result(10)["retention.ms"].value
        retention_jours = round(int(retention) / 86_400_000, 1)
    except (KafkaException, KeyError, ValueError) as erreur:
        retention_jours = f"non lue ({erreur})"
    duree = fin - premier if premier else 0
    return enregistrer("m1_rejeu", dict(
        topic=topic, retention_jours=retention_jours, depuis=args.depuis or "début du topic",
        offsets={str(p): dict(debut=bornes[p][0], fin=bornes[p][1], reprise=departs[p]) for p in partitions},
        messages_conserves=sum(haut - bas for bas, haut in bornes.values()), a_relire=a_lire, relus=lus,
        json_invalides=invalides, periode_relue=[ts_min, ts_max], parcelles=len(parcelles - {None}),
        par_capteur=dict(capteurs), relecture_s=round(duree, 2),
        relecture_msg_s=round(lus / duree) if duree > 0 else None))


# ---------- M3 : alerte de gel ----------

def gel(args):
    """M3 : scénario froid de --minutes minutes et délai d'arrivée de l'alerte de gel."""
    import redis
    import requests
    import simulateur
    cache = redis.Redis.from_url(os.environ["VALKEY_URL"], decode_responses=True)
    retard = time.time() - float(cache.get("flux:horloge") or 0)
    if retard > 300 and not args.forcer:
        message = (f"horloge du flux en retard de {retard:.0f} s : démarrer les services flux et simulateur "
                   "(docker compose --profile flux up -d) ou passer --forcer")
        enregistrer("m3_gel", dict(erreur=message))
        raise Echec(message)
    era, parcelles = simulateur.inputs()
    nums = [p[0] for p in parcelles]
    if args.parcelle:
        if args.parcelle not in nums:
            raise SystemExit(f"Parcelle inconnue : {args.parcelle}")
        num = args.parcelle
    else:
        # Sans minute froide en cours, le scénario ouvre une nouvelle série froide, donc un nouvel
        # identifiant d'alerte : une série déjà signalée ne l'est jamais une seconde fois.
        candidates = [PARCELLE] + [n for n in nums if n != PARCELLE]
        froid = {}
        for n in candidates:
            fin = cache.zrange(f"gel:minutes:{n}", -1, -1, withscores=True)
            froid[n] = fin[0][1] if fin else -1
        num = min(candidates, key=lambda n: (froid[n] >= 0, froid[n]))

    recus, arret, sse_pret, etat_sse = queue.Queue(), threading.Event(), threading.Event(), {}
    abonnement = redis.Redis.from_url(os.environ["VALKEY_URL"], decode_responses=True).pubsub(
        ignore_subscribe_messages=True)
    abonnement.subscribe("alertes")

    def ecouter_valkey():
        while not arret.is_set():
            message = abonnement.get_message(timeout=.5)
            if message:
                recus.put(("valkey", time.time(), message["data"]))

    def ecouter_sse():
        """Même flux que la page /haouz : /api/alertes/stream relaie le canal Valkey alertes."""
        try:
            with requests.get(f"{WEB}/api/alertes/stream", stream=True, timeout=(5, 30)) as reponse:
                reponse.raise_for_status()
                sse_pret.set()
                tampon = b""
                for morceau in reponse.iter_content(chunk_size=None):
                    tampon += morceau
                    *lignes, tampon = tampon.split(b"\n")
                    for ligne in lignes:
                        if ligne.startswith(b"data: "):
                            recus.put(("sse", time.time(), ligne[6:].decode("utf-8")))
                    if arret.is_set():
                        return
        except requests.RequestException as erreur:
            etat_sse["erreur"] = f"{type(erreur).__name__}: {erreur}"
            sse_pret.set()

    fil_valkey = threading.Thread(target=ecouter_valkey, daemon=True)
    fil_valkey.start()
    threading.Thread(target=ecouter_sse, daemon=True).start()
    sse_pret.wait(10)

    sink = simulateur.Sink()
    debut_envoi = time.time()
    fin_froid = simulateur.scenario_gel(sink, era, parcelles, num, args.minutes, args.graine)
    sink.close()
    fin_envoi = time.time()
    debut_froid = (fin_froid - timedelta(minutes=args.minutes - 1)).strftime("%Y-%m-%dT%H:%M:%SZ")

    arrivees, alerte = {}, None
    while time.time() < fin_envoi + args.delai:
        attendus = {"valkey"} | ({"sse"} if sse_pret.is_set() and "erreur" not in etat_sse else set())
        if attendus <= arrivees.keys() or (arrivees and time.time() > min(arrivees.values()) + 5):
            break
        try:
            canal, arrivee, brut = recus.get(timeout=.25)
            evenement = json.loads(brut)
        except (queue.Empty, ValueError):
            continue
        if (evenement.get("type") == "gel" and evenement.get("num_parcelle") == num
                and str(evenement.get("ts", "")) >= debut_froid):
            arrivees.setdefault(canal, arrivee)
            alerte = alerte or evenement
    arret.set()
    fil_valkey.join(2)
    abonnement.close()

    commun = dict(parcelle=num, minutes_froides=args.minutes, messages=sink.count, debut_froid=debut_froid,
                  fin_froid=fin_froid.strftime("%Y-%m-%dT%H:%M:%SZ"), envoi_s=round(fin_envoi - debut_envoi, 2),
                  retard_horloge_flux_s=round(retard, 1), sse=etat_sse.get("erreur", "connecté"))
    if alerte is None:
        message = f"aucune alerte de gel pour {num} en {args.delai:.0f} s"
        enregistrer("m3_gel", dict(erreur=message, minutes_froides_valkey=cache.zcard(f"gel:minutes:{num}"), **commun))
        raise Echec(message)
    detecte = datetime.fromisoformat(alerte["detecte_le"].replace("Z", "+00:00")).timestamp()
    visible = arrivees.get("sse", arrivees["valkey"]) - fin_envoi
    # Le froid arrive après le watermark de 10 min, avec les id_message des mesures déjà reçues : les fenêtres
    # de 5 min du flux l'écartent (retard ou doublon). Une fois le délai mesuré, les fenêtres déjà émises
    # (15 min de marge) sont recalculées depuis Cassandra, comme par scripts/rattrapage.py : la courbe F8
    # de la parcelle montre alors le froid qui a déclenché l'alerte.
    import rattrapage
    froid = fin_froid - timedelta(minutes=args.minutes - 1)
    emises = fin_froid - timedelta(minutes=15)
    w0 = froid.replace(minute=froid.minute - froid.minute % 5)
    w1 = emises.replace(minute=emises.minute - emises.minute % 5)
    recalculees = 0
    if w1 > w0:
        cluster, session = rattrapage.cassandra()
        try:
            recalculees = rattrapage.timescale(rattrapage.fenetres(session, [num], w0, w1))
        finally:
            cluster.shutdown()
    return enregistrer("m3_gel", dict(
        commun, fenetres_recalculees=recalculees, detection_apres_envoi_s=round(detecte - fin_envoi, 2),
        valkey_apres_envoi_s=round(arrivees["valkey"] - fin_envoi, 2) if "valkey" in arrivees else None,
        sse_apres_envoi_s=round(arrivees["sse"] - fin_envoi, 2) if "sse" in arrivees else None,
        objectif_moins_de_10_s=visible < 10, alerte=alerte))


# ---------- M5 ----------

def demo_cassandra(args):
    """M5 (a) : 24 h d'une parcelle sur deux partitions (num_parcelle, jour), sans ALLOW FILTERING."""
    import redis
    from cassandra import InvalidRequest
    from cassandra.cluster import Cluster
    from cassandra.policies import DCAwareRoundRobinPolicy
    num = args.parcelle or PARCELLE
    epoch = redis.Redis.from_url(os.environ["VALKEY_URL"], decode_responses=True).hget(f"capteur:last:{num}", "epoch")
    fin = datetime.fromtimestamp(float(epoch), timezone.utc) if epoch else instant()
    debut = fin - timedelta(hours=24)
    jours = sorted({debut.date(), fin.date()})
    cluster = Cluster([os.environ.get("CASSANDRA_HOST", "cassandra")], protocol_version=5,
                      load_balancing_policy=DCAwareRoundRobinPolicy(local_dc="dc1"))
    try:
        session = cluster.connect("agri")
        requete = session.prepare("SELECT ts, capteur, valeur, qualite FROM mesures_parcelle_jour "
                                  "WHERE num_parcelle = ? AND jour = ? AND ts > ?")

        def lire():
            return [ligne for jour in jours for ligne in session.execute(requete, (num, jour, debut))]

        depart = time.perf_counter()
        lignes = lire()
        premiere = time.perf_counter() - depart
        _, mediane, p95 = chrono(lire, args.repetitions)
        reste = session.execute("SELECT ts, TTL(valeur) AS reste FROM mesures_parcelle_jour "
                                "WHERE num_parcelle = %s AND jour = %s LIMIT 1", (num, fin.date())).one()
        trace = session.execute(requete, (num, fin.date(), debut), trace=True).get_query_trace()
        try:
            session.execute("SELECT * FROM mesures_parcelle_jour WHERE capteur = 't_air' AND ts > '2026-12-07'")
            refus = "requête acceptée (inattendu)"
        except InvalidRequest as erreur:
            refus = str(erreur)
    finally:
        cluster.shutdown()
    etapes = [e.description for e in trace.events]
    return enregistrer("m5_cassandra", dict(
        parcelle=num, fenetre=[debut.isoformat(timespec="seconds"), fin.isoformat(timespec="seconds")],
        partitions=[[num, jour.isoformat()] for jour in jours], lignes=len(lignes),
        par_capteur=dict(Counter(l.capteur for l in lignes)), par_qualite=dict(Counter(l.qualite for l in lignes)),
        premiere_lecture_ms=ms(premiere), mediane_ms=mediane, p95_ms=p95, repetitions=args.repetitions,
        ttl_restant_jours=round(reste.reste / 86400, 2) if reste and reste.reste else None, ttl_initial_jours=90,
        trace_duree_ms=round(trace.duration.total_seconds() * 1000, 2) if trace.duration else None,
        trace=[e for e in etapes if re.search(r"sstable|memtable|live rows|tombstone|merg", e, re.I)][:15],
        sans_allow_filtering=refus))


def blocs_sql(chemin=ROOT / "infra/demo.sql"):
    """Requêtes de infra/demo.sql balisées « -- @nom », sans commentaires ni commandes psql."""
    blocs, nom = {}, None
    for ligne in chemin.read_text(encoding="utf-8").splitlines():
        balise = re.match(r"--\s*@(\w+)", ligne)
        if balise:
            nom = balise.group(1)
            blocs[nom] = []
        elif nom and ligne.strip() and not ligne.lstrip().startswith(("--", "\\")):
            blocs[nom].append(ligne)
    return {nom: "\n".join(lignes).rstrip().rstrip(";") for nom, lignes in blocs.items()}


def demo_timescale(args):
    """M5 : requêtes de démonstration TimescaleDB + PostGIS, chronométrées."""
    import psycopg2
    resultat = {}
    connexion = psycopg2.connect(os.environ["TIMESCALE_DSN"])
    connexion.autocommit = True
    try:
        with connexion.cursor() as curseur:
            for nom, sql in blocs_sql().items():
                debut = time.perf_counter()
                curseur.execute(sql)
                lignes = curseur.fetchall() if curseur.description else []
                duree = ms(time.perf_counter() - debut)
                if nom.startswith("explain"):
                    plan = "\n".join(ligne[0] for ligne in lignes)
                    temps = dict(re.findall(r"(Planning|Execution) Time: ([\d.]+) ms", plan))
                    resultat[nom] = dict(
                        duree_ms=duree,
                        planification_ms=float(temps["Planning"]) if "Planning" in temps else None,
                        execution_ms=float(temps["Execution"]) if "Execution" in temps else None,
                        chunks_dans_le_plan=len(set(re.findall(r"(?<!compress)_hyper_\d+_\d+_chunk", plan))),
                        chunks_jamais_executes=len(set(re.findall(
                            r"(?<!compress)(_hyper_\d+_\d+_chunk)[^\n]*never executed", plan))),
                        chunks_exclus=sum(map(int, re.findall(r"Chunks excluded during \w+: (\d+)", plan))),
                        plan=plan.splitlines())
                else:
                    resultat[nom] = dict(duree_ms=duree, nb_lignes=len(lignes),
                                         colonnes=[c.name for c in curseur.description or ()],
                                         lignes=[list(ligne) for ligne in lignes[:200]])
    finally:
        connexion.close()
    return enregistrer("m5_timescale", resultat)


# ---------- M8 ----------

def demo_cache(args):
    """M8 : F6 MISS puis HIT, GEOSEARCH Valkey, voisins Qdrant, occupation de Valkey."""
    import redis
    import requests
    from serving import point_id
    num = args.parcelle or PARCELLE
    cache = redis.Redis.from_url(os.environ["VALKEY_URL"], decode_responses=True)
    http = requests.Session()
    resultat = {}

    # Chauffe des deux processus gunicorn (2 x 8 fils) : chacun charge SpatiaLite et ouvre sa connexion Valkey,
    # comme après l'ouverture de /haouz avant la soutenance. Sans elle, le premier HIT mesure le démarrage
    # d'un processus resté inactif (0,4 à 2,2 s relevés le 9 décembre) et non la lecture du cache (20 ms).
    # La période d'un jour est refusée (400) juste après la lecture de la parcelle : aucun calcul NDVI.
    from concurrent.futures import ThreadPoolExecutor

    def chauffer(_):
        requests.post(f"{WEB}/api/ndvi", json=dict(num_parcelle=num, debut=args.debut, fin=args.debut), timeout=30)
        requests.get(f"{WEB}/api/alertes", timeout=30)
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(chauffer, range(16)))

    # F6 : le premier appel calcule le NDVI (et compte dans le quota GEE de la minute), le second lit Valkey.
    cle = f"ndvi:{num}:{args.debut}:{args.fin}"
    cache.delete(cle)
    appels = []
    for _ in range(2):
        depart = time.perf_counter()
        try:
            reponse = http.post(f"{WEB}/api/ndvi", json=dict(num_parcelle=num, debut=args.debut, fin=args.fin),
                                timeout=300)
        except requests.RequestException as erreur:
            appels.append(dict(erreur=f"{type(erreur).__name__}: {erreur}"))
            break
        appels.append(dict(statut=reponse.status_code, x_cache=reponse.headers.get("X-Cache"),
                           server_timing=reponse.headers.get("Server-Timing"),
                           client_ms=ms(time.perf_counter() - depart),
                           corps=reponse.json() if "json" in reponse.headers.get("Content-Type", "") else reponse.text[:200]))
    resultat["f6_ndvi"] = dict(cle=cle, chauffe="16 requêtes réparties sur les 2 processus gunicorn", ttl_s=cache.ttl(cle), quota_minute=cache.get(f"gee:quota:{int(time.time()) // 60}"),
                               appels=appels)

    # GEOSEARCH autour du centroïde de la parcelle, comparé à la route /api/proximite.
    position = cache.geopos("parcelles:geo", num)[0]
    if position:
        lon, lat = position
        trouvees, mediane, p95 = chrono(lambda: cache.geosearch(
            "parcelles:geo", longitude=lon, latitude=lat, radius=args.rayon, unit="km",
            withdist=True, sort="ASC", count=20), 200)
        depart = time.perf_counter()
        api = http.get(f"{WEB}/api/proximite", params=dict(lon=lon, lat=lat, rayon_km=args.rayon), timeout=10)
        resultat["geosearch"] = dict(
            cle="parcelles:geo", membres=cache.zcard("parcelles:geo"), centre=[round(lon, 5), round(lat, 5)],
            rayon_km=args.rayon, trouvees=len(trouvees), plus_proches=[[n, round(d, 3)] for n, d in trouvees[:6]],
            mediane_ms=mediane, p95_ms=p95, repetitions=200, api_statut=api.status_code,
            api_ms=ms(time.perf_counter() - depart))
    else:
        resultat["geosearch"] = dict(erreur=f"{num} absente de parcelles:geo (serving.py --stores)")

    # F10 : 10 plus proches profils phénologiques de la même campagne.
    try:
        info = http.get(f"{QDRANT}/collections/phenologie", timeout=5)
        info.raise_for_status()
        info = info.json()["result"]
        ident = point_id(num, args.campagne)
        corps = {"query": ident, "limit": 10, "with_payload": True,
                 "filter": {"must": [{"key": "campagne", "match": {"value": args.campagne}}],
                            "must_not": [{"key": "num_parcelle", "match": {"value": num}}]}}

        def voisins():
            reponse = http.post(f"{QDRANT}/collections/phenologie/points/query", json=corps, timeout=5)
            reponse.raise_for_status()
            return reponse.json()["result"]["points"]

        points, mediane, p95 = chrono(voisins, args.repetitions)
        depart = time.perf_counter()
        api = http.get(f"{WEB}/api/similaires/{num}", params=dict(campagne=args.campagne), timeout=10)
        vecteurs = info["config"]["params"]["vectors"]
        resultat["qdrant"] = dict(
            collection="phenologie", points=info.get("points_count"), dimension=vecteurs.get("size"),
            distance=vecteurs.get("distance"), point=ident, campagne=args.campagne,
            voisins=[[p["payload"]["num_parcelle"], p["payload"].get("culture"), round(p["score"], 4)] for p in points],
            mediane_ms=mediane, p95_ms=p95, repetitions=args.repetitions, api_statut=api.status_code,
            api_ms=ms(time.perf_counter() - depart))
    except (requests.RequestException, KeyError, ValueError) as erreur:
        resultat["qdrant"] = dict(erreur=f"{type(erreur).__name__}: {erreur}")

    memoire = cache.info("memory")
    resultat["valkey"] = dict(
        cles=cache.dbsize(), memoire=memoire.get("used_memory_human"), pic=memoire.get("used_memory_peak_human"),
        politique=memoire.get("maxmemory_policy"),
        par_prefixe=dict(Counter(prefixe(k) for k in cache.scan_iter(count=1000)).most_common()),
        octets_capteur_last=cache.memory_usage(f"capteur:last:{num}"))
    return enregistrer("m8_cache", resultat)


# ---------- Volumes ----------

def volumes(args):
    """Enregistrements par store : seuil des 30 M du cahier des charges et note de dimensionnement."""
    import psycopg2
    import redis
    import requests
    import simulateur
    from cassandra.cluster import Cluster
    from cassandra.concurrent import execute_concurrent_with_args
    from cassandra.policies import DCAwareRoundRobinPolicy
    from confluent_kafka import TopicPartition
    resultat = {}

    consumer = consommateur()
    kafka = {}
    for topic in ("capteurs.mesures", "parcelles.evenements", "alertes"):
        partitions = consumer.list_topics(topic, timeout=10).topics[topic].partitions
        kafka[topic] = sum(haut - bas for bas, haut in (consumer.get_watermark_offsets(TopicPartition(topic, p), timeout=10)
                                                         for p in partitions))
    consumer.close()
    resultat["kafka_messages"] = kafka

    # HDFS : fichiers et octets par dossier (WebHDFS), lignes bronze d'après les résumés de lac.py
    hdfs = {}
    webhdfs = os.environ.get("WEBHDFS_URL", "http://namenode:9870/webhdfs/v1")
    for dossier in ("bronze/lst", "bronze/viirs", "bronze/ndvi", "bronze/era5", "silver", "gold"):
        try:
            resume = requests.get(f"{webhdfs}/agri/{dossier}", params={"op": "GETCONTENTSUMMARY"}, timeout=10)
            resume.raise_for_status()
            resume = resume.json()["ContentSummary"]
            hdfs[dossier] = dict(fichiers=resume["fileCount"], octets=resume["length"], occupe=resume["spaceConsumed"])
        except (requests.RequestException, KeyError, ValueError) as erreur:
            hdfs[dossier] = dict(erreur=f"{type(erreur).__name__}: {erreur}")
    resultat["hdfs"] = hdfs
    lac = json.loads((ROOT / "data/gold/lac.json").read_text(encoding="utf-8")) if (ROOT / "data/gold/lac.json").exists() else {}
    bronze = {f"lst_{source}": v["pixels"] for source, v in lac.get("lst", {}).get("bronze", {}).items()}
    if "ndvi" in lac:
        bronze["ndvi_pixels"] = lac["ndvi"]["bronze_lignes"]
    resultat["hdfs_lignes_bronze"] = bronze

    timescale = {}
    connexion = psycopg2.connect(os.environ["TIMESCALE_DSN"])
    try:
        with connexion.cursor() as curseur:
            for table in ("capteurs_5min", "meteo_horaire", "indices_parcelle", "variogrammes", "parcelles"):
                curseur.execute(f"SELECT count(*) FROM {table}")
                timescale[table] = curseur.fetchone()[0]
    finally:
        connexion.close()
    resultat["timescale_lignes"] = timescale

    # Cassandra : COUNT(*) de chaque partition (num_parcelle, jour) depuis le début de la série rejouée
    era, parcelles = simulateur.inputs()
    jours = [era["start"].date() + timedelta(days=k) for k in range((instant().date() - era["start"].date()).days + 1)]
    cluster = Cluster([os.environ.get("CASSANDRA_HOST", "cassandra")], protocol_version=5,
                      load_balancing_policy=DCAwareRoundRobinPolicy(local_dc="dc1"))
    try:
        session = cluster.connect("agri")
        requete = session.prepare("SELECT COUNT(*) FROM mesures_parcelle_jour WHERE num_parcelle = ? AND jour = ?")
        depart = time.perf_counter()
        cles = [(p[0], j) for p in parcelles for j in jours]
        reponses = execute_concurrent_with_args(session, requete, cles, concurrency=64, raise_on_first_error=False)
        lignes, reprises = [], 0
        for cle, (ok, reponse) in zip(cles, reponses):
            if not ok:          # délai de lecture dépassé sous 64 requêtes simultanées : recompté seul, 60 s
                reprises += 1
                reponse = session.execute(requete, cle, timeout=60)
            lignes.append(reponse.one()[0])
        resultat["cassandra"] = dict(lignes=sum(lignes), partitions_lues=len(lignes),
                                     partitions_non_vides=sum(1 for n in lignes if n), echecs=0,
                                     partitions_recomptees=reprises, comptage_s=round(time.perf_counter() - depart, 1))
    finally:
        cluster.shutdown()

    try:
        resultat["qdrant_points"] = requests.get(f"{QDRANT}/collections/phenologie", timeout=5).json()["result"]["points_count"]
    except (requests.RequestException, KeyError, ValueError) as erreur:
        resultat["qdrant_points"] = f"indisponible ({type(erreur).__name__})"
    resultat["valkey_cles"] = redis.Redis.from_url(os.environ["VALKEY_URL"]).dbsize()

    # Enregistrements ingérés : messages capteurs + lignes bronze du lac (pixels LST et NDVI) + heures ERA5-Land
    ingeres = kafka["capteurs.mesures"] + sum(bronze.values()) + timescale["meteo_horaire"]
    resultat["enregistrements_ingeres"] = ingeres
    resultat["seuil_30_millions_atteint"] = ingeres >= 30_000_000
    return enregistrer("volumes", resultat)


DEMOS = {"debit": ("m1_debit", debit), "rejeu": ("m1_rejeu", rejeu), "cassandra": ("m5_cassandra", demo_cassandra),
         "timescale": ("m5_timescale", demo_timescale), "cache": ("m8_cache", demo_cache),
         "volumes": ("volumes", volumes), "gel": ("m3_gel", gel)}


def tout(args):
    echecs = []
    for nom, (cle, fonction) in DEMOS.items():
        print(f"--- {nom}", flush=True)
        try:
            fonction(args)
        except Echec:
            echecs.append(nom)
        except Exception as erreur:                 # une démonstration en échec n'arrête pas les suivantes
            echecs.append(nom)
            enregistrer(cle, dict(erreur=f"{type(erreur).__name__}: {erreur}"))
    if echecs:
        raise Echec(f"démonstrations en échec : {', '.join(echecs)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("demo", choices=[*DEMOS, "tout", "creer", "produire", "verifier"])
    parser.add_argument("--parcelle", help=f"défaut {PARCELLE} ; gel : parcelle sans minute froide en cours")
    parser.add_argument("--graine", type=int, default=6)
    parser.add_argument("--heures", type=float, default=24, help="debit : heures simulées (24 h : 576 000 messages environ)")
    parser.add_argument("--depuis", help="rejeu : instant ISO 8601 de reprise (UTC par défaut)")
    parser.add_argument("--messages", type=int, default=1_000_000, help="rejeu : messages relus au plus")
    parser.add_argument("--minutes", type=int, default=130, help="gel : durée du froid")
    parser.add_argument("--delai", type=float, default=60, help="gel, rejeu : attente maximale (s)")
    parser.add_argument("--forcer", action="store_true", help="gel : même si l'horloge du flux est en retard")
    parser.add_argument("--repetitions", type=int, default=20)
    parser.add_argument("--debut", default="2026-10-01", help="cache : période de F6")
    parser.add_argument("--fin", default="2026-10-31")
    parser.add_argument("--rayon", type=float, default=2, help="cache : rayon du GEOSEARCH (km)")
    parser.add_argument("--campagne", default="2025-2026", help="cache : campagne de F10")
    parser.add_argument("--topic", help="creer, produire, verifier")
    parser.add_argument("--duree", type=float, default=90, help="produire : secondes")
    parser.add_argument("--cadence", type=int, default=2000, help="produire : messages par seconde")
    parser.add_argument("--sortie", default="data/gold/demo_panne_production.json")
    parser.add_argument("--production", default="data/gold/demo_panne_production.json")
    parser.add_argument("--supprimer", action="store_true", help="verifier : supprimer le topic ensuite")
    args = parser.parse_args()
    if args.demo in ("creer", "produire", "verifier") and not args.topic:
        parser.error("--topic est requis pour creer, produire et verifier")
    fonction = {"tout": tout, "creer": creer, "produire": produire, "verifier": verifier}.get(args.demo)
    try:
        (fonction or DEMOS[args.demo][1])(args)
    except Echec as echec:
        raise SystemExit(str(echec))


if __name__ == "__main__":
    main()
