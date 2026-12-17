"""Support de soutenance : PowerPoint 16:9 importable dans Canva, notes de l'orateur comprises.

Mêmes mesures et mêmes figures que le rapport (scripts/livrables.py). Pour que l'import dans Canva reste
fidèle : graphiques et schéma du workflow en images PNG, tableaux et schéma d'architecture en formes et zones
de texte, police Arial, photos et schéma du workflow recadrés à l'avance, aucune animation.

  python scripts/presentation.py      ->  Livrables/Soutenance_AgriData_Al_Haouz.pptx
  python scripts/presentation.py --sortie autre.pptx    (quand le support est ouvert dans PowerPoint)
"""
import argparse
import io
from pathlib import Path
import re
import subprocess
import sys

from lxml import etree
from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Inches, Pt

import livrables as L
from livrables import fr, get

SORTIE = L.OUT / "Soutenance_AgriData_Al_Haouz.pptx"
MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
PML = "http://schemas.openxmlformats.org/presentationml/2006/main"
P14 = "http://schemas.microsoft.com/office/powerpoint/2010/main"
P159 = "http://schemas.microsoft.com/office/powerpoint/2015/09/main"
W, H, MG = 13.333, 7.5, 0.6
VERT, ENCRE, GRIS, FILET, FOND = L.VERT, L.ENCRE, L.GRIS, L.FILET, L.FOND
S1, S2, S3 = L.S1, L.S2, L.S3
BLANC, PALE = "#ffffff", "#bcd3d6"
MANQUANTS = []


# ---------------------------------------------------------------- valeurs

SINGULIERS = {"secondes": "seconde", "millisecondes": "milliseconde", "minutes": "minute"}


def v(d, chemin, decimales=0, unite="", facteur=1):
    """Valeur mesurée en texte, « n. m. » si elle manque (et notée pour le bilan)."""
    x = get(d, chemin)
    if isinstance(x, bool):
        return "oui" if x else "non"
    if isinstance(x, (int, float)):
        if abs(round(x * facteur, decimales)) < 2:        # « 0,13 milliseconde » : singulier sous 2, comme en français
            unite = SINGULIERS.get(unite, unite)
        return fr(x * facteur, decimales, unite)
    if isinstance(x, str) and x.strip():                  # nom mesuré, par exemple le broker arrêté (kafka3)
        return x
    MANQUANTS.append(chemin)
    return "n. m."


def accord(n, singulier, pluriel=None):
    """« 0 message », « 1 message », « 3 messages » ; « n. m. » si la valeur manque."""
    if not isinstance(n, (int, float)) or isinstance(n, bool):
        return f"n. m. {singulier}"
    return f"{fr(n)} {singulier if abs(n) < 2 else (pluriel or singulier + 's')}"


def duree_arret(d):
    """Secondes entre l'arrêt et le redémarrage du broker dans la répétition de panne."""
    arret, reprise = L.fenetre_panne(get(d, "panne.chronologie"))
    return reprise - arret if arret is not None and reprise is not None else None


def propre(texte):
    return L.typo(str(texte)).replace(" ", " ")


def rgb(couleur):
    return RGBColor.from_string(couleur.lstrip("#").upper())


# ---------------------------------------------------------------- briques

def zone(slide, x, y, w, h, paragraphes, taille=20, couleur=ENCRE, gras=False, align=PP_ALIGN.LEFT,
         ancre=MSO_ANCHOR.TOP, interligne=1.05, espace=6, puces=False, nom=None):
    """Zone de texte. paragraphes : texte, ou liste de textes ou de listes de segments (texte, options)."""
    boite = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    if nom:
        boite.name = nom
    tf = boite.text_frame
    tf.word_wrap = True
    tf.auto_size = MSO_AUTO_SIZE.NONE
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    tf.vertical_anchor = ancre
    ecrire(tf, paragraphes, taille, couleur, gras, align, interligne, espace, puces)
    return boite


def ecrire(tf, paragraphes, taille, couleur, gras=False, align=PP_ALIGN.LEFT, interligne=1.05, espace=6, puces=False):
    if isinstance(paragraphes, str):
        paragraphes = [paragraphes]
    for i, par in enumerate(paragraphes):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align
        p.line_spacing = interligne
        p.space_after = Pt(espace)
        for texte, opts in (par if isinstance(par, list) else [(par, {})]):
            r = p.add_run()
            r.text = propre(texte)
            f = r.font
            f.name = "Arial"
            f.size = Pt(opts.get("taille", taille))
            f.bold = opts.get("gras", gras)
            f.italic = opts.get("italique", False)
            f.color.rgb = rgb(opts.get("couleur", couleur))
            r._r.get_or_add_rPr().set("lang", "fr-FR")
        if puces:
            puce(p)


def puce(p, retrait=0.3):
    ppr = p._p.get_or_add_pPr()
    ppr.set("marL", str(Inches(retrait)))
    ppr.set("indent", str(-Inches(retrait)))
    couleur = etree.SubElement(ppr, qn("a:buClr"))
    etree.SubElement(couleur, qn("a:srgbClr")).set("val", S1.lstrip("#").upper())
    etree.SubElement(ppr, qn("a:buFont")).set("typeface", "Arial")
    etree.SubElement(ppr, qn("a:buChar")).set("char", "•")


def titre(slide, texte, couleur=VERT, taille=26):
    t = slide.shapes.title
    t.left, t.top, t.width, t.height = Inches(MG), Inches(0.4), Inches(W - 2 * MG), Inches(1.05)
    tf = t.text_frame
    tf.clear()
    tf.word_wrap = True
    tf.auto_size = MSO_AUTO_SIZE.NONE
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    tf.vertical_anchor = MSO_ANCHOR.TOP
    ecrire(tf, [[(texte, dict(gras=True))]], taille, couleur, interligne=1.0, espace=0)


def trait(slide, x1, y1, x2, y2, couleur=FILET, epaisseur=0.75, fleche=False):
    c = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(x1), Inches(y1), Inches(x2), Inches(y2))
    c.line.color.rgb = rgb(couleur)
    c.line.width = Pt(epaisseur)
    if fleche:
        etree.SubElement(c.line._get_or_add_ln(), qn("a:tailEnd")).set("type", "triangle")
    return c


def boite(slide, x, y, w, h, fond=BLANC, bord=None, rayon=0.08, epaisseur=1.25, forme=MSO_SHAPE.ROUNDED_RECTANGLE):
    s = slide.shapes.add_shape(forme, Inches(x), Inches(y), Inches(w), Inches(h))
    if forme == MSO_SHAPE.ROUNDED_RECTANGLE:
        s.adjustments[0] = rayon
    s.fill.solid()
    s.fill.fore_color.rgb = rgb(fond)
    if bord:
        s.line.color.rgb = rgb(bord)
        s.line.width = Pt(epaisseur)
    else:
        s.line.fill.background()
    s.shadow.inherit = False
    tf = s.text_frame
    tf.margin_left = tf.margin_right = Inches(0.08)
    tf.margin_top = tf.margin_bottom = Inches(0.04)
    tf.word_wrap = True
    return s


def image(slide, chemin, x, y, w=None, h=None, description=""):
    pic = slide.shapes.add_picture(chemin if hasattr(chemin, "read") else str(chemin), Inches(x), Inches(y), Inches(w) if w else None, Inches(h) if h else None)
    pic._element.nvPicPr.cNvPr.set("descr", description)
    return pic


