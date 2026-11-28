#### Aurelien Texier
#### Date : 2026-11-10
#### Obj  : tests des modes de rendu, du cache et du pre-rendu des plugins
"""Modes de rendu des plugins (overlay / frame), cache LRU, pre-rendu en tache
de fond et affichage des rendus plugin dans la vue ROI."""

from __future__ import annotations

import textwrap
import threading
from pathlib import Path

import cv2
import numpy as np
import pytest
from PySide6 import QtGui

from frameviewer.core.plugin_render import alpha_over, crop_layer
from frameviewer.core.sources import ImageSequenceSource
from frameviewer.plugins import loader as loader_mod
from frameviewer.plugins.loader import PluginLoader, _as_bgr_frame
from frameviewer.plugins.render_cache import (
    ANY,
    MISS,
    PackedLayer,
    RenderCache,
    RenderPrefetcher,
    pack_layer,
    unpack_layer,
)

REPO_PLUGINS = Path(__file__).resolve().parents[2] / "plugins"

COUNTING_PLUGIN = """
import threading

import numpy as np
from frameviewer.plugins.api import FrameViewerPlugin

class Plugin(FrameViewerPlugin):
    name = "{name}"
    RENDER_MODE = "{mode}"
    RENDER_CACHE = {cache}
    RENDER_PREFETCH = {prefetch}
    OVERLAY_IN_ROI = {in_roi}

    def __init__(self):
        self.calls = []
        self.data = None

    def overlay_elements(self, api):
        return [("mark", "Marque")]

    def render_overlay(self, api, frame_idx, size):
        self.calls.append((frame_idx, threading.current_thread().name))
        w, h = size
        if self.RENDER_MODE == "frame":
            base = api.displayed_frame(frame_idx)
            out = base.copy() if base is not None else np.zeros((h, w, 3), np.uint8)
            out[0, 0] = (7, 7, frame_idx % 250)
            out[1:3, 1:4] = (255, 0, 255)
            return out
        img = np.zeros((h, w, 4), np.uint8)
        if api.element_enabled("mark"):
            img[1:3, 1:4] = (0, 255, 0, 255)
        return img

PLUGIN = Plugin
"""


def _plugin_source(name="p", mode="overlay", cache=False, prefetch=False, in_roi=False):
    return textwrap.dedent(
        COUNTING_PLUGIN.format(name=name, mode=mode, cache=cache, prefetch=prefetch, in_roi=in_roi)
    )


class _Source:
    count = 6
    name = "fake"

    def get(self, index):
        if not 0 <= index < self.count:
            return None
        return np.full((4, 6, 3), 10 * index, np.uint8)


class _Window:
    """Smallest window the loader needs (same idea as test_plugin_core)."""

    def __init__(self):
        self.source = _Source()
        self.cur = 1
        self._raw = self.source.get(1)
        self._plugin_menu_actions = []
        self._plugin_state = {}
        self.contracts = {}
        self.elements = {"mark": True}
        self.processed = 0
        self._plugin_loader = PluginLoader(self)

    def _apply_rotation(self, raw):
        return raw

    def process(self, raw):
        self.processed += 1
        return raw

    def _visible_contracts(self, plugin_id, view_key=None):
        return self.contracts.get(view_key, [])

    def _plugin_elements(self, plugin_id, view_key):
        return dict(self.elements)

    def _display(self):
        pass


@pytest.fixture
def plugin_root(tmp_path, monkeypatch):
    root = tmp_path / "plugins"
    root.mkdir()
    monkeypatch.setattr(loader_mod, "plugins_roots", lambda: [str(root)])
    return root


def _load(root, plugins):
    """plugins: {id: source}. Returns (window, loader, {id: instance})."""
    for pid, src in plugins.items():
        pkg = root / f"plugins_{pid}"
        pkg.mkdir()
        (pkg / "plugin.py").write_text(src, encoding="utf-8")
    win = _Window()
    loader = win._plugin_loader
    loader.set_enabled_ids(list(plugins))
    loader.discover_and_load()
    insts = {lp.plugin_id: lp.instance for lp in loader.plugins}
    assert all(lp.enabled for lp in loader.plugins), [lp.error for lp in loader.plugins]
    return win, loader, insts


