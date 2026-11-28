#### Aurelien Texier
#### Date : 2026-10-19
#### Obj  : tests des actions de la fenetre principale
"""Actions de la fenetre principale : capture, lecture, clavier, ROI, ouverture
de medias, glisser-deposer et gestion des plugins."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
import pytest
from PySide6 import QtCore, QtGui, QtWidgets

from frameviewer.core.annotation_loader import load_annotations
from frameviewer.core.sources import ImageSequenceSource
from frameviewer.plugins import loader as loader_mod

VER_BOXES = "1 1 2 2 8 8 1 car\n2 1 3 3 9 9 1 car\n3 1 4 4 10 10 1 car\n"

SIMPLE_PLUGIN = """
from frameviewer.plugins.api import FrameViewerPlugin

class Plugin(FrameViewerPlugin):
    name = "Simple"

PLUGIN = Plugin
"""


def _sequence(folder, count=6, size=(12, 16)):
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for index in range(count):
        path = folder / f"f_{index:02d}.png"
        image = np.zeros((*size, 3), np.uint8)
        image[..., 1] = index * 30
        image[2:8, 3:11, 2] = 200
        cv2.imwrite(str(path), image)
        paths.append(str(path))
    return paths


@pytest.fixture
def window(qapp, tmp_path):
    from frameviewer.ui.main_window import MainWindow

    win = MainWindow()
    paths = _sequence(tmp_path / "seq")
    win.set_source(ImageSequenceSource(paths, label="seq", directory=str(tmp_path / "seq")))
    yield win
    win.stop()
    win.close()


@pytest.fixture
def plugin_root(tmp_path, monkeypatch):
    app_root = tmp_path / "app_plugins"
    user_root = tmp_path / "user_plugins"
    app_root.mkdir()
    user_root.mkdir()
    monkeypatch.setattr(loader_mod, "plugins_root", lambda: str(app_root))
    monkeypatch.setattr(loader_mod, "user_plugins_dir", lambda: str(user_root))
    monkeypatch.setattr(loader_mod, "plugins_roots", lambda: [str(app_root), str(user_root)])
    return app_root, user_root


def _key(window, key, text=""):
    window.keyPressEvent(QtGui.QKeyEvent(QtCore.QEvent.KeyPress, key, QtCore.Qt.NoModifier, text))


def _click_message_box(monkeypatch, text):
    def run(box):
        next(b for b in box.buttons() if text in b.text()).click()
        return 0

    monkeypatch.setattr(QtWidgets.QMessageBox, "exec", run)


def _save_to(monkeypatch, path):
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *_a, **_k: (str(path), ""))


def _with_boxes(window, tmp_path):
    ver = tmp_path / "boxes.ver"
    ver.write_text(VER_BOXES, encoding="utf-8")
    window._apply_loaded_annotations(str(ver), load_annotations(ver, 16, 12), False, 1)
    return ver


@pytest.fixture
def messages(monkeypatch):
    calls = []
    for kind in ("information", "warning", "critical"):
        monkeypatch.setattr(
            QtWidgets.QMessageBox,
            kind,
            lambda *args, _kind=kind, **_kw: calls.append(
                (_kind, args[2] if len(args) > 2 else "")
            ),
        )
    return calls


# ---------------------------------------------------------------- capture


def test_capture_writes_viewed_png_raw_tiff_and_respects_cancel(window, tmp_path, monkeypatch):
    _with_boxes(window, tmp_path)
    window.show_index(1)
    choice = {"value": ("png", True)}
    monkeypatch.setattr(window, "_ask_capture_options", lambda: choice["value"])
    target = tmp_path / "capture.png"
    _save_to(monkeypatch, target)
    window._capture_frame()
    assert cv2.imread(str(target)).shape == (12, 16, 3)

    choice["value"] = ("tiff16", False)
    tiff = tmp_path / "raw.tiff"
    _save_to(monkeypatch, tiff)
    window._capture_frame()
    assert tiff.is_file()

    choice["value"] = (None, None)
    other = tmp_path / "never.png"
    _save_to(monkeypatch, other)
    window._capture_frame()
    assert not other.exists()


def test_capture_options_popup_remembers_the_choice(window, monkeypatch):
    def accept_tiff(dialog):
        combo = dialog.findChild(QtWidgets.QComboBox)
        combo.setCurrentIndex(combo.findData("tiff16"))
        assert not dialog.findChild(QtWidgets.QCheckBox).isEnabled()
        return QtWidgets.QDialog.Accepted

    monkeypatch.setattr(QtWidgets.QDialog, "exec", accept_tiff)
    assert window._ask_capture_options()[0] == "tiff16"
    assert window._capture_fmt == "tiff16"
    monkeypatch.setattr(QtWidgets.QDialog, "exec", lambda _d: QtWidgets.QDialog.Rejected)
    assert window._ask_capture_options() == (None, None)


def test_frame_as_viewed_bakes_boxes_and_vector_layers(window, tmp_path):
    plain = window._export_frame_as_viewed(1)
    _with_boxes(window, tmp_path)
    window.overlays = {1: [{"type": "points", "points": [(1, 1)], "color": (255, 0, 255)}]}
    window.overlay_chk.setChecked(True)
    baked = window._export_frame_as_viewed(1)
    assert baked.shape == plain.shape and (baked != plain).any()
    assert window._export_frame_as_viewed(99) is None


def test_copy_to_clipboard_puts_image_and_metadata(window):
    window.show_index(2)
    window._copy_to_clipboard()
    clipboard = QtWidgets.QApplication.clipboard()
    try:
        assert "Frame  : 2 / 5" in clipboard.mimeData().text()
    finally:
        # Image data left on the clipboard crashes Qt at interpreter exit.
        clipboard.clear()


def test_video_recording_writes_the_played_frames(window, tmp_path, monkeypatch):
    target = tmp_path / "rec.mp4"
    _save_to(monkeypatch, "")
    window.vid_rec_btn.click()
    assert not window.vid_rec_btn.isChecked()
    _save_to(monkeypatch, target)
    window.vid_rec_btn.click()
    assert window._vid_recorder is not None
    for _ in range(3):
        window._on_tick()
    window.vid_rec_btn.click()
    assert window._vid_recorder is None and target.stat().st_size > 0


# ---------------------------------------------------------------- lecture / clavier


def test_tick_loops_stops_and_honours_the_extraction_range(window):
    window.loop_btn.setChecked(True)
    window.show_index(5)
    window._on_tick()
    assert window.cur == 0
    window.loop_btn.setChecked(False)
    window.show_index(5)
    window.play()
    assert window.cur == 0 and window.timer.isActive()
    window.show_index(5)
    window._on_tick()
    assert window.cur == 5 and not window.timer.isActive()

    window.loop_btn.setChecked(True)
    window._extract_start, window._extract_end = 1, 3
    window.show_index(3)
    window._on_tick()
    assert window.cur == 1
    window.stop()
    assert window.play_btn.text() in ("Lecture", "Play")


def test_keyboard_navigation_and_typed_frame_number(window):
    window.show_index(0)
    _key(window, QtCore.Qt.Key_Right)
    assert window.cur == 1
    _key(window, QtCore.Qt.Key_Left)
    assert window.cur == 0
    _key(window, QtCore.Qt.Key_End)
    assert window.cur == 5
    _key(window, QtCore.Qt.Key_Home)
    assert window.cur == 0
    _key(window, QtCore.Qt.Key_4, "4")
    _key(window, QtCore.Qt.Key_Return)
    assert window.cur == 4
    _key(window, QtCore.Qt.Key_Space, " ")
    assert window.timer.isActive()
    _key(window, QtCore.Qt.Key_Space, " ")
    assert not window.timer.isActive()


def test_full_frame_view_hides_and_restores_the_chrome(window):
    window.show()
    toolbar = window.findChild(QtWidgets.QToolBar, "main_toolbar")
    window._toggle_view_only()
    assert window._view_only and not toolbar.isVisible()
    window.resize(900, 700)
    window._exit_fullscreen()
    assert not window._view_only and toolbar.isVisible()


def test_temporal_subtraction_switches_and_restores_the_display(window):
    lut_before = window.lut_combo.currentIndex()
    window._on_temp_sub(True, 1)
    assert window._temp_sub_on and window.lut_combo.currentIndex() != lut_before
    window._on_temp_sub(False, 1)
    assert not window._temp_sub_on and window.lut_combo.currentIndex() == lut_before


def test_audio_toggle_without_audio_track_stays_off(window):
    window._audio_out = None
    window.son_btn.setChecked(True)
    window._toggle_audio()
    assert not window.son_btn.isChecked()


# ---------------------------------------------------------------- ROI


def test_drawn_roi_feeds_the_panel_and_the_spatial_fft(window):
    window._run_fft2d()
    assert "ROI" in window.statusBar().currentMessage()
    window.on_roi(1, 1, 2, 2)
    window._run_fft2d()
    assert "trop petite" in window.statusBar().currentMessage()
    window.on_roi(2, 2, 10, 8)
    assert window._roi == (2, 2, 10, 8)
    assert "10 x 8 px" in window.tools_panel.roi_panel.stats.text()
    window._run_fft2d()
    assert "10×8" in window.tools_panel.fft2d_info.text()
    window._roi = (40, 40, 5, 5)
    window.update_roi_panel()
    window.on_roi(0, 0, 0, 0)
    assert window._roi is None


def test_roi_follows_a_tracked_box_until_its_layer_is_removed(window, tmp_path):
    _with_boxes(window, tmp_path)
    window.show_index(1)
    track = window._annot_track_at(5, 5)
    assert track is not None and window._annot_track_at(15, 11) is None
    window._roi_track_id = track
    window._apply_roi_track(2)
    assert window._roi == (4, 4, 6, 6)
    assert window._annot_box_for_track(track, 5) is None
    index = next(i for i, layer in enumerate(window._layers) if layer["key"] == track)
    window._remove_layers([index])
    assert window._roi_track_id is None and not window._annotations


def test_existing_click_file_is_parsed_and_bad_lines_skipped(window, tmp_path):
    clicks = tmp_path / "clicks.csv"
    clicks.write_text("frame,x,y\n# note\n1,2,3\n4;5;6\nx,1,2\n\n7,8\n", encoding="utf-8")
    window.clicks_path = str(clicks)
    window._load_existing_clicks()
    assert window.clicks == [(1, 2, 3), (4, 5, 6)]


# ---------------------------------------------------------------- ouverture / depot


def test_open_paths_handles_folders_images_videos_and_errors(window, tmp_path, messages):
    other = _sequence(tmp_path / "other", count=3)
    window.open_paths([str(tmp_path / "other")])
    assert window.source.count == 3
    window.open_paths([other[1]])
    assert window.cur == 1
    window.open_paths(other[:2])
    assert window.source.count == 2 and window.source.name == "(selection)"

    video = tmp_path / "clip.mp4"
    writer = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*"mp4v"), 10, (16, 12))
    for index in range(4):
        writer.write(np.full((12, 16, 3), index * 40, np.uint8))
    writer.release()
    window.open_paths([str(video)])
    assert window.source.count >= 3

    window.open_paths([str(tmp_path / "missing.mp4")])
    empty = tmp_path / "empty"
    empty.mkdir()
    window.open_folder(str(empty))
    window.open_paths(["", None])
    assert [kind for kind, _text in messages] == ["critical", "warning"]


def test_yuv_files_open_with_the_geometry_dialog(window, tmp_path, monkeypatch, messages):
    from frameviewer.ui.main_window import MainWindow
    from frameviewer.ui.yuv_import_dialog import YuvImportDialog

    assert MainWindow._parse_yuv_dims("YUVframe.00001100-roi.4.2.yuv") == (4, 2)
    assert MainWindow._parse_yuv_dims("raw.yuv") == (0, 0)
    folder = tmp_path / "yuv"
    folder.mkdir()
    for index in range(2):
        (folder / f"frame{index}.4.2.yuv").write_bytes(bytes([index * 50] * 8))
    monkeypatch.setattr(YuvImportDialog, "exec", lambda _d: 1)
    window.open_paths([str(folder / "frame1.4.2.yuv")])
    assert window.source.count == 2 and window.cur == 1
    assert window._raw.shape[:2] == (2, 4)

    monkeypatch.setattr(YuvImportDialog, "exec", lambda _d: 0)
    window.open_yuv(str(folder))
    assert window.source.count == 2
    window.open_yuv(str(tmp_path / "seq"))
    assert messages and messages[-1][0] == "warning"


def _drop(window, paths):
    mime = QtCore.QMimeData()
    mime.setUrls([QtCore.QUrl.fromLocalFile(str(path)) for path in paths])
    event = QtGui.QDropEvent(
        QtCore.QPointF(5, 5), QtCore.Qt.CopyAction, mime, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier
    )
    window.dropEvent(event)
    return mime


def test_dropping_folders_and_media_opens_them(window, tmp_path, messages):
    _sequence(tmp_path / "dropped", count=2)
    _drop(window, [tmp_path / "dropped"])
    assert window.source.count == 2 and Path(window.source.directory) == tmp_path / "dropped"

    images = _sequence(tmp_path / "pick", count=3)
    _drop(window, images[:2])
    assert window.source.count == 2

    empty = tmp_path / "nothing"
    (empty / "sub").mkdir(parents=True)
    _drop(window, [empty])
    assert messages[-1][0] == "information"
    _drop(window, [])


# ---------------------------------------------------------------- plugins


def test_new_graph_plugin_is_created_in_the_chosen_root(window, plugin_root, monkeypatch, messages):
    app_root, user_root = plugin_root
    answers = iter([("1bad", True), ("graphe_test", True), ("graphe_test", True), ("", False)])
    monkeypatch.setattr(QtWidgets.QInputDialog, "getText", lambda *_a, **_k: next(answers))
    _click_message_box(monkeypatch, "Dossier utilisateur")
    window._new_graph_plugin_from_settings()
    assert messages[-1][0] == "warning"
    window._new_graph_plugin_from_settings()
    folder = user_root / "plugins_graphe_test"
    assert (folder / "manifest.json").is_file()
    window._new_graph_plugin_from_settings()
    assert "existe déjà" in messages[-1][1]
    window._new_graph_plugin_from_settings()
    for editor_window in list(getattr(window, "_graph_editor_windows", {}).values()):
        editor_window.editor.scene.clear()
        editor_window.close()

    _click_message_box(monkeypatch, "côté de l'app")
    assert window._ask_plugin_root() == str(app_root)
    _click_message_box(monkeypatch, "Annuler")
    assert window._ask_plugin_root() is None


def test_plugins_are_imported_then_deleted(window, plugin_root, tmp_path, monkeypatch, messages):
    app_root, _user_root = plugin_root
    source = tmp_path / "my_plugin"
    source.mkdir()
    (source / "plugin.py").write_text(SIMPLE_PLUGIN, encoding="utf-8")
    not_a_plugin = tmp_path / "empty_plugin"
    not_a_plugin.mkdir()
    for folder in (not_a_plugin, source, source):
        monkeypatch.setattr(
            QtWidgets.QFileDialog, "getExistingDirectory", lambda *_a, f=folder, **_k: str(f)
        )
        window._import_plugin()
    imported = app_root / "plugins_my_plugin"
    assert (imported / "plugin.py").is_file()
    assert [kind for kind, _text in messages] == ["warning", "warning"]
    assert "my_plugin" in [plugin.plugin_id for plugin in window._plugin_loader.plugins]

    monkeypatch.setattr(QtWidgets.QMessageBox, "question", lambda *_a: QtWidgets.QMessageBox.No)
    window._delete_plugin("my_plugin", str(imported))
    assert imported.is_dir()
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", lambda *_a: QtWidgets.QMessageBox.Yes)
    window._delete_plugin("my_plugin", str(imported))
    assert not imported.exists()
    assert "my_plugin" not in [plugin.plugin_id for plugin in window._plugin_loader.plugins]


def test_debug_frame_export_writes_a_frame_for_the_active_plugin(
    window, plugin_root, monkeypatch, messages
):
    app_root, _user_root = plugin_root
    folder = app_root / "plugins_simple"
    folder.mkdir()
    (folder / "plugin.py").write_text(SIMPLE_PLUGIN, encoding="utf-8")
    shown = []
    monkeypatch.setattr(QtWidgets.QDialog, "exec", lambda dialog: shown.append(dialog) or 0)
    window._plugin_loader.set_enabled_ids([])
    window._plugin_loader.reload_all()
    window._export_current_frame_for_debug()
    assert "Aucun plugin actif" in messages[-1][1] and shown == []

    window._plugin_loader.set_enabled_ids(["simple"])
    window._plugin_loader.reload_all()
    window.show_index(3)
    window._export_current_frame_for_debug()
    assert (folder / "debug" / "frame0003.npy").is_file()
    command = shown[0].findChild(QtWidgets.QPlainTextEdit).toPlainText()
    assert "--frame-index 3" in command and str(folder) in command

    window._raw = None
    window._export_current_frame_for_debug()
    assert "Aucune séquence" in messages[-1][1]


def test_plugin_element_keys_toggle_overlay_elements(window, plugin_root):
    app_root, _user_root = plugin_root
    folder = app_root / "plugins_keyed"
    folder.mkdir()
    (folder / "plugin.py").write_text(
        SIMPLE_PLUGIN.replace(
            'name = "Simple"',
            'name = "Keyed"\n\n    def overlay_elements(self, api):\n'
            '        return [("boxes", "Boites")]',
        ),
        encoding="utf-8",
    )
    window._plugin_loader.set_enabled_ids(["keyed"])
    window._plugin_loader.reload_all()
    plugin = window._plugin_loader.plugins[0]
    plugin.element_keys = {"boxes": "b"}
    assert window._toggle_plugin_elements_by_key("") is False
    assert window._toggle_plugin_elements_by_key("z") is False
    assert window._toggle_plugin_elements_by_key("B") is True
    assert window._plugin_view_state("keyed")["elements"]["boxes"] is False


def test_multiview_conversion_requires_several_views_and_a_source(window, monkeypatch, messages):
    from frameviewer.ui.export_dialogs import Mp4OptionsDialog

    opened = []
    monkeypatch.setattr(Mp4OptionsDialog, "exec", lambda _d: opened.append(True) or 0)
    window._convert_all_views()
    assert opened == []
    window._set_split("h2")
    window._convert_all_views()
    assert opened == [True]
    window.source = None
    window._convert_all_views()
    assert messages[-1][0] == "information"
