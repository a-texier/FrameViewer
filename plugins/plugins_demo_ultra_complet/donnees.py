# -*- coding: utf-8 -*-
#### Aurelien Texier
#### Date : 2026-11-24
#### Obj  : donnees fictives et lecteurs multi-formats du plugin demo_ultra_complet
"""Donnees du plugin demo_ultra_complet, sans Qt : utilisable depuis le thread
de pre-rendu et depuis un test pytest.

Un module a cote de plugin.py s'importe normalement (``import donnees``) : le
loader met le dossier du plugin en tete de sys.path pendant le chargement et
oublie les anciens modules freres a chaque Reload.

Cinq formats, un par type de donnee, pour montrer qu'une entree de plugin
transporte un CHEMIN et que le plugin lit le format lui-meme :

  missions.csv     mission_id,nom,frame_debut,frame_fin,couleur,x0,y0,x1,y1,priorite
  cibles.tsv       frame  mission_id  cible_id  classe  x  y  score   (tabulations)
  zones.json       {"M1": [{"nom": "...", "points": [[x, y], ...]}], ...}
  trajectoire.npy  float32 (n, 3) : frame, x, y du porteur
  evenements.txt   frame;niveau;mission_id;message   (# = commentaire)

Toutes les coordonnees sont des fractions de l'image (0..1) : le dessin reste
aligne quelle que soit la taille de la sequence.
"""

from __future__ import annotations

import csv
import json
import os
from dataclasses import dataclass, field

import numpy as np

CLASSES = ("vehicule", "personne", "bateau", "drone")
# BGR, utilise pour le dessin et pour la pastille des cases
COULEUR_CLASSE = {
    "vehicule": (60, 200, 255),
    "personne": (80, 255, 80),
    "bateau": (255, 160, 60),
    "drone": (220, 90, 255),
}
FICHIERS = {
    "missions": "missions.csv",
    "cibles": "cibles.tsv",
    "zones": "zones.json",
    "trajectoire": "trajectoire.npy",
    "evenements": "evenements.txt",
}
_MISSIONS = (
    ("M1", "Reconnaissance nord", 0.00, 0.30, "#3cb4ff", (0.05, 0.05, 0.55, 0.45), 2),
    ("M2", "Escorte convoi", 0.22, 0.52, "#50e050", (0.30, 0.35, 0.95, 0.75), 1),
    ("M3", "Surveillance port", 0.52, 0.80, "#ffa040", (0.10, 0.50, 0.60, 0.95), 3),
    ("M4", "Retour base", 0.80, 1.00, "#d060ff", (0.45, 0.10, 0.95, 0.60), 2),
)


@dataclass
class Mission:
    mission_id: str
    nom: str
    debut: int
    fin: int
    couleur: tuple  # BGR
    zone: tuple  # x0, y0, x1, y1 en fractions
    priorite: int = 1

    def contient(self, frame_idx: int) -> bool:
        return self.debut <= frame_idx <= self.fin

    def progression(self, frame_idx: int) -> float:
        span = max(1, self.fin - self.debut)
        return min(1.0, max(0.0, (frame_idx - self.debut) / span))


@dataclass
class Donnees:
    """Tout ce que le rendu lit. Construit en une fois, jamais modifie ensuite :
    le thread de pre-rendu peut le lire sans verrou."""

    missions: list = field(default_factory=list)
    cibles: dict = field(default_factory=dict)  # frame -> [dict]
    zones: dict = field(default_factory=dict)  # mission_id -> [{"nom", "points"}]
    trajectoire: np.ndarray | None = None  # (n, 3) frame, x, y
    evenements: list = field(default_factory=list)  # [(frame, niveau, mission_id, msg)]
    erreurs: list = field(default_factory=list)  # messages de lecture, pour la console

    def mission(self, mission_id: str | None):
        return next((m for m in self.missions if m.mission_id == mission_id), None)

    def classes(self) -> list:
        vues = {c["classe"] for rows in self.cibles.values() for c in rows}
        return [c for c in CLASSES if c in vues] + sorted(vues - set(CLASSES))


# ------------------------------------------------------------------ generation


