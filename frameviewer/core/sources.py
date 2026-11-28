# -*- coding: utf-8 -*-
#### Aurelien Texier
#### Date : 2026-10-11
#### Obj  : sources de medias indexees (images, video, SPECIALIZED, FITS, YUV)
"""Indexed media-source abstractions used by the rendering pipeline.

Concrete implementations cover video, image sequences, raw streams and
optional formats. A virtual source renders two inputs as a blend.
"""

import os
import time

import cv2
import numpy as np

from .io_utils import RetryPolicy, SourceUnavailableError, folder_reachable, read_file_bytes
from .feature_registry import operation_for_path
from .pipeline import blend_frames, render_frame


# Supported raw YUV layouts: identifier -> (display label, bytes per pixel).
YUV_FORMATS = {
    "gray8": ("Gris 8-bit (Y seul)", 1.0),
    "gray16le": ("Gris 16-bit little-endian (Y seul)", 2.0),
    "i420": ("YUV 4:2:0 planaire (I420 / IYUV)", 1.5),
    "nv12": ("YUV 4:2:0 semi-planaire (NV12)", 1.5),
    "yuyv": ("YUV 4:2:2 entrelace (YUYV / YUY2)", 2.0),
    "uyvy": ("YUV 4:2:2 entrelace (UYVY)", 2.0),
}


def yuv_frame_bytes(width, height, fmt):
    """Return the byte size of one raw frame, or zero for an unknown layout."""
    spec = YUV_FORMATS.get(fmt)
    if spec is None:
        return 0
    return int(round(int(width) * int(height) * spec[1]))


