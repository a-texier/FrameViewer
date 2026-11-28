# -*- coding: utf-8 -*-
#### Aurelien Texier
#### Date : 2026-10-11
#### Obj  : onglet Plugins : cartes, entrees, cases, modele de plugin overlay
"""Onglet Plugins (modele v2) : segments Plugin Code / Plugin Graphe (memes
onglets que les boutons standards), cartes de plugin depliables, entrees
nommees (variables Python) avec drag-and-drop, jeux d'entrees (contrats) qui
s'empilent -- un nouveau jeu vide apparait automatiquement des que le
precedent est rempli, chaque jeu rempli a un oeil (afficher/masquer) et peut
etre supprime, chaque fichier peut etre retire individuellement.

L'etat vit sur MainWindow (`_plugin_state`, persiste en QSettings) ; ce module
est la vue + les intentions, il appelle des methodes de MainWindow pour muter
l'etat, rafraichir l'affichage et ouvrir les editeurs."""

import os

import cv2
from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt

from frameviewer.ui.i18n import set_ui_text, ui_text


# ---------------------------------------------------------------------------
# Gabarit d'un nouveau plugin code : autonome et commente. Les entrees
# declarees deviennent des attributs self.<nom> (chemin depose, ou None),
# positionnes par le viewer avant chaque rendu -- le plugin ouvre le fichier
# lui-meme avec le module standard `csv`. Rien n'est cache dans la classe mere.
# ---------------------------------------------------------------------------
_CODE_TEMPLATE = '''# -*- coding: utf-8 -*-
"""{name} -- plugin overlay code (modele v2, autonome).

Ce plugin dessine un overlay transparent (BGRA) par-dessus l'image affichee.
Il recoit le numero de frame courant et lit SES fichiers d'entree, dont le
CHEMIN est fourni automatiquement par le viewer (glisser-deposer dans l'onglet
Plugins). Chaque entree declaree devient un attribut du meme nom :
{inputs_doc}

Le viewer positionne ces attributs AVANT chaque appel de render_overlay (un
attribut vaut None tant qu'aucun fichier n'est depose). On ne recoit que le
chemin : c'est le plugin qui ouvre et interprete le fichier (ici avec le
module standard `csv`, mais pandas/openpyxl/... conviennent aussi).

=== HOOKS de FrameViewerPlugin (surcharge uniquement ce dont tu as besoin) ===
  on_load(self, api) / on_unload(self, api)          : cycle de vie
  overlay_elements(self, api) -> [(cle, libelle)]    : cases On/Off
                     (cle, libelle, parent, (b, g, r)) : sous-case + pastille
  render_overlay(self, api, frame_idx, size) -> BGRA (H,W,4) | None
      (RENDER_MODE = "frame" : renvoie l'image finale BGR (H,W,3) a afficher)
  render_panel(self, api, frame_idx, size)   -> ndarray | None  (image dans la carte)
  on_view_hover(self, api, frame_idx, x, y)          : souris, coords IMAGE
  on_view_click(self, api, frame_idx, x, y)          : clic, coords IMAGE
  on_view_key(self, api, frame_idx, key, text) -> bool  : touche (si libre ; True=traitee)
  get_overlays(self, api, frame_idx) -> [dict au schema SIDECAR]    (ancien modele)
  render_patch(self, api, frame_idx, size) -> BGR | None        (vignette coin ; self.corner/self.margin)
  build_panel(self, api) -> QWidget | None                      (dock, via api.add_dock)
  menu_actions(self, api) -> [(libelle, callback)]
  accepts_drop(self, api, path) -> bool  /  on_drop(self, api, path)

=== api (PluginAPI) : outils fournis a chaque hook ===========================
  Frontend : api.element_enabled(cle, default=True), api.refresh_elements(),
             api.request_repaint(),
             api.status(msg), api.log(msg)
  Frame    : api.frame_count(), api.current_frame_index(), api.image_size(),
             api.raw_frame(idx=None), api.displayed_frame(idx=None), api.source_name()
  Annot    : api.ver_boxes(frame_idx=None), api.sidecar_graphs(frame_idx=None)
  Fichier  : api.plugin_dir(), api.read_csv_dict(path, **kw),
             api.map_csv_columns(csv_path, roles, optional_roles=, remember_key=, title=)
  UI       : api.add_dock(widget, title, area), api.add_menu_action(label, cb)
  Entrees  : self.<nom> (recommande) ; api.input(nom)/api.inputs()/api.attached_csvs() (back-compat)
  Libs ext : api.external_import(module, site_packages) / api.run_external(py_exe, code)
             -> tirer pandas & co d'un env conda/venv (l'exe reste minimal)

Interactif : render_overlay DESSINE depuis un etat ; on_view_hover/click METTENT
A JOUR l'etat puis api.request_repaint() force le redessin (sans lui, rien ne
bouge tant que la frame ne change pas). Reference complete : plugins/PLUGIN_API.md.

Options de rendu (attributs de classe, valeurs par defaut en tete de la
classe ci-dessous) : RENDER_MODE, RENDER_CACHE / RENDER_PREFETCH (rendu pur ->
cache et pre-rendu en fond), RENDER_PREFETCH_BEFORE / _AFTER (fenetre propre),
RENDER_CACHE_MB (memoire du plugin), OVERLAY_IN_ROI (dessins dans la vue ROI).
"""
import os
import csv

import cv2
import numpy as np

from frameviewer.plugins.api import FrameViewerPlugin


# === Libs externes (pandas & co, PAS dans l'exe minimal) : procedure ========
#   Besoin d'une lib externe ?
#     +-- essaie : api.external_import("lib", chemin_site_packages)
#     |     +-- ca marche ? -> FINI (cas normal, ex. pandas chez toi)
#     |     +-- crash "numpy ... failed to import" (la lib veut un autre numpy
#     |         que celui du bundle) ? -> passe a la methode B ci-dessous
#   Choisis TON env (rien n'est impose par l'exe). En mode source, pandas est
#   deja importable -> chemin vide OK.
#   Methode A (meme process ; partage le numpy de l'exe -> versions compatibles) :
#     pd = api.external_import("pandas", r"C:/.../mon_env/Lib/site-packages")
#     rows = pd.read_csv(self.mon_csv, sep=";").to_dict("records")
#   Methode B (sous-process isole ; numpy propre, n'importe quelle version) :
#     out = api.run_external(r"C:/.../mon_env/python.exe",
#         "import json,pandas as pd;"
#         "print(json.dumps(pd.read_csv('f.csv',sep=';').to_dict('records')))")
#     import json; rows = json.loads(out)
# ============================================================================


class {cls}(FrameViewerPlugin):
    name = "{slug}"
    description = "{name}"

    # --- options de rendu (toutes facultatives) ---------------------------
    # Les valeurs ci-dessous sont celles par defaut : les garder ne change
    # rien. Detail : plugin_cache_prefetch.md et plugins/PLUGIN_API.md.
    #
    # Ce que renvoie render_overlay : "overlay" = calque BGRA (H, W, 4)
    # compose sur l'image ; "frame" = image finale BGR (H, W, 3) affichee
    # telle quelle (le plugin peut modifier toute l'image).
    RENDER_MODE = "overlay"
    # True : FrameViewer garde chaque rendu et le resert quand la meme frame
    # revient. Rendu "pur" exige : memes entrees -> meme image, sans effet de
    # bord (pas de compteur, pas d'ecriture de fichier).
    RENDER_CACHE = False
    # True : cache + rendu en tache de fond des frames avant / apres la
    # courante (inclut RENDER_CACHE). Rendu pur ET sans Qt : ni widget, ni
    # api.status ; le slot d'un widget recopie sa valeur dans un attribut puis
    # appelle api.request_repaint().
    RENDER_PREFETCH = False
    # Fenetre propre du pre-rendu, en frames avant / apres la courante.
    # None : reglages de Parametres > Rendu des plugins (0 a 50). Le plugin
    # peut depasser 50. Utilise si "Fenetre et memoire" = "Selon le plugin".
    RENDER_PREFETCH_BEFORE = None
    RENDER_PREFETCH_AFTER = None
    # Memoire maximale des rendus en cache de ce plugin, en Mo (les plus
    # anciens partent au-dela). None : seule la limite commune de 768 Mo.
    RENDER_CACHE_MB = None
    # True : les dessins du plugin apparaissent aussi dans la vue ROI
    # (Parametres > "Dessins plugin dans la ROI" peut forcer Toujours / Jamais).
    OVERLAY_IN_ROI = False

    def on_load(self, api):
        # Entrees : renseignees par le viewer avant chaque rendu avec le chemin
        # du fichier depose (ou None tant qu'aucun fichier n'est fourni).
{inputs_init}
        self._cache = None   # (signature_fichier -> lignes) pour ne pas relire a chaque frame
        self._hover = None   # etat interactif (voir le stub on_view_hover plus bas)
        # --- lib externe (optionnel) : l'exe reste minimal ; tu tires une lib
        # d'un env Python EXTERIEUR que TU choisis (rien n'est impose par l'exe).
        # A) meme processus (append sys.path : le numpy de l'exe reste
        #    prioritaire -> pas de 2e numpy, ok si la lib accepte ce numpy) :
        # try:
        #     self._pd = api.external_import("pandas", r"C:/.../mon_env/Lib/site-packages")
        # except Exception as e:
        #     self._pd = None; api.log(f"lib externe indispo: {e}")
        # B) isolation TOTALE (la lib tourne avec SON numpy, aucun contact avec
        #    l'exe -> n'importe quelle version) -> sous-process, echange stdout :
        #     txt = api.run_external(r"C:/.../mon_env/python.exe",
        #                            "import json,pandas as pd; ...; print(json.dumps(res))")

    def overlay_elements(self, api):
        # (cle, libelle) : une case On/Off par element dessine, affichee sous
        # la carte du plugin. render_overlay lit leur etat via api.element_enabled.
        return [("main", "Affichage principal")]

    def render_overlay(self, api, frame_idx, size):
        # size = (largeur, hauteur) de l'image affichee ; frame_idx est 0-based.
        rows = self._load_rows()
        if not rows:
            return None
        w, h = int(size[0]), int(size[1])
        canvas = np.zeros((h, w, 4), np.uint8)   # BGRA transparent, plein cadre
        drew = False
        if api.element_enabled("main"):
            # TODO : filtrer `rows` sur frame_idx puis dessiner en cv2, ex. :
            #   cv2.rectangle(canvas, (x1, y1), (x2, y2), (0, 255, 0, 255), 1)
            #   drew = True
            pass
        return canvas if drew else None

    def _load_rows(self):
        """Ouvre le fichier d'entree avec le module csv standard et met le
        resultat en cache tant que le chemin et la date de modification ne
        changent pas. A adapter au format reel (delimiteur, colonnes)."""
        path = {first_input}
        if not path or not os.path.isfile(path):
            return []
        sig = (path, os.path.getmtime(path))
        if self._cache is not None and self._cache[0] == sig:
            return self._cache[1]
        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            # CSV separe par des ';' -> csv.DictReader(f, delimiter=";")
            rows = list(csv.DictReader(f))
        self._cache = (sig, rows)
        return rows

    # === Hooks optionnels : decommente pour surcharger =======================
    # def on_view_hover(self, api, frame_idx, x, y):
    #     # x, y en coords IMAGE. Memorise un etat puis redessine SI il change.
    #     new = None   # ex. index de l'element sous le curseur
    #     if new != self._hover:
    #         self._hover = new
    #         api.request_repaint()   # -> render_overlay est rappele et relit self._hover
    #
    # def on_view_click(self, api, frame_idx, x, y):
    #     # clic sur l'image (coords IMAGE) : poser une selection persistante.
    #     pass
    #
    # def on_view_key(self, api, frame_idx, key, text):
    #     # binding sur touche (si l'appli ne l'utilise pas). text = caractere.
    #     # Renvoyer True quand la touche est traitee.
    #     return False
    #
    # def render_panel(self, api, frame_idx, size):
    #     # Image (BGR/BGRA) affichee DANS la carte du plugin. None = aucune zone.
    #     return None
    #
    # def on_unload(self, api):
    #     # Appele avant un rechargement : liberer d'eventuelles ressources.
    #     pass


PLUGIN = {cls}
'''


