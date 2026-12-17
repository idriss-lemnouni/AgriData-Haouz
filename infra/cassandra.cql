-- Brut capteurs (annexe B). Le facteur 3 est celui du cluster commun ; le poste de développement n'a
-- qu'un nœud et travaille en cohérence LOCAL_ONE.
CREATE KEYSPACE IF NOT EXISTS agri WITH replication =
 {'class': 'NetworkTopologyStrategy', 'dc1': 3};

-- Une partition = une parcelle sur un jour (4 capteurs x 1 440 minutes = 5 760 lignes).
-- TTL 90 jours. TWCS par fenêtre d'un jour : chaque SSTable expire d'un bloc, sans compaction des données mortes.
CREATE TABLE IF NOT EXISTS agri.mesures_parcelle_jour (
 num_parcelle text, jour date, ts timestamp, capteur text, valeur double, qualite text,
 PRIMARY KEY ((num_parcelle, jour), ts, capteur)
) WITH CLUSTERING ORDER BY (ts DESC, capteur ASC)
  AND default_time_to_live = 7776000
  AND compaction = {'class': 'TimeWindowCompactionStrategy',
                    'compaction_window_unit': 'DAYS', 'compaction_window_size': 1};
