# -*- coding: utf-8 -*-
#### Aurelien Texier
#### Date : 2026-10-11
#### Obj  : decouverte, chargement, appel, cache et pre-rendu des plugins
"""Discover and load adjacent or user-specific FrameViewer plugins.

Each package exposes ``PLUGIN = <FrameViewerPlugin subclass>`` from its
``plugin.py`` module. Plugin code runs in the application process and must be
trusted; this is not a security sandbox. Imports and hook calls are isolated
individually so one failing plugin is disabled without stopping the app or
other overlays.
"""

import collections
import contextlib
import os
import re
import sys
import threading
import traceback
import types

from frameviewer.plugins import manifest as _manifest
from frameviewer.plugins.api import PluginAPI
from frameviewer.plugins.render_cache import (
    ANY,
    MISS,
    RenderCache,
    RenderPrefetcher,
    pack_layer,
    unpack_layer,
)

RENDER_MODES = ("overlay", "frame")

PLUGIN_FOLDER_PREFIX = "plugins_"
PLUGIN_MODULE_FILE = "plugin.py"

# A leading [tag] identifies the plugin in captured output.
LOG_LEVELS = ("info", "ok", "warn", "error")
_TAG_RE = re.compile(r"^\s*\[([^\]]+)\]\s*")
# Error-like words promote captured output to the error level.
_ERR_RE = re.compile(r"ERREUR|EXCEPTION|Traceback|echec|échec|failed|Error", re.I)


def _now_hms():
    import time

    return time.strftime("%H:%M:%S")


# The console keeps this many records; older ones are dropped and the console
# says how many it lost instead of hiding the gap.
LOG_MAX_RECORDS = 5000


def _is_plugin_file(path):
    """True when ``path`` lives under one of the plugin roots."""
    path = os.path.normcase(os.path.abspath(path))
    for root in plugins_roots():
        base = os.path.normcase(os.path.abspath(root)) + os.sep
        if path.startswith(base):
            return True
    return False


def _purge_sibling_modules(folder):
    """Remove loaded sibling helpers so reloads always use current source.

    Only modules loaded from a plugin folder are dropped: a helper named like
    a stdlib or app module (json.py, utils.py...) must never evict the real
    one for the whole application.
    """
    base = os.path.normcase(os.path.abspath(folder)) + os.sep
    try:
        local = {
            os.path.splitext(f)[0]
            for f in os.listdir(folder)
            if f.endswith(".py") and f != PLUGIN_MODULE_FILE
        }
    except OSError:
        local = set()
    for name in list(sys.modules):
        fp = getattr(sys.modules.get(name), "__file__", None)
        if not fp:
            continue
        if os.path.normcase(os.path.abspath(fp)).startswith(base):
            del sys.modules[name]
        elif name in local and _is_plugin_file(fp):
            # Same helper name in another plugin package (demo_utils.py...).
            del sys.modules[name]


def _as_bgr_frame(img, w, h):
    """Normalize a frame-mode result to a contiguous BGR uint8 ``(h, w, 3)``.

    Accepts a QImage or an ndarray (gray, BGR, BGRA). A size mismatch is
    resized so clicks and ROI keep matching image coordinates.
    """
    import cv2
    import numpy as np

    if img is None:
        return None
    if not isinstance(img, np.ndarray):
        img = _qimage_to_bgr(img)
        if img is None:
            return None
    if img.dtype != np.uint8:
        img = np.clip(img, 0, 255).astype(np.uint8)
    if img.ndim == 2:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    elif img.ndim != 3 or img.shape[2] not in (3, 4):
        return None
    elif img.shape[2] == 4:
        img = img[:, :, :3]
    if img.shape[1] != w or img.shape[0] != h:
        img = cv2.resize(img, (w, h), interpolation=cv2.INTER_AREA)
    return np.ascontiguousarray(img)


def _qimage_to_bgr(qimg):
    try:
        from PySide6 import QtGui
    except ImportError:
        return None
    import numpy as np

    if not isinstance(qimg, QtGui.QImage) or qimg.isNull():
        return None
    q = qimg.convertToFormat(QtGui.QImage.Format_BGR888)
    w, h, bpl = q.width(), q.height(), q.bytesPerLine()
    buf = np.frombuffer(q.constBits(), np.uint8, count=bpl * h).reshape(h, bpl)
    return buf[:, : w * 3].reshape(h, w, 3).copy()


class _PrefetchAPI(PluginAPI):
    """API given to renders run by the prefetch worker.

    Frames come from the display snapshot taken on the UI thread; calls that
    would touch Qt are refused or ignored.
    """

    def __init__(self, mw, plugin_dir, plugin_id, contract, view_key, snapshot):
        super().__init__(mw, plugin_dir, plugin_id, contract=contract, view_key=view_key)
        self._snap = snapshot
        self.display_sig = None
        # A frame the second reader could not provide: the render is unusable.
        self.read_failed = False

    def current_frame_index(self):
        return self._snap.cur

    def raw_frame(self, idx=None):
        frame = self._snap.read_raw(self._snap.cur if idx is None else int(idx))
        if frame is None:
            self.read_failed = True
        return frame

    def displayed_frame(self, idx=None):
        self.used_display = True
        i = self._snap.cur if idx is None else int(idx)
        raw = self.raw_frame(i)
        if raw is None:
            return None
        frame, self.display_sig = self._snap.process(raw, i)
        return frame

    def image_size(self):
        return self._snap.image_size

    def status(self, msg, timeout=3000):
        pass

    def request_repaint(self):
        pass

    def add_dock(self, widget, title, area="right"):
        raise RuntimeError("add_dock n'est pas disponible dans un rendu precharge")

    def map_csv_columns(self, *args, **kwargs):
        raise RuntimeError("map_csv_columns n'est pas disponible dans un rendu precharge")

    def go_to_frame(self, idx):
        raise RuntimeError("go_to_frame n'est pas disponible dans un rendu precharge")

    def set_setting(self, key, value):
        raise RuntimeError("set_setting n'est pas disponible dans un rendu precharge")

    def refresh_elements(self):
        pass

    def log(self, msg, level="info"):
        """Same as ``PluginAPI.log``, tagged as coming from a pre-render."""
        lineno = src = None
        try:
            f = sys._getframe(1)
            lineno = f.f_lineno
            src = os.path.basename(f.f_code.co_filename)
        except (AttributeError, ValueError):
            pass
        self._mw._plugin_loader.log(
            str(msg),
            level=level,
            pid=self._plugin_id,
            lineno=lineno,
            src=src,
            origin=ORIGIN_PREFETCH,
        )


