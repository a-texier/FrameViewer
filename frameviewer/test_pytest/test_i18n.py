#### Aurelien Texier
#### Date : 2026-10-11
#### Obj  : tests de la traduction anglaise de l'interface
from __future__ import annotations

from PySide6 import QtWidgets

from frameviewer.ui.csv_mapper_dialog import CsvColumnMapperDialog
from frameviewer.ui.i18n import set_ui_text
from frameviewer.ui.main_window import MainWindow


def test_dynamic_text_keeps_current_state_across_language_round_trip(qapp):
    window = MainWindow()
    label = QtWidgets.QLabel(window)

    window._set_ui_language("en")
    set_ui_text(label, "Actif")
    assert label.text() == "Enabled"

    window._set_ui_language("fr")
    assert label.text() == "Actif"
    window._set_ui_language("en")
    assert label.text() == "Enabled"
    window.close()


def test_csv_mapping_uses_item_identity_in_english(qapp):
    window = MainWindow()
    window._set_ui_language("en")
    dialog = CsvColumnMapperDialog(
        window,
        header=["frame", "x"],
        roles=["frame"],
        optional_roles=["x"],
        sample_rows=[["0", "12"]],
    )
    window._i18n._translate_widget(dialog)

    assert dialog._combos["x"].itemText(0) == "(none)"
    dialog._combos["x"].setCurrentIndex(0)
    assert dialog.result_mapping()["x"] is None
    dialog.close()
    window.close()


def test_help_content_is_built_directly_in_selected_language(qapp, monkeypatch):
    window = MainWindow()
    window._set_ui_language("en")
    captured = {}

    def capture(dialog):
        captured["dialog"] = dialog
        return QtWidgets.QDialog.Rejected

    monkeypatch.setattr(QtWidgets.QDialog, "exec", capture)
    window._show_aide()
    browser = captured["dialog"].findChild(QtWidgets.QTextBrowser)
    text = browser.toPlainText()

    assert "FrameViewer — Complete help" in text
    assert "Mouse — view / canvas" in text
    assert "FrameViewer — Aide complète" not in text
    window.close()


def test_labels_added_in_1_1_have_english_text():
    from frameviewer.core.pipeline import BLEND_MODES
    from frameviewer.ui.i18n import translate_text
    from frameviewer.ui.shortcuts import SHORTCUT_ACTIONS

    labels = [label for _aid, label, _keys, _kind in SHORTCUT_ACTIONS]
    labels += [label for key, label in BLEND_MODES if key in ("wipe", "max", "mult")]
    labels += [
        "Affichage",
        "Ligne d'infos sous chaque vue",
        "Thème :",
        "Sombre",
        "Clair",
        "Raccourcis clavier...",
        "Réinitialiser les réglages...",
        "Calque / Hist / Plugins / Param",
        "Vues",
        "Vues : 2",
        "Lier",
        "Rot.",
        "Suppr. tout",
        "Convertir",
        "Extraire",
        "Convertir (toutes les vues)",
        "Clavier (modifiable dans Paramètres)",
        "Continuer en arrière-plan",
        "Annuler l'export",
        "Un export est en cours. Le laisser finir en arrière-plan ?",
    ]
    missing = [
        text
        for text in labels
        if translate_text(text, "en") == text and text not in ("Maximum (A, B)", "Capture")
    ]
    assert missing == []


def test_conversion_options_have_english_text(qapp):
    import numpy as np

    from frameviewer.core import export_formats as ef
    from frameviewer.ui import export_format_panel as panel_mod
    from frameviewer.ui.i18n import translate_text

    labels = []
    for choices in (
        ef.FORMAT_CHOICES,
        ef.MAPPING_CHOICES,
        ef.ENCODER_CHOICES,
        ef.QUALITY_CHOICES,
        ef.SPEED_CHOICES,
    ):
        labels += [label for _key, label in choices]
    labels += list(panel_mod._FORMAT_NOTES.values()) + list(panel_mod._ENCODER_NOTES.values())
    labels.append(panel_mod._NO_FFMPEG_NOTE)
    for dtype in (np.uint8, np.int16, np.uint16, np.float32):
        labels.append(ef.native_depth_label(dtype))
        labels += [ef.depth_reason(fmt, dtype) for fmt in ("png", "jpg", "mp4")]
    panel = panel_mod.ExportFormatPanel(np.zeros((2, 2), np.uint16))
    for widget in panel.findChildren(panel_mod.QtWidgets.QWidget):
        labels.append(widget.toolTip())
        if isinstance(widget, (panel_mod.QtWidgets.QLabel, panel_mod.QtWidgets.QCheckBox)):
            labels.append(widget.text())
    labels.append(panel.title())
    same_in_english = {
        "8 bits",
        "min",
        "max",
        "H.264 / AVC (ffmpeg)",
        "H.265 / HEVC (ffmpeg)",
        "Standard (CRF 23)",
    }
    missing = sorted(
        {
            text
            for text in labels
            if text
            and text not in same_in_english
            and "canal" not in text
            and translate_text(text, "en") == text
        }
    )
    assert missing == []


