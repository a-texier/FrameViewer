#### Aurelien Texier
#### Date : 2026-11-11
#### Obj  : tests de la zone exportee (image, ROI fixe, ROI suivie)
"""Zone exportee commune : image entiere / ROI fixe / ROI suivie, boites dans
le repere de la zone, heatmap par plage, copie impossible sur une ROI."""

from __future__ import annotations

import cv2
import numpy as np
import pytest
from PySide6 import QtWidgets

from frameviewer.core.annotation_loader import load_annotations
from frameviewer.core.sources import ImageSequenceSource
from frameviewer.ui.export_dialogs import (
    ClipExtractDialog,
    RoiConvertDialog,
    SplitExtractDialog,
    _shift_graph,
)
from frameviewer.ui.export_jobs import run_sync
from frameviewer.ui.export_zone import ZoneGeometry, default_zone

# frame (1-based) vis x1 y1 x2 y2 track cls, image 16x12
VER_BOXES = (
    "1 1 2 2 8 8 1 car\n"
    "2 1 3 3 9 9 1 car\n"
    "2 1 1 1 4 4 2 person\n"
    "3 1 4 4 10 10 1 car\n"
    "4 1 2 2 6 6 2 person\n"
)


def _sequence(folder, count=4, size=(12, 16)):
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for index in range(count):
        path = folder / f"f_{index:02d}.png"
        cv2.imwrite(str(path), np.full(size, index * 40, np.uint8))
        paths.append(str(path))
    return ImageSequenceSource(paths, label=folder.name, directory=str(folder))


@pytest.fixture
def window(qapp, tmp_path):
    from frameviewer.ui.main_window import MainWindow

    win = MainWindow()
    win.set_source(_sequence(tmp_path / "seq"))
    ver = tmp_path / "boxes.ver"
    ver.write_text(VER_BOXES, encoding="utf-8")
    win._apply_loaded_annotations(str(ver), load_annotations(ver, 16, 12), False, 1)
    win._annot_path = str(ver)
    yield win
    win.close()


def _run(dialog, monkeypatch, folder):
    monkeypatch.setattr(dialog, "_launch", lambda job: run_sync(job))
    monkeypatch.setattr(
        QtWidgets.QFileDialog, "getExistingDirectory", lambda *_a, **_k: str(folder)
    )


def _ver_boxes(path):
    rows = [line.split("\t") for line in path.read_text(encoding="utf-8").splitlines()]
    return [(int(float(r[0])), *(round(float(v), 4) for v in r[2:6])) for r in rows]


class _Snap:
    """Snapshot minimal : dimensions natives, rotation, une boite suivie."""

    def __init__(self, rotation=0, boxes=None):
        self.rotation = rotation
        self._boxes = boxes or {}

    def native_dims(self):
        return (16, 12)

    def native_rect(self, rect):
        return rect

    def track_box(self, _track_id, idx):
        return self._boxes.get(idx)


# ---------------------------------------------------------------- geometrie


def test_fixed_zone_is_padded_clamped_and_skipped_when_outside():
    geom = ZoneGeometry(_Snap(), "fixed", rect=(-2, 1, 6, 4), pad=1)
    assert geom.region(0) == (0, 0, 5, 6)
    image = np.zeros((12, 16), np.uint8)
    assert geom.cut(image, 0).shape == (6, 5)
    assert ZoneGeometry(_Snap(), "fixed", rect=(40, 40, 4, 4)).region(0) is None
    assert ZoneGeometry(_Snap(), "fixed", rect=(2, 2, 0, 3)).cut(image, 0) is None
    full = ZoneGeometry(_Snap())
    assert full.region(3) == (0, 0, 16, 12) and full.cut(image, 3) is image


def test_boxes_are_shifted_clipped_or_dropped_in_the_zone():
    geom = ZoneGeometry(_Snap(), "fixed", rect=(3, 2, 6, 4))
    region = geom.region(0)
    assert geom.box_in_zone(4, 3, 6, 5, region) == (1, 1, 3, 3)
    assert geom.box_in_zone(1, 1, 4, 4, region) == (0, 0, 1, 2)
    assert geom.box_in_zone(10, 7, 12, 9, region) is None
    # image entiere : boite inchangee, meme hors cadre
    assert ZoneGeometry(_Snap()).box_in_zone(8, 2, -1, 20, (0, 0, 16, 12)) == (-1, 2, 8, 20)


def test_boxes_follow_the_view_rotation():
    geom = ZoneGeometry(_Snap(rotation=90))
    assert geom.frame_size == (12, 16)
    assert geom.box_in_zone(2, 2, 8, 8, geom.region(0)) == (3, 2, 9, 8)


def test_tracked_zone_follows_the_box_and_skips_missing_frames():
    snap = _Snap(boxes={1: (5, 5, 2, 2)})
    geom = ZoneGeometry(snap, "tracked", track_id=7, pad=2)
    assert geom.varies and geom.region(0) is None
    assert geom.region(1) == (3, 3, 6, 6)


def test_sidecar_shapes_are_moved_to_the_zone_origin():
    graph = {"type": "ligne", "points": [(5, 6), (9, 8)], "text": {"label": "a", "x": 2}}
    moved = _shift_graph(graph, 3, 4)
    assert moved["points"] == [(2, 2), (6, 4)] and moved["text"] == graph["text"]
    assert graph["points"] == [(5, 6), (9, 8)]


# ---------------------------------------------------------------- dialogues


