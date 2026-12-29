"""The codes in memory (retrieval/codes.py): what they find, and when they are not to be used."""

from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest

from retrieval import codes as codes_module
from retrieval.codes import BLOCK, Codes, CodeStore, _in_blocks, load, save
from retrieval.retrievers import Scope

DIMS = 128
THREADS = ThreadPoolExecutor(3)
VIDEOS = np.array(["00001", "00002", "LHE01", "MVK_1"])
COLLECTIONS = np.array(["V3C", "V3C", "LHE", "MVK"])


def text_of(vector):
    return "[" + ",".join(f"{x:.6f}" for x in vector) + "]"


def make(count, centre=None, seed=0, version="v1"):
    rng = np.random.default_rng(seed)
    vectors = rng.normal(size=(count, DIMS)).astype(np.float16)
    shifted = vectors if centre is None else (vectors.astype(np.float32) - centre).astype(np.float16)
    ids = rng.permutation(count).astype(np.int64) + 1000
    video = rng.integers(0, len(VIDEOS), count).astype(np.int32)
    packed = np.packbits(shifted > 0, axis=1)
    return Codes(version, centre, ids, video, _in_blocks(packed), VIDEOS, COLLECTIONS, THREADS), shifted > 0, vectors


def by_hand(codes, bits, query_bits, count, keep=None):
    """The sorted distances of the best `count`, and which ids lie below the last one."""
    distance = (bits != query_bits).sum(1)
    rows = np.arange(len(bits)) if keep is None else np.flatnonzero(keep)
    best = rows[np.argsort(distance[rows], kind="stable")][:count]
    return distance, sorted(distance[best].tolist())


