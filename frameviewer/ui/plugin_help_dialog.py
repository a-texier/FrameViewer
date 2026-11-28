# -*- coding: utf-8 -*-
#### Aurelien Texier
#### Date : 2026-10-11
#### Obj  : aide integree des plugins (bouton ?)
"""Aide plugin (bouton ? de l'onglet Plugins) : recap detaille des hooks (ce que
TON plugin peut definir) et des objets api.xxx (ce que ton code peut appeler),
groupes par theme colore, le strict REQUIS en vert, avec pour chaque element : a
quoi ca sert + un exemple ultra simple. Complementaire de l'editeur (qui, lui,
insere le code)."""

from PySide6 import QtWidgets
from frameviewer.ui.i18n import widget_language
from frameviewer.ui.theming import themed_html

# (titre_section, couleur, [(signature, a_quoi_ca_sert, exemple), ...])
# La 1ere section est le REQUIS (vert).
_SECTIONS = [
    (
        "REQUIS (le minimum d'un plugin)",
        "#3ad07a",
        True,
        [
            (
                "class MaClasse(FrameViewerPlugin)",
                "Un plugin = une sous-classe de FrameViewerPlugin.",
                "class MaClasse(FrameViewerPlugin):",
            ),
            (
                'name = "mon_id"',
                "Identifiant lisible, affiche dans l'onglet Plugins.",
                'name = "bbox_viewer"',
            ),
            (
                "PLUGIN = MaClasse",
                "Expose la classe au loader (en bas du fichier). Sans ca, rien.",
                "PLUGIN = MaClasse",
            ),
        ],
    ),
    (
        "Comment ca marche (qui appelle quoi, et quand)",
        "#f0c060",
        False,
        [
            (
                "PLUGIN = MaClasse  ->  instance = MaClasse()",
                "Le loader execute plugin.py, prend la classe PLUGIN et cree UNE "
                "instance : tu n'ecris jamais MaClasse(). self est sa memoire, "
                "gardee entre deux appels. Actualiser, Reload et l'activation "
                "recreent l'instance (l'etat repart de on_load).",
                "def on_load(self, api): self.couleur = 'blanc'",
            ),
            (
                "dossier plugins_mon_id  ->  plugin_id 'mon_id'",
                "Le nom du dossier sans le prefixe plugins_ identifie le plugin : "
                "filtre de la console, cases On/Off, cache de rendu.",
                "plugins_carre_2_overlay -> carre_2_overlay",
            ),
            (
                "api = argument de chaque hook",
                "Pas une variable globale : FrameViewer cree un PluginAPI neuf a "
                "chaque appel, qui decrit CET appel (vue rendue, cases de cette "
                "vue, CSV associes). Utilise celui recu en argument. self.api = api "
                "dans on_load garde celui du chargement : mauvaise vue au rendu, "
                "et appels Qt interdits dans le thread de pre-rendu.",
                "def render_overlay(self, api, frame_idx, size): api.element_enabled('bbox')",
            ),
            (
                "fonction utilitaire(api, ...)",
                "Une fonction normale peut recevoir api : tu le transmets. En test, "
                "un faux objet qui a les memes methodes suffit.",
                "dessiner_boites(api, calque, frame_idx)",
            ),
            (
                "Quand : on_load / on_unload",
                "on_load : demarrage, Actualiser, Reload, activation d'un plugin "
                "inactif. on_unload : avant un reload et a la fermeture. Decocher "
                "Actif n'appelle pas on_unload (le plugin reste charge).",
                "api.log('on_load')  # visible dans la Console",
            ),
            (
                "Quand : overlay_elements",
                "Lu apres on_load, a chaque mise a jour de la carte du plugin et sur "
                "api.refresh_elements(). Jamais pendant le rendu : l'appeler dans "
                "render_overlay renvoie juste ta liste, les cases ne changent pas.",
                "api.refresh_elements()  # apres avoir charge un CSV",
            ),
            (
                "Quand : build_panel",
                "Une seule fois, au clic sur Ouvrir le panneau (dock). Un 2e clic "
                "cache ou remontre le meme dock sans le reconstruire. Un reload le "
                "reconstruit s'il etait ouvert.",
                "api.add_dock(barre, 'Reglages', area='left')",
            ),
            (
                "Quand : render_overlay",
                "A chaque affichage : changement de frame, case cochee, "
                "api.request_repaint(). Pas appele si le rendu est en cache ou si le "
                "plugin est inactif. Avec RENDER_PREFETCH, aussi en fond pour les "
                "frames voisines.",
                "if frame_idx >= 500: dessiner_alerte(calque)",
            ),
            (
                "Clic sur une case On/Off",
                "Le plugin ne voit pas le clic : FrameViewer range True/False pour "
                "cette vue puis redessine. Tu lis l'etat au rendu.",
                "if api.element_enabled('bbox'): dessiner_boites(calque)",
            ),
            (
                "Clic sur un bouton de ton dock",
                "C'est ton slot Qt : change un attribut puis appelle "
                "api.request_repaint(), sinon le cache resert l'ancien rendu.",
                "btn.clicked.connect(lambda: (setattr(self, 'on', True), api.request_repaint()))",
            ),
            (
                "Table ELEMENTS (plugin modulaire)",
                "Decris chaque element une fois : cle, libelle, parent, couleur, "
                "fonction de dessin. overlay_elements et render_overlay bouclent "
                "dessus : ajouter un element = une ligne.",
                "for k, _l, _p, _c, f in ELEMENTS: f and api.element_enabled(k) and f(calque, frame_idx)",
            ),
        ],
    ),
    (
        "Cycle de vie",
        "#5aafff",
        False,
        [
            (
                "on_load(self, api)",
                "Appele au chargement/rechargement : initialise ton etat ici.",
                "def on_load(self, api): self.rows = []",
            ),
            (
                "on_unload(self, api)",
                "Avant un rechargement, ou a la fermeture de la fenetre en mode fond : "
                "arrete tes threads, libere ce que tu as ouvert.",
                "def on_unload(self, api): ...",
            ),
        ],
    ),
    (
        "Dessin (ce que le plugin affiche)",
        "#c58aff",
        False,
        [
            (
                "overlay_elements(self, api)",
                "Cases On/Off du plugin : (cle, libelle[, parent, couleur]). Couleur BGR "
                "fixe, ou paire (cochee, decochee) : la pastille suit la case.",
                'return [("bbox", "Boites", None, ((0, 200, 0), (0, 0, 220)))]',
            ),
            (
                "render_overlay(self, api, frame_idx, size)",
                "Overlay BGRA plein cadre de la frame courante, ou None. "
                "Avec RENDER_MODE = 'frame' : l'image finale BGR (ou QImage).",
                "c = np.zeros((h, w, 4), np.uint8); return c",
            ),
            (
                "render_panel(self, api, frame_idx, size)",
                "Image affichee DANS la carte du plugin (apercu), ou None.",
                "return mon_image_bgr",
            ),
            (
                "get_overlays(self, api, frame_idx)",
                "Formes au schema SIDECAR (points/lignes...), dessinees live + export.",
                'return [{"type":"points","points":[(x,y)]}]',
            ),
            (
                "render_patch(self, api, frame_idx, size)",
                "Vignette BGR dans un coin (self.corner / self.margin).",
                "return vignette_bgr",
            ),
        ],
    ),
    (
        "Rendu : mode, cache, ROI (attributs de classe)",
        "#c58aff",
        False,
        [
            (
                'RENDER_MODE = "overlay" | "frame"',
                "overlay (defaut) : calque BGRA compose par l'appli. frame : "
                "render_overlay renvoie l'image finale, affichee telle quelle.",
                'RENDER_MODE = "frame"',
            ),
            (
                "RENDER_CACHE = True",
                "Rendu pur (memes entrees -> meme image, sans effet de bord) : "
                "les rendus sont gardes en cache LRU (768 Mo, un calque overlay "
                "seulement sur sa zone dessinee, vide si le plugin est desactive).",
                "RENDER_CACHE = True",
            ),
            (
                "RENDER_PREFETCH = True",
                "En plus, appelable depuis un thread : pas de widget Qt (recopier sa "
                "valeur dans un attribut), pas de status. Les frames voisines sont "
                "rendues en tache de fond.",
                "RENDER_PREFETCH = True",
            ),
            (
                "OVERLAY_IN_ROI = True",
                "Montre le rendu du plugin dans la vue ROI (Parametres > Rendu "
                "des plugins peut le forcer).",
                "OVERLAY_IN_ROI = True",
            ),
            (
                "RENDER_PREFETCH_BEFORE / _AFTER",
                "Fenetre de pre-rendu propre au plugin (frames avant / apres, peut "
                "depasser 50). Appliquee si Fenetre et memoire = Selon le plugin.",
                "RENDER_PREFETCH_BEFORE = 4\nRENDER_PREFETCH_AFTER = 10",
            ),
            (
                "RENDER_CACHE_MB = 200",
                "Memoire max des rendus de ce plugin, en Mo (au-dela, les plus "
                "anciens sont jetes).",
                "RENDER_CACHE_MB = 200",
            ),
            (
                "api.invalidate_render_cache()",
                "Vide le cache de CE plugin (api.request_repaint() le fait deja).",
                "api.invalidate_render_cache()",
            ),
            (
                "api.displayed_frame(idx)",
                "Lire l'image lie le rendu en cache au contraste / a la LUT : il est "
                "recalcule quand ils changent. Un rendu qui ne la lit pas reste valide.",
                "img = api.displayed_frame(frame_idx)",
            ),
            (
                "plugins_carre_1_frame / _2_overlay / _3_bas_niveau / _4_plein_cadre",
                "Le meme carre et sa trainee (CSV de 300 frames) de quatre "
                "facons : frame (suit la LUT), overlay pre-rendu par l'appli, overlay "
                "dont le plugin pre-rend des tuiles, overlay dont le plugin pre-rend "
                "le calque plein cadre. Detail : plugin_cache_prefetch.md.",
                'api.add_dock(barre, "Carre", area="top")',
            ),
            (
                "Gros CSV : FrameCsv",
                "Lit par tranches un CSV trie par frame : ouverture immediate, "
                "blocs de 64 frames, memoire fixe quelle que soit la taille. "
                "Fermer dans on_unload.",
                "from frameviewer.plugins.csv_slices import FrameCsv\n"
                "lignes = FrameCsv(chemin).rows(frame_idx)",
            ),
        ],
    ),
    (
        "Interactivite (souris / clavier)",
        "#ffb454",
        False,
        [
            (
                "on_view_hover(self, api, frame_idx, x, y)",
                "Survol en coords IMAGE : memorise puis api.request_repaint().",
                "self._h = idx; api.request_repaint()",
            ),
            (
                "on_view_click(self, api, frame_idx, x, y)",
                "Clic en coords IMAGE : pose une selection persistante.",
                "self._sel = idx; api.request_repaint()",
            ),
            (
                "on_view_key(self, api, frame_idx, key, text)",
                "Touche libre (l'appli garde fleches/espace/zoom). Renvoie True si traitee.",
                "if text == 'g': ...; return True",
            ),
            (
                "on_frame_changed(self, api, frame_idx)",
                "Apres chaque changement de frame de la vue principale (thread "
                "interface) : mettre a jour un dock. Le dessin reste dans render_overlay.",
                "self._label.setText(f'frame {frame_idx}')",
            ),
        ],
    ),
    (
        "Glisser-deposer",
        "#8ad0c0",
        False,
        [
            (
                "accepts_drop(self, api, path)",
                "True si CE plugin veut traiter le fichier glisse sur la vue.",
                "return path.endswith('.csv')",
            ),
            (
                "on_drop(self, api, path)",
                "Appele si accepts_drop a renvoye True.",
                "self.rows = api.read_csv_dict(path)",
            ),
        ],
    ),
    (
        "api : frame / sequence",
        "#7fb5ff",
        False,
        [
            (
                "api.current_frame_index()",
                "Numero de la frame affichee (0-based).",
                "i = api.current_frame_index()",
            ),
            (
                "api.go_to_frame(idx)",
                "Affiche la frame idx (bornee a la sequence). Interdit en pre-rendu.",
                "api.go_to_frame(mission.debut)",
            ),
            ("api.frame_count()", "Nombre de frames de la sequence.", "n = api.frame_count()"),
            ("api.image_size()", "(largeur, hauteur) de l'image.", "w, h = api.image_size()"),
            (
                "api.raw_frame(idx=None)",
                "Frame brute (ndarray natif), avant LUT.",
                "f = api.raw_frame()",
            ),
            (
                "api.displayed_frame(idx=None)",
                "Frame BGR telle qu'affichee (LUT/filtres).",
                "f = api.displayed_frame()",
            ),
            ("api.source_name()", "Nom de la source ouverte.", "s = api.source_name()"),
        ],
    ),
    (
        "api : annotations existantes",
        "#7fb5ff",
        False,
        [
            (
                "api.ver_boxes(frame_idx=None)",
                "Boites .ver/YOLO visibles de la frame.",
                "for b in api.ver_boxes(): ...",
            ),
            (
                "api.sidecar_graphs(frame_idx=None)",
                "Graphiques SIDECAR de la frame.",
                "g = api.sidecar_graphs()",
            ),
        ],
    ),
    (
        "api : fichiers / entrees",
        "#7fb5ff",
        False,
        [
            (
                "self.<nom_entree>",
                "Chemin du fichier depose sous l'entree <nom> (ou None).",
                "path = self.csv_data",
            ),
            (
                "api.plugin_dir()",
                "Dossier du plugin (pour lire un fichier livre a cote).",
                "d = api.plugin_dir()",
            ),
            (
                "api.read_csv_dict(path, **kw)",
                "Lit un CSV -> liste de dicts (stdlib).",
                "rows = api.read_csv_dict(p, delimiter=';')",
            ),
            (
                "api.map_csv_columns(path, roles, ...)",
                "Demande a l'utilisateur d'associer les colonnes.",
                "m = api.map_csv_columns(p, ['x','y'])",
            ),
        ],
    ),
    (
        "api : interface / logs",
        "#7fb5ff",
        False,
        [
            (
                'api.log(msg, level="info|ok|warn|error")',
                "Ecrit dans la Console (colore par plugin + niveau, avec heure et ligne).",
                "api.log('probleme', level='warn')",
            ),
            ("api.status(msg)", "Message court dans la barre de statut.", "api.status('pret')"),
            (
                "api.request_repaint()",
                "Force un redessin de la vue (apres un changement d'etat).",
                "api.request_repaint()",
            ),
            (
                "api.element_enabled(cle)",
                "Etat d'une case On/Off d'overlay_elements.",
                "if api.element_enabled('bbox'): ...",
            ),
            (
                "api.refresh_elements()",
                "Relit overlay_elements (liste construite depuis les donnees chargees).",
                "api.refresh_elements()",
            ),
            (
                "api.add_dock(widget, titre, area)",
                "Ajoute un panneau (dock) : area = left, right (defaut), top ou bottom. "
                "Groupe en onglet avec un dock plugin deja ouvert dans la meme zone. "
                "build_panel peut en ouvrir plusieurs : ouverts, fermes et reconstruits ensemble.",
                "api.add_dock(w, 'Reglages', area='left')",
            ),
            (
                "api.setting(cle, defaut) / api.set_setting(cle, valeur)",
                "Reglage du plugin garde d'une session a l'autre (valeur JSON, par "
                "utilisateur et PC).",
                "self.seuil = api.setting('seuil', 40)",
            ),
            (
                "api.add_menu_action(label, cb)",
                "Ajoute un bouton dans la section Actions.",
                "api.add_menu_action('Go', self.go)",
            ),
        ],
    ),
    (
        "api : libs externes (pandas/polars)",
        "#ff8aa0",
        False,
        [
            (
                "api.external_import(mod, site_packages)",
                "Importe une lib d'un env externe (meme process).",
                "pd = api.external_import('pandas', sp)",
            ),
            (
                "api.run_external(python_exe, code)",
                "Execute du code dans l'env externe (sous-process isole).",
                "out = api.run_external(py, code)",
            ),
            (
                "api.env_report()",
                "Diagnostic : d'ou numpy/pandas/cv2 sont charges.",
                "api.log(api.env_report())",
            ),
        ],
    ),
]