def test_conversion_dialog_notes_follow_the_window_language(qapp, tmp_path):
    import cv2
    import numpy as np

    from frameviewer.core.sources import ImageSequenceSource
    from frameviewer.ui.export_dialogs import ClipExtractDialog
    from frameviewer.ui.main_window import MainWindow

    paths = []
    for index in range(2):
        path = tmp_path / f"f{index}.png"
        cv2.imwrite(str(path), np.full((4, 6), 1000 * (index + 1), np.uint16))
        paths.append(str(path))
    window = MainWindow()
    try:
        window._set_ui_language("en")
        window.set_source(ImageSequenceSource(paths, directory=str(tmp_path)))
        dialog = ClipExtractDialog(window, 0, 1, has_in_out=False)
        dialog.show()
        qapp.processEvents()
        panel = dialog._panel
        panel.set_format("jpg")
        assert panel._note.text().startswith("JPEG: lossy")
        assert panel._depth_reason.text() == "JPEG is limited to 8 bits."
        assert "channel(s)" in panel._input.text()
        assert dialog._symlink_note.text().startswith("Symlinks are available only")
        dialog.close()
    finally:
        window.close()


def test_labels_added_in_1_2_have_english_text():
    """Textes ajoutes avec l'elagage, les morceaux concatenes, l'interpolation,
    l'alerte reseau et le rendu des plugins (mode frame, cache, ROI)."""
    from frameviewer.ui.i18n import translate_text

    labels = [
        "Élaguer : garder 1 frame sur",
        "Garde les frames 0, N, 2N... de la plage choisie.\n"
        "La cadence ne change que la vitesse de lecture, jamais le nombre de frames.",
        "N : une frame gardée toutes les N frames (N >= 2).",
        "Frames en sortie : 3 / 7",
        "Concaténer les morceaux en une seule sortie",
        "Morceau",
        "Plage",
        "Cadence MP4",
        "Cadences différentes : la concaténation MP4 demande ffmpeg (horodatage variable).",
        "Cadence variable : 15 / 25 fps.",
        "Lisse les pixels au zoom (interpolation bilineaire).\n"
        "Decoche : pixels carres nets, couleur brute de chaque pixel.",
        "Connexion a la source coupee, attente du reseau...",
        "Connexion a la source retablie.",
        "Connexion coupee, attente du reseau...",
        "Source inaccessible : disque absent",
        "Rendu des plugins",
        "Cache des rendus plugin",
        "Pre-rendu avant :",
        "apres :",
        "Fenetre et memoire :",
        "Reglages FrameViewer",
        "Dessins plugin dans la ROI :",
        "Selon le plugin",
        "Toujours",
        "Jamais",
        "add_dock n'est pas disponible dans un rendu precharge",
    ]
    from frameviewer.ui.main_window import FRAME_PREFETCH_INFO, PLUGIN_CACHE_FOLD, PLUGIN_CACHE_INFO

    labels += [PLUGIN_CACHE_INFO, FRAME_PREFETCH_INFO, PLUGIN_CACHE_FOLD]
    missing = [text for text in labels if translate_text(text, "en") == text]
    assert missing == []


def _dialog_texts(dialog):
    """Textes visibles (libelles, boutons, cadres, bulles, en-tetes de table)."""
    texts = []
    for widget in [dialog, *dialog.findChildren(QtWidgets.QWidget)]:
        texts.append(widget.toolTip())
        if isinstance(widget, (QtWidgets.QLabel, QtWidgets.QAbstractButton)):
            texts.append(widget.text())
        elif isinstance(widget, QtWidgets.QGroupBox):
            texts.append(widget.title())
        elif isinstance(widget, QtWidgets.QComboBox):
            texts += [widget.itemText(i) for i in range(widget.count())]
        elif isinstance(widget, QtWidgets.QTableWidget):
            for col in range(widget.columnCount()):
                item = widget.horizontalHeaderItem(col)
                texts.append(item.text() if item else "")
    return texts


