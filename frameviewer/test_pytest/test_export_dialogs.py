#### Aurelien Texier
#### Date : 2026-10-19
#### Obj  : tests des dialogues d'export et de conversion
"""Dialogues d'export et de conversion : clip, morceaux, ROI, calques, YOLO, YUV."""

from __future__ import annotations

import os

import cv2
import numpy as np
import pytest
from PySide6 import QtCore, QtGui, QtWidgets

from frameviewer.core.annotation_loader import load_annotations
from frameviewer.core.export_formats import ExportSpec
from frameviewer.core.sources import ImageSequenceSource, yuv_frame_bytes
from frameviewer.ui import export_dialogs
from frameviewer.ui.export_dialogs import (
    ClipExtractDialog,
    Mp4OptionsDialog,
    RoiConvertDialog,
    SplitExtractDialog,
)
from frameviewer.ui.export_jobs import run_sync
from frameviewer.ui.layer_export_dialog import LayerExportDialog, _RangeBar
from frameviewer.ui.yolo_convert_dialog import YoloConvertDialog
from frameviewer.ui.yuv_import_dialog import YuvImportDialog
from frameviewer.workers.convert_worker import ConvertWorker

VER_BOXES = (
    "1 1 2 2 8 8 1 car\n"
    "2 1 3 3 9 9 1 car\n"
    "2 1 1 1 4 4 2 person\n"
    "3 1 4 4 10 10 1 car\n"
    "4 1 2 2 6 6 2 person\n"
)


def _sequence(folder, count=4, step=40, size=(12, 16)):
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for index in range(count):
        path = folder / f"f_{index:02d}.png"
        image = np.full(size, index * step, np.uint8)
        image[2:6, 3:9] = 255
        cv2.imwrite(str(path), image)
        paths.append(str(path))
    return ImageSequenceSource(paths, label=folder.name, directory=str(folder))


@pytest.fixture
def window(qapp, tmp_path):
    from frameviewer.ui.main_window import MainWindow

    win = MainWindow()
    win.set_source(_sequence(tmp_path / "seq"))
    yield win
    win.close()


def _with_boxes(window, tmp_path):
    ver = tmp_path / "boxes.ver"
    ver.write_text(VER_BOXES, encoding="utf-8")
    window._apply_loaded_annotations(str(ver), load_annotations(ver, 16, 12), False, 1)
    window._annot_path = str(ver)
    return ver


def _sync(dialog, monkeypatch):
    monkeypatch.setattr(dialog, "_launch", lambda job: run_sync(job))


def _choose_folder(monkeypatch, folder):
    monkeypatch.setattr(
        QtWidgets.QFileDialog, "getExistingDirectory", lambda *_a, **_k: str(folder)
    )


def _choose_file(monkeypatch, path):
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *_a, **_k: (str(path), ""))


# ---------------------------------------------------------------- clip


def test_clip_copy_links_files_and_slices_tracked_boxes(window, tmp_path, monkeypatch):
    _with_boxes(window, tmp_path)
    dialog = ClipExtractDialog(window, 1, 3)
    assert dialog._export_annot_chk.isChecked()
    dialog._panel.set_format("copy")
    assert dialog._symlink_chk.isEnabled() and dialog._symlink_note.text() == ""
    dialog._symlink_chk.setChecked(True)
    out = tmp_path / "clip"
    out.mkdir()
    _sync(dialog, monkeypatch)
    _choose_folder(monkeypatch, out)
    dialog._extract()

    copies = sorted(path.name for path in out.glob("frame_*.png"))
    assert copies == ["frame_00000.png", "frame_00001.png", "frame_00002.png"]
    assert "Liens créés" in dialog._status.text()
    ver_lines = (out / "annotations.ver").read_text(encoding="utf-8").splitlines()
    # frames 2..4 (1-based) become 1..3 in the clip
    assert len(ver_lines) == 4 and ver_lines[0].startswith("1.000000e+00")

    dialog._panel.set_format("png")
    assert not dialog._symlink_chk.isEnabled() and not dialog._symlink_chk.isChecked()
    assert dialog._symlink_chk.font().strikeOut()
    dialog.close()


