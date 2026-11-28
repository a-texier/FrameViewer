#### Aurelien Texier
#### Date : 2026-10-19
#### Obj  : tests du chargeur de plugins et de l'API
from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from pathlib import Path

import numpy as np
import pytest
from PySide6 import QtCore, QtWidgets

from frameviewer.core import annotations
from frameviewer.plugins import loader as loader_mod
from frameviewer.plugins.api import PluginAPI, _env_version_hint
from frameviewer.plugins.loader import PluginLoader
from frameviewer.ui.csv_mapper_dialog import CsvColumnMapperDialog
from frameviewer.workers.prefetch_thread import _PrefetchThread

FULL_PLUGIN = """
import numpy as np
from frameviewer.plugins.api import FrameViewerPlugin

class Plugin(FrameViewerPlugin):
    name = "Full"
    corner = "bl"

    def __init__(self):
        self.boxes = None
        self.hovers = []
        self.clicks = []

    def on_load(self, api):
        print("[full] pret")

    def on_unload(self, api):
        print("dechargement")

    def overlay_elements(self, api):
        return [("boxes", "Boites"), ("labels", "Labels"), 5, (), ("boxes", "dup")]

    def get_overlays(self, api, frame_idx):
        return [{"type": "points", "points": [(frame_idx, 0)]}]

    def get_multiview_overlays(self, api, views):
        return [{"type": "texte_ecran", "view": 0, "label": str(api.input("boxes"))}]

    def render_patch(self, api, frame_idx, size):
        return np.zeros((2, 2, 3), np.uint8)

    def render_overlay(self, api, frame_idx, size):
        w, h = size
        img = np.zeros((h, w, 4), np.uint8)
        img[..., 2] = 200
        img[..., 3] = 128
        return img

    def render_panel(self, api, frame_idx, size):
        return np.zeros((size[1], size[0], 3), np.uint8)

    def on_view_hover(self, api, frame_idx, x, y):
        self.hovers.append((frame_idx, x, y))

    def on_view_click(self, api, frame_idx, x, y):
        self.clicks.append((frame_idx, x, y))

    def on_view_key(self, api, frame_idx, key, text):
        return text == "k"

    def accepts_drop(self, api, path):
        return path.endswith(".dat")

    def on_drop(self, api, path):
        self.dropped = path

PLUGIN = Plugin
"""

SECOND_PLUGIN = """
from frameviewer.plugins.api import FrameViewerPlugin

class Plugin(FrameViewerPlugin):
    name = "Second"

    def accepts_drop(self, api, path):
        return True

    def get_overlays(self, api, frame_idx):
        raise RuntimeError("hook casse")

PLUGIN = Plugin
"""


class _Status:
    def __init__(self):
        self.messages = []

    def showMessage(self, text, timeout):
        self.messages.append((text, timeout))


class _Spin:
    def __init__(self, value):
        self._value = value

    def value(self):
        return self._value


class _Source:
    count = 3
    name = "fake"

    def get(self, index):
        if index >= self.count:
            raise IndexError(index)
        return np.full((4, 6, 3), index, np.uint8)


class _Window:
    def __init__(self):
        self.source = _Source()
        self.cur = 1
        self._raw = self.source.get(1)
        self._plugin_menu_actions = []
        self._plugin_state = {}
        self._status = _Status()
        self.repaints = 0
        self.contracts = {}
        self.overlays = {3: [{"type": "points"}]}
        self.sidecar_offset = _Spin(2)
        self._plugin_loader = PluginLoader(self)

    def _apply_rotation(self, raw):
        return raw

    def process(self, raw):
        return raw

    def _views_context(self):
        return {"mode": "h2", "count": 2, "views": [{"view_key": "a"}, {"view_key": "b"}]}

    def _visible_contracts(self, plugin_id, view_key=None):
        return self.contracts.get(view_key, [{}])

    def _visible_annots(self, index):
        return [(0, 1, 2, 3, 4)] if index == 1 else []

    def _plugin_elements(self, plugin_id, view_key):
        return {"boxes": view_key == "a"}

    def statusBar(self):
        return self._status

    def _display(self):
        self.repaints += 1


