"""Contrôle non destructif des services et charge l'échantillon HDFS."""
import json
import subprocess
from time import perf_counter,sleep
from acquerir import ROOT

PREFIX=["docker","compose","--profile","socle","--profile","flux","--profile","vecteurs"]

def call(args,data=None,timeout=30):
    p=subprocess.run(PREFIX+args,input=data,cwd=ROOT,capture_output=True,text=True,timeout=timeout)
    if p.returncode:
        raise RuntimeError((p.stderr or p.stdout).strip()[-1600:])
    return p.stdout.strip()

def service(name,*args,data=None,timeout=30):
    return call(["exec","-T",name,*args],data,timeout)

def wait_for(name,operation,seconds=90):
    end=perf_counter()+seconds
    while True:
        try:
            return operation()
        except (RuntimeError,subprocess.TimeoutExpired) as error:
            if perf_counter()>=end:
                raise RuntimeError(f"{name}: {error}") from error
            sleep(3)

def main():
    result={}
    def check(name,operation):
        start=perf_counter()
        try:
            output=operation()
            result[name]=dict(ok=True,ms=round((perf_counter()-start)*1000,2),sortie=output)
        except (RuntimeError,subprocess.TimeoutExpired) as error:
            result[name]=dict(ok=False,detail=str(error))
        print(name,result[name],flush=True)
    def sql():
        cmd=("SELECT extname FROM pg_extension WHERE extname IN ('timescaledb','postgis') ORDER BY 1;"
             "SELECT hypertable_name FROM timescaledb_information.hypertables ORDER BY 1;")
        out=wait_for("TimescaleDB",lambda:service("timescale","psql","-U","agri","-d","agri","-At",
                                                  "-v","ON_ERROR_STOP=1","-c",cmd))
        if not all(k in out.splitlines() for k in ("postgis","timescaledb","indices_parcelle","variogrammes","capteurs_5min")):
            raise RuntimeError(f"Schéma incomplet : {out}")
        return out
    def hdfs():
        def report():
            out=service("namenode","hdfs","dfsadmin","-report")
            if "Live datanodes (1)" not in out:
                raise RuntimeError("DataNode non enregistré")
            return out
        wait_for("HDFS",report)
        output=service("namenode","bash","/imports/hdfs.sh",timeout=180)
        return output[-900:]
    def cassandra():
        wait_for("Cassandra",lambda:service("cassandra","cqlsh","-e","SELECT cluster_name FROM system.local;"),120)
        schema=(ROOT/"infra/cassandra.cql").read_text(encoding="utf-8")
        return service("cassandra","cqlsh",data=schema+"\nDESCRIBE TABLE agri.mesures_parcelle_jour;")[-1000:]
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(3) as pool:
        operations=[("timescale",sql),("hdfs",hdfs),("cassandra",cassandra)]
        list(pool.map(lambda op:check(*op),operations))
    evidence=ROOT/"data/gold/stores_verification.json"
    evidence.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
    if not all(r["ok"] for r in result.values()):
        raise SystemExit(1)

if __name__=="__main__":
    main()
