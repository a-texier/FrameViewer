# -*- coding: utf-8 -*-
#### Aurelien Texier
#### Date : 2026-11-11
#### Obj  : boutons - / + autour des champs numeriques
"""Boutons "-" et "+" de chaque cote des QSpinBox / QDoubleSpinBox.

Les petites fleches empilees de Qt sont difficiles a viser. Chaque champ
numerique recoit a la place un bouton "-" a gauche et "+" a droite, de la
hauteur du champ.

L'installation passe par le style de l'application (``polish`` est appele
une fois par widget) : les dialogues et les panneaux de plugins crees plus
tard en profitent sans rien changer a leur code, et aucun filtre
d'evenements global n'est ajoute.
"""

from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

_FLAG = "_fv_step_buttons"
# Propriete a poser sur un champ qui doit rester sans boutons (saisie directe seule).
NO_STEP_BUTTONS = "_fv_no_step_buttons"
_MAX_BUTTON = 22  # largeur max d'un bouton, en pixels


class _StepButtons(QtCore.QObject):
    """Les deux boutons d'un champ, replaces a chaque redimensionnement."""

    def __init__(self, spin: QtWidgets.QAbstractSpinBox):
        super().__init__(spin)
        self._spin = spin
        spin.setButtonSymbols(QtWidgets.QAbstractSpinBox.NoButtons)
        self.minus = self._button("-", "spin_step_minus", spin.stepDown)
        self.plus = self._button("+", "spin_step_plus", spin.stepUp)
        spin.installEventFilter(self)
        # The field inside is resized after the spinbox's own resize event:
        # its margins are only right once it has its new size.
        spin.lineEdit().installEventFilter(self)
        need = spin.sizeHint().width() + 2 * _MAX_BUTTON
        if spin.minimumWidth() < need:
            # Les boutons prennent de la place : un champ a largeur fixe est
            # elargi plutot que de couper sa valeur.
            if spin.maximumWidth() < need:
                spin.setMaximumWidth(need)
            spin.setMinimumWidth(need)
        self._place()

    def _button(self, text, name, step):
        b = QtWidgets.QToolButton(self._spin)
        b.setObjectName(name)
        b.setText(text)
        b.setAutoRepeat(True)  # rester appuye fait defiler la valeur
        b.setAutoRepeatDelay(350)
        b.setAutoRepeatInterval(60)
        # Le focus reste dans le champ : la saisie au clavier continue.
        b.setFocusPolicy(QtCore.Qt.NoFocus)
        b.setCursor(QtCore.Qt.ArrowCursor)
        b.setToolTip("")
        b.clicked.connect(step)
        return b

    def eventFilter(self, obj, event):
        if event.type() in (
            QtCore.QEvent.Resize,
            QtCore.QEvent.Show,
            QtCore.QEvent.ReadOnlyChange,
            QtCore.QEvent.StyleChange,
        ):
            self._place()
        return False

    def _place(self):
        spin = self._spin
        line = spin.lineEdit()
        visible = not spin.isReadOnly()
        self.minus.setVisible(visible)
        self.plus.setVisible(visible)
        if not visible:
            line.setTextMargins(0, 0, 0, 0)
            return
        h = max(1, spin.height() - 2)
        bw = max(14, min(h, _MAX_BUTTON))
        self.minus.setGeometry(1, 1, bw, h)
        self.plus.setGeometry(spin.width() - bw - 1, 1, bw, h)
        self.minus.raise_()
        self.plus.raise_()
        # Le texte ne passe jamais sous les boutons.
        geo = line.geometry()
        left = max(0, bw + 3 - geo.x())
        right = max(0, geo.right() + 3 - (spin.width() - bw - 1))
        line.setTextMargins(left, 0, right, 0)


def add_step_buttons(spin: QtWidgets.QAbstractSpinBox) -> None:
    """Remplace les fleches de ``spin`` par "-" et "+" (sans effet la 2e fois)."""
    if spin.property(_FLAG) or spin.property(NO_STEP_BUTTONS):
        return
    spin.setProperty(_FLAG, True)
    _StepButtons(spin)


class StepButtonStyle(QtWidgets.QProxyStyle):
    """Style de l'appli : identique au style natif, plus les boutons - / +."""

    def polish(self, arg):
        if isinstance(arg, QtGui.QPalette):
            return super().polish(arg)
        super().polish(arg)
        if isinstance(arg, (QtWidgets.QSpinBox, QtWidgets.QDoubleSpinBox)):
            add_step_buttons(arg)
        return None


def install_step_buttons(app: QtWidgets.QApplication) -> None:
    """A appeler une fois, juste apres la creation de l'application."""
    if isinstance(app.style(), StepButtonStyle):
        return
    style = StepButtonStyle(app.style().name())
    app.setStyle(style)
    # Reference Python : le style ne doit pas etre ramasse par le GC.
    app._fv_step_style = style
