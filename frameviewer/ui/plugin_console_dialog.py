# -*- coding: utf-8 -*-
#### Aurelien Texier
#### Date : 2026-10-11
#### Obj  : console des sorties et erreurs des plugins
"""Console plugins : fenetre non-modale qui affiche le journal des plugins
(messages api.log(), print() captures, tracebacks, pre-rendus) et donne de
quoi debugger vite depuis l'app :
  - Filtrer les logs (bouton orange en bas a gauche) : All, ou un plugin actif ;
  - Reload du filtre (bouton a sa droite) : tous les plugins avec All (relit
    aussi les dossiers), sinon seulement le plugin filtre (hot reload) ;
  - Diagnostic environnement (ou numpy/pandas/cv2 sont reellement charges) ;
  - Exporter la frame courante + la commande VS Code pour un debug pas-a-pas.

Le journal vit sur le loader (self._mw._plugin_loader). Chaque entree porte un
numero ``seq`` croissant : un timer (console visible seulement) demande "tout
ce qui suit le dernier numero affiche" et ajoute ces lignes d'un bloc. Rien
n'est saute en silence : lignes perdues par le journal borne, lignes trop
nombreuses pour l'affichage, filtre sur un plugin retire... tout est ecrit."""

import html
import os

from PySide6 import QtCore, QtGui, QtWidgets
from frameviewer.plugins.loader import LOG_MAX_RECORDS
from frameviewer.ui import icons
from frameviewer.ui.theming import themed_html

# couleur stable par plugin (le nom -> une teinte de la palette).
_PALETTE = [
    "#5aafff",
    "#3ad07a",
    "#ffb454",
    "#c58aff",
    "#ff8aa0",
    "#8ad0c0",
    "#e6c84f",
    "#7fb5ff",
    "#f6a1d0",
    "#9ad06a",
]
_LEVEL_COLOR = {"info": "#cdd6e0", "ok": "#3ad07a", "warn": "#ffb454", "error": "#ff6b6b"}
_NOTE_COLOR = "#9aa4ad"
_HELP_BUTTON_SS = (
    "QToolButton{min-width:28px;min-height:28px;border:1px solid #5aafff;"
    "border-radius:4px;background:#1769aa;color:white;font-weight:bold;}"
    "QToolButton:hover{background:#2185d0;border-color:#8ac7ff;}"
    "QToolButton:pressed{background:#125789;}"
)
_FILTER_BUTTON_SS = (
    "QToolButton{min-height:26px;padding:2px 22px 2px 8px;border:1px solid #ff9a3c;"
    "border-radius:4px;background:#b85c0c;color:white;font-weight:bold;}"
    "QToolButton:hover{background:#d36d12;}"
    "QToolButton:pressed{background:#934a0a;}"
    "QToolButton::menu-indicator{subcontrol-position:right center;right:6px;}"
)
# Lignes gardees par la vue. Le journal en garde LOG_MAX_RECORDS ; la vue
# moins, pour rester fluide. Ce qui depasse est annonce, jamais cache.
DISPLAY_MAX_LINES = 3000
REFRESH_MS = 250
ALL = None  # valeur du filtre "tous les plugins"


def _pid_color(pid):
    if not pid:
        return _NOTE_COLOR
    h = 0
    for c in pid:
        h = (h * 31 + ord(c)) & 0xFFFFFFFF
    return _PALETTE[h % len(_PALETTE)]


def _record_html(r):
    """Une ligne coloree : heure [plugin] [origine] [fichier:ligne] - message.

    Plugin colore (stable par nom), message colore selon le niveau
    (warn/error en gras). Guillemets doubles : themed_html les convertit
    pour le theme clair.
    """
    lvl = r.get("level", "info")
    txt_c = _LEVEL_COLOR.get(lvl, "#cdd6e0")
    weight = "font-weight:bold;" if lvl in ("warn", "error") else ""
    ts = f'<span style="color:#7c8794">{r["ts"]}</span>'
    tag = ""
    if r.get("pid"):
        tag = (
            f' <span style="color:{_pid_color(r["pid"])};font-weight:bold">'
            f"[{html.escape(str(r['pid']))}]</span>"
        )
    origin = ""
    if r.get("origin"):
        origin = f' <span style="color:#b48ead">[{html.escape(str(r["origin"]))}]</span>'
    ln = ""
    if r.get("lineno"):
        loc = f"{html.escape(str(r['src']))}:{r['lineno']}" if r.get("src") else f"L{r['lineno']}"
        ln = f' <span style="color:#6b7580">[{loc}]</span>'
    body = html.escape(str(r.get("text", ""))).replace("\n", "<br>&nbsp;&nbsp;&nbsp;")
    return f'{ts}{tag}{origin}{ln} <span style="color:{txt_c};{weight}">- {body}</span>'


