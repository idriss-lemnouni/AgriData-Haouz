"""Rattrapage d'une plage de mesures perdue, sans doublon ni fausse alerte.

Incident du 9 décembre 2026 (JOURNAL.md, section 7). Après le redémarrage du poste, le simulateur a mis en
file 433 minutes d'historique. Kafka refusait encore l'identifiant de producteur idempotent (« Coordinator load
in progress »). Les messages ont expiré dans la file (message.timeout.ms, 5 min), mais le repère
data/gold/simulateur_direct.json avait déjà avancé. Cassandra et TimescaleDB n'ont donc rien reçu entre 07:13
et 14:27 UTC. Le simulateur ne fait plus avancer son repère sans accusé de réception. Ce script comble le trou :
1. il relit dans Cassandra les mesures déjà présentes sur la plage (parcelle, jour, minute, capteur) ;
2. il régénère la plage avec le générateur du simulateur (simulateur.stream : même graine, même horloge ERA5,
   mêmes défauts qu'une reprise). Il ne publie dans capteurs.mesures que les messages absents (acks=all,
   idempotence, livraison vérifiée). Les minutes présentes, dont le scénario froid de la démonstration M3,
   ne sont pas réécrites ;
3. il attend que la requête brute du flux les ait écrites dans Cassandra ;
4. il recalcule dans TimescaleDB les fenêtres de 5 min de la plage à partir de Cassandra (qualité « ok »,
   une mesure par minute et par capteur). Les requêtes fenêtrées du flux écartent ces messages, arrivés
   des heures après leur watermark de 10 min.
Les fenêtres horaires de HDFS (gold/capteurs_1h) ne sont pas recalculées. Aucune route ne les lit, et le puits
fichier de Spark ignore les fichiers qu'il n'a pas écrits lui-même (journal _spark_metadata).

Arrêter le simulateur pendant l'envoi. Sinon, une minute en temps réel lue dans le même micro-lot que la fin
de la plage ferait voir au flux un faux silence de capteur de plusieurs dizaines de minutes.
Résumé dans data/gold/rattrapage.json.

  docker stop agridata-z6-simulateur-1
  docker compose run --rm --no-deps -T jobs python scripts/rattrapage.py --debut 2026-12-09T07:13 --fin 2026-12-09T14:27
  docker start agridata-z6-simulateur-1

Après une démonstration du gel, dont les 130 minutes froides arrivent après le watermark, --fenetres
recalcule seulement les fenêtres de la parcelle depuis Cassandra (rien n'est publié) :
  docker compose run --rm --no-deps -T jobs python scripts/rattrapage.py --debut 2026-12-09T12:33 --fin 2026-12-09T14:42 --parcelles Z6-0042 --fenetres

--essai compte sans rien publier ni recalculer, et écrit un bilan de continuité dans data/gold/rattrapage_essai.json :
mesures absentes de Cassandra sur la grille complète (parcelles x capteurs x minutes). Le simulateur en direct tire
ses pannes sur la fenêtre de son historique, qui n'est pas celle du contrôle : --historique-direct N (la ligne
« Historique : N min » de son journal, historique commencé à --debut) les compte comme des silences voulus.
  docker compose run --rm --no-deps -T jobs python scripts/rattrapage.py --debut 2026-12-05T00:00 --fin 2026-12-10T07:55 --essai --historique-direct 7416
"""
import argparse
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import json
import os
import time

from acquerir import ROOT
from simulateur import SENSORS, Sink, attendre_kafka, horloge_era, inputs, schedule, stream

SORTIE = ROOT / "data/gold/rattrapage.json"
ESSAI = ROOT / "data/gold/rattrapage_essai.json"
COMPTEURS = ("messages_lus", "hors_plage", "alertes_capteur_muet", "alertes_gel", "alertes_stress_hydrique",
             "fenetres_5min_tardifs_ecartes", "fenetres_1h_tardifs_ecartes")


def utc(texte):
    moment = datetime.fromisoformat(texte)
    moment = moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment.astimezone(timezone.utc)
    return moment.replace(second=0, microsecond=0)