def test_clip_png_export_crops_to_the_roi_and_writes_yolo_boxes(window, tmp_path, monkeypatch):
    _with_boxes(window, tmp_path)
    dialog = ClipExtractDialog(window, 0, 1, crop_rect=(3, 2, 6, 4))
    assert not dialog._panel.offers("copy")
    dialog._panel.set_format("png")
    out = tmp_path / "png"
    out.mkdir()
    dialog._snap.annot_path = "boxes.txt"
    _sync(dialog, monkeypatch)
    _choose_folder(monkeypatch, out)
    dialog._extract()

    written = sorted(out.glob("*.png"))
    assert len(written) == 2
    assert cv2.imread(str(written[0]), cv2.IMREAD_UNCHANGED).shape[:2] == (4, 6)
    yolo = (out / "annotations.txt").read_text(encoding="utf-8").splitlines()
    assert len(yolo) == 3
    # car (2,2)-(8,8) in the crop (3,2) 6x4 -> (0,0)-(5,4), normalised on 6x4
    assert yolo[0].split()[0] == "0" and yolo[0].split()[2:] == [
        "0.416667",
        "0.500000",
        "0.833333",
        "1.000000",
    ]
    assert "frame(s) écrite(s)" in dialog._status.text()
    dialog.close()


def test_clip_cancelled_folder_choice_does_nothing(window, monkeypatch):
    dialog = ClipExtractDialog(window, 0, 1, has_in_out=False)
    assert not dialog._export_annot_chk.isChecked()
    launched = []
    monkeypatch.setattr(dialog, "_launch", launched.append)
    _choose_folder(monkeypatch, "")
    dialog._extract()
    dialog._panel.set_format("mp4")
    _choose_file(monkeypatch, "")
    dialog._extract()
    assert launched == []
    dialog.close()


def test_stream_copy_falls_back_to_reencoding_without_a_video_source(window, tmp_path, monkeypatch):
    dialog = ClipExtractDialog(window, 0, 3, has_in_out=False)
    out = tmp_path / "clip.mp4"
    run_sync(dialog._job_stream_copy(str(out), 0, 3, ExportSpec(fmt="mp4", fps=10.0)))
    assert out.is_file() and out.stat().st_size > 0
    monkeypatch.setattr(export_dialogs.shutil, "which", lambda _name: None)
    assert run_sync(dialog._job_ffmpeg(str(out), 0, 1)) is None
    dialog.close()


def test_links_fall_back_to_hard_links_then_copies(window, tmp_path, monkeypatch):
    dialog = ClipExtractDialog(window, 0, 0, has_in_out=False)
    source = tmp_path / "src.txt"
    source.write_text("data", encoding="utf-8")
    target = tmp_path / "dst.txt"
    target.write_text("old", encoding="utf-8")

    def refuse(*_args):
        raise OSError("refused")

    monkeypatch.setattr(export_dialogs.os, "symlink", refuse)
    assert dialog._link_or_copy(str(source), str(target)) == "hard"
    monkeypatch.setattr(export_dialogs.os, "link", refuse)
    assert dialog._link_or_copy(str(source), str(target)) == "copy"
    assert target.read_text(encoding="utf-8") == "data"
    dialog.close()


def test_plugin_input_files_are_sliced_and_reindexed(window, tmp_path):
    dialog = ClipExtractDialog(window, 2, 3)
    dest = tmp_path / "out"
    dest.mkdir()
    one_based = tmp_path / "boxes.csv"
    one_based.write_text("Frame;x\n1;a\n3;b\n4;c\n\n9;d\nx;e\n", encoding="utf-8")
    dialog._slice_one_plugin_file(str(one_based), str(dest), 2, 3, True, "demo", "boxes")
    assert (dest / "demo_boxes_boxes.csv").read_text(encoding="utf-8").splitlines() == [
        "Frame;x",
        "1;b",
        "2;c",
    ]
    zero_based = tmp_path / "points.tsv"
    zero_based.write_text("frame_id\tv\n0\ta\n2.5\tb\n3\tc\n", encoding="utf-8")
    dialog._slice_one_plugin_file(
        str(zero_based), str(tmp_path / "clip.mp4"), 2, 3, False, "demo", "pts"
    )
    lines = (tmp_path / "clip_demo_pts.tsv").read_text(encoding="utf-8").splitlines()
    assert lines == ["frame_id\tv", "0.5\tb", "1\tc"]

    no_frame = tmp_path / "other.csv"
    no_frame.write_text("a,b\n1,2\n", encoding="utf-8")
    dialog._slice_one_plugin_file(str(no_frame), str(dest), 2, 3, True, "demo", "o")
    assert (dest / "demo_o_other.csv").is_file()
    binary = tmp_path / "blob.bin"
    binary.write_bytes(b"\x00\x01")
    dialog._slice_one_plugin_file(str(binary), str(dest), 2, 3, True, "demo", "b")
    assert (dest / "demo_b_blob.bin").read_bytes() == b"\x00\x01"
    empty = tmp_path / "empty.csv"
    empty.write_text("", encoding="utf-8")
    dialog._slice_one_plugin_file(str(empty), str(dest), 2, 3, True, "demo", "e")
    assert not (dest / "demo_e_empty.csv").exists()
    assert "SANS ré-indexation" in dialog._status.text()
    dialog.close()


