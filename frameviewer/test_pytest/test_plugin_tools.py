#### Aurelien Texier
#### Date : 2026-10-19
#### Obj  : tests de l'editeur de graphe, de l'editeur de code et de la console plugin
from __future__ import annotations

import gc
import json
import textwrap

import numpy as np
import pytest
from PySide6 import QtCore, QtGui, QtWidgets

from frameviewer.plugins import debug_runner
from frameviewer.plugins import loader as loader_mod
from frameviewer.plugins.api import PluginAPI
from frameviewer.plugins.graph import Graph
from frameviewer.plugins.graph_runtime import GRAPH_FILE, GraphPlugin
from frameviewer.plugins.loader import PluginLoader
from frameviewer.ui import node_graph_editor as editor_mod
from frameviewer.ui import plugin_editor_dialog as editor_dialog_mod
from frameviewer.ui.node_graph_editor import (
    EdgeItem,
    NodeGraphEditorWidget,
    NodeItem,
    NodePalette,
    open_node_graph_editor,
)
from frameviewer.ui.plugin_console_dialog import PluginConsoleDialog, _pid_color, _record_html
from frameviewer.ui.plugin_editor_dialog import (
    PluginEditorDialog,
    _api_call_snippet,
    _hook_snippet,
    create_code_plugin_folder,
)
from frameviewer.ui.plugin_help_dialog import PluginHelpDialog

POINTS_CSV = "frame,x1,y1,x2,y2\n0,1,2,3,4\n0,5,6,7,8\n1,9,9,9,9\nbad,0,0,0,0\n"

RENDERING_PLUGIN = """
import numpy as np
from frameviewer.plugins.api import FrameViewerPlugin

class Plugin(FrameViewerPlugin):
    corner = "bl"

    def on_load(self, api):
        api.log("charge pour debug")

    def render_patch(self, api, frame_idx, size):
        return np.full((size[1], size[0], 3), 255, np.uint8)

    def render_overlay(self, api, frame_idx, size):
        img = np.zeros((size[1], size[0], 4), np.uint8)
        img[..., 1] = 255
        img[..., 3] = 255 if self.data else 0
        return img

    def get_overlays(self, api, frame_idx):
        return [{"type": "points", "points": [(frame_idx, 1)]}]

    def render_panel(self, api, frame_idx, size):
        return np.zeros((4, 4), np.float32)

PLUGIN = Plugin
"""

SILENT_PLUGIN = """
from frameviewer.plugins.api import FrameViewerPlugin

class Plugin(FrameViewerPlugin):
    def on_load(self, api):
        raise RuntimeError("on_load casse")

    def render_patch(self, api, frame_idx, size):
        return None

    def render_overlay(self, api, frame_idx, size):
        return None

    def get_overlays(self, api, frame_idx):
        raise ValueError("overlays casse")

    def render_panel(self, api, frame_idx, size):
        return None

PLUGIN = Plugin
"""


class _Panel:
    def __init__(self, selected=None):
        self.selected = selected

    def selected_lp(self):
        return self.selected


class _Window(QtWidgets.QWidget):
    """Just enough of MainWindow for the plugin tools."""

    def __init__(self):
        super().__init__()
        self.cur = 0
        self.source = None
        self._raw = None
        self.repaints = 0
        self.exports = 0
        self._plugin_menu_actions = []
        self._plugin_loader = PluginLoader(self)
        self._plugins_panel = _Panel()
        self._status_bar = QtWidgets.QStatusBar(self)

    def statusBar(self):
        return self._status_bar

    def _display(self):
        self.repaints += 1

    def _export_current_frame_for_debug(self):
        self.exports += 1


@pytest.fixture
def window(qapp):
    win = _Window()
    yield win
    # Graph editors embed their block parameters in proxy widgets, which are
    # top-level windows owned by a parentless scene. Release everything here
    # rather than in the garbage collector while conftest walks the windows.
    QtWidgets.QApplication.processEvents()  # pending first-show timers
    editors = [
        widget
        for widget in QtWidgets.QApplication.allWidgets()
        if isinstance(widget, NodeGraphEditorWidget)
    ]
    for editor in editors:
        editor.scene.clear()
    for widget in [win, *(e for e in editors if e.isWindow())]:
        widget.close()
        widget.deleteLater()
    QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
    gc.collect()