def _note_html(text, color=_NOTE_COLOR):
    """Ligne ecrite par la console elle-meme (pas par le journal), en italique."""
    return f'<span style="color:{color};font-style:italic">-- {html.escape(text)} --</span>'


class PluginConsoleDialog(QtWidgets.QDialog):
    def __init__(self, mw):
        super().__init__(mw)
        self._mw = mw
        self.setWindowTitle("Console plugins")
        self.resize(820, 540)
        self.setModal(False)
        self._filter = ALL  # plugin_id filtre, ou ALL
        self._last_seq = 0  # dernier numero du journal deja traite par la vue

        v = QtWidgets.QVBoxLayout(self)
        info = QtWidgets.QLabel(
            "Journal des plugins : api.log(), print(), erreurs, pre-rendus. Filtre et "
            "Reload en bas a gauche. Pour un vrai debug pas-a-pas (breakpoints), "
            "exporte la frame et lance le runner sous VS Code."
        )
        info.setWordWrap(True)
        v.addWidget(info)

        # QPlainTextEdit + appendHtml : une entree = un bloc, et
        # setMaximumBlockCount borne la vue sans recalculer tout le document.
        self._view = QtWidgets.QPlainTextEdit()
        self._view.setObjectName("plugin_console_view")
        self._view.setReadOnly(True)
        self._view.setMaximumBlockCount(DISPLAY_MAX_LINES)
        self._view.setLineWrapMode(QtWidgets.QPlainTextEdit.NoWrap)
        self._view.setStyleSheet(
            "QPlainTextEdit{background:#141414;border:1px solid #333;"
            "font-family:Consolas,monospace;font-size:12px;}"
        )
        v.addWidget(self._view, 1)

        tools = QtWidgets.QHBoxLayout()
        b_env = QtWidgets.QPushButton("Diagnostic environnement")
        b_env.setToolTip(
            "Montre d'ou numpy/pandas/cv2 sont reellement charges "
            "(bundle vs env externe) et les site-packages actifs."
        )
        b_env.clicked.connect(self._env)
        tools.addWidget(b_env)
        b_exp = QtWidgets.QPushButton("Exporter frame + commande VS Code")
        b_exp.setToolTip(
            "Ecrit la frame courante sur disque et donne la commande "
            "prete a coller pour debugger le plugin dans VS Code."
        )
        b_exp.clicked.connect(lambda: self._mw._export_current_frame_for_debug())
        tools.addWidget(b_exp)
        b_help = QtWidgets.QToolButton()
        b_help.setText("?")
        b_help.setStyleSheet(_HELP_BUTTON_SS)
        b_help.setToolTip(
            "Comprendre les bibliothèques des plugins et les "
            "méthodes de debug dans FrameViewer ou VS Code."
        )
        b_help.clicked.connect(self._help)
        tools.addWidget(b_help)
        tools.addStretch(1)
        self._auto = QtWidgets.QCheckBox("Défilement auto")
        self._auto.setChecked(True)
        tools.addWidget(self._auto)
        b_copy = QtWidgets.QPushButton("Copier")
        b_copy.setToolTip("Copie le journal du filtre courant, en texte brut.")
        b_copy.clicked.connect(self._copy)
        tools.addWidget(b_copy)
        b_clear = QtWidgets.QPushButton("Effacer")
        b_clear.setToolTip("Vide le journal de tous les plugins, pas seulement la vue.")
        b_clear.clicked.connect(self._clear)
        tools.addWidget(b_clear)
        v.addLayout(tools)

        # Bas a gauche : [Logs : filtre v]  ->  [Reload : filtre]
        bottom = QtWidgets.QHBoxLayout()
        self._filter_btn = QtWidgets.QToolButton()
        self._filter_btn.setObjectName("plugin_console_filter")
        self._filter_btn.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        self._filter_btn.setToolButtonStyle(QtCore.Qt.ToolButtonTextOnly)
        self._filter_btn.setStyleSheet(_FILTER_BUTTON_SS)
        self._filter_btn.setToolTip(
            "Filtrage des logs : All (tous les plugins) ou un plugin actif. Les "
            "messages de FrameViewer lui-meme (sans plugin) restent visibles."
        )
        self._filter_menu = QtWidgets.QMenu(self._filter_btn)
        self._filter_menu.aboutToShow.connect(self._fill_filter_menu)
        self._filter_btn.setMenu(self._filter_menu)
        bottom.addWidget(self._filter_btn)
        arrow = QtWidgets.QLabel()
        arrow.setPixmap(icons.pixmap("arrow_right", 18, "#ff9a3c", 1.8))
        arrow.setToolTip("Le bouton Reload agit sur le filtre choisi a gauche.")
        bottom.addWidget(arrow)
        self._reload_btn = QtWidgets.QPushButton()
        self._reload_btn.setObjectName("plugin_console_reload")
        self._reload_btn.setIcon(icons.icon("reload"))
        self._reload_btn.clicked.connect(self._reload_filtered)
        bottom.addWidget(self._reload_btn)
        bottom.addStretch(1)
        self._status = QtWidgets.QLabel("")
        self._status.setStyleSheet(f"color:{_NOTE_COLOR};font-size:11px;")
        bottom.addWidget(self._status)
        v.addLayout(bottom)

        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(REFRESH_MS)
        self._timer.timeout.connect(self._refresh)
        self._update_filter_labels()
        self._rebuild()
        self._timer.start()

    # le timer ne tourne que quand la console est ouverte : fermee, aucun cout
    # (le journal, lui, continue d'etre alimente mais borne cote loader).
    def showEvent(self, e):
        super().showEvent(e)
        if not self._timer.isActive():
            self._timer.start()
        self._refresh()

    def hideEvent(self, e):
        super().hideEvent(e)
        self._timer.stop()

    def _loader(self):
        return self._mw._plugin_loader

    def _selected_lp(self):
        panel = getattr(self._mw, "_plugins_panel", None)
        return panel.selected_lp() if panel is not None else None

    # ---- filtre ----
    def _filter_label(self, pid):
        """Nom affiche d'un filtre, avec l'etat du plugin s'il n'est pas actif."""
        if pid is ALL:
            return "All"
        lp = self._loader().find(pid)
        if lp is None:
            return f"{pid} (retire)"
        name = lp.name if lp.name == pid else f"{lp.name} [{pid}]"
        if lp.instance is None:
            return f"{name} (erreur)"
        return name if lp.enabled else f"{name} (inactif)"

    def _update_filter_labels(self):
        label = self._filter_label(self._filter)
        self._filter_btn.setText(f"Logs : {label}")
        if self._filter is ALL:
            self._reload_btn.setText("Reload : All")
            self._reload_btn.setToolTip(
                "Recharge TOUS les plugins depuis le disque et relit les dossiers "
                "(nouveaux plugins ajoutes, dossiers supprimes retires). Meme effet "
                "qu'Actualiser dans l'onglet Plugins."
            )
        else:
            self._reload_btn.setText(f"Reload : {label}")
            self._reload_btn.setToolTip(
                "Recharge seulement ce plugin (hot reload) : on_unload, code relu sur "
                "disque, on_load, panneau rouvert s'il etait ouvert. Son etat actif "
                "est garde."
            )

    def _filter_choices(self):
        """[(plugin_id ou ALL, libelle)] : All, les plugins actifs, et le
        filtre courant meme s'il n'est plus actif (avec son etat reel)."""
        choices = [(ALL, "All (tous les plugins)")]
        active = [lp.plugin_id for lp in self._loader().enabled_plugins()]
        choices += [(pid, self._filter_label(pid)) for pid in active]
        if self._filter is not ALL and self._filter not in active:
            choices.append((self._filter, self._filter_label(self._filter)))
        return choices

    def _fill_filter_menu(self):
        """Menu reconstruit a chaque ouverture : il suit les plugins actifs."""
        menu = self._filter_menu
        menu.clear()
        group = QtGui.QActionGroup(menu)
        group.setExclusive(True)
        choices = self._filter_choices()
        for i, (pid, label) in enumerate(choices):
            act = menu.addAction(label)
            act.setCheckable(True)
            act.setChecked(pid == self._filter)
            group.addAction(act)
            act.triggered.connect(lambda _checked=False, p=pid: self.set_filter(p))
            if i == 0:
                menu.addSeparator()
        if len(choices) == 1:
            info = menu.addAction("(aucun plugin actif)")
            info.setEnabled(False)

    def set_filter(self, pid):
        """Change le filtre (ALL ou un plugin_id) et refait la vue."""
        self._filter = pid
        self._update_filter_labels()
        self._rebuild()

    def _match(self, r):
        # Les messages sans plugin (FrameViewer lui-meme : rechargements,
        # diagnostics, bilans de scan) restent visibles dans chaque filtre.
        return self._filter is ALL or not r.get("pid") or r.get("pid") == self._filter

    # ---- affichage ----
    def _append_html(self, lines):
        if not lines:
            return
        view = self._view
        view.setUpdatesEnabled(False)
        try:
            for line in lines:
                view.appendHtml(themed_html(line))
        finally:
            view.setUpdatesEnabled(True)
        if self._auto.isChecked():
            sb = view.verticalScrollBar()
            sb.setValue(sb.maximum())

    def _lines_for(self, records, lost, context, reserved=0):
        """HTML des records du filtre, precede des avertissements utiles.

        ``reserved`` : lignes deja prevues avant celles-ci (en-tete). Les
        avertissements gardent leur place dans la vue bornee : sinon les
        lignes suivantes les pousseraient dehors aussitot.
        """
        lines = []
        if lost:
            lines.append(
                _note_html(
                    f"{lost} ligne(s) perdue(s) : le journal garde les {LOG_MAX_RECORDS} "
                    "dernieres, tous plugins confondus",
                    _LEVEL_COLOR["warn"],
                )
            )
        matching = [r for r in records if self._match(r)]
        room = DISPLAY_MAX_LINES - reserved - len(lines)
        if len(matching) > room:
            room -= 1  # place de l'avertissement ci-dessous
            skipped = len(matching) - room
            matching = matching[-room:]
            lines.append(
                _note_html(
                    f"{skipped} ligne(s) {context} non affichee(s), la vue garde "
                    f"{DISPLAY_MAX_LINES} lignes : Copier donne tout le journal",
                    _LEVEL_COLOR["warn"],
                )
            )
        lines.extend(_record_html(r) for r in matching)
        return lines

    def _rebuild(self):
        """Vue refaite depuis tout le journal (ouverture, filtre, Effacer)."""
        loader = self._loader()
        records, lost = loader.log_since(0)
        self._view.clear()
        label = self._filter_label(self._filter)
        n = sum(1 for r in records if self._match(r))
        lines = [_note_html(f"Filtre : {label}, {n} ligne(s) dans le journal")]
        lines += self._lines_for(records, lost, "plus anciennes", reserved=len(lines))
        self._append_html(lines)
        self._last_seq = records[-1]["seq"] if records else loader.log_seq()
        self._update_status()

    def _refresh(self):
        """Tick du timer : ajoute seulement les nouvelles lignes, d'un bloc."""
        loader = self._loader()
        if loader.log_seq() == self._last_seq:
            return
        records, lost = loader.log_since(self._last_seq)
        self._last_seq = records[-1]["seq"] if records else loader.log_seq()
        # un message (activation, reload...) peut changer l'etat du plugin filtre.
        self._update_filter_labels()
        self._append_html(self._lines_for(records, lost, "arrivees trop vite"))
        self._update_status()

    def _update_status(self):
        loader = self._loader()
        text = (
            f"Vue : {self._view.blockCount()}/{DISPLAY_MAX_LINES} lignes  |  "
            f"Journal : {loader.log_count()}/{LOG_MAX_RECORDS}"
        )
        dropped = loader.log_dropped()
        if dropped:
            text += f"  |  Perdues : {dropped}"
        self._status.setText(text)

    # ---- actions ----
    def _reload_filtered(self):
        """Reload du filtre : tous les plugins (All) ou le seul plugin filtre."""
        if self._filter is ALL:
            self._mw._reload_plugins_from_settings()
        else:
            self._mw._reload_plugin(self._filter)
        self._update_filter_labels()
        self._refresh()

    def _copy(self):
        pid = None if self._filter is ALL else self._filter
        lines = self._loader().log_lines(pid)
        QtWidgets.QApplication.clipboard().setText("\n".join(lines))
        self._append_html([_note_html(f"{len(lines)} ligne(s) copiee(s) dans le presse-papiers")])

    def _clear(self):
        self._loader().clear_log()
        self._rebuild()

    def _env(self):
        from frameviewer.plugins.loader import environment_report

        self._loader().log("=== Diagnostic environnement ===\n" + environment_report())
        self._refresh()

    def _help(self):
        """Guide court : choix du mode d'import puis debug app ou VS Code."""
        lp = self._selected_lp()
        if self._filter is not ALL:
            lp = self._loader().find(self._filter) or lp
        plugin = os.path.basename(lp.folder) if lp is not None else None
        cmd_pick = "python -m frameviewer.plugins.debug_runner"
        cmd = cmd_pick + (f" --plugin {plugin}" if plugin else "")
        selected = html.escape(plugin or "<nom_du_plugin>")
        command = html.escape(cmd)
        guide = f"""
        <style>
          body {{ color:#d7dde5; font-family:'Segoe UI',sans-serif; font-size:13px; }}
          h1 {{ color:#73bfff; font-size:20px; margin:0 0 10px 0; }}
          h2 {{ color:#9bcfff; font-size:16px; margin:18px 0 7px 0; }}
          h3 {{ color:#ffffff; font-size:14px; margin:11px 0 4px 0; }}
          p {{ margin:4px 0 8px 0; }} li {{ margin:4px 0; }}
          code {{ color:#a9e5ff; background:#202830; }}
          .solution {{ border-left:3px solid #2185d0; padding-left:10px; margin:9px 0; }}
          .warn {{ color:#ffcc7a; }} .ok {{ color:#74dc9a; }}
        </style>
        <h1>Plugins : fonctionnement et debug</h1>
        <p>Un plugin reçoit la frame courante et ses fichiers d'entrée, puis renvoie
        des overlays, une image de panneau ou des données. Le choix important est
        l'endroit où ses bibliothèques Python s'exécutent.</p>

        <h2>1. Choisir comment charger une bibliothèque</h2>
        <div class="solution"><h3>Solution A — bibliothèque incluse dans l'exe</h3>
        <p><span class="ok">Le plus simple et le plus rapide.</span> L'exe actuel
        contient notamment <b>pandas</b> et <b>polars</b>. Le plugin importe donc
        directement la bibliothèque :</p>
        <p><code>import pandas as pd</code> &nbsp; ou &nbsp; <code>import polars as pl</code></p>
        <p>Exemple : <code>plugins_demo_complet_local</code>.</p></div>

        <div class="solution"><h3>Solution B — même processus avec external_import</h3>
        <p>Pour une bibliothèque absente de l'exe, utilise un <code>site-packages</code>
        provenant d'un Python de même version que FrameViewer, ici <b>Python 3.12</b>.</p>
        <p><code>pd = api.external_import("pandas", r"C:/.../Lib/site-packages")</code></p>
        <p>Rapide, mais les extensions compilées et leurs DLL doivent être compatibles
        avec l'interpréteur et les bibliothèques déjà chargées par l'exe. Exemple :
        <code>plugins_demo_complet_external_import</code>.</p></div>

        <div class="solution"><h3>Solution C — processus isolé avec run_external</h3>
        <p>Pour une bibliothèque complexe, ses DLL, une autre version de Python ou un
        environnement incompatible, lance son propre <code>python.exe</code> et un script
        séparé. Le plugin récupère seulement une petite sortie structurée, typiquement
        du JSON, jamais le CSV complet à chaque frame.</p>
        <p>Exemple : <code>plugins_demo_complet_run_external</code> et son
        <code>external_reader.py</code>. C'est le mode le plus isolé, avec un coût de
        démarrage du sous-processus à chaque appel.</p></div>

        <p class="warn"><b>Attention :</b> un Reload recharge le code du plugin, mais
        ne redémarre pas Python. Il n'annule ni un chemin ajouté à <code>sys.path</code>,
        ni un module présent dans <code>sys.modules</code>, ni une DLL chargée. Après un
        changement d'environnement ou un import compilé raté, redémarre FrameViewer.</p>

        <h2>2. Debug rapide dans FrameViewer</h2>
        <ul>
          <li>Journalise avec <code>api.log("message")</code>. Les niveaux
          <code>info</code>, <code>ok</code>, <code>warn</code> et <code>error</code>
          ont chacun une couleur. Un <code>print()</code> arrive aussi dans la console.</li>
          <li>Bouton orange <b>Logs</b>, en bas à gauche : <b>All</b> montre tout, un
          plugin actif ne montre que ses lignes (plus les messages de FrameViewer
          lui-même). Le filtre affiché sur le bouton est toujours le filtre réel.</li>
          <li>Bouton <b>Reload</b>, à droite de la flèche : avec <b>All</b>, recharge
          tous les plugins et relit les dossiers (comme Actualiser) ; avec un plugin,
          recharge seulement lui (hot reload) et rouvre son panneau s'il était ouvert.</li>
          <li>Cocher <b>Actif</b> sur un plugin inactif le recharge entièrement depuis
          le disque. Le décocher ferme son panneau.</li>
          <li>Les lignes marquées <code>[pre-rendu]</code> viennent du thread qui
          prépare les frames voisines (<code>RENDER_PREFETCH</code>). Un rendu déjà en
          cache n'appelle pas le plugin : pas de log pour cette frame-là.</li>
          <li><b>Diagnostic environnement</b> affiche la version et l'origine réelles
          de numpy, pandas, polars et cv2.</li>
        </ul>

        <h2>3. Debug profond dans VS Code</h2>
        <ul>
          <li>Place-toi sur la frame utile, filtre sur <code>{selected}</code>, puis
          clique <b>Exporter frame + commande VS Code</b>. La frame devient
          <code>&lt;plugin&gt;/debug/frameNNNN.npy</code>.</li>
          <li>Ouvre dans VS Code le dossier source qui contient <code>frameviewer/</code>.</li>
          <li>Dans son terminal, lance : <code>{command}</code>. Ajoute si nécessaire
          <code>--npy chemin.npy --frame-index N --input nom=chemin.csv</code>.</li>
          <li>Avec <code>breakpoint()</code> : <code>n</code> avance, <code>s</code> entre,
          <code>p variable</code> inspecte, <code>c</code> continue.</li>
          <li>Ou pose un breakpoint dans la marge, appuie sur <b>F5</b> et choisis
          <b>Debug plugin (frame courante)</b> dans <code>.vscode/launch.json</code>.</li>
        </ul>
        <p>Les rendus de contrôle sont écrits dans
        <code>&lt;plugin&gt;/debug/out/</code> : <code>overlay.png</code>,
        <code>composited.png</code> et, si disponible, <code>panel.png</code>.</p>
        """

        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle("Debug pas-a-pas d'un plugin")
        v = QtWidgets.QVBoxLayout(dlg)
        view = QtWidgets.QTextBrowser()
        view.setReadOnly(True)
        view.setHtml(themed_html(guide))
        view.setStyleSheet(
            "QTextBrowser{background:#14181d;border:1px solid #36414c;padding:10px;}"
        )
        v.addWidget(view, 1)
        r = QtWidgets.QHBoxLayout()
        b_copy = QtWidgets.QPushButton("Copier la commande")
        b_copy.clicked.connect(lambda: QtWidgets.QApplication.clipboard().setText(cmd))
        r.addWidget(b_copy)
        r.addStretch(1)
        b_ok = QtWidgets.QPushButton("Fermer")
        b_ok.clicked.connect(dlg.accept)
        r.addWidget(b_ok)
        v.addLayout(r)
        dlg.resize(780, 680)
        dlg.exec()