# Version anglaise des titres et descriptions (signatures et exemples sont du
# code, identiques dans les deux langues). Une entree absente reste en francais :
# test_i18n verifie qu'il n'en manque aucune.
_ENGLISH = {
    # Signatures written as prose (the others are code, left as is).
    "dossier plugins_mon_id  ->  plugin_id 'mon_id'": "folder plugins_my_id  ->  plugin_id 'my_id'",
    "api = argument de chaque hook": "api = argument of every hook",
    "fonction utilitaire(api, ...)": "helper_function(api, ...)",
    "Quand : on_load / on_unload": "When: on_load / on_unload",
    "Quand : overlay_elements": "When: overlay_elements",
    "Quand : build_panel": "When: build_panel",
    "Quand : render_overlay": "When: render_overlay",
    "Clic sur une case On/Off": "Click on an On/Off box",
    "Clic sur un bouton de ton dock": "Click on a button of your dock",
    "Table ELEMENTS (plugin modulaire)": "ELEMENTS table (modular plugin)",
    "Comment ca marche (qui appelle quoi, et quand)": "How it works (who calls what, and when)",
    "Le loader execute plugin.py, prend la classe PLUGIN et cree UNE "
    "instance : tu n'ecris jamais MaClasse(). self est sa memoire, "
    "gardee entre deux appels. Actualiser, Reload et l'activation "
    "recreent l'instance (l'etat repart de on_load).": (
        "The loader runs plugin.py, takes the PLUGIN class and creates ONE "
        "instance: you never write MyClass(). self is its memory, kept between "
        "calls. Refresh, Reload and activation recreate the instance (the state "
        "starts again from on_load)."
    ),
    "Le nom du dossier sans le prefixe plugins_ identifie le plugin : "
    "filtre de la console, cases On/Off, cache de rendu.": (
        "The folder name without the plugins_ prefix identifies the plugin: "
        "console filter, On/Off boxes, render cache."
    ),
    "Pas une variable globale : FrameViewer cree un PluginAPI neuf a "
    "chaque appel, qui decrit CET appel (vue rendue, cases de cette "
    "vue, CSV associes). Utilise celui recu en argument. self.api = api "
    "dans on_load garde celui du chargement : mauvaise vue au rendu, "
    "et appels Qt interdits dans le thread de pre-rendu.": (
        "Not a global: FrameViewer creates a new PluginAPI for every call, "
        "describing THAT call (rendered view, boxes of that view, attached CSVs). "
        "Use the one you receive. self.api = api in on_load keeps the load-time "
        "one: wrong view when rendering, and Qt calls forbidden in the "
        "pre-render thread."
    ),
    "Une fonction normale peut recevoir api : tu le transmets. En test, "
    "un faux objet qui a les memes methodes suffit.": (
        "A plain function can take api: you pass it along. In a test, a fake "
        "object with the same methods is enough."
    ),
    "on_load : demarrage, Actualiser, Reload, activation d'un plugin "
    "inactif. on_unload : avant un reload et a la fermeture. Decocher "
    "Actif n'appelle pas on_unload (le plugin reste charge).": (
        "on_load: startup, Refresh, Reload, activating an inactive plugin. "
        "on_unload: before a reload and on close. Unticking Active does not "
        "call on_unload (the plugin stays loaded)."
    ),
    "Lu apres on_load, a chaque mise a jour de la carte du plugin et sur "
    "api.refresh_elements(). Jamais pendant le rendu : l'appeler dans "
    "render_overlay renvoie juste ta liste, les cases ne changent pas.": (
        "Read after on_load, whenever the plugin card is updated and on "
        "api.refresh_elements(). Never while rendering: calling it in "
        "render_overlay only returns your list, the boxes do not change."
    ),
    "Une seule fois, au clic sur Ouvrir le panneau (dock). Un 2e clic "
    "cache ou remontre le meme dock sans le reconstruire. Un reload le "
    "reconstruit s'il etait ouvert.": (
        "Once, on the Open panel (dock) click. A second click hides or shows the "
        "same dock without rebuilding it. A reload rebuilds it if it was open."
    ),
    "A chaque affichage : changement de frame, case cochee, "
    "api.request_repaint(). Pas appele si le rendu est en cache ou si le "
    "plugin est inactif. Avec RENDER_PREFETCH, aussi en fond pour les "
    "frames voisines.": (
        "On every display: frame change, box toggled, api.request_repaint(). Not "
        "called when the render is cached or the plugin is inactive. With "
        "RENDER_PREFETCH, also in the background for nearby frames."
    ),
    "Le plugin ne voit pas le clic : FrameViewer range True/False pour "
    "cette vue puis redessine. Tu lis l'etat au rendu.": (
        "The plugin does not see the click: FrameViewer stores True/False for "
        "that view, then repaints. You read the state when rendering."
    ),
    "C'est ton slot Qt : change un attribut puis appelle "
    "api.request_repaint(), sinon le cache resert l'ancien rendu.": (
        "It is your Qt slot: change an attribute, then call "
        "api.request_repaint(), otherwise the cache serves the old render."
    ),
    "Decris chaque element une fois : cle, libelle, parent, couleur, "
    "fonction de dessin. overlay_elements et render_overlay bouclent "
    "dessus : ajouter un element = une ligne.": (
        "Describe each element once: key, label, parent, color, draw function. "
        "overlay_elements and render_overlay loop over it: adding an element = "
        "one line."
    ),
    "REQUIS (le minimum d'un plugin)": "REQUIRED (the minimum for a plugin)",
    "Un plugin = une sous-classe de FrameViewerPlugin.": (
        "A plugin = a subclass of FrameViewerPlugin."
    ),
    "Identifiant lisible, affiche dans l'onglet Plugins.": (
        "Readable identifier, shown in the Plugins tab."
    ),
    "Expose la classe au loader (en bas du fichier). Sans ca, rien.": (
        "Exposes the class to the loader (at the end of the file). Without it, nothing."
    ),
    "Cycle de vie": "Life cycle",
    "Appele au chargement/rechargement : initialise ton etat ici.": (
        "Called on load/reload: initialize your state here."
    ),
    "Avant un rechargement, ou a la fermeture de la fenetre en mode fond : "
    "arrete tes threads, libere ce que tu as ouvert.": (
        "Before a reload, or when the window closes in background mode: "
        "stop your threads, release what you opened."
    ),
    "Dessin (ce que le plugin affiche)": "Drawing (what the plugin displays)",
    "Cases On/Off du plugin : (cle, libelle[, parent, couleur]). Couleur BGR "
    "fixe, ou paire (cochee, decochee) : la pastille suit la case.": (
        "On/Off boxes of the plugin: (key, label[, parent, color]). A fixed BGR "
        "color, or a (checked, unchecked) pair: the swatch follows the box."
    ),
    "Overlay BGRA plein cadre de la frame courante, ou None. "
    "Avec RENDER_MODE = 'frame' : l'image finale BGR (ou QImage).": (
        "Full-frame BGRA overlay of the current frame, or None. "
        "With RENDER_MODE = 'frame': the final BGR image (or QImage)."
    ),
    "Image affichee DANS la carte du plugin (apercu), ou None.": (
        "Image shown INSIDE the plugin card (preview), or None."
    ),
    "Formes au schema SIDECAR (points/lignes...), dessinees live + export.": (
        "Shapes in the SIDECAR schema (points/lines...), drawn live + exported."
    ),
    "Vignette BGR dans un coin (self.corner / self.margin).": (
        "BGR thumbnail in a corner (self.corner / self.margin)."
    ),
    "Rendu : mode, cache, ROI (attributs de classe)": (
        "Rendering: mode, cache, ROI (class attributes)"
    ),
    "overlay (defaut) : calque BGRA compose par l'appli. frame : "
    "render_overlay renvoie l'image finale, affichee telle quelle.": (
        "overlay (default): BGRA layer composited by the app. frame: "
        "render_overlay returns the final image, displayed as is."
    ),
    "Rendu pur (memes entrees -> meme image, sans effet de bord) : "
    "les rendus sont gardes en cache LRU (768 Mo, un calque overlay "
    "seulement sur sa zone dessinee, vide si le plugin est desactive).": (
        "Pure rendering (same inputs -> same image, no side effect): "
        "renders are kept in an LRU cache (768 MB, an overlay layer only "
        "over its drawn area, dropped when the plugin is disabled)."
    ),
    "En plus, appelable depuis un thread : pas de widget Qt (recopier sa "
    "valeur dans un attribut), pas de status. Les frames voisines sont "
    "rendues en tache de fond.": (
        "On top of that, callable from a thread: no Qt widget (copy its value "
        "into an attribute), no status. Neighbouring frames are rendered in "
        "the background."
    ),
    "Montre le rendu du plugin dans la vue ROI (Parametres > Rendu des plugins peut le forcer).": (
        "Shows the plugin rendering in the ROI view (Settings > Plugin rendering can force it)."
    ),
    "Fenetre de pre-rendu propre au plugin (frames avant / apres, peut depasser 50). Appliquee si Fenetre et memoire = Selon le plugin.": (
        "Pre-render window of the plugin itself (frames before / after, may exceed 50). Applied when Window and memory = As the plugin declares."
    ),
    "Memoire max des rendus de ce plugin, en Mo (au-dela, les plus anciens sont jetes).": (
        "Max memory of this plugin's renders, in MB (beyond it, the oldest are dropped)."
    ),
    "Vide le cache de CE plugin (api.request_repaint() le fait deja).": (
        "Clears the cache of THIS plugin (api.request_repaint() already does it)."
    ),
    "Lire l'image lie le rendu en cache au contraste / a la LUT : il est "
    "recalcule quand ils changent. Un rendu qui ne la lit pas reste valide.": (
        "Reading the image ties the cached render to the contrast / LUT: it is "
        "recomputed when they change. A render that does not read it stays valid."
    ),
    "Le meme carre et sa trainee (CSV de 300 frames) de quatre "
    "facons : frame (suit la LUT), overlay pre-rendu par l'appli, overlay "
    "dont le plugin pre-rend des tuiles, overlay dont le plugin pre-rend "
    "le calque plein cadre. Detail : plugin_cache_prefetch.md.": (
        "The same square and its trail (300-frame CSV) written four ways: "
        "frame (follows the LUT), overlay pre-rendered by the app, overlay "
        "whose tiles the plugin pre-renders, overlay whose full-frame layer "
        "the plugin pre-renders. Details: plugin_cache_prefetch.md."
    ),
    "Gros CSV : FrameCsv": "Large CSV: FrameCsv",
    "Lit par tranches un CSV trie par frame : ouverture immediate, "
    "blocs de 64 frames, memoire fixe quelle que soit la taille. "
    "Fermer dans on_unload.": (
        "Reads a frame-sorted CSV by slices: instant opening, blocks of 64 "
        "frames, fixed memory whatever the size. Close it in on_unload."
    ),
    "Interactivite (souris / clavier)": "Interactivity (mouse / keyboard)",
    "Survol en coords IMAGE : memorise puis api.request_repaint().": (
        "Hover in IMAGE coordinates: store it, then api.request_repaint()."
    ),
    "Clic en coords IMAGE : pose une selection persistante.": (
        "Click in IMAGE coordinates: sets a persistent selection."
    ),
    "Touche libre (l'appli garde fleches/espace/zoom). Renvoie True si traitee.": (
        "Free key (the app keeps arrows/space/zoom). Return True if handled."
    ),
    "Glisser-deposer": "Drag and drop",
    "True si CE plugin veut traiter le fichier glisse sur la vue.": (
        "True if THIS plugin wants to handle the file dropped on the view."
    ),
    "Appele si accepts_drop a renvoye True.": "Called if accepts_drop returned True.",
    "api : frame / sequence": "api: frame / sequence",
    "Numero de la frame affichee (0-based).": "Index of the displayed frame (0-based).",
    "Nombre de frames de la sequence.": "Number of frames in the sequence.",
    "(largeur, hauteur) de l'image.": "(width, height) of the image.",
    "Frame brute (ndarray natif), avant LUT.": "Raw frame (native ndarray), before LUT.",
    "Frame BGR telle qu'affichee (LUT/filtres).": "BGR frame as displayed (LUT/filters).",
    "Nom de la source ouverte.": "Name of the open source.",
    "api : annotations existantes": "api: existing annotations",
    "Boites .ver/YOLO visibles de la frame.": "Visible .ver/YOLO boxes of the frame.",
    "Graphiques SIDECAR de la frame.": "SIDECAR graphics of the frame.",
    "api : fichiers / entrees": "api: files / inputs",
    "Chemin du fichier depose sous l'entree <nom> (ou None).": (
        "Path of the file dropped on input <name> (or None)."
    ),
    "Dossier du plugin (pour lire un fichier livre a cote).": (
        "Plugin folder (to read a file shipped next to it)."
    ),
    "Lit un CSV -> liste de dicts (stdlib).": "Reads a CSV -> list of dicts (stdlib).",
    "Demande a l'utilisateur d'associer les colonnes.": "Asks the user to map the columns.",
    "api : interface / logs": "api: interface / logs",
    "Ecrit dans la Console (colore par plugin + niveau, avec heure et ligne).": (
        "Writes to the Console (colored by plugin + level, with time and line)."
    ),
    "Message court dans la barre de statut.": "Short message in the status bar.",
    "Force un redessin de la vue (apres un changement d'etat).": (
        "Forces a repaint of the view (after a state change)."
    ),
    "Etat d'une case On/Off d'overlay_elements.": "State of an overlay_elements On/Off box.",
    "Relit overlay_elements (liste construite depuis les donnees chargees).": (
        "Re-reads overlay_elements (a list built from loaded data)."
    ),
    "Ajoute un panneau (dock) : area = left, right (defaut), top ou bottom. "
    "Groupe en onglet avec un dock plugin deja ouvert dans la meme zone. "
    "build_panel peut en ouvrir plusieurs : ouverts, fermes et reconstruits ensemble.": (
        "Adds a panel (dock): area = left, right (default), top or bottom. "
        "Tabbed with a plugin dock already open in the same area. build_panel may "
        "open several: they are shown, closed and rebuilt together."
    ),
    "Apres chaque changement de frame de la vue principale (thread "
    "interface) : mettre a jour un dock. Le dessin reste dans render_overlay.": (
        "After every frame change of the main view (UI thread): update a dock. "
        "Drawing stays in render_overlay."
    ),
    "Affiche la frame idx (bornee a la sequence). Interdit en pre-rendu.": (
        "Shows frame idx (clamped to the sequence). Not allowed in pre-render."
    ),
    "Reglage du plugin garde d'une session a l'autre (valeur JSON, par utilisateur et PC).": (
        "Plugin setting kept from one session to the next (JSON value, per user and PC)."
    ),
    "Ajoute un bouton dans la section Actions.": "Adds a button to the Actions section.",
    "api : libs externes (pandas/polars)": "api: external libs (pandas/polars)",
    "Importe une lib d'un env externe (meme process).": (
        "Imports a lib from an external env (same process)."
    ),
    "Execute du code dans l'env externe (sous-process isole).": (
        "Runs code in the external env (isolated subprocess)."
    ),
    "Diagnostic : d'ou numpy/pandas/cv2 sont charges.": (
        "Diagnostics: where numpy/pandas/cv2 are loaded from."
    ),
}