@pytest.fixture
def plugin_root(tmp_path, monkeypatch):
    root = tmp_path / "plugins"
    root.mkdir()
    monkeypatch.setattr(loader_mod, "plugins_roots", lambda: [str(root)])
    monkeypatch.setattr(loader_mod, "plugins_root", lambda: str(root))
    monkeypatch.setattr(editor_dialog_mod, "plugins_roots", lambda: [str(root)])
    monkeypatch.setattr(editor_dialog_mod, "plugins_root", lambda: str(root))
    return root


@pytest.fixture
def message_boxes(monkeypatch):
    calls = []

    def record(kind):
        return lambda _parent, title, text, *args, **kwargs: calls.append((kind, title, text))

    monkeypatch.setattr(QtWidgets.QMessageBox, "information", record("info"))
    monkeypatch.setattr(QtWidgets.QMessageBox, "warning", record("warning"))
    return calls


def _segment_graph(csv_path=None, frame_column="frame"):
    nodes = {
        "x1": {"type": "csv_column", "params": {"colonne": "x1"}},
        "y1": {"type": "csv_column", "params": {"colonne": "y1"}},
        "x2": {"type": "csv_column", "params": {"colonne": "x2"}},
        "y2": {"type": "csv_column", "params": {"colonne": "y2"}},
        "seg": {"type": "line_shape", "params": {}},
        "out": {"type": "output_overlays", "params": {}},
    }
    edges = [
        ("x1", "valeur", "seg", "x1"),
        ("y1", "valeur", "seg", "y1"),
        ("x2", "valeur", "seg", "x2"),
        ("y2", "valeur", "seg", "y2"),
        ("seg", "forme", "out", "forme"),
    ]
    return Graph(nodes, edges, csv_path, frame_column)


