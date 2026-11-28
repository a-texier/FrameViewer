# -*- coding: utf-8 -*-
#### Aurelien Texier
#### Date : 2026-11-24
#### Obj  : plugin de reference qui utilise tout le contrat plugin FrameViewer
"""Demo ultra complet : suivi de missions sur des donnees fictives.

Le plugin le plus complet du dossier : il sert de reference quand on se
demande "comment fait-on X dans un plugin ?". Il est autonome : il genere ses
propres donnees fictives (5 fichiers, 5 formats) dans ``data/`` au premier
chargement.

Ce que l'on voit
----------------
Quatre missions (M1..M4) se succedent sur la sequence. On choisit la mission
active dans le dock de gauche ; le plugin dessine sa zone, ses zones
interdites, ses cibles (par classe), la trajectoire du porteur et un HUD.

Ou trouver quoi (chaque section du fichier est marquee ``# ====``)
-------------------------------------------------------------------
  Attributs de classe   RENDER_MODE / CACHE / PREFETCH / ROI / fenetre / memoire
  on_load / on_unload   etat, reglages persistants (api.setting), donnees
  overlay_elements      cases On/Off : parents, enfants dynamiques (une par
                        classe trouvee), pastille 2 couleurs (cochee/decochee)
  render_overlay        dessin modulaire : table DESSINS (cle -> methode)
  render_patch          badge dans un coin de l'image (attribut corner)
  render_panel          mini-carte dans la carte du plugin
  get_overlays          marqueur SIDECAR (va aussi a l'export)
  get_multiview_overlays texte par vue en multivue
  menu_actions          boutons de la section Actions de la carte
  accepts_drop/on_drop  glisser-deposer csv / tsv / json / npy / txt, avec
                        api.map_csv_columns pour un CSV aux colonnes inconnues
  on_view_hover/click   survol et selection d'une cible a la souris
  on_view_key           raccourcis n / p / c / l / b
  on_frame_changed      suivi de la frame dans les docks, boucle de mission
  build_panel           TROIS docks : gauche (reglages), haut (timeline),
                        bas (journal), ouverts et fermes ensemble

Regles a retenir (detail : aide "?" de l'onglet Plugins, "Comment ca marche")
-------------------------------------------------------------------------------
- ``api`` est un argument, recree a chaque appel. Les slots Qt du dock gardent
  l'api de build_panel : c'est correct pour log / status / request_repaint /
  go_to_frame / set_setting, qui ne dependent pas de la vue.
- RENDER_PREFETCH : render_overlay tourne aussi dans un thread. Il ne lit
  jamais un widget : les slots recopient la valeur dans ``self.p`` puis
  appellent ``api.request_repaint()`` (qui vide aussi le cache du plugin).
- Les entrees du manifest (missions, cibles, zones, trajectoire, evenements)
  arrivent dans ``self.<nom>`` avant chaque rendu : un chemin ou None.
- Rien n'est implicite : la source des donnees (fictives ou fichiers) se
  choisit dans le dock, et chaque lecture / erreur est ecrite dans la console.
"""

from __future__ import annotations

import csv
import os
import threading

import cv2
import donnees as dn  # module frere : voir donnees.py
import numpy as np

from frameviewer.plugins.api import FrameViewerPlugin

# Pastille des cases : verte cochee, rouge decochee.
ON_OFF = ((0, 200, 0), (0, 0, 220))
GRIS = (120, 120, 120)

# Reglages, sauvegardes par api.set_setting et relus au prochain lancement.
PARAMS = {
    "source": "fictif",  # "fictif" : data/ du plugin ; "fichiers" : entrees / depots
    "mission_id": "M1",
    "rendu_actif": True,  # interrupteur general : sous-options grisees si off
    "suivre": True,  # choisir une mission saute a sa premiere frame
    "boucler": False,  # a la fin de la mission, revenir a son debut
    "labels": True,
    "trainee": True,
    "longueur_trainee": 30,  # frames
    "score_min": 40,  # en %
    "epaisseur": 2,
    "opacite": 85,  # en %
    "style": "cercle",  # cercle | carre | croix
    "couleur_hud": "#ffffff",
    "seed": 7,
    "journal_mission_seule": True,
}
STYLES = ("cercle", "carre", "croix")
NIVEAU_COULEUR = {"info": "#9ab", "ok": "#3ad07a", "warn": "#e0a030", "error": "#e05050"}


def _hex_bgr(text, defaut=(255, 255, 255)):
    t = str(text or "").lstrip("#")
    try:
        return (int(t[4:6], 16), int(t[2:4], 16), int(t[0:2], 16))
    except ValueError:
        return defaut


