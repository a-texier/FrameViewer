# -*- coding: utf-8 -*-
#### Aurelien Texier
#### Date : 2026-10-11
#### Obj  : contrat stable des plugins et facade PluginAPI
"""Stable plugin contract and the restricted ``PluginAPI`` facade.

Plugin packages expose a ``FrameViewerPlugin`` subclass as ``PLUGIN``. Hooks
are optional and loader-side error isolation disables a failing plugin without
terminating the application. Plugins must use this facade rather than importing
UI internals. See ``docs/plugins.md`` for the complete contract.
"""

import csv
import json
import os


def _env_version_hint(paths):
    """Warn when an external site-packages directory targets another Python."""
    import subprocess
    import sys

    app_ver = "%d.%d" % sys.version_info[:2]
    for sp in paths or []:
        # Resolve the environment interpreter from its site-packages path.
        env = os.path.dirname(os.path.dirname(os.path.normpath(str(sp))))
        pyexe = os.path.join(env, "python.exe")
        if not os.path.isfile(pyexe):
            continue
        try:
            r = subprocess.run(
                [pyexe, "-c", "import sys;print('%d.%d'%sys.version_info[:2])"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            env_ver = (r.stdout or "").strip()
        except Exception:
            continue
        if env_ver and env_ver != app_ver:
            return (
                f"cet env est en Python {env_ver}, l'app tourne en Python "
                f"{app_ver} : une lib compilee (pandas/numpy/polars) NE peut "
                f"PAS se charger en meme-process. Utilise run_external (le "
                f"python.exe de cet env), ou un env en Python {app_ver}."
            )
    return None


def normalize_elements(items):
    """overlay_elements -> [(key, label, parent, color)], invalid items dropped.

    An item is ``(key, label)``, ``(key, label, parent)`` or
    ``(key, label, parent, color)``: ``parent`` is the key of the box that
    contains it (None at the top level), ``color`` a BGR triple shown as a
    swatch next to the box, or a pair ``(checked_bgr, unchecked_bgr)`` whose
    swatch switches color when the box is ticked or unticked. A parent must be
    declared before its children; an unknown parent is treated as top level.
    """
    out = []
    seen = set()
    for item in items or []:
        try:
            key, label = item[0], item[1]
        except (TypeError, IndexError):
            continue
        if not isinstance(key, str) or not key or key in seen:
            continue
        parent = item[2] if len(item) > 2 else None
        if parent not in seen:
            parent = None
        color = _normalize_color(item[3] if len(item) > 3 else None)
        seen.add(key)
        out.append((key, str(label), parent, color))
    return out


def _bgr(value):
    """BGR triple of ints, or None when ``value`` is not one."""
    try:
        bgr = tuple(int(c) for c in value)
    except (TypeError, ValueError):
        return None
    return bgr[:3] if len(bgr) >= 3 else None


def _normalize_color(color):
    """None, a BGR triple, or a pair (checked, unchecked) of BGR triples."""
    if color is None:
        return None
    try:
        pair = len(color) == 2 and all(len(c) >= 3 for c in color)
    except TypeError:
        pair = False
    if pair:
        on, off = _bgr(color[0]), _bgr(color[1])
        return (on, off) if on is not None and off is not None else None
    return _bgr(color)


def element_swatch(color, checked):
    """BGR swatch of an element for its box state (one color: always it)."""
    if color is None:
        return None
    if isinstance(color[0], tuple):
        return color[0] if checked else color[1]
    return color


class FrameViewerPlugin:
    """Base class for plugins; subclasses should define a stable ``name``."""

    name = "plugin"
    description = ""
    # Corner used by render_patch: tl, tr, bl, or br.
    corner = "tr"
    margin = 8
    # What render_overlay returns: "overlay" (BGRA layer, default) or "frame"
    # (the final BGR image, shown as is). Declared rather than guessed: a
    # 4-channel array could be either.
    RENDER_MODE = "overlay"
    # render_overlay is pure (same inputs -> same image, no side effects):
    # results may be kept in an LRU cache.
    RENDER_CACHE = False
    # Also safe to call from a worker thread (no Qt, no api.status): frames
    # around the current one are rendered in the background. Implies the cache.
    RENDER_PREFETCH = False
    # Show this plugin's render in the ROI view (a setting can force it).
    OVERLAY_IN_ROI = False
    # Pre-render window of RENDER_PREFETCH, in frames before / after the
    # current one. None: the values of Settings > Plugin rendering. Used when
    # the setting "Window and memory" is "As the plugin declares".
    RENDER_PREFETCH_BEFORE = None
    RENDER_PREFETCH_AFTER = None
    # Own memory limit of this plugin's cached renders, in MB, inside the
    # shared limit. None: only the shared limit applies.
    RENDER_CACHE_MB = None

    def on_load(self, api):
        """Run once when the plugin is loaded or reloaded."""

    def on_unload(self, api):
        """Release resources before a reload."""

    def get_overlays(self, api, frame_idx):
        """Return shape mappings for the current frame, or an empty list."""
        return []

    def get_multiview_overlays(self, api, views):
        """Return canonical cross-view overlay shapes.

        This hook runs once per refresh when at least two views are visible.

        ``views`` is the same context returned by ``api.views``:
          {"mode": str, "count": int, "n_offset": int,
           "sync_base_frame": int,
           "views": [ {"index": int,        # Geometric slot, top-left first.
                       "role": str,
                       "view_key": str,      # Stable source identity.
                       "source_name": str,
                        "frame_idx": int|None,
                        "start_frame": int,
                       "w": int, "h": int}, ...]}

        Return a list of shapes in any order. Coordinates are image pixels:
          Shapes targeting one view include ``"view": index``:
            {"type":"rectangle","view":i,"points":[(x1,y1),(x2,y2)]}   # bbox (2 coins)
            {"type":"cercle","view":i,"points":[(x,y)],"a":rayon_px}
            {"type":"points","view":i,"points":[(x,y),...]}
            {"type":"polygone","view":i,"points":[(x,y),...]}          # ferme
            {"type":"ligne_brisee","view":i,"points":[(x,y),...]}      # ouverte
            {"type":"croix","view":i,"points":[(x,y),...]}
            {"type":"texte_ecran","view":i,"label":"12 correspondances"}
              # Text anchored to the viewport, independent of zoom and pan.
          A link between two views:
            {"type":"segment_inter_vues","va":i,"pa":(x,y),"vb":j,"pb":(x,y)}
        Common keys are ``color`` and ``thickness``. Shapes targeting missing
        slots are ignored. These overlays are display-only. Always use image
        coordinates; the app applies each view's zoom and pan and clips shapes
        to their viewport. Cross-view links are visible only while both ends
        remain in view.

        Match data through stable view keys or source names, then emit geometry
        with the positional index from the same context.
        """
        return []

    def render_patch(self, api, frame_idx, size):
        """Return an optional BGR corner patch for the current frame."""
        return None

    def build_panel(self, api):
        """Return an optional widget to expose through ``api.add_dock``."""
        return None

    def menu_actions(self, api):
        """Return actions shown in the plugin panel."""
        return []

    def accepts_drop(self, api, path):
        """Return whether this plugin accepts an otherwise unhandled drop."""
        return False

    def on_drop(self, api, path):
        """Handle a path previously accepted by ``accepts_drop``."""

    # Full-frame code-overlay model and image-pointer events.
    def overlay_elements(self, api):
        """Return toggleable overlay elements.

        Each item is ``(key, label)``, optionally followed by the key of a
        parent box and a BGR color swatch: ``(key, label, parent, color)``.
        ``color`` may also be ``(checked_bgr, unchecked_bgr)``: the swatch
        then follows the box, e.g. ``((0, 200, 0), (0, 0, 220))`` green/red.
        A child is enabled only when its parent is (see ``normalize_elements``).
        Call ``api.refresh_elements()`` when the list depends on loaded data.
        """
        return []

    def render_overlay(self, api, frame_idx, size):
        """Return the plugin render for ``frame_idx``, or None.

        ``size`` is ``(w, h)`` of the displayed image. With ``RENDER_MODE =
        "overlay"`` return a BGRA ``(h, w, 4)`` uint8 layer composed over the
        frame. With ``RENDER_MODE = "frame"`` return the final image, a BGR
        ``(h, w, 3)`` uint8 array (or a QImage), typically built from
        ``api.displayed_frame(frame_idx)``; it replaces the processed frame.
        """
        return None

    def render_panel(self, api, frame_idx, size):
        """Return an optional image for the plugin-card preview area."""
        return None

    def on_frame_changed(self, api, frame_idx):
        """Called on the UI thread after the main view shows ``frame_idx``.

        For widgets that follow the frame (a counter in a dock, the active
        mission). Drawing belongs in ``render_overlay``, not here.
        """

    def on_view_hover(self, api, frame_idx, x, y):
        """Handle pointer hover in image coordinates."""

    def on_view_click(self, api, frame_idx, x, y):
        """Handle a click in image coordinates."""

    def on_view_key(self, api, frame_idx, key, text):
        """Handle an application-unclaimed key and report whether it was used."""
        return False


class PluginAPI:
    """Restricted application facade supplied to every plugin hook."""

    def __init__(
        self, mw, plugin_dir, plugin_id=None, contract=None, view_key=None, frame_hint=None
    ):
        self._mw = mw
        self._plugin_dir = plugin_dir
        self._plugin_id = plugin_id
        # Current input contract, bound by the loader before rendering.
        self._contract = contract or {}
        # Source key for the view currently being rendered.
        self._view_key = view_key
        # (idx, processed frame) already computed by the display: a frame-mode
        # render of that index does not process it a second time.
        self._frame_hint = frame_hint
        # Set when the render read the processed frame, so a cached result is
        # tied to the display settings it was made with.
        self.used_display = False

    # Sequence and frame access.
    def frame_count(self):
        return self._mw.source.count if self._mw.source else 0

    def current_frame_index(self):
        return self._mw.cur

    def go_to_frame(self, idx):
        """Show frame ``idx`` in the main view (clamped to the sequence)."""
        show = getattr(self._mw, "show_index", None)
        if show is not None and getattr(self._mw, "source", None) is not None:
            show(int(idx))

    def raw_frame(self, idx=None):
        """Return a native frame before display processing."""
        if self._mw.source is None:
            return None
        i = self._mw.cur if idx is None else int(idx)
        try:
            return self._mw.source.get(i)
        except Exception:
            return None

    def displayed_frame(self, idx=None):
        """Return a defensive copy of the processed BGR frame without overlays."""
        self.used_display = True
        hint = self._frame_hint
        i = self._mw.cur if idx is None else int(idx)
        if hint is not None and hint[0] == i and hint[1] is not None:
            return hint[1].copy()
        raw = self.raw_frame(idx)
        if raw is None:
            return None
        rot = self._mw._apply_rotation(raw)
        out = self._mw.process(rot)
        return out.copy() if out is not None else None

    def image_size(self):
        """Return source image dimensions, or ``(0, 0)`` when unavailable."""
        if self._mw._raw is None:
            return (0, 0)
        h, w = self._mw._raw.shape[:2]
        return (int(w), int(h))

    def source_name(self):
        return self._mw.source.name if self._mw.source else ""

    def views(self):
        """Return mode, synchronization state, and visible-view descriptors."""
        fn = getattr(self._mw, "_views_context", None)
        if fn is None:
            return {"mode": "1", "count": 0, "views": []}
        try:
            return fn()
        except Exception:
            return {"mode": "1", "count": 0, "views": []}

    # Read-only access to loaded annotations.
    def ver_boxes(self, frame_idx=None):
        """Return visible annotation boxes for one frame."""
        i = self._mw.cur if frame_idx is None else int(frame_idx)
        try:
            return list(self._mw._visible_annots(i))
        except Exception:
            return []

    def sidecar_graphs(self, frame_idx=None):
        """Return vector overlay shapes for one frame."""
        i = self._mw.cur if frame_idx is None else int(frame_idx)
        try:
            key = i + self._mw.sidecar_offset.value()
            return list(self._mw.overlays.get(key, []))
        except Exception:
            return []

    # Files.
    def plugin_dir(self):
        """Return the plugin package directory."""
        return self._plugin_dir

    def read_csv_dict(self, path, **kwargs):
        """Read CSV rows as dictionaries with the standard library.

        A short network drop on the share holding the CSV is retried; a CSV
        that stays unreachable raises ``SourceUnavailableError`` (an OSError).
        """
        from frameviewer.core.io_utils import RetryPolicy, folder_reachable

        def read():
            with open(path, "r", encoding="utf-8-sig", newline="") as f:
                return list(csv.DictReader(f, **kwargs))

        return RetryPolicy().call(read, permanent=lambda _exc: folder_reachable(path))

    # Backward-compatible access to the current input contract.
    def inputs(self):
        """Return the current input-name to path mapping."""
        return dict(self._contract)

    def input(self, name):
        """Return the current path for one named input."""
        return self._contract.get(name)

    def attached_csvs(self):
        """Return all non-empty paths in the current input contract."""
        return [p for p in self._contract.values() if p]

    def element_enabled(self, key, default=True):
        """Return the per-view state of an overlay element, False if a parent is off."""
        states = self._element_states()
        parents = self._element_parents()
        seen = set()
        while key is not None and key not in seen:
            if not bool(states.get(key, default)):
                return False
            seen.add(key)
            key = parents.get(key)
        return True

    def _element_states(self):
        pid = self._plugin_id
        # Prefer per-view state and fall back to the legacy flat model.
        fn = getattr(self._mw, "_plugin_elements", None)
        if fn is not None and pid is not None:
            try:
                return fn(pid, self._view_key)
            except Exception:
                pass
        return getattr(self._mw, "_plugin_state", {}).get(pid, {}).get("elements", {})

    def _loaded_plugin(self):
        loader = getattr(self._mw, "_plugin_loader", None)
        find = getattr(loader, "find", None)
        return find(self._plugin_id) if find is not None else None

    def _element_parents(self):
        lp = self._loaded_plugin()
        return getattr(lp, "element_parents", None) or {}

    def refresh_elements(self):
        """Re-read overlay_elements (a list built from loaded data) and refresh the panel."""
        loader = getattr(self._mw, "_plugin_loader", None)
        lp = self._loaded_plugin()
        if loader is None or lp is None:
            return
        loader.sync_elements(lp, self)
        panel = getattr(self._mw, "_plugins_panel", None)
        if panel is not None:
            panel.update_summary()

    def map_csv_columns(self, csv_path, roles, optional_roles=None, remember_key=None, title=None):
        """Ask the user to map semantic roles to actual CSV columns.

        Optional mappings may remain empty. A remember key stores the mapping
        beside the CSV and reuses it while the header remains unchanged.
        """
        # Normalize native-dialog and drag-and-drop path separators so both
        # access routes share one remembered mapping file.
        csv_path = os.path.normpath(csv_path)
        with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f)
            header = next(reader, [])
            sample_rows = []
            for i, row in enumerate(reader):
                if i >= 3:
                    break
                sample_rows.append(row)

        mapping_path = f"{csv_path}.{remember_key}.mapping.json" if remember_key else None
        if mapping_path and os.path.isfile(mapping_path):
            try:
                with open(mapping_path, "r", encoding="utf-8") as f:
                    saved = json.load(f)
                if saved.get("header") == header:
                    return saved.get("mapping")
            except Exception:
                pass

        from frameviewer.ui.csv_mapper_dialog import CsvColumnMapperDialog

        dlg = CsvColumnMapperDialog(
            self._mw,
            header,
            roles,
            sample_rows=sample_rows,
            optional_roles=optional_roles or [],
            title=title or "Associer les colonnes du CSV",
        )
        if not dlg.exec():
            return None
        mapping = dlg.result_mapping()
        if mapping_path:
            try:
                with open(mapping_path, "w", encoding="utf-8") as f:
                    json.dump({"header": header, "mapping": mapping}, f)
            except Exception:
                pass
        return mapping

    # Interface extension points.
    def add_dock(self, widget, title, area="right"):
        """Add a plugin-owned dock and tabify it with existing plugin docks."""
        from PySide6 import QtCore, QtWidgets

        areas = {
            "left": QtCore.Qt.LeftDockWidgetArea,
            "right": QtCore.Qt.RightDockWidgetArea,
            "top": QtCore.Qt.TopDockWidgetArea,
            "bottom": QtCore.Qt.BottomDockWidgetArea,
        }
        qt_area = areas.get(area, QtCore.Qt.RightDockWidgetArea)
        widget.setProperty("frameviewer_plugin_owned", True)
        dock = QtWidgets.QDockWidget(title, self._mw)
        dock.setProperty("frameviewer_plugin_owned", True)
        dock.setWidget(widget)
        dock.setMinimumWidth(220)
        from frameviewer.ui import icons as _icons

        _icons.restyle_dock_titlebar_buttons(dock)
        # Tabifying moves the new dock into its partner's area, so the partner
        # must already sit in the requested area, otherwise "left" after a
        # "top" bar would end up at the top.
        partner = self._plugin_dock_in_area(qt_area)
        if partner is not None:
            try:
                self._mw.tabifyDockWidget(partner, dock)
            except RuntimeError:
                partner = None
        if partner is None:
            self._mw.addDockWidget(qt_area, dock)
        dock.show()
        dock.raise_()
        self._mw._plugin_last_dock = dock
        # build_panel may open several docks: the window collects them all so
        # the card button, reloads and deactivation handle every one.
        building = getattr(self._mw, "_plugin_docks_building", None)
        if building is not None:
            building.append(dock)
        return dock

    def _plugin_dock_in_area(self, qt_area):
        """Shown plugin dock of ``qt_area`` to tab with, the last opened first."""
        from PySide6 import QtWidgets

        last = getattr(self._mw, "_plugin_last_dock", None)
        docks = [
            d
            for d in self._mw.findChildren(QtWidgets.QDockWidget)
            if d.property("frameviewer_plugin_owned")
        ]
        if last in docks:
            docks.remove(last)
            docks.append(last)
        for dock in reversed(docks):
            try:
                if not dock.isHidden() and self._mw.dockWidgetArea(dock) == qt_area:
                    return dock
            except RuntimeError:
                continue
        return None

    def add_menu_action(self, label, callback):
        """Add a loader-protected callback to the plugin action section."""
        self._mw._plugin_menu_actions.append((label, callback))

    def setting(self, key, default=None):
        """Value saved by ``set_setting`` in an earlier session, or ``default``."""
        store = self._settings_store()
        if store is None:
            return default
        raw = store.value(self._setting_key(key))
        if raw is None:
            return default
        try:
            return json.loads(raw)
        except (TypeError, ValueError):
            return default

    def set_setting(self, key, value):
        """Save a JSON-serializable value for this plugin, per user and PC."""
        store = self._settings_store()
        if store is None:
            return
        store.setValue(self._setting_key(key), json.dumps(value))
        store.sync()

    def _setting_key(self, key):
        return f"plugin_user/{self._plugin_id}/{key}"

    def _settings_store(self):
        fn = getattr(self._mw, "_plugin_settings", None)
        return fn() if fn is not None else None

    def status(self, msg, timeout=3000):
        self._mw.statusBar().showMessage(str(msg), timeout)

    def log(self, msg, level="info"):
        """Write a structured message to the plugin console."""
        import os
        import sys

        lineno = src = None
        try:
            f = sys._getframe(1)
            lineno = f.f_lineno
            src = os.path.basename(f.f_code.co_filename)
        except Exception:
            pass
        self._mw._plugin_loader.log(
            str(msg), level=level, pid=self._plugin_id, lineno=lineno, src=src
        )

    def request_repaint(self):
        """Request a repaint of the active view.

        The plugin state changed, so its cached renders are dropped first.
        """
        self.invalidate_render_cache()
        if self._mw._raw is not None:
            self._mw._display()

    def invalidate_render_cache(self):
        """Drop this plugin's cached renders (RENDER_CACHE) without repainting."""
        loader = getattr(self._mw, "_plugin_loader", None)
        fn = getattr(loader, "invalidate_render", None)
        if fn is not None:
            fn(self._plugin_id)

    # External environment helpers keep optional heavy libraries out of the app.
    def add_site_packages(self, path):
        """Append an external site-packages path without shadowing bundled modules."""
        import os
        import sys

        if path and os.path.isdir(path) and path not in sys.path:
            sys.path.append(path)

    def external_libs_path(self):
        """Return the external library path from ``FV_EXTERNAL_LIBS``.

            pd = api.external_import("pandas", api.external_libs_path())

        Source environments with an importable dependency need no path.
        """
        import os

        return os.environ.get("FV_EXTERNAL_LIBS", "")

    def external_import(self, module, site_packages=None):
        """Import a module after appending optional external package paths.

            pd = api.external_import("pandas", api.external_libs_path() or None)

        Binary extensions must target the same Python version. Use
        ``run_external`` when process isolation is required.
        """
        import importlib

        paths = []
        if site_packages:
            paths = [site_packages] if isinstance(site_packages, str) else list(site_packages)
            for sp in paths:
                self.add_site_packages(sp)
        try:
            return importlib.import_module(module)
        except ImportError as e:
            hint = _env_version_hint(paths)
            if hint:
                raise ImportError(f"{e} -- {hint}") from e
            raise

    def env_report(self):
        """Return executable, frozen-state, and loaded-module diagnostics."""
        from frameviewer.plugins.loader import environment_report

        return environment_report()

    def run_external(self, python_exe, code, timeout=30):
        """Execute code in an isolated Python interpreter and return stdout."""
        import subprocess

        # UTF-8 both ways (the locale codepage would choke on accents), and no
        # console window flashing from the windowed executable.
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
        r = subprocess.run(
            [python_exe, "-c", code],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
            creationflags=flags,
        )
        if r.returncode != 0:
            raise RuntimeError(r.stderr.strip() or "subprocess a echoue")
        return r.stdout
