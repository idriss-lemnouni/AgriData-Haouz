"""M1 : arrêt d'un broker Kafka pendant une production continue, piloté depuis le poste hôte.

  python scripts/demo_panne.py [--broker kafka3] [--duree 90] [--cadence 2000]

Pile du profil socle démarrée. Déroulé :
1. topic temporaire Z6.demo.panne.* (6 partitions, réplication 3, min.insync.replicas 2), puis état
   de ses partitions (leader, ISR), relevé avant la production ;
2. producteur acks=all + idempotence, cadencé, dans un conteneur jobs (demo_mesures.py produire) ;
3. au bout de --arret secondes, docker compose stop du broker (60 s d'arrêt au plus ; la démonstration
   s'interrompt si l'arrêt partirait plus de 10 s en retard), puis nouvel état : ses partitions ont
   élu un autre leader, l'ISR tombe à 2 répliques et min.insync.replicas = 2 laisse la production
   continuer ; le code de sortie du broker dit s'il a fini son arrêt (143) ou s'il a été tué (137) ;
4. docker compose start du broker, attente du rattrapage (ISR de nouveau complet), puis lecture dans
   ses journaux du rechargement de ses segments (durée, et arrêt précédent propre ou non) ;
5. relecture complète (demo_mesures.py verifier) : aucun message acquitté perdu, aucun doublon,
   ordre conservé par clé ; le topic est ensuite supprimé.
Résultat : data/gold/demo_panne.json (chronologie, états des partitions, latences par seconde).
Bibliothèque standard seulement : le script tourne sur l'hôte, à côté de docker compose.
"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
BROKERS = ("kafka1", "kafka2", "kafka3")             # KAFKA_NODE_ID 1, 2, 3 (docker-compose.yml)
KT = "/opt/kafka/bin/kafka-topics.sh"
PARTITION = re.compile(r"Partition:\s*(\d+)\s+Leader:\s*(-?\d+)\s+Replicas:\s*([\d,]+)\s+Isr:\s*([\d,]*)")
# Ligne du LogManager au démarrage : « Loaded 68 logs in 30761ms (unclean log dirs = ArrayBuffer(/var/lib/kafka/data)) ».
# Un répertoire « unclean » signale un broker tué avant la fin de son arrêt : il relit alors tous ses segments.
CHARGEMENT = re.compile(r"Loaded (\d+) logs in (\d+)ms(?: \(unclean log dirs = \w*\(([^)]*)\)\))?")
PRODUCTION = "data/gold/demo_panne_production.json"


def compose(*args, capture=True):
    fini = subprocess.run(["docker", "compose", *args], cwd=ROOT, capture_output=capture, text=True,
                          encoding="utf-8", errors="replace")
    if fini.returncode:
        raise RuntimeError(f"docker compose {' '.join(args)} : code {fini.returncode}\n{fini.stderr or ''}")
    return fini.stdout or ""


def demo(*args):
    """demo_mesures.py dans un conteneur jobs éphémère ; sa sortie s'affiche."""
    compose("run", "--rm", "jobs", "python", "scripts/demo_mesures.py", *args, capture=False)


def etat(topic, sonde):
    sortie = compose("exec", "-T", sonde, KT, "--bootstrap-server", f"{sonde}:9092", "--describe", "--topic", topic)
    return [dict(partition=int(p), leader=int(l), repliques=[int(x) for x in r.split(",")],
                 isr=[int(x) for x in i.split(",") if x]) for p, l, r, i in PARTITION.findall(sortie)]


def complet(partitions):
    return bool(partitions) and all(len(p["isr"]) == len(p["repliques"]) for p in partitions)


def code_sortie(service):
    """Code de sortie du conteneur arrêté : 143 si le broker a fini son arrêt après SIGTERM, 137 s'il a été tué."""
    ident = compose("ps", "-a", "-q", service).strip()
    sortie = subprocess.run(["docker", "inspect", "-f", "{{.State.ExitCode}}", ident], capture_output=True, text=True)
    return int(sortie.stdout.strip()) if sortie.returncode == 0 and sortie.stdout.strip().isdigit() else None