def test_export_dialogs_are_fully_english_once_shown(qapp, tmp_path):
    """Chaque texte des dialogues d'export ouverts en ENG differe de sa version
    FR (seuls les termes identiques dans les deux langues sont admis)."""
    import cv2
    import numpy as np

    from frameviewer.core.sources import ImageSequenceSource
    from frameviewer.ui.export_dialogs import (
        ClipExtractDialog,
        RoiConvertDialog,
        SplitExtractDialog,
    )

    paths = []
    for index in range(6):
        path = tmp_path / f"f{index}.png"
        cv2.imwrite(str(path), np.full((8, 10), 900 * (index + 1), np.uint16))
        paths.append(str(path))
    same_in_both = {
        "",
        "min",
        "max",
        "8 bits",
        "Frames",
        "Interpolation",
        "H.264 / AVC (ffmpeg)",
        "H.265 / HEVC (ffmpeg)",
        "Standard (CRF 23)",
    }

    def build(language, make):
        window = MainWindow()
        window._set_ui_language(language)
        window.set_source(ImageSequenceSource(paths, directory=str(tmp_path)))
        window._roi = (1, 1, 4, 3)
        window._roi_track_id = None
        dialog = make(window)
        dialog._prune.set_pruning(True, 2)
        dialog._panel.set_format("mp4")
        if hasattr(dialog, "_concat_chk"):
            dialog._concat_chk.setChecked(True)
            dialog.set_segment_rates([10.0, 20.0])
        dialog.show()
        qapp.processEvents()
        texts = _dialog_texts(dialog) + [dialog.windowTitle()]
        dialog.close()
        window.close()
        return texts

    makers = {
        "clip": lambda w: ClipExtractDialog(w, 0, 5),
        "convert": lambda w: ClipExtractDialog(w, 0, 5, has_in_out=False),
        "split": lambda w: SplitExtractDialog(w, [(0, 2), (3, 5)]),
        "roi": RoiConvertDialog,
        "roi_tracked": lambda w: setattr(w, "_roi_track_id", 3) or RoiConvertDialog(w),
    }
    untranslated = {}
    for name, make in makers.items():
        french, english = build("fr", make), build("en", make)
        assert len(french) == len(english)
        same = {
            fr
            for fr, en in zip(french, english)
            if fr == en and fr not in same_in_both and any(c.isalpha() for c in fr)
        }
        same -= {str(p) for p in paths}
        # en-tete "<b>nom de la source</b><br>Frames 0 -> 5 (... fps)" : neutre
        same = {text for text in same if tmp_path.name not in text and not text.startswith("<b>")}
        if same:
            untranslated[name] = sorted(same)
    assert untranslated == {}


def test_plugin_help_is_written_in_the_selected_language(qapp):
    from frameviewer.ui import plugin_help_dialog as help_mod

    missing = []
    for title, _color, _required, items in help_mod._SECTIONS:
        missing += [text for text in [title] + [role for _s, role, _e in items]]
    missing = [text for text in missing if text not in help_mod._ENGLISH]
    assert missing == []

    window = MainWindow()
    try:
        window._set_ui_language("en")
        dialog = help_mod.PluginHelpDialog(window)
        text = dialog.findChild(QtWidgets.QTextBrowser).toPlainText()
        assert "Rendering: mode, cache, ROI (class attributes)" in text
        assert "renders are kept in an LRU cache" in text
        assert "Rendu : mode" not in text and "ex :" not in text
        assert dialog.windowTitle() == "Plugin help: hooks and API" or dialog.isHidden()
        dialog.close()
        window._set_ui_language("fr")
        dialog = help_mod.PluginHelpDialog(window)
        assert "Rendu : mode, cache, ROI" in dialog.findChild(QtWidgets.QTextBrowser).toPlainText()
        dialog.close()
    finally:
        window.close()


def test_main_help_describes_the_new_features_in_english(qapp, monkeypatch):
    window = MainWindow()
    window._set_ui_language("en")
    captured = {}

    def capture(dialog):
        captured["dialog"] = dialog
        return QtWidgets.QDialog.Rejected

    monkeypatch.setattr(QtWidgets.QDialog, "exec", capture)
    window._show_aide()
    text = captured["dialog"].findChild(QtWidgets.QTextBrowser).toPlainText()
    for line in (
        "Prune (1 frame out of N)",
        "Concatenate",
        "Display, network and plugins",
        "Settings > Plugin rendering",
        "sharp square pixels when zoomed",
    ):
        assert line in text
    assert "Élaguer" not in text and "Concaténer" not in text
    window.close()
