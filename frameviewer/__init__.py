# -*- coding: utf-8 -*-
#### Aurelien Texier
#### Date : 2026-10-11
#### Obj  : paquet de l'application FrameViewer, numero de version
"""FrameViewer application package.

See ``docs/architecture.md`` for the code map: ``frameviewer.core`` contains
the backend, ``frameviewer.workers`` the background tasks, and
``frameviewer.ui`` the PySide6 interface.
"""

# Seule source du numero de version : titre de fenetre, Aide, metadonnees de
# l'exe (dev_tools/write_version_info.py) et tags de publication.
__version__ = "2.0.0"
