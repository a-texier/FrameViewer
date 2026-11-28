#### Aurelien Texier
#### Date : 2026-11-24
#### Obj  : tests du plugin de reference demo_ultra_complet
"""demo_ultra_complet : donnees fictives multi-formats, rendu, et les trois
docks pilotes dans la vraie fenetre."""

from __future__ import annotations

import importlib.util
import shutil
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest
from PySide6 import QtCore, QtWidgets

from frameviewer.core.sources import ImageSequenceSource

FOLDER = Path(__file__).resolve().parents[2] / "plugins" / "plugins_demo_ultra_complet"
PID = "demo_ultra_complet"


class _Api:
    """Le strict necessaire de PluginAPI, sans fenetre."""

    def __init__(self, folder, states=None):
        self._folder = str(folder)
        self.states = states or {}
        self.logs = []
        self.repaints = 0
        self.saved = {}
        self.frames = []

    def plugin_dir(self):
        return self._folder

    def frame_count(self):
        return 300

    def current_frame_index(self):
        return 0

    def image_size(self):
        return (400, 300)

    def element_enabled(self, key, default=True):
        parts = key.split(":")
        return all(self.states.get(":".join(parts[: i + 1]), default) for i in range(len(parts)))

    def log(self, msg, level="info"):
        self.logs.append((level, str(msg)))

    def setting(self, key, default=None):
        return self.saved.get(key, default)

    def set_setting(self, key, value):
        self.saved[key] = value

    def request_repaint(self):
        self.repaints += 1

    def refresh_elements(self):
        pass

    def go_to_frame(self, idx):
        self.frames.append(idx)

    def status(self, msg, timeout=3000):
        pass