def generer(dossier: str, n_frames: int = 600, seed: int = 7) -> dict:
    """Ecrit les cinq fichiers fictifs dans ``dossier`` et renvoie leurs chemins."""
    os.makedirs(dossier, exist_ok=True)
    n = max(40, int(n_frames))
    rng = np.random.RandomState(int(seed))
    chemins = {k: os.path.join(dossier, v) for k, v in FICHIERS.items()}
    missions = []
    for mid, nom, a, b, hexa, zone, prio in _MISSIONS:
        missions.append((mid, nom, int(a * (n - 1)), int(b * (n - 1)), hexa, zone, prio))

    with open(chemins["missions"], "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "mission_id",
                "nom",
                "frame_debut",
                "frame_fin",
                "couleur",
                "x0",
                "y0",
                "x1",
                "y1",
                "priorite",
            ]
        )
        for mid, nom, d, fin, hexa, (x0, y0, x1, y1), prio in missions:
            w.writerow([mid, nom, d, fin, hexa, x0, y0, x1, y1, prio])

    with open(chemins["cibles"], "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, delimiter="\t")
        w.writerow(["frame", "mission_id", "cible_id", "classe", "x", "y", "score"])
        for mid, _nom, d, fin, _hexa, (x0, y0, x1, y1), _prio in missions:
            for k in range(rng.randint(3, 7)):
                classe = CLASSES[rng.randint(len(CLASSES))]
                cx, cy = rng.uniform(x0, x1), rng.uniform(y0, y1)
                ax, ay = rng.uniform(0.02, 0.12), rng.uniform(0.02, 0.10)
                phase, vitesse = rng.uniform(0, 6.28), rng.uniform(0.02, 0.08)
                base = rng.uniform(0.35, 0.95)
                for fr in range(d, fin + 1):
                    t = fr * vitesse + phase
                    x = min(0.99, max(0.01, cx + ax * np.cos(t)))
                    y = min(0.99, max(0.01, cy + ay * np.sin(1.3 * t)))
                    score = min(1.0, max(0.0, base + 0.08 * np.sin(t * 0.7)))
                    w.writerow(
                        [fr, mid, f"{mid}-{k}", classe, f"{x:.4f}", f"{y:.4f}", f"{score:.3f}"]
                    )

    zones = {}
    for mid, _nom, _d, _fin, _hexa, (x0, y0, x1, y1), _prio in missions:
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        r = min(x1 - x0, y1 - y0) / 5
        pts = [
            [round(cx + r * np.cos(a), 4), round(cy + 0.8 * r * np.sin(a), 4)]
            for a in np.linspace(0, 2 * np.pi, 7)[:-1]
        ]
        zones[mid] = [{"nom": f"Interdit {mid}", "points": pts}]
    with open(chemins["zones"], "w", encoding="utf-8") as f:
        json.dump(zones, f, indent=1)

    frames = np.arange(n, dtype=np.float32)
    t = frames / max(1, n - 1)
    traj = np.stack(
        [frames, 0.5 + 0.38 * np.cos(2 * np.pi * t), 0.5 + 0.30 * np.sin(4 * np.pi * t)], axis=1
    ).astype(np.float32)
    np.save(chemins["trajectoire"], traj)

    niveaux = ("info", "ok", "warn", "error")
    with open(chemins["evenements"], "w", encoding="utf-8") as f:
        f.write("# frame;niveau;mission_id;message\n")
        for mid, nom, d, fin, _hexa, _zone, _prio in missions:
            f.write(f"{d};ok;{mid};Debut de mission : {nom}\n")
            for fr in sorted(rng.choice(range(d + 1, max(d + 2, fin)), size=4, replace=False)):
                niv = niveaux[rng.randint(len(niveaux))]
                f.write(f"{int(fr)};{niv};{mid};Evenement {niv} a la frame {int(fr)}\n")
            f.write(f"{fin};info;{mid};Fin de mission : {nom}\n")
    return chemins


# ------------------------------------------------------------------ lecture


def _hex_bgr(text: str, defaut=(200, 200, 200)) -> tuple:
    t = str(text or "").strip().lstrip("#")
    if len(t) != 6:
        return defaut
    try:
        r, g, b = int(t[0:2], 16), int(t[2:4], 16), int(t[4:6], 16)
    except ValueError:
        return defaut
    return (b, g, r)


def _delimiteur(chemin: str) -> str:
    """Virgule, point-virgule ou tabulation, devine sur la 1re ligne."""
    with open(chemin, encoding="utf-8-sig", newline="") as f:
        tete = f.readline()
    return max(("\t", ";", ","), key=tete.count) if tete else ","


def lire_missions(chemin: str, erreurs: list) -> list:
    missions = []
    with open(chemin, encoding="utf-8-sig", newline="") as f:
        for i, row in enumerate(csv.DictReader(f, delimiter=_delimiteur(chemin)), start=2):
            try:
                zone = tuple(float(row[k]) for k in ("x0", "y0", "x1", "y1"))
                missions.append(
                    Mission(
                        mission_id=row["mission_id"].strip(),
                        nom=row.get("nom", "").strip() or row["mission_id"],
                        debut=int(row["frame_debut"]),
                        fin=int(row["frame_fin"]),
                        couleur=_hex_bgr(row.get("couleur")),
                        zone=zone,
                        priorite=int(row.get("priorite") or 1),
                    )
                )
            except (KeyError, TypeError, ValueError) as e:
                erreurs.append(f"{os.path.basename(chemin)} ligne {i} ignoree : {e!r}")
    return sorted(missions, key=lambda m: (m.debut, m.mission_id))


def lire_cibles(chemin: str, erreurs: list, mapping: dict | None = None) -> dict:
    """``mapping`` : role -> nom de colonne reel (api.map_csv_columns), None =
    colonnes standard."""
    roles = ("frame", "mission_id", "cible_id", "classe", "x", "y", "score")
    col = {r: (mapping or {}).get(r) or r for r in roles}
    par_frame = {}
    with open(chemin, encoding="utf-8-sig", newline="") as f:
        for i, row in enumerate(csv.DictReader(f, delimiter=_delimiteur(chemin)), start=2):
            try:
                fr = int(float(row[col["frame"]]))
                cible = {
                    "mission_id": (row.get(col["mission_id"]) or "").strip(),
                    "cible_id": (row.get(col["cible_id"]) or f"c{i}").strip(),
                    "classe": (row.get(col["classe"]) or "inconnu").strip(),
                    "x": float(row[col["x"]]),
                    "y": float(row[col["y"]]),
                    "score": float(row.get(col["score"]) or 1.0),
                }
            except (KeyError, TypeError, ValueError) as e:
                if len(erreurs) < 20:
                    erreurs.append(f"{os.path.basename(chemin)} ligne {i} ignoree : {e!r}")
                continue
            par_frame.setdefault(fr, []).append(cible)
    return par_frame


def lire_zones(chemin: str, erreurs: list) -> dict:
    with open(chemin, encoding="utf-8") as f:
        brut = json.load(f)
    zones = {}
    for mid, liste in (brut or {}).items():
        for z in liste or []:
            try:
                pts = [(float(x), float(y)) for x, y in z["points"]]
            except (KeyError, TypeError, ValueError) as e:
                erreurs.append(f"zone {mid} ignoree : {e!r}")
                continue
            zones.setdefault(str(mid), []).append({"nom": str(z.get("nom", mid)), "points": pts})
    return zones


def lire_trajectoire(chemin: str, erreurs: list):
    arr = np.load(chemin, allow_pickle=False)
    if arr.ndim != 2 or arr.shape[1] < 3:
        erreurs.append(f"trajectoire de forme {arr.shape} : (n, 3) attendu")
        return None
    return arr[:, :3].astype(np.float32)


def lire_evenements(chemin: str, erreurs: list) -> list:
    out = []
    with open(chemin, encoding="utf-8") as f:
        for i, ligne in enumerate(f, start=1):
            ligne = ligne.strip()
            if not ligne or ligne.startswith("#"):
                continue
            parts = ligne.split(";", 3)
            if len(parts) != 4:
                erreurs.append(f"{os.path.basename(chemin)} ligne {i} ignoree : 4 champs attendus")
                continue
            try:
                out.append((int(parts[0]), parts[1].strip(), parts[2].strip(), parts[3].strip()))
            except ValueError:
                erreurs.append(f"{os.path.basename(chemin)} ligne {i} ignoree : frame invalide")
    return sorted(out)


_LECTEURS = {
    "missions": lire_missions,
    "zones": lire_zones,
    "trajectoire": lire_trajectoire,
    "evenements": lire_evenements,
}


def charger(chemins: dict, mapping_cibles: dict | None = None) -> Donnees:
    """Lit les fichiers presents dans ``chemins`` (cle -> chemin ou None).
    Un fichier absent laisse sa donnee vide ; une erreur de lecture est notee
    dans ``Donnees.erreurs`` au lieu d'etre ignoree."""
    d = Donnees()
    for cle in FICHIERS:
        chemin = chemins.get(cle)
        if not chemin:
            continue
        if not os.path.isfile(chemin):
            d.erreurs.append(f"{cle} : fichier introuvable {chemin}")
            continue
        try:
            if cle == "cibles":
                d.cibles = lire_cibles(chemin, d.erreurs, mapping_cibles)
            else:
                setattr(d, cle, _LECTEURS[cle](chemin, d.erreurs))
        except (OSError, ValueError) as e:
            d.erreurs.append(f"{cle} : lecture impossible ({os.path.basename(chemin)}) : {e!r}")
    return d


def signature(chemins: dict) -> tuple:
    """(cle, chemin, date de modif) : change des qu'un fichier est remplace."""
    sig = []
    for cle in sorted(chemins):
        p = chemins[cle]
        try:
            sig.append((cle, p, os.path.getmtime(p) if p else None))
        except OSError:
            sig.append((cle, p, None))
    return tuple(sig)


def type_fichier(chemin: str) -> str | None:
    """Entree a laquelle rattacher un fichier glisse-depose, ou None."""
    ext = os.path.splitext(chemin)[1].lower()
    if ext == ".json":
        return "zones"
    if ext == ".npy":
        return "trajectoire"
    if ext in (".txt", ".log"):
        return "evenements"
    if ext in (".csv", ".tsv"):
        try:
            with open(chemin, encoding="utf-8-sig") as f:
                tete = f.readline().lower()
        except OSError:
            return None
        return "missions" if "frame_debut" in tete else "cibles"
    return None
