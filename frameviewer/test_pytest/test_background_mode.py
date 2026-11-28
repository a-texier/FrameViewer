#### Aurelien Texier
#### Date : 2026-11-11
#### Obj  : tests du mode fond, de l'instance unique et du demarrage avec Windows
"""Mode fond : instance unique, reveil, fenetre neuve apres fermeture."""

from __future__ import annotations

import subprocess
import sys
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

from PySide6 import QtCore, QtGui, QtWidgets
from shiboken6 import isValid

from frameviewer.ui import background

ROOT = Path(__file__).resolve().parents[2]


class _Loader:
    def __init__(self):
        self.unloaded = False

    def unload_all(self):
        self.unloaded = True


class _Window(QtWidgets.QMainWindow):
    closed = QtCore.Signal()
    background_mode_changed = QtCore.Signal(bool)
    made = []

    def __init__(self):
        super().__init__()
        self._plugin_loader = _Loader()
        self.keep = True
        self.opened = []
        _Window.made.append(self)

    def background_enabled(self):
        return self.keep

    def open_paths(self, paths):
        self.opened.append(list(paths))

    def closeEvent(self, e):
        super().closeEvent(e)
        self.closed.emit()


def _controller(qapp):
    _Window.made = []
    ctrl = background.BackgroundController(
        qapp,
        make_window=_Window,
        keep_running=lambda w: w.background_enabled(),
        icon=QtGui.QIcon(),
        name=f"fv-test-{uuid.uuid4().hex}",
    )
    quits = []
    ctrl._app = SimpleNamespace(
        quit=lambda: quits.append(1), setQuitOnLastWindowClosed=lambda _v: None
    )
    return ctrl, quits


def _drop_windows():
    for w in _Window.made:
        if isValid(w):  # the controller may have destroyed it already
            w.deleteLater()


def _pump(qapp, until, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end and not until():
        qapp.processEvents()
        time.sleep(0.01)
    return until()


def test_no_running_instance_means_no_forward(qapp):
    assert not background.forward_to_running([], name=f"fv-none-{uuid.uuid4().hex}", timeout_ms=100)


def test_second_launch_wakes_the_running_instance_with_its_files(qapp, tmp_path):
    ctrl, _quits = _controller(qapp)
    try:
        assert ctrl.listen()
        win = ctrl.ensure_window()
        assert not win.isVisible()  # ready but asleep
        # the second launch is another process, as with a double-click
        code = (
            "import sys; from frameviewer.ui.background import forward_to_running; "
            "sys.exit(0 if forward_to_running(sys.argv[2:], name=sys.argv[1], timeout_ms=3000) else 3)"
        )
        proc = subprocess.Popen(
            [sys.executable, "-c", code, ctrl.name, str(tmp_path)], cwd=str(ROOT)
        )
        assert _pump(qapp, lambda: proc.poll() is not None, timeout=20)
        assert proc.returncode == 0
        assert _pump(qapp, lambda: win.isVisible() and win.opened)
        assert win.opened == [[str(tmp_path)]]
    finally:
        ctrl._server.close()
        _drop_windows()


def test_closing_keeps_the_app_and_prepares_a_fresh_window(qapp):
    ctrl, quits = _controller(qapp)
    try:
        first = ctrl.ensure_window()
        ctrl.wake([])
        first.close()
        assert first._plugin_loader.unloaded  # plugin threads stopped
        assert ctrl.window is None and not quits
        assert _pump(qapp, lambda: ctrl.window is not None)
        assert ctrl.window is not first and not ctrl.window.isVisible()
    finally:
        _drop_windows()


def test_closing_without_background_mode_quits(qapp):
    ctrl, quits = _controller(qapp)
    try:
        win = ctrl.ensure_window()
        win.keep = False
        ctrl.wake([])
        win.close()
        assert quits == [1] and ctrl.window is None
    finally:
        _drop_windows()


def test_quit_from_the_tray_closes_the_window_then_the_app(qapp):
    ctrl, quits = _controller(qapp)
    try:
        win = ctrl.ensure_window()
        ctrl.wake([])
        ctrl.quit()
        assert not win.isVisible() and quits == [1]
        qapp.processEvents()
        assert ctrl.window is None  # no new window is prepared after a real quit
    finally:
        _drop_windows()


def test_media_args_and_launch_command():
    assert background.media_args(["--new-instance", "a.specialized", "", "-x", "b"]) == ["a.specialized", "b"]
    exe, args = background.launch_command([background.NEW_INSTANCE_FLAG])
    assert exe and args[-1] == background.NEW_INSTANCE_FLAG
    assert background.autostart_command().endswith(f'"{background.BACKGROUND_FLAG}"')


def test_autostart_is_refused_outside_the_windows_exe(monkeypatch):
    monkeypatch.delattr(background.sys, "frozen", raising=False)
    assert not background.autostart_supported()
    assert not background.set_autostart(True)
    assert not background.refresh_autostart_path()


def test_autostart_entry_follows_a_moved_exe(monkeypatch):
    store = {}

    class _Run:
        def value(self, key, default=None):
            return store.get(key, default)

        def setValue(self, key, value):
            store[key] = value

        def remove(self, key):
            store.pop(key, None)

        def sync(self):
            pass

        def status(self):
            return QtCore.QSettings.NoError

    monkeypatch.setattr(background, "autostart_supported", lambda: True)
    monkeypatch.setattr(background, "_run_settings", _Run)
    monkeypatch.setattr(background.sys, "frozen", True, raising=False)
    monkeypatch.setattr(background.sys, "executable", r"C:\old\FrameViewer.exe")
    assert background.set_autostart(True) and background.autostart_enabled()
    assert not background.refresh_autostart_path()  # same place: nothing to do
    monkeypatch.setattr(background.sys, "executable", r"D:\new\FrameViewer.exe")
    assert background.refresh_autostart_path()
    assert store[background._RUN_VALUE] == r'"D:\new\FrameViewer.exe" "--background"'
    assert background.set_autostart(False) and not background.autostart_enabled()
