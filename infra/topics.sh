#!/bin/bash
# Création idempotente des topics par le service kafka-init : 6 partitions, réplication 3,
# min.insync.replicas 2 (un producteur acks=all supporte l'arrêt d'un broker). Clé : num_parcelle.
set -uo pipefail
BOOT=kafka1:9092,kafka2:9092,kafka3:9092
KT=/opt/kafka/bin/kafka-topics.sh

create() {
  local topic=$1
  shift
  for _ in $(seq 1 60); do
    if "$KT" --bootstrap-server "$BOOT" --create --if-not-exists --topic "$topic" --partitions 6 \
        --replication-factor 3 --config min.insync.replicas=2 "$@"; then
      return 0
    fi
    sleep 3
  done
  echo "Topic $topic non créé" >&2
  return 1
}

create capteurs.mesures --config retention.ms=1209600000 || exit 1
create parcelles.evenements --config retention.ms=-1 || exit 1
create alertes --config retention.ms=2592000000 || exit 1
"$KT" --bootstrap-server "$BOOT" --describe --topic capteurs.mesures
