"""
The 1-bit codes of every vector in the memory of the search service, compared with the query's one by one.

The HNSW index holds the same codes, but on all of V3C it is 5 GB with its links, is read in pieces from
all over the file, and does not stay in memory next to the language models on a 16 GB laptop. The codes
alone are 128 bytes per vector, 650 MB for 5.3 million, and comparing all of them takes 0.08 s there.
Nothing is skipped, and a search in one collection ranks that collection only, where the index answers
for all of them and is filtered afterwards ("discus throw" in V3C: all 4000 caption candidates were LHE's).

The index stays the way to search while the codes are being loaded, after the tables have changed, and
with CLIMB_CODES_IN_MEMORY=off.
"""

import io
import json
import os
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

import custom_logger
from db.index_ops import CENTRED_CODE, CENTRED_TABLES, PLAIN_CODE, ann_centre, measure_centre
from db.pool import connect_tuned

FORMAT = 1  # of the saved file
BLOCK = 1 << 15  # vectors compared at a time, small enough for the processor's cache
FAR = np.uint16(np.iinfo(np.uint16).max)
EXPORT_CONNECTIONS = 6
EXPORT_PARTS = 24

# table -> (its key, the table that says which video the key belongs to)
SOURCES = {"keyframe_embedding": ("keyframe_id", "keyframes"),
           "caption_embedding": ("keyframe_id", "keyframes"),
           "transcript_embedding": ("segment_id", "transcript_segment")}

# Changes with every insert, update, delete, truncate and restore. Counters, so it costs no scan and can
# be asked at every search.
DATA_VERSION = """
    SELECT (SELECT system_identifier::text FROM pg_control_system()),
           (SELECT oid::text FROM pg_database WHERE datname = current_database()),
           array_agg(concat_ws('/', t.id::oid, pg_relation_filenode(t.id), pg_stat_get_tuples_inserted(t.id),
                               pg_stat_get_tuples_updated(t.id), pg_stat_get_tuples_deleted(t.id)) ORDER BY t.id)
    FROM unnest(%s::regclass[]) AS t(id);
"""


def data_version(cur, table) -> str:
    cur.execute(DATA_VERSION, ([table, SOURCES[table][1], "videos"],))
    return json.dumps(cur.fetchone())


class Codes:
    """The codes of one table and model, and which video each belongs to."""

    def __init__(self, version, centre, ids, video, words, video_ids, collections, threads):
        self.version = version
        self.centre = centre  # float16, or None for plain codes
        self.ids = ids
        self.video = video  # per vector, its position in video_ids
        self.words = words  # [block, 64-bit word of the code, vector in the block]
        self.video_ids = video_ids
        self.collections = collections
        self._position = {video_id: at for at, video_id in enumerate(video_ids.tolist())}
        self._threads = threads

    def __len__(self):
        return len(self.ids)

    @property
    def megabytes(self) -> int:
        return (self.words.nbytes + self.ids.nbytes + self.video.nbytes) >> 20

    def code_of(self, query_vector):
        """The query's code as 64-bit words, from its pgvector literal. Halfvec arithmetic, as in the database."""
        query = np.array(json.loads(query_vector), dtype=np.float32).astype(np.float16).astype(np.float32)
        if self.centre is not None:
            query = (query - self.centre.astype(np.float32)).astype(np.float16)
        return np.packbits(query > 0).view(np.uint64)

    def _outside(self, scope):
        """Per video, whether the scope leaves it out; None when it leaves out nothing."""
        if scope is None or (scope.only is None and scope.collection is None and not scope.exclude):
            return None
        outside = np.zeros(len(self.video_ids), bool)
        if scope.only is not None:
            outside[:] = True
            outside[self._positions(scope.only)] = False
        if scope.collection is not None:
            outside |= self.collections != scope.collection
        outside[self._positions(scope.exclude)] = True
        return outside

    def _positions(self, video_ids) -> list:
        return [self._position[v] for v in video_ids if v in self._position]

    def nearest(self, query_vector, count, scope=None) -> list:
        """The ids of the `count` vectors of the scope whose codes differ least from the query's."""
        query, outside = self.code_of(query_vector), self._outside(scope)

        def compare(block):
            at = slice(block * BLOCK, min((block + 1) * BLOCK, len(self.ids)))
            size = at.stop - at.start
            words, differing = self.words[block, :, :size], np.empty(size, np.uint64)
            bits, distance = np.empty(size, np.uint8), np.zeros(size, np.uint16)
            few = np.zeros(size, np.uint8)
            for i, word in enumerate(query):
                np.bitwise_xor(words[i], word, out=differing)
                np.bitwise_count(differing, out=bits)
                few += bits
                if i % 3 == 2 or i == len(query) - 1:  # 3 x 64 bits still fit into 8
                    distance += few
                    few[:] = 0
            if outside is not None:
                distance[outside[self.video[at]]] = FAR
            return distance, np.bincount(distance[distance != FAR], minlength=len(query) * 64 + 1)

        blocks = list(self._threads.map(compare, range(len(self.words))))
        if not blocks:
            return []
        reached = np.cumsum(np.sum([histogram for _, histogram in blocks], axis=0))
        if not reached[-1]:
            return []
        cut = np.searchsorted(reached, min(count, reached[-1]))
        found = [np.flatnonzero(distance <= cut) for distance, _ in blocks]
        distances = np.concatenate([distance[near] for (distance, _), near in zip(blocks, found)])
        rows = np.concatenate([near + block * BLOCK for block, near in enumerate(found)])
        return self.ids[rows[np.argsort(distances, kind="stable")[:count]]].tolist()


