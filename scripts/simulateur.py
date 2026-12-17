"""Simulateur IoT : 4 capteurs à la minute sur les 100 parcelles, calibré sur ERA5-Land.

Pour chaque parcelle p et chaque capteur, à la minute t :
- base ERA5 : moyenne glissante de 24 h de la série horaire de la maille ERA5-Land (0,1°) la plus
  proche de la parcelle (les 100 parcelles sont réparties dans toute la province) ;
- cycle diurne : écart horaire ERA5 à cette moyenne, interpolé à la minute et modulé par un
  facteur propre à la parcelle (0,85 à 1,15 : exposition, couvert) ;
- gradient altitudinal : -6,5 °C/km (air) et -5 °C/km (sol) entre l'altitude de la parcelle
  (projet de géostatistique) et celle de la maille ERA5 ;
- bruit de capteur gaussien : 0,2 °C (air), 0,1 °C (sol), 0,5 point d'humidité ;
- pluie : précipitation ERA5 horaire répartie à la minute dans un pluviomètre à augets de 0,2 mm.
Défauts injectés, reproductibles (graine fixe) et consignés dans data/gold/defauts_injectes.json :
doublons, retards sous le watermark (2-8 min) et au-delà (15-40 min), pannes de 40 à 180 min,
valeurs hors plage (9999, -99) et pics plausibles (+-12 °C). Le premier quart d'heure contient
au moins un défaut de chaque type pour les tests courts.

Modes :
  rejeu [--jours 30]          les 30 jours ERA5 (17,28 M messages) vers Kafka ou --fichier
  direct [--historique H]     historique puis temps réel sans fin (--duree N pour N minutes), horodatés
                              sur l'horloge UTC ; sans --historique, l'historique reprend à la dernière
                              minute envoyée (data/gold/simulateur_direct.json), sinon à la fin du dernier
                              rejeu, sinon 24 h : la chronologie du topic reste continue après un
                              redémarrage, sans faux silence de capteur (les id_message déterministes
                              rendent un éventuel recouvrement dédupliquable). Le repère n'avance qu'après
                              l'accusé de réception de Kafka ; sur un échec, le script s'arrête en erreur
                              et le conteneur repart du dernier repère confirmé
  gel Z6-0042 [--minutes 130] scénario froid : 130 min d'air sous 0 °C se terminant maintenant
"""
import argparse
from datetime import datetime, timedelta, timezone
import gzip
import heapq
import itertools
import json
import os
import time
from uuid import NAMESPACE_URL, uuid5

import numpy as np

from acquerir import ROOT

SENSORS = (("t_air", "degC"), ("t_sol", "degC"), ("hum_sol", "pct"), ("pluie", "mm"))
ERA = {"t_air": "temperature_2m", "t_sol": "soil_temperature_0_to_7cm",
       "hum_sol": "soil_moisture_0_to_7cm", "pluie": "precipitation"}
GEOJSON = ROOT / "application/static/data/parcelles_z6.geojson"
MANIFEST = ROOT / "data/gold/defauts_injectes.json"
ETAT_DIRECT = ROOT / "data/gold/simulateur_direct.json"     # dernière minute envoyée par le mode direct
RATES = dict(doublon=.001, retard=.002, retard_long=.0003, hors_plage=.0003, pic=.0003)
TOTAL = sum(RATES.values())
KINDS = list(RATES)
EDGES = np.cumsum(list(RATES.values())) / TOTAL
# Producteur Kafka (repris par scripts/demo_mesures.py) : acks=all et idempotence, donc ni perte ni doublon
# à l'arrêt d'un broker ; lz4 et lots de 256 Kio pour le débit.
PRODUCTEUR = {"enable.idempotence": True, "acks": "all", "compression.type": "lz4", "linger.ms": 20,
              "batch.size": 262144, "queue.buffering.max.messages": 500000}


