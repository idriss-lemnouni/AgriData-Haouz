"""Captures d'écran d'AgriParcelles (F8 à F12) pour le rapport et la soutenance.

Edge sans interface, piloté par le protocole DevTools (websocket-client) : la page /haouz s'ouvre sur une
parcelle par son lien direct, puis le script clique les onglets comme un utilisateur. Pile démarrée avec les
profils socle, flux et vecteurs (sinon F8 ou F10 affichent leur message d'erreur, et la capture le montre).

  python scripts/captures.py [--parcelle Z6-0042] [--base http://127.0.0.1:5000]
  -> Livrables/captures/01_f8_capteurs.png, 02_f9_series.png, 03_f10_similaires.png, 04_f12_octobre_2026.png,
     05_f7_geostatistique.png (page AgriParcelles, panneau F7 ouvert sur la LST krigée de la province)
"""
import argparse
import base64
import json
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import time
import urllib.request

import websocket

ROOT = Path(__file__).resolve().parents[1]
SORTIE = ROOT / "Livrables" / "captures"
EDGE = Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")


class Page:
    """Un onglet piloté par le protocole DevTools : appels synchrones, attentes sur une condition JavaScript."""

    def __init__(self, url_ws):
        self.ws = websocket.create_connection(url_ws, timeout=60, suppress_origin=True)
        self.numero = 0

    def appel(self, methode, **params):
        self.numero += 1
        self.ws.send(json.dumps(dict(id=self.numero, method=methode, params=params)))
        while True:
            message = json.loads(self.ws.recv())
            if message.get("id") == self.numero:
                if "error" in message:
                    raise RuntimeError(f"{methode} : {message['error']}")
                return message.get("result", {})

    def evaluer(self, expression):
        r = self.appel("Runtime.evaluate", expression=expression, returnByValue=True, awaitPromise=True)
        if "exceptionDetails" in r:
            raise RuntimeError(f"{expression[:60]} : {r['exceptionDetails'].get('text')}")
        return r["result"].get("value")

    def attendre(self, condition, quoi, delai=40):
        fin = time.time() + delai
        while time.time() < fin:
            if self.evaluer(f"Boolean({condition})"):
                return True
            time.sleep(.3)
        print(f"  attention : {quoi} non obtenu en {delai} s, capture de l'état affiché")
        return False

    def capturer(self, nom):
        time.sleep(1.0)                                   # fin des transitions et des tuiles du fond de carte
        donnees = self.appel("Page.captureScreenshot", format="png")["data"]
        chemin = SORTIE / nom
        chemin.write_bytes(base64.b64decode(donnees))
        print(f"  {chemin.relative_to(ROOT)}")


def port_libre():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--parcelle", default="Z6-0042")
    parser.add_argument("--base", default="http://127.0.0.1:5000")
    parser.add_argument("--largeur", type=int, default=1600)
    parser.add_argument("--hauteur", type=int, default=1000)
    args = parser.parse_args()
    SORTIE.mkdir(parents=True, exist_ok=True)
    port = port_libre()
    profil = tempfile.mkdtemp(prefix="agridata-captures-")
    edge = subprocess.Popen([str(EDGE), "--headless=new", f"--remote-debugging-port={port}", f"--user-data-dir={profil}",
                             "--no-first-run", "--no-default-browser-check", "--disable-extensions", "--hide-scrollbars",
                             f"--window-size={args.largeur},{args.hauteur}", "about:blank"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(50):
            try:
                cibles = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=2))
                if any(c["type"] == "page" for c in cibles):
                    break
            except OSError:
                pass
            time.sleep(.2)
        page = Page(next(c for c in cibles if c["type"] == "page")["webSocketDebuggerUrl"])
        page.appel("Page.enable")
        page.appel("Emulation.setDeviceMetricsOverride", width=args.largeur, height=args.hauteur,
                   deviceScaleFactor=1.25, mobile=False)
        num = args.parcelle
        page.appel("Page.navigate", url=f"{args.base}/haouz#{num}")
        page.attendre("document.readyState === 'complete'", "chargement de la page")
        page.attendre("document.querySelectorAll('.leaflet-tile-loaded').length > 4", "fond de carte", 20)
        page.attendre("document.querySelector('#date-carte').textContent.trim() !== '—'", "carte krigée")

        print("F8 : capteurs (Cassandra, Valkey)")
        page.attendre("document.querySelectorAll('#vue-capteurs .releve dd').length === 4 && "
                      "document.querySelector('#vue-capteurs figure')", "relevé et courbes F8")
        page.capturer("01_f8_capteurs.png")

        print("F9 : séries NDVI et LST")
        page.evaluer("document.getElementById('onglet-series').click()")
        page.attendre("!document.getElementById('vue-series').hidden && "
                      "document.querySelector('#vue-series figure')", "courbes F9")
        page.capturer("02_f9_series.png")

        print("F10 : parcelles similaires (Qdrant)")
        page.evaluer("document.getElementById('onglet-capteurs').click()")
        page.evaluer("document.getElementById('similaires').click()")
        page.attendre("document.querySelectorAll('#voisins li').length >= 10", "10 voisins F10")
        page.evaluer("document.getElementById('voisins').scrollIntoView({block: 'center'})")
        page.capturer("03_f10_similaires.png")

        print("F12 : carte krigée d'octobre 2026")
        trouve = page.evaluer("""(async () => {
            const s = document.getElementById('mois');
            for (let i = 0; i <= Number(s.max); i++) {
                s.value = String(i);
                s.dispatchEvent(new Event('input', {bubbles: true}));
                if (/octobre 2026/i.test(document.getElementById('date-carte').textContent)) return i;
            }
            return -1;
        })()""")
        if trouve < 0:
            print("  attention : octobre 2026 absent du curseur, capture du dernier mois")
        # Le mois affiché par défaut est déjà octobre 2026 : sans le tableau des variogrammes du mois, cette capture
        # serait identique à celle de F10. On ouvre donc le volet M4 (12 variantes, ligne retenue en surbrillance).
        page.evaluer("document.getElementById('variantes').open = true")
        page.attendre("document.querySelector('#table-variantes table, #table-variantes .erreur')", "variogrammes du mois")
        page.evaluer("document.getElementById('variantes').scrollIntoView({block: 'end'})")
        page.capturer("04_f12_octobre_2026.png")

        print("F7 : géostatistique sur la page AgriParcelles")
        page.appel("Page.navigate", url=f"{args.base}/")
        page.attendre("location.pathname === '/' && document.readyState === 'complete'", "chargement de la page")
        page.attendre("document.querySelectorAll('#map path.parcelle').length >= 100", "100 parcelles")
        page.evaluer("document.getElementById('ouvrir-geostat').click()")
        page.attendre("!document.getElementById('geostat-panel').hidden && "
                      "document.querySelector('#f7-couches table.classes') && "
                      "!/Chargement/.test(document.getElementById('f7-variante-nom').textContent)", "panneau F7")
        page.attendre("[...document.querySelectorAll('#map img.leaflet-image-layer')].length > 0 && "
                      "[...document.querySelectorAll('#map img.leaflet-image-layer')].every((i) => i.complete)",
                      "carte krigée F7", 20)
        page.capturer("05_f7_geostatistique.png")
        page.ws.close()
    finally:
        edge.terminate()
        try:
            edge.wait(10)
        except subprocess.TimeoutExpired:
            edge.kill()
        shutil.rmtree(profil, ignore_errors=True)


if __name__ == "__main__":
    main()
