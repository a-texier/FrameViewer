#### Aurelien Texier
#### Date : 2026-10-19
#### Obj  : tests des groupes de plugins dans l'onglet Plugins
from __future__ import annotations

import os
import time

from PySide6 import QtWidgets

from frameviewer.plugins.loader import user_plugins_dir
from frameviewer.plugins.manifest import load, normalize, save
from frameviewer.ui.main_window import MainWindow
from frameviewer.ui.plugins_panel import (
    CodePluginWizard,
    _PluginGroupBlock,
    write_code_plugin_template,
)

DEMO = {"demo_showcase", "demo_2_multivue_kpts"}


def _wait(qapp, condition, timeout=3.0):
    deadline = time.monotonic() + timeout
    while not condition() and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    assert condition()


def _card_ids(panel):
    return {c.pid for c in panel._cards}


def test_manifest_group_is_optional_trimmed_and_saved(tmp_path):
    assert "group" not in normalize({"name": "x"}, tmp_path)
    assert "group" not in normalize({"name": "x", "group": "   "}, tmp_path)
    save(tmp_path, {"name": "x", "group": " Demo ", "element_keys": {"a": "m"}})
    manifest = load(tmp_path)
    assert manifest["group"] == "Demo"
    assert manifest["element_keys"] == {"a": "m"}


def test_code_plugin_wizard_returns_trimmed_optional_group(qapp):
    wizard = CodePluginWizard()
    wizard._name.setText("Mon Plugin")
    assert wizard.result_values()[3] == ""
    wizard._group.setText("  Mesures ")
    assert wizard.result_values() == (
        "Mon Plugin",
        "Current Frame",
        [{"name": "csv_data"}],
        "Mesures",
    )


def test_editing_inputs_keeps_group_and_element_keys():
    folder = os.path.join(user_plugins_dir(), "plugins_grouped_inputs")
    os.makedirs(folder)
    save(folder, {"name": "Grouped", "group": "Tests", "element_keys": {"main": "d"}})
    write_code_plugin_template(folder, "grouped_inputs", "Grouped", [])
    window = MainWindow()
    # The loader syncs element_keys with the declared elements on load.
    synced_keys = load(folder)["element_keys"]
    assert window._add_plugin_input("grouped_inputs", "extra")
    assert window._remove_plugin_input("grouped_inputs", "extra")
    manifest = load(folder)
    assert manifest["group"] == "Tests"
    assert manifest["element_keys"] == synced_keys


def test_grouped_plugins_share_a_folded_block_and_others_stay_flat():
    panel = MainWindow()._plugins_panel
    block = panel._groups["Demo"]
    assert set(block.plugin_ids()) == DEMO
    assert not block.is_expanded()
    for widget in panel._blocks:
        if not isinstance(widget, _PluginGroupBlock):
            assert widget.lp.group == ""
    block.toggle()
    assert MainWindow()._plugins_panel._groups["Demo"].is_expanded()


def test_hiding_fades_deactivates_flashes_and_survives_restart(qapp):
    window = MainWindow()
    panel = window._plugins_panel
    window._plugin_loader.set_enabled("demo_showcase", True)
    card = next(c for c in panel._cards if c.pid == "demo_showcase")
    panel.hide_plugins(["demo_showcase"], card)
    assert panel._fade is not None
    _wait(qapp, lambda: panel._fade is None)
    assert "demo_showcase" not in _card_ids(panel)
    assert "demo_showcase" not in window._plugin_loader.enabled_ids()
    assert panel._flash_timer.isActive()
    assert panel._b_hidden.text() == "1"

    restarted = MainWindow()._plugins_panel
    assert "demo_showcase" not in _card_ids(restarted)
    restarted.show_plugins(["demo_showcase"])
    assert "demo_showcase" in set(restarted._groups["Demo"].plugin_ids())
    assert "demo_showcase" not in restarted._mw._plugin_loader.enabled_ids()


def test_group_eye_and_hidden_dialog_round_trip():
    panel = MainWindow()._plugins_panel
    panel.hide_plugins(panel._groups["Demo"].plugin_ids())
    assert "Demo" not in panel._groups
    assert not DEMO & _card_ids(panel)

    panel.open_hidden_dialog()
    dialog = panel._hidden_dialog
    assert dialog.isVisible() and not dialog.isModal()
    assert dialog.findChild(QtWidgets.QToolButton, "plugin_unhide_demo_showcase") is not None
    dialog.findChild(QtWidgets.QToolButton, "plugin_group_unhide_Demo").click()
    assert set(panel._groups["Demo"].plugin_ids()) == DEMO
    assert not panel.hidden_ids()


def test_reveal_unhides_and_unfolds_for_the_tutorial():
    panel = MainWindow()._plugins_panel
    panel.hide_plugins(["demo_showcase"])
    panel.reveal("demo_showcase")
    assert "demo_showcase" in _card_ids(panel)
    assert panel._groups["Demo"].is_expanded()


def test_element_area_scrolls_and_its_handle_size_is_remembered(qapp):
    window = MainWindow()
    window.show()
    qapp.processEvents()
    panel = window._plugins_panel
    assert panel._elem_scroll.widget().layout() is panel._elem_lay
    total = sum(panel._split.sizes())
    panel._split.setSizes([total - 150, 150])
    panel._save_splitter()
    expected = panel._split.sizes()

    again = MainWindow()
    again.show()
    qapp.processEvents()
    sizes = again._plugins_panel._split.sizes()
    assert abs(sizes[1] - expected[1]) <= 2


def test_element_swatch_follows_its_box_when_two_colors_are_given(qapp):
    from frameviewer.plugins.api import FrameViewerPlugin
    from frameviewer.plugins.loader import LoadedPlugin

    class _Plugin(FrameViewerPlugin):
        def overlay_elements(self, api):
            return [
                ("etat", "Etat", None, ((0, 200, 0), (0, 0, 220))),
                ("fixe", "Fixe", None, (255, 0, 0)),
            ]

    window = MainWindow()
    lp = LoadedPlugin("swatch_demo", "dir")
    lp.instance = _Plugin()
    window._plugins_panel._rebuild_elements(lp)
    boxes = {
        b.text(): b for b in window._plugins_panel._elem_scroll.findChildren(QtWidgets.QCheckBox)
    }

    def rgb(box):
        return box.icon().pixmap(12, 12).toImage().pixelColor(6, 6).getRgb()[:3]

    assert rgb(boxes["Etat"]) == (0, 200, 0)
    boxes["Etat"].setChecked(False)
    assert rgb(boxes["Etat"]) == (220, 0, 0)
    boxes["Etat"].setChecked(True)
    assert rgb(boxes["Etat"]) == (0, 200, 0)
    boxes["Fixe"].setChecked(False)
    assert rgb(boxes["Fixe"]) == (0, 0, 255)
    window.close()
