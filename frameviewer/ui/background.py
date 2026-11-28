# -*- coding: utf-8 -*-
#### Aurelien Texier
#### Date : 2026-11-11
#### Obj  : mode fond : instance unique, icone de la barre des taches, demarrage avec Windows
"""Mode fond : une seule instance, endormie dans la zone de la barre des taches.

Fermer la fenetre ne quitte plus l'appli (si le reglage est actif) : la
fenetre fait son nettoyage habituel (source fermee, threads arretes, caches
vides), puis elle est detruite et une fenetre neuve, vide, est preparee en
arriere-plan. La rouvrir est alors immediat : ni extraction de l'exe, ni
imports, ni construction de la fenetre.

- Une seule instance par utilisateur : un second lancement (double-clic sur
  l'exe ou sur un fichier) envoie ses chemins a l'instance endormie par un
  socket local (QLocalServer, tube nomme sous Windows) et se termine.
- ``--new-instance`` force une instance separee (menu de l'icone, ou ligne de
  commande) : elle ne prend ni le socket ni l'icone, et quitte a la fermeture.
- ``--background`` demarre sans fenetre visible (lancement avec Windows).
- Quitter pour de bon : menu de l'icone, "Quitter FrameViewer".
"""

from __future__ import annotations

import getpass
import gc
import json
import os
import re
import sys
from collections.abc import Callable

from PySide6 import QtCore, QtGui, QtNetwork, QtWidgets

NEW_INSTANCE_FLAG = "--new-instance"
BACKGROUND_FLAG = "--background"
_RUN_KEY = r"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Run"
_RUN_VALUE = "FrameViewer"


def server_name() -> str:
    """Nom du socket local, propre a l'utilisateur (une instance chacun)."""
    try:
        user = getpass.getuser()
    except (KeyError, OSError):
        user = "user"
    return "FrameViewer-" + re.sub(r"[^A-Za-z0-9_.-]", "_", user)


def media_args(argv: list[str]) -> list[str]:
    """Arguments qui sont des chemins (les options commencent par "-")."""
    return [a for a in argv if a and not a.startswith("-")]


def _allow_foreground() -> None:
    """Autorise l'instance endormie a passer sa fenetre au premier plan.

    Sans cela, Windows ne fait que clignoter le bouton de la barre des taches
    quand un processus en arriere-plan montre une fenetre.
    """
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.user32.AllowSetForegroundWindow(-1)  # ASFW_ANY
    except (AttributeError, OSError):
        pass


def forward_to_running(paths: list[str], name: str | None = None, timeout_ms: int = 800) -> bool:
    """Reveille l'instance qui tourne et lui passe ``paths``. False si aucune."""
    sock = QtNetwork.QLocalSocket()
    sock.connectToServer(name or server_name())
    if not sock.waitForConnected(timeout_ms):
        return False
    _allow_foreground()
    msg = {"cmd": "open", "paths": [os.path.abspath(p) for p in paths]}
    sock.write((json.dumps(msg) + "\n").encode("utf-8"))
    ok = sock.waitForBytesWritten(timeout_ms)
    sock.disconnectFromServer()
    return ok


def _trim_working_set() -> None:
    """Rend au systeme la memoire liberee (Windows), apres destruction de la fenetre."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        kernel32.SetProcessWorkingSetSize(kernel32.GetCurrentProcess(), -1, -1)
    except (AttributeError, OSError):
        pass


# ---------------------------------------------------------------- demarrage


def launch_command(extra: list[str]) -> tuple[str, list[str]]:
    """Programme et arguments pour relancer FrameViewer (exe ou sources)."""
    if getattr(sys, "frozen", False):
        return sys.executable, list(extra)
    main_py = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "main.py")
    return sys.executable, [os.path.abspath(main_py), *extra]


def autostart_supported() -> bool:
    """Lancement avec Windows : seulement pour l'exe Windows (chemin stable)."""
    return sys.platform == "win32" and bool(getattr(sys, "frozen", False))


def _run_settings() -> QtCore.QSettings:
    return QtCore.QSettings(_RUN_KEY, QtCore.QSettings.NativeFormat)


def autostart_enabled() -> bool:
    if not autostart_supported():
        return False
    return bool(_run_settings().value(_RUN_VALUE, ""))


def autostart_command() -> str:
    """Ligne enregistree dans la cle Run : l'exe courant, demarrage en fond."""
    exe, args = launch_command([BACKGROUND_FLAG])
    return " ".join(f'"{a}"' for a in [exe, *args])


def refresh_autostart_path() -> bool:
    """Si le lancement avec Windows est actif, le repointe sur l'exe courant.

    Windows garde le chemin de l'exe au moment de l'activation : apres un
    deplacement, l'entree pointe dans le vide et rien ne demarre. Appele a
    chaque lancement, cela suffit a la reparer. True si l'entree a change.
    """
    if not autostart_enabled():
        return False
    st = _run_settings()
    if str(st.value(_RUN_VALUE, "")) == autostart_command():
        return False
    st.setValue(_RUN_VALUE, autostart_command())
    st.sync()
    return True


def set_autostart(enabled: bool) -> bool:
    """Ajoute ou retire FrameViewer du demarrage de la session (sans admin)."""
    if not autostart_supported():
        return False
    st = _run_settings()
    if enabled:
        st.setValue(_RUN_VALUE, autostart_command())
    else:
        st.remove(_RUN_VALUE)
    st.sync()
    return st.status() == QtCore.QSettings.NoError


def start_new_instance() -> bool:
    exe, args = launch_command([NEW_INSTANCE_FLAG])
    return QtCore.QProcess.startDetached(exe, args)


# ---------------------------------------------------------------- controleur


