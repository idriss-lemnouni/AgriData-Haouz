"""Occupation de la pile, mesurée depuis le poste : disque par store, mémoire des conteneurs et temps
de réponse des routes F8 à F12 sur la pile démarrée. Résultat : data/gold/mesures_pile.json, lu par
scripts/livrables.py (note de dimensionnement et section 9 du rapport).

  python scripts/mesures_pile.py [--parcelle Z6-0042] [--repetitions 20]

À lancer après le chargement complet (lac, serving, flux, Qdrant), profils socle, flux et vecteurs démarrés.
"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import statistics
import subprocess
import time
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
WEB = "http://127.0.0.1:5000"
UNITES = {"B": 1, "KiB": 2**10, "MiB": 2**20, "GiB": 2**30, "kB": 1e3, "MB": 1e6, "GB": 1e9}


def commande(*args, timeout=180):
    """Sortie standard d'une commande ; lève une erreur lisible si elle échoue."""
    r = subprocess.run(list(args), cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=timeout)
    if r.returncode:
        raise RuntimeError(f"{' '.join(args[:5])}… : {r.stderr.strip()[-300:]}")
    return r.stdout


def compose(*args, **kw):
    return commande("docker", "compose", *args, **kw)


def mesurer(nom, fonction, resultat):
    try:
        resultat[nom] = fonction()
    except (RuntimeError, ValueError, KeyError, StopIteration, subprocess.TimeoutExpired) as erreur:
        resultat[nom] = dict(erreur=f"{type(erreur).__name__}: {erreur}")
    print(f"{nom:<10} {json.dumps(resultat[nom], ensure_ascii=False)[:300]}", flush=True)


def kafka():
    """Octets par topic, sommés sur les réplicas des 3 brokers (kafka-log-dirs)."""
    sortie = compose("exec", "-T", "kafka1", "/opt/kafka/bin/kafka-log-dirs.sh", "--bootstrap-server", "kafka1:9092",
                     "--describe", "--topic-list", "capteurs.mesures,parcelles.evenements,alertes")
    data = json.loads(next(l for l in sortie.splitlines() if l.startswith("{")))
    topics = {}
    for broker in data["brokers"]:
        for dossier in broker["logDirs"]:
            for partition in dossier["partitions"]:
                topic = partition["partition"].rsplit("-", 1)[0]
                t = topics.setdefault(topic, dict(octets=0, par_broker={}, replicas=0))
                t["octets"] += partition["size"]
                t["replicas"] += 1
                cle = str(broker["broker"])
                t["par_broker"][cle] = t["par_broker"].get(cle, 0) + partition["size"]
    return topics


def cassandra():
    sortie = compose("exec", "-T", "cassandra", "nodetool", "tablestats", "agri.mesures_parcelle_jour")
    champs = {"espace_vivant": "Space used (live)", "espace_total": "Space used (total)", "sstables": "SSTable count",
              "ratio_compression": "SSTable Compression Ratio", "partitions_estimees": "Number of partitions (estimate)",
              "ecritures_locales": "Local write count", "partition_max_octets": "Compacted partition maximum bytes",
              "partition_moyenne_octets": "Compacted partition mean bytes"}
    out = {}
    for cle, libelle in champs.items():
        m = re.search(re.escape(libelle) + r":\s*([\d.]+)", sortie)
        if m:
            out[cle] = float(m.group(1)) if "." in m.group(1) else int(m.group(1))
    return out


def timescale():
    sql = ("SELECT hypertable_name, hypertable_size(format('%I.%I', hypertable_schema, hypertable_name)::regclass) "
           "FROM timescaledb_information.hypertables UNION ALL SELECT 'base', pg_database_size(current_database())")
    sortie = compose("exec", "-T", "timescale", "psql", "-U", "agri", "-d", "agri", "-At", "-F", "|", "-c", sql)
    return {nom: int(taille) for nom, taille in (l.split("|") for l in sortie.splitlines() if "|" in l)}