def photo(slide, nom, x, y, w, h, description):
    """Photo recadrée à l'avance au format du cadre (Canva n'a pas à interpréter un rognage)."""
    source = L.PHOTOS / nom
    cible = L.FIG / f"{source.stem}_{int(w * 100)}x{int(h * 100)}.jpg"
    if not cible.exists():
        with Image.open(source) as im:
            rapport, ratio = w / h, im.width / im.height
            if ratio > rapport:
                largeur = int(im.height * rapport)
                im = im.crop(((im.width - largeur) // 2, 0, (im.width + largeur) // 2, im.height))
            else:
                hauteur = int(im.width / rapport)
                im = im.crop((0, (im.height - hauteur) // 2, im.width, (im.height + hauteur) // 2))
            L.FIG.mkdir(parents=True, exist_ok=True)
            im.convert("RGB").resize((int(w * 150), int(h * 150)), Image.LANCZOS).save(cible, quality=88)
    return image(slide, cible, x, y, w, h, description)


# Le schéma du workflow (scripts/schema_workflow.py) mesure 1920 × 1180 unités. La diapositive en retire l'en-tête
# (titre et légendes, au-dessus de y = 118) et la mention de source (sous y = 1118) : son titre et sa ligne de
# source les reprennent, et le schéma gagne en hauteur.
WORKFLOW_UNITES, WORKFLOW_HAUT, WORKFLOW_BAS = 1180, 118, 1118


def schema_workflow():
    """Schéma du workflow recadré en mémoire (Canva n'a pas à interpréter un rognage) : (PNG, largeur / hauteur)."""
    source = L.FIG / "workflow_application.png"
    if not source.exists():
        subprocess.run([sys.executable, str(L.ROOT / "scripts" / "schema_workflow.py")], check=True)
    with Image.open(source) as im:
        k = im.height / WORKFLOW_UNITES
        cadre = im.crop((0, round(WORKFLOW_HAUT * k), im.width, round(WORKFLOW_BAS * k)))
    flux = io.BytesIO()
    cadre.save(flux, "PNG", optimize=True)
    flux.seek(0)
    return flux, cadre.width / cadre.height


def graphique(fonction, d, nom, w, h):
    fig = fonction(d, "ecran")
    fig.set_size_inches(w, h)
    return L.png(fig, nom)


def chiffre(slide, x, y, w, valeur, libelle, couleur=VERT, taille=20, couleur_libelle=ENCRE, unite=None):
    """Fait mesuré : un filet, la valeur en gras à la taille du texte courant, puis sa légende. Pas de grand
    chiffre isolé : la mesure se lit comme une phrase, sa source est en pied de diapositive."""
    trait(slide, x, y + 0.12, x + w, y + 0.12, FILET, 0.75)
    texte = valeur + (" " + unite if unite and valeur != "n. m." else "")
    zone(slide, x, y + 0.24, w, 0.42, [[(texte, dict(gras=True))]], taille=taille, couleur=couleur,
         interligne=1.0, espace=0)
    zone(slide, x, y + 0.68, w, 0.8, libelle, taille=15, couleur=couleur_libelle, interligne=1.05, espace=0)


def tableau(slide, x, y, largeurs, entetes, lignes, taille=16, num=(), hauteur=0.44, accent=None):
    """Tableau en zones de texte et filets ; accent : index de ligne à mettre en gras ; une cellule peut être un
    couple (texte, options de segment) pour en changer la couleur ou la graisse."""
    total = sum(largeurs)
    cx = x
    for i, (e, w) in enumerate(zip(entetes, largeurs)):
        zone(slide, cx + 0.05, y, w - 0.1, hauteur, [[(e, dict(gras=True))]], taille=taille - 2, couleur=GRIS,
             align=PP_ALIGN.RIGHT if i in num else PP_ALIGN.LEFT, ancre=MSO_ANCHOR.BOTTOM, espace=0)
        cx += w
    trait(slide, x, y + hauteur + 0.05, x + total, y + hauteur + 0.05, VERT, 1.5)
    for r, ligne in enumerate(lignes):
        yy = y + hauteur + 0.1 + r * hauteur
        cx = x
        for i, (c, w) in enumerate(zip(ligne, largeurs)):
            texte, opts = c if isinstance(c, tuple) else (str(c), {})
            zone(slide, cx + 0.05, yy, w - 0.1, hauteur, [[(texte, {"gras": r == accent, **opts})]], taille=taille,
                 align=PP_ALIGN.RIGHT if i in num else PP_ALIGN.LEFT, ancre=MSO_ANCHOR.MIDDLE, espace=0)
            cx += w
        trait(slide, x, yy + hauteur, x + total, yy + hauteur)
    return y + hauteur + 0.1 + len(lignes) * hauteur


def code(slide, x, y, w, h, lignes, taille=13):
    b = boite(slide, x, y, w, h, fond=FOND, rayon=0.04)
    tf = b.text_frame
    tf.margin_left = tf.margin_right = Inches(0.15)
    tf.margin_top = tf.margin_bottom = Inches(0.1)
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    for i, ligne in enumerate(lignes):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = PP_ALIGN.LEFT
        r = p.add_run()
        r.text = ligne
        r.font.name, r.font.size = "Courier New", Pt(taille)
        r.font.color.rgb = rgb(GRIS if ligne.lstrip().startswith(("--", "#")) else ENCRE)
    return b


class Deck:
    def __init__(self):
        self.prs = Presentation()
        self.prs.slide_width, self.prs.slide_height = Inches(W), Inches(H)
        self.numero = 0
        self.numeros = {}       # nom de la fonction qui construit une diapositive -> numéro de la diapositive
        self.sombres = set()    # numéros des diapositives sur fond sombre
        self.mots = []          # mots à dire par diapositive (hors question possible)

    def diapo(self, texte_titre, notes, source=None, sombre=False, question=None):
        """notes : texte à dire (90 à 100 mots pour tenir 10 minutes) ; question : (question probable, réponse),
        ajoutée sous le texte et non lue pendant l'exposé."""
        slide = self.prs.slides.add_slide(self.prs.slide_layouts[5])
        self.mots.append(len(propre(notes).split()))
        if question:
            notes += f"\n\nQuestion possible : {question[0]}\nRéponse : {question[1]}"
        self.numero += 1
        if sombre:
            self.sombres.add(self.numero)
            slide.background.fill.solid()
            slide.background.fill.fore_color.rgb = rgb(VERT)
        titre(slide, texte_titre, BLANC if sombre else VERT)
        if self.numero > 1:
            zone(slide, W - MG - 0.6, H - 0.48, 0.6, 0.3, str(self.numero), taille=12, couleur=PALE if sombre else GRIS,
                 align=PP_ALIGN.RIGHT, espace=0, nom="Numéro")
        if source:
            zone(slide, MG, H - 0.48, W - 2 * MG - 0.8, 0.3, source, taille=12, couleur=PALE if sombre else GRIS,
                 espace=0, nom="Source")
        slide.notes_slide.notes_text_frame.text = propre(notes)
        return slide

    def transitions(self):
        """Transition Morph entre diapositives (fondu pour les lecteurs qui ne la connaissent pas) et barre de
        progression en bas de page : les formes de même nom d'une diapositive à l'autre (titre, progression)
        glissent au lieu d'apparaître, la barre s'allonge d'une diapositive à la suivante."""
        diapos = list(self.prs.slides)
        for i, slide in enumerate(diapos):
            sombre = (i + 1) in self.sombres
            if i:
                piste = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, Inches(H - 0.06), Inches(W), Inches(0.06))
                barre = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, Inches(H - 0.06),
                                               Inches(W * i / (len(diapos) - 1)), Inches(0.06))
                for forme, nom, couleur in ((piste, "!!Piste", "#3a4b50" if sombre else FILET),
                                            (barre, "!!Progression", PALE if sombre else S1)):
                    forme.name = nom
                    forme.fill.solid()
                    forme.fill.fore_color.rgb = rgb(couleur)
                    forme.line.fill.background()
                    forme.shadow.inherit = False
            slide.shapes.title.name = "!!Titre"
            xml = (f'<mc:AlternateContent xmlns:mc="{MC}" xmlns:p="{PML}" xmlns:p14="{P14}">'
                   f'<mc:Choice xmlns:p159="{P159}" Requires="p159"><p:transition spd="slow" p14:dur="1100">'
                   f'<p159:morph option="byObject"/></p:transition></mc:Choice>'
                   f'<mc:Fallback><p:transition spd="slow"><p:fade/></p:transition></mc:Fallback></mc:AlternateContent>')
            noeud = etree.fromstring(xml)
            racine = slide._element
            for ancien in racine.findall(qn("p:transition")):
                racine.remove(ancien)
            apres = racine.find(qn("p:clrMapOvr"))
            if apres is None:
                apres = racine.find(qn("p:cSld"))
            apres.addnext(noeud)

    def enregistrer(self):
        self.transitions()
        coeur = self.prs.core_properties
        coeur.title = "AgriData Lake, Al Haouz (Z6) : soutenance"
        coeur.author = "Groupe 8 : Youssef Sabri, Idriss Lemnouni"
        coeur.subject = "Projet fédérateur Big Data & NoSQL"
        coeur.language = "fr-FR"
        self.prs.save(SORTIE)


# ---------------------------------------------------------------- diapositives

def d_titre(deck, d):
    s = deck.diapo("AgriData Lake, Al Haouz", (
        "Bonjour. Nous sommes le groupe 8, Youssef Sabri et Idriss Lemnouni. Notre zone est Z6, la province "
        "d'Al Haouz, avec les 100 parcelles de notre application AgriParcelles finale.\n"
        "Nous présentons l'architecture, puis chaque module avec sa mesure, avant la démonstration en direct et "
        "l'arrêt d'un broker Kafka.\n"
        "Tous les chiffres affichés sortent des scripts de mesure du dépôt ; aucun n'est saisi à la main."), sombre=True)
    t = s.shapes.title
    t.top, t.width, t.height = Inches(1.55), Inches(6.0), Inches(1.5)
    t.text_frame.clear()
    ecrire(t.text_frame, [[("AgriData Lake", dict(gras=True))], [("Al Haouz, zone Z6", dict(gras=True, couleur=PALE))]],
           40, BLANC, interligne=1.0, espace=0)
    photo(s, "ouirgane_oliviers.jpg", 7.0, 0, W - 7.0, H, "Oliveraies et village d'Ouirgane, province d'Al Haouz")
    zone(s, MG, 3.3, 6.0, 1.3, "Flux de capteurs, lac satellite et géostatistique distribuée au service "
         "d'AgriParcelles", taille=22, couleur=BLANC, interligne=1.1)
    zone(s, MG, 4.75, 6.0, 1.2, ["Groupe 8 : Youssef Sabri et Idriss Lemnouni",
                                "Projet fédérateur Big Data & NoSQL, décembre 2026"], taille=18, couleur=PALE)
    zone(s, MG, H - 0.55, 6.1, 0.35, "Photo : Ouirgane, Al Haouz ; Timothy A. Gonsalves, Wikimedia Commons, CC BY-SA 4.0",
         taille=11, couleur=PALE, espace=0)


def d_zone(deck, d):
    vol = get(d, "demo.volumes", {})
    total = vol.get("enregistrements_ingeres")
    lst = get(d, "lac.lst.bronze", {})
    pixels = (get(d, "lac.ndvi.bronze_lignes") or 0) + sum(x.get("pixels", 0) for x in lst.values())
    parcelles = d.get("parcelles") or []
    surface = sum(p["superficie_ha"] for p in parcelles)
    autres = sum(p.get("culture") == "Autre" for p in parcelles)
    messages = get(d, "defauts.messages")
    s = deck.diapo(f"La zone Z6 réunit 100 parcelles, 400 capteurs simulés et 8 ans d'images : "
                   f"{L.millions(total) if total else 'n. m.'} d'enregistrements ingérés", (
        f"La zone Z6 compte {len(parcelles)} parcelles et {fr(surface, 0)} hectares, "
        f"{fr(surface / max(len(parcelles), 1), 1)} hectares en moyenne, proche de l'hypothèse de 3 hectares du cahier "
        "des charges. Chaque parcelle porte quatre capteurs simulés qui mesurent chaque minute : 576 000 messages par "
        f"jour, {L.millions(messages, 1) if messages else 'n. m.'} sur les 30 jours rejoués. S'y ajoutent le NDVI de "
        "Sentinel-2 à 10 mètres et la LST de MODIS et VIIRS depuis 2019. Au total, "
        f"{L.millions(total, 1) if total else 'n. m.'} d'enregistrements, au-dessus du seuil de 30 millions."),
        question=("pourquoi simuler les capteurs ?", "il n'y en a pas sur ces parcelles. Le simulateur suit ERA5-Land, "
                  "avec le cycle jour-nuit et l'altitude de chaque parcelle ; la photo montre les sondes qu'il imite."),
        source="Zone : FAO GAUL 2025 ; photo : sondes de sol, UBC Micrometeorology, Wikimedia Commons, CC BY 2.0")
    carte = graphique(lambda d, support: L.fig_carte(d, support, zoom=False), d, "diapo_carte.png", 7.4, 4.6)
    with Image.open(carte) as im:
        largeur = min(7.3, 5.05 * im.width / im.height)       # la carte et sa légende tiennent au-dessus de la source
    image(s, carte, MG, 1.65, w=largeur,
          description="Carte de la province d'Al Haouz et des 100 parcelles de la zone Z6")
    x = 8.35
    chiffre(s, x, 1.55, 4.4, v(d, "defauts.messages"), "messages capteurs sur 30 jours rejoués")
    chiffre(s, x, 3.05, 4.4, L.millions(pixels) if pixels else "n. m.", "pixels NDVI (10 m) et LST (1 km) au bronze")
    photo(s, "capteurs_sol.jpg", x, 4.75, 2.1, 1.6, "Installation de sondes de température et d'humidité du sol")
    zone(s, x + 2.3, 4.75, 2.1, 1.6, "Ce que le simulateur imite : sondes de sol, une mesure par minute", taille=16,
         couleur=GRIS, ancre=MSO_ANCHOR.MIDDLE)


MOIS_FR = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
           "novembre", "décembre")


def date_fr(iso):
    """« 2026-04-27 » s'écrit « 27 avril 2026 »."""
    a, m, j = (int(x) for x in iso[:10].split("-"))
    return f"{j}{'er' if j == 1 else ''} {MOIS_FR[m - 1]} {a}"


def d_demande(deck, d):
    n = deck.numeros
    s = deck.diapo("Nous avons pris le socle commun et les spécialisations A et D : l'exposé suit la grille de "
                   "notation", (
        "Le cahier des charges impose un socle commun, M1, M2, M4, la partie TimescaleDB de M5 et la partie Valkey "
        "de M8, et laisse choisir deux spécialisations. Nous avons pris A, le flux avec Spark Structured Streaming "
        "et Cassandra, et D, la recherche de profils avec Qdrant.\n"
        "Chaque ligne de la grille, notée sur 20, renvoie aux diapositives qui la démontrent. F11, le graphe de "
        "voisinage, relève de la spécialisation C : nous ne l'avons pas livrée."),
        source="Cahier des charges du projet fédérateur Big Data & NoSQL, sections 4 à 7")
    lignes = [["Architecture, choix NoSQL par motif d'accès", "4", "un store par requête ; num_parcelle partout",
               f"{n['d_architecture']}"],
              ["Modélisation et requêtes des stores", "4", "Cassandra, TimescaleDB, Valkey, Qdrant",
               f"{n['d_series']}, {n['d_service']}"],
              ["Ingestion Kafka et traitement en flux", "3", "rejeu de 30 jours, panne, alerte de gel",
               f"{n['d_kafka']}, {n['d_flux']}"],
              ["Géostatistique distribuée (M4)", "3", "12 variantes par mois, octobre 2026 retrouvé",
               f"{n['d_m4_octobre']}, {n['d_m4_saison']}"],
              ["Lac de données, lots Spark", "2", "bronze, silver, gold ; Parquet partitionné", f"{n['d_lac']}"],
              ["Qualité des données, performance", "2", "défauts injectés contre défauts détectés",
               f"{n['d_qualite']}, {n['d_annexe_perf']}"],
              ["Intégration de F8 à F12", "2", "F8, F9, F10 et F12 ; F11 relève de C",
               f"{n['d_application']}, {n['d_demo']}"],
              ["Total", "20", "", ""]]
    fin = tableau(s, MG, 1.6, [4.75, 0.95, 5.05, 1.35], ["Critère de la grille", "Points", "Ce que nous montrons",
                  "Diapositives"], lignes, taille=16, hauteur=0.46, accent=len(lignes) - 1)
    zone(s, MG, fin + 0.2, W - 2 * MG, 0.8, [
        [("Socle : ", dict(gras=True)), ("M1, M2, M4, M5 (TimescaleDB), M8 (Valkey).  ", {}),
         ("Spécialisation A : ", dict(gras=True)), ("M3, M5 (Cassandra).  ", {}),
         ("Spécialisation D : ", dict(gras=True)), ("M8 (Qdrant), données de F10.", {})]],
         taille=16, couleur=GRIS, espace=0)


def d_parcelles(deck, d):
    vg = L.lire("vignettes_sentinel2.json", {}) or {}
    terrain, nums = vg.get("terrain"), vg.get("numerisees") or []
    alt = vg.get("altitude_numerisees_m") or [None, None]
    if terrain and nums:
        phrase = (f"Aux {len(terrain['parcelles'])} parcelles relevées sur le terrain s'ajoutent "
                  f"{vg['numerisees_total']} parcelles numérisées sur Sentinel-2, de {fr(alt[0], 0)} à "
                  f"{fr(alt[1], 0)} m d'altitude")
        dates = sorted({x["date"] for x in nums + [terrain]})
        quand = f"du {date_fr(dates[0])}" if len(dates) == 1 else f"de {MOIS_FR[int(dates[0][5:7]) - 1]} {dates[0][:4]}"
        ex = terrain["emprise_parcelles_m"]
        emprise = f"{fr(ex[0] / 1000, 1)} sur {fr(ex[1] / 1000, 1)} kilomètres"
    else:
        MANQUANTS.append("vignettes_sentinel2.json")
        phrase, quand, emprise = "Les parcelles vues par Sentinel-2 (vignettes non produites)", "", "n. m."
    s = deck.diapo(phrase, (
        f"Voici nos parcelles vues par Sentinel-2 {quand}, en couleurs naturelles. À gauche, les parcelles relevées "
        f"sur le terrain : elles tiennent dans {emprise}, une dizaine de pixels de LST à 1 kilomètre, trop peu pour "
        "un variogramme.\n"
        "À droite, huit des parcelles numérisées sur les images dans toute la province, rangées par altitude. Elles "
        "étendent le krigeage à la province ; sans culture déclarée, elles restent hors des analyses par culture."),
        question=("comment les parcelles ont-elles été numérisées ?", "à la main, sur le NDVI de Sentinel-2, des "
                  "champs cultivés et réguliers d'environ 3 hectares, répartis dans la province pour couvrir le "
                  "variogramme ; leurs contours sont dans AgriParcelles."),
        source=f"Sentinel-2 L2A {quand}, couleurs naturelles (B04, B03, B02) : ESA Copernicus, via Microsoft "
               "Planetary Computer ; scripts/vignettes_parcelles.py")
    if not terrain:
        return
    cote = 4.55
    pic = image(s, L.ROOT / terrain["fichier"], MG, 1.62, w=cote, h=cote,
                description="Image Sentinel-2 des parcelles relevées sur le terrain, contours en jaune")
    pic.line.color.rgb = rgb(FILET)
    pic.line.width = Pt(0.75)
    zone(s, MG, 1.62 + cote + 0.08, cote, 0.62, [
        [(f"{len(terrain['parcelles'])} parcelles de terrain", dict(gras=True))],
        [(f"{len(terrain['cultures'])} cultures déclarées ; carré de {fr(terrain['cote_m'] / 1000, 1)} km",
          dict(taille=13, couleur=GRIS))]], taille=14, interligne=1.0, espace=2)
    x0, pas, ecart, bas = 5.45, 1.715, 0.14, 0.62
    for i, x in enumerate(nums[:8]):
        xx, yy = x0 + (i % 4) * (pas + ecart), 1.62 + (i // 4) * (pas + bas)
        vignette = image(s, L.ROOT / x["fichier"], xx, yy, w=pas, h=pas,
                         description=f"Image Sentinel-2 de la parcelle {x['num_parcelle']}, contour en jaune")
        vignette.line.color.rgb = rgb(FILET)
        vignette.line.width = Pt(0.75)
        zone(s, xx, yy + pas + 0.06, pas, 0.5, [[(x["num_parcelle"], dict(gras=True))],
                                               [(f"{fr(x['altitude_m'], 0)} m, {fr(x['superficie_ha'], 1)} ha",
                                                 dict(taille=13, couleur=GRIS))]],
             taille=14, interligne=1.0, espace=1)
    zone(s, x0, 1.62 + 2 * (pas + bas) + 0.08, 4 * pas + 3 * ecart, 0.4,
         f"Parcelles numérisées, de la plus basse à la plus haute ; carrés de {fr(nums[0]['cote_m'] / 1000, 1)} km",
         taille=13, couleur=GRIS, espace=0)


def d_architecture(deck, d):
    s = deck.diapo("Chaque donnée va au store qui sert sa requête, et num_parcelle relie tous les stores", (
        "Chaque store répond à une requête précise. Kafka est le journal : la clé num_parcelle garde l'ordre des "
        "messages de chaque parcelle. HDFS porte le lac en trois zones. Cassandra reçoit le brut en écriture intensive, lu par parcelle et par jour. TimescaleDB, avec PostGIS, "
        "garde les séries consolidées et fait les jointures spatiales. Valkey sert la dernière valeur et le cache, et "
        "pousse les alertes. Qdrant cherche les profils NDVI voisins.\n"
        "Le fil rouge est num_parcelle, la même clé partout. Le navigateur ne parle qu'à l'API Flask."),
        question=("pourquoi le brut n'est-il pas dans TimescaleDB ?", "576 000 lignes par jour avec un TTL de 90 jours, "
                  "c'est le cas d'usage de Cassandra : on écrit sans lire, et la compaction TWCS fait expirer des "
                  "SSTables entières."),
        source="Rouge : flux capteurs (spécialisation A) ; bleu-vert : lots satellite ; gris : service ; violet : référentiel F5")
    x0, y0, largeur = MG, 1.5, W - 2 * MG
    pos = L.archi_geometrie(1000, 455, boite=(172, 62))
    k = largeur / 1000
    pas = (pos["flask"][0] - pos["capteurs"][0]) / (len(L.ARCHI_COLONNES) - 1)
    for i, nom in enumerate(L.ARCHI_COLONNES):
        zone(s, x0 + (pos["capteurs"][0] + i * pas) * k, y0 - 0.05, 172 * k, 0.3, nom.upper(), taille=12, couleur=GRIS,
             align=PP_ALIGN.CENTER, espace=0)
    for a, b, famille in L.ARCHI_FLECHES:
        xa, ya, wa, ha = pos[a]
        xb, yb, wb, hb = pos[b]
        trait(s, x0 + (xa + wa) * k, y0 + (ya + ha / 2) * k, x0 + xb * k, y0 + (yb + hb / 2) * k,
              L.ARCHI_COULEURS[famille], 1.75, fleche=True)
    courts = {"sat": ("Satellites", "NDVI 10 m, LST 1 km")}   # libellé du rapport trop long à 15 pt
    for cle, (x, y, w, h) in pos.items():
        _, _, nom, detail, famille = L.ARCHI_BOITES[cle]
        nom, detail = courts.get(cle, (nom, detail))
        b = boite(s, x0 + x * k, y0 + y * k, w * k, h * k, bord=L.ARCHI_COULEURS[famille], epaisseur=1.5, rayon=0.15)
        b.name = nom
        b.text_frame.vertical_anchor = MSO_ANCHOR.MIDDLE
        ecrire(b.text_frame, [[(nom, dict(gras=True))], [(detail, dict(taille=12, couleur=GRIS))]], 15, ENCRE,
               align=PP_ALIGN.CENTER, interligne=1.0, espace=1)


def d_kafka(deck, d):
    perdus = get(d, "panne.resume.manquants")
    lat_max = get(d, "panne.resume.latence_max_pendant_panne_ms")
    s = deck.diapo(f"Kafka absorbe 30 jours de capteurs à {v(d, 'defauts.debit_msg_s')} msg/s et "
                   + ("ne perd aucun message quand un broker s'arrête" if perdus == 0 else
                      f"perd {fr(perdus)} messages quand un broker s'arrête" if isinstance(perdus, int) else
                      "reste disponible quand un broker s'arrête (panne non mesurée)"), (
        "Les trois topics ont six partitions, une réplication de 3 et min.insync.replicas à 2. Le rejeu des 30 jours, "
        f"{v(d, 'defauts.messages')} messages en acks=all, passe à {v(d, 'defauts.debit_msg_s')} messages par seconde. "
        f"Le test de débit, à droite, descend à {v(d, 'demo.m1_debit.production_msg_s')} : chaque message y porte un "
        "numéro de séquence, relu pour compter pertes, doublons et inversions, et le flux consomme pendant la mesure, "
        "alors que le rejeu passe avant son démarrage.\n"
        f"Le graphique montre la répétition de la panne : {v(d, 'panne.cadence')} messages par seconde, "
        f"{v(d, 'panne.broker_arrete')} arrêté"
        + (f" {fr(duree_arret(d), 0)} secondes" if duree_arret(d) is not None else "")
        + ". "
        + (f"Pendant le changement de leaders, presque toute la production attend, jusqu'à {fr(lat_max / 1000, 1)} s : "
           "avec acks=all, chaque partition attend que son ISR exclue le broker arrêté. Puis la latence redescend.\n"
           if isinstance(lat_max, (int, float)) and L.secondes_lentes_panne(get(d, "panne") or {}) else
           f"La latence d'acquittement monte au plus à {fr(lat_max / 1000, 1)} s pendant le changement de leaders, "
           "puis redescend.\n" if isinstance(lat_max, (int, float)) else
           "La latence monte pendant l'élection des nouveaux leaders, puis redescend.\n")
        + f"Après relecture complète : {accord(get(d, 'panne.resume.manquants'), 'message perdu', 'messages perdus')}, "
        f"{accord(get(d, 'panne.resume.doublons'), 'doublon')}, "
        f"{accord(get(d, 'panne.resume.inversions_ordre_par_cle'), 'inversion')} d'ordre par parcelle. Le producteur est "
        "idempotent."),
        question=("pourquoi six partitions ?", "six consommateurs Spark lisent en parallèle et la clé garde l'ordre par "
                  "parcelle. Le flux réel fait 400 messages par minute : six partitions suffisent aussi pour huit zones."),
        source="Mesures : scripts/demo_panne.py, scripts/demo_mesures.py (débit, rejeu) ; data/gold/demo_panne.json")
    if get(d, "panne.production.secondes"):
        image(s, graphique(L.fig_panne, d, "diapo_panne.png", 8.3, 4.5), MG, 1.75, w=8.2,
              description="Latence d'acquittement par seconde pendant l'arrêt d'un broker")
    x = 9.3
    chiffre(s, x, 1.6, 3.5, accord(perdus, "perte"), f"{accord(get(d, 'panne.resume.doublons'), 'doublon')}, "
            f"{accord(get(d, 'panne.resume.inversions_ordre_par_cle'), 'inversion')} d'ordre après l'arrêt de "
            f"{v(d, 'panne.broker_arrete')}", couleur=S1)
    chiffre(s, x, 3.3, 3.5, v(d, 'demo.m1_debit.production_msg_s'), "test de débit acks=all, chaque message "
            "numéroté puis relu", unite="msg/s")
    chiffre(s, x, 5.0, 3.5, v(d, 'demo.m1_rejeu.relecture_msg_s'), "relecture depuis un offset passé "
            "(rétention 14 jours)", unite="msg/s")


def d_lac(deck, d):
    gain = L.gain_parquet(d, "LST octobre 2026")
    bench = get(d, "lac.benchmark", {})
    csv_ms = L.mediane(bench.get("LST octobre 2026 | CSV bronze", {}).get("ms") or [])
    pq_ms = L.mediane(bench.get("LST octobre 2026 | Parquet silver", {}).get("ms") or [])
    cal = (get(d, "lac.lst.calibrage") or [{}])[0]
    gains = sorted(g for g in (L.gain_parquet(d, q) for q in ("LST octobre 2026", "NDVI Z6-0042 mars 2026")) if g)
    facteur = (f"{fr(gains[0], 0)} à {fr(gains[-1], 0)}" if len(gains) > 1 and fr(gains[0], 0) != fr(gains[-1], 0)
               else fr(gains[0], 0) if gains else "n. m.")
    s = deck.diapo(f"Le Parquet partitionné répond {facteur} fois plus vite que le CSV, "
                   "car Spark ne lit que le mois demandé", (
        "Le lac a trois zones : bronze pour les exports bruts en CSV compressé, silver en Parquet partitionné par "
        "zone, année et mois, gold pour les indicateurs par parcelle.\n"
        f"Même requête, la LST d'octobre 2026 : {fr(csv_ms, 0, 'ms') if csv_ms else 'n. m.'} sur le CSV, "
        f"{fr(pq_ms, 0, 'ms') if pq_ms else 'n. m.'} sur le Parquet. Le plan Spark explique l'écart : PartitionFilters "
        "ne garde que le répertoire du mois, et PushedFilters filtre dans le lecteur Parquet.\n"
        f"Autre job du lac, la fusion LST : la régression de MODIS sur VIIRS a un R² de {fr(cal.get('r2'), 2)}, et "
        f"au backtest 2023-2024 la RMSE passe de {fr(cal.get('rmse_brut'), 1)} à {fr(cal.get('rmse_calibre'), 1)} °C."),
        question=("et les petits fichiers ?", "avant correction, chaque tâche écrivait un fichier par mois rencontré. "
                  "Nous répartissons maintenant les lignes sur les colonnes de partition avant d'écrire : un fichier "
                  "par partition."),
        source="Mesures : scripts/lac.py --benchmark (médiane de 3 passages) ; data/gold/lac.json")
    if bench:
        image(s, graphique(L.fig_benchmark, d, "diapo_benchmark.png", 7.6, 3.6), MG, 1.75, w=7.5,
              description="Durée de la même requête sur CSV et sur Parquet")
    plan = []
    for cle, res in bench.items():
        if "| Parquet" not in cle:
            continue
        plan.append(f"-- {cle.split(' | ')[0]}")
        for ligne in res.get("plan", []):
            if ligne.startswith("PartitionFilters"):
                egalites = re.findall(r"\((\w+)#\d+ = ([^)]+)\)", ligne)
                plan += ["PartitionFilters :", "  " + ", ".join(f"{c} = {x}" for c, x in egalites)]
            elif ligne.startswith("PushedFilters"):
                egalites = re.findall(r"EqualTo\((\w+),([^)]+)\)", ligne)
                if egalites:
                    plan += ["PushedFilters :", "  " + ", ".join(f"{c} = {x}" for c, x in egalites)]
    zone(s, 8.55, 1.7, 4.2, 0.4, "Ce que Spark lit (plan physique)", taille=16, couleur=GRIS, espace=0)
    code(s, 8.55, 2.15, 4.2, 2.75, plan or ["plan non mesuré"], taille=12)
    zone(s, 8.55, 5.2, 4.2, 1.4, [
        [("Fusion LST MODIS-VIIRS : ", dict(gras=True)), (f"R² {fr(cal.get('r2'), 2)} ; au backtest 2023-2024, "
                                                          f"RMSE {fr(cal.get('rmse_brut'), 1)} → {fr(cal.get('rmse_calibre'), 1)} °C", {})]],
         taille=16)


def d_flux(deck, d):
    gel = get(d, "demo.m3_gel", {})
    visible = gel.get("sse_apres_envoi_s")
    det, val = gel.get("detection_apres_envoi_s"), gel.get("valkey_apres_envoi_s")
    meme_centieme = visible is not None and det == val == visible

    def ecart(a, b):
        """Temps ajouté par une étape : les mesures sont cumulées depuis la fin de l'envoi, au centième."""
        if a is None or b is None:
            return "n. m."
        dt = round(b - a, 2)
        return "+ < 10 ms" if dt < 0.01 else f"+ {fr(dt * 1000, 0, 'ms')}" if dt < 1 else f"+ {fr(dt, 1, 's')}"

    s = deck.diapo(f"Une alerte de gel atteint le navigateur {fr(visible, 1, 's') if visible is not None else 'n. m.'} "
                   "après le dernier message froid", (
        "Le job de flux lance deux requêtes. La requête brute tourne toutes les deux secondes : elle écrit dans "
        "Cassandra, met à jour Valkey et évalue les alertes. La requête agrégée a un watermark de dix minutes et "
        "déduplique sur id_message.\n"
        "La règle de gel demande de l'air sous 0 °C pendant 120 minutes. On injecte "
        f"{v(d, 'demo.m3_gel.minutes_froides')} minutes froides sur {gel.get('parcelle', 'Z6-0042')} : le flux détecte "
        f"l'alerte {v(d, 'demo.m3_gel.detection_apres_envoi_s', 1, 'secondes')} après le dernier message"
        + (" ; Valkey puis le navigateur, par SSE, la reçoivent dans le même centième de seconde. L'objectif est de "
           "10 secondes." if meme_centieme else
           f", et le navigateur la reçoit par SSE au bout de {v(d, 'demo.m3_gel.sse_apres_envoi_s', 1, 'secondes')}, "
           "pour un objectif de 10 secondes.")),
        question=("pourquoi l'alerte ne passe-t-elle pas par la requête agrégée ?", "le watermark la retarderait d'au "
                  "moins dix minutes. Les règles tournent dans la requête brute, en temps événementiel, avec leur "
                  "état dans Valkey."),
        source="Mesure : scripts/demo_mesures.py gel ; data/gold/demo_mesures.json (m3_gel)")
    etapes = [("Simulateur", f"{v(d, 'demo.m3_gel.minutes_froides')} min < 0 °C", "fin de l'envoi"),
              ("Spark Streaming", "règle : 120 min", ecart(0, det)),
              ("Valkey pub/sub", "canal alertes", ecart(det, val)),
              ("Navigateur (SSE)", "parcelle en couleur", ecart(val, visible))]
    largeur, ecart, y = 2.65, 0.5, 2.0
    for i, (nom, detail, temps) in enumerate(etapes):
        x = MG + i * (largeur + ecart)
        b = boite(s, x, y, largeur, 1.25, bord=S2 if i else GRIS, epaisseur=1.5, rayon=0.12)
        b.text_frame.vertical_anchor = MSO_ANCHOR.MIDDLE
        ecrire(b.text_frame, [[(nom, dict(gras=True))], [(detail, dict(taille=14, couleur=GRIS))]], 18, ENCRE,
               align=PP_ALIGN.CENTER, interligne=1.0, espace=2)
        zone(s, x, y + 1.4, largeur, 0.5, temps, taille=22 if i else 16, couleur=S2 if i else GRIS, gras=bool(i),
             align=PP_ALIGN.CENTER, espace=0)
        if i:
            trait(s, x - ecart + 0.05, y + 0.62, x - 0.05, y + 0.62, S2, 2, fleche=True)
    zone(s, MG, 4.35, 7.6, 2.3, [
        [("Requête brute (2 s)", dict(gras=True)), (" : Cassandra, Valkey, règles d'alerte", {})],
        [("Requête agrégée", dict(gras=True)), (" : watermark 10 min, dédoublonnage par id_message", {})],
        [("Autres règles", dict(gras=True)), (" : stress hydrique par culture, capteur muet 30 min", {})]],
         taille=18, puces=True, espace=10)
    chiffre(s, 8.9, 4.35, 3.8, fr(visible, 1, "s") if visible is not None else "n. m.",
            "du dernier message à l'affichage ; objectif : moins de 10 s", couleur=S2)


def d_qualite(deck, d):
    q = d["qualite"]
    bq = L.bilan_qualite(q)
    noms = {"doublon": "doublons", "retard": "retards courts", "retard_long": "retards longs",
            "hors_plage": "valeurs hors plage", "pic": "pics", "panne": "pannes"}
    if bq["comptes"]:
        faux = {0: "n'en inventent aucun", 1: "n'en inventent qu'un"}.get(bq["faux"], f"en inventent {fr(bq['faux'])}")
        phrase = f"Sur {fr(bq['injectes'])} défauts injectés, les règles en manquent {fr(bq['manques'])} et {faux}"
    else:
        phrase = "Contrôle de qualité : défauts injectés contre défauts détectés (non mesuré)"
        MANQUANTS.append("qualite")
    rates = [noms[k] for k in bq["comptes"] if k in bq["types_manques"] or k in bq["types_faux"]]
    exacts = [noms[k] for k in bq["comptes"] if not (k in bq["types_manques"] or k in bq["types_faux"])]
    # Taux tronqués à 2 décimales, non arrondis : « ne descend pas sous » reste vrai (99,997 % donne 99,99, pas 100,00).
    plancher = lambda x: fr(int(10000 * x + 1e-9) / 100, 2)
    s = deck.diapo(phrase, (
        "Le simulateur injecte des défauts connus et les liste dans un manifeste : doublons, retards courts et longs, "
        "valeurs hors plage, pics et pannes. qualite.py relit tout le topic, applique nos règles sans connaître le "
        "manifeste, puis compare."
        + ((f"\nLes {', les '.join(exacts[:-1])} et les {exacts[-1]} sont tous retrouvés, sans fausse alerte. "
            if len(exacts) > 1 else f"\nLes {exacts[0]} sont tous retrouvés, sans fausse alerte. " if exacts else "\n")
           + f"Les seuls écarts touchent les {' et les '.join(rates)} : "
           f"{accord(bq['manques'], 'défaut manqué', 'défauts manqués')} et "
           f"{accord(bq['faux'], 'fausse alerte', 'fausses alertes')}. Le rappel ne descend pas sous "
           f"{plancher(bq['rappel_min'])} %, la précision sous {plancher(bq['precision_min'])} %."
           if bq["comptes"] and rates else "")),
        question=("d'où viennent les défauts manqués ?",
                  f"ce sont des {' et des '.join(noms[k] for k in bq['types_manques'])} ; nous ne les avons pas "
                  f"isolés un par un. Ils pèsent {fr(bq['manques'])} sur {fr(bq['injectes'])}."
                  if bq["manques"] else "aucun défaut n'est manqué."),
        source="Mesure : scripts/qualite.py contre data/gold/defauts_injectes.json ; data/gold/qualite.json")
    ecart = dict(gras=True, couleur=S2)
    lignes = []
    for cle, libelle, _ in L.QUALITE_TYPES:
        if cle not in bq["comptes"]:
            continue
        i, dt, k = bq["comptes"][cle]
        lignes.append([noms[cle].capitalize(), fr(i), (fr(i - k), ecart) if i > k else fr(i - k),
                       (fr(dt - k), ecart) if dt > k else fr(dt - k), fr(100 * k / i, 2) if i else "–"])
    if lignes:
        lignes.append(["Total", fr(bq["injectes"]), fr(bq["manques"]), fr(bq["faux"]), ""])
    fin = tableau(s, MG, 1.65, [2.8, 1.4, 1.3, 1.55, 1.3], ["Défaut injecté", "Injectés", "Manqués",
                  "Faux positifs", "Rappel %"], lignes or [["n. m."] * 5], taille=18, num=(1, 2, 3, 4), hauteur=0.56,
                  accent=len(lignes) - 1 if lignes else None)
    zone(s, 9.5, 1.75, W - MG - 9.5, 4.6, [
        [("Manqués", dict(gras=True)), (" : défauts injectés que les règles ne trouvent pas", {})],
        [("Faux positifs", dict(gras=True)), (" : messages signalés qui n'étaient pas des défauts", {})],
        [(f"{v(d, 'qualite.messages')} messages relus en {v(d, 'qualite.duree_s', 0, 's')}, sans rejet de schéma",
          dict(couleur=GRIS))]], taille=18, espace=14)


def d_m4_octobre(deck, d):
    variantes = sorted(get(d, "m4.octobre_2026.variantes") or [], key=lambda x: x.get("rang", 0))
    conformes = sum(x["conforme"] for x in variantes)
    duree = get(d, "lac.geostat.duree_s")
    if not variantes:
        phrase = "Octobre 2026 : comparaison des variogrammes Spark à la géostatistique finale (non mesurée)"
        MANQUANTS.append("m4.octobre_2026.variantes")
    elif conformes == len(variantes):
        phrase = (f"Spark retrouve les {len(variantes)} variantes d'octobre 2026 de la géostatistique finale, "
                  "classement et variante retenue compris")
    else:
        phrase = f"{conformes} variantes d'octobre 2026 sur {len(variantes)} correspondent à la géostatistique finale"
    retenue = next((x for x in variantes if x.get("retenu")), None)
    carte = (get(d, "m4.cartes_f7") or {}).get("temperature.tif") or {}       # clé avec un point : pas de get()
    s = deck.diapo(phrase, (
        "M4 refait notre krigeage de la LST à grande échelle : applyInPandas groupe les données par zone et par date, "
        "et Spark ajuste, pour chaque composite de 8 jours et chaque mois, les 12 variantes du protocole final, trois "
        "krigeages et quatre modèles. Il les valide au point et par blocs, puis applique la règle de choix : "
        f"{v(d, 'lac.geostat.modeles')} modèles en {fr(duree / 60, 0, 'minutes') if duree else 'n. m.'}.\n"
        "Pour octobre 2026, nous retrouvons les paramètres, le classement et la variante retenue"
        + (f" : {L.variante(retenue['methode'], retenue['modele'])}, portée de "
           f"{fr(retenue['rapport']['portee_m'] / 1000, 2)} km" if retenue and retenue["rapport"].get("portee_m") else "")
        + ". "
        + (f"La carte produite ne s'écarte du raster de F7 que de {fr(carte['ecart_max_c'], 4)} °C au plus, sur ses "
           f"{fr(carte['cellules'])} cellules." if carte.get("ecart_max_c") is not None else "")),
        question=("pourquoi l'étape était-elle lente au début ?", "l'exécution adaptative de Spark regroupait les "
                  "groupes en 2 partitions. Nous l'avons désactivée pour cette étape : les 8 cœurs travaillent."),
        source="Référence : géostatistique finale d'AgriParcelles (modeles.json) ; mesure : scripts/verifier_m4.py")
    portee = (lambda m: fr(m / 1000, 2) if m is not None else "–")
    lignes = []
    for x in variantes:
        sp, rp = x["spark"], x["rapport"]
        lignes.append([fr(x.get("rang")), L.variante(x["methode"], x["modele"]), portee(sp["portee_m"]),
                       portee(rp["portee_m"]), fr(sp["rmse_blocs"], 3), fr(sp["rmse_std_blocs"], 2),
                       "oui" if x.get("admissible") else "non", "oui" if x["conforme"] else "non"])
    accent = next((i for i, x in enumerate(variantes) if x.get("retenu")), None)
    tableau(s, MG, 1.6, [0.7, 2.75, 1.2, 1.2, 1.25, 1.2, 1.05, 0.75],
            ["Rang", "Variante", "Portée Spark", "Portée réf.", "RMSE blocs", "RMSSE blocs", "Admis.", "Égal"],
            lignes or [["n. m."] * 8], taille=14, num=(0, 2, 3, 4, 5), hauteur=0.36, accent=accent)
    x = 11.0
    chiffre(s, x, 1.55, W - MG - x, f"{conformes} / {len(variantes)}" if variantes else "n. m.",
            "variantes identiques à 10⁻³ près")
    chiffre(s, x, 3.2, W - MG - x, v(d, "lac.geostat.modeles"),
            f"modèles ajustés en {fr(duree / 60, 0, 'min') if duree else 'n. m.'} sur 8 cœurs")
    zone(s, x, 4.95, W - MG - x, 1.3, [[("En gras : ", dict(gras=True)),
                                        ("la variante retenue par la règle de choix (RMSSE admissible, puis plus petite "
                                         "RMSE en blocs).", {})]], taille=14, couleur=GRIS, espace=0)


def d_m4_saison(deck, d):
    saison = get(d, "m4.saison") or []
    ls = L.lecture_saison(saison)
    pr, ea, hv = ls.get("printemps"), ls.get("été-automne"), ls.get("hiver")
    octo = next((x for x in saison if x["mois"] == 10), None)
    famille = get(d, "m4.famille") or {}
    nom = L.variante(famille.get("methode"), famille.get("modele")) if famille else "n. m."
    noms = {"printemps": "au printemps", "été-automne": "de juin à novembre", "hiver": "en hiver"}
    if pr and ea:
        bas = min(ls, key=lambda k: ls[k]["mediane_km"])
        haut = max(ls, key=lambda k: ls[k]["mediane_km"])
        phrase = (f"La portée de la LST va de {fr(ls[bas]['mediane_km'], 1, 'km')} {noms[bas]} à "
                  f"{fr(ls[haut]['mediane_km'], 1, 'km')} {noms[haut]}")
    else:
        MANQUANTS.append("m4.saison")
        phrase = "Évolution saisonnière de la portée (non mesurée)"
    plafond, question = "", None
    if hv:
        plafond = (f" En hiver, la médiane mensuelle va de {fr(hv['mois_min_km'], 1)} à "
                   f"{fr(hv['mois_max_km'], 1)} kilomètres selon le mois.")
        if hv.get("au_plafond"):
            plafond += (f" {hv['au_plafond']} cartes d'hiver sur {hv['annees']} s'arrêtent au plafond de "
                        "l'ajustement, la distance maximale entre parcelles.")
    huit = [(noms[k], ls[k].get("mediane_8j_km")) for k in ("printemps", "été-automne", "hiver") if k in ls]
    if huit and all(x for _, x in huit):
        question = ("les composites de 8 jours donnent-ils la même saison ?",
                    "oui : médianes de " + ", ".join(f"{fr(x, 1)} km {nom}" for nom, x in huit) + ".")
    ref = get(d, "modeles_ref.selected.range_km")
    s = deck.diapo(phrase, (
        f"Voici la portée de la variante retenue en octobre 2026, {nom}, réajustée chaque mois depuis 2019 : la "
        "distance au-delà de laquelle la LST de deux parcelles n'est plus corrélée.\n"
        + (f"De mars à mai, la médiane est de {fr(pr['mediane_km'], 1)} kilomètres ; de juin à novembre, de "
           f"{fr(ea['mediane_km'], 1)}." if pr and ea else "")
        + plafond + "\n"
        "Une portée courte signifie que des contrastes locaux, irrigation, exposition ou relief, commandent la "
        "température de surface.\n"
        + (f"La ligne rouge rappelle les {fr(ref, 2)} km d'octobre 2026"
           + (f", sous la médiane des mois d'octobre, {fr(octo['portee_mediane_km'], 1)} km." if octo and
              octo["portee_mediane_km"] > ref else
              f", au-dessus de la médiane des mois d'octobre, {fr(octo['portee_mediane_km'], 1)} km." if octo else ".")
           if ref else "")), question=question,
        source="Mesure : scripts/verifier_m4.py (gold/variogrammes) ; data/gold/m4_verification.json")
    if saison:
        image(s, graphique(L.fig_saison, d, "diapo_saison.png", 12.0, 4.9), MG, 1.7, w=11.9,
              description="Portée du variogramme de la LST par mois calendaire")


def d_series(deck, d):
    cas = get(d, "demo.m5_cassandra", {})
    ts = get(d, "demo.m5_timescale", {})
    comp = get(ts, "compression_taux.lignes") or []
    taux = next((c[3] for c in comp if c[0] == "capteurs_5min"), None)
    s = deck.diapo(f"La clé (num_parcelle, jour) sert les 24 h d'une parcelle en "
                   f"{v(d, 'demo.m5_cassandra.mediane_ms', 1, 'ms')} dans Cassandra, sans ALLOW FILTERING", (
        "Cassandra stocke le brut. La partition est la parcelle et le jour : au plus 5 760 lignes, une taille bornée "
        "quelle que soit la durée du flux. Les 24 dernières heures tiennent dans deux partitions connues d'avance, "
        "triées par horodatage décroissant : nous les lisons en "
        f"{v(d, 'demo.m5_cassandra.mediane_ms', 1, 'millisecondes')} en médiane, sans ALLOW FILTERING. Le TTL de "
        "90 jours et la compaction TWCS par jour font expirer des SSTables entières.\n"
        "TimescaleDB garde les séries consolidées : hypertables, agrégats continus journaliers et compression au-delà "
        f"de 7 jours, avec un taux de {fr(float(taux), 1) if taux else 'n. m.'} sur les capteurs."),
        question=("pourquoi pas la clé (num_parcelle, capteur, jour) ?", "F8 affiche les quatre capteurs : il faudrait "
                  "quatre lectures au lieu d'une."),
        source="Mesures : scripts/demo_mesures.py cassandra, timescale ; infra/cassandra.cql, infra/timescale.sql")
    code(s, MG, 1.75, 7.2, 2.6, ["PRIMARY KEY ((num_parcelle, jour), ts, capteur)", "CLUSTERING ORDER BY (ts DESC)",
                                 "default_time_to_live = 7776000   -- 90 j", "compaction : TWCS, fenêtre d'un jour"],
         taille=16)
    zone(s, MG, 4.6, 7.2, 2.0, [
        "Une partition = une parcelle un jour : 5 760 lignes au plus",
        "24 h = 2 partitions connues d'avance, lues dans l'ordre",
        "Requête sans clé de partition : refusée par Cassandra"], taille=18, puces=True, espace=8)
    chiffre(s, 8.5, 1.6, 4.2, v(d, "demo.m5_cassandra.mediane_ms", 1, "ms"),
            f"médiane Cassandra, 24 h de {cas.get('parcelle', 'Z6-0042')} ({v(d, 'demo.m5_cassandra.lignes')} lignes)")
    chiffre(s, 8.5, 3.25, 4.2, v(d, "demo.m5_timescale.explain_f8_24h.execution_ms", 1, "ms"),
            "TimescaleDB, 24 h de F8 (EXPLAIN ANALYZE)")
    chiffre(s, 8.5, 4.9, 4.2, f"× {fr(float(taux), 1)}" if taux else "n. m.", "compression de capteurs_5min au-delà de 7 jours",
            couleur=S1)


def cultures_seules(d):
    declarees = L.Counter(p["culture"] for p in d.get("parcelles") or [] if p["culture"] != "Autre")
    accord = get(d, "controle.accord") or {}
    return [c for c in accord if declarees.get(c) == 1], accord


def controle_court(d):
    seules, accord = cultures_seules(d)
    if not accord:
        MANQUANTS.append("controle.accord")
        return "non mesuré."
    return (f"non concluant ici : {len(seules)} cultures sur {len(accord)} n'ont qu'une parcelle déclarée, donc aucun "
            "voisin de leur culture.")


def controle_culture(d):
    seules, accord = cultures_seules(d)
    vois = get(d, "controle.voisinage") or {}
    vois = vois.get("*") if isinstance(vois, dict) else None
    if not accord:
        return "non mesuré."
    return (f"pas sur nos données. Les 10 voisins votent, mais {len(seules)} cultures sur {len(accord)} n'ont qu'une "
            "parcelle déclarée : aucun voisin de la même culture, accord nul par construction."
            + (f" Et les voisins partagent l'année ({fr(100 * vois['meme_campagne'], 0)} %, contre "
               f"{fr(100 * vois['hasard_campagne'], 0)} % au hasard) bien plus que la culture "
               f"({fr(100 * vois['meme_culture'], 0)} %, contre {fr(100 * vois['hasard_culture'], 0)} %)."
               if vois and vois.get("hasard_campagne") is not None else ""))


def d_service(deck, d):
    m8 = get(d, "demo.m8_cache", {})
    appels = get(m8, "f6_ndvi.appels") or []
    avant = appels[0].get("client_ms") if appels else None
    apres = appels[-1].get("client_ms") if len(appels) > 1 else None
    qd = m8.get("qdrant", {})
    s = deck.diapo(f"Valkey ramène F6 de {fr(avant / 1000, 1, 's') if avant else 'n. m.'} à "
                   f"{fr(apres, 0, 'ms') if apres else 'n. m.'}, et Qdrant trouve 10 profils voisins en "
                   f"{fr(qd.get('mediane_ms'), 0, 'ms') if qd.get('mediane_ms') else 'n. m.'}", (
        "Valkey a quatre usages. Le cache de F6 d'abord : le premier calcul du NDVI prend "
        f"{fr(avant / 1000, 1, 'secondes') if avant else 'n. m.'}, le second "
        f"{fr(apres, 0, 'millisecondes') if apres else 'n. m.'}, avec un TTL de 24 heures et un quota par minute vers "
        "la source. Ensuite la dernière valeur des capteurs pour F8, puis l'index géographique, avec GEOSEARCH en "
        f"{v(d, 'demo.m8_cache.geosearch.mediane_ms', 2, 'millisecondes')}, enfin le pub/sub des alertes.\n"
        "Qdrant stocke un vecteur de 36 composites NDVI par parcelle et par campagne, en distance euclidienne : le "
        "cosinus ignore l'amplitude, qui distingue l'olivier, vert toute l'année, d'une céréale qui monte puis sèche."),
        question=("le contrôle de culture est-il fiable ?", controle_culture(d)),
        source="Mesures : scripts/demo_mesures.py cache ; data/gold/demo_mesures.json (m8_cache), phenologie_controle.json")
    maxi = max(avant or 1, 1)
    y = 2.0
    for libelle, valeur, couleur in (("F6 sans cache", avant, S2), ("F6 avec Valkey", apres, S1)):
        zone(s, MG, y, 2.4, 0.5, libelle, taille=18, ancre=MSO_ANCHOR.MIDDLE, espace=0)
        # Barre de 3,8 po au plus : son étiquette (même format que le titre) doit tenir avant le panneau Qdrant.
        longueur = max(0.04, 3.8 * (valeur or 0) / maxi)
        boite(s, MG + 2.5, y + 0.08, longueur, 0.34, fond=couleur, rayon=0.1)
        etiquette = duree_ms(valeur) if valeur else "n. m."
        zone(s, MG + 2.6 + longueur, y, 1.2, 0.5, etiquette, taille=18, gras=True, ancre=MSO_ANCHOR.MIDDLE, espace=0)
        y += 0.75
    zone(s, MG, 3.75, 7.0, 2.9, [
        [("Cache F6", dict(gras=True)), (" : ndvi:{num}:{début}:{fin}, TTL 24 h, quota par minute", {})],
        [("Dernière valeur", dict(gras=True)), (" : hash capteur:last:{num} pour F8", {})],
        [("GEOSEARCH", dict(gras=True)), (f" : {v(d, 'demo.m8_cache.geosearch.mediane_ms', 2, 'ms')} pour un rayon de "
                                           f"{v(d, 'demo.m8_cache.geosearch.rayon_km')} km", {})],
        [("Pub/sub", dict(gras=True)), (" : alertes poussées vers F8 par SSE", {})]], taille=18, puces=True, espace=8)
    b = boite(s, 8.3, 1.75, 4.45, 4.85, fond=FOND, rayon=0.05)
    b.text_frame.margin_left = b.text_frame.margin_right = Inches(0.2)
    b.text_frame.margin_top = Inches(0.15)
    ecrire(b.text_frame, [
        [("Qdrant, collection phenologie", dict(gras=True, couleur=VERT))],
        [(f"{v(d, 'demo.m8_cache.qdrant.points')} profils de 36 composites NDVI (septembre à août)", {})],
        [("Distance euclidienne : ", dict(gras=True)), ("le cosinus ignore l'amplitude, qui distingue l'olivier, vert "
                                                       "toute l'année, de la céréale qui monte puis sèche.", {})],
        [("Contrôle de culture : ", dict(gras=True)), (controle_court(d), {})]],
          16, ENCRE, interligne=1.05, espace=10)


def d_application(deck, d):
    routes = get(d, "pile.routes", {})
    verifie = get(d, "verif.verifie_le")
    if not verifie:
        MANQUANTS.append("verif.verifie_le")
    s = deck.diapo("AgriParcelles affiche capteurs, séries, profils et cartes krigées sans changer de pile client", (
        "Tout cela se voit dans AgriParcelles, sans framework : Flask, JavaScript et Leaflet. Au clic sur une parcelle, "
        "F8 montre les quatre dernières valeurs et la courbe des 24 heures, et la parcelle change de couleur quand une "
        "alerte arrive par SSE. F9 superpose le NDVI et la LST à la moyenne de la culture. F10 surligne les 10 "
        "parcelles les plus proches. F12 fait défiler les cartes krigées mensuelles, avec la portée de chaque mois."
        + ("\nLes fonctions F1 à F7 passent leurs tests de non-régression sur l'état livré." if verifie else "")),
        source="Mesures : scripts/mesures_pile.py (pile démarrée, 20 appels par route) ; scripts/verifier_province.py, "
               "scripts/verifier_application.py")
    capture = L.OUT / "captures" / "01_f8_capteurs.png"
    if capture.exists():
        pic = image(s, capture, MG, 1.65, w=7.6, description="Capture d'AgriParcelles : panneau F8 et carte krigée F12")
        pic.line.color.rgb = rgb(FILET)
        pic.line.width = Pt(0.75)
        zone(s, MG, 1.65 + pic.height / 914400 + 0.08, 7.6, 0.3, "Capture de la pile démarrée, parcelle Z6-0042 "
             "(scripts/captures.py)", taille=12, couleur=GRIS, espace=0)
    else:
        MANQUANTS.append("Livrables/captures/01_f8_capteurs.png")
    lignes = []
    for nom, route in (("F8 capteurs", "F8 /api/capteurs/<num>"), ("F9 séries", "F9 /api/series/<num>"),
                       ("F10 similaires", "F10 /api/similaires/<num>"), ("F12 cartes", "F12 /api/krigeage/Z6/2026-10")):
        r = routes.get(route, {})
        lignes.append([nom, fr(r.get("mediane_ms"), 1, "ms") if r.get("mediane_ms") is not None else "n. m."])
    fin = tableau(s, 8.55, 1.65, [2.5, 1.7], ["Route", "Médiane"], lignes, taille=18, num=(1,), hauteur=0.5)
    recette = get(d, "routes", {})
    if not recette.get("controles"):
        MANQUANTS.append("routes.controles")
    zone(s, 8.55, fin + 0.3, 4.2, 2.2, ["F11 : non livrée (spécialisation C)",
                                        "F1 à F7 : sans régression" if verifie else "F1 à F7 : non vérifiées",
                                        f"{recette['reussis']} requêtes sur {recette['controles']} conformes, "
                                        f"{recette['routes_couvertes']} routes" if recette.get("controles")
                                        else "Recette HTTP : n. m."],
         taille=16, couleur=GRIS, puces=True)


def d_demo(deck, d):
    lat = get(d, "panne.resume.latence_max_pendant_panne_ms")
    s = deck.diapo("Démonstration en direct : cinq gestes, cinq résultats attendus", (
        "Voici le déroulé de la démonstration.\n"
        "Un : on arrête un broker en pleine production. Pendant le changement de leaders, la production attend"
        + (f" ({fr(lat / 1000, 0)} secondes à la répétition)" if isinstance(lat, (int, float)) else "")
        + ", puis reprend sans erreur ; à la relecture de la répétition : "
        f"{accord(get(d, 'panne.resume.manquants'), 'message perdu', 'messages perdus')}.\n"
        "Deux : on lance le scénario froid. Le script prend Z6-0042, ou une autre parcelle si Z6-0042 a eu des "
        "minutes froides dans les six dernières heures ; l'alerte doit être visible sur la carte en moins de "
        "10 secondes.\n"
        "Trois : on appelle F6 deux fois de suite, ce qui donne MISS puis HIT.\n"
        "Quatre : on affiche les parcelles similaires de Z6-0042.\n"
        "Cinq : on lance l'animation F12 sur l'année 2026.\n"
        "Chaque commande est dans JOURNAL.md, avec le temps mesuré pendant la répétition."), sombre=True)
    appels = get(d, "demo.m8_cache.f6_ndvi.appels") or []
    miss = next((a for a in appels if a.get("x_cache") == "MISS"), None)
    hit = next((a for a in appels if a.get("x_cache") == "HIT"), None)
    gestes = [(f"Arrêt de {get(d, 'panne.broker_arrete') or 'kafka3'} pendant la production",
               f"répétition : {accord(get(d, 'panne.resume.manquants'), 'perte')} à {v(d, 'panne.cadence')} msg/s"),
              ("Scénario froid (parcelle sans froid récent)",f"répétition : alerte en {v(d, 'demo.m3_gel.sse_apres_envoi_s', 1, 's')}"),
              ("F6 appelée deux fois", f"répétition : MISS {L.duree_ms(miss['client_ms'])}, HIT Valkey "
               f"{L.duree_ms(hit['client_ms'])}" if miss and hit else "MISS puis HIT Valkey"),
              ("Parcelles similaires (F10)", "10 voisins surlignés"),
              ("Animation des cartes krigées (F12)", "portée affichée par mois")]
    for i, (geste, attendu) in enumerate(gestes):
        y = 1.75 + i * 0.95
        zone(s, MG, y, 0.6, 0.7, str(i + 1), taille=22, gras=True, couleur=PALE, ancre=MSO_ANCHOR.MIDDLE, espace=0)
        zone(s, MG + 0.7, y, 6.3, 0.7, [[(geste, dict(gras=True))], [(attendu, dict(taille=16, couleur=PALE))]],
             taille=20, couleur=BLANC, ancre=MSO_ANCHOR.MIDDLE, espace=0, interligne=1.0)
    photo(s, "sidi_ghiat_champ.jpg", 8.1, 1.65, W - 8.1 - MG, 4.7, "Vergers de Sidi Ghiat, plaine du Haouz")
    zone(s, 8.1, 6.45, W - 8.1 - MG, 0.4, "Photo : Sidi Ghiat, plaine du Haouz ; Moroccan73, Wikimedia Commons, "
         "CC BY-SA 4.0", taille=11, couleur=PALE, espace=0)


def d_conclusions(deck, d):
    variantes = get(d, "m4.octobre_2026.variantes") or []
    perdus = get(d, "panne.resume.manquants")
    s = deck.diapo("Conclusions", (
        "Pour conclure, trois points.\n"
        "Un : chaque store est choisi pour une requête, et num_parcelle les relie tous.\n"
        f"Deux : le flux {'tient la charge et la panne' if perdus == 0 else 'tient la charge'}. Il passe "
        f"{v(d, 'defauts.debit_msg_s')} messages par seconde au rejeu, "
        f"{'ne perd aucun message' if perdus == 0 else 'perd ' + accord(perdus, 'message')} à l'arrêt d'un broker et "
        f"affiche l'alerte de gel en {v(d, 'demo.m3_gel.sse_apres_envoi_s', 1, 'secondes')}.\n"
        f"Trois : M4 passe d'un seul krigeage à {v(d, 'lac.geostat.modeles')} modèles, et retrouve octobre 2026 à "
        "l'identique.\n"
        "Les limites sont connues : un seul poste, donc une réplication effective de 1 pour HDFS et Cassandra ; "
        "85 parcelles sans culture ; des capteurs simulés."), sombre=True)
    points = [
        [("Un store par motif d'accès, ", dict(gras=True)), ("num_parcelle comme clé commune", {})],
        [(f"{v(d, 'defauts.debit_msg_s')} msg/s, {accord(perdus, 'perte')}, alerte en "
          f"{v(d, 'demo.m3_gel.sse_apres_envoi_s', 1, 's')} : ", dict(gras=True)),
         ("le flux tient la charge et la panne" if perdus == 0 else "le flux tient la charge", {})],
        [(f"{v(d, 'lac.geostat.modeles')} modèles de variogramme, ", dict(gras=True)),
         (f"octobre 2026 identique à la géostatistique finale ({sum(x['conforme'] for x in variantes)} variantes sur "
          f"{len(variantes)})", {})],
        [("Limites : ", dict(gras=True)), ("un seul poste (réplication effective 1), 85 parcelles sans culture, "
                                           "capteurs simulés", {})]]
    zone(s, MG, 1.65, 7.3, 4.6, points, taille=22, couleur=BLANC, puces=True, espace=16)
    zone(s, MG, 6.25, 7.3, 0.4, "Groupe 8, Youssef Sabri et Idriss Lemnouni : place aux questions", taille=16, couleur=PALE,
         espace=0)
    photo(s, "oliviers_troncs.jpg", 8.4, 0, W - 8.4, H, "Troncs de vieux oliviers à Ouirgane, Al Haouz")
    zone(s, MG, H - 0.55, 7.3, 0.35, "Photo : vieux oliviers, Ouirgane ; Timothy A. Gonsalves, Wikimedia Commons, "
         "CC BY-SA 4.0", taille=11, couleur=PALE, espace=0)


def d_references(deck, d):
    s = deck.diapo("Références", (
        "Diapositive de références : sources des données, géostatistique finale, logiciels et crédits "
        "photographiques. À ne pas présenter, elle reste pour la lecture du support."))
    zone(s, MG, 1.6, W - 2 * MG, 5.2, [
        "Cahier des charges, projet fédérateur Big Data & NoSQL : extension AgriParcelles (AgriData Lake)",
        "Application AgriParcelles finale du groupe 8 : parcelles, géostatistique à 12 variantes, rasters de F7",
        "MOD11A2 v061 (MODIS Terra) et VNP21A2 v002 (VIIRS S-NPP), NASA LP DAAC, via l'ORNL DAAC",
        "Sentinel-2 L2A, ESA Copernicus, collection sentinel-2-l2a de Microsoft Planetary Computer",
        "Muñoz-Sabater et al. (2021), ERA5-Land, Earth System Science Data 13 ; API historique Open-Meteo",
        "FAO, Global Administrative Unit Layers (GAUL) 2025, niveau 2 : province d'Al Haouz",
        "Kafka 3.9, Spark 3.5.6, Hadoop 3.4.2, Cassandra 5.0, TimescaleDB 2.17 + PostGIS 3.5, Valkey 8, Qdrant 1.15",
        "Photos Wikimedia Commons : T. A. Gonsalves (CC BY-SA 4.0), Moroccan73 (CC BY-SA 4.0), "
        "UBC Micrometeorology (CC BY 2.0)",
        "Rapport, note de dimensionnement et scripts de mesure : dossier Livrables/ et scripts/ du projet"],
         taille=16, puces=True, espace=8)


def d_annexe_workflow(deck, d):
    s = deck.diapo("Annexe : trois flux alimentent les bases, et l'API Flask les lit pour les pages / et /haouz", (
        "Annexe pour les questions sur le parcours d'une donnée. Le schéma se lit de gauche à droite : sources, "
        "ingestion, traitement, lac, bases de service, API Flask, pages. En rouge, les mesures du simulateur passent "
        "par Kafka et le flux Spark jusqu'à F8. En bleu-vert, les lots satellite passent par HDFS et les jobs Spark "
        "jusqu'à F9, F10 et F12. En violet, les écritures de F5 repartent vers Kafka par l'outbox. En gris, l'API lit "
        "les bases et répond aux pages."),
        source="Rouge : flux capteurs ; bleu-vert : lots satellite et ERA5-Land ; violet : référentiel et F5 ; "
               "gris : lectures de l'API (scripts/schema_workflow.py)")
    flux, ratio = schema_workflow()
    haut, bas = 1.5, H - 0.58          # sous le titre, au-dessus de la ligne de source
    w = min(W - 2 * MG, (bas - haut) * ratio)
    image(s, flux, (W - w) / 2, haut, w, w / ratio, "Workflow de l'application : sources, ingestion Kafka et HDFS, "
          "traitements Spark, lac, bases de service, API Flask et pages / et /haouz ; un trait de couleur par flux.")


def d_annexe_volumes(deck, d):
    vol = get(d, "demo.volumes", {})
    tl = vol.get("timescale_lignes", {})
    s = deck.diapo("Annexe : les volumes mesurés confirment les ordres de grandeur du cahier des charges", (
        "Annexe pour les questions sur le dimensionnement. Les volumes théoriques sont recalculés avec nos hypothèses, "
        "puis comparés à ce que contient la pile. La note de dimensionnement donne le détail : partitionnement, "
        "réplication, TTL et rétention."),
        source="Note de dimensionnement (Livrables/Note_dimensionnement_Z6.pdf) ; scripts/demo_mesures.py volumes")
    lignes = [["Messages capteurs, 30 j", fr(4 * 100 * 1440 * 30), v(d, "defauts.messages")],
              ["Brut Cassandra (lignes)", f"{fr(4 * 100 * 1440 * 90)} à 90 j", v(d, "demo.volumes.cassandra.lignes")],
              ["capteurs_5min (TimescaleDB)", "115 200 par jour", fr(tl.get("capteurs_5min"))],
              ["Pixels NDVI (bronze)", "≈ 17,4 M", v(d, "lac.ndvi.bronze_lignes")],
              ["ERA5-Land horaire", "≈ 0,62 M", fr(tl.get("meteo_horaire"))],
              ["Modèles de variogramme (M4)", "≈ 1 650", v(d, "lac.geostat.modeles")],
              ["Total ingéré", "≥ 30 M", L.millions(vol["enregistrements_ingeres"], 2) if vol.get("enregistrements_ingeres") else "n. m."]]
    tableau(s, MG, 1.65, [5.4, 3.3, 3.3], ["Données", "Théorique", "Mesuré"], lignes, taille=18, num=(1, 2),
            hauteur=0.55, accent=len(lignes) - 1)


def duree_ms(ms):
    """Durée lisible : 42 673 ms s'écrit « 42,7 s », comme dans le titre de la diapositive 11."""
    if ms is None:
        return "n. m."
    return fr(ms / 1000, 1, "s") if ms >= 1000 else fr(ms, 0, "ms")


def d_annexe_perf(deck, d):
    appels = get(d, "demo.m8_cache.f6_ndvi.appels") or [{}, {}]
    s = deck.diapo("Annexe : toutes les démonstrations sont chronométrées et rejouables", (
        "Annexe pour les questions sur les performances. Chaque ligne se rejoue avec scripts/demo_mesures.py et "
        "s'enregistre dans data/gold/demo_mesures.json."),
        source="scripts/demo_mesures.py tout ; scripts/demo_panne.py ; scripts/lac.py --benchmark")
    lignes = [["M1", "rejeu de 30 jours", f"{v(d, 'defauts.debit_msg_s')} msg/s"],
              ["M1", "arrêt d'un broker", f"{accord(get(d, 'panne.resume.manquants'), 'perte')}, "
                                         f"{accord(get(d, 'panne.resume.doublons'), 'doublon')}"],
              ["M2", "LST d'octobre, CSV puis Parquet", f"× {fr(L.gain_parquet(d, 'LST octobre 2026'), 1)}"],
              ["M3", "alerte de gel dans le navigateur", v(d, "demo.m3_gel.sse_apres_envoi_s", 1, "s")],
              ["M4", "modèles de variogramme ajustés", f"{v(d, 'lac.geostat.modeles')} en {v(d, 'lac.geostat.duree_s', 0, 's')}"],
              ["M5", "Cassandra, 24 h d'une parcelle", v(d, "demo.m5_cassandra.mediane_ms", 1, "ms")],
              ["M8", "F6 sans puis avec cache", duree_ms(appels[0].get("client_ms")) + " → "
               + duree_ms(appels[-1].get("client_ms"))],
              ["M8", "Qdrant, 10 voisins", v(d, "demo.m8_cache.qdrant.mediane_ms", 1, "ms")]]
    tableau(s, MG, 1.65, [1.3, 6.2, 4.5], ["Module", "Démonstration", "Mesure"], lignes, taille=18, num=(2,),
            hauteur=0.55)


def main():
    global SORTIE
    parser = argparse.ArgumentParser(description="Support de soutenance, importable dans Canva.")
    parser.add_argument("--sortie", type=Path, default=SORTIE,
                        help="autre fichier de sortie, par exemple quand le support est ouvert dans PowerPoint")
    SORTIE = parser.parse_args().sortie.resolve()
    d = L.donnees()
    deck = Deck()
    ordre = (d_titre, d_demande, d_zone, d_parcelles, d_architecture, d_kafka, d_lac, d_flux, d_qualite, d_m4_octobre,
             d_m4_saison, d_series, d_service, d_application, d_demo, d_conclusions, d_references, d_annexe_workflow,
             d_annexe_volumes, d_annexe_perf)
    deck.numeros = {f.__name__: i for i, f in enumerate(ordre, 1)}
    for construire in ordre:
        construire(deck, d)
    deck.enregistrer()
    # exposé de 10 minutes : de la diapositive de titre aux conclusions, sans celle qui accompagne la démonstration
    fin, demo = deck.numeros["d_conclusions"], deck.numeros["d_demo"]
    expose = sum(n for i, n in enumerate(deck.mots, 1) if i <= fin and i != demo)
    print(f"{SORTIE.name} : {deck.numero} diapositives ; mots à dire par diapositive : {deck.mots} ; "
          f"exposé : {expose} mots, {expose / 130:.1f} min à 130 mots/min")
    print(f"valeurs manquantes : {len(MANQUANTS)} {sorted(set(MANQUANTS))[:12]}")


if __name__ == "__main__":
    main()
