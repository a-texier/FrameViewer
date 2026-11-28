#### Aurelien Texier
#### Date : 2026-11-11
#### Obj  : tests de la lecture des CSV par tranches (FrameCsv)
"""FrameCsv : lecture par tranches d'un CSV trie par frame."""

from __future__ import annotations

import threading

import pytest

from frameviewer.plugins.csv_slices import FrameCsv


class _Spy:
    """Enveloppe d'un fichier qui note la taille de chaque read()."""

    def __init__(self, f):
        self._f = f
        self.reads = []

    def read(self, n=-1):
        out = self._f.read(n)
        self.reads.append(len(out))
        return out

    def __getattr__(self, name):
        return getattr(self._f, name)


class _Dead:
    """Fichier dont chaque acces leve OSError, comme un lien SMB coupe."""

    def __init__(self, f):
        self._f = f

    def close(self):
        self._f.close()

    def __getattr__(self, name):
        def fail(*_a, **_k):
            raise OSError(22, "Invalid argument")

        return fail


def _write(path, frames, per_frame=3, newline="\r\n", trailing=True, header="frame,x,y"):
    lines = [header]
    for f in frames:
        for k in range(per_frame):
            lines.append(f"{f},{f * 10 + k},{k}")
    text = newline.join(lines) + (newline if trailing else "")
    path.write_bytes(text.encode("utf-8"))
    return path


@pytest.mark.parametrize("newline", ["\r\n", "\n"])
@pytest.mark.parametrize("trailing", [True, False])
def test_rows_of_every_frame_match_the_file(tmp_path, newline, trailing):
    path = _write(tmp_path / "a.csv", range(0, 200), newline=newline, trailing=trailing)
    with FrameCsv(path, block_frames=16, max_blocks=2) as data:
        assert data.columns == ["frame", "x", "y"]
        assert (data.first, data.last, data.frame_count) == (0, 199, 200)
        for f in (0, 1, 15, 16, 17, 100, 198, 199):
            assert data.rows(f) == [[str(f), str(f * 10 + k), str(k)] for k in range(3)]


def test_missing_and_out_of_range_frames_are_empty(tmp_path):
    path = _write(tmp_path / "gaps.csv", [2, 3, 7, 50])
    with FrameCsv(path, block_frames=4) as data:
        assert (data.first, data.last) == (2, 50)
        assert data.rows(0) == [] and data.rows(51) == []
        assert data.rows(5) == []
        assert [r[1] for r in data.rows(7)] == ["70", "71", "72"]
        assert len(data.rows(50)) == 3


def test_frame_column_need_not_be_first(tmp_path):
    path = tmp_path / "late.csv"
    path.write_text("x,y,frame\n1,2,0\n3,4,1\n5,6,1\n", encoding="utf-8")
    with FrameCsv(path) as data:
        assert data.rows(1) == [["3", "4", "1"], ["5", "6", "1"]]


def test_empty_file_and_missing_column(tmp_path):
    empty = tmp_path / "empty.csv"
    empty.write_text("frame,x\n", encoding="utf-8")
    with FrameCsv(empty) as data:
        assert data.frame_count == 0 and data.rows(0) == []
    with pytest.raises(ValueError):
        FrameCsv(empty, frame_col="t")


def test_memory_holds_only_a_few_blocks(tmp_path):
    path = _write(tmp_path / "big.csv", range(5000), per_frame=2)
    with FrameCsv(path, block_frames=32, max_blocks=3) as data:
        for f in range(0, 5000, 7):
            assert data.rows(f)[0][0] == str(f)
            assert len(data._blocks) <= 3
        cached = sum(len(rows) for b in data._blocks.values() for rows in b.values())
        assert cached <= 3 * 32 * 2


def test_large_file_is_never_read_whole(tmp_path):
    # ~12 Mo : une lecture complete se verrait dans la taille des read().
    path = _write(tmp_path / "large.csv", range(200_000), per_frame=4)
    with FrameCsv(path) as data:
        spy = _Spy(data._f)
        data._f = spy
        assert data.rows(123_456)[0][0] == "123456"
        assert data.rows(123_457)[0][0] == "123457"  # meme bloc : aucune lecture
        assert len(spy.reads) == 1
        assert spy.reads[0] < 64 * 4 * 40


def test_concurrent_readers_get_consistent_rows(tmp_path):
    path = _write(tmp_path / "mt.csv", range(3000))
    errors = []
    with FrameCsv(path, block_frames=8, max_blocks=2) as data:

        def worker(offset):
            for f in range(offset, 3000, 13):
                rows = data.rows(f)
                if [r[0] for r in rows] != [str(f)] * 3:
                    errors.append(f)

        threads = [threading.Thread(target=worker, args=(k,)) for k in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    assert errors == []


def test_reopens_after_a_dropped_handle(tmp_path):
    path = _write(tmp_path / "net.csv", range(100))
    with FrameCsv(path, block_frames=8) as data:
        data._f = _Dead(data._f)  # handle invalide apres une coupure du partage
        assert data.rows(40)[0][0] == "40"
        assert not isinstance(data._f, _Dead)
