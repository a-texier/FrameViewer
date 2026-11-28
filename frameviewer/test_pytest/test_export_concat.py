#### Aurelien Texier
#### Date : 2026-11-10
#### Obj  : tests de l'export par morceaux et de la concatenation
"""Export par morceaux : cadence propre a chaque morceau et concatenation
(un seul dossier, ou un seul MP4 a horodatage variable)."""

from __future__ import annotations

import shutil
import subprocess

import cv2
import numpy as np
import pytest
from PySide6 import QtWidgets

from frameviewer.core.annotation_loader import load_annotations
from frameviewer.core.export_formats import (
    VFR_TIMEBASE,
    ExportSpec,
    VariableRateMp4Writer,
    find_ffmpeg,
    frame_time,
    segment_timeline,
    setpts_expression,
)
from frameviewer.core.sources import ImageSequenceSource
from frameviewer.ui import export_dialogs
from frameviewer.ui.export_dialogs import SplitExtractDialog
from frameviewer.ui.export_jobs import run_sync

FFPROBE = shutil.which("ffprobe")
needs_ffmpeg = pytest.mark.skipif(
    find_ffmpeg() is None or FFPROBE is None, reason="ffmpeg / ffprobe not installed"
)
SEGMENTS = [(5, 15.0), (4, 25.0), (3, 7.5)]


