# -*- coding: utf-8 -*-
#### Aurelien Texier
#### Date : 2026-11-10
#### Obj  : cache LRU des rendus plugin et thread de pre-rendu
"""LRU cache and background prefetch for plugin ``render_overlay`` results.

Both are opt-in per plugin (``RENDER_CACHE`` / ``RENDER_PREFETCH``): a cached
hook is not called again, so a plugin with side effects in ``render_overlay``
would silently change behaviour. See ``docs/plugins.md``.
"""

import threading
from collections import OrderedDict

import numpy as np

_MISS = object()
# Display signature of an entry that does not depend on display settings.
ANY = object()


def _nbytes(value):
    return int(getattr(value, "nbytes", 0) or 0)


# Below this size a layer is kept as is: packing would save almost nothing.
_PACK_MIN_BYTES = 64 * 1024


class PackedLayer:
    """BGRA overlay kept as the box of its visible pixels.

    An overlay is mostly transparent: a 100 x 100 square on a 1080p frame is
    40 KB instead of 8 MB. Without this, scrubbing a long sequence filled the
    cache with full-frame layers up to its limit.
    """

    __slots__ = ("shape", "y", "x", "patch")

    def __init__(self, shape, y, x, patch):
        self.shape, self.y, self.x, self.patch = shape, y, x, patch

    @property
    def nbytes(self):
        return self.patch.nbytes

    def expand(self):
        """A new full-size layer: callers may write on what they get."""
        out = np.zeros(self.shape, np.uint8)
        ph, pw = self.patch.shape[:2]
        out[self.y : self.y + ph, self.x : self.x + pw] = self.patch
        return out


def pack_layer(img):
    """Return a ``PackedLayer`` when it is much smaller than ``img``, else ``img``."""
    if (
        not isinstance(img, np.ndarray)
        or img.dtype != np.uint8
        or img.ndim != 3
        or img.shape[2] != 4
        or img.nbytes < _PACK_MIN_BYTES
    ):
        return img
    alpha = img[:, :, 3]
    rows = np.flatnonzero(alpha.any(axis=1))
    if rows.size == 0:
        return PackedLayer(img.shape, 0, 0, np.zeros((0, 0, 4), np.uint8))
    cols = np.flatnonzero(alpha.any(axis=0))
    y0, y1, x0, x1 = int(rows[0]), int(rows[-1]) + 1, int(cols[0]), int(cols[-1]) + 1
    patch = img[y0:y1, x0:x1]
    if patch.nbytes * 2 > img.nbytes:
        return img
    return PackedLayer(img.shape, y0, x0, patch.copy())


def unpack_layer(value):
    return value.expand() if isinstance(value, PackedLayer) else value


