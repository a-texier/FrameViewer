#### Aurelien Texier
#### Date : 2026-10-19
#### Obj  : tests de la vue image, des panneaux, de la ROI et du multivue
"""Vue image, panneau d'outils, ROI, raccourcis et vues multiples."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
import pytest
from PySide6 import QtCore, QtGui, QtWidgets

from frameviewer.core.sources import ImageSequenceSource
from frameviewer.ui.multiview import SatelliteView
from frameviewer.ui.roi_panel import MiniHist, RoiPanel
from frameviewer.ui.shortcuts import (
    ShortcutsDialog,
    default_shortcuts,
    keys_label,
    load_shortcuts,
    save_shortcuts,
)
from frameviewer.ui.tools_panel import FftCanvas, LineProfCanvas, ToolsPanel
from frameviewer.ui.video_widget import VideoWidget, probe_text

SHAPES = [
    {"type": "points", "points": [(2, 2)]},
    {"type": "croix", "points": [(4, 4)], "thickness": 2},
    {"type": "polygone", "points": [(1, 1), (8, 1), (8, 8)]},
    {"type": "ligne", "points": [(1, 1), (9, 9)]},
    {"type": "ellipse", "points": [(5, 5)], "a": 3, "rotation": 20},
    {"type": "autre", "points": [(6, 6)], "text": {"label": "auto", "auto": True}},
    {"type": "points", "points": [(3, 3)], "text": {"label": "ici", "x": 1, "y": 1}},
    {"type": "points", "points": [], "text": {"label": "seul", "x": 2, "y": 2}},
]


def _mouse(kind, pos, button=QtCore.Qt.LeftButton, buttons=None):
    return QtGui.QMouseEvent(
        kind,
        QtCore.QPointF(*pos),
        QtCore.QPointF(*pos),
        button,
        button if buttons is None else buttons,
        QtCore.Qt.NoModifier,
    )


def _press(widget, pos, button=QtCore.Qt.LeftButton):
    widget.mousePressEvent(_mouse(QtCore.QEvent.MouseButtonPress, pos, button))


def _move(widget, pos, buttons=QtCore.Qt.LeftButton):
    widget.mouseMoveEvent(_mouse(QtCore.QEvent.MouseMove, pos, QtCore.Qt.NoButton, buttons))


def _release(widget, pos, button=QtCore.Qt.LeftButton):
    widget.mouseReleaseEvent(_mouse(QtCore.QEvent.MouseButtonRelease, pos, button))


@pytest.fixture
def video(qapp):
    widget = VideoWidget()
    widget.resize(400, 300)
    widget.set_frame(np.zeros((30, 40, 3), np.uint8))
    yield widget
    widget.close()


# ---------------------------------------------------------------- VideoWidget


def test_probe_text_reports_native_values_inside_the_image():
    gray = np.arange(12, dtype=np.uint16).reshape(3, 4)
    assert probe_text(gray, 1, 2) == "x= 1   y= 2   v= 9"
    assert probe_text(gray, 4, 0) is None and probe_text(None, 0, 0) is None
    assert probe_text(gray, -1, 0) is None
    color = np.zeros((2, 2, 3), np.uint8)
    assert probe_text(color, 0, 0).startswith("x= 0   y= 0   v=")


def test_video_widget_draws_every_overlay_and_tool(video):
    empty = VideoWidget()
    assert not empty.grab().isNull()
    video.set_overlays(SHAPES)
    video.set_markers([(5, 5, 1)])
    video._hover = (3, 3)
    video.set_probe_text("x= 3")
    video.set_roi_rect(2, 2, 10, 8)
    video.set_roi_export_mode(True)
    assert not video.grab().isNull()

    video.set_tool_mode("line")
    video._line = (1, 1, 20, 20)
    video.set_line_probe(4, 4, 12.5)
    assert not video.grab().isNull()
    video.set_line_probe(4, 4)
    video.grab()
    video.set_line_probe()
    assert video._line_probe is None

    video.set_tool_mode("ruler")
    assert video._line is None and video.cursor().shape() == QtCore.Qt.CrossCursor
    video._ruler_pts = [(1, 1)]
    video.grab()
    video._ruler_pts = [(1, 1), (10, 1), (10, 10)]
    assert not video.grab().isNull()
    gray = VideoWidget()
    gray.set_frame(np.zeros((5, 5), np.uint8))
    assert gray._iw == 5
    gray.set_frame(None)
    assert gray._pixmap is None


def test_video_widget_zoom_pan_and_view_sync(video):
    changed = []
    video.viewChanged.connect(lambda: changed.append(True))
    video.zoom_in()
    assert video.get_view()[0] == pytest.approx(1.25) and changed
    video.wheelEvent(
        QtGui.QWheelEvent(
            QtCore.QPointF(100, 100),
            QtCore.QPointF(100, 100),
            QtCore.QPoint(0, 0),
            QtCore.QPoint(0, 120),
            QtCore.Qt.NoButton,
            QtCore.Qt.NoModifier,
            QtCore.Qt.NoScrollPhase,
            False,
        )
    )
    assert video.get_view()[0] == pytest.approx(1.5)
    video.zoom_out()
    video.zoom_out()
    video.zoom_out()
    assert video.get_view() == (1.0, 0.0, 0.0)
    video.set_view(100, 1e6, -1e6)
    zoom, panx, pany = video.get_view()
    assert zoom == 60.0 and 0 < panx < 1e6 and -1e6 < pany < 0

    _press(video, (200, 150), QtCore.Qt.MiddleButton)
    _move(video, (150, 120), QtCore.Qt.MiddleButton)
    assert video.get_view()[1] != panx
    _release(video, (150, 120), QtCore.Qt.MiddleButton)
    _press(video, (200, 150), QtCore.Qt.MiddleButton)
    _release(video, (200, 150), QtCore.Qt.MiddleButton)
    assert video.get_view() == (1.0, 0.0, 0.0)
    video.reset_view()
    assert video._roi is None


def test_video_widget_roi_click_line_and_ruler_gestures(video):
    rois, clicks, lines, rulers, hovers = [], [], [], [], []
    video.roiChanged.connect(lambda *a: rois.append(a))
    video.clicked.connect(lambda *a: clicks.append(a))
    video.lineChanged.connect(lambda *a: lines.append(a))
    video.rulerChanged.connect(rulers.append)
    video.hovered.connect(lambda *a: hovers.append(a))

    _press(video, (100, 100))
    _move(video, (200, 200))
    _release(video, (200, 200))
    assert rois[-1][2] > 2 and rois[-1][3] > 2
    _press(video, (100, 100))
    _move(video, (106, 100))
    _release(video, (106, 100))
    assert rois[-1] == (0, 0, 0, 0)
    _press(video, (120, 130))
    _release(video, (120, 130))
    assert len(clicks) == 1
    _move(video, (150, 150), QtCore.Qt.NoButton)
    assert hovers and hovers[-1][0] >= 0
    video.leaveEvent(None)
    assert hovers[-1] == (-1, -1)

    video.set_tool_mode("line")
    _press(video, (80, 80))
    _move(video, (300, 200))
    _release(video, (300, 200))
    assert len(lines) == 1
    _press(video, (80, 80))
    _release(video, (80, 80))
    assert len(lines) == 1

    video.set_tool_mode("ruler")
    _press(video, (80, 80))
    _press(video, (200, 80))
    assert len(rulers[-1]) == 2
    _press(video, (200, 80), QtCore.Qt.RightButton)
    assert rulers[-1] == []
    video.clear_roi()
    assert video._roi is None
    empty = VideoWidget()
    _press(empty, (1, 1))
    empty.wheelEvent(None)
    empty.zoom_in()
    assert empty._to_image(QtCore.QPointF(1, 1)) is None


# ---------------------------------------------------------------- panneaux


def test_tools_panel_profile_ruler_fft_and_csv(qapp, tmp_path, monkeypatch):
    panel = ToolsPanel()
    modes, subs = [], []
    panel.modeRequested.connect(modes.append)
    panel.tempSubChanged.connect(lambda on, k: subs.append((on, k)))
    panel._set_tool("line")
    panel._set_tool("inconnu")
    assert modes == ["line"] and not panel.is_roi_active()

    profile = np.array([1.0, 4.0, 2.0])
    panel.update_profile(profile)
    assert "N=3" in panel.prof_stats.text() and panel.prof_csv_btn.isEnabled()
    target = tmp_path / "profil.csv"
    monkeypatch.setattr(
        QtWidgets.QFileDialog, "getSaveFileName", lambda *_a, **_k: (str(target), "")
    )
    panel._export_csv()
    assert target.read_text(encoding="utf-8").splitlines()[2] == "1,4.0000"
    warnings = []
    monkeypatch.setattr(QtWidgets.QMessageBox, "warning", lambda *a: warnings.append(a))
    monkeypatch.setattr(
        QtWidgets.QFileDialog, "getSaveFileName", lambda *_a, **_k: (str(tmp_path), "")
    )
    panel._export_csv()
    assert warnings
    panel.update_profile(None)
    assert not panel.prof_csv_btn.isEnabled()

    panel.update_ruler(0, 0, 3, 4)
    assert "5.00 px" in panel.ruler_lbl.text() and "53.13" in panel.ruler_lbl.text()
    panel.update_ruler_pts([])
    assert panel.ruler_lbl.text().startswith("Clic")

    pixmap = QtGui.QPixmap(8, 8)
    panel.show_fft2d(pixmap, "spectre")
    assert panel.fft2d_info.text() == "spectre"
    panel.show_fft2d(None, None)
    assert panel.fft2d_info.text() == "─"
    panel.sub_chk.setChecked(True)
    assert subs[-1][0] is True
    panel.close()


def test_profile_and_fft_canvases_paint_and_report_hover(qapp):
    canvas = LineProfCanvas()
    canvas.resize(200, 100)
    hovered = []
    canvas.sampleHovered.connect(hovered.append)
    assert not canvas.grab().isNull()
    canvas.set_profile(np.linspace(0, 10, 50))
    canvas.mouseMoveEvent(_mouse(QtCore.QEvent.MouseMove, (100, 50), QtCore.Qt.NoButton))
    assert hovered and hovered[-1] >= 0
    assert not canvas.grab().isNull()
    canvas.mouseMoveEvent(_mouse(QtCore.QEvent.MouseMove, (1, 1), QtCore.Qt.NoButton))
    canvas.leaveEvent(None)
    assert hovered[-1] == -1
    canvas.set_profile(np.full(5, 3.0))
    canvas.grab()

    fft = FftCanvas()
    fft.resize(200, 110)
    assert not fft.grab().isNull()
    fft.set_spectrum([0.0, 1.0, 2.0, 3.0], [0.1, 5.0, 0.2, 0.0])
    assert fft.peak_freq == 1.0
    assert not fft.grab().isNull()
    fft.set_spectrum(None, None)
    assert fft.peak_freq is None


def test_roi_panel_shows_crop_statistics_and_clears(qapp):
    panel = RoiPanel()
    panel.resize(240, 360)
    crop = np.arange(48, dtype=np.uint8).reshape(6, 8)
    panel.update_crop(crop, crop)
    assert "8 x 6 px" in panel.stats.text() and not panel.crop_label.pixmap().isNull()
    panel.update_crop(np.zeros((4, 4, 3), np.uint8), np.zeros((0,)))
    assert panel.stats.text() == "Selection vide."
    panel.resize(260, 380)
    assert not panel.grab().isNull()
    panel.update_crop(None, None)
    assert panel.mini.counts is None and panel.sizeHint().width() > 0

    hist = MiniHist()
    hist.resize(200, 90)
    hist.set_data(np.full(10, 7.0))
    assert hist._hi == 8.0 and hist.counts.sum() == 10
    assert not hist.grab().isNull()
    hist.set_data(object())
    assert hist.counts is None


def test_shortcuts_dialog_edits_resets_and_flags_conflicts(qapp, tmp_path):
    mapping = default_shortcuts()
    dialog = ShortcutsDialog(mapping)
    edit = dialog._editors["capture"]
    edit.setKeySequence(QtGui.QKeySequence("Ctrl+O"))
    assert "plusieurs fois" in dialog._warn.text() and not dialog._ok.isEnabled()
    dialog._reset_one("capture")
    assert dialog._warn.text() == "" and dialog._ok.isEnabled()
    edit.setKeySequence(QtGui.QKeySequence("Ctrl+K"))
    assert dialog.mapping()["capture"] == ["Ctrl+K"]
    edit.clear()
    assert dialog.mapping()["capture"] == ["Ctrl+E"]
    dialog._editors["zoom_in"].setKeySequence(QtGui.QKeySequence("Ctrl+J"))
    dialog._reset_all()
    assert dialog.mapping() == mapping

    settings = QtCore.QSettings(str(tmp_path / "s.ini"), QtCore.QSettings.IniFormat)
    custom = default_shortcuts()
    custom["capture"] = ["Ctrl+K"]
    save_shortcuts(settings, custom)
    settings.sync()
    settings.beginGroup("shortcuts")
    assert settings.childKeys() == ["capture"]
    settings.endGroup()
    assert load_shortcuts(settings)["capture"] == ["Ctrl+K"]
    assert keys_label(["Ctrl+K", "F1"]).count("/") == 1
    dialog.close()


# ---------------------------------------------------------------- multivue


def _sequence(folder, count=3, step=60):
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for index in range(count):
        path = folder / f"f_{index:02d}.png"
        cv2.imwrite(str(path), np.full((12, 16), index * step, np.uint8))
        paths.append(str(path))
    return ImageSequenceSource(paths, label=folder.name, directory=str(folder))


def test_satellite_view_renders_boxes_overlays_and_loops(qapp, tmp_path):
    view = SatelliteView()
    rendered = []
    view.on_render = lambda: rendered.append(True)
    assert view.render_as_viewed(0) is None
    view.load(_sequence(tmp_path / "a"), 0, 255, None, None, 0, (0, 255), {})
    view._annots = {1: [(0, 1, 1, 8, 8, 4, ("car",))]}
    view._overlays = {1: [{"type": "points", "points": [(2, 2)]}]}
    view._layers = [
        {"kind": "ver", "key": 4, "visible": True},
        {"kind": "sidecar", "key": "sidecar", "visible": True},
    ]
    view.overlay_provider = lambda _src, _idx, size: np.zeros((size[1], size[0], 4), np.uint8)
    plain = view.render_as_viewed(0)
    boxed = view.render_as_viewed(1)
    assert plain.shape == (12, 16, 3) and boxed.any()

    view.set_window(0, 100)
    view.set_fetch_scale(0.5)
    view._goto(1)
    assert view._last_bgr.shape[:2] == (6, 8) and rendered
    view._set_loop(False)
    view._cur = 2
    view.mini.b_play.setChecked(True)
    view._tick()
    assert view._cur == 2 and not view.mini.b_play.isChecked()
    view._set_loop(True)
    view._tick()
    assert view._cur == 0

    state = view.export_state()
    view.clear()
    assert not view.has_source() and view._last_bgr is None
    view.import_state(state)
    assert view.has_source() and view._cur == 0
    view.import_state({})
    assert not view.has_source()
    view._tick()
    view.close()


def test_split_canvas_modes_swaps_and_frozen_views(qapp, tmp_path):
    from frameviewer.ui.main_window import MainWindow

    window = MainWindow()
    try:
        window.show()
        window.set_source(_sequence(tmp_path / "main"))
        canvas = window._split_canvas
        window._set_split("temporal")
        past = canvas.widget_at(0)
        assert past._frozen and past.banner.text().strip().startswith("Past Frame")
        canvas.swap_positions(0, 1)
        canvas.move_primary_to(0)
        assert canvas.widget_at(0) is past
        press = _mouse(QtCore.QEvent.MouseButtonPress, (5, 5))
        assert past.eventFilter(past._vid, press) is True

        window._set_split("q4")
        assert not past._frozen and canvas.n_slots() == 4
        first, second = canvas.widget_at(0), canvas.widget_at(1)
        canvas.swap_positions(0, 1)
        assert canvas.widget_at(0) is second and canvas.active_pos() == 1
        canvas.swap_positions(1, 1)
        canvas.swap_positions(0, 9)
        canvas.move_primary_to(3)
        assert canvas.widget_at(3) is first

        window._set_split("fusion")
        canvas._on_fusion_selected()
        assert canvas._fusion_active
        canvas._on_activated(canvas.active_pos())
        assert not canvas._fusion_active

        canvas.set_multiview_overlays(
            [
                {"type": "texte_ecran", "view": 0, "label": "2 vues"},
                {"type": "segment_inter_vues", "va": 0, "pa": (1, 1), "vb": 1, "pb": (5, 5)},
                {"type": "rectangle", "view": 1, "points": [(1, 1), (6, 6)]},
                {"type": "cercle", "view": 0, "points": [(4, 4)], "a": 2},
                {"type": "croix", "view": 0, "points": [(3, 3)]},
                {"type": "polygone", "view": 0, "points": [(1, 1), (4, 1), (4, 4)]},
                {"type": "ligne", "view": 0, "points": [(1, 1), (4, 4)]},
                {"type": "points", "view": 0, "points": [(2, 2)]},
                {"type": "autre", "view": 0, "points": [(2, 2)]},
            ]
        )
        assert not canvas.grab().isNull()
    finally:
        window.close()


def _drop_event(widget, mime):
    return QtGui.QDropEvent(
        QtCore.QPointF(5, 5),
        QtCore.Qt.MoveAction,
        mime,
        QtCore.Qt.LeftButton,
        QtCore.Qt.NoModifier,
    )


def test_view_drops_route_swaps_folders_media_and_layers(qapp, tmp_path):
    from frameviewer.ui.main_window import MainWindow

    window = MainWindow()
    try:
        window.set_source(_sequence(tmp_path / "main"))
        window._set_split("h2")
        view = window._split_canvas.widget_at(1)
        swaps, folders, media, layers = [], [], [], []
        view.swapRequested.connect(lambda a, b: swaps.append((a, b)))
        view.folderDropped.connect(lambda pos, path: folders.append(path))
        view.mediaDropped.connect(lambda pos, paths: media.append(paths))
        view.overlayDropped.connect(lambda pos, path: layers.append(path))

        mime = QtCore.QMimeData()
        mime.setData("application/x-fv-viewpos", b"0")
        view.dropEvent(_drop_event(view, mime))
        assert swaps == [(0, 1)]
        bad = QtCore.QMimeData()
        bad.setData("application/x-fv-viewpos", b"x")
        view.dropEvent(_drop_event(view, bad))

        folder = QtCore.QMimeData()
        folder.setUrls([QtCore.QUrl.fromLocalFile(str(tmp_path / "main"))])
        view.dropEvent(_drop_event(view, folder))
        assert [Path(path) for path in folders] == [tmp_path / "main"]

        ver = tmp_path / "boxes.ver"
        ver.write_text("1 1 1 1 4 4 1 car\n", encoding="utf-8")
        boxes = QtCore.QMimeData()
        boxes.setUrls([QtCore.QUrl.fromLocalFile(str(ver))])
        view.dropEvent(_drop_event(view, boxes))
        assert [Path(path) for path in layers] == [ver]

        image = QtCore.QMimeData()
        image.setText(str(tmp_path / "main" / "f_00.png"))
        view.dropEvent(_drop_event(view, image))
        assert [Path(path) for path in media[0]] == [tmp_path / "main" / "f_00.png"]
        nothing = QtCore.QMimeData()
        view.dropEvent(_drop_event(view, nothing))

        view.set_frozen(True, "Gelee")
        view.dropEvent(_drop_event(view, mime))
        assert len(swaps) == 1
        view.set_frozen(False)
    finally:
        window.close()
