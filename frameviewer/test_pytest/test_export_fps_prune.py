#### Aurelien Texier
#### Date : 2026-11-10
#### Obj  : tests de l'export MP4 (FPS sans perte) et de l'elagage
"""Export MP4 : la cadence ne touche ni au nombre ni a la taille des frames,
et l'elagage garde exactement une frame sur N de la plage choisie."""

from __future__ import annotations

import cv2
import numpy as np
import pytest
from PySide6 import QtCore, QtWidgets

from frameviewer.core.annotation_loader import load_annotations
from frameviewer.core.export_formats import (
    ExportSpec,
    Mp4Writer,
    find_ffmpeg,
    pruned_count,
    pruned_indices,
)
from frameviewer.core.sources import ImageSequenceSource
from frameviewer.ui.export_dialogs import ClipExtractDialog, RoiConvertDialog, SplitExtractDialog
from frameviewer.ui.export_jobs import run_sync
from frameviewer.ui.export_prune import PRUNE_ON_KEY, PRUNE_STEP_KEY, PruneOptions

ENCODERS = ["mp4v"] + (["h264", "h265"] if find_ffmpeg() else [])
FRAME_RATES = [1.0, 7.5, 25.0, 240.0]


def _read_back(path):
    """(frames decodees, taille, cadence annoncee) d'un MP4."""
    cap = cv2.VideoCapture(str(path))
    fps = cap.get(cv2.CAP_PROP_FPS)
    count, shape = 0, None
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        count += 1
        shape = frame.shape[:2]
    cap.release()
    return count, shape, fps


def _sequence(folder, count, size=(12, 16)):
    """Frame i : niveau de gris 10 * i, pour retrouver l'indice source."""
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for index in range(count):
        path = folder / f"f_{index:02d}.png"
        cv2.imwrite(str(path), np.full(size, 10 * index, np.uint8))
        paths.append(str(path))
    return ImageSequenceSource(paths, label=folder.name, directory=str(folder))


@pytest.fixture
def window(qapp, tmp_path):
    from frameviewer.ui.main_window import MainWindow

    win = MainWindow()
    win.set_source(_sequence(tmp_path / "seq", 10))
    yield win
    win.close()


def _sync(dialog, monkeypatch):
    monkeypatch.setattr(dialog, "_launch", lambda job: run_sync(job))


def _choose_folder(monkeypatch, folder):
    monkeypatch.setattr(
        QtWidgets.QFileDialog, "getExistingDirectory", lambda *_a, **_k: str(folder)
    )


def _choose_file(monkeypatch, path):
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *_a, **_k: (str(path), ""))


def _levels(folder, pattern="*.png"):
    return [
        int(cv2.imread(str(p), cv2.IMREAD_UNCHANGED).flat[0]) for p in sorted(folder.glob(pattern))
    ]


# --- cadence ------------------------------------------------------------------------


@pytest.mark.parametrize("encoder", ENCODERS)
@pytest.mark.parametrize("fps", FRAME_RATES)
def test_frame_rate_only_changes_the_container_rate(tmp_path, encoder, fps):
    out = tmp_path / "rate.mp4"
    writer = Mp4Writer(str(out), ExportSpec(fmt="mp4", encoder=encoder, fps=fps, speed="veryfast"))
    for index in range(13):
        writer.write(index, np.full((24, 32, 3), index * 15, np.uint8))
    writer.close()
    count, shape, rate = _read_back(out)
    assert writer.count == 13 and count == 13
    assert shape == (24, 32)
    assert rate == pytest.approx(fps, rel=1e-3)


@pytest.mark.skipif(find_ffmpeg() is None, reason="ffmpeg not installed")
@pytest.mark.parametrize("encoder", ["h264", "h265"])
def test_ffmpeg_keeps_odd_sizes_exactly(tmp_path, encoder):
    out = tmp_path / "odd.mp4"
    writer = Mp4Writer(str(out), ExportSpec(fmt="mp4", encoder=encoder, fps=3, speed="veryfast"))
    for index in range(5):
        writer.write(index, np.full((23, 33, 3), index * 40, np.uint8))
    writer.close()
    assert _read_back(out)[:2] == (5, (23, 33))


def test_mpeg4_odd_size_keeps_every_pixel(tmp_path):
    """MPEG-4 Part 2 impose des dimensions paires : la derniere ligne et la
    derniere colonne sont dupliquees, jamais rognees."""
    out = tmp_path / "odd.mp4"
    writer = Mp4Writer(str(out), ExportSpec(fmt="mp4", encoder="mp4v", fps=60))
    for index in range(5):
        writer.write(index, np.full((23, 33), index * 40, np.uint8))
    writer.close()
    assert _read_back(out)[:2] == (5, (24, 34))


