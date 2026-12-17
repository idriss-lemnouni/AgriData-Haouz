import os
import sqlite3
from functools import lru_cache
from pathlib import Path

DOSSIER = Path(__file__).parent
# AGRIPARCELLES_DB : copie de travail utilisée par le mode démo.
DATABASE_PATH = Path(os.environ.get("AGRIPARCELLES_DB") or DOSSIER / "data" / "agriparcelles.sqlite")


@lru_cache
def trouver_spatialite():
    """Chemin de mod_spatialite.dll : SPATIALITE_DLL (option -Spatialite de lancer.ps1), puis la copie
    embarquée de l'application AgriParcelles (application/spatialite, si présente), puis QGIS, OSGeo4W,
    MS4W et le PATH."""
    configure = os.environ.get("SPATIALITE_DLL")
    if configure:
        if Path(configure).is_file():
            return Path(configure).resolve()
        raise RuntimeError(f"SPATIALITE_DLL indique un fichier absent : {configure}")
    dossiers = [DOSSIER / "spatialite"]
    dossiers += [Path("D:/Applications/QGIS/bin"), Path("C:/OSGeo4W/bin"), Path("C:/OSGeo4W64/bin")]
    for programmes in (os.environ.get("ProgramFiles", "C:/Program Files"), "D:/Program Files"):
        dossiers += sorted(Path(programmes).glob("QGIS*/bin"), reverse=True)
    dossiers += [Path("C:/ms4w/Apache/cgi-bin"), Path("D:/ms4w/Apache/cgi-bin")]
    dossiers += [Path(p) for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    for dossier in dossiers:
        dll = dossier / "mod_spatialite.dll"
        if dll.is_file():
            return dll.resolve()
    raise RuntimeError(
        "mod_spatialite.dll est introuvable. Installez QGIS ou OSGeo4W (64 bits), ou indiquez le fichier : "
        '.\\lancer.ps1 -Spatialite "C:\\chemin\\mod_spatialite.dll"')


def load_spatialite(connection):
    connection.enable_load_extension(True)
    try:
        if os.name == "nt":
            from ctypes import WinDLL
            dll = trouver_spatialite()
            with os.add_dll_directory(str(dll.parent)):
                WinDLL(str(dll))
                connection.load_extension(str(dll))
        else:
            connection.load_extension(os.environ.get("SPATIALITE_DLL", "mod_spatialite"))
    finally:
        connection.enable_load_extension(False)


if __name__ == "__main__":
    if DATABASE_PATH.exists():
        print("La base existe déjà :", DATABASE_PATH)
    else:
        DATABASE_PATH.parent.mkdir(exist_ok=True)
        connection = sqlite3.connect(DATABASE_PATH)
        load_spatialite(connection)
        for fichier in ("schema.sql", "geostat.sql"):
            connection.executescript((DOSSIER / "sql" / fichier).read_text(encoding="utf-8"))
        connection.commit()
        connection.close()
        print("Base créée :", DATABASE_PATH)