def _in_blocks(codes):
    """[vector, byte] -> [block, 64-bit word, vector in the block], the last block filled up with zeros."""
    count, words = codes.shape[0], codes.shape[1] // 8
    blocks = np.zeros((-(-count // BLOCK), words, BLOCK), np.uint64)
    for block in range(len(blocks)):
        part = codes[block * BLOCK:(block + 1) * BLOCK]
        blocks[block, :, :len(part)] = np.ascontiguousarray(part).view(np.uint64).T
    return blocks


def _copy(conn, query, row):
    """The rows of a query as a structured array, through COPY's binary format; `row` describes one."""
    buffer = io.BytesIO()
    with conn.cursor() as cur:
        cur.copy_expert(f"COPY ({query}) TO STDOUT (FORMAT binary)", buffer)
    # a header of 19 bytes, and 2 at the end
    return np.frombuffer(buffer.getbuffer()[19:-2], row)


def _field(name, kind):
    return [(f"{name}_size", ">i4"), (name, kind)]


def read_from_database(conn, table, model_id, dims, threads, connect=connect_tuned) -> Codes:
    """
    Reads every vector's code. The vectors are 14 GB per table in V3C; Postgres turns them into codes
    before they leave, on several connections at once, which takes 14-19 s on the laptop.
    """
    key, owner = SOURCES[table]
    with conn.cursor() as cur:
        version = data_version(cur, table)  # first: a row that arrives from here on makes it outdated
        centre = ann_centre(cur, table, model_id)
        cur.execute("SELECT video_id, collection FROM videos ORDER BY video_id")
        videos = cur.fetchall()
        cur.execute("SELECT pg_relation_size(%s::regclass) / current_setting('block_size')::int", (table,))
        pages = cur.fetchone()[0]
    if centre is None and table in CENTRED_TABLES:
        centre = measure_centre(conn, table, model_id, dims)
    code = (PLAIN_CODE if centre is None else CENTRED_CODE).format(
        vector="embedding", dims=dims, centre=f"'{centre}'")
    row = np.dtype([("fields", ">i2"), *_field("id", ">i8"), ("code_size", ">i4"), ("bits", ">i4"),
                    ("code", np.uint8, (dims // 8,))])

    def part(i):
        first, last = pages * i // EXPORT_PARTS, pages * (i + 1) // EXPORT_PARTS
        own = connect()
        try:
            rows = _copy(own, f"SELECT {key}::int8, {code} FROM {table} WHERE model_id = {int(model_id)} "
                              f"AND ctid >= '({first},0)' AND ctid < '({last},0)'", row)
            return rows["id"].astype(np.int64), rows["code"].copy()
        finally:
            own.close()

    with ThreadPoolExecutor(EXPORT_CONNECTIONS) as reading:
        parts = list(reading.map(part, range(EXPORT_PARTS)))
    ids = np.concatenate([part_ids for part_ids, _ in parts])
    codes = np.concatenate([part_codes for _, part_codes in parts])
    del parts

    owners = _copy(conn, f"SELECT o.{key}::int8, v.position::int4 FROM {owner} o JOIN (SELECT video_id, "
                         f"row_number() OVER (ORDER BY video_id) - 1 AS position FROM videos) v "
                         f"USING (video_id)",
                   np.dtype([("fields", ">i2"), *_field("id", ">i8"), *_field("video", ">i4")]))
    order = np.argsort(owners["id"])
    video = owners["video"][order][np.searchsorted(owners["id"], ids, sorter=order)].astype(np.int32)
    return Codes(version, None if centre is None else np.array(json.loads(centre), np.float16), ids, video,
                 _in_blocks(codes), np.array([v for v, _ in videos]), np.array([c for _, c in videos]), threads)


def save(codes, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    writing = path.with_name(f"{path.stem}.{os.getpid()}.writing.npz")
    try:
        np.savez(writing, format=FORMAT, version=codes.version, ids=codes.ids, video=codes.video,
                 words=codes.words, video_ids=codes.video_ids, collections=codes.collections,
                 **({} if codes.centre is None else {"centre": codes.centre}))
        writing.replace(path)
    finally:
        writing.unlink(missing_ok=True)


def load(path, version, threads):
    """The saved codes, or None when there are none for this state of the database."""
    if not path.is_file():
        return None
    try:
        with np.load(path) as saved:
            if int(saved["format"]) != FORMAT or str(saved["version"]) != version:
                return None
            return Codes(version, saved["centre"] if "centre" in saved else None,
                         *(saved[name] for name in ("ids", "video", "words", "video_ids", "collections")),
                         threads)
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as e:
        custom_logger.get_logger("codes").warning(f"{path} is damaged, reading the database instead: {e}")
        return None


class CodeStore:
    """The codes the search service has loaded. Until a table's are, `of` says None and the index answers."""

    def __init__(self, wanted, directory, threads, connect=connect_tuned):
        """`wanted` lists (table, model_id, dims)."""
        self._wanted = wanted
        self._directory = Path(directory)
        self._connect = connect
        self._threads = ThreadPoolExecutor(threads)
        self._loaded = {}
        self._logger = custom_logger.get_logger("codes")

    def load_in_background(self):
        thread = threading.Thread(target=self.load, daemon=True, name="codes")
        thread.start()
        return thread

    def load(self):
        for table, model_id, dims in self._wanted:
            try:
                self._load_one(table, model_id, dims)
            except Exception as e:
                self._logger.error(f"No codes of {table} in memory, its index is used instead: {e}")

    def _load_one(self, table, model_id, dims):
        started, path = time.monotonic(), self._directory / f"{table}_m{model_id}.npz"
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                version = data_version(cur, table)
            codes = load(path, version, self._threads)
            read_new = codes is None
            if read_new:
                self._logger.info(f"Reading the codes of {table} from the database, once per change of its rows...")
                codes = read_from_database(conn, table, model_id, dims, self._threads, self._connect)
        finally:
            conn.close()
        self._loaded[table, model_id] = codes
        self._logger.info(f"{len(codes)} codes of {table} in memory ({codes.megabytes} MB) after "
                          f"{time.monotonic() - started:.1f} s")
        if read_new:
            save(codes, path)

    def of(self, cur, table, model_id):
        """The codes of a table, or None when they are not loaded or its rows have changed since."""
        codes = self._loaded.get((table, model_id))
        if codes is None or data_version(cur, table) == codes.version:
            return codes
        if self._loaded.pop((table, model_id), None):
            self._logger.warning(f"{table} has changed since its codes were loaded. Searching with its index "
                                 f"until the search service starts again.")
        return None
