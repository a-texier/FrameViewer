# -*- coding: utf-8 -*-
#### Aurelien Texier
#### Date : 2026-10-19
#### Obj  : lecture des images FITS non compressees
"""Reader for uncompressed FITS images (Flexible Image Transport System).

A FITS file is a chain of HDUs (header + data), each padded to 2880-byte
blocks. Every image HDU becomes one frame; a cube (NAXIS3 > 1) contributes one
frame per plane. Frames are read on demand, the file is never loaded whole.

Orientation follows MATLAB ``fits.readImg``: NAXIS2 rows by NAXIS1 columns,
first stored row at the top.

Only the uncompressed image subset is read. Tile-compressed images (fpack)
and tables are stored as binary tables: they are skipped, and a file holding
nothing else raises an explicit error.
"""

from __future__ import annotations

import os

import numpy as np

from frameviewer.core.io_utils import ReopeningFile

BLOCK = 2880
CARD = 80

_DTYPES = {8: ">u1", 16: ">i2", 32: ">i4", 64: ">i8", -32: ">f4", -64: ">f8"}


def _parse_value(raw: str):
    """Decode a card value: quoted string, logical, int or float."""
    text = raw.strip()
    if text.startswith("'"):
        end = text.find("'", 1)
        return text[1:end].rstrip() if end > 0 else text[1:]
    text = text.split("/", 1)[0].strip()
    if text in ("T", "F"):
        return text == "T"
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return float(text.replace("D", "E"))
    except ValueError:
        return text


def _read_header(f) -> dict | None:
    """Read one header from the current position.

    Returns None at end of file, or when the next block does not open an HDU
    (some writers pad the file with extra blocks after the last one)."""
    cards: dict = {}
    first = True
    while True:
        block = f.read(BLOCK)
        if first and (len(block) < CARD or block[:8].strip() not in (b"SIMPLE", b"XTENSION")):
            return None
        first = False
        if len(block) < BLOCK:
            raise IOError("FITS tronque : en-tete incomplet.")
        for i in range(0, BLOCK, CARD):
            card = block[i : i + CARD].decode("ascii", "replace")
            key = card[:8].strip()
            if key == "END":
                return cards
            if card[8:10] == "= " and key not in cards:
                cards[key] = _parse_value(card[10:])


def _scaled(raw: np.ndarray, bitpix: int, bzero: float, bscale: float) -> np.ndarray:
    """Apply BZERO/BSCALE, keeping the exact unsigned types where possible."""
    native = raw.astype(raw.dtype.newbyteorder("="))
    if bscale == 1 and bzero == 0:
        return native
    if bscale == 1 and bitpix == 8 and bzero == -128:
        return (native ^ np.uint8(0x80)).view(np.int8)
    if bscale == 1 and bitpix in (16, 32, 64) and bzero == 2 ** (bitpix - 1):
        unsigned = native.view(native.dtype.str.replace("i", "u"))
        return unsigned ^ unsigned.dtype.type(1 << (bitpix - 1))
    out = native.astype(np.float64) * bscale + bzero
    return out.astype(np.float32) if bitpix in (8, 16, -32) else out