def test_active_plugin_inputs_are_exported_next_to_the_clip(window, tmp_path, monkeypatch):
    data = tmp_path / "rows.csv"
    data.write_text("frame,v\n0,a\n1,b\n", encoding="utf-8")

    class Active:
        plugin_id = "demo"

    monkeypatch.setattr(window._plugin_loader, "enabled_plugins", lambda: [Active(), Active()])
    monkeypatch.setattr(
        window, "_visible_contracts", lambda _pid, _key: [{"rows": str(data), "none": None}]
    )
    dialog = ClipExtractDialog(window, 1, 1)
    dest = tmp_path / "dest"
    dest.mkdir()
    dialog._export_plugin_data_slice(str(dest), 1, 1, True)
    assert (dest / "demo_rows_rows.csv").read_text(encoding="utf-8").splitlines() == [
        "frame,v",
        "0,b",
    ]
    monkeypatch.setattr(
        window, "_visible_contracts", lambda *_a: (_ for _ in ()).throw(KeyError("x"))
    )
    dialog._export_plugin_data_slice(str(dest), 1, 1, True)
    dialog.close()


def test_closing_during_export_can_continue_or_cancel(window, monkeypatch):
    dialog = ClipExtractDialog(window, 0, 1, has_in_out=False)
    monkeypatch.setattr(dialog._runner, "busy", lambda: True)
    cancelled = []
    monkeypatch.setattr(dialog._runner, "cancel", lambda: cancelled.append(True))

    def pick(text):
        def run(box):
            next(b for b in box.buttons() if text in b.text()).click()
            return 0

        return run

    dialog.show()
    monkeypatch.setattr(QtWidgets.QMessageBox, "exec", pick("arrière-plan"))
    dialog.done(0)
    assert not dialog.isVisible() and cancelled == []
    monkeypatch.setattr(QtWidgets.QMessageBox, "exec", pick("Rester"))
    dialog.done(0)
    assert cancelled == []
    monkeypatch.setattr(QtWidgets.QMessageBox, "exec", pick("Annuler"))
    dialog.done(0)
    assert cancelled == [True]


def test_finished_hidden_export_reports_in_the_status_bar(window):
    dialog = ClipExtractDialog(window, 0, 1, has_in_out=False)
    dialog._status.setText("ligne 1\nexport fini")
    dialog._on_job_finished(True, "")
    assert window.statusBar().currentMessage() == "export fini"
    other = ClipExtractDialog(window, 0, 1, has_in_out=False)
    other.show()
    other._on_job_finished(False, "")
    assert other._status.text() == "Export interrompu."
    other.close()


# ---------------------------------------------------------------- morceaux


def test_split_export_writes_one_folder_per_segment_with_sidecars(window, tmp_path, monkeypatch):
    _with_boxes(window, tmp_path)
    dialog = SplitExtractDialog(window, [(0, 1), (2, 3), (3, 3)], crop_rect=(0, 0, 8, 8))
    assert dialog._segments == [(0, 1), (2, 3)] and dialog._sidecar_chk.isChecked()
    dialog._panel.set_format("png")
    dialog._name_edit.setText("mon clip/?")
    out = tmp_path / "parts"
    out.mkdir()
    _sync(dialog, monkeypatch)
    _choose_folder(monkeypatch, out)
    dialog._extract_all()
    folders = sorted(path.name for path in out.iterdir())
    assert folders == ["mon clip_0_1", "mon clip_2_3"]
    assert len(list((out / "mon clip_2_3").glob("*.png"))) == 2
    assert (out / "mon clip_0_1" / "annotations.ver").is_file()
    assert "2/2 morceau(x)" in dialog._status.text()
    assert dialog._sanitize("///") == "clip"
    dialog.close()