# Where a record comes from, shown by the console next to the plugin name.
ORIGIN_PREFETCH = "pre-rendu"


class _ThreadStream:
    """Stand-in for ``sys.stdout`` / ``sys.stderr`` that routes per thread.

    A plugin call captures its prints by setting a tee for its own thread
    only. Swapping ``sys.stdout`` itself would also grab the prints of the
    other thread (UI vs pre-render), and the two restores could cross and
    leave a dead tee installed for good.
    """

    def __init__(self, original):
        self.original = original  # None in a windowed exe without console
        self._local = threading.local()

    def swap(self, tee):
        """Install ``tee`` for the current thread; return the previous one."""
        prev = getattr(self._local, "tee", None)
        self._local.tee = tee
        return prev

    def _target(self):
        return getattr(self._local, "tee", None) or self.original

    def write(self, s):
        target = self._target()
        if target is None:
            return len(s)
        return target.write(s)

    def flush(self):
        target = self._target()
        if target is not None:
            target.flush()

    def isatty(self):
        return False

    def __getattr__(self, name):
        # encoding, errors, fileno... of the real stream.
        if self.original is None:
            raise AttributeError(name)
        return getattr(self.original, name)


def _routed_stream(name):
    """``sys.<name>`` wrapped once in a _ThreadStream."""
    stream = getattr(sys, name)
    if not isinstance(stream, _ThreadStream):
        stream = _ThreadStream(stream)
        setattr(sys, name, stream)
    return stream


class _StreamTee:
    """Tee complete output lines to the plugin log and an optional stream."""

    def __init__(self, prefix, tag, sink, original):
        self._prefix = prefix
        self._tag = tag
        self._sink = sink  # callable(str)
        self._original = original  # Original stream or None.
        self._buf = ""

    def write(self, s):
        if self._original is not None:
            try:
                self._original.write(s)
            except Exception:
                pass
        self._buf += s
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            if line.strip():
                self._sink(f"{self._prefix} {self._tag}{line}")
        return len(s)

    def flush(self):
        if self._original is not None:
            try:
                self._original.flush()
            except Exception:
                pass

    def close(self):
        if self._buf.strip():
            self._sink(f"{self._prefix} {self._tag}{self._buf}")
        self._buf = ""

    def isatty(self):
        return False


def environment_report(modules=("numpy", "cv2", "pandas", "polars", "PySide6")):
    """Report the executable, frozen state, and actual module locations."""
    import importlib

    lines = []
    lines.append(f"Python       : {sys.version.split()[0]}")
    lines.append(f"Executable   : {sys.executable}")
    lines.append(f"Frozen (exe) : {getattr(sys, 'frozen', False)}")
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        lines.append(f"_MEIPASS     : {meipass}")
    lines.append("")
    lines.append("Modules (version + fichier reellement charge) :")
    for name in modules:
        try:
            m = importlib.import_module(name)
            ver = getattr(m, "__version__", "?")
            loc = getattr(m, "__file__", "?")
            lines.append(f"  {name:<9} v{ver}")
            lines.append(f"            {loc}")
        except Exception as e:
            lines.append(f"  {name:<9} NON IMPORTABLE : {e}")
    lines.append("")
    lines.append("site-packages externes sur sys.path :")
    ext = [p for p in sys.path if "site-packages" in p.replace("\\", "/").lower()]
    if ext:
        for p in ext:
            lines.append(f"  [{'ok' if os.path.isdir(p) else 'ABSENT'}] {p}")
    else:
        lines.append("  (aucun -- aucune lib externe branchee via add_site_packages)")
    return "\n".join(lines)


def _alpha_stack(base, top):
    """Alpha-stack two BGRA overlays, clipping to common dimensions."""
    import numpy as np

    h = min(base.shape[0], top.shape[0])
    w = min(base.shape[1], top.shape[1])
    if h <= 0 or w <= 0:
        return base
    out = base.copy()
    b = out[:h, :w].astype(np.float32)
    t = top[:h, :w].astype(np.float32)
    ta = t[:, :, 3:4] / 255.0
    ba = b[:, :, 3:4] / 255.0
    oa = ta + ba * (1.0 - ta)
    rgb = t[:, :, :3] * ta + b[:, :, :3] * ba * (1.0 - ta)
    safe = np.where(oa > 0, oa, 1.0)
    out[:h, :w, :3] = np.clip(rgb / safe, 0, 255).astype(np.uint8)
    out[:h, :w, 3:4] = np.clip(oa * 255.0, 0, 255).astype(np.uint8)
    return out


def plugins_root():
    """Return the application plugin directory in source or frozen mode."""
    if getattr(sys, "frozen", False):
        base = os.path.dirname(sys.executable)
    else:
        base = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base, "plugins")


def user_config_dir():
    """Return and create the platform-standard per-user configuration path."""
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    elif sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Application Support")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    d = os.path.join(base, "FrameViewer")
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        pass
    return d


def user_plugins_dir():
    """Return and create the per-user plugin directory."""
    d = os.path.join(user_config_dir(), "plugins")
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        pass
    return d


def plugins_roots():
    """Return plugin search roots in priority order; first duplicate wins."""
    return [plugins_root(), user_plugins_dir()]


