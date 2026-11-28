# -*- coding: utf-8 -*-
#### Aurelien Texier
#### Date : 2026-11-11
#### Obj  : lecture par tranches d'un CSV trie par frame, sans le charger en entier
"""Read a frame-sorted CSV by slices, without loading the whole file.

Plugins may receive CSV files of several hundred MB. Loading them fully
costs seconds at startup and as much RAM as the file. ``FrameCsv`` keeps only
an open file handle: the rows of a frame are found by binary search on byte
offsets (the frame column must be sorted, ascending), then read in blocks of
consecutive frames. A few blocks stay in memory, so playing forward or
stepping +1 costs one read per block, not one per frame.

Thread-safe: plugins with a prefetch thread may call it from both threads.
"""

import csv
import io
import os
import threading
import time
from collections import OrderedDict

DEFAULT_BLOCK_FRAMES = 64
DEFAULT_MAX_BLOCKS = 4
RETRY_DELAYS = (0.2, 1.0)  # seconds between attempts after an OSError


class FrameCsv:
    """Rows of a CSV grouped by its integer ``frame_col``, read on demand.

    ``rows(frame)`` returns the rows of one frame as lists of strings, in
    file order; ``columns`` gives their names. Missing frames return ``[]``.
    """

    def __init__(
        self,
        path: str | os.PathLike,
        frame_col: str = "frame",
        block_frames: int = DEFAULT_BLOCK_FRAMES,
        max_blocks: int = DEFAULT_MAX_BLOCKS,
    ) -> None:
        self.path = os.fspath(path)
        self.block_frames = max(1, int(block_frames))
        self.max_blocks = max(1, int(max_blocks))
        self._lock = threading.Lock()
        self._blocks: OrderedDict[int, dict[int, list[list[str]]]] = OrderedDict()
        self._f = self._open()
        header = self._f.readline()
        self.columns = next(csv.reader([header.decode("utf-8-sig")]), [])
        if frame_col not in self.columns:
            self._f.close()
            raise ValueError(f"{self.path}: colonne '{frame_col}' absente de l'entete")
        self._frame_pos = self.columns.index(frame_col)
        self._data_start = self._f.tell()
        self._size = self._file_size()
        self.first, self.last = self._bounds()

    # ------------------------------------------------------------ public
    @property
    def frame_count(self) -> int:
        """Number of frames from ``first`` to ``last`` (0 for an empty file)."""
        return 0 if self.first is None else self.last - self.first + 1

    def rows(self, frame: int) -> list[list[str]]:
        """Rows of ``frame``; loads the block holding it when needed."""
        frame = int(frame)
        if self.first is None or frame < self.first or frame > self.last:
            return []
        key = (frame - self.first) // self.block_frames
        with self._lock:
            block = self._blocks.get(key)
            if block is None:
                lo = self.first + key * self.block_frames
                block = self._read_block(lo, lo + self.block_frames)
                self._blocks[key] = block
                while len(self._blocks) > self.max_blocks:
                    self._blocks.popitem(last=False)
            else:
                self._blocks.move_to_end(key)
            return block.get(frame, [])

    def close(self) -> None:
        with self._lock:
            self._blocks.clear()
            self._f.close()

    def __enter__(self) -> "FrameCsv":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    # ------------------------------------------------------------ internals
    def _frame_of(self, line: bytes) -> int | None:
        """Frame number of a raw line, or None for a blank or unreadable line."""
        if not line.strip():
            return None
        fields = line.split(b",", self._frame_pos + 1)
        try:
            return int(fields[self._frame_pos])
        except (IndexError, ValueError):
            return None

    def _line_at(self, pos: int) -> tuple[int, int | None]:
        """Start and frame of the first full line starting at or after ``pos``."""
        if pos <= self._data_start:
            self._f.seek(self._data_start)
        else:
            # Reading from pos - 1 skips the rest of the line holding it; when
            # pos already starts a line, only its preceding newline is read.
            self._f.seek(pos - 1)
            self._f.readline()
        while True:
            start = self._f.tell()
            line = self._f.readline()
            if not line:
                return start, None
            frame = self._frame_of(line)
            if frame is not None:
                return start, frame

    def _offset(self, frame: int) -> int:
        """Byte offset of the first line whose frame is >= ``frame``."""
        lo, hi = self._data_start, self._size
        while lo < hi:
            mid = (lo + hi) // 2
            start, found = self._line_at(mid)
            if found is None or found >= frame:
                hi = mid
            else:
                lo = start + 1
        return self._line_at(lo)[0]

    def _bounds(self) -> tuple[int | None, int | None]:
        first = self._line_at(self._data_start)[1]
        if first is None:
            return None, None
        # The last line is within the final few KB; widen until one is found.
        back = 4096
        while True:
            pos = max(self._data_start, self._size - back)
            self._f.seek(pos)
            if pos > self._data_start:
                self._f.readline()
            frames = [self._frame_of(ln) for ln in self._f.read().splitlines()]
            frames = [f for f in frames if f is not None]
            if frames:
                return first, frames[-1]
            back *= 4

    def _read_block(self, lo: int, hi: int) -> dict[int, list[list[str]]]:
        """Rows of frames ``lo`` .. ``hi - 1``, grouped by frame."""
        for delay in (*RETRY_DELAYS, None):
            try:
                return self._read_block_once(lo, hi)
            except OSError:
                if delay is None:
                    raise
            # Network share or USB key dropped: the handle is dead, a fresh
            # one may work once the drive is back.
            self._close_quietly()
            time.sleep(delay)
            self._f = self._open()
            self._size = self._file_size()
        raise AssertionError("unreachable")

    def _open(self):
        """Open the file, retrying a few times (drive waking up, share back)."""
        for delay in (*RETRY_DELAYS, None):
            try:
                return open(self.path, "rb")
            except FileNotFoundError:
                raise
            except OSError:
                if delay is None:
                    raise
                time.sleep(delay)
        raise AssertionError("unreachable")

    def _file_size(self) -> int:
        """Size in bytes. seek first: os.fstat fails (WinError 87) on some USB drivers."""
        try:
            return self._f.seek(0, os.SEEK_END)
        except OSError:
            return os.path.getsize(self.path)

    def _close_quietly(self) -> None:
        try:
            self._f.close()
        except OSError:
            pass  # handle already dead

    def _read_block_once(self, lo: int, hi: int) -> dict[int, list[list[str]]]:
        start = self._offset(lo)
        end = self._offset(hi)
        self._f.seek(start)
        text = self._f.read(end - start).decode("utf-8")
        out: dict[int, list[list[str]]] = {}
        for row in csv.reader(io.StringIO(text)):
            if not row:
                continue
            try:
                frame = int(row[self._frame_pos])
            except (IndexError, ValueError):
                continue
            out.setdefault(frame, []).append(row)
        return out