def _write_plugin(root, folder, source, manifest=None):
    package = root / folder
    package.mkdir(parents=True)
    (package / "plugin.py").write_text(textwrap.dedent(source), encoding="utf-8")
    if manifest is not None:
        (package / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return package


@pytest.fixture
def plugin_roots(tmp_path, monkeypatch):
    first = tmp_path / "app_plugins"
    second = tmp_path / "user_plugins"
    first.mkdir()
    second.mkdir()
    monkeypatch.setattr(loader_mod, "plugins_roots", lambda: [str(first), str(second)])
    return first, second


@pytest.fixture
def loaded(plugin_roots):
    first, second = plugin_roots
    _write_plugin(first, "plugins_full", FULL_PLUGIN, {"name": "Full", "inputs": ["boxes"]})
    _write_plugin(first, "plugins_second", SECOND_PLUGIN)
    _write_plugin(second, "plugins_full", SECOND_PLUGIN)
    window = _Window()
    loader = window._plugin_loader
    loader.set_enabled_ids(["full", "second"])
    loader.discover_and_load()
    return window, loader


def test_discovery_skips_duplicates_invalid_folders_and_bad_modules(plugin_roots):
    first, second = plugin_roots
    _write_plugin(first, "plugins_full", FULL_PLUGIN)
    _write_plugin(second, "plugins_full", SECOND_PLUGIN)
    _write_plugin(first, "plugins_empty_class", "x = 1\n")
    _write_plugin(first, "plugins_syntax", "def broken(:\n")
    (first / "plugins_no_module").mkdir()
    (first / "not_a_plugin").mkdir()
    (first / "plugins_file.txt").write_text("", encoding="utf-8")
    loader = PluginLoader(_Window())
    loader.set_enabled_ids(["full"])
    loader.discover_and_load()

    by_id = {plugin.plugin_id: plugin for plugin in loader.plugins}
    assert sorted(by_id) == ["empty_class", "full", "syntax"]
    assert by_id["full"].enabled and by_id["full"].name == "Full"
    assert by_id["full"].folder == str(first / "plugins_full")
    assert "pas d'attribut PLUGIN" in by_id["empty_class"].error
    assert "SyntaxError" in by_id["syntax"].error
    assert not by_id["syntax"].enabled and by_id["syntax"].name == "syntax"
    text = "\n".join(loader.log_lines())
    assert "doublon ignore" in text and "pret" in text
    assert loader.enabled_ids() == ["full"]
    assert [plugin.plugin_id for plugin in loader.enabled_plugins()] == ["full"]


def test_discovery_without_plugins_logs_searched_roots(plugin_roots):
    loader = PluginLoader(_Window())
    loader.discover_and_load()
    assert loader.plugins == []
    assert "Aucun plugin" in loader.log_records()[-1]["text"]


def test_element_keys_are_synced_to_the_manifest(loaded):
    _window, loader = loaded
    full = next(plugin for plugin in loader.plugins if plugin.plugin_id == "full")
    assert full.element_keys == {"boxes": "m", "labels": "m"}
    saved = json.loads((Path(full.folder) / "manifest.json").read_text(encoding="utf-8"))
    assert saved["element_keys"] == {"boxes": "m", "labels": "m"}


def test_aggregated_hooks_isolate_a_failing_plugin(loaded):
    window, loader = loaded
    overlays = loader.collect_overlays(2)
    assert overlays == [{"type": "points", "points": [(2, 0)]}]
    second = next(plugin for plugin in loader.plugins if plugin.plugin_id == "second")
    assert not second.enabled and "hook casse" in second.error

    patches = loader.collect_patches(0, (10, 10))
    assert len(patches) == 1 and patches[0]["corner"] == "bl" and patches[0]["margin"] == 8
    panel = loader.render_plugin_panel("full", 0, (5, 3))
    assert panel.shape == (3, 5, 3)
    assert loader.render_plugin_panel("second", 0, (5, 3)) is None


def test_overlay_image_is_composed_per_visible_contract(loaded):
    window, loader = loaded
    window.contracts[None] = [{"boxes": "a.csv"}, {"boxes": "b.csv"}]
    image = loader.collect_overlay_image(0, (6, 4))
    assert image.shape == (4, 6, 4)
    # Two half-transparent layers stack to a more opaque result.
    assert int(image[0, 0, 3]) > 128
    full = next(plugin for plugin in loader.plugins if plugin.plugin_id == "full")
    assert full.instance.boxes == "b.csv" and full.last_run
    assert loader.collect_overlay_image(0, (0, 4)) is None


def test_multiview_contract_merges_inputs_across_views(loaded):
    window, loader = loaded
    window.contracts["b"] = [{"boxes": "from_b.csv"}]
    shapes = loader.collect_multiview_overlays(window._views_context())
    assert shapes == [{"type": "texte_ecran", "view": 0, "label": "from_b.csv"}]


def test_pointer_key_and_drop_dispatch(loaded):
    window, loader = loaded
    full = next(plugin for plugin in loader.plugins if plugin.plugin_id == "full")
    loader.dispatch_hover(1, 2.0, 3.0)
    loader.dispatch_click(1, 4.0, 5.0)
    assert full.instance.hovers == [(1, 2.0, 3.0)]
    assert full.instance.clicks == [(1, 4.0, 5.0)]
    assert loader.dispatch_key(1, 0, "k") is True
    assert loader.dispatch_key(1, 0, "z") is False

    assert loader.dispatch_drop("sample.dat") is True
    assert full.instance.dropped == "sample.dat"
    assert "Plusieurs plugins acceptent" in loader.log_records()[-1]["text"]
    loader.set_enabled("full", False)
    loader.set_enabled("second", False)
    assert loader.dispatch_drop("sample.dat") is False


def test_reload_plugin_reloads_one_plugin_in_place(loaded, plugin_roots):
    window, loader = loaded
    first, _second = plugin_roots
    full = loader.find("full")
    second = loader.find("second")
    old_instance, other = full.instance, second.instance
    discarded = []
    window._discard_plugin_dock = discarded.append
    source = (first / "plugins_full" / "plugin.py").read_text(encoding="utf-8")
    (first / "plugins_full" / "plugin.py").write_text(
        source.replace('name = "Full"', 'name = "Full v2"'), encoding="utf-8"
    )

    assert loader.reload_plugin("full") is full  # same object: cards stay valid
    assert full.instance is not old_instance and full.name == "Full v2"
    assert full.enabled and second.instance is other  # nothing else reloaded
    assert discarded == ["full"]  # the dock of the old instance is closed
    text = "\n".join(loader.log_lines("full"))
    assert "dechargement" in text and "rechargement de" in text and "charge (actif)" in text


def test_reload_plugin_reports_unknown_and_vanished_plugins(loaded, plugin_roots):
    _window, loader = loaded
    first, _second = plugin_roots
    assert loader.reload_plugin("nope") is None
    assert "plugin inconnu" in loader.log_records()[-1]["text"]
    (first / "plugins_second" / "plugin.py").unlink()
    assert loader.reload_plugin("second") is None
    record = loader.log_records()[-1]
    assert record["level"] == "error" and "introuvable" in record["text"]


def test_reload_all_summarizes_new_and_removed_plugins(loaded, plugin_roots):
    _window, loader = loaded
    first, _second = plugin_roots
    _write_plugin(first, "plugins_third", SECOND_PLUGIN)
    (first / "plugins_empty").mkdir()
    import shutil

    shutil.rmtree(first / "plugins_second")
    loader.reload_all()
    summary = loader.log_records()[-1]["text"]
    assert "nouveaux : third" in summary and "retires : second" in summary
    assert any("pas de plugin.py" in r["text"] for r in loader.log_records())


def test_reload_unloads_then_rediscovers(loaded):
    window, loader = loaded
    window._plugin_menu_actions.append(("x", None))
    loader.reload_all()
    assert window._plugin_menu_actions == []
    assert "dechargement" in "\n".join(loader.log_lines())
    assert {plugin.plugin_id for plugin in loader.plugins} == {"full", "second"}


def test_log_metadata_error_level_formatting_and_bound():
    loader = PluginLoader(_Window())
    loader.log("[demo] Traceback dans le hook")
    loader.log("note", pid="p", lineno=12, src="plugin.py")
    loader.log("ligne seule", lineno=3)
    records = loader.log_records()
    assert records[0]["pid"] == "demo" and records[0]["level"] == "error"
    lines = loader.log_lines()
    assert "[p] [plugin.py:12] - note" in lines[1]
    assert "[L3] - ligne seule" in lines[2]
    for index in range(5005):
        loader.log(str(index))
    assert len(loader.log_records()) == 5000
    loader.clear_log()
    assert loader.log_records() == []


def test_log_with_a_wrong_level_still_opens_the_console(qapp):
    from frameviewer.ui.plugin_console_dialog import _record_html

    loader = PluginLoader(_Window())
    loader.log("points", [1, 2])
    loader.log("niveau inconnu", level="debug")
    first, second = loader.log_records()
    assert first["level"] == "warn" and "niveau invalide : [1, 2]" in first["text"]
    assert second["level"] == "warn" and "'debug'" in second["text"]
    assert "niveau invalide" in _record_html(first)


def test_log_since_keeps_working_once_the_journal_is_full():
    loader = PluginLoader(_Window())
    for index in range(4999):
        loader.log(str(index))
    seen = loader.log_seq()
    for index in range(10):
        loader.log(f"new {index}")
    # The old console compared list lengths: stuck at 5000 forever.
    records, lost = loader.log_since(seen)
    assert [r["text"] for r in records] == [f"new {i}" for i in range(10)] and lost == 0
    assert loader.log_count() == 5000 and loader.log_dropped() == 9

    stale = loader.log_seq()
    for index in range(6000):
        loader.log(str(index))
    records, lost = loader.log_since(stale)
    assert len(records) == 5000 and lost == 1000  # said, not hidden

    loader.clear_log()
    loader.log("after clear")
    records, lost = loader.log_since(stale)
    assert [r["text"] for r in records] == ["after clear"] and lost == 0


def test_capture_only_redirects_the_calling_thread(capsys):
    import threading

    loader = PluginLoader(_Window())
    inside = threading.Event()
    release = threading.Event()

    def plugin_call():
        with loader._capture("[bg]", origin="pre-rendu"):
            inside.set()
            release.wait(5)
            print("from the plugin thread")

    worker = threading.Thread(target=plugin_call)
    worker.start()
    assert inside.wait(5)
    print("from the ui thread")  # must not be captured as plugin "bg"
    release.set()
    worker.join(5)
    texts = [(r["pid"], r["origin"], r["text"]) for r in loader.log_records()]
    assert texts == [("bg", "pre-rendu", "from the plugin thread")]
    assert "from the ui thread" in capsys.readouterr().out


def test_report_uncaught_attributes_plugin_callbacks(loaded):
    _window, loader = loaded
    full = loader.find("full")
    source = "def slot():\n    raise ValueError('bouton casse')\n"
    code = compile(source, full.folder + "/plugin.py", "exec")
    namespace = {}
    exec(code, namespace)
    try:
        namespace["slot"]()
    except ValueError as exc:
        assert loader.report_uncaught(type(exc), exc, exc.__traceback__) == "full"
    record = loader.log_records()[-1]
    assert record["pid"] == "full" and record["level"] == "error"
    assert "bouton casse" in record["text"]
    try:
        raise KeyError("ailleurs")
    except KeyError as exc:
        assert loader.report_uncaught(type(exc), exc, exc.__traceback__) is None


def test_stream_tee_forwards_complete_lines_and_flushes_tail():
    class Broken:
        def write(self, _text):
            raise OSError("closed")

        def flush(self):
            raise OSError("closed")

    sink = []
    tee = loader_mod._StreamTee("[p]", "", sink.append, Broken())
    assert tee.write("a\n\nb") == 4
    tee.flush()
    assert sink == ["[p] a"] and not tee.isatty()
    tee.close()
    assert sink == ["[p] a", "[p] b"]


def test_alpha_stack():
    base = np.zeros((2, 3, 4), np.uint8)
    base[..., 0] = 255
    base[..., 3] = 255
    top = np.zeros((4, 2, 4), np.uint8)
    top[..., 1] = 255
    top[..., 3] = 255
    out = loader_mod._alpha_stack(base, top)
    assert out.shape == base.shape
    assert tuple(out[0, 0]) == (0, 255, 0, 255) and tuple(out[0, 2]) == (255, 0, 0, 255)
    assert loader_mod._alpha_stack(base, np.zeros((0, 0, 4), np.uint8)) is base


def test_environment_report_and_user_directories(tmp_path, monkeypatch):
    report = loader_mod.environment_report(("numpy", "module_absent_xyz"))
    assert "numpy" in report and "NON IMPORTABLE" in report
    monkeypatch.setattr(loader_mod.sys, "_MEIPASS", str(tmp_path), raising=False)
    assert "_MEIPASS" in loader_mod.environment_report(())
    config = loader_mod.user_config_dir()
    assert config.endswith("FrameViewer") and loader_mod.os.path.isdir(config)
    assert loader_mod.user_plugins_dir().startswith(config)


def test_sibling_helpers_are_purged_before_reload(tmp_path, monkeypatch):
    package = tmp_path / "plugins_helpers"
    package.mkdir()
    (package / "helper_mod_xyz.py").write_text("VALUE = 1\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(package))
    import helper_mod_xyz  # noqa: F401

    assert "helper_mod_xyz" in sys.modules
    loader_mod._purge_sibling_modules(str(package))
    assert "helper_mod_xyz" not in sys.modules
    loader_mod._purge_sibling_modules(str(tmp_path / "missing"))


def test_api_frame_access_handles_missing_and_failing_sources():
    window = _Window()
    api = PluginAPI(window, "dir", "demo", view_key="a")
    assert api.raw_frame(99) is None
    assert api.ver_boxes() == [(0, 1, 2, 3, 4)] and api.ver_boxes(2) == []
    assert api.sidecar_graphs() == [{"type": "points"}]
    assert api.element_enabled("boxes") is True
    assert PluginAPI(window, "dir", "demo", view_key="b").element_enabled("boxes") is False
    assert api.plugin_dir() == "dir"

    window.source = None
    window._raw = None
    assert api.frame_count() == 0 and api.raw_frame() is None
    assert api.displayed_frame() is None and api.image_size() == (0, 0)
    assert api.source_name() == ""
    window._visible_annots = None
    window.sidecar_offset = None
    assert api.ver_boxes() == [] and api.sidecar_graphs() == []

    window._views_context = lambda: 1 / 0
    assert api.views() == {"mode": "1", "count": 0, "views": []}
    assert PluginAPI(object(), "dir").views()["count"] == 0


def test_api_ui_helpers_status_log_repaint_and_menu(qapp):
    window = _Window()
    api = PluginAPI(window, "dir", "demo")
    api.status("bonjour", 100)
    assert window._status.messages == [("bonjour", 100)]
    api.log("depuis le plugin", level="warn")
    record = window._plugin_loader.log_records()[-1]
    assert record["pid"] == "demo" and record["level"] == "warn"
    assert record["src"] == "test_plugin_core.py" and record["lineno"]
    api.request_repaint()
    assert window.repaints == 1
    api.add_menu_action("Action", print)
    assert window._plugin_menu_actions == [("Action", print)]
    assert "Python" in api.env_report()


def test_api_add_dock_tabifies_successive_docks(qapp):
    main = QtWidgets.QMainWindow()
    api = PluginAPI(main, "dir", "demo")
    first = api.add_dock(QtWidgets.QLabel("a"), "A", area="left")
    second = api.add_dock(QtWidgets.QLabel("b"), "B", area="left")
    assert first.property("frameviewer_plugin_owned") is True
    assert main._plugin_last_dock is second
    assert second in main.tabifiedDockWidgets(first)
    main.close()


def test_api_add_dock_honours_the_requested_area(qapp):
    """Un dock n'est groupe qu'avec un dock plugin de sa propre zone : "left"
    apres une barre "top" va bien a gauche, et rejoint ensuite l'autre "left"
    meme si un dock d'une autre zone a ete ouvert entre-temps."""
    main = QtWidgets.QMainWindow()
    api = PluginAPI(main, "dir", "demo")
    top = api.add_dock(QtWidgets.QLabel("t"), "T", area="top")
    left = api.add_dock(QtWidgets.QLabel("l"), "L", area="left")
    right = api.add_dock(QtWidgets.QLabel("r"), "R")
    left2 = api.add_dock(QtWidgets.QLabel("l2"), "L2", area="left")
    assert main.dockWidgetArea(top) == QtCore.Qt.TopDockWidgetArea
    assert main.dockWidgetArea(left) == QtCore.Qt.LeftDockWidgetArea
    assert main.dockWidgetArea(right) == QtCore.Qt.RightDockWidgetArea
    assert main.dockWidgetArea(left2) == QtCore.Qt.LeftDockWidgetArea
    assert left not in main.tabifiedDockWidgets(top)
    assert left2 in main.tabifiedDockWidgets(left)
    assert right not in main.tabifiedDockWidgets(left)
    main.close()


def test_api_add_dock_keeps_a_top_bar_out_of_side_docks(qapp):
    main = QtWidgets.QMainWindow()
    api = PluginAPI(main, "dir", "demo")
    side = api.add_dock(QtWidgets.QLabel("a"), "A", area="right")
    top = api.add_dock(QtWidgets.QLabel("b"), "B", area="top")
    assert main.dockWidgetArea(top) == QtCore.Qt.TopDockWidgetArea
    assert top not in main.tabifiedDockWidgets(side)
    main.close()


def test_map_csv_columns_reuses_remembered_mapping(qapp, tmp_path, monkeypatch):
    csv_path = tmp_path / "boxes.csv"
    csv_path.write_text("Frame,X1,score\n0,1,0.5\n1,2,0.6\n", encoding="utf-8")
    seen = []

    def fake_exec(dialog):
        seen.append(dialog)
        return 1

    monkeypatch.setattr(CsvColumnMapperDialog, "exec", fake_exec)
    api = PluginAPI(QtWidgets.QWidget(), str(tmp_path))
    mapping = api.map_csv_columns(str(csv_path), ["frame", "x1"], ["score"], remember_key="demo")
    assert mapping == {"frame": "Frame", "x1": "X1", "score": "score"}
    assert len(seen) == 1
    again = api.map_csv_columns(str(csv_path), ["frame", "x1"], remember_key="demo")
    assert again == mapping and len(seen) == 1

    monkeypatch.setattr(CsvColumnMapperDialog, "exec", lambda _dialog: 0)
    assert api.map_csv_columns(str(csv_path), ["frame"]) is None


def test_external_import_and_isolated_interpreter(tmp_path, monkeypatch):
    api = PluginAPI(_Window(), str(tmp_path))
    (tmp_path / "ext_module_xyz.py").write_text("VALUE = 42\n", encoding="utf-8")
    monkeypatch.setattr(sys, "path", list(sys.path))
    module = api.external_import("ext_module_xyz", str(tmp_path))
    assert module.VALUE == 42 and str(tmp_path) in sys.path
    sys.modules.pop("ext_module_xyz", None)
    with pytest.raises(ImportError):
        api.external_import("module_absent_xyz", [str(tmp_path)])
    monkeypatch.setenv("FV_EXTERNAL_LIBS", str(tmp_path))
    assert api.external_libs_path() == str(tmp_path)

    assert api.run_external(sys.executable, "print('ok')").strip() == "ok"
    with pytest.raises(RuntimeError, match="boom"):
        api.run_external(sys.executable, "raise SystemExit('boom')")


def test_env_version_hint_warns_on_python_mismatch(tmp_path, monkeypatch):
    env = tmp_path / "env"
    site = env / "Lib" / "site-packages"
    site.mkdir(parents=True)
    (env / "python.exe").write_text("", encoding="utf-8")
    monkeypatch.setattr(
        subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout="2.7\n")
    )
    assert "Python 2.7" in _env_version_hint([str(site)])
    current = "%d.%d" % sys.version_info[:2]
    monkeypatch.setattr(
        subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout=current)
    )
    assert _env_version_hint([str(site)]) is None
    assert _env_version_hint([str(tmp_path / "missing")]) is None

    def fail(*_args, **_kwargs):
        raise OSError("no interpreter")

    monkeypatch.setattr(subprocess, "run", fail)
    assert _env_version_hint([str(site)]) is None

    hinted = PluginAPI(_Window(), str(tmp_path))
    monkeypatch.setattr(
        subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout="2.7")
    )
    with pytest.raises(ImportError, match="run_external"):
        hinted.external_import("module_absent_xyz", str(site))