def test_green_button_only_presets_the_zone(window):
    window._roi = (3, 2, 6, 4)
    window._roi_track_id = None
    assert default_zone(window) == "full"
    dialog = ClipExtractDialog(window, 0, 3)
    assert dialog._zone.mode() == "full" and dialog._panel.offers("copy")
    dialog.close()

    window._export_use_roi = True
    assert default_zone(window) == "roi"
    dialog = ClipExtractDialog(window, 0, 3)
    assert dialog._zone.mode() == "fixed" and not dialog._panel.offers("copy")
    dialog._panel.set_format("copy")
    assert dialog._panel.fmt() != "copy"
    dialog._zone.set_mode("full")
    assert dialog._panel.offers("copy") and dialog._geom.mode == "full"
    dialog.close()


def test_roi_tab_convert_is_the_convert_dialog_preset_on_the_roi(window):
    window._roi = (3, 2, 6, 4)
    window._roi_track_id = 1
    dialog = RoiConvertDialog(window)
    assert isinstance(dialog, ClipExtractDialog)
    assert dialog._zone.mode() == "tracked" and dialog._zone.offers("fixed")
    assert (dialog._start, dialog._end) == (0, 3)
    dialog.close()


def test_in_out_export_follows_the_track_with_margin_and_boxes(window, tmp_path, monkeypatch):
    window._roi = (2, 2, 6, 6)
    window._roi_track_id = 1
    window._export_use_roi = True
    dialog = ClipExtractDialog(window, 0, 2)
    dialog._panel.set_format("png")
    dialog._zone.set_padding(1)
    dialog._zone.set_heatmap(True)
    out = tmp_path / "clip"
    out.mkdir()
    _run(dialog, monkeypatch, out)
    dialog._extract()

    shapes = [cv2.imread(str(p)).shape[:2] for p in sorted(out.glob("frame_*.png"))]
    assert shapes == [(8, 8)] * 3
    assert (out / "heatmap.png").is_file()
    # boites dans le repere de chaque crop ; person sort a moitie, rognee
    assert _ver_boxes(out / "annotations.ver") == [
        (1, 1, 1, 7, 7),
        (2, 1, 1, 7, 7),
        (2, 0, 0, 2, 2),
        (3, 1, 1, 7, 7),
    ]
    dialog.close()


def test_fixed_roi_drops_boxes_entirely_outside(window, tmp_path, monkeypatch):
    window._roi = (5, 5, 6, 6)
    window._roi_track_id = None
    window._export_use_roi = True
    dialog = ClipExtractDialog(window, 1, 1)
    dialog._panel.set_format("png")
    dialog._snap.annot_path = "boxes.txt"
    out = tmp_path / "yolo"
    out.mkdir()
    _run(dialog, monkeypatch, out)
    dialog._extract()
    (line,) = (out / "annotations.txt").read_text(encoding="utf-8").splitlines()
    # car (3,3)-(9,9) -> (0,0)-(4,4) dans un crop 6x6 ; person (1,1)-(4,4) retiree
    assert line.split()[2:] == ["0.333333", "0.333333", "0.666667", "0.666667"]
    dialog.close()


def test_tracked_boxes_follow_the_resize_of_single_size_outputs(window, tmp_path):
    window._roi = (2, 2, 6, 6)
    window._roi_track_id = 1
    dialog = RoiConvertDialog(window)
    dialog._zone.set_padding(3)
    dialog._freeze_zone()
    # crops 11x11, 12x12, 12x11 (bord bas) : un MP4 les ramene tous a 11x11
    assert [dialog._geom.region(i)[2:] for i in range(3)] == [(11, 11), (12, 12), (12, 11)]
    dest = tmp_path / "roi.mp4"
    dialog._export_annot_ranges(str(dest), [(0, 2)], is_folder=False)
    boxes = _ver_boxes(tmp_path / "roi.ver")
    assert boxes[0] == (1, 2, 2, 8, 8)
    assert boxes[1] == (2, 2.75, 2.75, 8.25, 8.25)
    dialog.close()


def test_segments_follow_the_track_with_one_heatmap_each(window, tmp_path, monkeypatch):
    window._roi = (1, 1, 3, 3)
    window._roi_track_id = 2
    window._export_use_roi = True
    dialog = SplitExtractDialog(window, [(0, 1), (2, 3)])
    assert dialog._zone.mode() == "tracked"
    dialog._panel.set_format("png")
    dialog._zone.set_heatmap(True)
    dialog._name_edit.setText("part")
    out = tmp_path / "parts"
    out.mkdir()
    _run(dialog, monkeypatch, out)
    dialog._extract_all()
    # seule la 2e frame de chaque morceau a le track : elle garde son rang
    # (frame_00001, ligne 2 du .ver). Frame 1 : person suivie, car rognee au coin
    expected = {
        "part_0_1": ((3, 3), [(2, 2, 2, 3, 3), (2, 0, 0, 3, 3)]),
        "part_2_3": ((4, 4), [(2, 0, 0, 4, 4)]),
    }
    for name, (size, boxes) in expected.items():
        (frame,) = (out / name).glob("frame_*.png")
        assert cv2.imread(str(frame)).shape[:2] == size
        assert (out / name / "heatmap.png").is_file()
        assert _ver_boxes(out / name / "annotations.ver") == boxes

    dialog._concat_chk.setChecked(True)
    dialog._extract_all()
    concat = out / "part_concat"
    assert len(list(concat.glob("frame_*.png"))) == 2 and (concat / "heatmap.png").is_file()
    dialog.close()


def test_heatmap_axis_shows_the_range_frames(window, tmp_path, monkeypatch):
    window._roi = (2, 2, 4, 4)
    window._roi_track_id = None
    dialog = RoiConvertDialog(window)
    seen = []
    monkeypatch.setattr(dialog, "_write_heatmap", lambda _p, rows, frames: seen.append(frames))
    run_sync(dialog._job_heatmap(str(tmp_path / "h.png"), range(1, 4)))
    assert seen == [[1, 2, 3]]
    dialog.close()