# ---------------------------------------------------------------- modes


def test_overlay_mode_is_the_default_and_unchanged(plugin_root):
    _win, loader, insts = _load(plugin_root, {"ov": _plugin_source()})
    assert loader.render_mode(loader.plugins[0]) == "overlay"
    ov = loader.collect_overlay_image(0, (6, 4))
    assert ov.shape == (4, 6, 4) and ov[1, 1, 3] == 255
    # Not cached by default: every call renders again, as before.
    loader.collect_overlay_image(0, (6, 4))
    assert len(insts["ov"].calls) == 2
    assert loader.collect_frame_layer(0, (6, 4)) == (None, None)


def test_frame_mode_returns_the_final_image_and_skips_overlay_compose(plugin_root):
    win, loader, insts = _load(plugin_root, {"fr": _plugin_source(mode="frame")})
    assert loader.collect_overlay_image(2, (6, 4)) is None
    assert insts["fr"].calls == []
    base = np.full((4, 6, 3), 99, np.uint8)
    lp, img = loader.collect_frame_layer(2, (6, 4), base=base)
    assert lp is loader.plugins[0]
    assert img.shape == (4, 6, 3) and img.dtype == np.uint8
    assert tuple(img[0, 0]) == (7, 7, 2) and tuple(img[3, 5]) == (99, 99, 99)
    # The processed frame handed by the display is reused, not recomputed.
    assert win.processed == 0
    assert base[0, 0, 0] == 99  # the plugin got a copy


def test_unknown_render_mode_falls_back_to_overlay(plugin_root):
    src = _plugin_source().replace('RENDER_MODE = "overlay"', 'RENDER_MODE = "weird"')
    _win, loader, _insts = _load(plugin_root, {"odd": src})
    assert loader.render_mode(loader.plugins[0]) == "overlay"
    assert loader.collect_overlay_image(0, (6, 4)) is not None


def test_frame_results_are_normalized_to_bgr(qapp):
    gray = np.arange(12, dtype=np.uint8).reshape(3, 4)
    assert _as_bgr_frame(gray, 4, 3).shape == (3, 4, 3)
    bgra = np.zeros((3, 4, 4), np.uint8)
    bgra[..., 0] = 5
    out = _as_bgr_frame(bgra, 4, 3)
    assert out.shape == (3, 4, 3) and out[0, 0, 0] == 5 and out.flags.c_contiguous
    assert _as_bgr_frame(np.zeros((6, 8, 3), np.uint8), 4, 3).shape == (3, 4, 3)
    assert _as_bgr_frame(np.full((3, 4, 3), 300.0), 4, 3)[0, 0, 0] == 255
    assert _as_bgr_frame(None, 4, 3) is None
    assert _as_bgr_frame(np.zeros((3, 4, 2), np.uint8), 4, 3) is None
    qimg = QtGui.QImage(4, 3, QtGui.QImage.Format_RGB888)
    qimg.fill(QtGui.QColor(10, 20, 30))
    assert tuple(_as_bgr_frame(qimg, 4, 3)[1, 2]) == (30, 20, 10)
    assert _as_bgr_frame(QtGui.QImage(), 4, 3) is None


def test_first_frame_plugin_wins_and_overlay_plugins_still_compose(plugin_root):
    _win, loader, insts = _load(
        plugin_root,
        {
            "a_frame": _plugin_source("a", mode="frame"),
            "b_frame": _plugin_source("b", mode="frame"),
            "c_overlay": _plugin_source("c"),
        },
    )
    lp, _img = loader.collect_frame_layer(0, (6, 4), base=np.zeros((4, 6, 3), np.uint8))
    assert lp.plugin_id == "a_frame" and insts["b_frame"].calls == []
    assert [lp.plugin_id for lp, _ in loader.collect_overlay_layers(0, (6, 4))] == ["c_overlay"]


