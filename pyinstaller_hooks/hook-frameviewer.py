#### Aurelien Texier
#### Date : 2026-10-11
#### Obj  : hook PyInstaller : modules de FrameViewer, sans les tests
"""Collect FrameViewer runtime modules while keeping tests source-only."""

from PyInstaller.utils.hooks import collect_submodules


hiddenimports = collect_submodules(
    "frameviewer",
    filter=lambda name: not name.startswith("frameviewer.test_pytest"),
)