def cassandra():
    from cassandra.cluster import Cluster
    # Mêmes réglages que l'écriture du flux (scripts/flux.py) : délais longs, ni schéma ni anneau à lire.
    cluster = Cluster([os.environ.get("CASSANDRA_HOST", "cassandra")], protocol_version=5, connect_timeout=30,
                      control_connection_timeout=30, schema_metadata_enabled=False, token_metadata_enabled=False)
    session = cluster.connect("agri")
    session.default_timeout = 60
    return cluster, session


def lire(session, nums, debut, fin, colonnes="ts, capteur"):
    """Lignes de mesures_parcelle_jour avec debut <= ts < fin, partition par partition (sans ALLOW FILTERING)."""
    requete = session.prepare(f"SELECT num_parcelle, {colonnes} FROM mesures_parcelle_jour "
                              "WHERE num_parcelle = ? AND jour = ? AND ts >= ? AND ts < ?")
    for num in nums:
        jour = debut.date()
        while jour <= (fin - timedelta(microseconds=1)).date():
            yield from session.execute(requete, (num, jour, debut, fin))
            jour += timedelta(days=1)


def compter(session, nums, debut, fin):
    requete = session.prepare("SELECT count(*) FROM mesures_parcelle_jour "
                              "WHERE num_parcelle = ? AND jour = ? AND ts >= ? AND ts < ?")
    total = 0
    for num in nums:
        jour = debut.date()
        while jour <= (fin - timedelta(microseconds=1)).date():
            total += session.execute(requete, (num, jour, debut, fin)).one()[0]
            jour += timedelta(days=1)
    return total


def fenetres(session, nums, debut, fin):
    """Fenêtres de 5 min [debut, fin) recalculées depuis Cassandra, comme la requête fenetres_5min du flux."""
    valeurs = defaultdict(list)
    for r in lire(session, nums, debut, fin, "ts, capteur, valeur, qualite"):
        if r.qualite != "ok":
            continue
        ts = r.ts.replace(tzinfo=timezone.utc)
        valeurs[(ts.replace(minute=ts.minute - ts.minute % 5, second=0, microsecond=0),
                 r.num_parcelle, r.capteur)].append(r.valeur)
    return sorted((cle[0], cle[1], cle[2], sum(v) / len(v), min(v), max(v), len(v)) for cle, v in valeurs.items())


def timescale(sql_ou_lignes, debut=None, fin=None):
    import psycopg2
    from psycopg2.extras import execute_values
    conn = psycopg2.connect(os.environ["TIMESCALE_DSN"])
    try:
        with conn, conn.cursor() as cur:
            if isinstance(sql_ou_lignes, str):
                cur.execute(sql_ou_lignes, (debut, fin))
                return cur.fetchone()[0]
            # Un bloc déjà compressé (politique de 7 jours) est décompressé pour l'upsert, comme dans le flux.
            cur.execute("SET timescaledb.max_tuples_decompressed_per_dml_transaction = 0")
            execute_values(cur, """INSERT INTO capteurs_5min (time,num_parcelle,capteur,moy,mini,maxi,n) VALUES %s
                ON CONFLICT (time,num_parcelle,capteur) DO UPDATE SET moy=excluded.moy, mini=excluded.mini,
                maxi=excluded.maxi, n=excluded.n""", sql_ou_lignes, page_size=2000)
            return len(sql_ou_lignes)
    finally:
        conn.close()


def compteurs():
    import redis
    cache = redis.Redis.from_url(os.environ["VALKEY_URL"], decode_responses=True)
    try:
        valeurs = cache.hgetall("qualite:flux")
    finally:
        cache.close()
    return {k: int(valeurs.get(k, 0)) for k in COMPTEURS}