def test_a_failing_frame_plugin_is_disabled_and_not_cached(plugin_root):
    src = _plugin_source(mode="frame", cache=True).replace(
        "        self.calls.append(",
        "        raise RuntimeError('casse')\n        self.calls.append(",
    )
    _win, loader, _insts = _load(plugin_root, {"bad": src})
    assert loader.collect_frame_layer(0, (6, 4)) == (None, None)
    assert not loader.plugins[0].enabled and "casse" in loader.plugins[0].error
    assert len(loader.render_cache) == 0


# ---------------------------------------------------------------- cache


def test_cache_is_opt_in_and_reuses_results(plugin_root):
    _win, loader, insts = _load(plugin_root, {"c": _plugin_source(cache=True)})
    first = loader.collect_overlay_image(3, (6, 4))
    again = loader.collect_overlay_image(3, (6, 4))
    assert len(insts["c"].calls) == 1 and again is first
    loader.collect_overlay_image(4, (6, 4))
    loader.collect_overlay_image(3, (8, 4))
    assert [c[0] for c in insts["c"].calls] == [3, 4, 3]


def test_cache_key_follows_elements_inputs_and_repaint(plugin_root):
    win, loader, insts = _load(plugin_root, {"c": _plugin_source(cache=True)})
    calls = insts["c"].calls
    loader.collect_overlay_image(0, (6, 4))
    win.elements["mark"] = False
    assert loader.collect_overlay_image(0, (6, 4))[1, 1, 3] == 0
    win.contracts[None] = [{"csv": "a.csv"}]
    loader.collect_overlay_image(0, (6, 4))
    assert len(calls) == 3
    loader.collect_overlay_image(0, (6, 4))
    assert len(calls) == 3
    # The plugin state changed: request_repaint drops its cached renders.
    from frameviewer.plugins.api import PluginAPI

    PluginAPI(win, loader.plugins[0].folder, "c").request_repaint()
    loader.collect_overlay_image(0, (6, 4))
    assert len(calls) == 4


def test_global_switch_disables_the_cache(plugin_root):
    _win, loader, insts = _load(plugin_root, {"c": _plugin_source(cache=True)})
    loader.render_cache_enabled = False
    loader.collect_overlay_image(0, (6, 4))
    loader.collect_overlay_image(0, (6, 4))
    assert len(insts["c"].calls) == 2


def test_frame_render_is_tied_to_the_display_signature(plugin_root):
    _win, loader, insts = _load(plugin_root, {"f": _plugin_source(mode="frame", cache=True)})
    base = np.zeros((4, 6, 3), np.uint8)
    loader.collect_frame_layer(0, (6, 4), base=base, display_sig=("lo", 1))
    loader.collect_frame_layer(0, (6, 4), base=base, display_sig=("lo", 1))
    assert len(insts["f"].calls) == 1
    # Another contrast window: the processed frame differs, render again.
    loader.collect_frame_layer(0, (6, 4), base=base, display_sig=("lo", 2))
    assert len(insts["f"].calls) == 2


def test_reload_clears_the_cache(plugin_root):
    _win, loader, _insts = _load(plugin_root, {"c": _plugin_source(cache=True)})
    loader.collect_overlay_image(0, (6, 4))
    assert len(loader.render_cache) == 1
    loader.reload_all()
    assert len(loader.render_cache) == 0


def test_overlay_layers_are_kept_as_the_box_of_their_visible_pixels():
    layer = np.zeros((480, 640, 4), np.uint8)
    layer[200:300, 270:370] = (10, 20, 30, 255)
    layer[0, 0, :3] = 99  # colour under alpha 0: invisible, may be dropped
    packed = pack_layer(layer)
    assert isinstance(packed, PackedLayer) and packed.nbytes == 100 * 100 * 4
    back = unpack_layer(packed)
    assert back.shape == layer.shape and back is not unpack_layer(packed)
    assert np.array_equal(back[..., 3], layer[..., 3])
    assert np.array_equal(back[200:300, 270:370], layer[200:300, 270:370])
    empty = pack_layer(np.zeros((480, 640, 4), np.uint8))
    assert empty.nbytes == 0 and not unpack_layer(empty).any()
    # small, full or non BGRA results are kept as they are
    full = np.full((480, 640, 4), 255, np.uint8)
    small = np.zeros((4, 6, 4), np.uint8)
    frame = np.zeros((480, 640, 3), np.uint8)
    assert pack_layer(full) is full and pack_layer(small) is small and pack_layer(frame) is frame
    assert unpack_layer(None) is None