def _timestamps(path):
    out = subprocess.run(
        [FFPROBE, "-v", "error", "-select_streams", "v", "-show_entries", "frame=pts_time"]
        + ["-of", "csv=p=0", str(path)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [float(v.strip(",")) for v in out.split() if v.strip(",")]


def _read_back(path):
    cap = cv2.VideoCapture(str(path))
    fps = cap.get(cv2.CAP_PROP_FPS)
    levels, shape = [], None
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        levels.append(int(frame[0, 0, 0]))
        shape = frame.shape[:2]
    cap.release()
    return levels, shape, fps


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
    win.set_source(_sequence(tmp_path / "seq", 12))
    yield win
    win.close()


def _run(dialog, monkeypatch, folder):
    monkeypatch.setattr(dialog, "_launch", lambda job: run_sync(job))
    monkeypatch.setattr(
        QtWidgets.QFileDialog, "getExistingDirectory", lambda *_a, **_k: str(folder)
    )
    folder.mkdir(exist_ok=True)
    dialog._extract_all()


def _levels(folder):
    return [
        int(cv2.imread(str(p), cv2.IMREAD_UNCHANGED).flat[0]) for p in sorted(folder.glob("*.png"))
    ]


# --- horodatage ----------------------------------------------------------------------


def test_timeline_puts_segments_end_to_end():
    timeline = segment_timeline([(5, 15.0), (0, 30.0), (4, 25.0)])
    assert timeline == [(0, 0.0, 15.0), (5, pytest.approx(1 / 3), 25.0)]
    assert frame_time(timeline, 4) == pytest.approx(4 / 15)
    assert frame_time(timeline, 5) == pytest.approx(1 / 3)
    assert frame_time(timeline, 8) == pytest.approx(1 / 3 + 3 / 25)
    with pytest.raises(ValueError):
        segment_timeline([(3, 0.0)])


def test_setpts_expression_switches_rate_at_each_segment():
    expr = setpts_expression(segment_timeline(SEGMENTS))
    assert expr.startswith("round((if(lt(N,5),")
    assert "if(lt(N,9)," in expr and expr.endswith(")/TB)")


@needs_ffmpeg
@pytest.mark.parametrize("encoder", ["mp4v", "h264", "h265"])
def test_variable_rate_mp4_keeps_every_frame_with_its_segment_duration(tmp_path, encoder):
    out = tmp_path / "vfr.mp4"
    spec = ExportSpec(fmt="mp4", encoder=encoder, speed="veryfast", crf=0)
    writer = VariableRateMp4Writer(str(out), spec, SEGMENTS)
    for index in range(12):
        writer.write(index, np.full((24, 32, 3), index * 20, np.uint8))
    writer.close()
    levels, shape, _fps = _read_back(out)
    assert len(levels) == 12 and writer.filled == 0
    assert shape == (24, 32)
    assert levels == sorted(levels)  # ordre conserve
    timeline = segment_timeline(SEGMENTS)
    expected = [frame_time(timeline, i) for i in range(12)]
    assert _timestamps(out) == pytest.approx(expected, abs=1.0 / VFR_TIMEBASE)


@needs_ffmpeg
def test_variable_rate_mp4_keeps_odd_sizes_and_fills_unreadable_frames(tmp_path):
    out = tmp_path / "gap.mp4"
    writer = VariableRateMp4Writer(str(out), ExportSpec(fmt="mp4", encoder="h264"), SEGMENTS)
    for index in range(12):
        if index in (3, 11):
            continue  # frames source illisibles : leur place dans le temps reste
        writer.write(index, np.full((23, 33, 3), index * 20, np.uint8))
    writer.close()
    assert writer.filled == 2 and writer.count == 12
    levels, shape, _fps = _read_back(out)
    assert len(levels) == 12 and shape == (23, 33)
    assert len(_timestamps(out)) == 12


# --- morceaux separes ----------------------------------------------------------------


def test_each_segment_mp4_gets_its_own_rate(window, tmp_path, monkeypatch):
    dialog = SplitExtractDialog(window, [(0, 4), (5, 11)])
    dialog._panel.set_format("mp4")
    dialog._sidecar_chk.setChecked(False)
    dialog._name_edit.setText("part")
    dialog.set_segment_rates([15.0, 25.0])
    assert not dialog._table.isColumnHidden(dialog._COL_FPS)
    _run(dialog, monkeypatch, tmp_path / "out")
    first = _read_back(tmp_path / "out" / "part_0_4.mp4")
    second = _read_back(tmp_path / "out" / "part_5_11.mp4")
    assert (len(first[0]), first[1], first[2]) == (5, (12, 16), pytest.approx(15.0))
    assert (len(second[0]), second[1], second[2]) == (7, (12, 16), pytest.approx(25.0))
    dialog.close()


def test_rate_column_only_shows_for_reencoded_mp4(window):
    dialog = SplitExtractDialog(window, [(0, 4), (5, 11)])
    dialog._panel.set_format("png")
    assert dialog._table.isColumnHidden(dialog._COL_FPS)
    dialog._panel.set_format("mp4")
    assert not dialog._table.isColumnHidden(dialog._COL_FPS)
    assert not dialog._panel._form.isRowVisible(dialog._panel._fps_box)
    dialog._prune.set_pruning(True, 3)
    assert dialog._table.item(1, dialog._COL_FRAMES).text() == "3 / 7"
    dialog.close()


# --- concatenation --------------------------------------------------------------------


def test_concat_images_number_frames_continuously(window, tmp_path, monkeypatch):
    dialog = SplitExtractDialog(window, [(6, 8), (1, 3)])  # ordre de la liste garde
    dialog._panel.set_format("png")
    dialog._sidecar_chk.setChecked(False)
    dialog._concat_chk.setChecked(True)
    dialog._name_edit.setText("all")
    _run(dialog, monkeypatch, tmp_path / "out")
    folder = tmp_path / "out" / "all_concat"
    names = sorted(p.name for p in folder.glob("*.png"))
    assert names == [f"frame_{i:05d}.png" for i in range(6)]
    assert _levels(folder) == [60, 70, 80, 10, 20, 30]
    dialog.close()


def test_concat_prunes_each_segment_from_its_in(window, tmp_path, monkeypatch):
    dialog = SplitExtractDialog(window, [(0, 4), (7, 11)])
    dialog._panel.set_format("copy")
    dialog._sidecar_chk.setChecked(False)
    dialog._concat_chk.setChecked(True)
    dialog._prune.set_pruning(True, 2)
    dialog._name_edit.setText("all")
    assert dialog._prune.output_count() == 6
    _run(dialog, monkeypatch, tmp_path / "out")
    assert _levels(tmp_path / "out" / "all_concat") == [0, 20, 40, 70, 90, 110]
    dialog.close()


def test_concat_mp4_with_one_rate_needs_no_ffmpeg(window, tmp_path, monkeypatch):
    monkeypatch.setattr(export_dialogs, "find_ffmpeg", lambda: None)
    dialog = SplitExtractDialog(window, [(0, 2), (5, 8)])
    dialog._panel.set_format("mp4")
    dialog._sidecar_chk.setChecked(False)
    dialog._concat_chk.setChecked(True)
    dialog._name_edit.setText("all")
    dialog.set_segment_rates([12.0, 12.0])
    _run(dialog, monkeypatch, tmp_path / "out")
    levels, shape, fps = _read_back(tmp_path / "out" / "all_concat.mp4")
    assert len(levels) == 7 and shape == (12, 16) and fps == pytest.approx(12.0)
    dialog.close()


def test_concat_mp4_with_different_rates_is_refused_without_ffmpeg(window, tmp_path, monkeypatch):
    monkeypatch.setattr(export_dialogs, "find_ffmpeg", lambda: None)
    dialog = SplitExtractDialog(window, [(0, 2), (5, 8)])
    dialog._panel.set_format("mp4")
    dialog._concat_chk.setChecked(True)
    dialog.set_segment_rates([12.0, 30.0])
    assert "demande ffmpeg" in dialog._concat_note.text()
    _run(dialog, monkeypatch, tmp_path / "out")
    assert "demande ffmpeg" in dialog._status.text()
    assert list((tmp_path / "out").iterdir()) == []
    dialog.close()


@needs_ffmpeg
def test_concat_mp4_plays_each_segment_at_its_rate(window, tmp_path, monkeypatch):
    dialog = SplitExtractDialog(window, [(0, 4), (5, 8), (9, 11)])
    dialog._panel.set_format("mp4")
    dialog._sidecar_chk.setChecked(False)
    dialog._concat_chk.setChecked(True)
    dialog._name_edit.setText("all")
    dialog.set_segment_rates([rate for _count, rate in SEGMENTS])
    assert "horodatage variable" in dialog._concat_note.text()
    _run(dialog, monkeypatch, tmp_path / "out")
    out = tmp_path / "out" / "all_concat.mp4"
    levels, shape, _fps = _read_back(out)
    assert len(levels) == 12 and shape == (12, 16)
    timeline = segment_timeline(SEGMENTS)
    expected = [frame_time(timeline, i) for i in range(12)]
    assert _timestamps(out) == pytest.approx(expected, abs=1.0 / VFR_TIMEBASE)
    assert "Cadence variable : 15 / 25 / 7.5 fps." in dialog._status.text()
    dialog.close()


def test_concat_reindexes_boxes_across_segments(window, tmp_path, monkeypatch):
    ver = tmp_path / "boxes.ver"
    # frames 1-based 2 et 9 -> source 1 et 8
    ver.write_text("2 1 2 2 8 8 1 car\n9 1 3 3 9 9 1 car\n", encoding="utf-8")
    window._apply_loaded_annotations(str(ver), load_annotations(ver, 16, 12), False, 1)
    window._annot_path = str(ver)
    dialog = SplitExtractDialog(window, [(0, 2), (7, 9)])
    dialog._panel.set_format("png")
    dialog._sidecar_chk.setChecked(True)
    dialog._concat_chk.setChecked(True)
    dialog._name_edit.setText("all")
    _run(dialog, monkeypatch, tmp_path / "out")
    lines = (tmp_path / "out" / "all_concat" / "annotations.ver").read_text().splitlines()
    # source 1 -> sortie 1 (2e frame), source 8 -> sortie 3 + 1 = 4 (1-based : 5)
    assert [line.split("\t")[0] for line in lines] == ["2.000000e+00", "5.000000e+00"]
    dialog.close()


def test_concat_reindexes_plugin_tables_across_segments(window, tmp_path):
    table = tmp_path / "data.csv"
    table.write_text("frame;value\n0;a\n1;b\n2;c\n7;h\n8;i\n", encoding="utf-8")
    dialog = SplitExtractDialog(window, [(1, 2), (7, 8)])
    helper = dialog._helper_dialog(1, 2)
    dest = tmp_path / "all_concat.mp4"
    helper._slice_one_plugin_file(
        str(table), str(dest), 1, 2, False, "pid", "var", 1, [(1, 2), (7, 8)]
    )
    out = (tmp_path / "all_concat_pid_var.csv").read_text().splitlines()
    assert out == ["frame;value", "0;b", "1;c", "2;h", "3;i"]
    helper.close()
    dialog.close()
