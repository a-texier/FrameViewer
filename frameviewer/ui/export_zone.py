# -*- coding: utf-8 -*-
#### Aurelien Texier
#### Date : 2026-11-11
#### Obj  : zone exportee commune a Convertir, Extraire et aux morceaux
"""Zone exportee, commune a Convertir, Extraire et aux morceaux.

``ExportZone`` est le choix dans le dialogue : image entiere, ROI fixe, ou ROI
suivie (boite .ver d'un track), plus une marge et la heatmap des histogrammes
de la zone. ``ZoneGeometry`` en est l'etat fige au lancement de l'export : la
region exportee a chaque frame et le passage des boites dans son repere.

Repere : pixels natifs, rotation de la vue appliquee (celui de
``ExportSnapshot.raw``). Les boites .ver sont natives et non tournees, les
calques SIDECAR sont deja dans le repere affiche."""

from __future__ import annotations

from PySide6 import QtCore, QtWidgets

from frameviewer.core.annotations import _rotate_box_coords
from frameviewer.ui.i18n import set_ui_text

ZONE_FULL = "full"
ZONE_FIXED = "fixed"
ZONE_TRACKED = "tracked"


def default_zone(mw) -> str:
    """Zone proposee par defaut : la ROI quand le bouton vert est actif."""
    if getattr(mw, "_export_use_roi", False) and getattr(mw, "_roi", None) is not None:
        return "roi"
    return ZONE_FULL


def _clamp(box, width, height):
    """Partie de (x, y, w, h) dans l'image, ou None si rien n'en reste."""
    x, y, w, h = (int(v) for v in box)
    x1, y1 = max(0, x), max(0, y)
    x2, y2 = min(width, x + w), min(height, y + h)
    if x2 <= x1 or y2 <= y1:
        return None
    return (x1, y1, x2 - x1, y2 - y1)


class ZoneGeometry:
    """Region exportee de chaque frame, figee pour la duree d'un export."""

    def __init__(self, snap, mode=ZONE_FULL, rect=None, track_id=None, pad=0):
        self.mode = mode
        self._snap = snap
        self._rect = rect  # ROI fixe, deja en pixels natifs
        self._track_id = track_id
        self._pad = int(pad)
        self._rotation = int(getattr(snap, "rotation", 0)) % 360
        self._native = snap.native_dims()
        w0, h0 = self._native
        self.frame_size = (h0, w0) if self._rotation in (90, 270) else (w0, h0)

    @property
    def is_roi(self) -> bool:
        return self.mode != ZONE_FULL

    @property
    def varies(self) -> bool:
        """La region change d'une frame a l'autre (ROI suivie)."""
        return self.mode == ZONE_TRACKED

    def _box(self, idx):
        if self.mode == ZONE_TRACKED:
            box = self._snap.track_box(self._track_id, idx)
        else:
            box = self._rect
        if box is None:
            return None
        if self._pad:
            x, y, w, h = box
            p = self._pad
            box = (x - p, y - p, w + 2 * p, h + 2 * p)
        return box

    def region(self, idx):
        """(x, y, w, h) exporte a la frame idx, ou None si la frame est sautee
        (track absent, zone hors image)."""
        width, height = self.frame_size
        if not self.is_roi:
            return (0, 0, width, height)
        box = self._box(idx)
        return _clamp(box, width, height) if box is not None else None

    def cut(self, img, idx):
        """Zone exportee de ``img`` (frame idx, rotation appliquee), ou None."""
        if not self.is_roi or img is None:
            return img
        box = self._box(idx)
        if box is None:
            return None
        clamped = _clamp(box, img.shape[1], img.shape[0])
        if clamped is None:
            return None
        x, y, w, h = clamped
        return img[y : y + h, x : x + w]

    def box_in_zone(self, x1, y1, x2, y2, region):
        """Boite .ver native -> repere de la zone ``region``.

        Hors ROI, la boite est seulement tournee comme l'image. Dans une ROI,
        elle est decalee, rognee au bord de la zone, et None si elle en sort
        entierement."""
        if self._rotation:
            w0, h0 = self._native
            x1, y1, x2, y2 = _rotate_box_coords(x1, y1, x2, y2, w0, h0, self._rotation)
        x1, x2 = min(x1, x2), max(x1, x2)
        y1, y2 = min(y1, y2), max(y1, y2)
        if not self.is_roi:
            return (x1, y1, x2, y2)
        rx, ry, rw, rh = region
        x1, x2 = max(0.0, x1 - rx), min(float(rw), x2 - rx)
        y1, y2 = max(0.0, y1 - ry), min(float(rh), y2 - ry)
        if x2 <= x1 or y2 <= y1:
            return None
        return (x1, y1, x2, y2)