def test_disabling_a_plugin_drops_its_cached_renders(plugin_root):
    _win, loader, _insts = _load(
        plugin_root, {"a": _plugin_source("a", cache=True), "b": _plugin_source("b", cache=True)}
    )
    loader.collect_overlay_image(0, (6, 4))
    loader.collect_overlay_image(1, (6, 4))
    assert {k[0] for k in loader.render_cache._items} == {"a", "b"}
    loader.set_enabled("a", False)
    assert {k[0] for k in loader.render_cache._items} == {"b"}


def test_render_cache_lru_bytes_generations_and_signatures():
    cache = RenderCache(max_bytes=250)
    img = np.zeros(100, np.uint8)
    keys = [("p", i, cache.generation("p")) for i in range(3)]
    for k in keys:
        cache.put(k, img)
    assert len(cache) == 2 and cache.get(keys[0]) is MISS and cache.nbytes == 200
    assert cache.get(keys[1]) is img  # now most recent
    cache.put(("p", 9, cache.generation("p")), img)
    assert cache.get(keys[2]) is MISS and cache.get(keys[1]) is img
    cache.put(("p", 7, cache.generation("p")), None)
    assert cache.get(("p", 7, cache.generation("p"))) is None  # None is a valid result
    old = ("p", 8, cache.generation("p"))
    cache.invalidate("p")
    assert len(cache) == 0
    cache.put(old, img)  # late result of an older generation
    assert cache.get(old) is MISS
    k = ("q", 1, cache.generation("q"))
    cache.put(k, img, display_sig=(1, 2))
    assert cache.get(k, (1, 2)) is img and cache.get(k, (1, 3)) is MISS
    assert cache.entry_sig(k) == (1, 2) and cache.entry_sig(("q", 2, ())) is MISS
    k2 = ("q", 2, cache.generation("q"))
    cache.put(k2, img)
    assert cache.entry_sig(k2) is ANY and cache.get(k2, (5,)) is img
    cache.put(("q", 3, cache.generation("q")), np.zeros(1000, np.uint8))  # too big
    assert cache.get(("q", 3, cache.generation("q"))) is MISS
    cache.invalidate()
    assert len(cache) == 0 and cache.get(k2) is MISS


# ---------------------------------------------------------------- prefetch


def test_prefetcher_replaces_its_queue_and_survives_errors():
    worker = RenderPrefetcher()
    gate = threading.Event()
    started = threading.Event()
    done = []

    def blocker():
        started.set()
        gate.wait(2)
        done.append("first")

    def boom():
        raise RuntimeError("x")

    worker.schedule([blocker, lambda: done.append("dropped")])
    assert started.wait(2)
    worker.schedule([boom, lambda: done.append("kept")])  # far jump: old queue dropped
    gate.set()
    assert worker.wait_idle(2)
    assert done == ["first", "kept"] and worker.errors == 1
    worker.cancel()
    assert worker.pending() == 0 and worker.idle()
    worker.shutdown()
    worker.schedule([lambda: done.append("after")])
    assert done == ["first", "kept"]


class _Snapshot:
    """Stand-in for MainWindow's display snapshot."""

    def __init__(self, source, stale=False):
        self.cur = 1
        self.base = ("b",)
        self._source = source
        self._stale = stale
        self.image_size = (6, 4)

    def stale(self):
        return self._stale

    def predicted_sig(self, idx):
        return (idx,) + self.base

    def read_raw(self, idx):
        return self._source.get(idx)

    def process(self, raw, idx):
        return raw.copy(), (idx,) + self.base