def _input_names(inputs):
    """Normalise une liste d'entrees (chaines ou dicts) en noms de variables."""
    out = []
    for it in inputs or []:
        name = (it if isinstance(it, str) else str(it.get("name", ""))).strip()
        if name and name not in out:
            out.append(name)
    return out


def write_code_plugin_template(folder, slug, name, inputs):
    """Genere folder/plugin.py a partir des entrees declarees (assistant)."""
    cls = "".join(p.capitalize() for p in slug.split("_")) + "Plugin"
    names = _input_names(inputs)
    doc = "\n".join(f"  - self.{n}" for n in names) or "  (aucune entree fichier declaree)"
    init = "\n".join(f"        self.{n} = None" for n in names) or "        pass"
    first = f"self.{names[0]}" if names else "None"
    content = (
        _CODE_TEMPLATE.replace("{cls}", cls)
        .replace("{slug}", slug)
        .replace("{name}", name)
        .replace("{inputs_doc}", doc)
        .replace("{inputs_init}", init)
        .replace("{first_input}", first)
    )
    with open(os.path.join(folder, "plugin.py"), "w", encoding="utf-8") as f:
        f.write(content)


def _is_identifier(text):
    return text.isidentifier()


def _hint(text):
    """Explication courte sous un champ de l'assistant."""
    lbl = QtWidgets.QLabel(text)
    lbl.setWordWrap(True)
    lbl.setStyleSheet("color:#9ab; font-size:11px;")
    return lbl


