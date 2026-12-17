-- M5 (a) : les 24 dernières heures d'une parcelle sans ALLOW FILTERING.
-- La clé de partition (num_parcelle, jour) est fournie : deux partitions au plus, puis une tranche
-- contiguë de la clé de clustering ts. scripts/demo_mesures.py calcule les dates à partir de la
-- dernière mesure reçue ; ici, exemple pour une dernière mesure du 10 décembre 2026 à 8 h UTC (passe finale).
-- docker compose exec -T cassandra cqlsh < infra/demo.cql
TRACING ON;
SELECT ts, capteur, valeur, qualite FROM agri.mesures_parcelle_jour
 WHERE num_parcelle = 'Z6-0042' AND jour IN ('2026-12-09', '2026-12-10')
   AND ts > '2026-12-09 08:00:00+0000'
 LIMIT 12;
TRACING OFF;
-- Un capteur précis se filtre côté client : capteur suit ts dans la clé de clustering.
-- Contre-exemple que Cassandra refuse sans ALLOW FILTERING (aucune partition désignée) :
-- SELECT * FROM agri.mesures_parcelle_jour WHERE capteur = 't_air' AND ts > '2026-12-09';
