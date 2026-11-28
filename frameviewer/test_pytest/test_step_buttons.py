#### Aurelien Texier
#### Date : 2026-11-11
#### Obj  : tests des boutons - / + et du nettoyage des _MEI
"""Boutons - / + des champs numeriques et nettoyage des _MEI orphelins."""

from __future__ import annotations

import os

from PySide6 import QtWidgets

from frameviewer.core import bundle_cleanup
from frameviewer.ui.step_buttons import add_step_buttons


def test_minus_plus_buttons_replace_the_arrows(qapp):
    box = QtWidgets.QWidget()
    lay = QtWidgets.QHBoxLayout(box)
    spin = QtWidgets.QSpinBox()
    spin.setRange(0, 3)
    dspin = QtWidgets.QDoubleSpinBox()
    dspin.setFixedWidth(40)
    lay.addWidget(spin)
    lay.addWidget(dspin)
    add_step_buttons(spin)
    add_step_buttons(spin)  # second call does nothing
    add_step_buttons(dspin)
    box.show()
    qapp.processEvents()
    try:
        assert spin.buttonSymbols() == QtWidgets.QAbstractSpinBox.NoButtons
        assert len(spin.findChildren(QtWidgets.QToolButton)) == 2
        minus = spin.findChild(QtWidgets.QToolButton, "spin_step_minus")
        plus = spin.findChild(QtWidgets.QToolButton, "spin_step_plus")
        assert minus.geometry().right() < plus.geometry().left()
        for _ in range(5):
            plus.click()
        assert spin.value() == 3  # bounded by the range
        minus.click()
        assert spin.value() == 2
        # a fixed-width field is widened rather than hiding its value
        assert dspin.width() > 40
        # margins follow the field after a resize, the value stays readable
        spin.setFixedWidth(400)
        qapp.processEvents()
        spin.setFixedWidth(90)
        qapp.processEvents()
        margins = spin.lineEdit().textMargins()
        assert margins.left() + margins.right() < spin.lineEdit().width() - 10
        spin.setReadOnly(True)
        qapp.processEvents()
        assert not plus.isVisible()
    finally:
        box.close()


def _bundle(tmp_path, name, marker=True):
    path = tmp_path / name
    (path / "PySide6").mkdir(parents=True)
    if marker:
        (path / bundle_cleanup.MARKER).write_text("FrameViewer", encoding="ascii")
    return path


def test_stale_bundles_are_removed_but_never_others(tmp_path):
    stale = _bundle(tmp_path, "_MEI1111")
    half_done = _bundle(tmp_path, "_MEI2222-stale", marker=False)
    current = _bundle(tmp_path, "_MEI3333")
    other_app = _bundle(tmp_path, "_MEI4444", marker=False)
    unrelated = _bundle(tmp_path, "data", marker=True)
    removed = bundle_cleanup.remove_stale_bundles(str(tmp_path), current=str(current))
    assert removed == 2
    assert not stale.exists() and not half_done.exists()
    assert not os.path.exists(str(stale) + "-stale")
    assert current.exists() and other_app.exists() and unrelated.exists()


def test_a_bundle_that_cannot_be_moved_is_left_alone(tmp_path, monkeypatch):
    in_use = _bundle(tmp_path, "_MEI5555")

    def refuse(src, dst):
        raise PermissionError("in use")

    monkeypatch.setattr(bundle_cleanup.os, "rename", refuse)
    assert bundle_cleanup.remove_stale_bundles(str(tmp_path)) == 0
    assert in_use.exists()


def test_cleanup_only_runs_in_the_frozen_windows_exe(monkeypatch):
    monkeypatch.delattr(bundle_cleanup.sys, "frozen", raising=False)
    assert bundle_cleanup.start_background_cleanup() is None
