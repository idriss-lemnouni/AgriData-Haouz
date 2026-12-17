"""Relais transactionnel SpatiaLite → Kafka. Exécuter un seul relais par base."""
import json
import os
import sqlite3
import time
from confluent_kafka import Producer
from acquerir import ROOT

def main():
    path=os.environ.get("AGRIPARCELLES_DB",ROOT/"application/data/agriparcelles.sqlite")
    broker=Producer({"bootstrap.servers":os.environ["KAFKA_BOOTSTRAP"],"enable.idempotence":True})
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS event_outbox (id INTEGER PRIMARY KEY,payload TEXT NOT NULL)")
        conn.commit()
        while True:
            row=conn.execute("SELECT id,payload FROM event_outbox ORDER BY id LIMIT 1").fetchone()
            if row is None:
                time.sleep(1)
                continue
            number,payload=row
            errors=[]
            event=json.loads(payload)
            broker.produce("parcelles.evenements",key=event["num_parcelle"],value=payload,
                           on_delivery=lambda error,message: errors.append(error) if error else None)
            if not broker.flush(10) and not errors:
                conn.execute("DELETE FROM event_outbox WHERE id=?",(number,))
                conn.commit()
            else:
                time.sleep(2)
if __name__=="__main__":
    main()
