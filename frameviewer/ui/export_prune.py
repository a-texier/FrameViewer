# -*- coding: utf-8 -*-
#### Aurelien Texier
#### Date : 2026-11-10
#### Obj  : option Elaguer (1 frame sur N) commune aux exports
"""Option "Elaguer" commune aux dialogues d'export (Convertir, Extraire,
morceaux, ROI) : ne garder qu'une frame sur N de la plage choisie.

La cadence MP4 reste une simple metadonnee : l'elagage est le seul reglage
qui change le nombre de frames ecrites. Le choix est memorise dans les
reglages utilisateur (groupe ``params``, remis a zero avec les autres)."""

from PySide6 import QtCore, QtWidgets

from frameviewer.core.export_formats import pruned_count
from frameviewer.ui.i18n import set_ui_text

PRUNE_ON_KEY = "params/export_prune_on"
PRUNE_STEP_KEY = "params/export_prune_step"
DEFAULT_STEP = 2


def _as_bool(value):
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def _as_step(value):
    try:
        return max(2, int(value))
    except (TypeError, ValueError):
        return DEFAULT_STEP


def settings_of(mw):
    """Reglages utilisateur de la fenetre principale, ou None (tests, mw factice)."""
    getter = getattr(mw, "_plugin_settings", None)
    if not callable(getter):
        return None
    try:
        return getter()
    except (OSError, RuntimeError):
        return None


class PruneOptions(QtWidgets.QWidget):
    """Case "Elaguer" + champ N (actif seulement quand la case est cochee)
    + nombre de frames en sortie.

    counts : longueur de chaque plage exportee (une seule pour un clip, une
    par morceau) ; le total affiche est la somme des frames gardees par plage.
    """

    changed = QtCore.Signal()

    def __init__(self, counts, settings=None, parent=None):
        super().__init__(parent)
        self._counts = [max(0, int(c)) for c in counts]
        self._settings = settings

        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self._check = QtWidgets.QCheckBox("Élaguer : garder 1 frame sur")
        self._check.setToolTip(
            "Garde les frames 0, N, 2N... de la plage choisie.\n"
            "La cadence ne change que la vitesse de lecture, jamais le nombre de frames."
        )
        lay.addWidget(self._check)
        self._step = QtWidgets.QSpinBox()
        self._step.setRange(2, 100000)
        self._step.setValue(DEFAULT_STEP)
        self._step.setToolTip("N : une frame gardée toutes les N frames (N >= 2).")
        lay.addWidget(self._step)
        self._output = QtWidgets.QLabel("")
        self._output.setStyleSheet("color:#7fb8ff; font-size:11px;")
        lay.addWidget(self._output, 1)

        self._restore()
        self._check.toggled.connect(self._on_change)
        self._step.valueChanged.connect(self._on_change)
        self._refresh()

    # -- etat ------------------------------------------------------------------
    def step(self):
        """1 sans elagage, sinon N."""
        return self._step.value() if self._check.isChecked() else 1

    def output_count(self):
        step = self.step()
        return sum(pruned_count(c, step) for c in self._counts)

    def set_pruning(self, enabled, step=None):
        if step is not None:
            self._step.setValue(_as_step(step))
        self._check.setChecked(bool(enabled))

    # -- interne ---------------------------------------------------------------
    def _restore(self):
        if self._settings is None:
            return
        self._step.setValue(_as_step(self._settings.value(PRUNE_STEP_KEY, DEFAULT_STEP)))
        self._check.setChecked(_as_bool(self._settings.value(PRUNE_ON_KEY, False)))

    def _on_change(self, *_args):
        if self._settings is not None:
            self._settings.setValue(PRUNE_ON_KEY, self._check.isChecked())
            self._settings.setValue(PRUNE_STEP_KEY, self._step.value())
        self._refresh()
        self.changed.emit()

    def _refresh(self):
        self._step.setEnabled(self._check.isChecked())
        total = sum(self._counts)
        out = self.output_count()
        # texte source francais traduit par phrase : le traducteur de la
        # fenetre le relit depuis sa source a chaque affichage du dialogue
        text = (
            f"Frames en sortie : {out}" if out == total else f"Frames en sortie : {out} / {total}"
        )
        set_ui_text(self._output, text)