@pytest.mark.parametrize("fps", [2.0, 120.0])
def test_clip_dialog_mp4_keeps_count_and_size_for_any_rate(window, tmp_path, monkeypatch, fps):
    dialog = ClipExtractDialog(window, 0, 9, has_in_out=False)
    dialog._panel.set_format("mp4")
    dialog._panel._fps.setValue(fps)
    out = tmp_path / "clip.mp4"
    _sync(dialog, monkeypatch)
    _choose_file(monkeypatch, out)
    dialog._extract()
    count, shape, rate = _read_back(out)
    assert (count, shape) == (10, (12, 16))
    assert rate == pytest.approx(fps, rel=1e-3)
    dialog.close()


# --- elagage : indices ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("start", "end", "step", "expected"),
    [
        (0, 9, 1, list(range(10))),
        (0, 9, 3, [0, 3, 6, 9]),  # la derniere frame tombe pile
        (0, 8, 3, [0, 3, 6]),
        (5, 14, 4, [5, 9, 13]),  # plage partielle : compte depuis IN
        (2, 2, 5, [2]),  # plage d'une frame
        (0, 4, 10, [0]),  # N plus grand que la plage
        (0, 4, 0, [0, 1, 2, 3, 4]),  # N invalide : pas d'elagage
    ],
)
def test_pruned_indices(start, end, step, expected):
    assert list(pruned_indices(start, end, step)) == expected
    assert pruned_count(end - start + 1, step) == len(expected)


def test_pruned_count_of_an_empty_range():
    assert pruned_count(0, 3) == 0
    assert pruned_count(-4, 2) == 0


# --- elagage : composant commun ---------------------------------------------------------


def test_prune_options_are_off_by_default_and_count_the_output(qapp):
    prune = PruneOptions([10, 7])
    assert prune.step() == 1 and not prune._step.isEnabled()
    assert prune.output_count() == 17
    prune.set_pruning(True, 3)
    assert prune._step.isEnabled() and prune.step() == 3
    assert prune.output_count() == 4 + 3
    assert prune._output.text() == "Frames en sortie : 7 / 17"
    prune._step.setValue(1)  # N >= 2
    assert prune.step() == 2
    prune.set_pruning(False)
    assert prune.step() == 1 and prune.output_count() == 17


def test_prune_options_persist_in_the_user_settings(qapp, tmp_path):
    settings = QtCore.QSettings(str(tmp_path / "settings.ini"), QtCore.QSettings.IniFormat)
    first = PruneOptions([10], settings)
    first.set_pruning(True, 4)
    settings.sync()
    reread = QtCore.QSettings(str(tmp_path / "settings.ini"), QtCore.QSettings.IniFormat)
    assert reread.value(PRUNE_STEP_KEY) in (4, "4")
    restored = PruneOptions([10], reread)
    assert restored.step() == 4 and restored.output_count() == 3
    reread.setValue(PRUNE_ON_KEY, "false")
    assert PruneOptions([10], reread).step() == 1


def test_prune_choice_is_shared_by_the_export_dialogs(window):
    clip = ClipExtractDialog(window, 0, 9)
    clip._prune.set_pruning(True, 5)
    clip.close()
    split = SplitExtractDialog(window, [(0, 4), (5, 9)])
    assert split._prune.step() == 5 and split._prune.output_count() == 2
    split.close()


def test_prune_option_is_translated_once_the_dialog_is_shown(window):
    window._set_ui_language("en")
    dialog = ClipExtractDialog(window, 0, 9)
    dialog._prune.set_pruning(True, 3)
    dialog.show()
    QtWidgets.QApplication.processEvents()
    assert dialog._prune._check.text() == "Prune: keep 1 frame out of"
    assert dialog._prune._output.text() == "Output frames: 4 / 10"
    dialog.close()


# --- elagage : points d'entree -----------------------------------------------------------


def test_clip_prune_keeps_one_frame_out_of_n_of_a_partial_range(window, tmp_path, monkeypatch):
    dialog = ClipExtractDialog(window, 2, 8)
    dialog._panel.set_format("png")
    dialog._prune.set_pruning(True, 3)
    assert dialog._prune.output_count() == 3
    out = tmp_path / "png"
    out.mkdir()
    _sync(dialog, monkeypatch)
    _choose_folder(monkeypatch, out)
    dialog._extract()
    assert _levels(out) == [20, 50, 80]  # frames source 2, 5, 8
    assert "3 frame(s)" in dialog._status.text()
    dialog.close()