def test_annotation_boxes_scale_rotate_clamp_and_label():
    image = np.zeros((40, 60, 3), np.uint8)
    assert annotations.draw_annotation_boxes(image, [], 60, 40) is image
    assert annotations.draw_annotation_boxes(None, [(0, 1, 1, 2, 2)], 60, 40) is None
    rows = [(1, 10, 10, 200, 30, 7, ("car", "0.9")), (2, 0, 0, 10, 10)]
    out = annotations.draw_annotation_boxes(image, rows, 60, 40, scale=0.5, thickness=1)
    assert out is not image and out.any() and not image.any()
    rotated = annotations.draw_annotation_boxes(
        np.zeros((60, 40, 3), np.uint8), rows, 60, 40, rotation=90
    )
    assert rotated.any()
    assert annotations._rotate_box_coords(0, 0, 9, 4, 20, 10, 180) == (10, 5, 19, 9)
    assert annotations._ann_color(3) != annotations._ann_color(4)


@pytest.mark.parametrize(
    "shape",
    [
        {"type": "points", "points": [(5, 5)]},
        {"type": "croix", "points": [(10, 10)], "thickness": 2},
        {"type": "polygone", "points": [(1, 1), (20, 1), (20, 20)]},
        {"type": "ligne", "points": [(1, 1), (25, 25)]},
        {"type": "cercle", "points": [(15, 15)], "a": 5},
        {"type": "ellipse", "points": [(15, 15)], "a": 6, "b": 3, "rotation": 30},
        {"type": "inconnu", "points": [(3, 3)]},
        {"type": "points", "points": [(8, 8)], "text": {"label": "id 4", "size": 12}},
    ],
)
def test_vector_overlay_shapes_are_baked(shape):
    gray = np.zeros((30, 30), np.uint8)
    out = annotations.bake_sidecar_overlays(gray, [shape])
    assert out.shape == (30, 30, 3) and out.any()