def load_era5(path=ROOT / "data/bronze/era5_land.json"):
    """Séries horaires (heures, mailles) et maille de chaque parcelle (point de grille le plus proche).
    Un ancien fichier à un seul point (latitude, longitude, elevation) compte pour une maille."""
    data = json.loads(path.read_text(encoding="utf-8"))
    h = data["hourly"]
    start = datetime.fromisoformat(h["time"][0]).replace(tzinfo=timezone.utc)
    cells = data.get("cellules") or [dict(cellule="C0", latitude=data["latitude"], longitude=data["longitude"],
                                          elevation=data["elevation"])]
    lat = np.array([float(c["latitude"]) for c in cells])
    lon = np.array([float(c["longitude"]) for c in cells])
    maille = {}
    for f in json.loads(GEOJSON.read_text(encoding="utf-8"))["features"]:
        p = f["properties"]
        dx = (lon - p["lon"]) * np.cos(np.radians(p["lat"]))
        maille[p["num_parcelle"]] = int(np.argmin(dx ** 2 + (lat - p["lat"]) ** 2))
    return dict(start=start, hours=len(h["time"]), elevation=np.array([float(c["elevation"]) for c in cells]),
                maille=maille, cellules=[c["cellule"] for c in cells],
                series={k: np.array(h[v], dtype=float).reshape(len(cells), -1).T for k, v in ERA.items()})


def load_parcels():
    features = json.loads(GEOJSON.read_text(encoding="utf-8"))["features"]
    return sorted((f["properties"]["num_parcelle"], float(f["properties"].get("altitude_m") or 0),
                   f["properties"]["culture"]) for f in features)


def inputs():
    """Compatibilité : (ERA5, [(num, altitude, culture)])."""
    return load_era5(), load_parcels()


def climate(era, minutes, offset):
    """Base journalière, anomalie diurne et humidité/pluie à la minute, à partir de offset minutes
    après le début de la série (la série est rejouée en boucle par journées entières).
    Tableaux (minutes, mailles)."""
    n = era["hours"]
    t = ((np.arange(minutes) + offset) / 60.0) % n
    grid = np.arange(n + 1)

    def a_la_minute(hourly):
        return np.column_stack([np.interp(t, grid, np.append(s, s[0])) for s in hourly.T])

    out = {}
    for name in ("t_air", "t_sol"):
        hourly = era["series"][name]
        base = np.column_stack([np.convolve(np.pad(s, 12, mode="edge"), np.ones(24) / 24, mode="same")[12:-12]
                                for s in hourly.T])
        out[name] = (a_la_minute(base), a_la_minute(hourly - base))
    out["hum_sol"] = a_la_minute(era["series"]["hum_sol"]) * 100
    out["pluie"] = era["series"]["pluie"][np.floor(t).astype(int) % n] / 60
    return out


def parcel_traits(parcels, seed):
    rng = np.random.default_rng(seed + 1000)
    p = len(parcels)
    return dict(k_air=.85 + .3 * rng.random(p), k_sol=.85 + .3 * rng.random(p),
                d_air=rng.normal(0, .25, p), d_sol=rng.normal(0, .4, p), d_hum=rng.normal(0, 2., p),
                rain=.9 + .2 * rng.random(p))


def values(era, parcels, minutes, offset, seed, freeze_index=None, freeze_minutes=130):
    """Tableau (minutes, parcelles, 4) des mesures vraies (avant défauts)."""
    c = climate(era, minutes, offset)
    tr = parcel_traits(parcels, seed)
    cell = np.array([era["maille"].get(num, 0) for num, _, _ in parcels])      # maille ERA5 de chaque parcelle
    alt = np.array([a for _, a, _ in parcels]) - era["elevation"][cell]
    rng = np.random.default_rng(seed)
    shape = (minutes, len(parcels))
    out = np.empty((minutes, len(parcels), 4))
    base, anomaly = c["t_air"]
    out[:, :, 0] = (base[:, cell] + tr["k_air"] * anomaly[:, cell] - .0065 * alt + tr["d_air"]
                    + rng.normal(0, .2, shape))
    base, anomaly = c["t_sol"]
    out[:, :, 1] = (base[:, cell] + tr["k_sol"] * anomaly[:, cell] - .005 * alt + tr["d_sol"]
                    + rng.normal(0, .1, shape))
    out[:, :, 2] = np.clip(c["hum_sol"][:, cell] + tr["d_hum"] + rng.normal(0, .5, shape), 0, 100)
    cumulative = np.cumsum(c["pluie"][:, cell] * tr["rain"], axis=0)
    tips = np.floor(cumulative / .2)
    out[:, :, 3] = np.diff(np.vstack([np.zeros(len(parcels)), tips]), axis=0) * .2
    if freeze_index is not None:
        cold = min(minutes, freeze_minutes)
        out[:cold, freeze_index, 0] = -1.6 + .9 * np.sin(np.arange(cold) / 9) + rng.normal(0, .15, cold)
    return out