def test_split_copy_propagates_links_and_reports_empty_lists(window, tmp_path, monkeypatch):
    dialog = SplitExtractDialog(window, [(0, 2)])
    dialog._panel.set_format("copy")
    dialog._symlink_chk.setChecked(True)
    dialog._sidecar_chk.setChecked(False)
    out = tmp_path / "parts"
    out.mkdir()
    _sync(dialog, monkeypatch)
    _choose_folder(monkeypatch, out)
    dialog._extract_all()
    (part,) = out.iterdir()
    assert len(list(part.iterdir())) == 3
    dialog.close()

    empty = SplitExtractDialog(window, [(4, 2)])
    empty._extract_all()
    assert "Aucun morceau" in empty._status.text()
    empty.close()


# ---------------------------------------------------------------- ROI


def test_roi_export_pads_the_crop_and_writes_a_heatmap(window, tmp_path, monkeypatch):
    window._roi = (2, 2, 4, 3)
    window._roi_track_id = None
    dialog = RoiConvertDialog(window)
    assert dialog._zone.mode() == "fixed" and not dialog._panel.offers("copy")
    dialog._panel.set_format("png")
    dialog._zone.set_padding(1)
    dialog._zone.set_heatmap(True)
    out = tmp_path / "roi"
    out.mkdir()
    _sync(dialog, monkeypatch)
    _choose_folder(monkeypatch, out)
    dialog._extract()
    heatmap = out / "heatmap.png"
    assert heatmap.is_file() and cv2.imread(str(heatmap)).shape[0] > 256
    crops = sorted(out.glob("frame_*.png"))
    assert len(crops) == 4
    assert cv2.imread(str(crops[0]), cv2.IMREAD_UNCHANGED).shape[:2] == (5, 6)
    dialog.close()


def test_tracked_roi_follows_the_box_and_skips_missing_frames(window, tmp_path, monkeypatch):
    _with_boxes(window, tmp_path)
    window._roi = (0, 0, 4, 4)
    window._roi_track_id = 2
    dialog = RoiConvertDialog(window)
    assert dialog._zone.mode() == "tracked"
    assert dialog._geom.region(0) is None
    assert dialog._geom.region(1) == (1, 1, 3, 3)
    assert dialog._cut_frame(dialog._snap.raw(0), 0) is None
    rows = []
    monkeypatch.setattr(dialog, "_write_heatmap", lambda _p, r, _f: rows.extend(r))
    run_sync(dialog._job_heatmap(str(tmp_path / "h.png"), range(4)))
    assert len(rows) == 4 and not rows[0].any() and rows[1].any()
    dialog._panel.set_format("mp4")
    _choose_file(monkeypatch, "")
    launched = []
    monkeypatch.setattr(dialog, "_launch", launched.append)
    dialog._extract()
    assert launched == []
    dialog.close()


def test_mp4_options_dialog_only_offers_mp4(qapp):
    dialog = Mp4OptionsDialog(None, 12.5)
    assert dialog.panel.fmt() == "mp4" and not dialog.panel.offers("png")
    dialog.close()


# ---------------------------------------------------------------- calques .ver


def test_layer_export_splits_or_merges_tracks_over_a_frame_range(window, tmp_path, monkeypatch):
    _with_boxes(window, tmp_path)
    dialog = LayerExportDialog(window)
    parent = dialog._tree.topLevelItem(0)
    assert parent.childCount() == 2
    dialog._sp_lo.setValue(1)
    dialog._sp_hi.setValue(0)
    assert dialog._sp_hi.value() == 1 and dialog._bar.values() == (1, 1)
    dialog._on_bar_changed(1, 3)
    assert (dialog._sp_lo.value(), dialog._sp_hi.value()) == (1, 3)

    out = tmp_path / "layers"
    out.mkdir()
    _choose_folder(monkeypatch, out)
    dialog._export()
    assert sorted(path.name for path in out.iterdir()) == ["track_1.ver", "track_2.ver"]
    assert len((out / "track_1.ver").read_text(encoding="utf-8").splitlines()) == 2

    dialog._rb_merge.setChecked(True)
    dialog._export()
    assert len((out / "merged.ver").read_text(encoding="utf-8").splitlines()) == 4

    dialog._sp_lo.setValue(2)
    dialog._sp_hi.setValue(2)
    parent.child(0).setCheckState(0, QtCore.Qt.Unchecked)
    dialog._export()
    assert "Aucune annotation" in dialog._status.text()
    parent.child(1).setCheckState(0, QtCore.Qt.Unchecked)
    dialog._export()
    assert "Coche au moins" in dialog._status.text()
    dialog.close()


