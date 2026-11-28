# -*- coding: utf-8 -*-
#### Aurelien Texier
#### Date : 2026-11-11
#### Obj  : supprime les dossiers _MEI laisses dans %TEMP% par un exe tue
"""Remove the ``_MEIxxxxxx`` folders left in %TEMP% by killed FrameViewer runs.

The compact (onefile) exe unpacks itself into ``%TEMP%\\_MEIxxxxxx`` at every
launch and deletes that folder when it closes normally. When the process is
killed (task manager, crash, power loss) the folder stays, about 460 MB each.

Safety rules, so nothing else is ever touched:

- only folders holding ``MARKER``, a file shipped inside the FrameViewer exe
  (other PyInstaller apps use ``_MEI`` folders too);
- never the folder of the running process;
- a folder is first renamed: Windows refuses that while another running
  FrameViewer has its DLLs loaded from it, so an open instance is skipped.

Windows only: on Linux a folder in use can be renamed, so the check above
would not protect a running instance (and /tmp is emptied at reboot).
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import threading

MARKER = "frameviewer_bundle.marker"
_STALE_SUFFIX = "-stale"


def _candidates(temp_dir: str, current: str | None):
    current_norm = os.path.normcase(os.path.abspath(current)) if current else None
    try:
        entries = list(os.scandir(temp_dir))
    except OSError:
        return
    for entry in entries:
        if not entry.name.startswith("_MEI"):
            continue
        try:
            if not entry.is_dir(follow_symlinks=False):
                continue
        except OSError:
            continue
        path = os.path.abspath(entry.path)
        if current_norm and os.path.normcase(path) == current_norm:
            continue
        # A previous cleanup stopped half-way: the marker may be gone already.
        if entry.name.endswith(_STALE_SUFFIX) or os.path.isfile(os.path.join(path, MARKER)):
            yield path


def remove_stale_bundles(temp_dir: str | None = None, current: str | None = None) -> int:
    """Delete stale FrameViewer bundle folders; return how many were removed."""
    temp_dir = temp_dir or tempfile.gettempdir()
    removed = 0
    for path in _candidates(temp_dir, current):
        target = path
        if not path.endswith(_STALE_SUFFIX):
            target = path + _STALE_SUFFIX
            try:
                os.rename(path, target)
            except OSError:
                continue  # in use by another FrameViewer, or no right to move it
        shutil.rmtree(target, ignore_errors=True)
        if not os.path.exists(target):
            removed += 1
    return removed


def start_background_cleanup() -> threading.Thread | None:
    """Run the cleanup in a daemon thread for the frozen Windows exe only."""
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return None
    current = getattr(sys, "_MEIPASS", None)
    if not current:
        return None  # onedir build: nothing is unpacked
    thread = threading.Thread(
        target=remove_stale_bundles,
        kwargs={"current": current},
        name="bundle-cleanup",
        daemon=True,
    )
    thread.start()
    return thread
