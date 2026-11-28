# -*- coding: utf-8 -*-
#### Aurelien Texier
#### Date : 2026-10-13
#### Obj  : ouvre l'explorateur de fichiers sur une source
"""Ouvre l'explorateur de fichiers du systeme sur une source."""

import os
import subprocess
import sys

from PySide6 import QtCore, QtGui


def reveal_target(path: str) -> str:
    """Chemin existant a montrer : le fichier lui-meme, sinon son dossier."""
    if not path:
        return ""
    path = os.path.abspath(path)
    if os.path.exists(path):
        return path
    folder = os.path.dirname(path)
    return folder if os.path.isdir(folder) else ""


def reveal_path(path: str) -> bool:
    """Montre ``path`` dans l'explorateur : le fichier est selectionne quand
    le systeme le permet (Windows, macOS), sinon son dossier est ouvert."""
    target = reveal_target(path)
    if not target:
        return False
    is_file = os.path.isfile(target)
    try:
        if is_file and sys.platform == "win32":
            subprocess.Popen(["explorer", "/select,", target])
            return True
        if is_file and sys.platform == "darwin":
            subprocess.Popen(["open", "-R", target])
            return True
    except OSError:
        pass  # explorateur absent : repli sur l'ouverture du dossier
    folder = target if not is_file else os.path.dirname(target)
    return QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(folder))
