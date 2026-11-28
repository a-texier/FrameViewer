# -*- coding: utf-8 -*-
#### Aurelien Texier
#### Date : 2026-10-11
#### Obj  : lecture d'images (chemins unicode, reprise reseau), tri naturel, durees
"""Unicode-safe image I/O, natural sorting, and duration formatting."""

import os
import re
import threading
import time

import cv2
import numpy as np

from frameviewer.core.constants import IMAGE_EXTS

# Pauses between attempts after an OSError. They only absorb a blip: the reads
# run on the UI thread, so the budget stays around half a second. A longer
# network drop (SMB drive or UNC path) is handled by marking the source
# unavailable and probing it from a worker thread (ui/source_watch.py).
RETRY_DELAYS = (0.05, 0.15, 0.3)


class SourceUnavailableError(OSError):
    """The media stayed unreadable after the bounded retries."""


class RetryPolicy:
    """Retry an I/O call on OSError with a short, bounded backoff.

    After a failure that outlived every retry the policy is ``failing``: the
    next calls make a single attempt without sleeping, so a source that is
    still offline does not freeze the UI on every frame. The first success
    restores the full backoff.
    """

    def __init__(self, delays=RETRY_DELAYS, sleep=time.sleep):
        self.delays = tuple(delays)
        self._sleep = sleep
        self.failing = False

    def call(self, fn, reset=None, permanent=None):
        """Return ``fn()``, retrying on OSError.

        ``reset`` runs before each new attempt (drop a stale handle).
        ``permanent(exc)`` returning True re-raises ``exc`` at once, for
        errors that a retry cannot fix (a file that is really missing).
        Persistent failures raise ``SourceUnavailableError``.
        """
        delays = () if self.failing else self.delays
        attempt = 0
        while True:
            try:
                result = fn()
            except SourceUnavailableError:
                raise
            except OSError as exc:
                if permanent is not None and permanent(exc):
                    raise
                if attempt >= len(delays):
                    self.failing = True
                    raise SourceUnavailableError(f"Source inaccessible : {exc}") from exc
                if reset is not None:
                    reset()
                self._sleep(delays[attempt])
                attempt += 1
                continue
            self.failing = False
            return result


class ReopeningFile:
    """Binary file read by offset that reopens itself after an OSError.

    A handle on a network share becomes invalid when the connection drops
    (``OSError: [Errno 22] Invalid argument`` on Windows) and stays invalid
    after the share comes back, so each retry opens a fresh handle. The lock
    keeps seek+read atomic between the UI thread and the prefetch thread.
    """

    def __init__(self, path, handle=None, policy=None):
        self.path = path
        self._f = handle if handle is not None else open(path, "rb")
        self.policy = policy or RetryPolicy()
        self._lock = threading.Lock()

    def read_at(self, offset, size):
        with self._lock:
            return self.policy.call(lambda: self._read_at(offset, size), reset=self._drop)

    def _read_at(self, offset, size):
        if self._f is None:
            self._f = open(self.path, "rb")
        self._f.seek(offset)
        return self._f.read(size)

    def reopen(self):
        """Open a fresh handle now; raise OSError while the file is unreachable."""
        with self._lock:
            self._drop()
            self._f = open(self.path, "rb")
            self.policy.failing = False

    def _drop(self):
        f, self._f = self._f, None
        if f is not None:
            try:
                f.close()
            except OSError:
                pass

    def close(self):
        with self._lock:
            self._drop()


def folder_reachable(path):
    """True when the folder holding ``path`` answers.

    An error on a file whose folder answers is about that file (missing,
    locked, corrupt) and a retry will not fix it; an unreachable folder means
    the drive letter or UNC share itself dropped.
    """
    return os.path.isdir(os.path.dirname(os.path.abspath(path)))


def read_file_bytes(path, policy):
    """Whole file as a uint8 array, retried through ``policy``.

    Return ``None`` for a file that is really missing or unreadable while its
    folder answers; raise ``SourceUnavailableError`` when the folder itself
    stays unreachable (network share down).
    """
    try:
        return policy.call(
            lambda: np.fromfile(path, dtype=np.uint8),
            permanent=lambda _exc: folder_reachable(path),
        )
    except SourceUnavailableError:
        raise
    except OSError:
        return None


def dirent_image_path(entry):
    """Return an image path for an ``os.DirEntry``, otherwise ``None``.

    Normal files are classified from the name extension without a stat call.
    This keeps large and remote directory scans cheap. Only an extensionless
    symbolic link requires resolving its target.
    """
    ext = os.path.splitext(entry.name)[1].lower()
    if ext in IMAGE_EXTS:
        return entry.path
    if ext == "":
        try:
            if (
                entry.is_symlink()
                and os.path.splitext(os.path.realpath(entry.path))[1].lower() in IMAGE_EXTS
            ):
                return entry.path
        except OSError:
            return None
    return None


def list_images(folder):
    """List folder images in natural order with one ``os.scandir`` pass.

    Names with extensions require no per-file stat call. Symbolic links,
    including extensionless links, are supported. Return an empty list when
    the directory cannot be read.
    """
    out = []
    try:
        with os.scandir(folder) as it:
            for e in it:
                p = dirent_image_path(e)
                if p:
                    out.append(p)
    except OSError:
        return []
    return natural_sort(out)


def list_files(folder, exts):
    """List files whose lowercase extension belongs to ``exts``.

    The result is naturally sorted and produced without per-file stat calls.
    Return an empty list when the directory cannot be read.
    """
    out = []
    try:
        with os.scandir(folder) as it:
            for e in it:
                if os.path.splitext(e.name)[1].lower() in exts:
                    out.append(e.path)
    except OSError:
        return []
    return natural_sort(out)


def imread_unicode(path, flags=cv2.IMREAD_COLOR):
    """Read an image from a Unicode Windows path."""
    try:
        data = np.fromfile(path, dtype=np.uint8)
        if data.size == 0:
            return None
        return cv2.imdecode(data, flags)
    except Exception:
        return None


def imwrite_unicode(path, img):
    """Write an image to a Unicode path through encode-and-tofile."""
    ext = os.path.splitext(path)[1] or ".png"
    try:
        ok, buf = cv2.imencode(ext, img)
        if not ok:
            return False
        buf.tofile(path)
        return True
    except Exception:
        return False


def natural_key(s):
    name = os.path.basename(s)
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", name)]


def natural_sort(lst):
    return sorted(lst, key=natural_key)


def fmt_time(sec):
    sec = max(0.0, float(sec))
    m = int(sec // 60)
    s = int(sec % 60)
    return f"{m:02d}:{s:02d}"
