#### Aurelien Texier
#### Date : 2026-11-10
#### Obj  : tests des lectures qui survivent a une coupure reseau
"""Reads that survive a network share dropping for a few seconds."""

from __future__ import annotations

import os
import sys
import threading
import time

import cv2
import numpy as np
import pytest

from frameviewer.core import io_utils, sources
from frameviewer.core.io_utils import (
    ReopeningFile,
    RetryPolicy,
    SourceUnavailableError,
    folder_reachable,
    imwrite_unicode,
)
from frameviewer.core.sources import ImageSequenceSource, VideoSource
from frameviewer.ui.source_watch import SourceWatcher, source_watcher


def _no_sleep():
    sleeps = []
    return sleeps, sleeps.append


def _flaky(failures, value="ok"):
    """Callable raising OSError(22) ``failures`` times, then returning ``value``."""
    state = {"left": failures, "calls": 0}

    def fn():
        state["calls"] += 1
        if state["left"] > 0:
            state["left"] -= 1
            raise OSError(22, "Invalid argument")
        return value

    return fn, state


def test_policy_retries_then_succeeds():
    sleeps, sleep = _no_sleep()
    resets = []
    fn, state = _flaky(2)
    policy = RetryPolicy(delays=(0.1, 0.2, 0.4), sleep=sleep)
    assert policy.call(fn, reset=lambda: resets.append(1)) == "ok"
    assert state["calls"] == 3
    assert sleeps == [0.1, 0.2]
    assert len(resets) == 2
    assert not policy.failing


def test_policy_persistent_failure_is_bounded_then_fast():
    sleeps, sleep = _no_sleep()
    fn, state = _flaky(100)
    policy = RetryPolicy(delays=(0.1, 0.2), sleep=sleep)
    with pytest.raises(SourceUnavailableError) as info:
        policy.call(fn)
    assert isinstance(info.value.__cause__, OSError)
    assert state["calls"] == 3 and sleeps == [0.1, 0.2]
    assert policy.failing
    # Still offline: one attempt, no sleep, so the UI does not freeze per frame.
    with pytest.raises(SourceUnavailableError):
        policy.call(fn)
    assert state["calls"] == 4 and sleeps == [0.1, 0.2]
    # Back online: full backoff is restored after the first success.
    state["left"] = 0
    assert policy.call(fn) == "ok"
    assert not policy.failing


def test_policy_permanent_error_is_not_retried():
    sleeps, sleep = _no_sleep()
    fn, state = _flaky(5)
    policy = RetryPolicy(delays=(0.1,), sleep=sleep)
    with pytest.raises(OSError) as info:
        policy.call(fn, permanent=lambda _exc: True)
    assert not isinstance(info.value, SourceUnavailableError)
    assert state["calls"] == 1 and sleeps == []


def test_policy_lets_other_errors_through():
    def fn():
        raise ValueError("not an I/O problem")

    with pytest.raises(ValueError):
        RetryPolicy(sleep=lambda _s: None).call(fn)


def test_reopening_file_close_is_idempotent(tmp_path):
    path = tmp_path / "data.bin"
    path.write_bytes(b"0123456789")
    reader = ReopeningFile(str(path))
    assert reader.read_at(3, 4) == b"3456"
    reader.close()
    reader.close()
    # A closed reader reopens lazily, like after a drop.
    assert reader.read_at(0, 2) == b"01"
    reader.close()


def _image_source(tmp_path, count=3):
    paths = []
    for index in range(count):
        path = tmp_path / f"f_{index}.png"
        assert imwrite_unicode(str(path), np.full((6, 8, 3), index * 40, np.uint8))
        paths.append(str(path))
    return ImageSequenceSource(paths, label="seq")


def test_image_sequence_survives_a_short_drop(tmp_path, monkeypatch):
    source = _image_source(tmp_path)
    source._retry = RetryPolicy(delays=(0.01, 0.01, 0.01), sleep=lambda _s: None)
    real_fromfile = np.fromfile
    left = {"n": 2}

    def flaky_fromfile(*args, **kwargs):
        if left["n"] > 0:
            left["n"] -= 1
            raise OSError(22, "Invalid argument")
        return real_fromfile(*args, **kwargs)

    monkeypatch.setattr(io_utils.np, "fromfile", flaky_fromfile)
    monkeypatch.setattr(io_utils, "folder_reachable", lambda _path: False)
    frame = source.get(1)
    assert frame is not None and int(frame[0, 0, 0]) == 40
    assert not source.unavailable


def test_image_sequence_offline_share_flags_unavailable(tmp_path, monkeypatch):
    source = _image_source(tmp_path)
    source._retry = RetryPolicy(delays=(0.01,), sleep=lambda _s: None)
    real_fromfile = np.fromfile

    def offline(*_args, **_kwargs):
        raise OSError(53, "The network path was not found")

    monkeypatch.setattr(io_utils.np, "fromfile", offline)
    monkeypatch.setattr(io_utils, "folder_reachable", lambda _path: False)
    monkeypatch.setattr(sources, "folder_reachable", lambda _path: False)
    assert source.get(0) is None and source.unavailable
    assert not source.probe()
    monkeypatch.setattr(io_utils.np, "fromfile", real_fromfile)
    monkeypatch.setattr(io_utils, "folder_reachable", lambda _path: True)
    monkeypatch.setattr(sources, "folder_reachable", lambda _path: True)
    assert source.get(0) is None
    assert source.probe()
    assert source.get(0) is not None and not source.unavailable