def schedule(minutes, parcels, seed):
    """Pannes (intervalles de silence) : 25 capteurs isolés et une station entière par 30 jours."""
    rng = np.random.default_rng(seed + 7)
    episodes = []
    count = max(1, round(25 * minutes / 43200))
    for _ in range(count):
        length = int(rng.integers(40, 181))
        if minutes <= length + 30:
            break
        start = int(rng.integers(15, minutes - length))
        episodes.append((int(rng.integers(len(parcels))), int(rng.integers(4)), start, start + length))
    if minutes > 300:
        start = int(rng.integers(30, minutes - 120))
        station = int(rng.integers(len(parcels)))
        episodes += [(station, s, start, start + 90) for s in range(4)]
    return episodes


def fmt(num, sensor, unit, ts, value):
    stamp = ts if isinstance(ts, str) else ts.strftime("%Y-%m-%dT%H:%M:%SZ")
    ident = str(uuid5(NAMESPACE_URL, f"{num}:{sensor}:{stamp}"))
    return ident, (f'{{"version_schema":1,"num_parcelle":"{num}","capteur":"{sensor}","ts":"{stamp}",'
                   f'"valeur":{value},"unite":"{unit}","id_message":"{ident}"}}')


def stream(era, parcels, minutes, start, offset=0, seed=6, freeze_index=None, manifest=None):
    """Génère (num_parcelle, json) dans l'ordre d'émission, défauts compris."""
    truth = values(era, parcels, minutes, offset, seed, freeze_index)
    rng = np.random.default_rng(seed + 3)
    silent = {}
    for p, s, a, b in schedule(minutes, parcels, seed):
        silent.setdefault((p, s), []).append((a, b))
        if manifest is not None:
            manifest["pannes"].append([parcels[p][0], SENSORS[s][0], (start + timedelta(minutes=a)).isoformat(),
                                       (start + timedelta(minutes=b)).isoformat()])
    held = []
    sequence = 0
    forced = {(5, 0, 0): "doublon", (7, 0, 1): "hors_plage", (9, 0, 2): "retard", (11, 0, 0): "pic",
              (13, 0, 1): "retard_long"}
    for minute in range(minutes):
        ts = (start + timedelta(minutes=minute)).strftime("%Y-%m-%dT%H:%M:%SZ")
        while held and held[0][0] <= minute:
            _, _, num, message = heapq.heappop(held)
            yield num, message
        draws = rng.random((len(parcels), 4))
        kinds = rng.random((len(parcels), 4))
        for p, (num, _, _) in enumerate(parcels):
            for s, (sensor, unit) in enumerate(SENSORS):
                if any(a <= minute < b for a, b in silent.get((p, s), ())):
                    continue
                value = truth[minute, p, s]
                defect = forced.get((minute, p, s))
                u = draws[p, s] / TOTAL
                if defect is None and u < 1:
                    defect = KINDS[int(np.searchsorted(EDGES, kinds[p, s]))]
                if defect == "hors_plage":
                    value = 9999.0 if u < .5 else -99.0
                elif defect == "pic" and s < 2:
                    value += 12 if u < .5 else -12
                elif defect == "pic":
                    defect = None
                value = round(float(value), 1 if s == 2 else 2)
                ident, message = fmt(num, sensor, unit, ts, value)
                if defect in ("retard", "retard_long"):
                    delay = int(rng.integers(2, 9)) if defect == "retard" else int(rng.integers(15, 41))
                    sequence += 1
                    heapq.heappush(held, (minute + delay, sequence, num, message))
                    if manifest is not None:
                        manifest[defect].append([ident, delay])
                    continue
                yield num, message
                if defect == "doublon":
                    sequence += 1
                    heapq.heappush(held, (minute + int(rng.integers(0, 4)), sequence, num, message))
                if manifest is not None and defect:
                    manifest[defect].append(ident)
    while held:
        _, _, num, message = heapq.heappop(held)
        yield num, message


def messages(era, parcels, minutes, seed=6, freeze=False, start=None):
    """Compatibilité : dictionnaires des messages, pour les aperçus et les tests."""
    parcels = [p if len(p) == 3 else (p[0], p[1], "Autre") for p in parcels]
    for _, message in stream(era, parcels, minutes, start or era["start"], seed=seed,
                             freeze_index=1 if freeze else None):
        yield json.loads(message)