class LoadedPlugin:
    def __init__(self, plugin_id, folder):
        self.plugin_id = plugin_id
        self.folder = folder
        self.instance = None
        self.enabled = False
        self.error = None
        self.manifest = _manifest.load(folder)  # Version-two input contract.
        self.last_run = None  # Last execution time.
        self.element_keys = {}  # Overlay element key bindings.
        self.element_parents = {}  # {child key: parent key} of nested overlay elements.
        # Serializes input binding + render between the UI and prefetch threads.
        self.render_lock = threading.RLock()

    @property
    def kind(self):
        return self.manifest.get("kind", "code")

    @property
    def name(self):
        return self.instance.name if self.instance is not None else self.plugin_id

    @property
    def group(self):
        """Display group from the manifest, "" for a standalone plugin."""
        return self.manifest.get("group", "")


class PluginLoader:
    """Own plugin discovery, execution, state, and error isolation."""

    def __init__(self, mw):
        self._mw = mw
        self.plugins = []  # [LoadedPlugin, ...]
        # [{seq,ts,pid,level,lineno,src,origin,text}, ...]. ``seq`` only grows,
        # so the console asks "everything after N" and still works once the
        # deque is full. The lock: the pre-render thread logs too.
        self._log_records = collections.deque(maxlen=LOG_MAX_RECORDS)
        self._log_lock = threading.Lock()
        self._log_seq = 0
        self._log_cleared_seq = 0  # newest seq wiped by clear_log
        # Records evicted because the deque was full, for the console.
        self._log_dropped = 0
        # Prefetch errors already reported with a full traceback, per plugin.
        self._prefetch_errors = {}
        self._scanned = False  # discover_and_load already ran once
        # Enabled identifiers survive reloads and are restored before discovery.
        self._enabled_ids = set()
        self.render_cache = RenderCache()
        # Global switch (settings) on top of the per-plugin RENDER_CACHE flag.
        self.render_cache_enabled = True
        # "plugin": RENDER_PREFETCH_BEFORE / _AFTER and RENDER_CACHE_MB of each
        # plugin win over the settings; "app": the settings apply to all.
        self.render_policy = "plugin"
        self._prefetcher = None

    def log(self, msg, level="info", pid=None, lineno=None, src=None, origin=None):
        """Append a structured log record and infer missing metadata.

        Safe from any thread. A leading ``[plugin_id]`` in ``msg`` sets the
        plugin when ``pid`` is not given.
        """
        text = str(msg)
        if pid is None:
            m = _TAG_RE.match(text)
            if m:
                pid = m.group(1)
                text = text[m.end() :]
        # A wrong level (api.log(msg, data) is an easy slip) must not reach the
        # console, which looks it up in a dict and would fail on every reopen.
        if not isinstance(level, str) or level not in LOG_LEVELS:
            text = f"{text} (niveau invalide : {level!r:.80}, attendu {'/'.join(LOG_LEVELS)})"
            level = "warn"
        if level == "info" and _ERR_RE.search(text):
            level = "error"
        record = {
            "ts": _now_hms(),
            "pid": pid,
            "level": level,
            "lineno": lineno,
            "src": src,
            "origin": origin,
            "text": text,
        }
        with self._log_lock:
            self._log_seq += 1
            record["seq"] = self._log_seq
            if len(self._log_records) == self._log_records.maxlen:
                self._log_dropped += 1
            self._log_records.append(record)

    def log_lines(self, pid=None):
        """Plain-text log lines (all, or one plugin's) for copy and save."""
        out = []
        for r in self.log_records():
            if pid is not None and r.get("pid") != pid:
                continue
            tag = f"[{r['pid']}] " if r.get("pid") else ""
            origin = f"[{r['origin']}] " if r.get("origin") else ""
            if r.get("lineno"):
                loc = f"{r['src']}:{r['lineno']}" if r.get("src") else f"L{r['lineno']}"
                ln = f"[{loc}] "
            else:
                ln = ""
            out.append(f"{r['ts']}  {tag}{origin}{ln}- {r['text']}")
        return out

    def log_records(self):
        """Return a copy of the structured records, oldest first."""
        with self._log_lock:
            return list(self._log_records)

    def log_seq(self):
        """Sequence number of the newest record (0 when nothing was logged)."""
        return self._log_seq

    def log_since(self, seq):
        """Records newer than ``seq``, oldest first, and how many were lost.

        ``lost`` counts records newer than ``seq`` that the bounded journal
        already dropped: the caller must say so rather than skip them.
        """
        with self._log_lock:
            if seq >= self._log_seq:
                return [], 0
            new = []
            for r in reversed(self._log_records):
                if r["seq"] <= seq:
                    break
                new.append(r)
            first = new[-1]["seq"] if new else self._log_seq + 1
            # Records wiped by "Effacer" were not lost, they were cleared.
            start = max(seq, self._log_cleared_seq)
        new.reverse()
        return new, max(0, first - start - 1)

    def log_count(self):
        """Number of records currently held (at most LOG_MAX_RECORDS)."""
        return len(self._log_records)

    def log_dropped(self):
        """Records evicted since start (or the last clear) by the size bound."""
        return self._log_dropped

    def clear_log(self):
        """Empty the journal. Sequence numbers keep growing."""
        with self._log_lock:
            self._log_records.clear()
            self._log_dropped = 0
            self._log_cleared_seq = self._log_seq

    @contextlib.contextmanager
    def _capture(self, prefix, origin=None):
        """Capture this thread's stdout/stderr during a plugin call.

        Only the calling thread is redirected (see _ThreadStream): a print
        from the pre-render thread never lands in another plugin's log.
        """
        out_stream = _routed_stream("stdout")
        err_stream = _routed_stream("stderr")
        out = _StreamTee(
            prefix,
            "",
            lambda s: self.log(s, level="info", origin=origin),
            out_stream.original,
        )
        err = _StreamTee(
            prefix,
            "",
            lambda s: self.log(s, level="error", origin=origin),
            err_stream.original,
        )
        prev_out = out_stream.swap(out)
        prev_err = err_stream.swap(err)
        try:
            yield
        finally:
            out.close()
            err.close()
            out_stream.swap(prev_out)
            err_stream.swap(prev_err)

    def discover_and_load(self):
        """Scan the plugin roots and load every ``plugins_*/plugin.py``.

        Ends with one summary line: loaded, failed, and, after the first
        scan, which plugins appeared or disappeared since the previous one.
        """
        self.cancel_prefetch()
        self.render_cache.invalidate()
        before = {lp.plugin_id for lp in self.plugins} if self._scanned else None
        self.plugins = []
        seen = set()  # Loaded identifiers; the first search root wins.
        for root in plugins_roots():
            if not os.path.isdir(root):
                continue
            for entry in sorted(os.listdir(root)):
                folder = os.path.join(root, entry)
                if not os.path.isdir(folder) or not entry.startswith(PLUGIN_FOLDER_PREFIX):
                    continue
                mod_path = os.path.join(folder, PLUGIN_MODULE_FILE)
                if not os.path.isfile(mod_path):
                    self.log(
                        f"Dossier {folder} ignore : pas de {PLUGIN_MODULE_FILE}.", level="warn"
                    )
                    continue
                plugin_id = entry[len(PLUGIN_FOLDER_PREFIX) :] or entry
                if plugin_id in seen:
                    self.log(f"[{plugin_id}] doublon ignore ({folder}).", level="warn")
                    continue
                seen.add(plugin_id)
                lp = LoadedPlugin(plugin_id, folder)
                self.plugins.append(lp)
                self._load_one(lp, mod_path)
        self._scanned = True
        if not self.plugins:
            self.log("Aucun plugin decouvert dans : " + ", ".join(plugins_roots()))
            return
        failed = any(lp.instance is None for lp in self.plugins)
        self.log(self._scan_summary(before), level="warn" if failed else "ok")

    def _scan_summary(self, before):
        """One line: counts, then new and removed plugins since ``before``."""
        failed = [lp.plugin_id for lp in self.plugins if lp.instance is None]
        parts = [f"Plugins : {len(self.plugins) - len(failed)} charge(s)"]
        parts.append(f"{len(failed)} en erreur" + (f" ({', '.join(failed)})" if failed else ""))
        if before is not None:
            now = {lp.plugin_id for lp in self.plugins}
            added = sorted(now - before)
            removed = sorted(before - now)
            parts.append("nouveaux : " + (", ".join(added) if added else "aucun"))
            parts.append("retires : " + (", ".join(removed) if removed else "aucun"))
        return ", ".join(parts) + "."

    def _load_one(self, lp, mod_path):
        self.render_cache.invalidate(lp.plugin_id)
        try:
            with open(mod_path, "r", encoding="utf-8") as f:
                src = f.read()
            mod_name = f"frameviewer_plugin_{lp.plugin_id}"
            module = types.ModuleType(mod_name)
            module.__file__ = mod_path
            # Compile directly from source. Timestamp-granularity issues in the
            # bytecode cache otherwise make rapid save/reload cycles stale.
            code = compile(src, mod_path, "exec")
            api = PluginAPI(self._mw, lp.folder, lp.plugin_id)
            # Temporarily prepend the package directory so plugin.py can import
            # sibling helpers, after purging stale sibling modules.
            _purge_sibling_modules(lp.folder)
            sys.path.insert(0, lp.folder)
            try:
                with self._capture(f"[{lp.plugin_id}]"):
                    exec(code, module.__dict__)
                    cls = module.__dict__.get("PLUGIN")
                    if cls is None:
                        raise ImportError(f"{mod_path} : pas d'attribut PLUGIN = <classe>")
                    instance = cls()  # Some plugins import dependencies here.
                    instance.on_load(api)
            finally:
                try:
                    sys.path.remove(lp.folder)
                except ValueError:
                    pass
            lp.instance = instance
            self._sync_element_keymap(lp, api)
            # A plugin is active only when its identifier was explicitly enabled.
            lp.enabled = lp.plugin_id in self._enabled_ids
            lp.error = None
            state = "actif" if lp.enabled else "inactif"
            self.log(f"[{lp.plugin_id}] charge ({state}).")
        except (Exception, SystemExit):
            lp.error = traceback.format_exc()
            lp.enabled = False
            self.log(f"[{lp.plugin_id}] ERREUR au chargement :\n{lp.error}")

    def _unload_one(self, lp):
        """``on_unload`` of one loaded plugin, its renders and its dock dropped.

        The dock built by the old instance is closed too: its widgets call
        that old instance, and keeping it would make "Ouvrir le panneau" show
        a panel that no longer drives the plugin.
        """
        discard_dock = getattr(self._mw, "_discard_plugin_dock", None)
        if discard_dock is not None:
            discard_dock(lp.plugin_id)
        self._prefetch_errors.pop(lp.plugin_id, None)
        if lp.instance is not None:
            # on_load ran for every loaded plugin, enabled or not: on_unload
            # too, so a thread started in on_load is always stopped.
            api = PluginAPI(self._mw, lp.folder, lp.plugin_id)
            try:
                with self._capture(f"[{lp.plugin_id}]"):
                    lp.instance.on_unload(api)
            except Exception:
                self.log(f"[{lp.plugin_id}] ERREUR dans on_unload :\n{traceback.format_exc()}")
        self.render_cache.invalidate(lp.plugin_id)

    def unload_all(self):
        """Call ``on_unload`` of every loaded plugin and drop their renders.

        Used before a reload, and when the window is destroyed in background
        mode: a plugin thread would otherwise outlive its window.
        """
        self.cancel_prefetch()
        for lp in self.plugins:
            self._unload_one(lp)
        self.render_cache.invalidate()

    def reload_all(self):
        """Unload everything, then rediscover the plugin folders from disk.

        New folders are picked up and removed ones dropped; the log ends with
        a summary line naming both.
        """
        self.log("Rechargement de tous les plugins (relecture des dossiers)...")
        self.unload_all()
        self._mw._plugin_menu_actions = []
        self.discover_and_load()

    def reload_plugin(self, plugin_id):
        """Reload one plugin from disk: ``on_unload``, new code, ``on_load``.

        The same LoadedPlugin object is kept, so the cards holding it stay
        valid. Returns it, or None when the plugin is unknown or its folder
        is gone (logged as an error: "Actualiser" rereads the folders).
        """
        lp = self.find(plugin_id)
        if lp is None:
            self.log(
                f"[{plugin_id}] reload impossible : plugin inconnu. "
                "Clique Actualiser pour relire les dossiers de plugins.",
                level="error",
            )
            return None
        mod_path = os.path.join(lp.folder, PLUGIN_MODULE_FILE)
        if not os.path.isfile(mod_path):
            self.log(
                f"[{plugin_id}] reload impossible : {mod_path} introuvable. "
                "Clique Actualiser pour relire les dossiers de plugins.",
                level="error",
            )
            return None
        self.log(f"[{plugin_id}] rechargement de {mod_path}")
        # The pre-render queue may hold tasks bound to the old instance.
        self.cancel_prefetch()
        with lp.render_lock:
            self._unload_one(lp)
            lp.instance = None
            lp.manifest = _manifest.load(lp.folder)
            lp.last_run = None
            self._load_one(lp, mod_path)
        return lp

    def set_enabled(self, plugin_id, enabled):
        if enabled:
            self._enabled_ids.add(plugin_id)
        else:
            self._enabled_ids.discard(plugin_id)
        for lp in self.plugins:
            if lp.plugin_id == plugin_id and lp.instance is not None:
                lp.enabled = bool(enabled)
        if not enabled:
            # A disabled plugin is not drawn: its renders only hold memory.
            self.render_cache.invalidate(plugin_id)

    def enabled_ids(self):
        """Return enabled plugin identifiers for persistence."""
        return sorted(self._enabled_ids)

    def set_enabled_ids(self, ids):
        """Restore enabled identifiers before discovery at startup."""
        self._enabled_ids = set(ids or [])

    def enabled_plugins(self):
        return [lp for lp in self.plugins if lp.enabled and lp.instance is not None]

    def find(self, plugin_id):
        """Loaded plugin with this id, or None."""
        return next((lp for lp in self.plugins if lp.plugin_id == plugin_id), None)

    def sync_elements(self, lp, api):
        """Re-read the plugin overlay elements: key bindings and parent links."""
        self._sync_element_keymap(lp, api)

    def _safe_call(self, lp, method_name, *args, default=None):
        if lp.instance is None or not lp.enabled:
            return default
        try:
            fn = getattr(lp.instance, method_name, None)
            if fn is None:
                return default
            with self._capture(f"[{lp.plugin_id}]"):
                return fn(*args)
        except (Exception, SystemExit):
            lp.error = traceback.format_exc()
            lp.enabled = False
            self.log(f"[{lp.plugin_id}] ERREUR dans {method_name} -- désactivé :\n{lp.error}")
            return default

    # Aggregated hooks called by MainWindow for the active/primary view.
    def collect_overlays(self, frame_idx):
        out = []
        for lp in self.enabled_plugins():
            api = PluginAPI(self._mw, lp.folder, lp.plugin_id)
            res = self._safe_call(lp, "get_overlays", api, frame_idx, default=[])
            if res:
                out.extend(res)
        return out

    def collect_multiview_overlays(self, views_context):
        """Collect cross-view shapes from active plugins with isolated calls."""
        from frameviewer.plugins.api import FrameViewerPlugin

        out = []
        # Merge keys from every visible view so multi-view inputs do not depend
        # on which view is active.
        view_keys = [v.get("view_key") for v in (views_context or {}).get("views", [])]
        for lp in self.enabled_plugins():
            if type(lp.instance).get_multiview_overlays is FrameViewerPlugin.get_multiview_overlays:
                continue  # Hook not overridden.
            merged = self._merged_contract(lp, view_keys)
            with lp.render_lock:
                self._bind_inputs(lp, merged)
                api = PluginAPI(self._mw, lp.folder, lp.plugin_id, contract=merged)
                res = self._safe_call(lp, "get_multiview_overlays", api, views_context, default=[])
            if res:
                out.extend(res)
        return out

    def _merged_contract(self, lp, view_keys):
        """Merge plugin input paths across all supplied and active views."""
        merged = {}
        keys = [None] + [k for k in view_keys if k and k != "__none__"]
        for vk in keys:
            for contract in self._visible_contracts(lp, vk) or []:
                for name, path in contract.items():
                    if path and not merged.get(name):
                        merged[name] = path
        return merged

    def collect_patches(self, frame_idx, size):
        out = []
        for lp in self.enabled_plugins():
            api = PluginAPI(self._mw, lp.folder, lp.plugin_id)
            img = self._safe_call(lp, "render_patch", api, frame_idx, size, default=None)
            if img is not None:
                out.append(
                    {
                        "image": img,
                        "corner": getattr(lp.instance, "corner", "tr"),
                        "margin": getattr(lp.instance, "margin", 8),
                    }
                )
        return out

    def build_panel(self, lp):
        api = PluginAPI(self._mw, lp.folder, lp.plugin_id)
        return self._safe_call(lp, "build_panel", api, default=None)

    def collect_menu_actions(self, lp):
        """Return menu actions declared by one plugin."""
        api = PluginAPI(self._mw, lp.folder, lp.plugin_id)
        return self._safe_call(lp, "menu_actions", api, default=[]) or []

    def _sync_element_keymap(self, lp, api):
        """Synchronize manifest key bindings with declared overlay elements."""
        from frameviewer.plugins.api import FrameViewerPlugin, normalize_elements

        lp.element_keys = {}
        lp.element_parents = {}
        inst = lp.instance
        if inst is None or type(inst).overlay_elements is FrameViewerPlugin.overlay_elements:
            return
        # Call directly during loading because inactive plugins are skipped by
        # the normal safe-call path.
        try:
            elems = inst.overlay_elements(api) or []
        except Exception as e:
            self.log(f"[{lp.plugin_id}] overlay_elements echoue (sync touches) : {e}", level="warn")
            return
        items = normalize_elements(elems)
        keys = [key for key, _label, _parent, _color in items]
        lp.element_parents = {key: parent for key, _l, parent, _c in items if parent}
        current = dict(lp.manifest.get("element_keys") or {})
        synced = {k: current.get(k, "m") for k in keys}
        lp.element_keys = synced
        if synced != current:
            if synced:
                lp.manifest["element_keys"] = synced
            else:
                lp.manifest.pop("element_keys", None)
            try:
                _manifest.save(lp.folder, lp.manifest)
                self.log(f"[{lp.plugin_id}] element_keys synchronise -> manifest.json")
            except OSError as e:
                self.log(f"[{lp.plugin_id}] manifest non ecrit ({e})", level="warn")

    # Code-overlay model: rendering and pointer hooks.
    def _bind_inputs(self, lp, contract):
        """Bind current contract paths to same-named plugin attributes."""
        if lp.instance is None:
            return
        for inp in lp.manifest.get("inputs", []) or []:
            name = inp.get("name")
            if name:
                try:
                    setattr(lp.instance, name, contract.get(name))
                except (AttributeError, TypeError):
                    pass

    def _visible_contracts(self, lp, view_key=None):
        """Return visible input contracts for a view, or an empty contract."""
        fn = getattr(self._mw, "_visible_contracts", None)
        if fn is None:
            return [{}]
        return fn(lp.plugin_id, view_key) or []

    # Render modes, cache and prefetch of render_overlay.
    @staticmethod
    def render_mode(lp):
        mode = getattr(lp.instance, "RENDER_MODE", "overlay")
        return mode if mode in RENDER_MODES else "overlay"

    @staticmethod
    def _renders(lp):
        from frameviewer.plugins.api import FrameViewerPlugin

        inst = lp.instance
        return (
            inst is not None and type(inst).render_overlay is not FrameViewerPlugin.render_overlay
        )

    def _cacheable(self, lp):
        inst = lp.instance
        return self.render_cache_enabled and bool(
            getattr(inst, "RENDER_CACHE", False) or getattr(inst, "RENDER_PREFETCH", False)
        )

    def invalidate_render(self, plugin_id=None):
        """Drop cached renders of one plugin (or all), e.g. after a state change."""
        self.render_cache.invalidate(plugin_id)

    def _render_key(self, lp, mode, frame_idx, size, contract, view_key):
        """Everything a render depends on, as seen from the application."""
        try:
            elems = self._mw._plugin_elements(lp.plugin_id, view_key)
            elems = tuple(sorted((str(k), bool(v)) for k, v in elems.items()))
        except Exception:
            elems = ()
        ctx_fn = getattr(self._mw, "_plugin_render_context", None)
        ctx = ctx_fn() if ctx_fn is not None else ()
        return (
            lp.plugin_id,
            mode,
            int(frame_idx),
            int(size[0]),
            int(size[1]),
            view_key,
            tuple(sorted((contract or {}).items())),
            elems,
            ctx,
            self.render_cache.generation(lp.plugin_id),
        )

    @staticmethod
    def _normalize(mode, img, size):
        if mode == "frame":
            return _as_bgr_frame(img, int(size[0]), int(size[1]))
        if img is None or getattr(img, "ndim", 0) != 3 or img.shape[2] != 4:
            return None
        return img

    def _render(self, lp, frame_idx, size, contract, view_key, display_sig=None, frame_hint=None):
        """One render_overlay call for one contract, through the cache."""
        mode = self.render_mode(lp)
        key = None
        if self._cacheable(lp):
            key = self._render_key(lp, mode, frame_idx, size, contract, view_key)
            hit = self.render_cache.get(key, display_sig)
            if hit is not MISS:
                return unpack_layer(hit)
        with lp.render_lock:
            if key is not None and self.render_cache.contains(key, display_sig):
                # The prefetch worker produced it while we waited for the lock.
                return unpack_layer(self.render_cache.get(key, display_sig))
            self._bind_inputs(lp, contract)
            api = PluginAPI(
                self._mw,
                lp.folder,
                lp.plugin_id,
                contract=contract,
                view_key=view_key,
                frame_hint=frame_hint,
            )
            img = self._safe_call(lp, "render_overlay", api, frame_idx, size, default=None)
        if img is not None:
            lp.last_run = _now_hms()
        img = self._normalize(mode, img, size)
        if key is not None and lp.enabled:
            self.render_cache.put(
                key,
                pack_layer(img),
                display_sig if api.used_display else ANY,
                plugin_limit=self.cache_limit(lp),
            )
        return img

    def collect_overlay_layers(self, frame_idx, size, view_key=None, display_sig=None):
        """Return ``[(plugin, BGRA)]`` for overlay-mode plugins, per visible contract."""
        w, h = int(size[0]), int(size[1])
        if w <= 0 or h <= 0:
            return []
        out = []
        for lp in self.enabled_plugins():
            if not self._renders(lp) or self.render_mode(lp) != "overlay":
                continue
            # Invoke once with an empty contract when no input exists. Plugins
            # can return None or provide an intentional fallback.
            for contract in self._visible_contracts(lp, view_key) or [{}]:
                img = self._render(lp, frame_idx, (w, h), contract, view_key, display_sig)
                if img is not None:
                    out.append((lp, img))
        return out

    @staticmethod
    def stack_layers(images):
        """Alpha-stack BGRA layers in order, or None when there is none."""
        acc = None
        for img in images:
            acc = img if acc is None else _alpha_stack(acc, img)
        return acc

    def collect_overlay_image(self, frame_idx, size, view_key=None, display_sig=None):
        """Alpha-compose active plugin overlays for each visible contract."""
        layers = self.collect_overlay_layers(frame_idx, size, view_key, display_sig)
        return self.stack_layers([img for _lp, img in layers])

    def collect_frame_layer(self, frame_idx, size, base=None, view_key=None, display_sig=None):
        """Return ``(plugin, BGR)`` from the first frame-mode plugin with a result.

        ``base`` is the processed frame already computed by the display, handed
        to ``api.displayed_frame(frame_idx)`` instead of processing it again.
        A frame is one image, so only the first visible contract is rendered.
        """
        w, h = int(size[0]), int(size[1])
        if w <= 0 or h <= 0:
            return None, None
        hint = (int(frame_idx), base) if base is not None else None
        for lp in self.enabled_plugins():
            if not self._renders(lp) or self.render_mode(lp) != "frame":
                continue
            contract = (self._visible_contracts(lp, view_key) or [{}])[0]
            img = self._render(lp, frame_idx, (w, h), contract, view_key, display_sig, hint)
            if img is not None:
                return lp, img
        return None, None

    def _prefetch_worker(self):
        if self._prefetcher is None:
            self._prefetcher = RenderPrefetcher()
        return self._prefetcher

    def cancel_prefetch(self):
        if self._prefetcher is not None:
            self._prefetcher.cancel()

    def shutdown_prefetch(self):
        if self._prefetcher is not None:
            self._prefetcher.shutdown()
            self._prefetcher = None

    def prefetch_window(self, lp, before, after):
        """Frames ``(before, after)`` to pre-render for ``lp``.

        ``before`` / ``after`` come from the settings (capped at 50 by the
        spin boxes); with the "plugin" policy, a plugin's
        RENDER_PREFETCH_BEFORE / _AFTER replace them, with no upper cap: the
        plugin author owns that choice.
        """
        out = [int(before), int(after)]
        if self.render_policy == "plugin":
            for i, attr in enumerate(("RENDER_PREFETCH_BEFORE", "RENDER_PREFETCH_AFTER")):
                value = getattr(lp.instance, attr, None)
                if value is not None:
                    try:
                        out[i] = int(value)
                    except (TypeError, ValueError):
                        pass  # bad declaration: keep the setting
        return tuple(max(0, v) for v in out)

    def cache_limit(self, lp):
        """Own cache limit of ``lp`` in bytes, or None (shared limit only)."""
        if self.render_policy != "plugin":
            return None
        mb = getattr(lp.instance, "RENDER_CACHE_MB", None)
        try:
            return None if mb is None else max(0, int(float(mb) * 1024 * 1024))
        except (TypeError, ValueError):
            return None

    def prefetch_renders(self, center, count, n, sizes, snapshot, before=None):
        """Queue background renders of frames around ``center``.

        ``n`` frames after and ``before`` frames before (``n`` when None),
        as set in the settings; see ``prefetch_window`` for the plugin's own
        values. ``sizes`` maps a render mode to the ``(w, h)`` the display
        will ask for. Frames after the current one come first, then the ones
        before. The previous queue is dropped, which cancels a far jump's
        leftovers.
        """
        plugins = [
            lp
            for lp in self.enabled_plugins()
            if self._renders(lp)
            and getattr(lp.instance, "RENDER_PREFETCH", False)
            and self.render_cache_enabled
        ]
        windows = {
            lp.plugin_id: self.prefetch_window(lp, n if before is None else before, n)
            for lp in plugins
        }
        if not plugins or not any(b or a for b, a in windows.values()):
            self.cancel_prefetch()
            return 0
        # A pre-rendering plugin keeps only the window around the current
        # frame: after a jump from 10 to 80, the renders around 10 go away
        # instead of piling up until the cache limit (frame mode keeps full
        # images, a few MB each).
        for lp in plugins:
            b, a = windows[lp.plugin_id]
            self.render_cache.retain_frames(lp.plugin_id, center - b, center + a)
        max_b = max(b for b, _a in windows.values())
        max_a = max(a for _b, a in windows.values())
        order = [center + k for k in range(1, max_a + 1)]
        order += [center - k for k in range(1, max_b + 1)]
        order = [i for i in order if 0 <= i < count]
        tasks = []
        for i in order:
            for lp in plugins:
                b, a = windows[lp.plugin_id]
                if not center - b <= i <= center + a:
                    continue
                mode = self.render_mode(lp)
                size = sizes.get(mode)
                if not size or size[0] <= 0 or size[1] <= 0:
                    continue
                contracts = self._visible_contracts(lp) or [{}]
                if mode == "frame":
                    contracts = contracts[:1]
                for contract in contracts:
                    key = self._render_key(lp, mode, i, size, contract, None)
                    if self._prefetched(key, snapshot, i):
                        continue
                    tasks.append(self._prefetch_task(lp, mode, i, size, contract, key, snapshot))
        self._prefetch_worker().schedule(tasks)
        return len(tasks)

    def _prefetched(self, key, snapshot, frame_idx):
        """Already cached in a form the display will accept for that frame."""
        sig = self.render_cache.entry_sig(key)
        if sig is ANY:
            return True
        return sig is not MISS and sig == snapshot.predicted_sig(frame_idx)

    def _prefetch_task(self, lp, mode, frame_idx, size, contract, key, snapshot):
        def task():
            if not lp.enabled or lp.instance is None or snapshot.stale():
                return
            if self._prefetched(key, snapshot, frame_idx):
                return
            with lp.render_lock:
                if self._prefetched(key, snapshot, frame_idx):
                    return
                self._bind_inputs(lp, contract)
                api = _PrefetchAPI(self._mw, lp.folder, lp.plugin_id, contract, None, snapshot)
                try:
                    with self._capture(f"[{lp.plugin_id}]", origin=ORIGIN_PREFETCH):
                        img = lp.instance.render_overlay(api, frame_idx, size)
                except Exception:
                    self._report_prefetch_error(lp, frame_idx, traceback.format_exc())
                    return
            img = self._normalize(mode, img, size)
            # A missing frame, or display settings changed meanwhile: drop it.
            if api.read_failed or (api.used_display and snapshot.stale()):
                return
            self.render_cache.put(
                key,
                pack_layer(img),
                api.display_sig if api.used_display else ANY,
                plugin_limit=self.cache_limit(lp),
            )

        return task

    def report_uncaught(self, exc_type, exc, tb):
        """Log an exception that escaped every protected call, when a plugin
        file is in its traceback: typically a Qt slot of a plugin panel (a
        button clicked in its dock), which Qt calls outside the loader.

        Returns the plugin id, or None when no plugin file is involved.
        """
        folders = [
            (os.path.normcase(os.path.abspath(lp.folder)) + os.sep, lp.plugin_id)
            for lp in self.plugins
        ]
        pid = None
        for frame, _lineno in traceback.walk_tb(tb):
            path = os.path.normcase(os.path.abspath(frame.f_code.co_filename))
            for base, plugin_id in folders:
                if path.startswith(base):
                    pid = plugin_id  # the innermost plugin frame wins
        if pid is None:
            return None
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        self.log(
            "ERREUR non capturee dans un callback du plugin (bouton ou widget de son "
            f"panneau, timer...) :\n{text}",
            level="error",
            pid=pid,
        )
        return pid

    def _report_prefetch_error(self, lp, frame_idx, tb):
        """Log a render_overlay failure of the pre-render thread.

        The plugin stays enabled: the display renders that frame again on the
        UI thread, where a reproducible error disables it as usual. The first
        occurrence of each distinct error gets its traceback, the repeats one
        line each, so nothing is hidden and a loop cannot flood the journal.
        """
        last = tb.strip().splitlines()[-1] if tb.strip() else "erreur inconnue"
        seen = self._prefetch_errors.setdefault(lp.plugin_id, {})
        seen[last] = seen.get(last, 0) + 1
        if seen[last] == 1:
            self.log(
                f"ERREUR dans render_overlay (pre-rendu, frame {frame_idx}) -- la frame "
                f"sera recalculee par l'affichage :\n{tb}",
                level="error",
                pid=lp.plugin_id,
                origin=ORIGIN_PREFETCH,
            )
        else:
            self.log(
                f"meme erreur au pre-rendu, frame {frame_idx} ({seen[last]} fois) : {last}",
                level="error",
                pid=lp.plugin_id,
                origin=ORIGIN_PREFETCH,
            )

    def render_plugin_panel(self, plugin_id, frame_idx, size):
        """Render the plugin-panel image for the first visible contract."""
        from frameviewer.plugins.api import FrameViewerPlugin

        lp = next((l for l in self.enabled_plugins() if l.plugin_id == plugin_id), None)
        if lp is None or type(lp.instance).render_panel is FrameViewerPlugin.render_panel:
            return None
        contracts = self._visible_contracts(lp) or [{}]
        with lp.render_lock:
            self._bind_inputs(lp, contracts[0])
            api = PluginAPI(self._mw, lp.folder, lp.plugin_id, contract=contracts[0])
            return self._safe_call(lp, "render_panel", api, frame_idx, size, default=None)

    def dispatch_hover(self, frame_idx, x, y):
        from frameviewer.plugins.api import FrameViewerPlugin

        for lp in self.enabled_plugins():
            if type(lp.instance).on_view_hover is FrameViewerPlugin.on_view_hover:
                continue  # Avoid calls when hover is not implemented.
            contracts = self._visible_contracts(lp) or [{}]
            with lp.render_lock:
                self._bind_inputs(lp, contracts[0])
                api = PluginAPI(self._mw, lp.folder, lp.plugin_id, contract=contracts[0])
                self._safe_call(lp, "on_view_hover", api, frame_idx, x, y)

    def dispatch_click(self, frame_idx, x, y):
        from frameviewer.plugins.api import FrameViewerPlugin

        for lp in self.enabled_plugins():
            if type(lp.instance).on_view_click is FrameViewerPlugin.on_view_click:
                continue
            contracts = self._visible_contracts(lp) or [{}]
            with lp.render_lock:
                self._bind_inputs(lp, contracts[0])
                api = PluginAPI(self._mw, lp.folder, lp.plugin_id, contract=contracts[0])
                self._safe_call(lp, "on_view_click", api, frame_idx, x, y)

    def dispatch_key(self, frame_idx, key, text):
        """Dispatch an unconsumed key and report whether a plugin handled it."""
        from frameviewer.plugins.api import FrameViewerPlugin

        handled = False
        for lp in self.enabled_plugins():
            if type(lp.instance).on_view_key is FrameViewerPlugin.on_view_key:
                continue
            contracts = self._visible_contracts(lp) or [{}]
            with lp.render_lock:
                self._bind_inputs(lp, contracts[0])
                api = PluginAPI(self._mw, lp.folder, lp.plugin_id, contract=contracts[0])
                used = self._safe_call(lp, "on_view_key", api, frame_idx, key, text, default=False)
            if used:
                handled = True
        return handled

    def dispatch_frame_changed(self, frame_idx):
        """Tell active plugins that the shown frame changed (docks, counters)."""
        from frameviewer.plugins.api import FrameViewerPlugin

        for lp in self.enabled_plugins():
            if type(lp.instance).on_frame_changed is FrameViewerPlugin.on_frame_changed:
                continue
            api = PluginAPI(self._mw, lp.folder, lp.plugin_id)
            self._safe_call(lp, "on_frame_changed", api, frame_idx)

    def dispatch_drop(self, path):
        """Offer an unrecognized dropped path to active plugins in load order."""
        accepting = []
        for lp in self.enabled_plugins():
            api = PluginAPI(self._mw, lp.folder, lp.plugin_id)
            if self._safe_call(lp, "accepts_drop", api, path, default=False):
                accepting.append((lp, api))
        if not accepting:
            return False
        lp, api = accepting[0]
        if len(accepting) > 1:
            others = ", ".join(l.name for l, _ in accepting[1:])
            self.log(
                f"Plusieurs plugins acceptent {path} -- '{lp.name}' "
                f"prend la main (autres candidats : {others})."
            )
        self._safe_call(lp, "on_drop", api, path)
        return True