def decode_yuv(data, width, height, fmt):
    """Decode raw YUV or grayscale bytes into a BGR or 2D NumPy array.

    Return ``None`` for insufficient data or an unknown layout.
    """
    need = yuv_frame_bytes(width, height, fmt)
    if need <= 0:
        return None
    buf = data if isinstance(data, np.ndarray) else np.frombuffer(data, dtype=np.uint8)
    if buf.size < need:
        return None
    buf = buf[:need]
    w, h = int(width), int(height)
    if fmt == "gray8":
        return buf.reshape(h, w)
    if fmt == "gray16le":
        return buf.view("<u2").reshape(h, w)
    if fmt == "i420":
        return cv2.cvtColor(buf.reshape(h * 3 // 2, w), cv2.COLOR_YUV2BGR_I420)
    if fmt == "nv12":
        return cv2.cvtColor(buf.reshape(h * 3 // 2, w), cv2.COLOR_YUV2BGR_NV12)
    if fmt == "yuyv":
        return cv2.cvtColor(buf.reshape(h, w, 2), cv2.COLOR_YUV2BGR_YUYV)
    if fmt == "uyvy":
        return cv2.cvtColor(buf.reshape(h, w, 2), cv2.COLOR_YUV2BGR_UYVY)
    return None


def _fourcc_text(value):
    """FOURCC code reported by OpenCV as readable text ("avc1", "MJPG"...)."""
    code = int(value or 0)
    text = "".join(chr((code >> (8 * i)) & 0xFF) for i in range(4))
    text = text.strip("\x00 ")
    return text if text.isprintable() else ""


class _StreamLost(Exception):
    """A video read failed because the file itself became unreachable."""


class VideoSource:
    is_raw = False

    def __init__(self, path):
        self.path = path
        self.cap = cv2.VideoCapture(path)
        if not self.cap.isOpened():
            raise IOError(f"OpenCV ne parvient pas a ouvrir:\n{path}")
        n = int(self.cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if n <= 0:
            # Container without a frame count (some webm/mkv/ts): count it once
            # so navigation and the slider get a real length.
            n = self._count_by_grabbing(path)
        self._count = n if n > 0 else 0
        # False only when even the counting pass failed: the length is then
        # learned while decoding (see _learn_count).
        self._count_known = self._count > 0
        fps = self.cap.get(cv2.CAP_PROP_FPS)
        self._fps = float(fps) if fps and fps > 0 else 25.0
        self.codec = _fourcc_text(self.cap.get(cv2.CAP_PROP_FOURCC))
        self._next = 0
        # Some containers and codecs do not expose a reliable frame index.
        # Once random access fails, use sequential decoding with rewind as the
        # reliable fallback.
        self._seek_unreliable = False
        # True while the file cannot be reached (network share down): get()
        # then answers None without touching the share and probe() reopens.
        self.unavailable = False
        self._retry = RetryPolicy()

    @property
    def count(self):
        return self._count

    @property
    def fps(self):
        return self._fps

    @staticmethod
    def _count_by_grabbing(path):
        """Count frames with a separate capture (grab only, no conversion)."""
        cap = cv2.VideoCapture(path)
        n = 0
        try:
            while cap.isOpened() and cap.grab():
                n += 1
        finally:
            cap.release()
        return n

    def _learn_count(self, idx):
        self._next = idx + 1
        if not self._count_known:
            # Unknown length: stay one frame ahead so stepping forward keeps
            # working until a read fails and _reached_end fixes the count.
            self._count = max(self._count, idx + 2)

    def _reached_end(self, frames_read):
        """A read failed after ``frames_read`` frames: that is the real length.

        Containers often over-estimate CAP_PROP_FRAME_COUNT (VFR, mkv, ts);
        without this the last indices would keep failing.
        """
        if not self._file_reachable():
            # Network drop, not the end of the stream: keep the count.
            raise _StreamLost()
        if frames_read > 0 and (not self._count_known or frames_read < self._count):
            self._count = frames_read
            self._count_known = True

    def _get_sequential(self, idx):
        """Decode sequentially to ``idx``, rewinding only when moving backward."""
        if idx < self._next:
            self.cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            self._next = 0
        frame = None
        while self._next <= idx:
            ok, f = self.cap.read()
            if not ok:
                self._reached_end(self._next)
                return None
            frame = f
            self._next += 1
        if not self._count_known:
            self._count = max(self._count, idx + 2)
        return frame

    def _file_reachable(self):
        try:
            os.stat(self.path)
        except OSError:
            return False
        return True

    def _reopen(self):
        """Fresh capture: the old one keeps failing once its share dropped."""
        cap = cv2.VideoCapture(self.path)
        if not cap.isOpened():
            cap.release()
            raise OSError(f"OpenCV ne parvient pas a rouvrir: {self.path}")
        self.close()
        self.cap = cap
        self._next = 0

    def get(self, idx):
        """Frame ``idx``; ``None`` (and ``unavailable``) while the file is unreachable."""
        if self.unavailable:
            return None
        try:
            try:
                return self._get_frame(idx)
            except _StreamLost:
                self._retry.call(lambda: os.stat(self.path))
                self._reopen()
                return self._get_frame(idx)
        except (_StreamLost, OSError):
            self.unavailable = True
            return None

    def probe(self):
        """One reconnection attempt (blocking, meant for a worker thread)."""
        try:
            self._reopen()
        except OSError:
            return False
        self._retry.failing = False
        self.unavailable = False
        return True

    def _get_frame(self, idx):
        if idx < 0:
            idx = 0
        if self._seek_unreliable:
            return self._get_sequential(idx)
        # Fast path for ordinary sequential playback.
        if idx == self._next:
            ok, frame = self.cap.read()
            if ok:
                self._learn_count(idx)
                return frame
            return self._get_sequential(idx)
        # Try native random access first.
        self.cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
        self._next = idx
        ok, frame = self.cap.read()
        if ok:
            self._learn_count(idx)
            return frame
        # The seek failed: either this stream cannot seek, or idx is past the
        # real end. The decoder position is unknown now, so restart from 0.
        self.cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
        self._next = 0
        frame = self._get_sequential(idx)
        if frame is not None:
            # The frame exists, only native seeking is broken for this stream.
            self._seek_unreliable = True
        return frame

    def close(self):
        # A closed source is no longer waited for (see ui/source_watch.py).
        self.unavailable = False
        try:
            self.cap.release()
        except Exception:
            pass

    @property
    def name(self):
        return os.path.basename(self.path)

    @property
    def directory(self):
        return os.path.dirname(os.path.abspath(self.path))

    @property
    def stem(self):
        return os.path.splitext(os.path.basename(self.path))[0]


def _read_frame_file(src, path):
    """Bytes of one per-frame file; flags ``src.unavailable`` on a network drop."""
    if src.unavailable:
        return None
    try:
        return read_file_bytes(path, src._retry)
    except SourceUnavailableError:
        src._lost_path = path
        src.unavailable = True
        return None


def _probe_folder(src):
    """Reconnection check for one-file-per-frame sources: the folder answers."""
    if not folder_reachable(src._lost_path or src.paths[0]):
        return False
    src._retry.failing = False
    src.unavailable = False
    return True


class ImageSequenceSource:
    is_raw = False

    def __init__(self, paths, label="sequence", directory=None, fps=12.0):
        self.paths = list(paths)
        if not self.paths:
            raise IOError("Sequence d'images vide.")
        self._fps = fps
        self._label = label
        self._dir = directory or os.path.dirname(os.path.abspath(self.paths[0]))
        self.unavailable = False
        self._lost_path = ""
        self._retry = RetryPolicy()

    @property
    def count(self):
        return len(self.paths)

    @property
    def fps(self):
        return self._fps

    def get(self, idx):
        if idx < 0 or idx >= len(self.paths):
            return None
        data = _read_frame_file(self, self.paths[idx])
        if data is None or data.size == 0:
            return None
        try:
            return cv2.imdecode(data, cv2.IMREAD_UNCHANGED)
        except cv2.error:
            return None

    def probe(self):
        """One reconnection attempt (blocking, meant for a worker thread)."""
        return _probe_folder(self)

    def close(self):
        self.unavailable = False

    @property
    def name(self):
        return self._label

    @property
    def directory(self):
        return self._dir

    @property
    def stem(self):
        return self._label


class YuvSource:
    """Raw YUV/grayscale file sequence with one file per frame.

    Raw media has no header, so the import dialog supplies geometry and layout.
    Frames are read and decoded on demand.
    """

    is_raw = False

    def __init__(self, paths, width, height, fmt, label="yuv", directory=None, fps=12.0):
        self.paths = list(paths)
        if not self.paths:
            raise IOError("Sequence YUV vide.")
        self.width = int(width)
        self.height = int(height)
        self.fmt = fmt
        self._fps = fps
        self._label = label
        self._dir = directory or os.path.dirname(os.path.abspath(self.paths[0]))
        self.unavailable = False
        self._lost_path = ""
        self._retry = RetryPolicy()

    @property
    def count(self):
        return len(self.paths)

    @property
    def fps(self):
        return self._fps

    def get(self, idx):
        if idx < 0 or idx >= len(self.paths):
            return None
        data = _read_frame_file(self, self.paths[idx])
        if data is None:
            return None
        return decode_yuv(data, self.width, self.height, self.fmt)

    def probe(self):
        """One reconnection attempt (blocking, meant for a worker thread)."""
        return _probe_folder(self)

    def close(self):
        self.unavailable = False

    @property
    def name(self):
        return self._label

    @property
    def directory(self):
        return self._dir

    @property
    def stem(self):
        return self._label


class SpecializedSource:
    """Random-access optional sequence source preserving native frame types."""

    is_raw = True

    def __init__(self, path):
        open_source = operation_for_path(path, "open_source", kind="sequence_format")
        if open_source is None:
            raise IOError("Module specialized_reader indisponible.")
        self.path = path
        self.seq = open_source(path)
        self._fps = 25.0
        self.unavailable = False

    @property
    def count(self):
        return self.seq.count

    @property
    def fps(self):
        return self._fps

    def get(self, idx):
        """Frame ``idx``; ``None`` (and ``unavailable``) while the file is unreachable."""
        if self.unavailable:
            return None
        try:
            return self.seq.get(idx)
        except SourceUnavailableError:
            self.unavailable = True
            return None

    def probe(self):
        """One reconnection attempt (blocking, meant for a worker thread)."""
        reopen = getattr(self.seq, "reopen", None)
        try:
            if callable(reopen):
                reopen()
            else:
                os.stat(self.path)
        except OSError:
            return False
        self.unavailable = False
        return True

    def frame_metadata(self, idx):
        """Per-frame metadata from the format reader, [] when it has none."""
        fn = getattr(self.seq, "frame_metadata", None)
        return fn(idx) if callable(fn) else []

    def close(self):
        self.unavailable = False
        try:
            self.seq.close()
        except Exception:
            pass

    @property
    def name(self):
        return os.path.basename(self.path)

    @property
    def directory(self):
        return os.path.dirname(os.path.abspath(self.path))

    @property
    def stem(self):
        return os.path.splitext(os.path.basename(self.path))[0]


def frame_path(src, idx):
    """File holding frame ``idx``: one file per frame, else the media file."""
    paths = getattr(src, "paths", None)
    if paths:
        return paths[idx] if 0 <= idx < len(paths) else ""
    return str(getattr(src, "path", "") or "")


def frame_info(src, idx, frame=None, display_scale=1.0):
    """One-line description of frame ``idx`` for the info bar under a view.

    File, size, sample type, codec, fps, position and time stamp. For one
    file per frame the time stamp is the file modification time; for a single
    media file it is the position at the nominal frame rate.
    """
    if src is None:
        return ""
    parts = []
    path = frame_path(src, idx)
    if path:
        parts.append(path)
    if frame is not None:
        h, w = frame.shape[:2]
        channels = frame.shape[2] if frame.ndim == 3 else 1
        size = f"{w}x{h}"
        if display_scale and display_scale < 1.0:
            size += f" (1:{round(1.0 / display_scale)})"
        parts.append(size)
        parts.append(f"{frame.dtype} {channels}ch")
    codec = getattr(src, "codec", "")
    if codec:
        parts.append(codec)
    fps = float(getattr(src, "fps", 0.0) or 0.0)
    if fps > 0:
        parts.append(f"{fps:.2f} fps")
    count = int(getattr(src, "count", 0) or 0)
    parts.append(f"frame {idx}/{max(0, count - 1)}" if count else f"frame {idx}")
    if getattr(src, "paths", None) and path:
        try:
            stamp = time.localtime(os.path.getmtime(path))
            parts.append(time.strftime("%Y-%m-%d %H:%M:%S", stamp))
        except OSError:
            pass
    elif fps > 0:
        parts.append(f"t={idx / fps:.3f} s")
    # Formats with per-frame headers (FITS) : HDU and valued keywords. The bar
    # elides the line ; its tooltip shows everything.
    metadata = getattr(src, "frame_metadata", None)
    if callable(metadata):
        parts.extend(metadata(idx))
    return "  |  ".join(parts)


def describe_source(src):
    """Return a human-readable source description for export dialogs."""
    if src is None:
        return "Aucune source"
    if isinstance(src, SpecializedSource):
        kind = "SPECIALIZED (données brutes)"
    elif isinstance(src, VideoSource):
        kind = "Vidéo"
    elif isinstance(src, ImageSequenceSource):
        kind = "Sequence d'images"
    elif isinstance(src, YuvSource):
        kind = f"Séquence YUV brute ({src.fmt})"
    else:
        kind = type(src).__name__
    extra = []
    if isinstance(src, VideoSource):
        ext = os.path.splitext(src.path)[1].upper().lstrip(".")
        if ext:
            extra.append(ext)
    elif isinstance(src, ImageSequenceSource) and src.paths:
        ext = os.path.splitext(src.paths[0])[1].upper().lstrip(".")
        if ext:
            extra.append(ext)
    try:
        f0 = src.get(0)
        if f0 is not None:
            h, w = f0.shape[:2]
            ch = f0.shape[2] if f0.ndim == 3 else 1
            extra.append(f"{w}×{h}")
            extra.append(f"{f0.dtype} / {ch}ch")
    except Exception:
        pass
    extra.append(f"{src.count} frames")
    extra.append(f"{src.fps:.1f} fps")
    return kind + ("  —  " + " · ".join(extra) if extra else "")


class FusionSource:
    """Virtual source that blends two rendered sources frame by frame.

    It exposes the composition as a regular exportable source and captures the
    source display windows when created.
    """

    def __init__(
        self,
        src_a,
        rp_a,
        src_b,
        rp_b,
        lut_data,
        cube_lut,
        cube_size,
        full_range,
        filters,
        alpha,
        mode="alpha",
    ):
        self._a = src_a
        self._b = src_b
        self._rpa = rp_a  # Display window for source A.
        self._rpb = rp_b
        self._lut = lut_data
        self._cube = cube_lut
        self._csize = cube_size
        self._full = full_range
        self._filters = filters
        self._alpha = float(alpha)
        self._mode = mode
        na = src_a.count if src_a else 0
        nb = src_b.count if src_b else 0
        self._count = min(na, nb) if (na and nb) else max(na, nb)
        self.fps = getattr(src_a, "fps", 25.0) or 25.0
        self.name = "Fusion (A+B)"

    @property
    def count(self):
        return self._count

    @property
    def directory(self):
        return getattr(self._a, "directory", "")

    @property
    def stem(self):
        return "fusion"

    def _rend(self, src, rp, idx):
        raw = src.get(idx) if src else None
        if raw is None:
            return None
        bgr = render_frame(
            raw, rp[0], rp[1], self._lut, self._cube, self._csize, self._full, self._filters
        )
        if bgr.ndim == 2:
            bgr = cv2.cvtColor(bgr, cv2.COLOR_GRAY2BGR)
        return bgr

    def get(self, idx):
        a = self._rend(self._a, self._rpa, idx)
        b = self._rend(self._b, self._rpb, idx)
        return blend_frames(a, b, self._alpha, self._mode)

    def close(self):
        pass
