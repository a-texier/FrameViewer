# -*- coding: utf-8 -*-
#### Aurelien Texier
#### Date : 2026-10-11
#### Obj  : extensions de medias, palettes LUT et couleurs nommees
"""Shared media extensions, LUT palettes, and named colors."""

import cv2

SIGNED_DIFF_LUT = "coolwarm_r_black"

VIDEO_EXTS = {
    ".mp4",
    ".avi",
    ".mov",
    ".mkv",
    ".m4v",
    ".wmv",
    ".flv",
    ".webm",
    ".mpg",
    ".mpeg",
    ".ts",
    ".m2ts",
    ".mts",
}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp", ".jp2"}

COLORMAPS = {
    "Aucune (couleur)": None,
    "Niveaux de gris": "gray",
    "Viridis": cv2.COLORMAP_VIRIDIS,
    "Jet": cv2.COLORMAP_JET,
    "Turbo": cv2.COLORMAP_TURBO,
    "Inferno": cv2.COLORMAP_INFERNO,
    "Magma": cv2.COLORMAP_MAGMA,
    "Plasma": cv2.COLORMAP_PLASMA,
    "Hot": cv2.COLORMAP_HOT,
    "Bone": cv2.COLORMAP_BONE,
    "Ocean": cv2.COLORMAP_OCEAN,
    "Rainbow": cv2.COLORMAP_RAINBOW,
    "HSV": cv2.COLORMAP_HSV,
    "Parula": cv2.COLORMAP_PARULA,
    "Coolwarm_r noir = 0": SIGNED_DIFF_LUT,
}

# French color aliases accepted by legacy annotation files, in RGB 0..255.
FRENCH_COLORS = {
    "rouge": (230, 40, 40),
    "vert": (40, 220, 60),
    "bleu": (60, 120, 240),
    "jaune": (240, 220, 40),
    "blanc": (240, 240, 240),
    "noir": (20, 20, 20),
    "cyan": (40, 220, 220),
    "magenta": (230, 60, 200),
    "orange": (245, 150, 30),
    "violet": (170, 80, 220),
    "rose": (245, 120, 170),
    "gris": (150, 150, 150),
    "marron": (140, 80, 40),
    "turquoise": (40, 210, 180),
}
