# -*- coding: utf-8 -*-
#### Aurelien Texier
#### Date : 2026-11-10
#### Obj  : reconnexion en fond des sources devenues inaccessibles
"""Reconnexion en fond des sources devenues inaccessibles (partage reseau).

Une source marquee ``unavailable`` ne touche plus au reseau depuis le thread
UI : ses ``get()`` repondent ``None`` tout de suite. Le watcher la sonde une
fois par seconde via ``source.probe()`` dans un thread worker, parce qu'un
open() sur un serveur SMB injoignable peut bloquer plusieurs secondes. Une
seule sonde par source a la fois ; ``lost`` est emis au debut de la coupure,
``restored`` au retour, rien entre les deux.
"""

import threading

from PySide6 import QtCore

PROBE_INTERVAL_MS = 1000


class SourceWatcher(QtCore.QObject):
    lost = QtCore.Signal(object)
    restored = QtCore.Signal(object)
    # Resultat d'une sonde, emis depuis le thread worker (connexion en file).
    _probed = QtCore.Signal(object, bool)

    def __init__(self, parent=None, interval_ms=PROBE_INTERVAL_MS):
        super().__init__(parent)
        self._watched = {}  # id(source) -> source
        self._busy = set()
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(interval_ms)
        self._timer.timeout.connect(self._tick)
        self._probed.connect(self._on_probed, QtCore.Qt.QueuedConnection)

    def is_watched(self, source):
        return id(source) in self._watched

    def watch(self, source):
        """Commence l'attente d'une source ; sans effet si deja suivie."""
        if source is None or id(source) in self._watched:
            return
        self._watched[id(source)] = source
        self.lost.emit(source)
        if not self._timer.isActive():
            self._timer.start()

    def _tick(self):
        for key, source in list(self._watched.items()):
            if key in self._busy:
                continue  # sonde precedente encore bloquee sur le reseau
            if not getattr(source, "unavailable", False):
                # Fermee ou relue ailleurs entre-temps : plus rien a attendre.
                self._finish(key, source)
                continue
            self._busy.add(key)
            threading.Thread(target=self._probe, args=(source,), daemon=True).start()

    def _probe(self, source):
        ok = False
        try:
            ok = bool(source.probe())
        except OSError:
            pass
        finally:
            # Toujours rendre la main, sinon la source ne serait plus sondee.
            self._probed.emit(source, ok)

    def _on_probed(self, source, ok):
        key = id(source)
        self._busy.discard(key)
        if ok and key in self._watched:
            self._finish(key, source)

    def _finish(self, key, source):
        self._watched.pop(key, None)
        if not self._watched:
            self._timer.stop()
        self.restored.emit(source)


_watcher = None


def source_watcher():
    """Watcher partage par la fenetre principale et les vues satellites."""
    global _watcher
    if _watcher is None:
        _watcher = SourceWatcher(QtCore.QCoreApplication.instance())
    return _watcher