class CodePluginWizard(QtWidgets.QDialog):
    """Assistant de creation d'un plugin code : nom lisible, groupe optionnel,
    entree frame, et N entrees fichiers designees par un NOM DE VARIABLE
    (identifiant Python). Chaque entree deviendra self.<nom> dans le code
    genere."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Nouveau plugin code")
        self.resize(500, 560)
        lay = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()
        self._name = QtWidgets.QLineEdit()
        self._name.setPlaceholderText("ex. BBox Viewer")
        form.addRow("Nom du plugin :", self._name)
        self._group = QtWidgets.QLineEdit()
        self._group.setPlaceholderText("optionnel, ex. Mesures")
        form.addRow("Groupe :", self._group)
        form.addRow(
            "",
            _hint(
                "Range le plugin dans un bloc repliable du panneau, avec les "
                "autres plugins du même groupe. Vide = plugin seul dans la "
                "liste. Modifiable ensuite dans manifest.json, à côté de "
                'plugin.py (clé "group").'
            ),
        )
        self._frame = QtWidgets.QLineEdit("Current Frame")
        form.addRow("Entrée frame courante :", self._frame)
        form.addRow(
            "",
            _hint(
                "Libellé de l'image courante, affiché dans la carte du plugin. "
                "Rien à déposer : le viewer fournit lui-même le numéro de frame "
                "au plugin (frame_idx dans render_overlay). Mettez le nom que "
                "vos données donnent à l'indice d'image (ex. NumImage), sinon "
                "gardez Current Frame."
            ),
        )
        lay.addLayout(form)
        lay.addWidget(
            QtWidgets.QLabel("Entrées fichiers -- une variable par fichier à glisser-déposer.")
        )
        lay.addWidget(
            _hint(
                "Le nom doit être un identifiant Python (ex. csv_plots). Quand on "
                "dépose un fichier sur cette entrée, le plugin reçoit son CHEMIN "
                "complet dans self.<nom> (une chaîne, ou None si rien n'est "
                "déposé) : à vous de l'ouvrir, par ex. open(self.csv_plots)."
            )
        )
        self._list = QtWidgets.QListWidget()
        lay.addWidget(self._list, 1)
        row = QtWidgets.QHBoxLayout()
        add = QtWidgets.QPushButton("+ Ajouter une entrée")
        add.clicked.connect(self._add)
        row.addWidget(add)
        rm = QtWidgets.QPushButton("Retirer")
        rm.clicked.connect(self._remove)
        row.addWidget(rm)
        row.addStretch(1)
        lay.addLayout(row)
        self._list.addItem("csv_data")
        btns = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel
        )
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

    def _add(self):
        name, ok = QtWidgets.QInputDialog.getText(
            self, "Nouvelle entrée", "Nom de variable (identifiant Python) :"
        )
        name = name.strip()
        if not ok or not name:
            return
        if not _is_identifier(name):
            QtWidgets.QMessageBox.warning(
                self, "Nouvelle entrée", f"« {name} » n'est pas un identifiant Python valide."
            )
            return
        self._list.addItem(name)

    def _remove(self):
        r = self._list.currentRow()
        if r >= 0:
            self._list.takeItem(r)

    def result_values(self):
        names = []
        for i in range(self._list.count()):
            n = self._list.item(i).text().strip()
            if n and _is_identifier(n) and n not in names:
                names.append(n)
        return (
            self._name.text(),
            self._frame.text(),
            [{"name": n} for n in names],
            self._group.text().strip(),
        )


def _eye_icon(open_eye):
    """Icone d'oeil dessinee (ouvert/barre) -- pas d'emoji."""
    pm = QtGui.QPixmap(18, 18)
    pm.fill(Qt.transparent)
    p = QtGui.QPainter(pm)
    p.setRenderHint(QtGui.QPainter.Antialiasing, True)
    col = QtGui.QColor("#cdd6e0") if open_eye else QtGui.QColor("#7c8794")
    pen = QtGui.QPen(col)
    pen.setWidthF(1.4)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    path = QtGui.QPainterPath()
    path.moveTo(2, 9)
    path.quadTo(9, 2.5, 16, 9)
    path.quadTo(9, 15.5, 2, 9)
    p.drawPath(path)
    if open_eye:
        p.setBrush(col)
        p.drawEllipse(QtCore.QPointF(9, 9), 2.3, 2.3)
    else:
        p.drawLine(3, 15, 15, 3)  # barre = masque
    p.end()
    return QtGui.QIcon(pm)


def _icon_from(draw_fn):
    """Fabrique une QIcon 18x18 dessinee (pas d'emoji) via `draw_fn(painter)`."""
    pm = QtGui.QPixmap(18, 18)
    pm.fill(Qt.transparent)
    p = QtGui.QPainter(pm)
    p.setRenderHint(QtGui.QPainter.Antialiasing, True)
    pen = QtGui.QPen(QtGui.QColor("#cdd6e0"))
    pen.setWidthF(1.4)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    draw_fn(p)
    p.end()
    return QtGui.QIcon(pm)


def _draft_icon():
    def d(p):
        # feuille avec coin plie
        poly = QtGui.QPolygonF(
            [QtCore.QPointF(*pt) for pt in [(4, 2), (11, 2), (14, 5), (14, 16), (4, 16)]]
        )
        p.drawPolygon(poly)
        p.drawLine(11, 2, 11, 5)  # pli
        p.drawLine(11, 5, 14, 5)
        p.drawLine(6, 9, 12, 9)  # lignes de texte
        p.drawLine(6, 11, 12, 11)
        p.drawLine(6, 13, 10, 13)

    return _icon_from(d)


def _folder_icon():
    def d(p):
        poly = QtGui.QPolygonF(
            [QtCore.QPointF(*pt) for pt in [(2, 14), (2, 6), (7, 6), (9, 8), (16, 8), (16, 14)]]
        )
        p.drawPolygon(poly)

    return _icon_from(d)


def _trash_icon():
    def d(p):
        p.drawLine(3, 5, 15, 5)  # couvercle
        p.drawLine(7, 5, 7, 3)  # anse
        p.drawLine(7, 3, 11, 3)
        p.drawLine(11, 3, 11, 5)
        p.drawLine(5, 5, 6, 15)  # corps (trapeze)
        p.drawLine(13, 5, 12, 15)
        p.drawLine(6, 15, 12, 15)
        p.drawLine(9, 7, 9, 13)  # stries

    return _icon_from(d)


def _bgr_to_qpix(img, max_w=320, max_h=120):
    """ndarray BGR/BGRA -> QPixmap borne (pour l'apercu render_panel)."""
    if img is None or getattr(img, "size", 0) == 0:
        return None
    if img.ndim == 3 and img.shape[2] == 4:
        img = cv2.cvtColor(img, cv2.COLOR_BGRA2BGR)
    elif img.ndim == 2:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    h, w = img.shape[:2]
    rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
    qimg = QtGui.QImage(rgb.data, w, h, 3 * w, QtGui.QImage.Format_RGB888).copy()
    pix = QtGui.QPixmap.fromImage(qimg)
    if w > max_w or h > max_h:
        pix = pix.scaled(max_w, max_h, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    return pix


class InputDropZone(QtWidgets.QFrame):
    """Zone d'une entree : nom + zone drag-and-drop. Vide = grisee ; fichier
    associe = bordure verte + chemin. Parcourir/effacer. Le fichier appartient
    au JEU d'entrees (contrat) courant du plugin."""

    fileChanged = QtCore.Signal(str, str)  # (nom_entree, chemin | "")
    deleteRequested = QtCore.Signal(str)  # (nom_entree) : supprimer l'entree declaree

    def __init__(self, name, path, parent=None):
        super().__init__(parent)
        self._name = name
        self.setObjectName(f"plugin_input_{name}")
        self.setAcceptDrops(True)
        self.setFrameShape(QtWidgets.QFrame.StyledPanel)
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(6, 3, 6, 3)
        lay.setSpacing(6)
        tag = QtWidgets.QLabel(name)
        tag.setStyleSheet("font-family:monospace;")
        lay.addWidget(tag)
        self._path_lbl = QtWidgets.QLineEdit()
        self._path_lbl.setReadOnly(True)
        # sinon le QLineEdit intercepte le drop (ou le laisse remonter a la
        # fenetre -> tentative d'ouverture OpenCV du CSV) : on force le drop a
        # etre traite par CETTE zone.
        self._path_lbl.setAcceptDrops(False)
        lay.addWidget(self._path_lbl, 1)
        self._browse = QtWidgets.QToolButton()
        self._browse.setText("…")
        self._browse.setToolTip("Choisir un fichier")
        self._browse.clicked.connect(self._pick)
        lay.addWidget(self._browse)
        self._clear = QtWidgets.QToolButton()
        self._clear.setText("x")
        self._clear.setToolTip("Vider ce fichier (sous-entrée)")
        self._clear.clicked.connect(lambda: self._set(""))
        lay.addWidget(self._clear)
        self._del = QtWidgets.QToolButton()
        self._del.setIcon(_trash_icon())
        self._del.setAutoRaise(True)
        self._del.setToolTip("Supprimer l'entrée du plugin (manifest + code)")
        self._del.clicked.connect(lambda: self.deleteRequested.emit(self._name))
        lay.addWidget(self._del)
        self._apply(path or "")

    def _apply(self, path):
        self._path = path or ""
        if path:
            self._path_lbl.setText(path)
            self.setStyleSheet(
                "InputDropZone{border:1px solid #4a8; background:rgba(60,160,110,0.12);}"
            )
        else:
            self._path_lbl.setText("")
            self._path_lbl.setPlaceholderText("Glisser-déposer un fichier ici")
            # bordure bleutee au repos : signale une zone de depot accessible.
            self.setStyleSheet(
                "InputDropZone{border:1px dashed #4a6a9a; background:rgba(90,140,200,0.06);}"
            )

    def _hint(self, on):
        # surbrillance verte pendant un glisser : "zone valide pour le drop".
        if on:
            self.setStyleSheet(
                "InputDropZone{border:2px solid #5cd98a; background:rgba(90,220,140,0.22);}"
            )
        else:
            self._apply(getattr(self, "_path", "") or "")

    def _set(self, path):
        self._apply(path)
        self.fileChanged.emit(self._name, path)

    def _pick(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, ui_text(self, f"Fichier pour « {self._name} »")
        )
        if path:
            self._set(os.path.normpath(path))

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            self._hint(True)
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragMoveEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragLeaveEvent(self, e):
        self._hint(False)

    def dropEvent(self, e):
        for url in e.mimeData().urls():
            p = url.toLocalFile()
            if p:
                self._set(os.path.normpath(p))
                break
        e.acceptProposedAction()


class PluginCard(QtWidgets.QFrame):
    """Carte d'un plugin : en-tete (deplier, nom, statut, actif, editeur,
    supprimer) + corps (entrees declarees + jeux d'entrees + apercu)."""

    def __init__(self, panel, lp):
        super().__init__(panel)
        self._panel = panel
        self._mw = panel._mw
        self.lp = lp
        self.pid = lp.plugin_id
        self.setObjectName("PluginCard")
        self._build()

    # ---- construction ----
    def _build(self):
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(4, 4, 4, 4)
        outer.setSpacing(4)

        head = QtWidgets.QHBoxLayout()
        self._arrow = QtWidgets.QToolButton()
        self._arrow.setObjectName(f"plugin_expand_{self.pid}")
        self._arrow.setArrowType(Qt.RightArrow)
        self._arrow.setAutoRaise(True)
        self._arrow.clicked.connect(self._toggle)
        head.addWidget(self._arrow)
        self._name = _ElidedPluginName(self.lp.name)
        f = self._name.font()
        f.setBold(True)
        self._name.setFont(f)
        head.addWidget(self._name, 1)
        self._badge = QtWidgets.QLabel()
        head.addWidget(self._badge)
        self._chk = QtWidgets.QCheckBox("Actif")
        self._chk.setObjectName(f"plugin_active_{self.pid}")
        self._chk.setChecked(self.lp.enabled)
        # Toujours cliquable : activer recharge le plugin depuis le disque,
        # donc un plugin en erreur se reessaie apres correction de son code.
        self._chk.setToolTip("Activer recharge le plugin depuis le disque (code + on_load).")
        self._chk.toggled.connect(self._on_enable)
        head.addWidget(self._chk)
        b_hide = QtWidgets.QToolButton()
        b_hide.setObjectName(f"plugin_hide_{self.pid}")
        b_hide.setIcon(_eye_icon(True))
        b_hide.setAutoRaise(True)
        b_hide.setToolTip("Masquer ce plugin (il passe inactif)")
        b_hide.clicked.connect(lambda: self._panel.hide_plugins([self.pid], self))
        head.addWidget(b_hide)
        b_edit = QtWidgets.QToolButton()
        b_edit.setIcon(_draft_icon())
        b_edit.setAutoRaise(True)
        b_edit.setToolTip("Éditer le plugin")
        b_edit.clicked.connect(lambda: self._panel.open_editor(self.lp))
        head.addWidget(b_edit)
        b_folder = QtWidgets.QToolButton()
        b_folder.setIcon(_folder_icon())
        b_folder.setAutoRaise(True)
        b_folder.setToolTip("Ouvrir le dossier")
        b_folder.clicked.connect(lambda: self._panel.open_folder(self.lp))
        head.addWidget(b_folder)
        b_del = QtWidgets.QToolButton()
        b_del.setIcon(_trash_icon())
        b_del.setAutoRaise(True)
        b_del.setToolTip("Supprimer le plugin")
        b_del.clicked.connect(lambda: self._panel.delete_plugin(self.lp))
        head.addWidget(b_del)
        outer.addLayout(head)

        self._body = QtWidgets.QWidget()
        self._body.setObjectName(f"plugin_body_{self.pid}")
        self._body.setVisible(False)
        bl = QtWidgets.QVBoxLayout(self._body)
        bl.setContentsMargins(18, 2, 4, 4)
        bl.setSpacing(6)
        self._err = QtWidgets.QLabel()
        self._err.setStyleSheet("color:#e08030; font-family:monospace; font-size:11px;")
        self._err.setWordWrap(True)
        bl.addWidget(self._err)
        self._groups_box = QtWidgets.QWidget()
        bl.addWidget(self._groups_box)
        self._actions_box = QtWidgets.QWidget()
        bl.addWidget(self._actions_box)
        self._preview = QtWidgets.QLabel()
        self._preview.setMinimumHeight(10)
        bl.addWidget(self._preview)
        outer.addWidget(self._body)
        self._refresh_border(False)
        self._show_state()

    def _show_state(self):
        """Nom, badge, case Actif et erreur de chargement selon l'etat reel."""
        lp = self.lp
        self._name.set_full_text(lp.name)
        if lp.enabled:
            status, col = "Actif", "#3a3"
        elif lp.instance is None:
            status, col = "Erreur", "#c55"
        else:
            status, col = "Inactif", "#777"
        set_ui_text(self._badge, status)
        self._badge.setStyleSheet(
            f"background:{col}; color:white; border-radius:3px; padding:1px 8px; font-size:10px;"
        )
        self._chk.blockSignals(True)
        self._chk.setChecked(lp.enabled)
        self._chk.blockSignals(False)
        error = lp.error if lp.instance is None and lp.error else ""
        self._err.setText(
            "Erreur de chargement :\n" + error.strip().splitlines()[-1] if error else ""
        )
        self._err.setVisible(bool(error))

    def sync_state(self):
        """Carte remise a jour sur place apres une activation ou un reload :
        elle n'est pas recreee, son depliement et les references qu'on garde
        dessus (tutoriel) restent valides."""
        self._show_state()
        if self._body.isVisible():
            self._rebuild_body()
        self.update_dock_button_text()

    def _refresh_border(self, selected):
        # Selecteur #PluginCard : la bordure doit entourer UNIQUEMENT cette
        # carte, jamais se propager aux widgets enfants (zones de depot,
        # boutons...). Sans selecteur, Qt applique la regle en cascade a
        # toute la descendance -> tout se retrouve entoure de bleu.
        c = "#4a90d9" if selected else "#3a3a44"
        w = 2 if selected else 1
        self.setStyleSheet(
            f"#PluginCard{{border:{w}px solid {c}; border-radius:6px; background-color:#202126;}}"
        )

    # ---- interactions ----
    def mousePressEvent(self, e):
        self._panel.select_card(self)
        super().mousePressEvent(e)

    def set_selected(self, on):
        self._refresh_border(on)

    def on_view_changed(self):
        # vue courante changee : si la carte est depliee, reconstruire son corps
        # pour montrer les fichiers/cases de la nouvelle vue (sans la replier).
        if self._body.isVisible():
            self._rebuild_body()

    def expand(self):
        if not self._body.isVisible():
            self._toggle()

    def _toggle(self):
        show = not self._body.isVisible()
        self._body.setVisible(show)
        self._arrow.setArrowType(Qt.DownArrow if show else Qt.RightArrow)
        if show:
            self._rebuild_body()

    def _on_enable(self, on):
        # Activation = rechargement complet ; la liste est reconstruite ensuite
        # avec l'etat reel (une activation qui echoue redevient inactive).
        self._mw._set_plugin_active(self.pid, on)

    # ---- corps : entrees declarees + jeux d'entrees ----
    def _rebuild_body(self):
        self._mw._normalize_plugin_groups(self.pid)
        self._build_groups()
        self._build_actions()
        self._update_preview()

    def refresh_preview_if_visible(self):
        """Redessine l'apercu render_panel si la carte est depliee -- appele a
        chaque frame par MainWindow._display (sinon le panel restait fige)."""
        if self._body.isVisible():
            self._update_preview()

    def _build_actions(self):
        # boutons du hook menu_actions + ouverture du dock build_panel, si le
        # plugin les fournit. Regroupes sous "Actions" dans le corps de la carte.
        from frameviewer.plugins.api import FrameViewerPlugin

        _clear_layout(self._actions_box)
        inst = self.lp.instance
        if inst is None:
            return
        cls = type(inst)
        actions = []
        if cls.menu_actions is not FrameViewerPlugin.menu_actions:
            actions = self._mw._plugin_loader.collect_menu_actions(self.lp)
        has_panel = cls.build_panel is not FrameViewerPlugin.build_panel
        if not actions and not has_panel:
            return
        lay = QtWidgets.QVBoxLayout(self._actions_box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(3)
        lbl = QtWidgets.QLabel("Actions")
        lbl.setStyleSheet("color:#9ab; font-size:11px;")
        lay.addWidget(lbl)
        for label, cb in actions:
            b = QtWidgets.QPushButton(str(label))
            b.clicked.connect(lambda _=False, fn=cb: self._run_action(fn))
            lay.addWidget(b)
        if has_panel:
            b = QtWidgets.QPushButton()
            b.setObjectName(f"plugin_open_dock_{self.pid}")
            b.clicked.connect(self._toggle_dock_panel)
            self._dock_btn = b
            self.update_dock_button_text()
            lay.addWidget(b)

    def _run_action(self, fn):
        # callback plugin protege : une exception ne casse jamais l'UI.
        try:
            fn()
        except Exception as e:
            self._mw._plugin_loader.log(f"action plugin : {e}", level="error", pid=self.pid)

    def _toggle_dock_panel(self):
        # un seul dock par plugin, gere par la fenetre : s'il existe, on le
        # montre ou le cache ; sinon build_panel est appele (voir
        # MainWindow._open_plugin_dock, qui dit dans la console pourquoi rien
        # ne s'ouvre le cas echeant).
        self._mw._toggle_plugin_dock(self.pid)
        self.update_dock_button_text()

    def is_expanded(self):
        return self._body.isVisible()

    def update_dock_button_text(self):
        btn = getattr(self, "_dock_btn", None)
        if btn is None:
            return
        visible = self._mw._plugin_dock_visible(self.pid)
        try:
            set_ui_text(btn, "Fermer le panneau (dock)" if visible else "Ouvrir le panneau (dock)")
        except RuntimeError:
            pass

    def _build_groups(self):
        _clear_layout(self._groups_box)
        st = self._mw._plugin_state_for(self.pid)  # entrees declarees (global)
        vs = self._mw._plugin_view_state(self.pid)  # jeux d'entrees de la vue courante
        lay = QtWidgets.QVBoxLayout(self._groups_box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        fr = QtWidgets.QLabel(
            "Frame : "
            + self.lp.manifest.get("frame_input", "Current Frame")
            + "  (fournie automatiquement)"
        )
        fr.setStyleSheet("color:#9ab; font-size:11px;")
        lay.addWidget(fr)

        req = [i for i in st["inputs"] if not i.get("hidden")]
        # en-tete : entrees declarees (variables self.<nom>) + ajout structurel
        hdr = QtWidgets.QHBoxLayout()
        if req:
            names = ", ".join("self." + i["name"] for i in req)
            hl = QtWidgets.QLabel("Entrées : " + names)
        else:
            hl = QtWidgets.QLabel("Aucune entrée fichier.")
        hl.setStyleSheet("color:#9ab; font-size:11px;")
        hl.setWordWrap(True)
        hdr.addWidget(hl, 1)
        add = QtWidgets.QToolButton()
        add.setText("+ Entrée")
        add.setToolTip("Ajouter une entrée (change le format du plugin : nouvelle self.<nom>)")
        add.clicked.connect(self._add_input)
        hdr.addWidget(add)
        lay.addLayout(hdr)

        if not req:
            return

        for gi, group in enumerate(vs["contracts"]):
            has_file = any(group["files"].get(i["name"]) for i in req)
            box = QtWidgets.QFrame()
            box.setStyleSheet("QFrame{border:1px solid #3a3a44; border-radius:5px;}")
            gl = QtWidgets.QVBoxLayout(box)
            gl.setContentsMargins(6, 4, 6, 6)
            gl.setSpacing(3)
            title = QtWidgets.QHBoxLayout()
            tl = QtWidgets.QLabel(f"Jeu d'entrées {gi + 1}")
            tl.setStyleSheet("border:none; color:#bcd;")
            title.addWidget(tl)
            title.addStretch(1)
            if has_file:
                visible = group.get("visible", True)
                eye = QtWidgets.QToolButton()
                eye.setIcon(_eye_icon(visible))
                eye.setAutoRaise(True)
                eye.setToolTip("Afficher / masquer ce jeu d'entrées")
                eye.clicked.connect(lambda _=False, k=gi: self._toggle_group_visible(k))
                title.addWidget(eye)
                rm = QtWidgets.QToolButton()
                rm.setText("Suppr.")
                rm.setAutoRaise(True)
                rm.setToolTip("Supprimer ce jeu d'entrées complet")
                rm.clicked.connect(lambda _=False, k=gi: self._remove_group(k))
                title.addWidget(rm)
            gl.addLayout(title)
            for inp in req:
                zone = InputDropZone(inp["name"], group["files"].get(inp["name"], ""))
                zone.fileChanged.connect(
                    lambda name, path, k=gi: self._on_input_file(k, name, path)
                )
                zone.deleteRequested.connect(self._delete_input)
                gl.addWidget(zone)
            lay.addWidget(box)

    # ---- mutations d'etat ----
    def _commit(self, rebuild=True):
        self._mw._save_plugin_state()
        self._mw._repaint_views()
        if rebuild:
            self._rebuild_body()
        self._panel.update_summary()

    def _toggle_group_visible(self, k):
        vs = self._mw._plugin_view_state(self.pid)
        if 0 <= k < len(vs["contracts"]):
            g = vs["contracts"][k]
            g["visible"] = not g.get("visible", True)
            self._commit()

    def _remove_group(self, k):
        vs = self._mw._plugin_view_state(self.pid)
        if 0 <= k < len(vs["contracts"]):
            vs["contracts"].pop(k)
            self._commit()

    def _on_input_file(self, k, name, path):
        vs = self._mw._plugin_view_state(self.pid)
        if not (0 <= k < len(vs["contracts"])):
            return
        files = vs["contracts"][k]["files"]
        if path:
            files[name] = path
        else:
            files.pop(name, None)
        # Un changement provenant de InputDropZone.dropEvent est emis de facon
        # synchrone. Reconstruire ici detruirait la zone alors que Qt execute
        # encore son dropEvent, ce qui peut provoquer un crash natif dans le
        # binaire PyInstaller. On laisse l'evenement se terminer avant le rebuild.
        self._commit(rebuild=False)
        QtCore.QTimer.singleShot(0, self._rebuild_body)

    def _add_input(self):
        name, ok = QtWidgets.QInputDialog.getText(
            self, "Nouvelle entrée", "Nom de variable (identifiant Python, ex. csv_labels) :"
        )
        name = name.strip()
        if not ok or not name:
            return
        if not name.isidentifier():
            QtWidgets.QMessageBox.warning(
                self, "Nouvelle entrée", f"« {name} » n'est pas un identifiant Python valide."
            )
            return
        if self._mw._add_plugin_input(self.pid, name):
            self._commit()

    def _delete_input(self, name):
        r = QtWidgets.QMessageBox.question(
            self,
            "Supprimer l'entrée",
            f"Supprimer l'entrée « {name} » du plugin ?\n\n"
            f"Elle sera retirée du manifest.json et la ligne self.{name} "
            f"du plugin.py, ainsi que les fichiers déposés sous cette entrée.",
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
            QtWidgets.QMessageBox.No,
        )
        if r != QtWidgets.QMessageBox.Yes:
            return
        if self._mw._remove_plugin_input(self.pid, name):
            self._commit()

    def _update_preview(self):
        from frameviewer.plugins.api import FrameViewerPlugin

        # Un plugin qui ne fournit pas render_panel n'a pas d'apercu de zone :
        # on masque simplement la zone (l'overlay se voit sur l'image, pas ici).
        inst = self.lp.instance
        if inst is None or type(inst).render_panel is FrameViewerPlugin.render_panel:
            self._preview.setVisible(False)
            return
        self._preview.setVisible(True)
        try:
            idx = self._mw.cur if self._mw.source is not None else 0
            img = self._mw._plugin_loader.render_plugin_panel(self.pid, idx, (300, 110))
        except Exception:
            img = None
        pix = _bgr_to_qpix(img)
        if pix is not None:
            self._preview.setPixmap(pix)
            self._preview.setText("")
        else:
            self._preview.setPixmap(QtGui.QPixmap())
            set_ui_text(self._preview, "(aucun aperçu pour cette frame)")
            self._preview.setStyleSheet("color:#888; font-size:11px;")


def _clear_layout(widget):
    old = widget.layout()
    if old is not None:
        while old.count():
            it = old.takeAt(0)
            w = it.widget()
            if w:
                w.deleteLater()
            elif it.layout():
                _clear_sub(it.layout())
        QtWidgets.QWidget().setLayout(old)  # detache l'ancien layout


def _clear_sub(lay):
    while lay.count():
        it = lay.takeAt(0)
        w = it.widget()
        if w:
            w.deleteLater()
        elif it.layout():
            _clear_sub(it.layout())


_SEG_SS = (
    "QPushButton{padding:6px 14px; border:1px solid #555; background:#1e1e1e;"
    "color:#aaa; border-radius:4px; font-weight:bold;}"
    "QPushButton:hover:!checked{background:#2e2e2e; color:#ddd;}"
    "QPushButton:checked{background:#2d4f70; color:#fff; border-color:#5aafff;}"
)


class _ElidedPluginName(QtWidgets.QLabel):
    """Nom borne : elide dynamiquement selon la place restante plutot qu'une
    largeur fixe, pour que les boutons de fin de ligne (dossier, supprimer)
    ne soient jamais pousses hors du panneau quand celui-ci est etroit."""

    MIN_WIDTH = 30

    def __init__(self, text, parent=None):
        super().__init__(parent)
        self._full_text = str(text)
        self.setMinimumWidth(self.MIN_WIDTH)
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Preferred)
        self.setToolTip(self._full_text)
        self.setTextInteractionFlags(Qt.NoTextInteraction)
        self._update_text()

    def set_full_text(self, text):
        self._full_text = str(text)
        self.setToolTip(self._full_text)
        self._update_text()

    def _update_text(self):
        available = max(0, self.width() - 2)
        self.setText(self.fontMetrics().elidedText(self._full_text, Qt.ElideRight, available))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_text()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QtCore.QEvent.FontChange, QtCore.QEvent.StyleChange):
            self._update_text()


_HELP_BUTTON_SS = (
    "QToolButton{min-width:28px;min-height:28px;border:1px solid #5aafff;"
    "border-radius:4px;background:#1769aa;color:white;font-weight:bold;}"
    "QToolButton:hover{background:#2185d0;border-color:#8ac7ff;}"
    "QToolButton:pressed{background:#125789;}"
)

_HIDDEN_BUTTON_SS = (
    "QToolButton{min-height:28px;padding:0 4px;border:1px solid #555;"
    "border-radius:4px;background:#1e1e1e;color:#cdd6e0;}"
    "QToolButton:hover{background:#2e2e2e;border-color:#888;}"
)
# Signale ou sont partis les plugins qu'on vient de masquer.
_HIDDEN_BUTTON_FLASH_SS = (
    "QToolButton{min-height:28px;padding:0 4px;border:1px solid #ffc061;"
    "border-radius:4px;background:#e08a1e;color:white;font-weight:bold;}"
)
_FADE_MS = 350
_FLASH_MS = 5000


def _bold_label(text):
    lbl = _ElidedPluginName(text)
    f = lbl.font()
    f.setBold(True)
    lbl.setFont(f)
    return lbl


class _PluginGroupBlock(QtWidgets.QFrame):
    """Bloc depliable qui range les plugins partageant la cle "group" du
    manifest. L'oeil de l'en-tete masque tout le groupe."""

    def __init__(self, panel, name, expanded):
        super().__init__()
        self._panel = panel
        self.name = name
        self.cards = []
        self.setObjectName("PluginGroupBlock")
        self.setStyleSheet(
            "#PluginGroupBlock{border:1px solid #3a3a44; border-radius:6px;"
            "background-color:#18191d;}"
        )
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(4)
        head = QtWidgets.QHBoxLayout()
        self._arrow = QtWidgets.QToolButton()
        self._arrow.setObjectName(f"plugin_group_expand_{name}")
        self._arrow.setAutoRaise(True)
        self._arrow.clicked.connect(self.toggle)
        head.addWidget(self._arrow)
        title = QtWidgets.QLabel(name)
        f = title.font()
        f.setBold(True)
        title.setFont(f)
        head.addWidget(title)
        self._count = QtWidgets.QLabel()
        self._count.setStyleSheet("color:#9ab; font-size:11px;")
        head.addWidget(self._count)
        b_hide = QtWidgets.QToolButton()
        b_hide.setObjectName(f"plugin_group_hide_{name}")
        b_hide.setIcon(_eye_icon(True))
        b_hide.setAutoRaise(True)
        b_hide.setToolTip("Masquer tout le groupe (ses plugins passent inactifs)")
        b_hide.clicked.connect(lambda: self._panel.hide_plugins(self.plugin_ids(), self))
        head.addWidget(b_hide)
        # L'oeil suit le nom : il reste visible meme quand des cartes larges
        # font defiler la liste horizontalement.
        head.addStretch(1)
        lay.addLayout(head)
        self._body = QtWidgets.QWidget()
        self._body_lay = QtWidgets.QVBoxLayout(self._body)
        self._body_lay.setContentsMargins(10, 0, 0, 0)
        self._body_lay.setSpacing(6)
        lay.addWidget(self._body)
        self._show_body(expanded)

    def add_card(self, card):
        self._body_lay.addWidget(card)
        self.cards.append(card)
        self._count.setText(f"({len(self.cards)})")

    def plugin_ids(self):
        return [c.pid for c in self.cards]

    def is_expanded(self):
        return not self._body.isHidden()

    def _show_body(self, on):
        self._body.setVisible(on)
        self._arrow.setArrowType(Qt.DownArrow if on else Qt.RightArrow)

    def set_expanded(self, on):
        self._show_body(on)
        self._panel._remember_group_expanded(self.name, on)

    def toggle(self):
        self.set_expanded(not self.is_expanded())


class HiddenPluginsDialog(QtWidgets.QDialog):
    """Fenetre non bloquante des plugins masques, ranges comme dans le panneau
    (seuls ou dans leur groupe). L'oeil barre les remet dans la liste."""

    def __init__(self, panel):
        super().__init__(panel._mw)
        self._panel = panel
        self.setObjectName("hidden_plugins_dialog")
        self.setModal(False)
        self.setWindowTitle(ui_text(panel, "Plugins masqués"))
        self.resize(420, 360)
        lay = QtWidgets.QVBoxLayout(self)
        info = QtWidgets.QLabel()
        info.setWordWrap(True)
        info.setStyleSheet("color:#9ab;")
        set_ui_text(info, "Cliquez sur l'oeil barré pour remettre un plugin dans la liste.")
        lay.addWidget(info)
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        holder = QtWidgets.QWidget()
        self._rows_lay = QtWidgets.QVBoxLayout(holder)
        self._rows_lay.setAlignment(Qt.AlignTop)
        self._rows_lay.setSpacing(6)
        scroll.setWidget(holder)
        lay.addWidget(scroll, 1)

    def rebuild(self):
        _clear_sub(self._rows_lay)
        hidden = self._panel.hidden_ids()
        items = [lp for lp in self._panel._mw._plugin_loader.plugins if lp.plugin_id in hidden]
        if not items:
            empty = QtWidgets.QLabel()
            empty.setStyleSheet("color:#888;")
            set_ui_text(empty, "Aucun plugin masqué.")
            self._rows_lay.addWidget(empty)
            return
        groups = {}
        for lp in items:
            if not lp.group:
                self._rows_lay.addWidget(self._row(lp))
                continue
            body = groups.get(lp.group)
            if body is None:
                body = self._group(lp.group)
                groups[lp.group] = body
            body.addWidget(self._row(lp))

    def _unhide_button(self, object_name, tooltip, pids_fn):
        b = QtWidgets.QToolButton()
        b.setObjectName(object_name)
        b.setIcon(_eye_icon(False))
        b.setAutoRaise(True)
        b.setToolTip(ui_text(self._panel, tooltip))
        b.clicked.connect(lambda: self._panel.show_plugins(pids_fn()))
        return b

    def _row(self, lp):
        row = QtWidgets.QFrame()
        row.setObjectName("HiddenPluginRow")
        row.setStyleSheet(
            "#HiddenPluginRow{border:1px solid #3a3a44; border-radius:6px;"
            "background-color:#202126;}"
        )
        h = QtWidgets.QHBoxLayout(row)
        h.setContentsMargins(6, 3, 3, 3)
        h.addWidget(_bold_label(lp.name), 1)
        if lp.kind == "graph":
            tag = QtWidgets.QLabel()
            tag.setStyleSheet("color:#9ab; font-size:11px;")
            set_ui_text(tag, "Graphe")
            h.addWidget(tag)
        h.addWidget(
            self._unhide_button(
                f"plugin_unhide_{lp.plugin_id}",
                "Remettre ce plugin dans la liste",
                lambda pid=lp.plugin_id: [pid],
            )
        )
        return row

    def _group(self, name):
        box = QtWidgets.QFrame()
        box.setObjectName("HiddenPluginGroup")
        box.setStyleSheet(
            "#HiddenPluginGroup{border:1px solid #3a3a44; border-radius:6px;"
            "background-color:#18191d;}"
        )
        v = QtWidgets.QVBoxLayout(box)
        v.setContentsMargins(4, 4, 4, 4)
        v.setSpacing(4)
        head = QtWidgets.QHBoxLayout()
        head.addWidget(_bold_label(name), 1)
        loader = self._panel._mw._plugin_loader
        head.addWidget(
            self._unhide_button(
                f"plugin_group_unhide_{name}",
                "Remettre tout le groupe dans la liste",
                lambda g=name: [lp.plugin_id for lp in loader.plugins if lp.group == g],
            )
        )
        v.addLayout(head)
        body = QtWidgets.QVBoxLayout()
        body.setContentsMargins(10, 0, 0, 0)
        body.setSpacing(4)
        v.addLayout(body)
        self._rows_lay.addWidget(box)
        return body


class PluginsPanel(QtWidgets.QWidget):
    """Contenu complet de l'onglet Plugins."""

    def __init__(self, mw):
        super().__init__(mw)
        self._mw = mw
        self._kind = "code"  # segment actif
        self._selected_pid = None
        self._cards = []  # toutes les cartes affichees, groupees ou non
        self._blocks = []  # widgets de premier niveau : cartes seules + groupes
        self._groups = {}  # nom de groupe -> _PluginGroupBlock
        self._fade = None  # (animation, ids) d'un masquage en cours
        self._hidden_dialog = None
        self._flash_timer = QtCore.QTimer(self)
        self._flash_timer.setSingleShot(True)
        self._flash_timer.timeout.connect(self._end_flash)
        self._build()

    def _build(self):
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(6)
        info = QtWidgets.QLabel("Glissez-déposez vos fichiers sur les entrées du plugin.")
        info.setWordWrap(True)
        lay.addWidget(info)

        # Segments Plugin Code / Plugin Graphe : memes onglets, format bouton standard.
        seg = QtWidgets.QHBoxLayout()
        seg.setSpacing(4)
        self._b_code = QtWidgets.QPushButton("Plugin Code")
        self._b_graph = QtWidgets.QPushButton("Plugin Graphe")
        for b in (self._b_code, self._b_graph):
            b.setCheckable(True)
            b.setStyleSheet(_SEG_SS)
        self._b_code.setChecked(True)
        self._b_code.clicked.connect(lambda: self._set_kind("code"))
        self._b_graph.clicked.connect(lambda: self._set_kind("graph"))
        seg.addWidget(self._b_code, 1)
        seg.addWidget(self._b_graph, 1)
        # Masques + aide en bout de ligne des segments : la rangee d'actions
        # ci-dessous est deja pleine dans un panneau etroit.
        self._b_hidden = QtWidgets.QToolButton()
        self._b_hidden.setObjectName("plugins_hidden_button")
        self._b_hidden.setIcon(_eye_icon(False))
        self._b_hidden.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self._b_hidden.setStyleSheet(_HIDDEN_BUTTON_SS)
        self._b_hidden.setToolTip("Plugins masqués : les voir et les remettre dans la liste.")
        self._b_hidden.clicked.connect(self.open_hidden_dialog)
        seg.addWidget(self._b_hidden)
        b_help = QtWidgets.QToolButton()
        b_help.setText("?")
        b_help.setStyleSheet(_HELP_BUTTON_SS)
        b_help.setToolTip(
            "Aide : tous les hooks et objets api, par theme (le requis en vert), avec exemples."
        )
        b_help.clicked.connect(lambda: self._mw._open_plugin_help())
        seg.addWidget(b_help)
        lay.addLayout(seg)

        row = QtWidgets.QHBoxLayout()
        self._b_new = QtWidgets.QPushButton("+ Plugin Code")
        self._b_new.clicked.connect(self._new_plugin)
        row.addWidget(self._b_new)
        b_import = QtWidgets.QPushButton("Importer")
        b_import.clicked.connect(lambda: self._mw._import_plugin())
        row.addWidget(b_import)
        b_reload = QtWidgets.QPushButton("Actualiser")
        b_reload.setToolTip(
            "Recharge tous les plugins depuis le disque (recompile le code, sans cache)."
        )
        b_reload.clicked.connect(lambda: self._mw._reload_plugins_from_settings())
        row.addWidget(b_reload)
        b_console = QtWidgets.QPushButton("Console")
        b_console.setObjectName("plugin_console_button")
        b_console.setToolTip(
            "Journal (logs, prints, erreurs) + test sur la frame "
            "courante + diagnostic env + export debug VS Code."
        )
        b_console.clicked.connect(lambda: self._mw._open_plugin_console())
        row.addWidget(b_console)
        lay.addLayout(row)

        self._scroll = QtWidgets.QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._holder = QtWidgets.QWidget()
        self._holder_lay = QtWidgets.QVBoxLayout(self._holder)
        self._holder_lay.setSpacing(6)
        self._holder_lay.addStretch(1)
        self._scroll.setWidget(self._holder)
        self._scroll.setMinimumHeight(80)

        # Bas : resume + elements du plugin selectionne, defilables. Un plugin
        # peut declarer beaucoup d'elements : sans defilement, ils sortaient
        # de l'ecran sur un petit moniteur.
        bottom = QtWidgets.QWidget()
        bottom.setMinimumHeight(70)
        bl = QtWidgets.QVBoxLayout(bottom)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(6)
        self._summary = QtWidgets.QLabel("")
        self._summary.setStyleSheet("color:#9ab; font-size:11px;")
        self._summary.setWordWrap(True)
        bl.addWidget(self._summary)
        self._elem_box = QtWidgets.QGroupBox("Éléments affichés (plugin sélectionné)")
        box_lay = QtWidgets.QVBoxLayout(self._elem_box)
        box_lay.setContentsMargins(4, 4, 4, 4)
        self._elem_scroll = QtWidgets.QScrollArea()
        self._elem_scroll.setWidgetResizable(True)
        self._elem_scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        elem_holder = QtWidgets.QWidget()
        self._elem_lay = QtWidgets.QVBoxLayout(elem_holder)
        self._elem_lay.setAlignment(Qt.AlignTop)
        self._elem_scroll.setWidget(elem_holder)
        box_lay.addWidget(self._elem_scroll)
        bl.addWidget(self._elem_box, 1)

        # Poignee entre la liste et les elements : taille memorisee par
        # utilisateur. Aucune des deux zones ne peut etre ecrasee a zero.
        self._split = QtWidgets.QSplitter(Qt.Vertical)
        self._split.setObjectName("plugins_splitter")
        self._split.setChildrenCollapsible(False)
        self._split.setHandleWidth(7)
        self._split.setStyleSheet(
            "QSplitter::handle{background:#2a2c33; border-radius:2px;}"
            "QSplitter::handle:hover{background:#4a90d9;}"
        )
        self._split.addWidget(self._scroll)
        self._split.addWidget(bottom)
        self._split.setStretchFactor(0, 3)
        self._split.setStretchFactor(1, 1)
        lay.addWidget(self._split, 1)
        self._restore_splitter()
        self._split.splitterMoved.connect(self._save_splitter)

    # ---- segments ----
    def _set_kind(self, kind):
        self._kind = kind
        self._b_code.setChecked(kind == "code")
        self._b_graph.setChecked(kind == "graph")
        set_ui_text(self._b_new, "+ Plugin Code" if kind == "code" else "+ Plugin Graphe")
        self.refresh()

    def _new_plugin(self):
        if self._kind == "graph":
            self._mw._new_graph_plugin_from_settings()
        else:
            self._mw._new_code_plugin_wizard()

    # ---- selection / cartes ----
    def select_card(self, card):
        self._selected_pid = card.pid
        for c in self._cards:
            c.set_selected(c.pid == card.pid)
        self.update_summary()

    def on_view_changed(self):
        """Vue courante changee : rebatit le corps des cartes DEPLIEES (fichiers
        et cases de la nouvelle vue) sans recreer les cartes -> le depliement
        reste persistant d'une vue a l'autre."""
        for c in self._cards:
            c.on_view_changed()
        self.update_summary()

    def refresh_previews(self):
        """Redessine les apercus render_panel des cartes depliees (appele a
        chaque frame par MainWindow._display)."""
        for c in self._cards:
            c.refresh_preview_if_visible()

    def sync_card(self, pid):
        """Remet la carte ``pid`` a l'etat reel du plugin, puis le resume."""
        for c in self._cards:
            if c.pid == pid:
                c.sync_state()
        self.update_summary()

    def update_dock_buttons(self):
        """Libelle Ouvrir / Fermer le panneau de chaque carte."""
        for c in self._cards:
            c.update_dock_button_text()

    def selected_lp(self):
        for lp in self._mw._plugin_loader.plugins:
            if lp.plugin_id == self._selected_pid:
                return lp
        return None

    def open_editor(self, lp):
        if lp.kind == "graph":
            self._mw._open_graph_editor_for(lp.folder)
        else:
            self._mw._open_code_editor_for(os.path.basename(lp.folder))

    def open_folder(self, lp):
        self._mw._open_folder(lp.folder)

    def delete_plugin(self, lp):
        self._mw._delete_plugin(lp.plugin_id, lp.folder)

    # ---- rafraichissement ----
    def refresh(self):
        if self._fade is not None:
            # Un rebuild pendant le fondu detruit le widget anime : on termine
            # le masquage tout de suite au lieu de le perdre.
            anim, pids = self._fade
            self._fade = None
            anim.stop()
            self._store_hidden(self.hidden_ids() | set(pids))
            self._deactivate(pids)
        # Les cartes depliees le restent : un rechargement ne doit pas
        # replier ce que l'utilisateur regardait.
        expanded_cards = {c.pid for c in self._cards if c.is_expanded()}
        for w in self._blocks:
            w.setParent(None)
            w.deleteLater()
        self._blocks = []
        self._cards = []
        self._groups = {}
        loader = self._mw._plugin_loader
        hidden = self.hidden_ids()
        expanded = set(self._settings_list("plugins_expanded_groups"))
        of_kind = [lp for lp in loader.plugins if lp.kind == self._kind]
        shown = [lp for lp in of_kind if lp.plugin_id not in hidden]
        # Un groupe se place au rang de son premier membre, masque ou non : il
        # ne bouge pas quand on masque ou remet un de ses plugins.
        slots = []
        for lp in of_kind:
            slot = lp.group or lp.plugin_id
            if slot not in slots:
                slots.append(slot)
        for slot in slots:
            members = [lp for lp in shown if (lp.group or lp.plugin_id) == slot]
            if not members:
                continue
            group = members[0].group
            block = None
            if group:
                block = _PluginGroupBlock(self, group, group in expanded)
                self._groups[group] = block
                self._add_block(block)
            for lp in members:
                card = PluginCard(self, lp)
                self._cards.append(card)
                if block is None:
                    self._add_block(card)
                else:
                    block.add_card(card)
        if self._selected_pid not in [lp.plugin_id for lp in shown] and shown:
            self._selected_pid = shown[0].plugin_id
        for c in self._cards:
            c.set_selected(c.pid == self._selected_pid)
            if c.pid in expanded_cards:
                c.expand()
        self.update_summary()
        n_hidden = len([lp for lp in loader.plugins if lp.plugin_id in hidden])
        self._b_hidden.setText(str(n_hidden) if n_hidden else "")
        if self._hidden_dialog is not None:
            self._hidden_dialog.rebuild()

    def _add_block(self, widget):
        self._holder_lay.insertWidget(self._holder_lay.count() - 1, widget)
        self._blocks.append(widget)

    # ---- masquage (memorise par utilisateur dans settings.ini) ----
    def _settings_list(self, key):
        val = self._mw._plugin_settings().value(key, [])
        if isinstance(val, str):
            return [val] if val else []
        return [str(v) for v in (val or [])]

    def hidden_ids(self):
        return set(self._settings_list("plugins_hidden"))

    def _store_hidden(self, ids):
        self._mw._plugin_settings().setValue("plugins_hidden", sorted(ids))

    def hide_plugins(self, pids, widget=None):
        """Masque `pids` : ils passent inactifs et quittent la liste. Avec un
        `widget`, il s'efface en fondu avant que la liste ne se rebatisse."""
        pids = [p for p in pids if p]
        if not pids or self._fade is not None:
            return
        if widget is None:
            self._apply_hide(pids)
            return
        widget.setEnabled(False)
        effect = QtWidgets.QGraphicsOpacityEffect(widget)
        widget.setGraphicsEffect(effect)
        anim = QtCore.QPropertyAnimation(effect, b"opacity", self)
        anim.setDuration(_FADE_MS)
        anim.setStartValue(1.0)
        anim.setEndValue(0.0)
        anim.setEasingCurve(QtCore.QEasingCurve.InOutQuad)
        anim.finished.connect(self._finish_fade)
        self._fade = (anim, pids)
        anim.start()

    def _finish_fade(self):
        if self._fade is None:
            return
        _anim, pids = self._fade
        self._fade = None
        self._apply_hide(pids)

    def _apply_hide(self, pids):
        self._store_hidden(self.hidden_ids() | set(pids))
        self._deactivate(pids)
        self.refresh()
        self._flash_timer.start(_FLASH_MS)
        self._b_hidden.setStyleSheet(_HIDDEN_BUTTON_FLASH_SS)

    def _deactivate(self, pids):
        loader = self._mw._plugin_loader
        changed = False
        for pid in pids:
            if pid in loader.enabled_ids():
                loader.set_enabled(pid, False)
                changed = True
            self._mw._discard_plugin_dock(pid)
        if changed:
            self._mw._save_enabled_plugin_ids()
            self._mw._repaint_views()

    def _end_flash(self):
        self._b_hidden.setStyleSheet(_HIDDEN_BUTTON_SS)

    def show_plugins(self, pids):
        """Remet `pids` dans la liste (a sa place, ou dans son groupe). Ils
        restent inactifs : on les reactive a la main."""
        self._store_hidden(self.hidden_ids() - set(pids))
        self.refresh()

    def reveal(self, plugin_id):
        """Rend la carte d'un plugin atteignable : demasque, deplie son groupe."""
        if plugin_id in self.hidden_ids():
            self.show_plugins([plugin_id])
        for block in self._groups.values():
            if plugin_id in block.plugin_ids() and not block.is_expanded():
                block.set_expanded(True)

    def open_hidden_dialog(self):
        if self._hidden_dialog is None:
            self._hidden_dialog = HiddenPluginsDialog(self)
        self._hidden_dialog.rebuild()
        self._hidden_dialog.show()
        self._hidden_dialog.raise_()
        self._hidden_dialog.activateWindow()

    # ---- groupes depliables et poignee de la zone elements ----
    def _remember_group_expanded(self, name, on):
        names = set(self._settings_list("plugins_expanded_groups"))
        if on:
            names.add(name)
        else:
            names.discard(name)
        self._mw._plugin_settings().setValue("plugins_expanded_groups", sorted(names))

    def _restore_splitter(self):
        state = self._mw._plugin_settings().value("plugins_panel/splitter")
        if isinstance(state, (QtCore.QByteArray, bytes)) and len(state):
            self._split.restoreState(QtCore.QByteArray(state))
        else:
            # Proportions, remises a l'echelle de la hauteur reelle a l'affichage.
            self._split.setSizes([700, 300])

    def _save_splitter(self, *_args):
        self._mw._plugin_settings().setValue("plugins_panel/splitter", self._split.saveState())

    def update_summary(self):
        lp = self.selected_lp()
        loader = self._mw._plugin_loader
        n = len([l for l in loader.plugins if l.kind == self._kind])
        act = len([l for l in loader.enabled_plugins() if l.kind == self._kind])
        if lp is None:
            set_ui_text(self._summary, f"{n} plugin(s) {self._kind}, {act} actif(s).")
        else:
            st = self._mw._plugin_state_for(lp.plugin_id)
            n_in = sum(1 for i in st["inputs"] if not i.get("hidden"))
            sets = self._mw._visible_contracts(lp.plugin_id)
            last = lp.last_run or "—"
            set_ui_text(
                self._summary,
                f"Plugin : {lp.name}   |   Entrées : {n_in}   |   "
                f"Jeux actifs : {len(sets)}   |   Statut : "
                f"{'Actif' if lp.enabled else 'Inactif'}   |   "
                f"Dernière exécution : {last}",
            )
        self._rebuild_elements(lp)

    def _rebuild_elements(self, lp):
        _clear_sub(self._elem_lay)
        from frameviewer.plugins.api import (
            FrameViewerPlugin,
            PluginAPI,
            element_swatch,
            normalize_elements,
        )

        elems = []
        if (
            lp is not None
            and lp.instance is not None
            and type(lp.instance).overlay_elements is not FrameViewerPlugin.overlay_elements
        ):
            try:
                elems = (
                    lp.instance.overlay_elements(PluginAPI(self._mw, lp.folder, lp.plugin_id)) or []
                )
            except Exception:
                elems = []
        if not elems:
            lbl = QtWidgets.QLabel("Le plugin sélectionné ne déclare pas d'éléments.")
            lbl.setStyleSheet("color:#888;")
            self._elem_lay.addWidget(lbl)
            return
        states = self._mw._plugin_view_state(lp.plugin_id)["elements"]
        keymap = getattr(lp, "element_keys", None) or {}
        boxes = {}
        depth = {}
        for key, label, parent, color in normalize_elements(elems):
            kb = keymap.get(key)
            text = f"{label}   [{kb}]" if kb else label
            cb = QtWidgets.QCheckBox(text)
            cb.setToolTip("Touche clavier : " + kb if kb else "Aucune touche mappée")
            cb.setChecked(bool(states.get(key, True)))
            if color is not None:
                cb.setIcon(_swatch(element_swatch(color, cb.isChecked())))
                if isinstance(color[0], tuple):
                    cb.toggled.connect(
                        lambda on, box=cb, c=color: box.setIcon(_swatch(element_swatch(c, on)))
                    )
            cb.toggled.connect(
                lambda on, k=key, p=lp.plugin_id: self._mw._on_element_toggled(p, k, on)
            )
            depth[key] = depth.get(parent, -1) + 1 if parent else 0
            if parent:
                # Grise les enfants d'une case decochee : ils ne s'affichent pas.
                parent_box = boxes[parent]
                cb.setEnabled(parent_box.isChecked() and parent_box.isEnabled())
                parent_box.toggled.connect(
                    lambda on, child=cb, pb=parent_box: child.setEnabled(on and pb.isEnabled())
                )
            row = QtWidgets.QWidget()
            row_lay = QtWidgets.QHBoxLayout(row)
            row_lay.setContentsMargins(18 * depth[key], 0, 0, 0)
            row_lay.addWidget(cb)
            row_lay.addStretch(1)
            boxes[key] = cb
            self._elem_lay.addWidget(row)


def _swatch(bgr):
    """Petit carre de couleur BGR pour la case d'un element."""
    pix = QtGui.QPixmap(12, 12)
    pix.fill(QtGui.QColor(int(bgr[2]), int(bgr[1]), int(bgr[0])))
    return QtGui.QIcon(pix)