class BackgroundController(QtCore.QObject):
    """Socket d'instance unique, icone de la barre des taches et cycle des fenetres.

    ``make_window`` cree une MainWindow neuve (cachee). ``keep_running`` dit,
    a la fermeture d'une fenetre, si l'appli doit rester en fond (reglage).
    """

    def __init__(
        self,
        app: QtWidgets.QApplication,
        make_window: Callable[[], QtWidgets.QMainWindow],
        keep_running: Callable[[QtWidgets.QMainWindow], bool],
        icon: QtGui.QIcon,
        name: str | None = None,
    ):
        super().__init__(app)
        self._app = app
        self._make_window = make_window
        self._keep_running = keep_running
        self._quitting = False
        self.window: QtWidgets.QMainWindow | None = None
        self._server = QtNetwork.QLocalServer(self)
        self._server.setSocketOptions(QtNetwork.QLocalServer.UserAccessOption)
        self._server.newConnection.connect(self._on_connection)
        self.name = name or server_name()
        self.tray = QtWidgets.QSystemTrayIcon(icon, self)
        self.tray.setToolTip("FrameViewer")
        self.tray.activated.connect(self._on_tray_activated)
        self._build_menu()

    # -- demarrage
    def listen(self) -> bool:
        """Prend le socket d'instance unique ; False s'il est deja pris."""
        if self._server.listen(self.name):
            return True
        # Socket laisse par une instance tuee (Unix) : on le retire et reessaie.
        QtNetwork.QLocalServer.removeServer(self.name)
        return self._server.listen(self.name)

    def adopt(self, window: QtWidgets.QMainWindow) -> None:
        """Fenetre courante : suivie pour savoir quand elle se ferme."""
        self.window = window
        window.closed.connect(self._on_window_closed)
        # The icon follows the "keep in background" setting of the window.
        window.background_mode_changed.connect(self.set_tray_visible)
        self.set_tray_visible(window.background_enabled())

    def set_tray_visible(self, visible: bool) -> None:
        if QtWidgets.QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.setVisible(bool(visible))
        self._app.setQuitOnLastWindowClosed(not visible)

    # -- menu de l'icone
    def _build_menu(self) -> None:
        menu = QtWidgets.QMenu()
        act_open = menu.addAction("Ouvrir FrameViewer")
        act_open.triggered.connect(lambda: self.wake([]))
        act_new = menu.addAction("Nouvelle instance separee")
        act_new.triggered.connect(start_new_instance)
        menu.addSeparator()
        act_quit = menu.addAction("Quitter FrameViewer")
        act_quit.triggered.connect(self.quit)
        self._menu = menu  # garde une reference Python
        self.tray.setContextMenu(menu)

    def _on_tray_activated(self, reason) -> None:
        if reason in (
            QtWidgets.QSystemTrayIcon.Trigger,
            QtWidgets.QSystemTrayIcon.DoubleClick,
        ):
            self.wake([])

    # -- reveil
    def _on_connection(self) -> None:
        while self._server.hasPendingConnections():
            sock = self._server.nextPendingConnection()
            sock.readyRead.connect(lambda s=sock: self._read(s))
            sock.disconnected.connect(sock.deleteLater)

    def _read(self, sock: QtNetwork.QLocalSocket) -> None:
        while sock.canReadLine():
            line = bytes(sock.readLine()).decode("utf-8", "replace").strip()
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if isinstance(msg, dict) and msg.get("cmd") == "open":
                paths = [p for p in msg.get("paths", []) if isinstance(p, str)]
                self.wake(paths)

    def ensure_window(self) -> QtWidgets.QMainWindow:
        if self.window is None:
            self.adopt(self._make_window())
        return self.window

    def wake(self, paths: list[str]) -> None:
        """Montre la fenetre (prete d'avance) et ouvre ``paths``."""
        if self._quitting:
            return
        win = self.ensure_window()
        if win.isMinimized():
            win.showNormal()
        else:
            win.show()
        win.raise_()
        win.activateWindow()
        if paths:
            QtCore.QTimer.singleShot(60, lambda: win.open_paths(paths))

    # -- fermeture
    def _on_window_closed(self) -> None:
        win = self.sender() if isinstance(self.sender(), QtWidgets.QMainWindow) else self.window
        if win is not self.window:
            return
        if self._quitting or not self._keep_running(win):
            self._quitting = True
            self._dispose(win)
            self._app.quit()
            return
        self._dispose(win)
        # Fenetre suivante preparee pendant que l'utilisateur fait autre
        # chose : le prochain reveil n'a plus qu'a l'afficher.
        QtCore.QTimer.singleShot(800, self._prepare_next)

    def _prepare_next(self) -> None:
        if self.window is None and not self._quitting:
            self.ensure_window()

    def _dispose(self, win: QtWidgets.QMainWindow) -> None:
        """Detruit la fenetre et ce qu'elle tient : plugins, frames, caches."""
        self.window = None
        try:
            win.closed.disconnect(self._on_window_closed)
        except (RuntimeError, TypeError):
            pass
        loader = getattr(win, "_plugin_loader", None)
        if loader is not None:
            loader.unload_all()
        win.deleteLater()
        QtCore.QTimer.singleShot(0, self._release_memory)

    def _release_memory(self) -> None:
        gc.collect()
        _trim_working_set()

    def quit(self) -> None:
        """Quitter pour de bon (menu de l'icone)."""
        self._quitting = True
        win = self.window
        if win is not None and win.isVisible():
            win.close()  # nettoyage habituel, puis _on_window_closed -> quit
            return
        if win is not None:
            self._dispose(win)
        self.tray.hide()
        self._app.quit()