def test_vector_overlay_shapes_without_enough_points_draw_nothing():
    image = np.zeros((10, 10, 3), np.uint8)
    shapes = [
        {"type": "polygone", "points": [(1, 1)]},
        {"type": "ligne", "points": []},
        {"type": "cercle", "points": []},
    ]
    assert not annotations.bake_sidecar_overlays(image, shapes).any()


def test_prefetch_thread_scales_skips_missing_and_honours_stop(qapp):
    class Source:
        def get(self, index):
            return None if index == 1 else np.zeros((10, 20, 3), np.uint8)

    thread = _PrefetchThread(Source(), [0, 1, 2], 0.5)
    received = []
    thread.done.connect(received.append)
    thread.run()
    assert sorted(received[0]) == [0, 2]
    assert received[0][0].shape == (5, 10, 3)

    stopped = _PrefetchThread(Source(), [0], 1.0)
    stopped.done.connect(received.append)
    stopped.stop()
    stopped.run()
    assert len(received) == 1


def test_nested_elements_follow_their_parent():
    from frameviewer.plugins.api import element_swatch, normalize_elements
    from frameviewer.plugins.loader import LoadedPlugin

    items = normalize_elements(
        [
            ("det", "DET"),
            ("det:g1", "g1", "det", (1, 2, 3)),
            ("x", "orphan", "missing"),
            ("bad",),
            ("duo", "duo", None, ([0, 200, 0], (0, 0, 220))),
            ("broken", "broken", None, ((0, 1, 2), "red")),
        ]
    )
    assert items == [
        ("det", "DET", None, None),
        ("det:g1", "g1", "det", (1, 2, 3)),
        ("x", "orphan", None, None),
        ("duo", "duo", None, ((0, 200, 0), (0, 0, 220))),
        ("broken", "broken", None, None),
    ]
    assert element_swatch(items[3][3], True) == (0, 200, 0)
    assert element_swatch(items[3][3], False) == (0, 0, 220)
    assert element_swatch((1, 2, 3), False) == (1, 2, 3)
    assert element_swatch(None, True) is None
    window = _Window()
    lp = LoadedPlugin("demo", "dir")
    lp.element_parents = {"det:g1": "det"}
    window._plugin_loader.plugins = [lp]
    states = {"det": False, "det:g1": True}
    window._plugin_elements = lambda pid, view_key: states
    api = PluginAPI(window, "dir", "demo")
    # Un enfant coche reste eteint tant que son parent est decoche.
    assert api.element_enabled("det:g1") is False
    states["det"] = True
    assert api.element_enabled("det:g1") is True