def test_prefetch_fills_neighbours_off_the_ui_thread(plugin_root):
    win, loader, insts = _load(plugin_root, {"p": _plugin_source(prefetch=True)})
    queued = loader.prefetch_renders(2, 6, 2, {"overlay": (6, 4)}, _Snapshot(win.source))
    assert queued == 4  # 3, 4 then 1, 0
    assert loader._prefetcher.wait_idle(5)
    calls = insts["p"].calls
    assert [c[0] for c in calls] == [3, 4, 1, 0]
    assert all(name == "plugin-prefetch" for _i, name in calls)
    # Shown later: served from the cache, no render on the UI thread.
    loader.collect_overlay_image(3, (6, 4))
    assert len(calls) == 4
    # Already cached: nothing queued again.
    assert loader.prefetch_renders(2, 6, 2, {"overlay": (6, 4)}, _Snapshot(win.source)) == 0
    loader.shutdown_prefetch()


def test_prefetch_logs_prints_and_errors_instead_of_swallowing_them(plugin_root):
    src = _plugin_source(prefetch=True).replace(
        "        self.calls.append(",
        "        print('rendu', frame_idx)\n"
        "        api.log('log du rendu')\n"
        "        if frame_idx >= 3:\n"
        "            raise ValueError('pre-rendu casse')\n"
        "        self.calls.append(",
    )
    win, loader, _insts = _load(plugin_root, {"p": src})
    loader.prefetch_renders(2, 6, 2, {"overlay": (6, 4)}, _Snapshot(win.source))
    assert loader._prefetcher.wait_idle(5)
    loader.shutdown_prefetch()
    records = [r for r in loader.log_records() if r.get("origin") == "pre-rendu"]
    texts = [r["text"] for r in records]
    assert "rendu 1" in texts and "log du rendu" in texts
    errors = [r for r in records if r["level"] == "error"]
    # 3 and 4 fail: the first with its traceback, the repeat on one line.
    assert len(errors) == 2 and "Traceback" in errors[0]["text"]
    assert "meme erreur" in errors[1]["text"] and "pre-rendu casse" in errors[1]["text"]
    assert loader.plugins[0].enabled  # the UI thread decides, not the prefetch


def test_prefetch_keeps_only_the_window_after_a_far_jump(plugin_root):
    win, loader, _insts = _load(plugin_root, {"p": _plugin_source(prefetch=True)})
    count = 200
    win.source.count = count
    loader.prefetch_renders(10, count, 3, {"overlay": (6, 4)}, _Snapshot(win.source))
    assert loader._prefetcher.wait_idle(5)
    near_10 = {k[2] for k in loader.render_cache._items}
    assert near_10 == {7, 8, 9, 11, 12, 13}
    # Jump to 80: the renders around 10 are dropped, not added up.
    loader.prefetch_renders(80, count, 3, {"overlay": (6, 4)}, _Snapshot(win.source))
    assert loader._prefetcher.wait_idle(5)
    assert {k[2] for k in loader.render_cache._items} == {77, 78, 79, 81, 82, 83}
    loader.shutdown_prefetch()


def test_plugin_declares_its_own_window_unless_the_settings_win(plugin_root):
    win, loader, insts = _load(plugin_root, {"p": _plugin_source(prefetch=True)})
    win.source.count = 200
    lp = loader.plugins[0]
    # Nothing declared: the settings (before, after) apply.
    assert loader.prefetch_window(lp, 3, 5) == (3, 5)
    insts["p"].RENDER_PREFETCH_BEFORE = 1
    insts["p"].RENDER_PREFETCH_AFTER = 80  # above the 50 of the settings: allowed
    assert loader.prefetch_window(lp, 3, 5) == (1, 80)
    loader.prefetch_renders(100, 200, 5, {"overlay": (6, 4)}, _Snapshot(win.source), before=3)
    assert loader._prefetcher.wait_idle(10)
    done = sorted(i for i, _name in insts["p"].calls)
    assert done == [99] + list(range(101, 181))
    # "FrameViewer settings": the plugin's values are ignored.
    loader.render_policy = "app"
    assert loader.prefetch_window(lp, 3, 5) == (3, 5)
    insts["p"].RENDER_PREFETCH_BEFORE = "beaucoup"
    loader.render_policy = "plugin"
    assert loader.prefetch_window(lp, 3, 5) == (3, 80)  # bad value: setting kept
    loader.shutdown_prefetch()