def _build_html(language="fr"):
    def tr(text):
        return _ENGLISH.get(text, text) if language == "en" else text

    example = "e.g.:" if language == "en" else "ex :"
    parts = [
        "<style>"
        "h2{margin:14px 0 4px 0;padding:3px 8px;border-radius:4px;color:#111;font-size:13px;}"
        "code{font-family:Consolas,monospace;color:#cdd6e0;}"
        ".sig{font-family:Consolas,monospace;font-weight:bold;font-size:12px;}"
        ".role{color:#9ab;font-size:12px;}"
        ".ex{font-family:Consolas,monospace;color:#8fd18f;font-size:12px;}"
        "table{border-collapse:collapse;margin:0 0 6px 6px;}"
        "td{padding:2px 6px;vertical-align:top;}"
        "</style>"
    ]
    for title, color, required, items in _SECTIONS:
        parts.append(f"<h2 style='background:{color}'>{tr(title)}</h2>")
        sig_col = "#3ad07a" if required else "#e6ebf2"
        parts.append("<table>")
        for sig, role, ex in items:
            sig_h = tr(sig).replace("<", "&lt;").replace(">", "&gt;")
            ex_h = ex.replace("<", "&lt;").replace(">", "&gt;")
            role_h = tr(role).replace("<", "&lt;").replace(">", "&gt;")
            parts.append(
                "<tr>"
                f"<td><span class='sig' style='color:{sig_col}'>{sig_h}</span><br>"
                f"<span class='role'>{role_h}</span><br>"
                f"<span class='ex'>{example} {ex_h}</span></td>"
                "</tr>"
            )
        parts.append("</table>")
    return "".join(parts)


class PluginHelpDialog(QtWidgets.QDialog):
    def __init__(self, mw):
        super().__init__(mw)
        self.setWindowTitle("Aide plugin : hooks et api")
        self.resize(660, 620)
        v = QtWidgets.QVBoxLayout(self)
        intro = QtWidgets.QLabel(
            "Vert = <b>REQUIS</b>. En dessous, les hooks a definir et les objets "
            "api.xxx a appeler, par theme. Chaque entree : a quoi ca sert + un "
            "exemple ultra simple. (Pour inserer du code, utilise l'editeur.)"
        )
        intro.setWordWrap(True)
        v.addWidget(intro)
        browser = QtWidgets.QTextBrowser()
        browser.setOpenExternalLinks(False)
        browser.setStyleSheet("QTextBrowser{background:#141414;border:1px solid #333;}")
        browser.setHtml(themed_html(_build_html(widget_language(self))))
        v.addWidget(browser, 1)
        row = QtWidgets.QHBoxLayout()
        row.addStretch(1)
        b = QtWidgets.QPushButton("Fermer")
        b.clicked.connect(self.accept)
        row.addWidget(b)
        v.addLayout(row)
