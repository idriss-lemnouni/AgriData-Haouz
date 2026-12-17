"""Chronomètre les accès réels aux services configurés."""
import os
from time import perf_counter
import psycopg2
import redis
from confluent_kafka.admin import AdminClient

def timed(name, operation):
    started = perf_counter()
    print(name, operation(), f"{(perf_counter()-started)*1000:.2f} ms", flush=True)

def timescale():
    with psycopg2.connect(os.environ["TIMESCALE_DSN"], connect_timeout=5) as conn, conn.cursor() as cur:
        cur.execute("SELECT hypertable_name FROM timescaledb_information.hypertables ORDER BY 1")
        return cur.fetchall()

if __name__ == "__main__":
    timed("TimescaleDB", timescale)
    timed("Valkey", redis.Redis.from_url(os.environ["VALKEY_URL"],socket_timeout=5).ping)
    timed("Kafka", lambda: sorted(AdminClient({"bootstrap.servers":os.environ["KAFKA_BOOTSTRAP"]}).list_topics(timeout=8).topics))
