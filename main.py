# -*- coding: utf-8 -*-
#### Aurelien Texier
#### Date : 2026-10-11
#### Obj  : point d'entree : QApplication, instance unique, splash, fenetre
"""FrameViewer application entry point.

The application lives in the ``frameviewer`` package. See
``docs/architecture.md`` for the complete code map.
"""

import sys

from PySide6 import QtCore, QtGui, QtWidgets

from frameviewer import __version__
from frameviewer.ui.theme import DARK_QSS

try:
    # Only present in the onefile exe built with --splash: the bootloader shows
    # the image before extracting the bundle, which is most of the wait.
    import pyi_splash
except ImportError:
    pyi_splash = None


def _close_boot_splash() -> None:
    if pyi_splash is not None:
        try:
            pyi_splash.close()
        except RuntimeError:
            pass


def _show_qt_splash(app: QtWidgets.QApplication) -> QtWidgets.QSplashScreen | None:
    """Same card as the boot splash, for source runs (true alpha corners here)."""
    if pyi_splash is not None:
        return None
    from frameviewer.ui.splash import render_splash

    splash = QtWidgets.QSplashScreen(QtGui.QPixmap.fromImage(render_splash(__version__)))
    splash.setAttribute(QtCore.Qt.WA_TranslucentBackground)
    splash.show()
    app.processEvents()
    return splash


def _reveal(win: QtWidgets.QMainWindow, splash: QtWidgets.QSplashScreen | None) -> None:
    """Show the window, drop the splash once the window has painted, then fade in.

    Closing the splash right after show() left a short gap with nothing on
    screen. Opacity goes back to exactly 1.0 at the end, which also clears the
    layered-window style on Windows (no cost for video rendering afterwards).
    """
    win.setWindowOpacity(0.0)
    win.show()

    def start() -> None:
        _close_boot_splash()
        if splash is not None:
            splash.close()
        anim = QtCore.QPropertyAnimation(win, b"windowOpacity", win)
        anim.setDuration(180)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QtCore.QEasingCurve.OutCubic)
        anim.finished.connect(lambda: win.setWindowOpacity(1.0))
        anim.start(QtCore.QAbstractAnimation.DeleteWhenStopped)

    QtCore.QTimer.singleShot(0, start)


def main():
    from frameviewer.ui.background import (
        BACKGROUND_FLAG,
        NEW_INSTANCE_FLAG,
        forward_to_running,
        media_args,
    )

    argv = sys.argv[1:]
    new_instance = NEW_INSTANCE_FLAG in argv
    start_hidden = BACKGROUND_FLAG in argv
    paths = media_args(argv)

    app = QtWidgets.QApplication(sys.argv)
    app.setApplicationName("FrameViewer")
    app.setApplicationVersion(__version__)
    # An instance is already running (maybe asleep in the system tray):
    # hand it the files and stop here, before any heavy import.
    if not new_instance and forward_to_running(paths):
        _close_boot_splash()
        return
    # Before the style sheet: every spinbox gets "-" / "+" buttons.
    from frameviewer.ui.step_buttons import install_step_buttons

    install_step_buttons(app)
    app.setStyleSheet(DARK_QSS)

    def excepthook(t, v, tb):
        import traceback

        # Erreur d'un callback de plugin (bouton de son panneau...) : elle va
        # dans la console plugins avec son traceback, plus un message en barre
        # d'etat. Pas de boite modale a chaque clic.
        for widget in app.topLevelWidgets():
            loader = getattr(widget, "_plugin_loader", None)
            if loader is None:
                continue
            pid = loader.report_uncaught(t, v, tb)
            if pid is not None:
                widget.statusBar().showMessage(
                    f"Erreur dans le plugin {pid} : voir Console plugins.", 10000
                )
                sys.__excepthook__(t, v, tb)
                return
        msg = "".join(traceback.format_exception(t, v, tb))
        # the splash stays on top and would hide the error box
        _close_boot_splash()
        if splash is not None:
            splash.close()
        try:
            QtWidgets.QMessageBox.critical(None, "Erreur FrameViewer", msg)
        except Exception:
            pass
        sys.__excepthook__(t, v, tb)

    splash = None if start_hidden else _show_qt_splash(app)
    sys.excepthook = excepthook
    # Heavy import (cv2, numpy, every dialog module): done after the splash
    # is on screen rather than at module import time.
    from frameviewer.ui.main_window import MainWindow

    win = MainWindow()
    controller = None
    if not new_instance:
        from frameviewer.ui.background import BackgroundController

        controller = BackgroundController(
            app,
            make_window=MainWindow,
            keep_running=lambda w: w.background_enabled(),
            icon=win.windowIcon(),
        )
        if not controller.listen():
            controller = None  # another instance took the socket meanwhile
    if controller is not None:
        controller.adopt(win)
    else:
        win.background_chk.setEnabled(False)
        win.background_chk.setToolTip("Instance separee : elle quitte a la fermeture.")

    if start_hidden and controller is not None and win.background_enabled():
        _close_boot_splash()  # started with Windows: icon only, window ready
    else:
        _reveal(win, splash)
    # Folders left in %TEMP% by FrameViewer runs that were killed.
    from frameviewer.core.bundle_cleanup import start_background_cleanup

    start_background_cleanup()

    if paths:
        target = controller.wake if controller is not None else win.open_paths
        QtCore.QTimer.singleShot(60, lambda: target(paths))

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