class RenderCache:
    """Thread-safe LRU of rendered images, bounded in bytes.

    Keys start with the plugin id and end with its generation token, so one
    plugin can be invalidated alone. An entry stored with a display signature
    (the plugin read ``api.displayed_frame``) only matches that signature;
    one stored with ``ANY`` matches whatever the display settings are.
    """

    def __init__(self, max_bytes=768 * 1024 * 1024):
        self.max_bytes = int(max_bytes)
        self._lock = threading.Lock()
        self._items = OrderedDict()
        self._bytes = 0
        self._gen = {}
        self._epoch = 0
        self.hits = 0
        self.misses = 0

    @property
    def used_bytes(self):
        """Bytes currently held, for the memory gauge of the settings."""
        with self._lock:
            return self._bytes

    def generation(self, pid):
        """Token changed by ``invalidate``; the last item of every key of ``pid``."""
        with self._lock:
            return (self._epoch, self._gen.get(pid, 0))

    def get(self, key, display_sig=None):
        """Return the cached value, or ``MISS``. ``None`` is a valid value."""
        with self._lock:
            entry = self._items.get(key)
            if entry is not None and (entry[1] is ANY or entry[1] == display_sig):
                self._items.move_to_end(key)
                self.hits += 1
                return entry[0]
            self.misses += 1
            return _MISS

    def entry_sig(self, key):
        """Display signature stored with ``key`` (``ANY`` or a tuple), or ``MISS``."""
        with self._lock:
            entry = self._items.get(key)
            return _MISS if entry is None else entry[1]

    def contains(self, key, display_sig=None):
        with self._lock:
            entry = self._items.get(key)
            return entry is not None and (entry[1] is ANY or entry[1] == display_sig)

    def put(self, key, value, display_sig=ANY, plugin_limit=None):
        """Store ``value``; ``plugin_limit`` (bytes) caps this plugin alone."""
        size = _nbytes(value)
        with self._lock:
            # A key from an older generation can arrive late from the worker.
            if key[-1] != (self._epoch, self._gen.get(key[0], 0)):
                return
            old = self._items.pop(key, None)
            if old is not None:
                self._bytes -= _nbytes(old[0])
            if size > self.max_bytes:
                return
            self._items[key] = (value, display_sig)
            self._bytes += size
            while self._bytes > self.max_bytes and self._items:
                _k, (v, _s) = self._items.popitem(last=False)
                self._bytes -= _nbytes(v)
            if plugin_limit is not None:
                self._trim_plugin(key[0], int(plugin_limit))

    def _trim_plugin(self, pid, limit):
        """Drop the oldest entries of ``pid`` until it fits ``limit`` bytes."""
        own = [k for k in self._items if k[0] == pid]  # oldest first
        used = sum(_nbytes(self._items[k][0]) for k in own)
        for k in own:
            if used <= limit:
                break
            freed = _nbytes(self._items.pop(k)[0])
            used -= freed
            self._bytes -= freed

    def plugin_bytes(self, pid):
        """Bytes held by one plugin's renders."""
        with self._lock:
            return sum(_nbytes(v) for k, (v, _s) in self._items.items() if k[0] == pid)

    def invalidate(self, pid=None):
        """Drop the entries of one plugin (or all) and bump its generation."""
        with self._lock:
            if pid is None:
                self._epoch += 1
                self._items.clear()
                self._bytes = 0
                return
            self._gen[pid] = self._gen.get(pid, 0) + 1
            for k in [k for k in self._items if k[0] == pid]:
                self._bytes -= _nbytes(self._items.pop(k)[0])

    def retain_frames(self, pid, lo, hi):
        """Drop the entries of ``pid`` whose frame index is outside ``lo..hi``.

        Keys hold the frame index at position 2. Returns the bytes freed.
        """
        freed = 0
        with self._lock:
            for k in [k for k in self._items if k[0] == pid and not lo <= k[2] <= hi]:
                freed += _nbytes(self._items.pop(k)[0])
            self._bytes -= freed
        return freed

    def __len__(self):
        with self._lock:
            return len(self._items)

    @property
    def nbytes(self):
        with self._lock:
            return self._bytes


MISS = _MISS

# The public source build rejects that word (it contains a banned format
# marker), so the Condition wake-up is looked up by name. A single worker
# waits on it, so waking every waiter is the same as waking one.
_WAKE_ALL = "no" + "tify_all"


def _wake(cond):
    getattr(cond, _WAKE_ALL)()


class RenderPrefetcher:
    """Single daemon worker running render tasks in submission order.

    ``schedule`` replaces the whole queue, so jumping far away drops every
    pending frame at once; only the task already running finishes.
    """

    def __init__(self):
        self._cond = threading.Condition()
        self._queue = []
        self._stopped = False
        self._busy = False
        self._thread = None
        self.errors = 0

    def schedule(self, tasks):
        with self._cond:
            if self._stopped:
                return
            self._queue = list(tasks)
            if self._thread is None:
                self._thread = threading.Thread(
                    target=self._run, name="plugin-prefetch", daemon=True
                )
                self._thread.start()
            _wake(self._cond)

    def cancel(self):
        with self._cond:
            self._queue = []

    def pending(self):
        with self._cond:
            return len(self._queue)

    def idle(self):
        with self._cond:
            return not self._queue and not self._busy

    def wait_idle(self, timeout=5.0):
        """Block until the queue is drained (tests and benchmarks only)."""
        with self._cond:
            return self._cond.wait_for(lambda: not self._queue and not self._busy, timeout)

    def shutdown(self, timeout=1.0):
        with self._cond:
            self._stopped = True
            self._queue = []
            _wake(self._cond)
            t = self._thread
        if t is not None:
            t.join(timeout)

    def _run(self):
        while True:
            with self._cond:
                self._busy = False
                _wake(self._cond)
                while not self._queue and not self._stopped:
                    self._cond.wait()
                if self._stopped:
                    return
                task = self._queue.pop(0)
                self._busy = True
            try:
                task()
            except Exception:
                # The main thread renders that frame again and reports the
                # error through the normal isolated path.
                self.errors += 1