class FitsSequence:
    """Index every image plane of a FITS file and read it on demand."""

    def __init__(self, path: str):
        self.path = path
        self._frames: list[tuple[int, tuple[int, int], int, float, float]] = []
        self._meta: list[list[str]] = []  # per frame: HDU label + keywords
        skipped_tables = 0
        size = os.path.getsize(path)
        self._f = open(path, "rb")
        try:
            hdu_num = 0
            while self._f.tell() < size:
                cards = _read_header(self._f)
                if cards is None:
                    break
                data_start = self._f.tell()
                skipped_tables += self._index_hdu(cards, data_start, hdu_num)
                self._f.seek(data_start + _padded(_data_bytes(cards)))
                hdu_num += 1
        except Exception:
            self._f.close()
            raise
        if not self._frames:
            self._f.close()
            if skipped_tables:
                raise IOError(
                    "FITS sans image lisible : seules des tables ou des images "
                    "compressees (fpack) sont presentes, non prises en charge."
                )
            raise IOError("Aucune image lisible dans le FITS.")
        self.count = len(self._frames)
        # Indexing is done: frame reads go through a handle that survives a
        # network share dropping for a few seconds.
        self._f = ReopeningFile(path, handle=self._f)

    def _index_hdu(self, cards: dict, data_start: int, hdu_num: int) -> int:
        """Register the planes of an image HDU; return 1 for a skipped table."""
        xtension = str(cards.get("XTENSION", "IMAGE")).strip().upper()
        if xtension != "IMAGE" or cards.get("GROUPS") is True:
            return 1 if xtension in ("BINTABLE", "TABLE") else 0
        bitpix = int(cards.get("BITPIX", 0))
        naxis = int(cards.get("NAXIS", 0))
        if bitpix not in _DTYPES or naxis < 2:
            return 0
        dims = [int(cards.get(f"NAXIS{i}", 0)) for i in range(1, naxis + 1)]
        if min(dims) <= 0:
            return 0
        width, height = dims[0], dims[1]
        planes = int(np.prod(dims[2:])) if naxis > 2 else 1
        plane_bytes = width * height * abs(bitpix) // 8
        bzero = float(cards.get("BZERO", 0.0))
        bscale = float(cards.get("BSCALE", 1.0))
        meta = _metadata(cards)
        for k in range(planes):
            self._frames.append(
                (data_start + k * plane_bytes, (height, width), bitpix, bzero, bscale)
            )
            label = f"HDU {hdu_num}" + (f" plan {k + 1}/{planes}" if planes > 1 else "")
            self._meta.append([label] + meta)
        return 0

    def frame_metadata(self, idx: int) -> list[str]:
        """HDU of frame ``idx`` and its valued keywords, structure excluded."""
        return list(self._meta[idx]) if 0 <= idx < len(self._meta) else []

    def get(self, idx: int) -> np.ndarray | None:
        if idx < 0 or idx >= self.count:
            return None
        offset, shape, bitpix, bzero, bscale = self._frames[idx]
        nbytes = shape[0] * shape[1] * abs(bitpix) // 8
        buf = self._f.read_at(offset, nbytes)
        if len(buf) < nbytes:
            return None
        raw = np.frombuffer(buf, dtype=_DTYPES[bitpix]).reshape(shape)
        return np.ascontiguousarray(_scaled(raw, bitpix, bzero, bscale))

    def reopen(self) -> None:
        """Fresh file handle after a network drop; OSError while unreachable."""
        self._f.reopen()

    def close(self) -> None:
        self._f.close()


def _data_bytes(cards: dict) -> int:
    """Data size of an HDU (FITS standard: |BITPIX|/8 * GCOUNT * (PCOUNT + prod NAXISn))."""
    naxis = int(cards.get("NAXIS", 0))
    if naxis == 0:
        return 0
    dims = [int(cards.get(f"NAXIS{i}", 0)) for i in range(1, naxis + 1)]
    if cards.get("GROUPS") is True and dims and dims[0] == 0:
        dims = dims[1:]  # random groups: NAXIS1 = 0 is a placeholder
    count = int(np.prod(dims)) if dims else 0
    bits = abs(int(cards.get("BITPIX", 8)))
    pcount = int(cards.get("PCOUNT", 0))
    gcount = int(cards.get("GCOUNT", 1))
    return bits // 8 * gcount * (pcount + count)


# Keywords describing the file layout or already applied to the pixels.
_STRUCTURE = {
    "SIMPLE", "BITPIX", "NAXIS", "EXTEND", "XTENSION", "PCOUNT",
    "GCOUNT", "GROUPS", "BZERO", "BSCALE",
}  # fmt: skip


def _metadata(cards: dict) -> list[str]:
    """Valued keywords (OBJECT, EXPTIME, DATE-OBS...) as "KEY=value"."""
    out = []
    for key, value in cards.items():
        if key in _STRUCTURE or (key.startswith("NAXIS") and key[5:].isdigit()):
            continue
        if isinstance(value, bool):
            value = "T" if value else "F"
        out.append(f"{key}={value}")
    return out


def _padded(nbytes: int) -> int:
    return -(-nbytes // BLOCK) * BLOCK


FEATURE_CAPABILITY = {
    "id": "fits",
    "label": "FITS",
    "kind": "sequence_format",
    "extensions": [".fits", ".fit", ".fts"],
}

FEATURE_OPERATIONS = {
    "open_source": FitsSequence,
}