@pytest.fixture
def plugin(tmp_path):
    """Instance chargee depuis une copie du dossier : la generation des
    donnees fictives ecrit dans tmp_path, pas dans le depot."""
    folder = tmp_path / "plugins_demo_ultra_complet"
    shutil.copytree(FOLDER, folder, ignore=shutil.ignore_patterns("data", "__pycache__"))
    sys.path.insert(0, str(folder))
    sys.modules.pop("donnees", None)
    try:
        spec = importlib.util.spec_from_file_location("_test_ultra", folder / "plugin.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(folder))
    inst = module.PLUGIN()
    api = _Api(folder)
    inst.on_load(api)
    return inst, api, folder


def test_fictive_data_is_generated_in_five_formats_and_read_back(plugin):
    inst, api, folder = plugin
    data = folder / "data"
    names = sorted(p.name for p in data.iterdir())
    assert names == [
        "cibles.tsv",
        "evenements.txt",
        "missions.csv",
        "trajectoire.npy",
        "zones.json",
    ]
    assert any("donnees fictives generees" in m for _l, m in api.logs)
    d = inst._data
    assert [m.mission_id for m in d.missions] == ["M1", "M2", "M3", "M4"]
    assert d.trajectoire.shape == (300, 3) and d.evenements and d.zones and not d.erreurs
    assert inst._classes == ["vehicule", "personne", "bateau", "drone"]


def test_elements_have_dynamic_class_children_with_two_color_swatches(plugin):
    from frameviewer.plugins.api import normalize_elements

    inst, api, _folder = plugin
    items = {
        k: (parent, color)
        for k, _l, parent, color in normalize_elements(inst.overlay_elements(api))
    }
    assert items["mission:zone"][0] == "mission"
    assert items["cibles:bateau"] == ("cibles", ((255, 160, 60), (120, 120, 120)))
    assert items["hud"][1] == ((0, 200, 0), (0, 0, 220))


def test_render_draws_only_enabled_layers_and_honours_the_master_switch(plugin):
    inst, api, _folder = plugin
    frame = 10  # dans M1
    full = inst.render_overlay(api, frame, (400, 300))
    assert full.shape == (300, 400, 4) and full[..., 3].any()
    api.states = {"mission": False, "cibles": False, "trajet": False, "hud": False}
    assert not inst.render_overlay(api, frame, (400, 300))[..., 3].any()
    api.states = {}
    inst.p["rendu_actif"] = False
    assert inst.render_overlay(api, frame, (400, 300)) is None
    assert inst.render_patch(api, frame, (400, 300)) is None


def test_score_threshold_and_class_boxes_filter_the_targets(plugin):
    inst, api, _folder = plugin
    ctx = {"api": api, "frame": 10, "d": inst._data, "mission": inst._mission()}
    every = inst._cibles_visibles(ctx)
    assert every and all(c["mission_id"] == "M1" for c in every)
    inst.p["score_min"] = 101
    assert inst._cibles_visibles(ctx) == []
    inst.p["score_min"] = 0
    gone = every[0]["classe"]
    api.states = {f"cibles:{gone}": False}
    assert all(c["classe"] != gone for c in inst._cibles_visibles(ctx))


def test_drop_routes_each_format_and_maps_unknown_csv_columns(plugin, tmp_path):
    inst, api, _folder = plugin
    odd = tmp_path / "radar.csv"
    odd.write_text("img,px,py,kind\n3,0.5,0.5,drone\n", encoding="utf-8")
    asked = []

    def map_csv_columns(path, roles, optional_roles=None, remember_key=None, title=None):
        asked.append(roles)
        return {"frame": "img", "x": "px", "y": "py", "classe": "kind"}

    api.map_csv_columns = map_csv_columns
    assert inst.accepts_drop(api, str(odd)) and not inst.accepts_drop(api, "photo.png")
    inst.on_drop(api, str(odd))
    assert asked == [["frame", "x", "y"]]
    assert any("source est 'fictif'" in m for _l, m in api.logs)  # dit pourquoi rien ne change
    inst._changer_source(api, "fichiers")
    assert inst._data.cibles[3][0]["classe"] == "drone"
    assert any("aucune donnee pour missions" in m for _l, m in api.logs)
    assert api.saved["source"] == "fichiers"


def test_keys_change_mission_and_follow_its_first_frame(plugin):
    inst, api, _folder = plugin
    assert inst.on_view_key(api, 0, 0, "n") is True
    assert inst.p["mission_id"] == "M2" and api.frames == [inst._mission().debut]
    assert inst.on_view_key(api, 0, 0, "z") is False
    inst.p["boucler"] = True
    inst.on_frame_changed(api, inst._mission().fin + 1)
    assert api.frames[-1] == inst._mission().debut


def test_report_lists_every_frame_of_the_mission(plugin):
    inst, api, _folder = plugin
    path = Path(inst._exporter_rapport(api))
    lines = path.read_text(encoding="utf-8").splitlines()
    m = inst._mission()
    assert lines[0].startswith("frame,n_cibles,score_moyen,vehicule")
    assert len(lines) == m.fin - m.debut + 2


# ---------------------------------------------------------------- vraie fenetre


def _sequence(folder, count):
    folder.mkdir(parents=True)
    paths = []
    for i in range(count):
        path = folder / f"f_{i:03d}.png"
        cv2.imwrite(str(path), np.full((30, 40, 3), i % 255, np.uint8))
        paths.append(str(path))
    return paths


def test_three_docks_follow_the_plugin_lifecycle_in_the_window(qapp, tmp_path):
    from frameviewer.ui.main_window import MainWindow

    window = MainWindow()
    window.show()
    window.set_source(ImageSequenceSource(_sequence(tmp_path / "seq", 600), label="seq"))
    loader = window._plugin_loader
    lp = loader.find(PID)
    assert lp is not None, "plugin non decouvert"
    window._set_plugin_active(PID, True)
    qapp.processEvents()
    assert lp.enabled, lp.error

    window._open_plugin_dock(PID)
    docks = window._plugin_dock_list(PID)
    areas = sorted(int(window.dockWidgetArea(d).value) for d in docks)
    assert areas == sorted(
        int(a.value)
        for a in (
            QtCore.Qt.LeftDockWidgetArea,
            QtCore.Qt.TopDockWidgetArea,
            QtCore.Qt.BottomDockWidgetArea,
        )
    )
    window._toggle_plugin_dock(PID)
    assert not any(d.isVisible() for d in docks)
    window._toggle_plugin_dock(PID)
    assert all(d.isVisible() for d in docks)

    # choisir M3 dans le combo saute a sa premiere frame (option Suivre)
    left = next(d for d in docks if window.dockWidgetArea(d) == QtCore.Qt.LeftDockWidgetArea)
    combo = next(c for c in left.findChildren(QtWidgets.QComboBox) if c.count() == 4)
    combo.activated.emit(2)
    m3 = lp.instance._mission()
    assert m3.mission_id == "M3" and window.cur == m3.debut
    info = lp.instance._ui["info"]
    assert f"Frame {m3.debut}" in info.text()
    window.show_index(m3.debut + 5)  # on_frame_changed met le dock a jour
    assert f"Frame {m3.debut + 5}" in info.text()

    # Reload : les trois docks sont fermes puis reconstruits, la mission choisie
    # est relue depuis les reglages sauvegardes.
    first = lp.instance
    window._reload_plugin(PID)
    qapp.processEvents()
    new_docks = window._plugin_dock_list(PID)
    assert lp.instance is not first and len(new_docks) == 3
    assert not set(new_docks) & set(docks)
    assert lp.instance.p["mission_id"] == "M3"

    window._set_plugin_active(PID, False)
    qapp.processEvents()
    assert window._plugin_dock_list(PID) == []
    texts = [r["text"] for r in loader.log_records() if r.get("pid") == PID]
    assert any("3 panneaux (docks) construits" in t for t in texts)
    assert any("3 panneaux fermes avec l'ancienne instance" in t for t in texts)
    window.close()