def _write_plugin(folder, source, inputs=None):
    folder.mkdir(parents=True)
    (folder / "plugin.py").write_text(textwrap.dedent(source), encoding="utf-8")
    if inputs is not None:
        manifest = {"name": folder.name, "inputs": inputs}
        (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return folder


# ---------------------------------------------------------------- graph runtime


def test_graph_plugin_groups_csv_rows_by_frame_and_accepts_dropped_csv(window, tmp_path):
    csv_path = tmp_path / "points.csv"
    csv_path.write_text(POINTS_CSV, encoding="utf-8")
    (tmp_path / GRAPH_FILE).write_text(
        json.dumps(_segment_graph(str(csv_path)).to_dict()), encoding="utf-8"
    )
    api = PluginAPI(window, str(tmp_path), "graph")
    plugin = GraphPlugin()
    plugin.on_load(api)
    assert sorted(plugin._rows_by_frame) == [0, 1]
    shapes = plugin.get_overlays(api, 0)
    assert len(shapes) == 2 and shapes[0]["type"] == "ligne_brisee"
    assert plugin.get_overlays(api, 5) == []

    other = tmp_path / "other.csv"
    other.write_text("id,x1,y1,x2,y2\n3,1,1,2,2\n", encoding="utf-8")
    plugin._graph.frame_column = None
    assert plugin.accepts_drop(api, str(other)) and not plugin.accepts_drop(api, "a.png")
    window._raw = np.zeros((2, 2, 3), np.uint8)
    plugin.on_drop(api, str(other))
    assert sorted(plugin._rows_by_frame) == [3] and window.repaints == 1
    assert plugin._graph.csv_path == str(other)


def test_graph_plugin_without_graph_or_with_broken_graph_stays_quiet(window, tmp_path):
    api = PluginAPI(window, str(tmp_path), "graph")
    empty = GraphPlugin()
    empty.on_load(api)
    assert empty.get_overlays(api, 0) == [] and not empty.accepts_drop(api, "x.csv")
    assert "introuvable" in window._plugin_loader.log_records()[-1]["text"]

    cyclic = Graph(
        {"a": {"type": "frame_index", "params": {}}, "b": {"type": "math", "params": {}}},
        [("a", "valeur", "b", "a"), ("b", "valeur", "a", "x")],
    )
    (tmp_path / GRAPH_FILE).write_text(json.dumps(cyclic.to_dict()), encoding="utf-8")
    broken = GraphPlugin()
    broken.on_load(api)
    assert broken.get_overlays(api, 2) == []
    assert "erreur d'evaluation" in window._plugin_loader.log_records()[-1]["text"]


# ---------------------------------------------------------------- graph editor


def test_graph_editor_builds_saves_and_regenerates_the_wrapper(window, plugin_root):
    folder = plugin_root / "plugins_my_graph"
    folder.mkdir()
    (folder / "points.csv").write_text(POINTS_CSV, encoding="utf-8")
    saved = []
    editor = NodeGraphEditorWidget(window, str(folder), on_saved=lambda: saved.append(True))
    editor.insert_example_keypoints()
    assert len(editor.node_items) == 7 and len(editor.edge_items) == 6
    assert editor._frame_col_combo.currentText() == "frame"
    column_nodes = [i for i in editor.node_items.values() if i.node_type.key == "csv_column"]
    column_nodes[0].param_widgets["colonne"].setCurrentText("x1")
    editor._refresh_csv_columns()
    assert column_nodes[0].param_widgets["colonne"].count() == 5

    window._raw = np.zeros((2, 2, 3), np.uint8)
    editor._save_and_reload()
    assert saved == [True] and window.repaints == 1
    stored = json.loads((folder / GRAPH_FILE).read_text(encoding="utf-8"))
    assert stored["frame_column"] == "frame" and len(stored["edges"]) == 6
    wrapper = (folder / "plugin.py").read_text(encoding="utf-8")
    assert "class MyGraphGraphPlugin(_Base)" in wrapper

    loaded = window._plugin_loader.plugins
    assert [plugin.plugin_id for plugin in loaded] == ["my_graph"] and loaded[0].error is None

    reopened = NodeGraphEditorWidget(window, str(folder))
    assert set(reopened.node_items) == set(editor.node_items)
    assert len(reopened.edge_items) == 6
    assert reopened._frame_col_combo.currentText() == "frame"


def test_graph_editor_edges_replace_single_inputs_and_follow_removals(window, tmp_path):
    editor = NodeGraphEditorWidget(window, str(tmp_path))
    first = editor.add_node("constant", params={"valeur": "1"})
    second = editor.add_node("constant", node_id=first.node_id, params={"valeur": "2"})
    shape = editor.add_node("rect_shape")
    assert second.node_id == first.node_id + "_"
    editor.add_edge(first.node_id, "valeur", shape.node_id, "x1")
    editor.add_edge(second.node_id, "valeur", shape.node_id, "x1")
    assert editor.graph.edges == [(second.node_id, "valeur", shape.node_id, "x1")]
    editor.add_edge("missing", "valeur", shape.node_id, "x1")
    assert len(editor.edge_items) == 1

    edge = editor.edge_items[0]
    before = edge.path().elementAt(0)
    shape.setPos(shape.pos() + QtCore.QPointF(50, 80))
    assert edge.path().elementAt(edge.path().elementCount() - 1) != before

    edge.setSelected(True)
    editor._delete_selected()
    assert editor.edge_items == [] and editor.graph.edges == []
    editor.add_edge(first.node_id, "valeur", shape.node_id, "y1")
    shape.setSelected(True)
    editor._delete_selected()
    assert shape.node_id not in editor.graph.nodes and editor.edge_items == []


def test_graph_editor_scene_links_ports_in_either_order(window, tmp_path):
    editor = NodeGraphEditorWidget(window, str(tmp_path))
    source = editor.add_node("frame_index")
    target = editor.add_node("point_shape")
    out_port = source.output_ports["valeur"]
    in_port = target.input_ports["x"]
    scene = editor.scene
    scene.port_clicked(in_port)
    scene.port_clicked(in_port)  # same port twice cancels
    scene.port_clicked(out_port)
    scene.port_clicked(source.output_ports["valeur"])  # two outputs do nothing
    assert editor.edge_items == []
    scene.port_clicked(in_port)
    scene.port_clicked(out_port)
    assert editor.graph.edges == [(source.node_id, "valeur", target.node_id, "x")]


def test_graph_editor_tests_current_frame_and_reports_errors(
    window, tmp_path, message_boxes, monkeypatch
):
    csv_path = tmp_path / "points.csv"
    csv_path.write_text(POINTS_CSV.replace("bad,0,0,0,0\n", ""), encoding="utf-8")
    (tmp_path / GRAPH_FILE).write_text(
        json.dumps(_segment_graph(str(csv_path)).to_dict()), encoding="utf-8"
    )
    window.source = object()
    window.cur = 0
    editor = NodeGraphEditorWidget(window, str(tmp_path))
    editor._test_current_frame()
    kind, _title, text = message_boxes[-1]
    assert kind == "info" and "2 ligne(s) CSV -> 2 forme(s)" in text

    monkeypatch.setattr(
        editor_mod, "evaluate_graph_for_frame", lambda *_a: (_ for _ in ()).throw(ValueError("x"))
    )
    editor._test_current_frame()
    assert message_boxes[-1][0] == "warning"


def test_graph_editor_csv_browse_and_node_parameters(window, tmp_path, monkeypatch):
    csv_path = tmp_path / "data.csv"
    csv_path.write_text("t,score\n0,1\n", encoding="utf-8")
    editor = NodeGraphEditorWidget(window, str(tmp_path / "missing_folder"))
    assert editor._find_folder_csv() is None and editor._effective_csv_path() is None
    monkeypatch.setattr(
        QtWidgets.QFileDialog, "getOpenFileName", lambda *_a, **_k: (str(csv_path), "")
    )
    editor._browse_csv()
    assert editor.graph.csv_path == str(csv_path)
    assert [editor._frame_col_combo.itemText(i) for i in range(2)] == ["t", "score"]
    column = editor.add_node("csv_column", params={"colonne": "ancienne", "type": "texte"})
    widget = column.param_widgets["colonne"]
    assert widget.itemText(0) == "ancienne" and widget.count() == 3
    assert column.current_params() == {"colonne": "ancienne", "type": "texte"}
    constant = editor.add_node("constant", params={"valeur": "7"})
    assert constant.current_params() == {"valeur": "7"}
    constant.set_column_options(["ignored"])

    monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileName", lambda *_a, **_k: ("", ""))
    editor._browse_csv()
    assert editor.graph.csv_path == str(csv_path)


def test_node_palette_filters_navigates_and_adds_a_block(window, tmp_path):
    editor = NodeGraphEditorWidget(window, str(tmp_path))
    editor.show()
    palette = NodePalette(editor, QtCore.QPointF(120, 80))
    total = palette.list.count()
    palette.edit.setText("rectangle")
    visible = palette._visible_rows()
    assert 0 < len(visible) < total
    palette._move(1)
    palette._move(-1)
    assert palette.list.currentRow() == visible[0]
    down = QtGui.QKeyEvent(QtCore.QEvent.KeyPress, QtCore.Qt.Key_Down, QtCore.Qt.NoModifier)
    assert palette.eventFilter(palette.edit, down) is True
    palette.edit.setText("aucun bloc ne correspond")
    assert palette._visible_rows() == []
    palette._move(1)
    palette._commit()
    assert editor.node_items == {}

    palette.edit.setText("rectangle")
    palette._commit()
    (item,) = editor.node_items.values()
    assert item.node_type.key == "rect_shape" and item.pos() == QtCore.QPointF(120, 80)
    escape = QtGui.QKeyEvent(QtCore.QEvent.KeyPress, QtCore.Qt.Key_Escape, QtCore.Qt.NoModifier)
    other = NodePalette(editor, QtCore.QPointF(0, 0))
    assert other.eventFilter(other.edit, escape) is True
    editor.show_node_palette(QtCore.QPoint(10, 10), QtCore.QPointF(5, 5))
    editor.close()


def test_graph_view_zoom_is_bounded_and_middle_button_pans(window, tmp_path):
    editor = NodeGraphEditorWidget(window, str(tmp_path))
    editor.resize(600, 400)
    editor.show()
    view = editor.view
    for _ in range(30):
        view.wheelEvent(_wheel(view, 120))
    assert view.transform().m11() <= 3.0 * 1.15
    for _ in range(40):
        view.wheelEvent(_wheel(view, -120))
    assert view.transform().m11() >= 0.2 / 1.15

    def mouse(kind, pos, button):
        return QtGui.QMouseEvent(
            kind,
            QtCore.QPointF(*pos),
            view.mapToGlobal(QtCore.QPoint(*pos)).toPointF(),
            button,
            button,
            QtCore.Qt.NoModifier,
        )

    view.mousePressEvent(mouse(QtCore.QEvent.MouseButtonPress, (100, 100), QtCore.Qt.MiddleButton))
    assert view._panning
    view.mouseMoveEvent(mouse(QtCore.QEvent.MouseMove, (60, 70), QtCore.Qt.MiddleButton))
    view.mouseReleaseEvent(
        mouse(QtCore.QEvent.MouseButtonRelease, (60, 70), QtCore.Qt.MiddleButton)
    )
    assert not view._panning
    editor._reset_view_to_blocks()
    editor.add_node("constant")
    editor._reset_view_to_blocks()
    editor.close()


def _wheel(view, delta):
    pos = QtCore.QPointF(50, 50)
    return QtGui.QWheelEvent(
        pos,
        view.mapToGlobal(pos.toPoint()).toPointF(),
        QtCore.QPoint(0, 0),
        QtCore.QPoint(0, delta),
        QtCore.Qt.NoButton,
        QtCore.Qt.NoModifier,
        QtCore.Qt.NoScrollPhase,
        False,
    )


def test_graph_editor_window_is_unique_per_folder_and_help_inserts_example(
    window, tmp_path, monkeypatch
):
    first = open_node_graph_editor(window, str(tmp_path))
    assert open_node_graph_editor(window, str(tmp_path)) is first
    assert isinstance(first.editor, NodeGraphEditorWidget)

    def accept_example(dialog):
        button = next(
            b for b in dialog.findChildren(QtWidgets.QPushButton) if "exemple" in b.text()
        )
        button.click()
        return 1

    monkeypatch.setattr(QtWidgets.QDialog, "exec", accept_example)
    first.editor._show_help()
    assert len(first.editor.node_items) == 7
    first.close()


def test_node_and_edge_items_paint_and_expose_parameters(qapp):
    scene = QtWidgets.QGraphicsScene()
    node_type = editor_mod.REGISTRY["compare"]
    item = NodeItem("cmp", node_type, {"op": "<"})
    params = item.current_params()
    assert params and set(params) == {name for name, _t, _d in node_type.params}
    other = NodeItem("cst", editor_mod.REGISTRY["constant"], {})
    edge = EdgeItem(other.output_ports["valeur"], item.input_ports["a"])
    for graphic in (item, other, edge):
        scene.addItem(graphic)
    image = QtGui.QImage(64, 64, QtGui.QImage.Format_ARGB32)
    painter = QtGui.QPainter(image)
    edge.paint(painter, QtWidgets.QStyleOptionGraphicsItem())
    edge.setSelected(True)
    edge.paint(painter, QtWidgets.QStyleOptionGraphicsItem())
    painter.end()
    # The parameter editors live in proxy widgets: release them with the scene.
    scene.clear()


# ---------------------------------------------------------------- code editor


def test_new_code_plugin_template_loads_without_errors(window, plugin_root):
    folder = create_code_plugin_folder("demo_neuf")
    assert folder.endswith("plugins_demo_neuf")
    loader = window._plugin_loader
    loader.discover_and_load()
    (plugin,) = loader.plugins
    assert plugin.error is None and plugin.instance is not None


def test_plugin_editor_lists_edits_saves_and_creates_plugins(
    window, plugin_root, monkeypatch, message_boxes
):
    _write_plugin(plugin_root / "plugins_alpha", "PLUGIN = None\n")
    (plugin_root / "plugins_no_module").mkdir()
    dialog = PluginEditorDialog(window)
    assert dialog._plugin_list.count() == 1
    assert dialog._editor.toPlainText() == "PLUGIN = None\n"
    assert dialog._file_lbl.text().startswith("plugins_alpha")

    dialog._editor.setPlainText("# edited\nPLUGIN = None\n")
    window._raw = np.zeros((2, 2, 3), np.uint8)
    dialog._save_and_reload()
    assert (
        (plugin_root / "plugins_alpha" / "plugin.py")
        .read_text(encoding="utf-8")
        .startswith("# edited")
    )
    assert window.repaints == 1

    answers = iter([("1bad", True), ("alpha", True), ("Mon Plugin", True), ("", False)])
    monkeypatch.setattr(QtWidgets.QInputDialog, "getText", lambda *_a, **_k: next(answers))
    dialog._new_plugin()
    dialog._new_plugin()
    assert [kind for kind, *_ in message_boxes] == ["warning", "warning"]
    dialog._new_plugin()
    assert (plugin_root / "plugins_mon_plugin" / "plugin.py").is_file()
    assert dialog._plugin_list.currentItem().text() == "plugins_mon_plugin"
    assert "MonPluginPlugin" in dialog._editor.toPlainText()
    dialog._new_plugin()
    assert dialog.select_entry("plugins_inexistant") is False

    dialog._plugin_list.clear()
    dialog._load_selected()
    dialog._save()
    assert dialog._editor.toPlainText() == ""
    dialog.close()


def test_plugin_editor_reference_tree_inserts_hook_and_api_snippets(window, plugin_root):
    dialog = PluginEditorDialog(window)
    hooks = dialog._ref_tree.topLevelItem(0)
    api_calls = dialog._ref_tree.topLevelItem(1)
    assert hooks.childCount() >= 10 and api_calls.childCount() >= 10
    dialog._editor.clear()
    dialog._insert_ref(hooks.child(0))
    dialog._insert_ref(api_calls.child(0))
    dialog._insert_ref(hooks)
    text = dialog._editor.toPlainText()
    assert text.startswith("    def ") and "api." in text

    from frameviewer.plugins.api import FrameViewerPlugin

    snippet = _hook_snippet(FrameViewerPlugin.get_overlays)
    assert snippet.startswith("    def get_overlays(self, api, frame_idx):")
    assert snippet.rstrip().endswith("pass")
    assert _api_call_snippet(PluginAPI.read_csv_dict) == "api.read_csv_dict(path, kwargs)"
    dialog.close()


# ---------------------------------------------------------------- console and help


def test_plugin_console_streams_records_and_runs_actions(window, monkeypatch):
    loader = window._plugin_loader
    loader.log("[demo] premier message")
    console = PluginConsoleDialog(window)
    assert "premier message" in console._view.toPlainText()
    loader.log("<b>echappe</b>", pid="demo", lineno=4, src="plugin.py", level="warn")
    console._refresh()
    assert "<b>echappe</b>" in console._view.toPlainText()

    console._env()
    assert "Diagnostic environnement" in console._view.toPlainText()

    shown = []
    monkeypatch.setattr(QtWidgets.QDialog, "exec", lambda dialog: shown.append(dialog) or 0)

    class Selected:
        plugin_id = "absent"
        folder = "plugins_absent"

    window._plugins_panel.selected = Selected()
    console._help()
    browser = shown[0].findChild(QtWidgets.QTextBrowser)
    assert "--plugin plugins_absent" in browser.toPlainText()

    export = next(b for b in console.findChildren(QtWidgets.QPushButton) if "VS Code" in b.text())
    export.click()
    assert window.exports == 1

    console.show()
    console.hide()
    assert not console._timer.isActive()
    console._clear()
    assert "premier message" not in console._view.toPlainText()
    assert "Filtre : All" in console._view.toPlainText()
    console.close()


class _ConsolePlugin:
    def __init__(self, plugin_id, enabled=True):
        self.plugin_id = plugin_id
        self.name = plugin_id
        self.folder = "plugins_" + plugin_id
        self.enabled = enabled
        self.instance = object()


def test_console_filter_shows_one_plugin_and_reloads_what_it_filters(window):
    loader = window._plugin_loader
    alpha, beta = _ConsolePlugin("alpha"), _ConsolePlugin("beta")
    loader.plugins = [alpha, beta]
    reloads = []
    window._reload_plugins_from_settings = lambda: reloads.append("all")
    window._reload_plugin = lambda pid: reloads.append(pid)
    loader.log("ligne alpha", pid="alpha")
    loader.log("ligne beta", pid="beta")
    loader.log("message de FrameViewer")
    console = PluginConsoleDialog(window)
    filter_btn = console.findChild(QtWidgets.QToolButton, "plugin_console_filter")
    reload_btn = console.findChild(QtWidgets.QPushButton, "plugin_console_reload")
    assert filter_btn.text() == "Logs : All" and reload_btn.text() == "Reload : All"

    console._fill_filter_menu()
    labels = [a.text() for a in console._filter_menu.actions() if a.text()]
    assert labels == ["All (tous les plugins)", "alpha", "beta"]
    next(a for a in console._filter_menu.actions() if a.text() == "beta").trigger()
    text = console._view.toPlainText()
    assert "ligne beta" in text and "ligne alpha" not in text
    assert "message de FrameViewer" in text  # app messages stay visible
    assert filter_btn.text() == "Logs : beta" and reload_btn.text() == "Reload : beta"
    loader.log("encore alpha", pid="alpha")
    loader.log("encore beta", pid="beta")
    console._refresh()
    text = console._view.toPlainText()
    assert "encore beta" in text and "encore alpha" not in text

    reload_btn.click()
    console.set_filter(None)
    reload_btn.click()
    assert reloads == ["beta", "all"]

    # The filtered plugin turns inactive: the filter stays, and says so.
    console.set_filter("beta")
    beta.enabled = False
    console._refresh()
    loader.log("x")
    console._refresh()
    assert filter_btn.text() == "Logs : beta (inactif)"
    console._fill_filter_menu()
    checked = [a.text() for a in console._filter_menu.actions() if a.isChecked()]
    assert checked == ["beta (inactif)"]
    loader.plugins = []
    console._update_filter_labels()
    assert filter_btn.text() == "Logs : beta (retire)"
    console.close()


def test_console_announces_lost_and_skipped_lines(window, monkeypatch):
    from frameviewer.ui import plugin_console_dialog as console_mod

    monkeypatch.setattr(console_mod, "DISPLAY_MAX_LINES", 50)
    loader = window._plugin_loader
    console = PluginConsoleDialog(window)
    for index in range(80):
        loader.log(f"rapide {index}")
    console._refresh()
    text = console._view.toPlainText()
    assert "31 ligne(s) arrivees trop vite non affichee(s)" in text and "rapide 79" in text
    for index in range(console_mod.LOG_MAX_RECORDS + 20):
        loader.log(str(index))
    console._refresh()
    assert "ligne(s) perdue(s)" in console._view.toPlainText()
    assert "Perdues" in console._status.text()
    console.close()


def test_console_record_html_and_stable_plugin_colors():
    assert _pid_color(None) == "#9aa4ad"
    assert _pid_color("demo") == _pid_color("demo")
    html = _record_html({"ts": "12:00:00", "pid": "p", "level": "error", "text": "a\nb"})
    assert "font-weight:bold" in html and "<br>" in html
    plain = _record_html({"ts": "12:00:00", "lineno": 3, "text": "x"})
    assert "[L3]" in plain


def test_plugin_help_dialog_lists_hooks_and_api(window):
    dialog = PluginHelpDialog(window)
    text = dialog.findChild(QtWidgets.QTextBrowser).toPlainText()
    assert "get_overlays" in text and "read_csv_dict" in text
    assert "Comment ca marche (qui appelle quoi, et quand)" in text
    assert "Quand : overlay_elements" in text and "area='left'" in text
    dialog.close()


# ---------------------------------------------------------------- debug runner


def test_debug_runner_writes_every_rendered_output(tmp_path, capsys):
    folder = _write_plugin(tmp_path / "plugins_render", RENDERING_PLUGIN, inputs=["data"])
    frame_path = tmp_path / "frame0007.npy"
    np.save(frame_path, np.full((8, 12), 1000, np.uint16))
    data = tmp_path / "data.csv"
    data.write_text("a\n1\n", encoding="utf-8")
    out = tmp_path / "out"
    code = debug_runner.main(
        [
            "--plugin",
            str(folder),
            "--npy",
            str(frame_path),
            "--input",
            f"data={data}",
            "--out",
            str(out),
            "--site-packages",
            str(tmp_path),
        ]
    )
    assert code == 0
    assert sorted(path.name for path in out.iterdir()) == [
        "composited.png",
        "overlay.png",
        "panel.png",
    ]
    printed = capsys.readouterr().out
    assert "frame-index deduit du nom : 7" in printed
    assert "get_overlays -> 1 forme(s)" in printed and "charge pour debug" in printed


def test_debug_runner_reports_failures_and_none_results(tmp_path, capsys):
    folder = _write_plugin(tmp_path / "plugins_silent", SILENT_PLUGIN)
    import cv2

    image = tmp_path / "frame.png"
    cv2.imwrite(str(image), np.zeros((6, 6, 3), np.uint8))
    assert debug_runner.main(["--plugin", str(folder), "--image", str(image)]) == 0
    printed = capsys.readouterr().out
    assert "on_load a leve une exception" in printed
    assert "render_patch -> None" in printed and "render_overlay -> None" in printed
    assert "Aucune image ecrite" in printed


def test_debug_runner_interactive_choices_and_synthetic_frame(tmp_path, monkeypatch, capsys):
    folder = _write_plugin(tmp_path / "plugins_render", RENDERING_PLUGIN, inputs=["data"])
    other = _write_plugin(tmp_path / "plugins_other", SILENT_PLUGIN)
    (folder / "data").mkdir()
    (folder / "data" / "points.csv").write_text("a\n1\n", encoding="utf-8")
    (folder / "debug" / "out").mkdir(parents=True)
    (folder / "debug" / "out" / "old.png").write_bytes(b"")
    monkeypatch.setattr(debug_runner, "_deployed_plugin_roots", lambda: [(str(tmp_path), "test")])
    assert [label for label, _path in debug_runner._list_plugins_ordered()] == [
        "plugins_other  [test]",
        "plugins_render  [test]",
    ]
    answers = iter(["2", "1"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(answers))
    assert debug_runner.main([]) == 0
    printed = capsys.readouterr().out
    assert "frame de test synthetique" in printed
    assert "self.data = " in printed and "points.csv" in printed
    assert (folder / "debug" / "out" / "composited.png").is_file()
    assert other.is_dir()

    np.save(folder / "debug" / "frame0003.npy", np.zeros((4, 4, 3), np.uint8))
    monkeypatch.setattr("builtins.input", lambda _prompt="": "")
    assert debug_runner.main(["--plugin", str(folder), "--input", "data=x.csv"]) == 0
    assert "frame-index deduit du nom : 3" in capsys.readouterr().out


def test_debug_runner_helpers_validate_their_inputs(tmp_path, monkeypatch, plugin_root):
    with pytest.raises(SystemExit, match="nom=chemin"):
        debug_runner._parse_inputs(["sans_egal"])
    assert debug_runner._parse_inputs(["a = b/c"]) == {
        "a": str(debug_runner.os.path.normpath("b/c"))
    }
    assert debug_runner._frame_index_from_name(None) is None
    assert debug_runner._frame_index_from_name("x/frame0042.npy") == 42
    assert debug_runner._frame_index_from_name("capture.npy") is None

    args = debug_runner.argparse.Namespace(npy=str(tmp_path / "absent.npy"), image=None)
    with pytest.raises(SystemExit, match="introuvable"):
        debug_runner._load_frame(args)
    bad_image = tmp_path / "bad.png"
    bad_image.write_bytes(b"not an image")
    with pytest.raises(SystemExit, match="illisible"):
        debug_runner._load_frame(debug_runner.argparse.Namespace(npy=None, image=str(bad_image)))
    with pytest.raises(SystemExit, match="Fournis une frame"):
        debug_runner._load_frame(debug_runner.argparse.Namespace(npy=None, image=None))

    _write_plugin(plugin_root / "plugins_found", "PLUGIN = None\n")
    assert debug_runner._resolve_plugin_folder("found").endswith("plugins_found")
    assert debug_runner._resolve_plugin_folder("plugins_found").endswith("plugins_found")
    with pytest.raises(SystemExit, match="introuvable"):
        debug_runner._resolve_plugin_folder("absent")
    with pytest.raises(SystemExit, match="pas d'attribut PLUGIN"):
        debug_runner._load_plugin_instance(
            str(_write_plugin(tmp_path / "plugins_empty", "x = 1\n"))
        )

    with pytest.raises(SystemExit, match="aucune option"):
        debug_runner._pick("Titre", [])
    for answer, message in (("9", "hors bornes"), ("abc", "invalide")):
        monkeypatch.setattr("builtins.input", lambda _prompt="", a=answer: a)
        with pytest.raises(SystemExit, match=message):
            debug_runner._pick("Titre", [("a", 1), ("b", 2)])

    roots = debug_runner._deployed_plugin_roots()
    assert roots[0][1] == "utilisateur"


def test_debug_runner_headless_window_and_image_helpers():
    frame = np.zeros((4, 4, 4), np.uint8)
    headless = debug_runner.HeadlessMW(frame, elements={"boxes": False})
    api = PluginAPI(headless, "dir", "demo")
    assert api.frame_count() == 1 and api.image_size() == (4, 4)
    assert api.element_enabled("boxes") is False and api.ver_boxes() == []
    api.status("ok")
    api.log("message", level="warn")
    api.request_repaint()
    assert debug_runner._to_bgr8(frame).shape == (4, 4, 3)
    assert debug_runner._to_bgr8(np.zeros((2, 2), np.float32)).shape == (2, 2, 3)
    overlay = np.zeros((2, 2, 4), np.uint8)
    overlay[..., 2] = 255
    overlay[..., 3] = 255
    composed = debug_runner._composite(np.zeros((3, 3, 3), np.uint8), overlay)
    assert tuple(composed[0, 0]) == (0, 0, 255) and tuple(composed[2, 2]) == (0, 0, 0)