@pytest.mark.parametrize("fps", [1.0, 240.0])
def test_convert_prune_mp4_counts_exact_frames_at_source_size(window, tmp_path, monkeypatch, fps):
    dialog = ClipExtractDialog(window, 0, 9, has_in_out=False)
    dialog._panel.set_format("mp4")
    dialog._panel._fps.setValue(fps)
    dialog._prune.set_pruning(True, 4)
    out = tmp_path / "pruned.mp4"
    _sync(dialog, monkeypatch)
    _choose_file(monkeypatch, out)
    dialog._extract()
    assert _read_back(out)[:2] == (3, (12, 16))  # frames 0, 4, 8
    dialog.close()


def test_copy_prune_copies_only_the_kept_source_files(window, tmp_path):
    dialog = ClipExtractDialog(window, 1, 9)
    dialog._panel.set_format("copy")
    out = tmp_path / "copy"
    out.mkdir()
    run_sync(dialog._job_for(dialog._panel.spec(), str(out), 1, 9, 4))
    assert _levels(out) == [10, 50, 90]
    dialog.close()


def test_stream_copy_with_pruning_reencodes_the_kept_frames(window, tmp_path):
    dialog = ClipExtractDialog(window, 0, 9, has_in_out=False)
    out = tmp_path / "copy.mp4"
    run_sync(dialog._job_for(ExportSpec(fmt="mp4", encoder="copy", fps=10), str(out), 0, 9, 2))
    assert _read_back(out)[:2] == (5, (12, 16))
    dialog.close()


def test_split_prune_applies_to_each_segment_from_its_in(window, tmp_path, monkeypatch):
    dialog = SplitExtractDialog(window, [(0, 4), (5, 9)])
    dialog._panel.set_format("png")
    dialog._sidecar_chk.setChecked(False)
    dialog._prune.set_pruning(True, 2)
    assert dialog._prune.output_count() == 6
    dialog._name_edit.setText("part")
    out = tmp_path / "parts"
    out.mkdir()
    _sync(dialog, monkeypatch)
    _choose_folder(monkeypatch, out)
    dialog._extract_all()
    assert _levels(out / "part_0_4") == [0, 20, 40]
    assert _levels(out / "part_5_9") == [50, 70, 90]
    dialog.close()


def test_roi_prune_keeps_one_crop_out_of_n(window, tmp_path, monkeypatch):
    window._roi = (2, 2, 4, 3)
    window._roi_track_id = None
    dialog = RoiConvertDialog(window)
    dialog._panel.set_format("png")
    dialog._prune.set_pruning(True, 3)
    out = tmp_path / "roi"
    out.mkdir()
    _sync(dialog, monkeypatch)
    _choose_folder(monkeypatch, out)
    dialog._extract()
    assert _levels(out, "frame_*.png") == [0, 30, 60, 90]
    assert cv2.imread(str(out / "frame_00000.png"), cv2.IMREAD_UNCHANGED).shape[:2] == (3, 4)
    dialog.close()


def test_pruned_clip_reindexes_boxes_and_layers(window, tmp_path, monkeypatch):
    ver = tmp_path / "boxes.ver"
    # frames 1-based 1, 2, 3 : seules 1 et 3 (indices 0 et 2) restent avec N=2
    ver.write_text("1 1 2 2 8 8 1 car\n2 1 3 3 9 9 1 car\n3 1 4 4 10 10 1 car\n", encoding="utf-8")
    window._apply_loaded_annotations(str(ver), load_annotations(ver, 16, 12), False, 1)
    window._annot_path = str(ver)
    dialog = ClipExtractDialog(window, 0, 3)
    dialog._snap.overlays = {0: ["a"], 1: ["b"], 2: ["c"]}
    dialog._snap.sidecar_offset = 0
    written = {}
    monkeypatch.setattr(
        "frameviewer.ui.export_dialogs.write_overlay_sidecar",
        lambda sub, path: written.update(sub),
    )
    dialog._panel.set_format("png")
    dialog._prune.set_pruning(True, 2)
    out = tmp_path / "clip"
    out.mkdir()
    _sync(dialog, monkeypatch)
    _choose_folder(monkeypatch, out)
    dialog._extract()
    lines = (out / "annotations.ver").read_text(encoding="utf-8").splitlines()
    assert [line.split("\t")[0] for line in lines] == ["1.000000e+00", "2.000000e+00"]
    assert written == {0: ["a"], 1: ["c"]}
    dialog.close()


def test_pruned_plugin_table_keeps_only_exported_frames(window, tmp_path):
    table = tmp_path / "data.csv"
    table.write_text("frame;value\n0;a\n1;b\n2;c\n3;d\n4;e\n", encoding="utf-8")
    dialog = ClipExtractDialog(window, 1, 4)
    dest = tmp_path / "clip.mp4"
    dialog._slice_one_plugin_file(str(table), str(dest), 1, 4, False, "pid", "var", 2)
    out = tmp_path / "clip_pid_var.csv"
    assert out.read_text(encoding="utf-8").splitlines() == ["frame;value", "0;b", "1;d"]
    dialog.close()