def test_range_bar_drags_the_nearest_handle(qapp):
    bar = _RangeBar()
    bar.resize(116, 30)
    bar.set_range(11)
    seen = []
    bar.rangeChanged.connect(lambda lo, hi: seen.append((lo, hi)))

    def event(kind, x):
        return QtGui.QMouseEvent(
            kind,
            QtCore.QPointF(x, 15),
            QtCore.QPointF(x, 15),
            QtCore.Qt.LeftButton,
            QtCore.Qt.LeftButton,
            QtCore.Qt.NoModifier,
        )

    bar.mousePressEvent(event(QtCore.QEvent.MouseButtonPress, 30))
    bar.mouseMoveEvent(event(QtCore.QEvent.MouseMove, 38))
    bar.mouseReleaseEvent(event(QtCore.QEvent.MouseButtonRelease, 38))
    bar.mouseMoveEvent(event(QtCore.QEvent.MouseMove, 90))
    bar.mousePressEvent(event(QtCore.QEvent.MouseButtonPress, 200))
    assert seen[:2] == [(2, 10), (3, 10)] and bar.values() == (3, 10)
    bar.set_values(8, 2)
    assert bar.values() == (8, 8)
    assert not bar.grab().isNull()


# ---------------------------------------------------------------- YOLO


def test_tracked_boxes_export_to_a_yolo_dataset(window, tmp_path, monkeypatch):
    _with_boxes(window, tmp_path)
    dialog = YoloConvertDialog(window)
    assert dialog._dir_combo.currentData() == "ver2yolo"
    dialog._set_split(50, 30, 30)
    assert "110%" in dialog._split_warn.text()
    dialog._set_split(0, 0, 0)
    assert "= 0" in dialog._split_warn.text()
    dialog._do_ver2yolo()
    assert "dossier de sortie" in dialog._status.text()

    out = tmp_path / "dataset"
    _choose_folder(monkeypatch, out)
    dialog._browse_out_dir()
    assert dialog._out_dir_edit.text() == str(out)
    dialog._do_ver2yolo()
    assert "0/0/0" in dialog._status.text()

    dialog._set_split(100, 0, 0)
    assert dialog._split_warn.text() == ""
    dialog._images_chk.setChecked(True)
    dialog._class_edit.setText("car, person")
    dialog._do_ver2yolo()
    assert "train=4" in dialog._status.text()
    assert (out / "data.yaml").is_file()
    assert len(list((out / "images" / "train").glob("*"))) == 4

    for index in range(dialog._ver_tree.topLevelItemCount()):
        parent = dialog._ver_tree.topLevelItem(index)
        for child in range(parent.childCount()):
            parent.child(child).setCheckState(0, QtCore.Qt.Unchecked)
    dialog._do_ver2yolo()
    assert "Coche au moins" in dialog._status.text()
    dialog.close()


def test_yolo_folder_imports_back_to_tracked_boxes(window, data_dir, tmp_path, monkeypatch):
    dialog = YoloConvertDialog(window)
    dialog._dir_combo.setCurrentIndex(dialog._dir_combo.findData("yolo2ver"))
    dialog._do_yolo2ver()
    assert "source valide" in dialog._status.text()

    folder = data_dir / "annotations_yolo"
    _choose_folder(monkeypatch, folder)
    dialog._browse_yolo_src()
    assert dialog._yolo_src_edit.text() == str(folder)
    dialog._do_yolo2ver()
    assert "sortie .ver" in dialog._status.text()

    merged = data_dir / "merged_yolo.txt"
    _choose_folder(monkeypatch, "")
    monkeypatch.setattr(
        QtWidgets.QFileDialog, "getOpenFileName", lambda *_a, **_k: (str(merged), "")
    )
    dialog._browse_yolo_src()
    assert dialog._yolo_src_edit.text() == str(merged)

    target = tmp_path / "import.ver"
    _choose_file(monkeypatch, target)
    dialog._browse_out_ver()
    dialog._sp_w.setValue(1920)
    dialog._sp_h.setValue(1080)
    dialog._do_yolo2ver()
    assert ".ver écrit" in dialog._status.text() and target.is_file()

    empty = tmp_path / "empty_yolo"
    empty.mkdir()
    dialog._yolo_src_edit.setText(str(empty))
    dialog._do_yolo2ver()
    assert "Aucune boîte" in dialog._status.text()
    dialog.close()