def horloge_era(era, now):
    """Minute de la série ERA5 rejouée en boucle qui correspond à l'heure réelle now (même heure du jour)."""
    day = era["hours"] // 24
    return int(((now - era["start"]).total_seconds() // 60) % (day * 1440))


def scenario_gel(sink, era, parcels, num, minutes=130, seed=6, now=None):
    """Scénario froid de la démonstration M3 : minutes d'air sous 0 °C se terminant à la minute courante,
    pour une parcelle. Retourne la minute de fin (UTC)."""
    now = now or datetime.now(timezone.utc).replace(second=0, microsecond=0)
    offset0 = horloge_era(era, now)
    index = [p[0] for p in parcels].index(num)
    begin = now - timedelta(minutes=minutes - 1)
    cold = values(era, [parcels[index]], minutes, offset0 - minutes + 1, seed, 0, minutes)
    for minute in range(minutes):
        ts = begin + timedelta(minutes=minute)
        for s, (sensor, unit) in enumerate(SENSORS):
            sink.send(num, fmt(num, sensor, unit, ts, round(float(cold[minute, 0, s]), 1 if s == 2 else 2))[1])
    return now


class Sink:
    def __init__(self, path=None):
        self.count = 0
        self.failed = []
        if path:
            self.file = gzip.open(path, "wt", encoding="utf-8") if str(path).endswith(".gz") else open(path, "w", encoding="utf-8")
            self.broker = None
        else:
            from confluent_kafka import Producer
            self.file = None
            self.broker = Producer({"bootstrap.servers": os.environ["KAFKA_BOOTSTRAP"], **PRODUCTEUR})

    def send(self, key, value):
        self.count += 1
        if self.file:
            self.file.write(value + "\n")
            return
        if self.failed:                  # échec signalé par un accusé de réception : inutile de continuer
            raise RuntimeError(f"{len(self.failed)} erreurs d'envoi, dont : {self.failed[0]}")
        while True:
            try:
                self.broker.produce("capteurs.mesures", key=key, value=value, on_delivery=self.delivered)
                break
            except BufferError:
                self.broker.poll(.1)
        if self.count % 10000 == 0:
            self.broker.poll(0)

    def delivered(self, error, message):
        if error:
            self.failed.append(str(error))

    def livrer(self, delai):
        """Attend l'accusé de réception de tout ce qui a été envoyé (acks=all). Lève une erreur s'il reste
        des messages en file ou si un envoi a échoué : l'appelant ne doit pas croire livré ce qui ne l'est pas."""
        if not self.broker:
            return
        pending = self.broker.flush(delai)
        if pending or self.failed:
            premier = f", dont : {self.failed[0]}" if self.failed else ""
            raise RuntimeError(f"{pending} messages en attente, {len(self.failed)} erreurs d'envoi{premier}")

    def close(self):
        if self.file:
            self.file.close()
            return 0
        self.livrer(120)
        return 0


def attendre_kafka(broker, topic="capteurs.mesures", isr_min=2, delai=900):
    """Attend que chaque partition du topic ait un leader et au moins isr_min réplicas synchronisés. Après un
    redémarrage du poste, les brokers répondent avant d'avoir élu leurs leaders : un historique envoyé trop
    tôt reste en file et expire (message.timeout.ms, 5 min), comme le 9 décembre 2026 (JOURNAL.md, section 7)."""
    from confluent_kafka import KafkaException
    limite = time.monotonic() + delai
    while True:
        try:
            meta = broker.list_topics(topic, timeout=10).topics[topic]
            parts = list(meta.partitions.values())
            if meta.error is None and parts and all(p.leader >= 0 and len(p.isrs) >= isr_min for p in parts):
                return
        except KafkaException:
            pass
        if time.monotonic() > limite:
            raise RuntimeError(f"{topic} : partition sans leader ou sous {isr_min} réplicas synchronisés après {delai} s")
        time.sleep(5)


def reprise(now, defaut=24 * 60, plafond=14 * 1440):
    """Minutes d'historique du mode direct, pour que le flux ne voie pas de trou dans la série : depuis la
    dernière minute envoyée par un mode direct précédent, sinon depuis la fin du dernier rejeu (manifeste).
    Plafond = rétention de capteurs.mesures (14 jours) ; au-delà, ou sans repère, defaut."""
    if ETAT_DIRECT.exists():
        suite = datetime.fromisoformat(json.loads(ETAT_DIRECT.read_text(encoding="utf-8"))["dernier"])
    elif MANIFEST.exists():
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        suite = datetime.fromisoformat(manifest["debut"]) + timedelta(minutes=manifest["minutes"] - 1)
    else:
        return defaut
    ecart = int((now - suite).total_seconds() // 60)
    return max(ecart, 0) if ecart <= plafond else defaut


def noter_direct(minute):
    ETAT_DIRECT.write_text(json.dumps({"dernier": minute.isoformat()}), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("rejeu", "direct", "gel"))
    parser.add_argument("parcelle", nargs="?", help="Parcelle du scénario de gel (mode gel)")
    parser.add_argument("--jours", type=float, default=30)
    parser.add_argument("--parcelles", type=int, help="Limiter aux N premières parcelles")
    parser.add_argument("--historique", type=float,
                        help="Heures envoyées avant le temps réel (défaut : depuis la fin du dernier rejeu, sinon 24)")
    parser.add_argument("--duree", type=int, default=0, help="Minutes de temps réel (mode direct ; 0 = sans fin)")
    parser.add_argument("--minutes", type=int, default=130, help="Durée du froid (mode gel)")
    parser.add_argument("--fichier", help="Écrire les messages NDJSON (.gz possible) au lieu de Kafka")
    parser.add_argument("--graine", type=int, default=6)
    args = parser.parse_args()
    era, parcels = inputs()
    if args.parcelles:
        parcels = parcels[:args.parcelles]
    sink = Sink(args.fichier)
    started = time.perf_counter()
    if args.mode == "rejeu":
        minutes = int(args.jours * 1440)
        if not 0 < minutes <= era["hours"] * 60:
            parser.error(f"La série ERA5 couvre {era['hours'] // 24} jours.")
        manifest = dict(debut=era["start"].isoformat(), minutes=minutes, parcelles=len(parcels),
                        doublon=[], retard=[], retard_long=[], hors_plage=[], pic=[], pannes=[])
        for key, value in stream(era, parcels, minutes, era["start"], seed=args.graine, manifest=manifest):
            sink.send(key, value)
        sink.close()
        manifest["messages"] = sink.count
        manifest["duree_s"] = round(time.perf_counter() - started, 1)          # débit soutenu (M1)
        manifest["debit_msg_s"] = round(sink.count / max(manifest["duree_s"], 1e-9))
        MANIFEST.write_text(json.dumps(manifest), encoding="utf-8")
    else:
        now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        # Horloge réelle -> même heure du jour dans la série ERA5 rejouée en boucle
        offset0 = horloge_era(era, now)
        if args.mode == "gel":
            if args.parcelle not in [p[0] for p in parcels]:
                parser.error("Indiquer une parcelle du référentiel, par exemple Z6-0042.")
            scenario_gel(sink, era, parcels, args.parcelle, args.minutes, args.graine, now)
            sink.close()
            print(f"Scénario froid : {args.parcelle}, {args.minutes} min sous 0 °C jusqu'à {now:%H:%M} UTC, "
                  f"envoyé à {datetime.now(timezone.utc):%H:%M:%S}")
        else:
            backlog = int(args.historique * 60) if args.historique is not None else reprise(now)
            print(f"Historique : {backlog} min ({backlog * len(parcels) * len(SENSORS)} messages) "
                  f"jusqu'à {now:%Y-%m-%d %H:%M} UTC, puis temps réel", flush=True)
            if sink.broker:
                attendre_kafka(sink.broker)
            if backlog:
                # backlog minutes se terminant à now (inclus) : la boucle reprend à now + 1 min
                for key, value in stream(era, parcels, backlog, now - timedelta(minutes=backlog - 1),
                                         offset=offset0 - backlog + 1, seed=args.graine):
                    sink.send(key, value)
            # Le repère n'avance qu'après l'accusé de réception de Kafka. Sinon le script s'arrête en erreur
            # (restart: on-failure) et la reprise renvoie l'historique depuis le dernier repère confirmé.
            sink.livrer(300)
            if sink.broker:
                noter_direct(now)
            for step in (range(args.duree) if args.duree else itertools.count()):
                target = now + timedelta(minutes=step + 1)
                time.sleep(max(0, (target - datetime.now(timezone.utc)).total_seconds()))
                truth = values(era, parcels, 1, offset0 + step + 1, args.graine + step + 1)
                for p, (num, _, _) in enumerate(parcels):
                    for s, (sensor, unit) in enumerate(SENSORS):
                        sink.send(num, fmt(num, sensor, unit, target,
                                           round(float(truth[0, p, s]), 1 if s == 2 else 2))[1])
                if sink.broker:
                    sink.livrer(60)
                    noter_direct(target)
            sink.close()
    elapsed = time.perf_counter() - started
    print(f"{sink.count} messages en {elapsed:.1f} s, soit {sink.count / max(elapsed, 1e-9):.0f} msg/s")


if __name__ == "__main__":
    main()