def test_plugin_cache_limit_in_mb(plugin_root):
    _win, loader, insts = _load(plugin_root, {"p": _plugin_source(cache=True)})
    lp = loader.plugins[0]
    assert loader.cache_limit(lp) is None
    insts["p"].RENDER_CACHE_MB = 0.0001  # ~104 octets : un calque 6 x 4 x 4 = 96
    assert loader.cache_limit(lp) == 104
    for i in range(5):
        loader.collect_overlay_image(i, (6, 4))
    assert loader.render_cache.plugin_bytes("p") <= 104
    assert [k[2] for k in loader.render_cache._items] == [4]  # le plus recent reste
    loader.render_policy = "app"
    assert loader.cache_limit(lp) is None


def test_render_cache_retain_frames_frees_bytes():
    cache = RenderCache(max_bytes=10_000)
    gen = cache.generation("p")
    for i in range(10):
        cache.put(("p", "overlay", i, 1, 1, None, (), (), (), gen), np.zeros(10, np.uint8))
    q_key = ("q", "overlay", 0, 1, 1, None, (), (), (), cache.generation("q"))
    cache.put(q_key, np.zeros(10, np.uint8))
    assert cache.retain_frames("p", 3, 5) == 70
    assert sorted(k[2] for k in cache._items if k[0] == "p") == [3, 4, 5]
    assert cache.nbytes == 40  # 3 de p + 1 de q, intact


def test_prefetch_frame_mode_uses_the_snapshot_and_its_signature(plugin_root):
    win, loader, insts = _load(plugin_root, {"f": _plugin_source(mode="frame", prefetch=True)})
    loader.prefetch_renders(0, 6, 1, {"frame": (6, 4)}, _Snapshot(win.source))
    assert loader._prefetcher.wait_idle(5)
    assert [c[0] for c in insts["f"].calls] == [1]
    # The display computes the same signature for frame 1: cache hit.
    _lp, img = loader.collect_frame_layer(1, (6, 4), display_sig=(1, "b"))
    assert len(insts["f"].calls) == 1 and img[3, 5, 0] == 10
    # Other contrast settings: rendered again on the UI thread.
    loader.collect_frame_layer(1, (6, 4), display_sig=(1, "other"))
    assert len(insts["f"].calls) == 2
    loader.shutdown_prefetch()


def test_prefetch_is_opt_in_and_drops_stale_or_unreadable_renders(plugin_root):
    win, loader, insts = _load(
        plugin_root,
        {
            "plain": _plugin_source("a", cache=True),
            "f": _plugin_source(mode="frame", prefetch=True),
        },
    )
    snap = _Snapshot(win.source, stale=True)
    loader.prefetch_renders(0, 6, 2, {"overlay": (6, 4), "frame": (6, 4)}, snap)
    assert loader._prefetcher.wait_idle(5)
    assert insts["plain"].calls == [] and insts["f"].calls == []

    class _Broken(_Snapshot):
        def read_raw(self, idx):
            return None

    loader.prefetch_renders(0, 6, 1, {"frame": (6, 4)}, _Broken(win.source))
    assert loader._prefetcher.wait_idle(5)
    assert len(insts["f"].calls) == 1 and len(loader.render_cache) == 0
    assert loader.prefetch_renders(0, 6, 0, {"frame": (6, 4)}, snap) == 0
    loader.shutdown_prefetch()


# ---------------------------------------------------------------- composition helpers