def test_api_settings_survive_a_new_api_and_prefetch_refuses_ui_calls(qapp, tmp_path):
    from frameviewer.plugins.loader import _PrefetchAPI

    store = QtCore.QSettings(str(tmp_path / "s.ini"), QtCore.QSettings.IniFormat)
    window = _Window()
    window._plugin_settings = lambda: store
    PluginAPI(window, "dir", "demo").set_setting("zoom", {"x": [1, 2]})
    assert PluginAPI(window, "dir", "demo").setting("zoom") == {"x": [1, 2]}
    assert PluginAPI(window, "dir", "other").setting("zoom", 5) == 5
    pre = _PrefetchAPI(window, "dir", "demo", {}, None, None)
    for call in (lambda: pre.go_to_frame(3), lambda: pre.set_setting("zoom", 1)):
        with pytest.raises(RuntimeError):
            call()
    assert pre.setting("zoom") == {"x": [1, 2]}  # lire reste permis


def test_frame_change_is_dispatched_only_to_plugins_that_listen():
    from frameviewer.plugins.api import FrameViewerPlugin
    from frameviewer.plugins.loader import LoadedPlugin

    seen = []

    class Listener(FrameViewerPlugin):
        def on_frame_changed(self, api, frame_idx):
            seen.append(frame_idx)

    window = _Window()
    loader = window._plugin_loader
    for pid, inst in (("a", Listener()), ("b", FrameViewerPlugin())):
        lp = LoadedPlugin(pid, "dir")
        lp.instance, lp.enabled = inst, True
        loader.plugins.append(lp)
    loader.dispatch_frame_changed(7)
    assert seen == [7]
