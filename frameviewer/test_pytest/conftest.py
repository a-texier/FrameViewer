#### Aurelien Texier
#### Date : 2026-10-11
#### Obj  : fixtures pytest communes : QApplication, config isolee, nettoyage des fenetres
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest
from PySide6 import QtCore, QtWidgets


def _unload_plugins(widget):
    """Stop the plugin threads of a test window (the app does it on exit).

    Without this, every MainWindow of the suite leaves the carre 3 / 4
    prefetch threads behind; a few hundred of them end up stalling the run.
    """
    loader = getattr(widget, "_plugin_loader", None)
    if loader is None or getattr(widget, "_test_plugins_unloaded", False):
        return
    widget._test_plugins_unloaded = True
    try:
        loader.unload_all()
        # Test doubles of the loader may not have the prefetch thread.
        shutdown = getattr(loader, "shutdown_prefetch", None)
        if shutdown is not None:
            shutdown()
    except RuntimeError:
        pass  # C++ side already deleted


@pytest.fixture(scope="session")
def qapp():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    app.setApplicationName("FrameViewerTests")
    yield app
    for widget in app.topLevelWidgets():
        widget.close()
    app.processEvents()


@pytest.fixture(scope="session")
def app(qapp):
    return qapp


@pytest.fixture
def data_dir():
    return ROOT / "data_test"


@pytest.fixture(autouse=True)
def isolated_user_config(tmp_path, monkeypatch, qapp):
    config = tmp_path / "user_config"
    config.mkdir()
    monkeypatch.setenv("APPDATA", str(config))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config))
    yield config
    for widget in qapp.topLevelWidgets():
        _unload_plugins(widget)
        widget.close()
    qapp.processEvents()
    QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
    qapp.processEvents()