def test_alpha_over_fast_paths_match_a_plain_float_blend():
    def reference(bgr, bgra):
        h, w = min(bgr.shape[0], bgra.shape[0]), min(bgr.shape[1], bgra.shape[1])
        out = bgr.copy()
        if out.ndim == 2:
            out = cv2.cvtColor(out, cv2.COLOR_GRAY2BGR)
        a = bgra[:h, :w, 3:4].astype(np.float32) / 255.0
        mix = bgra[:h, :w, :3].astype(np.float32) * a + out[:h, :w].astype(np.float32) * (1 - a)
        out[:h, :w] = np.clip(mix, 0, 255).astype(np.uint8)
        return out

    rng = np.random.default_rng(4)
    for density in (0.0, 0.05, 0.6, 1.0):
        for base_shape, ov_shape in (
            ((9, 11, 3), (9, 11)),
            ((9, 11), (12, 7)),
            ((5, 6, 3), (3, 4)),
        ):
            base = rng.integers(0, 256, base_shape, dtype=np.uint8)
            ov = rng.integers(0, 256, (*ov_shape, 4), dtype=np.uint8)
            ov[..., 3][rng.random(ov_shape) > density] = 0
            ov[..., 3][rng.random(ov_shape) < 0.2 * density] = 255
            assert np.array_equal(alpha_over(base, ov), reference(base, ov))


def test_crop_layer_bounds():
    layer = np.arange(4 * 5 * 4, dtype=np.uint8).reshape(4, 5, 4)
    assert crop_layer(layer, 1, 2, 3, 2).shape == (2, 3, 4)
    assert crop_layer(None, 0, 0, 2, 2) is None
    assert crop_layer(layer, -1, 0, 2, 2) is None
    assert crop_layer(layer, 9, 9, 2, 2) is None


# ---------------------------------------------------------------- MainWindow


def _sequence(folder, count=5, size=(12, 16)):
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for index in range(count):
        image = np.zeros((*size, 3), np.uint8)
        image[..., 1] = 20 * index
        path = folder / f"f_{index:02d}.png"
        cv2.imwrite(str(path), image)
        paths.append(str(path))
    return paths


@pytest.fixture
def window_with(qapp, tmp_path, plugin_root):
    from frameviewer.ui.main_window import MainWindow

    windows = []

    def make(plugins):
        for pid, src in plugins.items():
            pkg = plugin_root / f"plugins_{pid}"
            pkg.mkdir()
            (pkg / "plugin.py").write_text(src, encoding="utf-8")
        win = MainWindow()
        win._plugin_loader.set_enabled_ids(list(plugins))
        win._plugin_loader.discover_and_load()
        paths = _sequence(tmp_path / "seq")
        win.set_source(ImageSequenceSource(paths, label="seq", directory=str(tmp_path / "seq")))
        windows.append(win)
        return win, {lp.plugin_id: lp.instance for lp in win._plugin_loader.plugins}

    yield make
    for win in windows:
        win.stop()
        win.close()


def _captured_roi(win, monkeypatch):
    seen = {}
    monkeypatch.setattr(
        win.tools_panel.roi_panel, "update_crop", lambda bgr, inten: seen.update(bgr=bgr)
    )
    return seen


def test_window_shows_the_frame_plugin_image(window_with):
    win, insts = window_with({"fr": _plugin_source(mode="frame")})
    win.show_index(2)
    assert tuple(win._display_bgr[1, 1]) == (255, 0, 255)
    assert tuple(win._display_bgr[0, 0]) == (7, 7, 2)
    assert win._display_bgr.shape == (12, 16, 3)
    assert [c[0] for c in insts["fr"].calls][-1] == 2
    # Export "as viewed" bakes the frame plugin too.
    assert tuple(win._export_frame_as_viewed(2)[1, 1]) == (255, 0, 255)