def rechargement(service, depuis):
    """Journaux rechargés par le broker à son redémarrage (nombre, durée) et arrêt précédent propre ou non."""
    ident = compose("ps", "-a", "-q", service).strip()
    logs = subprocess.run(["docker", "logs", "--since", depuis, ident], capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    trouve = CHARGEMENT.search((logs.stdout or "") + (logs.stderr or ""))
    if not trouve:
        return None
    return dict(journaux=int(trouve[1]), duree_ms=int(trouve[2]), arret_precedent_propre=not (trouve[3] or "").strip())


def main():
    parser = argparse.ArgumentParser(description="Arrêt d'un broker Kafka pendant une production continue (M1).")
    parser.add_argument("--broker", default="kafka3", choices=BROKERS)
    parser.add_argument("--duree", type=float, default=90, help="durée de la production (s)")
    parser.add_argument("--cadence", type=int, default=2000, help="messages par seconde")
    parser.add_argument("--arret", type=float, default=20, help="arrêt du broker, en secondes après le début")
    parser.add_argument("--panne", type=float, default=25, help="durée de l'arrêt (s)")
    args = parser.parse_args()
    if args.arret + args.panne + 20 > args.duree:
        parser.error("--duree doit couvrir l'arrêt, la panne et le rattrapage (arret + panne + 20 s)")
    noeud = BROKERS.index(args.broker) + 1
    sonde = next(b for b in BROKERS if b != args.broker)
    topic = f"Z6.demo.panne.{uuid.uuid4().hex[:8]}"
    conteneur = f"z6-demo-producteur-{topic[-8:]}"
    fichier = ROOT / PRODUCTION
    chronologie, etats = [], {}

    def noter(evenement, **details):
        chronologie.append(dict(epoch=time.time(), evenement=evenement, **details))
        print(f"{datetime.now():%H:%M:%S}  {evenement}", flush=True)

    fichier.unlink(missing_ok=True)
    demo("creer", "--topic", topic)
    noter("topic créé", topic=topic)
    # État relevé avant de lancer le producteur : sur le disque chargé, la JVM de kafka-topics.sh a mis 86 s à répondre
    # pendant la production (9 décembre, 21:42), et l'arrêt prévu à 20 s est parti à 86 s, presque après la production.
    etats["avant_panne"] = etat(topic, sonde)
    noter("état des partitions relevé avant la production")
    arrete = termine = False
    try:
        compose("run", "-d", "--name", conteneur, "jobs", "python", "scripts/demo_mesures.py", "produire",
                "--topic", topic, "--duree", str(args.duree), "--cadence", str(args.cadence), "--sortie", PRODUCTION)
        limite = time.time() + 120
        while not fichier.exists() and time.time() < limite:
            time.sleep(.5)
        if not fichier.exists():
            raise RuntimeError(f"Le producteur n'a pas démarré : docker logs {conteneur}")
        debut = json.loads(fichier.read_text(encoding="utf-8"))["debut_epoch"]
        noter("production commencée", cadence=args.cadence)
        time.sleep(max(0, debut + args.arret - time.time()))
        retard = time.time() - debut - args.arret
        if retard > 10:
            raise RuntimeError(f"L'arrêt prévu à {args.arret:.0f} s partirait à {args.arret + retard:.0f} s, trop près de "
                               "la fin de la production : relancer la démonstration.")
        # La demande et la fin de chaque commande sont notées : l'arrêt propre du broker dure plusieurs secondes,
        # pendant lesquelles les leaders changent déjà (la figure de la panne commence à la demande).
        t_arret = time.time()
        noter(f"arrêt de {args.broker} demandé (docker compose stop)")
        # 60 s d'arrêt au plus : sous charge, kafka3 a mis 25 s à s'arrêter (9 décembre, 21:43), dont 13 s pour céder
        # ses leaders ; les 30 s de stop_grace_period laisseraient trop peu de marge sur ce disque.
        compose("stop", "-t", "60", args.broker)
        arrete = True
        sortie_broker = code_sortie(args.broker)
        noter(f"{args.broker} arrêté (fin de docker compose stop)", code_sortie=sortie_broker)
        etats["pendant_panne"] = etat(topic, sonde)
        noter("état des partitions relevé pendant la panne")
        time.sleep(max(0, debut + args.arret + args.panne - time.time()))
        relance = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        t_reprise = time.time()
        noter(f"redémarrage de {args.broker} demandé (docker compose start)")
        compose("start", args.broker)
        arrete = False
        noter(f"{args.broker} redémarré (docker compose start)")
        for _ in range(40):
            etats["apres_rattrapage"] = etat(topic, sonde)
            if complet(etats["apres_rattrapage"]):
                break
            time.sleep(2)
        noter("ISR complet sur toutes les partitions" if complet(etats["apres_rattrapage"]) else "ISR encore incomplet")
        journaux = rechargement(args.broker, relance)
        code = subprocess.run(["docker", "wait", conteneur], capture_output=True, text=True).stdout.strip()
        noter("producteur terminé", code_sortie=code)
        demo("verifier", "--topic", topic, "--production", PRODUCTION, "--supprimer")
        termine = True
    finally:
        if arrete:
            compose("start", args.broker)
        subprocess.run(["docker", "rm", "-f", conteneur], capture_output=True)
        if not termine:                         # topic laissé par une démonstration interrompue
            subprocess.run(["docker", "compose", "exec", "-T", sonde, KT, "--bootstrap-server", f"{sonde}:9092",
                            "--delete", "--topic", topic], cwd=ROOT, capture_output=True)

    production = json.loads(fichier.read_text(encoding="utf-8"))
    verification = json.loads((ROOT / "data/gold/demo_mesures.json").read_text(encoding="utf-8"))["m1_panne_verification"]
    for evenement in chronologie:
        epoch = evenement.pop("epoch")
        evenement.update(t_s=round(epoch - production["debut_epoch"], 1),
                         utc=datetime.fromtimestamp(epoch, timezone.utc).isoformat(timespec="seconds"))
    diriges = [p["partition"] for p in etats["avant_panne"] if p["leader"] == noeud]
    # Secondes de production entre la demande d'arrêt et la demande de redémarrage, telles qu'elles ont eu lieu
    # (la bande grise de la figure), et non la fenêtre prévue par --arret et --panne.
    debut_production = production["debut_epoch"]
    fenetre = [s for s in production["secondes"]
               if int(t_arret - debut_production) <= s["t"] < t_reprise - debut_production]
    resume = dict(
        partitions_dirigees_par_le_broker_arrete=diriges,
        leaders_pendant_panne={str(p["partition"]): p["leader"] for p in etats["pendant_panne"] if p["partition"] in diriges},
        tailles_isr_pendant_panne=sorted({len(p["isr"]) for p in etats["pendant_panne"]}),
        secondes_sans_acquittement_pendant_panne=[s["t"] for s in fenetre if not s["acquittes"]],
        latence_max_pendant_panne_ms=max((s["max_ms"] or 0 for s in fenetre), default=None),
        latence_p50_globale_ms=production["latence_ms"]["p50"], messages_acquittes=production["acquittes"],
        echecs_envoi=production["echecs"], manquants=verification["manquants"], doublons=verification["doublons"],
        inversions_ordre_par_cle=verification["inversions_ordre_par_cle"],
        code_sortie_broker=sortie_broker, rechargement_journaux=journaux)
    resultat = dict(mesure_le=datetime.now(timezone.utc).isoformat(timespec="seconds"), topic=topic,
                    broker_arrete=args.broker, cadence=args.cadence, duree_s=args.duree, resume=resume,
                    chronologie=chronologie, etats=etats,
                    production={k: v for k, v in production.items() if k != "seq_en_echec"}, verification=verification)
    (ROOT / "data/gold/demo_panne.json").write_text(json.dumps(resultat, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(resume, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