def hdfs():
    dossiers = ["/agri/bronze/lst", "/agri/bronze/viirs", "/agri/bronze/ndvi", "/agri/bronze/era5", "/agri/silver",
                "/agri/gold"]
    out = {}
    for ligne in compose("exec", "-T", "namenode", "hdfs", "dfs", "-count", *dossiers).splitlines():
        repertoires, fichiers, octets, chemin = ligne.split()
        out[chemin.replace("/agri/", "")] = dict(repertoires=int(repertoires), fichiers=int(fichiers), octets=int(octets))
    for ligne in compose("exec", "-T", "namenode", "hdfs", "dfs", "-du", "-s", *dossiers).splitlines():
        octets, occupe, chemin = ligne.split()
        out.setdefault(chemin.replace("/agri/", ""), {})["occupe"] = int(occupe)
    return out


def memoire():
    out = {}
    for ligne in commande("docker", "stats", "--no-stream", "--format", "{{json .}}").splitlines():
        c = json.loads(ligne)
        if not c["Name"].startswith("agridata-z6-"):
            continue
        utilise = c["MemUsage"].split("/")[0].strip()
        m = re.fullmatch(r"([\d.]+)\s*([A-Za-z]+)", utilise)
        out[c["Name"].removeprefix("agridata-z6-").removesuffix("-1")] = dict(
            utilise=utilise, octets=round(float(m.group(1)) * UNITES[m.group(2)]) if m else None, cpu=c["CPUPerc"])
    return out


def routes(parcelle, repetitions):
    geo = json.loads((ROOT / "application/static/data/parcelles_z6.geojson").read_text(encoding="utf-8"))
    props = next(f["properties"] for f in geo["features"] if f["properties"]["num_parcelle"] == parcelle)
    chemins = {"F1 /": "/", "F1 /api/parcelles": "/api/parcelles",
               "F8 /api/capteurs/<num>": f"/api/capteurs/{parcelle}",
               "F8 /api/capteurs/<num>/brut": f"/api/capteurs/{parcelle}/brut",
               "F8 /api/alertes": "/api/alertes",
               "F9 /api/series/<num>": f"/api/series/{parcelle}",
               "F10 /api/similaires/<num>": f"/api/similaires/{parcelle}",
               "F10 /api/suspectes": "/api/suspectes",
               "F12 /api/krigeage/Z6": "/api/krigeage/Z6",
               "F12 /api/krigeage/Z6/2026-10": "/api/krigeage/Z6/2026-10",
               "M8 /api/proximite": f"/api/proximite?lon={props['lon']}&lat={props['lat']}&rayon_km=5"}
    out = {}
    for nom, chemin in chemins.items():
        temps, statut, taille = [], None, None
        for _ in range(repetitions + 1):                      # le premier appel chauffe les connexions
            depart = time.perf_counter()
            try:
                with urlopen(WEB + chemin, timeout=60) as reponse:
                    corps, statut = reponse.read(), reponse.status
            except HTTPError as erreur:
                corps, statut = erreur.read(), erreur.code
            except URLError as erreur:
                out[nom] = dict(erreur=str(erreur))
                break
            temps.append((time.perf_counter() - depart) * 1000)
            taille = len(corps)
        else:
            temps = sorted(temps[1:])
            out[nom] = dict(statut=statut, octets=taille, mediane_ms=round(statistics.median(temps), 1),
                            p95_ms=round(temps[max(0, round(.95 * len(temps)) - 1)], 1), repetitions=repetitions)
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--parcelle", default="Z6-0042")
    parser.add_argument("--repetitions", type=int, default=20)
    args = parser.parse_args()
    disques = {}
    for nom, fonction in (("kafka", kafka), ("cassandra", cassandra), ("timescale", timescale), ("hdfs", hdfs)):
        mesurer(nom, fonction, disques)
    resultat = dict(mesure_le=datetime.now(timezone.utc).isoformat(timespec="seconds"), disques=disques)
    mesurer("memoire", memoire, resultat)
    mesurer("routes", lambda: routes(args.parcelle, args.repetitions), resultat)
    sortie = ROOT / "data/gold/mesures_pile.json"
    sortie.write_text(json.dumps(resultat, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Écrit : {sortie.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
