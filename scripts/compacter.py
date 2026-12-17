"""Compresse les fichiers bruts sans perte et vérifie chaque copie."""
import gzip
from hashlib import file_digest
from shutil import copyfileobj
from acquerir import ROOT

def main():
    done=0
    freed=0
    for dirname,ext in (("modis","json"),("lst","csv")):
        root=ROOT/"data/bronze"/dirname
        for source in root.glob(f"*.{ext}"):
            target=source.with_suffix(f".{ext}.gz")
            if target.exists():
                continue
            temp=target.with_suffix(".tmp")
            with source.open("rb") as a,gzip.open(temp,"wb",compresslevel=5) as b:
                copyfileobj(a,b)
            with source.open("rb") as a,gzip.open(temp,"rb") as b:
                if file_digest(a,"sha256").digest()!=file_digest(b,"sha256").digest():
                    raise OSError(f"La copie n'est pas identique : {source}")
            temp.replace(target)
            freed+=source.stat().st_size-target.stat().st_size
            source.unlink()
            done+=1
    print(done,"fichiers compressés sans perte,",round(freed/1e6,1),"Mo récupérés")

if __name__=="__main__":
    main()