def test_loaded_yolo_layer_prefills_the_import_source(window, data_dir):
    folder = data_dir / "annotations_yolo"
    loaded = load_annotations(folder, 16, 12)
    window._apply_loaded_annotations(str(folder), loaded, True, 1)
    for layer in window._layers:
        layer["path"] = str(folder)
    dialog = YoloConvertDialog(window)
    assert dialog._dir_combo.currentData() == "yolo2ver"
    dialog._use_loaded_yolo_layer()
    assert dialog._yolo_src_edit.text() == str(folder)
    dialog._yolo_layers.append((99, {"path": str(folder / "other")}))
    dialog._use_loaded_yolo_layer()
    assert "Plusieurs calques" in dialog._status.text()
    dialog._yolo_layers.clear()
    dialog._use_loaded_yolo_layer()
    assert "introuvable" in dialog._status.text()
    dialog.close()


# ---------------------------------------------------------------- YUV / conversion


def test_yuv_dialog_checks_the_geometry_against_the_file_size(qapp):
    frame = yuv_frame_bytes(4, 2, "gray8")
    dialog = YuvImportDialog(None, frame, 4, 2, "gray8")
    assert dialog._ok.isEnabled() and dialog._info.text().startswith("OK")
    assert dialog.result_params() == (4, 2, "gray8")
    dialog._w.setValue(2)
    assert "contient 2 frames" in dialog._info.text()
    dialog._w.setValue(3)
    assert "Ne correspond pas" in dialog._info.text()
    big = YuvImportDialog(None, 10)
    assert big.result_params()[:2] == (1280, 720) and not big._ok.isEnabled()


def _run_worker(worker):
    events = {"done": [], "failed": [], "progress": []}
    worker.finished_ok.connect(lambda path, count: events["done"].append(count))
    worker.failed.connect(events["failed"].append)
    worker.progress.connect(lambda cur, total: events["progress"].append((cur, total)))
    worker.run()
    return events


def _worker(kind, source, out, mode, **kwargs):
    return ConvertWorker(
        kind,
        source,
        str(out),
        mode,
        0,
        255,
        None,
        None,
        0,
        kwargs.pop("step", 1),
        (0, 255),
        **kwargs,
    )


def test_convert_worker_writes_rendered_raw_and_video_outputs(qapp, tmp_path):
    paths = _sequence(tmp_path / "seq", count=5).paths
    events = _run_worker(_worker("images", paths, tmp_path / "png8", "png8", temporal_sub_k=1))
    assert events["done"] == [5] and events["progress"][-1] == (5, 5)
    assert len(os.listdir(tmp_path / "png8")) == 5

    events = _run_worker(_worker("images", paths, tmp_path / "png16", "png16", step=2))
    assert events["done"] == [3]

    video = tmp_path / "video" / "out.mp4"
    events = _run_worker(_worker("images", paths, video, "mp4", fps=0))
    assert events["done"] == [5] and video.is_file()
    events = _run_worker(_worker("video", str(video), tmp_path / "from_video", "png8", step=2))
    assert events["done"] == [3]


def test_convert_worker_reports_unknown_sources_and_interruptions(qapp, tmp_path):
    events = _run_worker(_worker("unknown", None, tmp_path / "x", "png8"))
    assert "inconnu" in events["failed"][0]
    paths = _sequence(tmp_path / "seq", count=2).paths
    worker = _worker("images", paths, tmp_path / "stopped", "png8")
    worker.stop()
    events = _run_worker(worker)
    assert events["failed"] == ["Conversion interrompue (0 images ecrites)."]
    blocked = tmp_path / "file_not_dir"
    blocked.write_text("", encoding="utf-8")
    events = _run_worker(_worker("images", paths, blocked, "png8"))
    assert events["failed"] and not events["done"]