def test_roi_view_shows_plugin_draws_when_declared(window_with, monkeypatch):
    win, _insts = window_with({"ov": _plugin_source(in_roi=True)})
    seen = _captured_roi(win, monkeypatch)
    win.show_index(1)
    win.on_roi(0, 0, 6, 5)
    assert tuple(seen["bgr"][1, 1]) == (0, 255, 0)
    win._plugin_roi_combo.setCurrentIndex(win._plugin_roi_combo.findData("off"))
    win.update_roi_panel()
    assert tuple(seen["bgr"][1, 1]) != (0, 255, 0)


def test_roi_view_keeps_the_old_behaviour_unless_forced(window_with, monkeypatch):
    win, _insts = window_with({"fr": _plugin_source(mode="frame")})
    seen = _captured_roi(win, monkeypatch)
    win.show_index(1)
    win.on_roi(0, 0, 6, 5)
    assert tuple(seen["bgr"][1, 1]) != (255, 0, 255)
    win._plugin_roi_combo.setCurrentIndex(win._plugin_roi_combo.findData("on"))
    win.update_roi_panel()
    assert tuple(seen["bgr"][1, 1]) == (255, 0, 255)
    # ROI not at the origin: the plugin layer is cropped at the same place.
    win.on_roi(1, 1, 4, 3)
    assert tuple(seen["bgr"][0, 0]) == (255, 0, 255)


def test_window_prefetch_renders_neighbours_and_resets_on_new_source(window_with, tmp_path):
    win, insts = window_with({"p": _plugin_source(mode="frame", prefetch=True)})
    win._plugin_prefetch_spin.setValue(2)
    win.show_index(1)
    loader = win._plugin_loader
    assert loader._prefetcher.wait_idle(5)
    done = {c[0] for c in insts["p"].calls if c[1] == "plugin-prefetch"}
    # set_source already showed frame 0 and queued 1, 2.
    assert {0, 2, 3} <= done
    ui_calls = len([c for c in insts["p"].calls if c[1] != "plugin-prefetch"])
    win.show_index(2)
    assert len([c for c in insts["p"].calls if c[1] != "plugin-prefetch"]) == ui_calls
    assert tuple(win._display_bgr[0, 0]) == (7, 7, 2)
    paths = _sequence(tmp_path / "other")
    win.set_source(ImageSequenceSource(paths, label="other", directory=str(tmp_path / "other")))
    assert len(loader.render_cache) <= 3  # only renders of the new source


def test_settings_switches_are_persisted_controls(window_with):
    win, _insts = window_with({"p": _plugin_source(cache=True)})
    keys = dict(win._persisted_controls())
    assert keys["plugin_render_cache"] is win._plugin_cache_chk
    assert keys["plugin_prefetch"] is win._plugin_prefetch_spin
    assert keys["plugin_overlay_roi"] is win._plugin_roi_combo
    win._plugin_cache_chk.setChecked(False)
    assert not win._plugin_loader.render_cache_enabled
    assert not win._plugin_prefetch_spin.isEnabled()


@pytest.mark.skipif(
    not (REPO_PLUGINS / "plugins_demo_frame_mode").is_dir(),
    reason="demo plugin not shipped in this tree",
)
def test_shipped_frame_mode_demo_loads_and_renders(monkeypatch):
    monkeypatch.setattr(loader_mod, "plugins_roots", lambda: [str(REPO_PLUGINS)])
    win = _Window()
    win.elements = {"edges": False, "label": False}
    loader = win._plugin_loader
    loader.set_enabled_ids(["demo_frame_mode"])
    loader.discover_and_load()
    lp = next(lp for lp in loader.plugins if lp.plugin_id == "demo_frame_mode")
    assert lp.enabled and lp.error is None
    assert lp.instance.RENDER_MODE == "frame"
    base = np.full((40, 60, 3), 120, np.uint8)
    got_lp, img = loader.collect_frame_layer(0, (60, 40), base=base)
    assert got_lp is lp and img.shape == (40, 60, 3)
    # Darkened outside the central spot, untouched inside.
    assert img[0, 0, 0] < 120 and img[20, 30, 0] == 120
    # The other shipped plugins are still discovered and load without error.
    errors = {p.plugin_id: p.error for p in loader.plugins if p.error}
    assert errors == {}