@pytest.mark.parametrize("count", [1, 70, BLOCK - 1, BLOCK, BLOCK + 1, 2 * BLOCK + 500])
def test_nearest_is_what_comparing_everything_by_hand_gives(count):
    codes, bits, vectors = make(count)
    at = {i: row for row, i in enumerate(codes.ids.tolist())}
    for query in (vectors[0], vectors[-1], -vectors[count // 2]):
        for wanted in (1, 50, 4000):
            got = codes.nearest(text_of(query), wanted)
            distance, best = by_hand(codes, bits, np.asarray(query) > 0, wanted)
            assert len(got) == len(set(got)) == min(wanted, count)
            assert [distance[at[i]] for i in got] == best  # closest first


def test_a_scope_is_ranked_on_its_own_and_not_filtered_afterwards():
    codes, bits, vectors = make(5000)
    video_of = dict(zip(codes.ids.tolist(), VIDEOS[codes.video].tolist()))
    query = text_of(vectors[7])

    def videos(scope, count=600):
        got = codes.nearest(query, count, scope)
        return len(got), {video_of[i] for i in got}

    assert videos(Scope(collection="V3C")) == (600, {"00001", "00002"})
    assert videos(Scope(collection="V3C", exclude=("00001",))) == (600, {"00002"})
    assert videos(Scope(only=("LHE01", "MVK_1"))) == (600, {"LHE01", "MVK_1"})
    assert videos(Scope(only=("LHE01", "MVK_1"), collection="MVK")) == (600, {"MVK_1"})
    assert videos(Scope(exclude=("not there",)))[1] == set(VIDEOS)
    assert videos(Scope(only=())) == (0, set())
    # fewer than asked for: all of them, and nothing from outside
    count, found = videos(Scope(collection="MVK"), 4000)
    assert count == int((codes.video == 3).sum()) and found == {"MVK_1"}


def test_the_furthest_code_there_is_still_counts():
    """All bits differ; must not be mistaken for a vector the scope leaves out."""
    codes, _, vectors = make(300)
    opposite = Codes("v", None, codes.ids[:1], codes.video[:1], _in_blocks(np.packbits(vectors[:1] > 0, axis=1)),
                     VIDEOS, COLLECTIONS, THREADS)
    assert opposite.nearest(text_of(-vectors[0]), 10) == codes.ids[:1].tolist()


def test_the_centre_is_subtracted_from_the_query_too():
    centre = np.full(DIMS, 0.8, np.float16)
    codes, bits, vectors = make(4000, centre)
    at = {i: row for row, i in enumerate(codes.ids.tolist())}
    got = codes.nearest(text_of(vectors[3]), 20)
    assert at[got[0]] == 3
    distance, best = by_hand(codes, bits, (vectors[3].astype(np.float32) - centre) > 0, 20)
    assert [distance[at[i]] for i in got] == best


def test_no_vectors_find_nothing():
    codes, _, vectors = make(1)
    empty = Codes("v", None, codes.ids[:0], codes.video[:0], _in_blocks(np.zeros((0, DIMS // 8), np.uint8)),
                  VIDEOS, COLLECTIONS, THREADS)
    assert empty.nearest(text_of(vectors[0]), 10) == []


@pytest.mark.parametrize("centre", [None, np.full(DIMS, 0.1, np.float16)])
def test_saved_codes_come_back_the_same_and_only_for_the_same_data(tmp_path, centre):
    codes, _, vectors = make(3000, centre)
    path = tmp_path / "codes" / "t_m1.npz"
    assert load(path, "v1", THREADS) is None
    save(codes, path)
    again = load(path, "v1", THREADS)
    query = text_of(vectors[5])
    assert again.nearest(query, 100, Scope(collection="V3C")) == codes.nearest(query, 100, Scope(collection="V3C"))
    assert load(path, "v2", THREADS) is None
    assert [p.name for p in path.parent.iterdir()] == ["t_m1.npz"], "something was left behind"


class Conn:
    def cursor(self):
        return self

    __enter__ = lambda self: self
    __exit__ = close = lambda self, *_: None


def store_on(tmp_path, monkeypatch, versions, read):
    monkeypatch.setattr(codes_module, "data_version", lambda cur, table: versions[table])
    monkeypatch.setattr(codes_module, "read_from_database", read)
    return CodeStore([("a", 1, DIMS), ("b", 1, DIMS)], tmp_path, 2, connect=Conn)


def test_codes_are_dropped_when_the_table_changes_and_read_once_per_change(tmp_path, monkeypatch):
    versions, reads = {"a": "a1", "b": "b1"}, []

    def read(conn, table, *_):
        reads.append(table)
        return make(100, version=versions[table])[0]

    store = store_on(tmp_path, monkeypatch, versions, read)
    assert store.of(None, "a", 1) is None  # not loaded yet
    store.load()
    assert store.of(None, "a", 1) and store.of(None, "b", 1) and reads == ["a", "b"]

    versions["b"] = "b2"
    assert store.of(None, "b", 1) is None and store.of(None, "a", 1)
    versions["b"] = "b1"
    assert store.of(None, "b", 1) is None, "back only after the next start"

    versions["b"] = "b3"
    store_on(tmp_path, monkeypatch, versions, read).load()  # the next start of the service
    assert reads == ["a", "b", "b"]


def test_a_table_that_cannot_be_read_leaves_the_others_alone(tmp_path, monkeypatch):
    def read(conn, table, *_):
        if table == "a":
            raise RuntimeError("boom")
        return make(100, version="b1")[0]

    store = store_on(tmp_path, monkeypatch, {"a": "a1", "b": "b1"}, read)
    store.load()
    assert store.of(None, "a", 1) is None and store.of(None, "b", 1)


def test_a_damaged_file_is_read_again(tmp_path, monkeypatch):
    (tmp_path / "a_m1.npz").write_bytes(b"half a file")
    store = store_on(tmp_path, monkeypatch, {"a": "a1", "b": "b1"}, lambda *_: make(100, version="a1")[0])
    store.load()
    assert store.of(None, "a", 1)
