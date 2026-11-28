# -*- coding: utf-8 -*-
#### Aurelien Texier
#### Date : 2026-11-10
#### Obj  : image du splash de demarrage (Qt et PyInstaller)
"""Startup splash artwork, shared by the Qt splash (source runs) and the
PyInstaller boot splash image generated at build time
(dev_tools/make_splash.py). Kept free of heavy imports: it is drawn before
cv2/numpy and the main window modules are loaded."""

import base64

from PySide6 import QtCore, QtGui

SPLASH_SIZE = (520, 300)
_RADIUS = 18
_ACCENT = QtGui.QColor("#3d8bfd")
# Tk's boot splash only knows fully transparent or opaque pixels (magenta
# colour key), so the anti-aliased rim is flattened onto this neutral tone.
_EDGE_MATTE = QtGui.QColor("#1b1d21")


def _logo() -> QtGui.QImage:
    from frameviewer.ui.theme import _APP_LOGO_B64

    return QtGui.QImage.fromData(base64.b64decode(_APP_LOGO_B64))


def render_splash(
    version: str, status: str = "Chargement...", binary_alpha: bool = False
) -> QtGui.QImage:
    """Draw the splash card. ``binary_alpha`` makes every pixel either fully
    transparent or opaque, as needed by the PyInstaller splash on Windows."""
    w, h = SPLASH_SIZE
    img = QtGui.QImage(w, h, QtGui.QImage.Format_ARGB32_Premultiplied)
    img.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(img)
    p.setRenderHints(
        QtGui.QPainter.Antialiasing
        | QtGui.QPainter.SmoothPixmapTransform
        | QtGui.QPainter.TextAntialiasing
    )

    card = QtCore.QRectF(0.5, 0.5, w - 1, h - 1)
    path = QtGui.QPainterPath()
    path.addRoundedRect(card, _RADIUS, _RADIUS)
    grad = QtGui.QLinearGradient(0, 0, 0, h)
    grad.setColorAt(0.0, QtGui.QColor("#2a2e35"))
    grad.setColorAt(1.0, QtGui.QColor("#17191d"))
    p.fillPath(path, grad)
    # soft glow behind the logo
    glow = QtGui.QRadialGradient(w / 2, 112, 150)
    glow.setColorAt(0.0, QtGui.QColor(255, 255, 255, 34))
    glow.setColorAt(1.0, QtGui.QColor(255, 255, 255, 0))
    p.save()
    p.setClipPath(path)
    p.fillRect(QtCore.QRectF(0, 0, w, h), glow)
    p.restore()
    p.setPen(QtGui.QPen(QtGui.QColor("#3b414b"), 1))
    p.drawPath(path)

    logo = _logo()
    if not logo.isNull():
        side = 120
        p.drawImage(QtCore.QRectF((w - side) / 2, 44, side, side), logo)

    p.setPen(QtGui.QColor("#f2f4f7"))
    font = QtGui.QFont("Segoe UI", 20)
    font.setWeight(QtGui.QFont.DemiBold)
    p.setFont(font)
    p.drawText(QtCore.QRectF(0, 176, w, 36), QtCore.Qt.AlignCenter, "FrameViewer")

    font = QtGui.QFont("Segoe UI", 9)
    p.setFont(font)
    p.setPen(QtGui.QColor("#9aa3ae"))
    p.drawText(QtCore.QRectF(0, 210, w, 20), QtCore.Qt.AlignCenter, f"Version {version}")
    p.setPen(QtGui.QColor("#c4cad2"))
    p.drawText(QtCore.QRectF(0, 248, w, 20), QtCore.Qt.AlignCenter, status)

    # thin accent line, a static stand-in for a progress bar
    bar_w = 140
    bar = QtCore.QRectF((w - bar_w) / 2, 274, bar_w, 3)
    p.setPen(QtCore.Qt.NoPen)
    bar_grad = QtGui.QLinearGradient(bar.left(), 0, bar.right(), 0)
    bar_grad.setColorAt(0.0, QtGui.QColor(61, 139, 253, 0))
    bar_grad.setColorAt(0.5, _ACCENT)
    bar_grad.setColorAt(1.0, QtGui.QColor(61, 139, 253, 0))
    p.setBrush(bar_grad)
    p.drawRoundedRect(bar, 1.5, 1.5)
    p.end()

    if binary_alpha:
        img = _flatten_alpha(img)
    return img


def _flatten_alpha(img: QtGui.QImage) -> QtGui.QImage:
    """Snap alpha to 0/255, blending partially covered pixels onto a matte."""
    src = img.convertToFormat(QtGui.QImage.Format_ARGB32)
    out = QtGui.QImage(src.size(), QtGui.QImage.Format_ARGB32)
    out.fill(QtCore.Qt.transparent)
    mr, mg, mb = _EDGE_MATTE.red(), _EDGE_MATTE.green(), _EDGE_MATTE.blue()
    for y in range(src.height()):
        for x in range(src.width()):
            c = src.pixelColor(x, y)
            a = c.alpha()
            if a == 255:
                out.setPixelColor(x, y, c)
            elif a >= 96:
                k = a / 255.0
                out.setPixelColor(
                    x,
                    y,
                    QtGui.QColor(
                        round(c.red() * k + mr * (1 - k)),
                        round(c.green() * k + mg * (1 - k)),
                        round(c.blue() * k + mb * (1 - k)),
                    ),
                )
    return out