class DemoUltraCompletPlugin(FrameViewerPlugin):
    name = "demo_ultra_complet"
    description = "Reference : missions fictives, 3 docks, 5 formats, tous les hooks."
    corner = "bl"  # coin du render_patch : tl | tr | bl | br
    margin = 10

    # ==================================================================
    # Attributs de rendu
    # ==================================================================
    RENDER_MODE = "overlay"  # calque BGRA pose sur l'image traitee
    RENDER_CACHE = True  # rendu pur : memes entrees -> meme image
    RENDER_PREFETCH = True  # et appelable depuis le thread de pre-rendu
    OVERLAY_IN_ROI = True  # visible aussi dans la vue ROI
    RENDER_PREFETCH_BEFORE = 5  # fenetre de pre-rendu propre au plugin
    RENDER_PREFETCH_AFTER = 20
    RENDER_CACHE_MB = 150  # memoire max des rendus de ce plugin

    # Dessin modulaire : (case, methode). Ajouter une couche = une ligne ici,
    # une methode _dessiner_xxx, et une case dans overlay_elements.
    DESSINS = (
        ("mission:zone", "_dessiner_zone"),
        ("mission:interdit", "_dessiner_interdits"),
        ("trajet", "_dessiner_trajet"),
        ("cibles", "_dessiner_cibles"),
        ("hud", "_dessiner_hud"),
    )

    # ==================================================================
    # Cycle de vie
    # ==================================================================
    def on_load(self, api):
        # Entrees du manifest : FrameViewer y pose un chemin avant chaque rendu.
        for cle in dn.FICHIERS:
            setattr(self, cle, None)
        self._lock = threading.Lock()  # le pre-rendu lit les donnees en parallele
        self.p = {k: api.setting(k, v) for k, v in PARAMS.items()}
        self._dossier = os.path.join(api.plugin_dir(), "data")
        self._deposes = {}  # fichiers glisses-deposes : cle -> chemin
        self._mapping_cibles = None  # colonnes choisies via map_csv_columns
        self._data = dn.Donnees()
        self._sig = None
        self._classes = []  # classes publiees dans overlay_elements
        self._hover = None  # cible_id survolee
        self._selection = None  # cible_id cliquee
        self._ui = {}  # widgets des docks (thread interface uniquement)
        if not all(os.path.isfile(os.path.join(self._dossier, f)) for f in dn.FICHIERS.values()):
            self._regenerer(api, annonce="premier chargement")
        # Pas de refresh_elements pendant on_load : FrameViewer lit
        # overlay_elements juste apres, sur cette nouvelle instance.
        self._recharger(api, publier=False)
        api.log(
            f"on_load : source={self.p['source']}, mission={self.p['mission_id']}, "
            f"{len(self._data.missions)} mission(s), classes {self._classes}."
        )

    def on_unload(self, api):
        # Rien a arreter (pas de thread propre) ; les reglages sont deja sauves
        # a chaque changement.
        api.log("on_unload : instance liberee, docks fermes par FrameViewer.")

    # ==================================================================
    # Donnees
    # ==================================================================
    def _chemins(self):
        """Fichiers a lire selon la source choisie, sans aucun repli cache."""
        if self.p["source"] == "fictif":
            return {k: os.path.join(self._dossier, f) for k, f in dn.FICHIERS.items()}
        return {k: getattr(self, k, None) or self._deposes.get(k) for k in dn.FICHIERS}

    def _donnees(self, api):
        """Donnees a jour : relues seulement si un fichier a change. Appele par
        le rendu (eventuellement dans le thread de pre-rendu)."""
        sig = (dn.signature(self._chemins()), repr(self._mapping_cibles))
        with self._lock:
            if sig != self._sig:
                self._data = dn.charger(self._chemins(), self._mapping_cibles)
                self._sig = sig
                for msg in self._data.erreurs:
                    api.log(msg, level="warn")
            return self._data

    def _recharger(self, api, publier=True):
        """Relecture depuis le thread interface, puis cases et docks a jour."""
        with self._lock:
            self._sig = None
        d = self._donnees(api)
        if self.p["source"] == "fichiers":
            vus = {k: bool(v) for k, v in self._chemins().items()}
            manquants = [k for k, ok in vus.items() if not ok]
            if manquants:
                api.log(
                    "source fichiers : aucune donnee pour "
                    + ", ".join(manquants)
                    + " (depose-les sur la vue ou sur la carte).",
                    level="warn",
                )
        n = api.frame_count()
        fin = max((m.fin for m in d.missions), default=0)
        if n and fin >= n:
            api.log(
                f"les missions vont jusqu'a la frame {fin}, la sequence en a {n} : "
                "Actions > Regenerer les donnees fictives pour les ajuster.",
                level="warn",
            )
        if d.mission(self.p["mission_id"]) is None and d.missions:
            self.p["mission_id"] = d.missions[0].mission_id
        if publier:
            self._publier_classes(api)
        else:
            self._classes = d.classes()
        self._sync_widgets(api)
        api.request_repaint()

    def _publier_classes(self, api):
        classes = self._data.classes()
        if classes != self._classes:
            self._classes = classes
            api.refresh_elements()  # relit overlay_elements : nouvelles cases

    def _regenerer(self, api, annonce="demande"):
        n = api.frame_count() or 600
        dn.generer(self._dossier, n_frames=n, seed=int(self.p["seed"]))
        api.log(
            f"donnees fictives generees ({annonce}) : {n} frames, seed {self.p['seed']}, "
            f"dossier {self._dossier}.",
            level="ok",
        )

    def _mission(self):
        return self._data.mission(self.p["mission_id"])

    def _set(self, api, cle, valeur, repaint=True):
        """Point unique de changement d'un reglage : memoire, disque, rendu."""
        if self.p.get(cle) == valeur:
            return
        self.p[cle] = valeur
        api.set_setting(cle, valeur)
        if repaint:
            api.request_repaint()

    # ==================================================================
    # Cases On/Off
    # ==================================================================
    def overlay_elements(self, api):
        elems = [
            ("mission", "Mission active", None, ON_OFF),
            ("mission:zone", "Zone de mission", "mission", ON_OFF),
            ("mission:interdit", "Zones interdites", "mission", ON_OFF),
            ("cibles", "Cibles", None, ON_OFF),
        ]
        # Enfants dynamiques : une case par classe presente dans les donnees.
        # Pastille : couleur de la classe cochee, gris decochee.
        for classe in self._classes:
            couleur = dn.COULEUR_CLASSE.get(classe, (200, 200, 200))
            elems.append((f"cibles:{classe}", classe, "cibles", (couleur, GRIS)))
        elems += [
            ("trajet", "Trajectoire porteur", None, ON_OFF),
            ("hud", "HUD texte", None, ON_OFF),
            ("sidecar", "Marqueur SIDECAR de la selection", None, (255, 0, 255)),
        ]
        return elems

    # ==================================================================
    # Rendu principal (peut tourner dans le thread de pre-rendu : pas de Qt)
    # ==================================================================
    def render_overlay(self, api, frame_idx, size):
        if not self.p["rendu_actif"]:
            return None
        w, h = int(size[0]), int(size[1])
        if w <= 0 or h <= 0:
            return None
        ctx = {
            "api": api,
            "frame": int(frame_idx),
            "w": w,
            "h": h,
            "d": self._donnees(api),
            "alpha": int(255 * self.p["opacite"] / 100),
            "ep": max(1, int(self.p["epaisseur"])),
        }
        ctx["mission"] = ctx["d"].mission(self.p["mission_id"])
        canvas = np.zeros((h, w, 4), np.uint8)  # tableau neuf : le cache le garde
        for cle, methode in self.DESSINS:
            if api.element_enabled(cle):
                getattr(self, methode)(canvas, ctx)
        return canvas

    def _px(self, ctx, x, y):
        return int(x * (ctx["w"] - 1)), int(y * (ctx["h"] - 1))

    def _couleur(self, ctx, bgr):
        return (*bgr, ctx["alpha"])

    def _dessiner_zone(self, canvas, ctx):
        m = ctx["mission"]
        if m is None:
            return
        x0, y0, x1, y1 = m.zone
        actif = m.contient(ctx["frame"])
        ep = ctx["ep"] if actif else 1
        cv2.rectangle(
            canvas, self._px(ctx, x0, y0), self._px(ctx, x1, y1), self._couleur(ctx, m.couleur), ep
        )

    def _dessiner_interdits(self, canvas, ctx):
        m = ctx["mission"]
        if m is None:
            return
        for z in ctx["d"].zones.get(m.mission_id, []):
            pts = np.array([self._px(ctx, x, y) for x, y in z["points"]], np.int32)
            cv2.fillPoly(canvas, [pts], (0, 0, 200, ctx["alpha"] // 3))  # remplissage translucide
            cv2.polylines(canvas, [pts], True, self._couleur(ctx, (0, 0, 255)), 1, cv2.LINE_AA)

    def _dessiner_trajet(self, canvas, ctx):
        traj = ctx["d"].trajectoire
        if traj is None or not len(traj):
            return
        f = ctx["frame"]
        passe = traj[(traj[:, 0] <= f) & (traj[:, 0] >= f - 200)]
        if len(passe) >= 2:
            pts = np.array([self._px(ctx, x, y) for _f, x, y in passe], np.int32)
            cv2.polylines(canvas, [pts], False, self._couleur(ctx, (255, 255, 0)), 1, cv2.LINE_AA)
        courant = traj[traj[:, 0] == f]
        if len(courant):
            cv2.drawMarker(
                canvas,
                self._px(ctx, courant[0, 1], courant[0, 2]),
                self._couleur(ctx, (255, 255, 0)),
                cv2.MARKER_TRIANGLE_UP,
                18,
                2,
            )

    def _cibles_visibles(self, ctx, frame_idx=None):
        """Cibles de la mission active a une frame, filtrees par score et classe."""
        api, m = ctx["api"], ctx["mission"]
        f = ctx["frame"] if frame_idx is None else frame_idx
        seuil = self.p["score_min"] / 100.0
        out = []
        for c in ctx["d"].cibles.get(f, []):
            if m is not None and c["mission_id"] and c["mission_id"] != m.mission_id:
                continue
            if c["score"] < seuil or not api.element_enabled(f"cibles:{c['classe']}"):
                continue
            out.append(c)
        return out

    def _dessiner_cibles(self, canvas, ctx):
        ep, style = ctx["ep"], self.p["style"]
        for c in self._cibles_visibles(ctx):
            couleur = dn.COULEUR_CLASSE.get(c["classe"], (200, 200, 200))
            if c["cible_id"] == self._selection:
                couleur = (255, 0, 255)
            elif c["cible_id"] == self._hover:
                couleur = (0, 255, 255)
            col = self._couleur(ctx, couleur)
            x, y = self._px(ctx, c["x"], c["y"])
            if self.p["trainee"]:
                self._dessiner_trainee(canvas, ctx, c["cible_id"], col)
            r = 7 + ep
            if style == "carre":
                cv2.rectangle(canvas, (x - r, y - r), (x + r, y + r), col, ep)
            elif style == "croix":
                cv2.drawMarker(canvas, (x, y), col, cv2.MARKER_CROSS, 2 * r, ep)
            else:
                cv2.circle(canvas, (x, y), r, col, ep, cv2.LINE_AA)
            if self.p["labels"]:
                txt = f"{c['cible_id']} {c['classe']} {int(c['score'] * 100)}%"
                cv2.putText(
                    canvas,
                    txt,
                    (x + r + 3, y - 3),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.42,
                    col,
                    1,
                    cv2.LINE_AA,
                )

    def _dessiner_trainee(self, canvas, ctx, cible_id, col):
        pts = []
        cibles = ctx["d"].cibles
        for f in range(ctx["frame"] - int(self.p["longueur_trainee"]), ctx["frame"] + 1):
            for c in cibles.get(f, []):
                if c["cible_id"] == cible_id:
                    pts.append(self._px(ctx, c["x"], c["y"]))
                    break
        if len(pts) >= 2:
            cv2.polylines(
                canvas, [np.array(pts, np.int32)], False, col[:3] + (col[3] // 2,), 1, cv2.LINE_AA
            )

    def _dessiner_hud(self, canvas, ctx):
        m, f = ctx["mission"], ctx["frame"]
        col = self._couleur(ctx, _hex_bgr(self.p["couleur_hud"]))
        if m is None:
            lignes = ["Aucune mission chargee"]
        elif m.contient(f):
            n = len(self._cibles_visibles(ctx))
            lignes = [
                f"{m.mission_id} - {m.nom}",
                f"frame {f}  |  {int(100 * m.progression(f))}%  |  {n} cible(s)",
            ]
        else:
            lignes = [f"{m.mission_id} - {m.nom}", f"hors mission (frames {m.debut}-{m.fin})"]
        for i, txt in enumerate(lignes):
            cv2.putText(
                canvas,
                txt,
                (14, 28 + 24 * i),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.65,
                (0, 0, 0, col[3]),
                4,
                cv2.LINE_AA,
            )
            cv2.putText(
                canvas, txt, (14, 28 + 24 * i), cv2.FONT_HERSHEY_SIMPLEX, 0.65, col, 1, cv2.LINE_AA
            )

    # ==================================================================
    # Autres surfaces de dessin
    # ==================================================================
    def render_patch(self, api, frame_idx, size):
        """Badge BGR incruste dans le coin ``corner`` : mission + progression."""
        m = self._mission()
        if m is None or not self.p["rendu_actif"]:
            return None
        pw, ph = 200, 46
        patch = np.full((ph, pw, 3), 28, np.uint8)
        cv2.rectangle(patch, (0, 0), (pw - 1, ph - 1), m.couleur, 1)
        cv2.putText(
            patch,
            f"{m.mission_id} {m.nom}"[:26],
            (6, 18),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.45,
            (255, 255, 255),
            1,
            cv2.LINE_AA,
        )
        x1 = 6 + int((pw - 12) * m.progression(frame_idx))
        cv2.rectangle(patch, (6, 28), (pw - 7, 38), (70, 70, 70), -1)
        if m.contient(frame_idx):
            cv2.rectangle(patch, (6, 28), (x1, 38), m.couleur, -1)
        return patch

    def render_panel(self, api, frame_idx, size):
        """Mini-carte affichee DANS la carte du plugin (onglet Plugins)."""
        w = max(220, int(size[0]) if size and size[0] else 280)
        h = 150
        panel = np.full((h, w, 3), 22, np.uint8)
        frame = api.displayed_frame(frame_idx)
        if frame is not None and frame.size:
            panel[:] = cv2.resize(frame, (w, h), interpolation=cv2.INTER_AREA) // 3
        ctx = {
            "api": api,
            "frame": int(frame_idx),
            "w": w,
            "h": h,
            "d": self._data,
            "mission": self._mission(),
        }
        m = ctx["mission"]
        if m is not None:
            x0, y0, x1, y1 = m.zone
            cv2.rectangle(panel, self._px(ctx, x0, y0), self._px(ctx, x1, y1), m.couleur, 1)
        for c in self._cibles_visibles(ctx):
            cv2.circle(
                panel,
                self._px(ctx, c["x"], c["y"]),
                3,
                dn.COULEUR_CLASSE.get(c["classe"], (200, 200, 200)),
                -1,
            )
        titre = f"{m.mission_id} : {m.nom}" if m else "aucune mission"
        cv2.putText(
            panel, titre, (6, 16), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1, cv2.LINE_AA
        )
        return panel

    def get_overlays(self, api, frame_idx):
        """Formes au schema SIDECAR : dessinees par FrameViewer et exportees."""
        if self._selection is None or not api.element_enabled("sidecar"):
            return []
        ctx = {"api": api, "frame": int(frame_idx), "d": self._data, "mission": self._mission()}
        wimg, himg = api.image_size()
        for c in self._cibles_visibles(ctx):
            if c["cible_id"] == self._selection:
                x, y = int(c["x"] * (wimg - 1)), int(c["y"] * (himg - 1))
                return [
                    {
                        "type": "croix",
                        "points": [(x, y)],
                        "color": (255, 0, 255),
                        "thickness": 2,
                        "text": {"label": f"selection {c['cible_id']}", "x": 8, "y": 8, "size": 14},
                    }
                ]
        return []

    def get_multiview_overlays(self, api, views):
        """En multivue : la mission active ecrite dans chaque vue."""
        m = self._mission()
        if m is None:
            return []
        return [
            {
                "type": "texte_ecran",
                "view": v["index"],
                "label": f"{m.mission_id} | frame {v.get('frame_idx')}",
                "color": m.couleur,
            }
            for v in views.get("views", [])
        ]

    # ==================================================================
    # Actions, fichiers deposes
    # ==================================================================
    def menu_actions(self, api):
        return [
            ("Regenerer les donnees fictives", lambda: self._action_regenerer(api)),
            ("Exporter le rapport de la mission", lambda: self._exporter_rapport(api)),
            ("Infos sequence et entrees", lambda: self._infos(api)),
            ("Diagnostic environnement", lambda: api.log(api.env_report())),
        ]

    def _infos(self, api):
        """Tout ce que l'api sait de la sequence et des entrees, dans la console."""
        vues = api.views()
        api.log(
            f"sequence {api.source_name() or '(aucune)'} : {api.frame_count()} frame(s), "
            f"image {api.image_size()}, frame courante {api.current_frame_index()}, "
            f"mode {vues.get('mode')} ({vues.get('count', 0)} vue(s))."
        )
        api.log(f"entrees du manifest (cette vue) : {api.inputs()}")
        api.log(f"fichiers deposes sur le plugin : {self._deposes or 'aucun'}")

    def _action_regenerer(self, api):
        self._regenerer(api)
        if self.p["source"] != "fictif":
            api.log("source = fichiers : les donnees fictives ne sont pas affichees.", level="warn")
        self._recharger(api)

    def _exporter_rapport(self, api):
        m = self._mission()
        if m is None:
            api.log("rapport : aucune mission active.", level="warn")
            return None
        dossier = os.path.join(api.plugin_dir(), "data", "rapports")
        os.makedirs(dossier, exist_ok=True)
        chemin = os.path.join(dossier, f"rapport_{m.mission_id}.csv")
        classes = self._classes
        ctx = {"api": api, "d": self._data, "mission": m, "frame": 0}
        with open(chemin, "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(["frame", "n_cibles", "score_moyen", *classes])
            for fr in range(m.debut, m.fin + 1):
                rows = self._cibles_visibles(ctx, fr)
                moyenne = sum(c["score"] for c in rows) / len(rows) if rows else 0.0
                w.writerow(
                    [
                        fr,
                        len(rows),
                        f"{moyenne:.3f}",
                        *[sum(c["classe"] == k for c in rows) for k in classes],
                    ]
                )
        api.log(f"rapport ecrit : {chemin}", level="ok")
        api.status(f"Rapport {m.mission_id} : {chemin}", 5000)
        return chemin

    def accepts_drop(self, api, path):
        return dn.type_fichier(str(path)) is not None

    def on_drop(self, api, path):
        cle = dn.type_fichier(str(path))
        if cle == "cibles":
            with open(path, encoding="utf-8-sig") as f:
                tete = f.readline()
            if not {"frame", "x", "y"} <= {
                c.strip() for c in tete.replace("\t", ",").replace(";", ",").split(",")
            }:
                mapping = api.map_csv_columns(
                    path,
                    ["frame", "x", "y"],
                    optional_roles=["mission_id", "cible_id", "classe", "score"],
                    remember_key="ultra_cibles",
                    title="Colonnes des cibles",
                )
                if mapping is None:
                    api.log(
                        f"depot annule : colonnes de {os.path.basename(path)} non associees.",
                        level="warn",
                    )
                    return
                self._mapping_cibles = mapping
        self._deposes[cle] = path
        api.log(f"fichier depose : {os.path.basename(path)} -> entree '{cle}'.", level="ok")
        if self.p["source"] != "fichiers":
            api.log(
                "la source est 'fictif' : choisis 'Fichiers' dans le dock pour l'utiliser.",
                level="warn",
            )
        self._recharger(api)

    # ==================================================================
    # Souris et clavier
    # ==================================================================
    def _cible_sous(self, api, frame_idx, x, y):
        wimg, himg = api.image_size()
        if wimg <= 0 or himg <= 0:
            return None
        ctx = {"api": api, "frame": int(frame_idx), "d": self._data, "mission": self._mission()}
        best, dist = None, 15.0
        for c in self._cibles_visibles(ctx):
            dd = float(np.hypot(c["x"] * (wimg - 1) - x, c["y"] * (himg - 1) - y))
            if dd < dist:
                best, dist = c["cible_id"], dd
        return best

    def on_view_hover(self, api, frame_idx, x, y):
        cible = self._cible_sous(api, frame_idx, x, y)
        if cible != self._hover:  # ne repeindre que si ca change
            self._hover = cible
            api.request_repaint()

    def on_view_click(self, api, frame_idx, x, y):
        cible = self._cible_sous(api, frame_idx, x, y)
        self._selection = None if cible == self._selection else cible
        api.status(f"Selection : {self._selection or 'aucune'}")
        api.request_repaint()

    def on_view_key(self, api, frame_idx, key, text):
        t = (text or "").lower()
        if t in ("n", "p"):
            self._changer_mission(api, +1 if t == "n" else -1)
        elif t == "c":
            self._selection = None
            api.request_repaint()
        elif t == "l":
            self._set(api, "labels", not self.p["labels"])
            self._sync_widgets(api)
        elif t == "b":
            self._set(api, "boucler", not self.p["boucler"])
            self._sync_widgets(api)
        else:
            return False  # touche non geree : elle continue son chemin
        return True

    def _changer_mission(self, api, pas):
        ids = [m.mission_id for m in self._data.missions]
        if not ids:
            return
        i = ids.index(self.p["mission_id"]) if self.p["mission_id"] in ids else 0
        self._choisir_mission(api, ids[(i + pas) % len(ids)])

    def _choisir_mission(self, api, mission_id):
        self._set(api, "mission_id", mission_id)
        self._selection = None
        m = self._mission()
        if m is not None:
            api.log(f"mission -> {m.mission_id} ({m.nom}, frames {m.debut}-{m.fin}).", level="ok")
            if self.p["suivre"]:
                api.go_to_frame(m.debut)
        self._sync_widgets(api)

    # ==================================================================
    # Suivi de la frame (thread interface)
    # ==================================================================
    def on_frame_changed(self, api, frame_idx):
        m = self._mission()
        if m is not None and self.p["boucler"] and frame_idx > m.fin:
            api.go_to_frame(m.debut)  # rappelle on_frame_changed avec m.debut
            return
        # Le pre-rendu a pu relire des donnees : republie les classes ici, en
        # thread interface (refresh_elements touche des widgets).
        self._publier_classes(api)
        self._maj_frame(api, frame_idx)

    # ==================================================================
    # Docks : gauche (reglages), haut (timeline), bas (journal)
    # ==================================================================
    def build_panel(self, api):
        from PySide6 import QtWidgets

        self._ui = {}
        api.add_dock(self._dock_reglages(api), "Missions : reglages", area="left")
        api.add_dock(self._dock_timeline(api), "Missions : timeline", area="top")
        api.add_dock(self._dock_journal(api), "Missions : journal", area="bottom")
        self._sync_widgets(api)
        api.log(f"build_panel : 3 docks (gauche, haut, bas), Qt {QtWidgets.__name__}.")

    def _toggle(self, texte, cle, api, sous=None):
        """Bouton coche/decoche vert/rouge relie au reglage ``cle``."""
        from PySide6 import QtWidgets

        btn = QtWidgets.QPushButton(texte)
        btn.setCheckable(True)
        btn.setStyleSheet(
            "QPushButton{background:#7a2b2b;color:white;border-radius:3px;padding:3px 8px;}"
            "QPushButton:checked{background:#2b7a3d;}"
            "QPushButton:disabled{background:#444;color:#888;}"
        )

        def changed(on):
            self._set(api, cle, bool(on))
            for b in sous or []:
                b.setEnabled(bool(on))  # sous-boutons actifs seulement si le parent l'est

        btn.toggled.connect(changed)
        self._ui[f"toggle:{cle}"] = btn
        return btn

    def _dock_reglages(self, api):
        from PySide6 import QtCore, QtWidgets

        box = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(box)

        # --- source des donnees
        g_src = QtWidgets.QGroupBox("Source des donnees")
        ls = QtWidgets.QVBoxLayout(g_src)
        r_fictif = QtWidgets.QRadioButton("Donnees fictives du plugin (data/)")
        r_fichiers = QtWidgets.QRadioButton("Fichiers deposes / entrees")
        grp = QtWidgets.QButtonGroup(box)  # exclusif : un seul coche
        for r, val in ((r_fictif, "fictif"), (r_fichiers, "fichiers")):
            grp.addButton(r)
            ls.addWidget(r)
            r.toggled.connect(lambda on, v=val: on and self._changer_source(api, v))
        ligne = QtWidgets.QHBoxLayout()
        seed = QtWidgets.QSpinBox()
        seed.setRange(0, 9999)
        seed.setPrefix("seed ")
        seed.valueChanged.connect(lambda v: self._set(api, "seed", int(v), repaint=False))
        regen = QtWidgets.QPushButton("Regenerer")
        regen.clicked.connect(lambda: self._action_regenerer(api))
        ligne.addWidget(seed)
        ligne.addWidget(regen)
        ls.addLayout(ligne)
        etat = QtWidgets.QLabel()
        etat.setWordWrap(True)
        etat.setStyleSheet("color:#9ab;font-size:11px;")
        ls.addWidget(etat)
        lay.addWidget(g_src)
        self._ui.update(r_fictif=r_fictif, r_fichiers=r_fichiers, seed=seed, etat=etat)

        # --- mission
        g_mis = QtWidgets.QGroupBox("Mission")
        lm = QtWidgets.QVBoxLayout(g_mis)
        combo = QtWidgets.QComboBox()
        combo.activated.connect(lambda i: self._choisir_mission(api, combo.itemData(i)))
        lm.addWidget(combo)
        info = QtWidgets.QLabel()
        info.setWordWrap(True)
        lm.addWidget(info)
        nav = QtWidgets.QHBoxLayout()
        for txt, fn in (
            ("<", lambda: self._changer_mission(api, -1)),
            ("Debut", lambda: self._mission() and api.go_to_frame(self._mission().debut)),
            ("Fin", lambda: self._mission() and api.go_to_frame(self._mission().fin)),
            (">", lambda: self._changer_mission(api, +1)),
        ):
            b = QtWidgets.QPushButton(txt)
            b.clicked.connect(fn)
            nav.addWidget(b)
        lm.addLayout(nav)
        lay.addWidget(g_mis)
        self._ui.update(combo=combo, info=info)

        # --- interrupteur general + sous-boutons
        g_opt = QtWidgets.QGroupBox("Options (sous l'interrupteur)")
        lo = QtWidgets.QGridLayout(g_opt)
        sous = [
            self._toggle("Suivre", "suivre", api),
            self._toggle("Boucler", "boucler", api),
            self._toggle("Labels", "labels", api),
            self._toggle("Trainee", "trainee", api),
        ]
        lo.addWidget(self._toggle("Rendu du plugin", "rendu_actif", api, sous=sous), 0, 0, 1, 2)
        for i, b in enumerate(sous):
            lo.addWidget(b, 1 + i // 2, i % 2)
        lay.addWidget(g_opt)

        # --- reglages numeriques
        g_reg = QtWidgets.QGroupBox("Reglages")
        form = QtWidgets.QFormLayout(g_reg)

        def slider(cle, lo_, hi, suffixe):
            s = QtWidgets.QSlider(QtCore.Qt.Horizontal)
            s.setRange(lo_, hi)
            lbl = QtWidgets.QLabel()

            def changed(v):
                lbl.setText(f"{v}{suffixe}")
                self._set(api, cle, int(v))

            s.valueChanged.connect(changed)
            row = QtWidgets.QHBoxLayout()
            row.addWidget(s, 1)
            row.addWidget(lbl)
            self._ui[f"slider:{cle}"] = (s, lbl, suffixe)
            return row

        form.addRow("Score min", slider("score_min", 0, 100, " %"))
        form.addRow("Opacite", slider("opacite", 10, 100, " %"))
        form.addRow("Epaisseur", slider("epaisseur", 1, 6, " px"))
        form.addRow("Trainee", slider("longueur_trainee", 0, 120, " fr"))
        style = QtWidgets.QComboBox()
        style.addItems(STYLES)
        style.currentTextChanged.connect(lambda t: self._set(api, "style", t))
        form.addRow("Style", style)
        couleur = QtWidgets.QPushButton()
        couleur.clicked.connect(lambda: self._choisir_couleur(api))
        form.addRow("Couleur HUD", couleur)
        lay.addWidget(g_reg)
        self._ui.update(style=style, couleur=couleur)

        bas = QtWidgets.QHBoxLayout()
        reset = QtWidgets.QPushButton("Reglages par defaut")
        reset.clicked.connect(lambda: self._reinitialiser(api))
        rapport = QtWidgets.QPushButton("Exporter rapport")
        rapport.clicked.connect(lambda: self._exporter_rapport(api))
        bas.addWidget(reset)
        bas.addWidget(rapport)
        lay.addLayout(bas)
        lay.addStretch(1)
        aide = QtWidgets.QLabel("Touches : n / p mission, c deselection, l labels, b boucle.")
        aide.setStyleSheet("color:#888;font-size:10px;")
        lay.addWidget(aide)
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(box)
        return scroll

    def _dock_timeline(self, api):
        from PySide6 import QtGui, QtWidgets

        plugin = self

        class Timeline(QtWidgets.QWidget):
            """Une ligne par mission, le curseur de frame, clic = aller a la frame."""

            def __init__(self):
                super().__init__()
                self.setMinimumHeight(74)
                self.cur = 0

            def _n(self):
                return max(
                    1, api.frame_count() or max((m.fin for m in plugin._data.missions), default=1)
                )

            def paintEvent(self, _e):
                p = QtGui.QPainter(self)
                p.fillRect(self.rect(), QtGui.QColor("#1b1b1b"))
                ms = plugin._data.missions
                n, w = self._n(), self.width()
                lane = max(10, (self.height() - 8) // max(1, len(ms)))
                for i, m in enumerate(ms):
                    b, g, r = m.couleur
                    col = QtGui.QColor(r, g, b)
                    if m.mission_id != plugin.p["mission_id"]:
                        col.setAlpha(90)
                    x0, x1 = int(m.debut / n * w), int((m.fin + 1) / n * w)
                    p.fillRect(x0, 4 + i * lane, max(2, x1 - x0), lane - 3, col)
                    p.setPen(QtGui.QColor("white"))
                    p.drawText(x0 + 4, 4 + i * lane + lane - 6, f"{m.mission_id} {m.nom}")
                p.setPen(QtGui.QPen(QtGui.QColor("#ffd23c"), 2))
                x = int((self.cur + 0.5) / n * w)
                p.drawLine(x, 0, x, self.height())
                p.end()

            def mousePressEvent(self, e):
                n = self._n()
                frame = int(e.position().x() / max(1, self.width()) * n)
                ms = plugin._data.missions
                lane = max(10, (self.height() - 8) // max(1, len(ms)))
                i = int((e.position().y() - 4) // lane)
                if (
                    0 <= i < len(ms)
                    and ms[i].contient(frame)
                    and ms[i].mission_id != plugin.p["mission_id"]
                ):
                    plugin._set(api, "mission_id", ms[i].mission_id)
                    plugin._sync_widgets(api)
                api.go_to_frame(frame)

        tl = Timeline()
        tl.setToolTip("Clic : aller a cette frame (et choisir la mission de la ligne).")
        self._ui["timeline"] = tl
        wrap = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(wrap)
        lay.setContentsMargins(4, 2, 4, 2)
        lay.addWidget(tl)
        wrap.setMaximumHeight(110)
        return wrap

    def _dock_journal(self, api):
        from PySide6 import QtWidgets

        box = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(box)
        lay.setContentsMargins(4, 2, 4, 2)
        seule = QtWidgets.QCheckBox("Mission active seulement")
        seule.toggled.connect(
            lambda on: (
                self._set(api, "journal_mission_seule", bool(on), repaint=False),
                self._remplir_journal(api),
            )
        )
        lay.addWidget(seule)
        table = QtWidgets.QTableWidget(0, 4)
        table.setHorizontalHeaderLabels(["Frame", "Niveau", "Mission", "Message"])
        table.horizontalHeader().setStretchLastSection(True)
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        table.cellDoubleClicked.connect(lambda r, _c: api.go_to_frame(int(table.item(r, 0).text())))
        table.setToolTip("Double-clic : aller a la frame de l'evenement.")
        lay.addWidget(table)
        box.setMaximumHeight(220)
        self._ui.update(journal=table, journal_seule=seule)
        return box

    # ------------------------------------------------------------------ docks : etat
    def _changer_source(self, api, source):
        if source == self.p["source"]:
            return
        self._set(api, "source", source, repaint=False)
        api.log(f"source des donnees -> {source}.", level="ok")
        self._recharger(api)

    def _choisir_couleur(self, api):
        from PySide6 import QtGui, QtWidgets

        c = QtWidgets.QColorDialog.getColor(
            QtGui.QColor(self.p["couleur_hud"]), None, "Couleur du HUD"
        )
        if c.isValid():
            self._set(api, "couleur_hud", c.name())
            self._sync_widgets(api)

    def _reinitialiser(self, api):
        source = self.p["source"]
        for cle, val in PARAMS.items():
            self._set(api, cle, val, repaint=False)
        api.log("reglages remis par defaut.", level="ok")
        if source != self.p["source"]:
            self._recharger(api)
        else:
            self._sync_widgets(api)
            api.request_repaint()

    def _vivant(self, cle):
        """Widget du dock encore present (le dock a pu etre detruit)."""
        w = self._ui.get(cle)
        if w is None:
            return None
        try:
            (w[0] if isinstance(w, tuple) else w).objectName()
        except RuntimeError:
            self._ui.pop(cle, None)
            return None
        return w

    def _sync_widgets(self, api):
        """Recopie self.p dans les widgets, signaux bloques (pas de boucle)."""
        if not self._ui:
            return
        p = self.p
        for cle in ("r_fictif", "r_fichiers"):
            w = self._vivant(cle)
            if w is not None:
                w.blockSignals(True)
                w.setChecked(p["source"] == ("fictif" if cle == "r_fictif" else "fichiers"))
                w.blockSignals(False)
        w = self._vivant("seed")
        if w is not None:
            w.blockSignals(True)
            w.setValue(int(p["seed"]))
            w.blockSignals(False)
        w = self._vivant("etat")
        if w is not None:
            d = self._data
            w.setText(
                f"{len(d.missions)} mission(s), {sum(len(v) for v in d.cibles.values())} positions de cibles (toutes frames), "
                f"{sum(len(v) for v in d.zones.values())} zone(s), "
                f"trajectoire {'oui' if d.trajectoire is not None else 'non'}, "
                f"{len(d.evenements)} evenement(s), {len(d.erreurs)} erreur(s) de lecture."
            )
        combo = self._vivant("combo")
        if combo is not None:
            combo.blockSignals(True)
            combo.clear()
            for m in self._data.missions:
                combo.addItem(f"{m.mission_id} - {m.nom}", m.mission_id)
            combo.setCurrentIndex(max(0, combo.findData(p["mission_id"])))
            combo.blockSignals(False)
        for cle, w in list(self._ui.items()):
            if cle.startswith("toggle:") and self._vivant(cle) is not None:
                w.blockSignals(True)
                w.setChecked(bool(p[cle[7:]]))
                w.blockSignals(False)
                if cle != "toggle:rendu_actif":
                    w.setEnabled(bool(p["rendu_actif"]))
            elif cle.startswith("slider:") and self._vivant(cle) is not None:
                s, lbl, suffixe = w
                s.blockSignals(True)
                s.setValue(int(p[cle[7:]]))
                s.blockSignals(False)
                lbl.setText(f"{int(p[cle[7:]])}{suffixe}")
        w = self._vivant("style")
        if w is not None:
            w.blockSignals(True)
            w.setCurrentText(p["style"])
            w.blockSignals(False)
        w = self._vivant("couleur")
        if w is not None:
            w.setText(p["couleur_hud"])
            w.setStyleSheet(f"background:{p['couleur_hud']};color:black;")
        w = self._vivant("journal_seule")
        if w is not None:
            w.blockSignals(True)
            w.setChecked(bool(p["journal_mission_seule"]))
            w.blockSignals(False)
        self._remplir_journal(api)
        self._maj_frame(api, api.current_frame_index())

    def _remplir_journal(self, api):
        from PySide6 import QtGui, QtWidgets

        table = self._vivant("journal")
        if table is None:
            return
        mid = self.p["mission_id"]
        evts = [
            e for e in self._data.evenements if not self.p["journal_mission_seule"] or e[2] == mid
        ]
        table.setRowCount(len(evts))
        for r, (fr, niv, m, msg) in enumerate(evts):
            for c, val in enumerate((str(fr), niv, m, msg)):
                item = QtWidgets.QTableWidgetItem(val)
                if c == 1:
                    item.setForeground(QtGui.QColor(NIVEAU_COULEUR.get(niv, "#ccc")))
                table.setItem(r, c, item)

    def _maj_frame(self, api, frame_idx):
        """Ce qui suit la frame dans les docks : info mission, curseur, journal."""
        m = self._mission()
        info = self._vivant("info")
        if info is not None:
            if m is None:
                info.setText("Aucune mission.")
            else:
                etat = (
                    f"{int(100 * m.progression(frame_idx))}%"
                    if m.contient(frame_idx)
                    else "hors mission"
                )
                info.setText(
                    f"Frames {m.debut}-{m.fin}, priorite {m.priorite}. Frame {frame_idx} : {etat}."
                )
        tl = self._vivant("timeline")
        if tl is not None:
            tl.cur = int(frame_idx)
            tl.update()
        table = self._vivant("journal")
        if table is not None and table.rowCount():
            # selectionne le dernier evenement deja passe
            ligne = -1
            for r in range(table.rowCount()):
                if int(table.item(r, 0).text()) <= frame_idx:
                    ligne = r
            if ligne >= 0 and table.currentRow() != ligne:
                table.blockSignals(True)
                table.selectRow(ligne)
                table.blockSignals(False)


PLUGIN = DemoUltraCompletPlugin  # le loader cherche cet attribut
