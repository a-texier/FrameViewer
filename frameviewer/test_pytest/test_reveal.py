#### Aurelien Texier
#### Date : 2026-10-13
#### Obj  : tests de l'ouverture de l'explorateur de fichiers
"""Ouverture de l'explorateur de fichiers depuis l'historique et la ligne d'infos."""

from __future__ import annotations

import numpy as np
from PySide6 import QtCore, QtTest

from frameviewer.ui import reveal


def test_reveal_target_falls_back_to_the_folder(tmp_path):
    existing = tmp_path / "a.png"
    existing.write_bytes(b"x")
    assert reveal.reveal_target(str(existing)) == str(existing)
    assert reveal.reveal_target(str(tmp_path / "missing.png")) == str(tmp_path)
    assert reveal.reveal_target("") == ""


def test_reveal_selects_the_file_on_windows(monkeypatch, tmp_path):
    target = tmp_path / "clip.mp4"
    target.write_bytes(b"x")
    calls = []
    monkeypatch.setattr(reveal.sys, "platform", "win32")
    monkeypatch.setattr(reveal.subprocess, "Popen", lambda args: calls.append(args))
    assert reveal.reveal_path(str(target))
    assert calls == [["explorer", "/select,", str(target)]]


def test_reveal_opens_the_folder_elsewhere(monkeypatch, tmp_path):
    opened = []
    monkeypatch.setattr(reveal.sys, "platform", "linux")
    monkeypatch.setattr(
        reveal.QtGui.QDesktopServices, "openUrl", lambda url: opened.append(url) or True
    )
    (tmp_path / "f.png").write_bytes(b"x")
    assert reveal.reveal_path(str(tmp_path / "f.png"))
    assert opened == [QtCore.QUrl.fromLocalFile(str(tmp_path))]


def test_info_bar_icon_reveals_the_frame_path(qapp, monkeypatch):
    from frameviewer.ui import multiview

    seen = []
    monkeypatch.setattr(multiview, "reveal_path", lambda path: seen.append(path))
    bar = multiview.InfoBar()
    bar.resize(300, bar.sizeHint().height())
    bar.set_info("C:/data/seq/f_001.png  |  640x512  |  uint16 1ch")
    rect = bar._icon_rect()
    assert not rect.isEmpty()
    QtTest.QTest.mouseClick(bar, QtCore.Qt.LeftButton, pos=rect.center())
    assert seen == ["C:/data/seq/f_001.png"]
    bar.set_info("pas de chemin")
    assert bar._icon_rect().isEmpty()


def test_history_rows_get_an_explorer_button(qapp, tmp_path, monkeypatch):
    import cv2

    from frameviewer.ui import main_window as mw_mod

    seen = []
    monkeypatch.setattr(mw_mod, "reveal_path", lambda path: seen.append(path))
    folder = tmp_path / "seq"
    folder.mkdir()
    cv2.imwrite(str(folder / "f_0.png"), np.zeros((4, 4), np.uint8))
    window = mw_mod.MainWindow()
    try:
        window.open_folder(str(folder))
        row = window.hist_list.itemWidget(window.hist_list.item(0))
        assert not row.reveal_btn.isHidden()
        row.reveal_btn.click()
        assert seen == [str(folder)]
    finally:
        window.close()
