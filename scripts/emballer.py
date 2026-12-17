"""Construit et vérifie l'archive distribuable du projet."""
from pathlib import Path
from zipfile import ZipFile,ZIP_DEFLATED
import hashlib
from acquerir import ROOT

def included(p):
    relative=p.relative_to(ROOT)
    if relative.parts[0] not in {"application","data","figures","infra","Livrables","rasters","scripts","Références"} and len(relative.parts)>1:
        return False
    if any(part in {"__pycache__","sorties",".venv","node_modules"} for part in relative.parts):
        return False
    # Artefacts d'exécution régénérés par la pile : lac local, cache Ivy de Spark, points de reprise du flux
    if relative.parts[:2] in {("data","lake"),("data","ivy"),("data","checkpoints")}:
        return False
    # Pages HTML intermédiaires de livrables.py --html (les PDF sont livrés)
    if relative.parts[:2]==("Livrables","html"):
        return False
    # ~$… : verrou d'Office, présent tant que le support est ouvert dans PowerPoint
    if p.suffix in {".pyc",".tmp",".journal",".db-wal",".db-shm"} or p.name in {"presentation.batch.json"} or p.name.startswith((".env","~$")):
        return False
    if p.parent==ROOT/"data/bronze/modis":
        other=p.with_name(p.name.replace("QC_Day","LST_Day_1km") if "QC_Day" in p.name else
                          p.name.replace("LST_Day_1km","QC_Day"))
        alternate=other.with_suffix('') if other.suffix=='.gz' else other.with_suffix('.json.gz')
        return other.is_file() or alternate.is_file()
    return True

def main():
    name="final_resultat_de_travail.zip"
    target=ROOT.parent/name
    staging=ROOT.parent/(name+".tmp")
    top={"application","data","figures","infra","Livrables","rasters","scripts","Références"}
    files=[p for d in ROOT.iterdir() if d.is_file() or d.name in top
           for p in ([d] if d.is_file() else d.rglob("*")) if p.is_file() and included(p)]
    with ZipFile(staging,"w",ZIP_DEFLATED,compresslevel=6) as out:
        for item in sorted(files):
            out.write(item,(Path(ROOT.name)/item.relative_to(ROOT)).as_posix())
    with ZipFile(staging) as out:
        assert out.testzip() is None
        names=set(out.namelist())
        for required in ("README.md","JOURNAL.md","docker-compose.yml","application/app.py",
                         "Livrables/Rapport_AgriData_Al_Haouz.pdf","Livrables/Note_dimensionnement_Z6.pdf",
                         "Livrables/Soutenance_AgriData_Al_Haouz.pptx",
                         "Livrables/figures/workflow_application.svg","Livrables/figures/workflow_application.png",
                         "application/static/province/2026-10/temperature.tif",
                         # mesures que citent le rapport, la note et le support
                         "data/gold/lac.json","data/gold/qualite.json","data/gold/demo_mesures.json",
                         "data/gold/demo_panne.json","data/gold/mesures_pile.json","data/gold/verification.json",
                         "data/gold/verification_routes.json","data/gold/rattrapage_essai.json"):
            assert f"{ROOT.name}/{required}" in names,required
    staging.replace(target)
    with target.open("rb") as file:
        digest=hashlib.file_digest(file,"sha256").hexdigest()
    print(f"{name}: {len(files)} fichiers, {target.stat().st_size:,} octets, SHA-256 {digest}")

if __name__=="__main__":
    main()