class ExportZone(QtWidgets.QGroupBox):
    """Choix de la zone exportee : image entiere, ROI fixe ou ROI suivie."""

    changed = QtCore.Signal()

    def __init__(self, snap, roi=None, track_id=None, preset=ZONE_FULL, parent=None):
        super().__init__("Zone exportée", parent)
        self._snap = snap
        self._roi = tuple(int(v) for v in roi) if roi is not None else None
        self._roi_native = snap.native_rect(self._roi)
        self._track_id = track_id
        form = QtWidgets.QFormLayout(self)
        self._form = form

        self._mode = QtWidgets.QComboBox()
        self._mode.addItem("Image entière", ZONE_FULL)
        if self._roi is not None:
            self._mode.addItem("ROI fixe", ZONE_FIXED)
        if track_id is not None:
            self._mode.addItem("ROI suivie (boîte .ver)", ZONE_TRACKED)
        form.addRow("Zone :", self._mode)

        self._info = QtWidgets.QLabel("")
        self._info.setWordWrap(True)
        self._info.setStyleSheet("color:#3fd07a; font-size:11px;")
        form.addRow(self._info)

        self._pad = QtWidgets.QSpinBox()
        self._pad.setRange(0, 512)
        self._pad.setSuffix(" px")
        self._pad.setToolTip(
            "Marge ajoutée de chaque côté de la ROI (fixe ou suivie).\n"
            "Ex. 2 = 2 px de fond en plus tout autour."
        )
        form.addRow("Marge :", self._pad)

        self._heat = QtWidgets.QCheckBox("Exporter aussi la heatmap des histogrammes (PNG, à côté)")
        self._heat.setToolTip(
            "Image X = frame, Y = niveau de gris (0-255), couleur = nombre\n"
            "de pixels : histogramme de la zone empilé sur les frames exportées."
        )
        form.addRow(self._heat)

        if not self._roi and track_id is None:
            self._mode.setToolTip(
                "Trace une ROI dans la vue (ou clique une boîte .ver) pour\n"
                "n'exporter qu'une sous-zone."
            )
        self.set_mode(preset)
        self._mode.currentIndexChanged.connect(self._refresh)
        self._pad.valueChanged.connect(self.changed)
        self._refresh()

    # -- etat ------------------------------------------------------------------
    def mode(self) -> str:
        return self._mode.currentData()

    def set_mode(self, mode: str) -> None:
        """``"roi"`` choisit la ROI suivie si un suivi existe, sinon la fixe."""
        if mode == "roi":
            mode = ZONE_TRACKED if self._track_id is not None else ZONE_FIXED
        index = self._mode.findData(mode)
        self._mode.setCurrentIndex(max(0, index))

    def offers(self, mode: str) -> bool:
        return self._mode.findData(mode) >= 0

    def is_roi(self) -> bool:
        return self.mode() != ZONE_FULL

    def padding(self) -> int:
        return self._pad.value() if self.is_roi() else 0

    def set_padding(self, pad: int) -> None:
        self._pad.setValue(int(pad))

    def heatmap(self) -> bool:
        return self.is_roi() and self._heat.isChecked()

    def set_heatmap(self, on: bool) -> None:
        self._heat.setChecked(bool(on))

    def geometry_for_export(self) -> ZoneGeometry:
        return ZoneGeometry(
            self._snap,
            self.mode(),
            rect=self._roi_native,
            track_id=self._track_id,
            pad=self.padding(),
        )

    def _refresh(self, *_args):
        roi = self.is_roi()
        self._form.setRowVisible(self._pad, roi)
        self._form.setRowVisible(self._heat, roi)
        mode = self.mode()
        if mode == ZONE_FIXED:
            x, y, w, h = self._roi
            text = f"ROI fixe : {w}×{h} px @ ({x}, {y}), même zone exportée à chaque frame."
        elif mode == ZONE_TRACKED:
            text = f"ROI suivie : la zone suit la boîte .ver du track {self._track_id}."
        else:
            text = ""
        set_ui_text(self._info, text)
        self._form.setRowVisible(self._info, bool(text))
        self.changed.emit()