def bilan_essai(args, debut, fin, minutes, nums, parcels, presentes, regenerees, a_publier):
    """Bilan de --essai : mesures absentes de Cassandra sur la grille complète, séparées entre les pannes simulées
    par le mode direct sur son historique (silences voulus) et les autres absences (pertes)."""
    capteurs = [nom for nom, _ in SENSORS]
    absentes = set()                    # parcours de la grille sans la construire : 3 M de clés sur 5 jours
    for num in nums:
        for capteur in capteurs:
            for m in range(minutes):
                cle = (num, capteur, debut + timedelta(minutes=m))
                if cle not in presentes:
                    absentes.add(cle)
    direct = None
    if args.historique_direct:
        direct = {(parcels[p][0], SENSORS[s][0], debut + timedelta(minutes=m))
                  for p, s, a, b in schedule(args.historique_direct, parcels, args.graine)
                  if parcels[p][0] in nums for m in range(a, min(b, minutes))}
    resume = dict(mesure_le=datetime.now(timezone.utc).isoformat(timespec="seconds"), debut=debut.isoformat(),
                  fin=fin.isoformat(), minutes=minutes, parcelles=len(nums), grille=len(nums) * len(capteurs) * minutes,
                  presentes=len(presentes), absentes=len(absentes), regenerees=regenerees, a_publier=len(a_publier),
                  historique_direct_min=args.historique_direct,
                  pannes_direct=None if direct is None else len(direct),
                  absentes_pannes_direct=None if direct is None else len(absentes & direct),
                  absentes_hors_pannes=None if direct is None else len(absentes - direct))
    ESSAI.write_text(json.dumps(resume, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Bilan de continuité : {json.dumps(resume, ensure_ascii=False)}", flush=True)


def main():
    parser = argparse.ArgumentParser(description="Rattrapage d'une plage de mesures perdue (voir l'en-tête).")
    parser.add_argument("--debut", required=True, help="Première minute manquante, UTC (AAAA-MM-JJTHH:MM)")
    parser.add_argument("--fin", required=True, help="Dernière minute manquante, UTC, incluse")
    parser.add_argument("--graine", type=int, default=6)
    parser.add_argument("--attente", type=int, default=900, help="Secondes d'attente de l'écriture Cassandra")
    parser.add_argument("--essai", action="store_true", help="Compter sans publier ni recalculer")
    parser.add_argument("--historique-direct", type=int,
                        help="Avec --essai : minutes d'historique envoyées par le simulateur en direct depuis --debut "
                             "(« Historique : N min » dans son journal) ; ses pannes simulées sont des silences voulus")
    parser.add_argument("--parcelles", help="Limiter aux parcelles listées, séparées par des virgules")
    parser.add_argument("--fenetres", action="store_true",
                        help="Recalculer seulement les fenêtres de 5 min depuis Cassandra, sans rien publier "
                             "(après une démonstration du gel, dont le froid arrive après le watermark)")
    args = parser.parse_args()
    debut, fin = utc(args.debut), utc(args.fin)
    minutes = int((fin - debut).total_seconds() // 60) + 1
    if not 0 < minutes <= 14 * 1440:
        parser.error("La plage va de 1 minute à 14 jours (rétention de capteurs.mesures).")
    apres = fin + timedelta(minutes=1)
    era, parcels = inputs()
    nums = [p[0] for p in parcels]
    if args.parcelles:
        choix = [n.strip() for n in args.parcelles.split(",") if n.strip()]
        if not set(choix) <= set(nums):
            parser.error(f"Parcelles inconnues : {sorted(set(choix) - set(nums))}")
        nums = choix         # le générateur garde les 100 parcelles : leurs traits dépendent de leur rang
    cluster, session = cassandra()
    if args.fenetres:
        try:
            w0 = debut.replace(minute=debut.minute - debut.minute % 5)
            w1 = fin.replace(minute=fin.minute - fin.minute % 5) + timedelta(minutes=5)
            n = timescale(fenetres(session, nums, w0, w1))
        finally:
            cluster.shutdown()
        print(f"{n} fenêtres de 5 min recalculées depuis Cassandra ({', '.join(nums)}, {w0:%H:%M} -> {w1:%H:%M} UTC).")
        return
    try:
        presentes = {(r.num_parcelle, r.capteur, r.ts.replace(tzinfo=timezone.utc))
                     for r in lire(session, nums, debut, apres)}
        regenerees, a_publier = 0, []
        for num, message in stream(era, parcels, minutes, debut, offset=horloge_era(era, debut), seed=args.graine):
            if num not in nums:
                continue
            regenerees += 1
            m = json.loads(message)
            cle = (num, m["capteur"], datetime.strptime(m["ts"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc))
            if cle not in presentes:
                a_publier.append((num, message, cle))
        nouvelles = {cle for _, _, cle in a_publier}
        pannes = [dict(parcelle=parcels[p][0], capteur=SENSORS[s][0],
                       debut=(debut + timedelta(minutes=a)).isoformat(), fin=(debut + timedelta(minutes=b)).isoformat())
                  for p, s, a, b in schedule(minutes, parcels, args.graine)]
        print(f"Plage {debut:%Y-%m-%d %H:%M} -> {fin:%H:%M} UTC ({minutes} min, {len(nums)} parcelles) : "
              f"{len(presentes)} mesures déjà dans Cassandra, {regenerees} messages régénérés, "
              f"{len(a_publier)} à publier ({len(nouvelles)} mesures nouvelles).", flush=True)
        print(f"Pannes simulées dans la plage (silences voulus) : {pannes}", flush=True)
        if args.essai:
            bilan_essai(args, debut, fin, minutes, nums, parcels, presentes, regenerees, a_publier)
        if args.essai or not a_publier:
            return
        avant = compteurs()
        w0 = debut.replace(minute=debut.minute - debut.minute % 5)
        w1 = fin.replace(minute=fin.minute - fin.minute % 5) + timedelta(minutes=5)
        fenetres_avant = timescale("SELECT count(*) FROM capteurs_5min WHERE time >= %s AND time < %s", w0, w1)

        sink = Sink()
        attendre_kafka(sink.broker)
        t0 = time.perf_counter()
        for num, message, _ in a_publier:
            sink.send(num, message)
        sink.livrer(300)
        envoi_s = time.perf_counter() - t0
        print(f"Publiés et confirmés par Kafka : {sink.count} messages en {envoi_s:.1f} s.", flush=True)

        attendu = len(presentes) + len(nouvelles)
        t1 = time.perf_counter()
        while (dans_cassandra := compter(session, nums, debut, apres)) < attendu:
            if time.perf_counter() - t1 > args.attente:
                raise RuntimeError(f"Cassandra : {dans_cassandra} mesures sur {attendu} après {args.attente} s")
            time.sleep(10)
        attente_s = time.perf_counter() - t1
        print(f"Cassandra : {dans_cassandra} mesures sur la plage ({attendu} attendues), "
              f"écrites par le flux en {attente_s:.0f} s.", flush=True)

        t2 = time.perf_counter()
        lignes = fenetres(session, nums, w0, w1)
        timescale(lignes)
        recalcul_s = time.perf_counter() - t2
        fenetres_apres = timescale("SELECT count(*) FROM capteurs_5min WHERE time >= %s AND time < %s", w0, w1)
        print(f"TimescaleDB capteurs_5min [{w0:%H:%M}, {w1:%H:%M}) : {fenetres_avant} -> {fenetres_apres} fenêtres "
              f"({len(lignes)} recalculées en {recalcul_s:.1f} s).", flush=True)
        time.sleep(30)      # le moniteur du flux relève les métriques des requêtes fenêtrées toutes les 5 s
        diff = {k: v - avant[k] for k, v in compteurs().items()}
        print(f"Compteurs du flux pendant le rattrapage : {diff}", flush=True)
    finally:
        cluster.shutdown()
    SORTIE.write_text(json.dumps(dict(
        execute_le=datetime.now(timezone.utc).isoformat(timespec="seconds"), debut=debut.isoformat(),
        fin=fin.isoformat(), minutes=minutes, parcelles=len(nums), graine=args.graine,
        presentes_avant=len(presentes), regenerees=regenerees, publiees=len(a_publier),
        mesures_nouvelles=len(nouvelles), envoi_s=round(envoi_s, 2), cassandra_apres=dans_cassandra,
        attente_cassandra_s=round(attente_s, 1), fenetres_avant=fenetres_avant, fenetres_apres=fenetres_apres,
        fenetres_recalculees=len(lignes), recalcul_s=round(recalcul_s, 2), pannes_simulees=pannes,
        compteurs_flux=diff), ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