def test_image_sequence_missing_file_in_reachable_folder_is_not_retried(tmp_path):
    source = _image_source(tmp_path)
    sleeps, sleep = _no_sleep()
    source._retry = RetryPolicy(sleep=sleep)
    os.remove(source.paths[1])
    assert source.get(1) is None
    assert not source.unavailable
    assert sleeps == []


@pytest.mark.skipif(sys.platform != "win32", reason="drive letters and UNC are Windows paths")
@pytest.mark.parametrize(
    ("path", "folder"),
    [
        (r"T:\captures\seq.specialized", r"T:\captures"),
        (r"\\vm_share\data\captures\f_001.png", r"\\vm_share\data\captures"),
        (r"\\vm_share\data\f_001.png", "\\\\vm_share\\data\\"),
    ],
)
def test_folder_check_handles_drive_letters_and_unc(path, folder, monkeypatch):
    seen = []
    monkeypatch.setattr(io_utils.os.path, "isdir", lambda p: seen.append(p) or False)
    assert folder_reachable(path) is False
    assert seen == [folder]


def _video(tmp_path, count=5):
    path = tmp_path / "clip.avi"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 12.0, (32, 24))
    assert writer.isOpened()
    for index in range(count):
        writer.write(np.full((24, 32, 3), index * 40, np.uint8))
    writer.release()
    return str(path)


class _DeadCapture:
    def read(self):
        return False, None

    def set(self, *_args):
        return True

    def release(self):
        pass


def test_video_network_drop_keeps_the_count_and_recovers(tmp_path):
    path = _video(tmp_path)
    source = VideoSource(path)
    try:
        assert source.count == 5
        source._retry = RetryPolicy(delays=(0.01,), sleep=lambda _s: None)
        # Share down: the capture fails and the file no longer answers.
        source.cap.release()
        source.cap = _DeadCapture()
        source.path = str(tmp_path / "offline" / "clip.avi")
        assert source.get(3) is None
        assert source.unavailable
        assert source.count == 5
        assert not source.probe()
        # Share back: the probe reopens the capture.
        source.path = path
        assert source.probe()
        frame = source.get(3)
        assert frame is not None and frame.shape == (24, 32, 3)
        assert not source.unavailable
    finally:
        source.close()


def test_video_real_end_still_shrinks_an_overestimated_count(tmp_path):
    source = VideoSource(_video(tmp_path))
    try:
        source._count = 9
        assert source.get(7) is None
        assert source.count == 5
        assert not source.unavailable
    finally:
        source.close()


class _FakeSource:
    def __init__(self):
        self.unavailable = True
        self.probes = 0
        self.release = threading.Event()
        self.answer = False

    def probe(self):
        self.probes += 1
        self.release.wait(5)
        if self.answer:
            self.unavailable = False
        return self.answer


def _wait(qapp, condition, timeout=5.0):
    end = time.monotonic() + timeout
    while not condition() and time.monotonic() < end:
        qapp.processEvents()
        time.sleep(0.01)
    return condition()


def test_watcher_probes_once_at_a_time_and_signals_once(qapp):
    watcher = SourceWatcher(interval_ms=10_000)
    lost, restored = [], []
    watcher.lost.connect(lost.append)
    watcher.restored.connect(restored.append)
    source = _FakeSource()
    watcher.watch(source)
    watcher.watch(source)
    assert lost == [source] and watcher.is_watched(source)
    # A probe stuck on the network blocks neither the UI nor further ticks.
    watcher._tick()
    watcher._tick()
    assert _wait(qapp, lambda: source.probes == 1)
    watcher._tick()
    assert source.probes == 1
    source.release.set()
    assert _wait(qapp, lambda: not watcher._busy)
    assert restored == [] and watcher.is_watched(source)
    source.answer = True
    watcher._tick()
    assert _wait(qapp, lambda: restored == [source])
    assert not watcher.is_watched(source)
    assert lost == [source]
    assert not watcher._timer.isActive()


def test_watcher_drops_a_source_closed_meanwhile(qapp):
    watcher = SourceWatcher(interval_ms=10_000)
    source = _FakeSource()
    watcher.watch(source)
    source.unavailable = False
    watcher._tick()
    assert source.probes == 0 and not watcher.is_watched(source)


def test_main_window_warns_in_red_and_recovers_by_itself(qapp, tmp_path):
    from frameviewer.ui.main_window import MainWindow

    window = MainWindow()
    window.show()
    source = _image_source(tmp_path)
    window.set_source(source)
    window.show_index(1)
    shown = window._raw
    assert window.cur == 1 and shown is not None
    banner = window._primary_frame.offline_label
    assert not banner.isVisible()

    real_get = source.get
    calls = []

    def offline_get(idx):
        calls.append(idx)
        source.unavailable = True
        return None

    source.get = offline_get
    source.probe = lambda: False
    window._prefetch_cache.clear()
    window.show_index(2)
    assert window.cur == 1 and window._raw is shown
    assert banner.isVisible()
    assert "coupee" in window.statusBar().currentMessage()
    assert source_watcher().is_watched(source)

    def online_get(idx):
        return real_get(idx)

    def probe():
        source.unavailable = False
        return True

    source.get = online_get
    source.probe = probe
    source_watcher()._tick()
    assert _wait(qapp, lambda: window.cur == 2)
    assert not banner.isVisible()
    assert "retablie" in window.statusBar().currentMessage()
    assert not source_watcher().is_watched(source)
    window.close()
