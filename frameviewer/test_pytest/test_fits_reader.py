#### Aurelien Texier
#### Date : 2026-10-19
#### Obj  : tests du lecteur FITS
from __future__ import annotations

import numpy as np
import pytest

from frameviewer.core.feature_registry import operation_for_kind, supports_path
from frameviewer.core.fits_reader import FitsSequence
from frameviewer.core.sources import SpecializedSource, frame_info


def _card(key: str, value: object = None) -> bytes:
    if value is None:
        return key.ljust(80).encode("ascii")
    if isinstance(value, bool):
        text = "T" if value else "F"
    elif isinstance(value, str):
        text = f"'{value:<8}'"
    else:
        text = str(value)
    return f"{key:<8}= {text:>20}".ljust(80).encode("ascii")


def _hdu(cards: list[tuple], data: bytes = b"") -> bytes:
    header = b"".join(_card(k, v) for k, v in cards) + _card("END")
    header += b" " * (-len(header) % 2880)
    return header + data + b"\0" * (-len(data) % 2880)


def _image_cards(arr: np.ndarray, bitpix: int, *, primary: bool, extra=()) -> list[tuple]:
    first = [("SIMPLE", True)] if primary else [("XTENSION", "IMAGE")]
    dims = list(reversed(arr.shape))  # NAXIS1 = fastest axis = columns
    cards = first + [("BITPIX", bitpix), ("NAXIS", len(dims))]
    cards += [(f"NAXIS{i}", d) for i, d in enumerate(dims, 1)]
    if not primary:
        cards += [("PCOUNT", 0), ("GCOUNT", 1)]
    return cards + list(extra)


def _image(arr: np.ndarray, bitpix: int, *, primary: bool, extra=()) -> bytes:
    data = arr.astype(arr.dtype.newbyteorder(">")).tobytes()
    return _hdu(_image_cards(arr, bitpix, primary=primary, extra=extra), data)


def _empty_primary() -> bytes:
    return _hdu([("SIMPLE", True), ("BITPIX", 8), ("NAXIS", 0), ("EXTEND", True)])


def _write(tmp_path, name: str, content: bytes) -> str:
    path = tmp_path / name
    path.write_bytes(content)
    return str(path)


def test_registry_routes_fits_extensions_without_writer(tmp_path):
    for ext in (".fits", ".fit", ".fts", ".FITS"):
        assert supports_path(str(tmp_path / f"a{ext}"), "sequence_format")
    writer = operation_for_kind("sequence_format", "writer")
    assert writer is None or "fits" not in writer.__module__


def test_extensions_keep_matlab_orientation(tmp_path):
    a = np.arange(15, dtype=np.int32).reshape(3, 5)  # 3 rows, 5 columns
    b = a[::-1].copy()
    path = _write(
        tmp_path,
        "seq.fits",
        _empty_primary() + _image(a, 32, primary=False) + _image(b, 32, primary=False),
    )
    src = SpecializedSource(path)
    try:
        assert src.count == 2
        np.testing.assert_array_equal(src.get(0), a)
        np.testing.assert_array_equal(src.get(1), b)
        assert src.get(0).dtype == np.int32
        assert src.get(2) is None
    finally:
        src.close()


def test_valued_keywords_reach_the_frame_info_bar(tmp_path):
    a = np.zeros((2, 3), np.int16)
    extra = [
        ("OBJECT", "M31"),
        ("EXPTIME", 12.5),
        ("DATE-OBS", "2026-10-19T20:00:00"),
        ("COMMENT",),  # free text, not metadata
        ("BZERO", 0),
    ]
    image = _image_cards(a, 16, primary=False)
    header = b"".join(_card(*c) for c in image + extra) + _card("END")
    header += b" " * (-len(header) % 2880)
    data = a.astype(">i2").tobytes()
    content = _empty_primary() + header + data + b"\0" * (-len(data) % 2880)
    src = SpecializedSource(_write(tmp_path, "meta.fits", content))
    try:
        assert src.frame_metadata(0) == [
            "HDU 1",
            "OBJECT=M31",
            "EXPTIME=12.5",
            "DATE-OBS=2026-10-19T20:00:00",
        ]
        info = frame_info(src, 0, src.get(0))
        assert info.endswith(
            "HDU 1  |  OBJECT=M31  |  EXPTIME=12.5  |  DATE-OBS=2026-10-19T20:00:00"
        )
    finally:
        src.close()


def test_cube_gives_one_frame_per_plane(tmp_path):
    cube = np.arange(4 * 2 * 3, dtype=np.int16).reshape(4, 2, 3)
    seq = FitsSequence(_write(tmp_path, "cube.fits", _image(cube, 16, primary=True)))
    try:
        assert seq.count == 4
        for k in range(4):
            np.testing.assert_array_equal(seq.get(k), cube[k])
        assert seq.frame_metadata(2) == ["HDU 0 plan 3/4"]
    finally:
        seq.close()


def test_bzero_convention_restores_exact_uint16(tmp_path):
    physical = np.array([[0, 1, 32768, 65535]], dtype=np.uint16)
    stored = (physical.astype(np.int32) - 32768).astype(np.int16)
    content = _image(stored, 16, primary=True, extra=[("BZERO", 32768), ("BSCALE", 1)])
    seq = FitsSequence(_write(tmp_path, "u16.fits", content))
    try:
        out = seq.get(0)
        assert out.dtype == np.uint16
        np.testing.assert_array_equal(out, physical)
    finally:
        seq.close()


def test_bscale_gives_float_physical_values(tmp_path):
    stored = np.array([[0, 10], [20, 30]], dtype=np.int16)
    content = _image(stored, 16, primary=True, extra=[("BZERO", 1.5), ("BSCALE", 0.5)])
    seq = FitsSequence(_write(tmp_path, "scaled.fits", content))
    try:
        np.testing.assert_allclose(seq.get(0), stored * 0.5 + 1.5)
    finally:
        seq.close()


def test_float_image_and_trailing_padding(tmp_path):
    a = np.array([[0.25, np.nan], [-1.0, 3.5]], dtype=np.float32)
    content = _image(a, -32, primary=True) + b"\0" * 2880
    seq = FitsSequence(_write(tmp_path, "float.fits", content))
    try:
        assert seq.count == 1
        np.testing.assert_array_equal(seq.get(0), a)
    finally:
        seq.close()


def test_table_only_file_is_rejected_clearly(tmp_path):
    table = _hdu(
        [
            ("XTENSION", "BINTABLE"),
            ("BITPIX", 8),
            ("NAXIS", 2),
            ("NAXIS1", 4),
            ("NAXIS2", 2),
            ("PCOUNT", 0),
            ("GCOUNT", 1),
            ("TFIELDS", 1),
            ("ZIMAGE", True),
        ],
        b"\0" * 8,
    )
    path = _write(tmp_path, "packed.fits", _empty_primary() + table)
    with pytest.raises(IOError, match="compressees"):
        FitsSequence(path)


def test_truncated_header_raises(tmp_path):
    content = _image(np.zeros((2, 2), np.uint8), 8, primary=True)[:1000]
    with pytest.raises(IOError):
        FitsSequence(_write(tmp_path, "cut.fits", content))
