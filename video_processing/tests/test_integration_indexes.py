"""
`index build` in a database of its own, from what an older CLIMB left behind to today's codes.

Every query has to be shaped exactly like the index it should use, the centre included. If the two
drift apart nothing fails: Postgres scans the table instead, which on 5.3 million captions takes
seconds and on this test's 4000 looks fine. So the plan is checked, not the speed.
"""

import uuid

import numpy as np
import psycopg2
import pytest

from config import Config
from db import index_ops
from db.migrate import run_migrations
from retrieval import retrievers
from retrieval.retrievers import CAPTION_ANN, CAPTION_RERANK

pytestmark = pytest.mark.integration

TABLE, MODEL, DIMS, ROWS = "caption_embedding", 11, 1024, 4000


def text_of(vector):
    return "[" + ",".join(f"{x:.6f}" for x in vector) + "]"


def cone(rng, basis, average, n):
    """Unit vectors the way the text model makes them: close to one average, 0.88 long."""
    x = rng.standard_normal((n, len(basis))) @ basis
    x = 0.88 * average + 0.475 * x / np.linalg.norm(x, axis=1, keepdims=True)
    return x / np.linalg.norm(x, axis=1, keepdims=True)


@pytest.fixture(scope="module")
def own_db():
    """(connection, stored vectors, query vectors), with the plain index of an older CLIMB."""
    conf, name = Config(), f"climb_test_{uuid.uuid4().hex[:8]}"

    def connect(database):
        return psycopg2.connect(dbname=database, user=conf.db_user, password=conf.db_password,
                                host=conf.db_host, port=conf.db_port)
    try:
        admin = connect("postgres")
    except psycopg2.OperationalError:
        pytest.skip("database not reachable")
    admin.autocommit = True
    admin.cursor().execute(f"CREATE DATABASE {name}")
    try:
        conn = connect(name)
        with conn.cursor() as cur:
            cur.execute("CREATE EXTENSION IF NOT EXISTS vector; CREATE EXTENSION IF NOT EXISTS pg_trgm;")
        conn.commit()
        run_migrations(conn)

        rng = np.random.default_rng(0)
        basis = np.linalg.qr(rng.standard_normal((DIMS, 64)))[0].T
        average = rng.standard_normal(DIMS)
        average /= np.linalg.norm(average)
        stored, queries = cone(rng, basis, average, ROWS), cone(rng, basis, average, 20)
        with conn.cursor() as cur:
            cur.execute("SET session_replication_role = replica")  # no videos, scenes or keyframes
            cur.executemany(f"INSERT INTO {TABLE} (keyframe_id, model_id, embedding) VALUES (%s, %s, %s)",
                            [(i, MODEL, text_of(v)) for i, v in enumerate(stored, 1)])
            cur.execute("SET session_replication_role = DEFAULT")
            cur.execute(index_ops.CREATE_ANN_INDEX.format(
                name=index_ops.older_index_names(MODEL, TABLE)[0], table=TABLE, model_id=MODEL, m=16,
                ef_construction=64, code=index_ops.PLAIN_CODE.format(vector="embedding", dims=DIMS)))
            cur.execute(f"ANALYZE {TABLE}")
        conn.commit()
        yield conn, stored, queries
        conn.close()
    finally:
        admin.cursor().execute(f"DROP DATABASE {name} WITH (FORCE)")
        admin.close()


def indexes(conn):
    """{name: oid} of the vector indexes on the table."""
    with conn.cursor() as cur:
        cur.execute("SELECT c.relname, c.oid FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
                    "WHERE i.indrelid = %s::regclass AND c.relname LIKE '%%hnsw%%'", (TABLE,))
        found = dict(cur.fetchall())
    conn.commit()
    return found


def index_of_the_search(conn, query):
    """The index the retrievers' own statement runs on, None for a scan of the table."""
    with conn.cursor() as cur:
        sql, extra = CAPTION_ANN.statement(cur, MODEL)
        cur.execute("EXPLAIN " + sql, {"model_id": MODEL, "dims": DIMS, "query": text_of(query),
                                       "oversample": 100, **extra})
        plan = "\n".join(line for (line,) in cur.fetchall())
    conn.commit()
    return next((name for name in indexes(conn) if f"using {name} " in plan), None)


def recall(conn, stored, queries, oversample):
    hits = 0
    for q in queries:
        got = retrievers._ann_rerank(conn, CAPTION_ANN, CAPTION_RERANK, text_of(q), MODEL, DIMS, oversample)
        hits += len(set(got[:20]) & set((np.argsort(-(stored @ q))[:20] + 1).tolist()))
    conn.commit()
    return hits / (20 * len(queries))


def test_index_build_moves_an_old_database_to_centred_codes(own_db, monkeypatch):
    conn, stored, queries = own_db
    old, new = index_ops.older_index_names(MODEL, TABLE)[0], index_ops.ann_index_name(MODEL, TABLE)
    assert old != new

    # As it comes from an older CLIMB: found through the old index, and reported
    assert index_of_the_search(conn, queries[0]) == old
    state = {name: state for name, state, _ in index_ops.index_status(conn)}
    assert state[new] == "missing"
    before = recall(conn, stored, queries, 100)

    index_ops.build_indexes(conn, text=False)
    built = indexes(conn)
    assert set(built) == {new}
    assert index_of_the_search(conn, queries[0]) == new
    assert index_ops.outdated_ann_indexes(conn) == []
    after = recall(conn, stored, queries, 100)
    assert after > before + 0.1, f"recall@20 with 100 candidates {before:.2f} -> {after:.2f}"

    # Again: nothing to do
    index_ops.build_indexes(conn, text=False)
    assert indexes(conn) == built

    # Other settings: replaced, and the query still fits
    monkeypatch.setattr(Config, "HNSW_EF_CONSTRUCTION", {**Config.HNSW_EF_CONSTRUCTION, TABLE: 80})
    assert {n: s for n, s, _ in index_ops.index_status(conn)}[new] == "outdated"
    index_ops.build_indexes(conn, text=False)
    assert set(indexes(conn)) == {new} and indexes(conn) != built
    assert index_of_the_search(conn, queries[0]) == new


def test_vectors_added_after_the_build_are_found(own_db):
    conn, stored, queries = own_db
    index_ops.build_indexes(conn, text=False)
    with conn.cursor() as cur:
        cur.execute("SET session_replication_role = replica")
        cur.execute(f"INSERT INTO {TABLE} (keyframe_id, model_id, embedding) VALUES (%s, %s, %s)",
                    (ROWS + 1, MODEL, text_of(queries[1])))
        cur.execute("SET session_replication_role = DEFAULT")
    conn.commit()
    assert retrievers._ann_rerank(conn, CAPTION_ANN, CAPTION_RERANK, text_of(queries[1]), MODEL, DIMS,
                                  100)[0] == ROWS + 1
    conn.commit()


def test_a_restored_index_fits_the_restored_centre(own_db):
    """pg_restore runs the index's definition with an empty search_path, and copies the centre."""
    conn, _, queries = own_db
    index_ops.build_indexes(conn, text=False)
    name = index_ops.ann_index_name(MODEL, TABLE)
    with conn.cursor() as cur:
        cur.execute("SET LOCAL search_path = ''")
        cur.execute("SELECT pg_catalog.pg_get_indexdef(%s::pg_catalog.regclass)", (f"public.{name}",))
        definition = cur.fetchone()[0]
        cur.execute(f"DROP INDEX public.{name}")
        cur.execute(definition)
    conn.commit()
    assert index_of_the_search(conn, queries[0]) == name


def test_dropping_takes_old_and_new_indexes(own_db):
    conn, _, queries = own_db
    index_ops.build_indexes(conn, text=False)
    index_ops.drop_indexes(conn, text=False)
    assert indexes(conn) == {}
    assert index_of_the_search(conn, queries[0]) is None
    index_ops.build_indexes(conn, text=False)
    assert index_of_the_search(conn, queries[0]) == index_ops.ann_index_name(MODEL, TABLE)


def test_the_centred_index_from_before_ann_code_is_used_until_it_is_replaced(own_db):
    conn, stored, queries = own_db
    index_ops.build_indexes(conn, text=False)
    older, new = index_ops.older_index_names(MODEL, TABLE)[1], index_ops.ann_index_name(MODEL, TABLE)
    with conn.cursor() as cur:
        centre = index_ops.ann_centre(cur, TABLE, MODEL)
        cur.execute(f"DROP INDEX {new}")
        cur.execute(index_ops.CREATE_ANN_INDEX.format(
            name=older, table=TABLE, model_id=MODEL, m=16, ef_construction=64,
            code=index_ops.CENTRED_CODE.format(vector="embedding", dims=DIMS, centre=f"'{centre}'")))
    conn.commit()
    assert index_of_the_search(conn, queries[0]) == older
    before = recall(conn, stored, queries, 100)
    index_ops.build_indexes(conn, text=False)
    assert set(indexes(conn)) == {new}
    assert abs(recall(conn, stored, queries, 100) - before) < 0.05


class Spy:
    """A connection that remembers what was executed on it."""

    def __init__(self, conn):
        self.conn, self.said = conn, []

    def cursor(self):
        spy, inner = self, self.conn.cursor()

        class Cursor:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                inner.close()

            def execute(self, sql, params=None):
                spy.said.append(sql)
                inner.execute(sql, params)

            def __getattr__(self, name):
                return getattr(inner, name)
        return Cursor()


def candidates(conn, query, codes_in_index):
    """(ids, pages touched) of the ANN statement with the switch on or off."""
    with conn.cursor() as cur:
        cur.execute("SET LOCAL hnsw.ef_search = 100")
        cur.execute("SET LOCAL climb.codes_in_index = %s", ("on" if codes_in_index else "off",))
        sql, extra = CAPTION_ANN.statement(cur, MODEL)
        params = {"model_id": MODEL, "dims": DIMS, "query": text_of(query), "oversample": 100, **extra}
        cur.execute(sql, params)
        ids = [i for i, in cur.fetchall()]
        cur.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, params)
        plan = cur.fetchone()[0][0]["Plan"]
    conn.rollback()
    return ids, plan["Shared Hit Blocks"] + plan["Shared Read Blocks"]


def test_the_candidates_come_without_their_vectors(own_db):
    """The point of ann_code(): same candidates, but no vector is read to compute its code again."""
    conn, _, queries = own_db
    index_ops.build_indexes(conn, text=False)
    with_vectors, without = candidates(conn, queries[0], False), candidates(conn, queries[0], True)
    assert with_vectors[0] == without[0] and len(without[0]) == 100
    assert with_vectors[1] - without[1] >= 100, f"pages {with_vectors[1]} -> {without[1]}"


def test_codes_are_only_left_out_when_the_index_gives_the_order(own_db):
    conn, stored, queries = own_db
    switch = "SET LOCAL climb.codes_in_index = on"

    def search(query, oversample):
        spy = Spy(conn)
        ids = retrievers._ann_rerank(spy, CAPTION_ANN, CAPTION_RERANK, text_of(query), MODEL, DIMS, oversample)
        with conn.cursor() as cur:
            cur.execute("SELECT ann_code('[1,-1]'::halfvec, NULL)::text")
            code_after = cur.fetchone()[0]
        conn.rollback()
        return ids, switch in spy.said, code_after

    index_ops.build_indexes(conn, text=False)
    ids, switched, code_after = search(queries[0], 100)
    assert switched and len(ids) == 100
    assert code_after == "10", "the switch was left on for what comes after in the transaction"

    # Without the index Postgres sorts the table by the code, which has to be there then
    index_ops.drop_indexes(conn, text=False)
    ids, switched, _ = search(queries[0], 400)
    assert not switched
    exact = (np.argsort(-(stored @ queries[0]))[:20] + 1).tolist()
    assert len(set(ids[:20]) & set(exact)) >= 18
    with conn.cursor() as cur:  # the same with today's expression, which has no index to use here
        cur.execute(CAPTION_ANN.centred, {"model_id": MODEL, "dims": DIMS, "query": text_of(queries[0]),
                                          "oversample": 400, "centre": index_ops.ann_centre(cur, TABLE, MODEL)})
        found = {i for i, in cur.fetchall()}
        assert not retrievers._ordered_by_the_index(
            cur, CAPTION_ANN.centred, {"model_id": MODEL, "dims": DIMS, "query": text_of(queries[0]),
                                       "oversample": 400, "centre": index_ops.ann_centre(cur, TABLE, MODEL)})
    conn.rollback()
    assert len(found & set(exact)) >= 18
    index_ops.build_indexes(conn, text=False)


def test_reading_side_by_side_changes_nothing(own_db):
    from db.pool import ParallelReader
    conn, _, queries = own_db
    index_ops.build_indexes(conn, text=False)
    readers = ParallelReader(4, connect=lambda: psycopg2.connect(conn.dsn, password=Config().db_password))
    for query in queries[:5]:
        alone, together = (retrievers._ann_rerank(conn, CAPTION_ANN, CAPTION_RERANK, text_of(query), MODEL,
                                                  DIMS, 1500, lookup=retrievers.Lookup(r)) for r in (None, readers))
        assert alone == together and len(alone) == 1500
    conn.commit()


def test_the_codes_in_memory_answer_like_the_index_and_notice_new_rows(own_db, tmp_path):
    from db.index_ops import ann_centre
    from retrieval.codes import CodeStore
    conn, stored, queries = own_db
    index_ops.build_indexes(conn, text=False)
    connect = lambda: psycopg2.connect(conn.dsn, password=Config().db_password)
    with conn.cursor() as cur:  # every third vector belongs to MVK
        cur.execute("SET session_replication_role = replica")
        cur.execute("INSERT INTO videos (video_id, collection, fps, duration_ms) "
                    "VALUES ('00001', 'V3C', 25, 1000), ('MVK_1', 'MVK', 25, 1000)")
        cur.execute(f"INSERT INTO keyframes (keyframe_id, scene_id, video_id, kf_index, frame_number, ts_ms) "
                    f"SELECT keyframe_id, 1, CASE keyframe_id % 3 WHEN 0 THEN 'MVK_1' ELSE '00001' END, keyframe_id, "
                    f"keyframe_id, keyframe_id FROM {TABLE}")
        cur.execute("SET session_replication_role = DEFAULT")
    conn.commit()

    def loaded():
        store = CodeStore([(TABLE, MODEL, DIMS)], tmp_path, 2, connect)
        store.load()
        return store

    store = loaded()
    with conn.cursor() as cur:
        codes = store.of(cur, TABLE, MODEL)
        cur.execute(f"SELECT count(*) FROM {TABLE} WHERE model_id = %s", (MODEL,))
        assert len(codes) == cur.fetchone()[0]
        # the code of a stored vector as a query is the one the index holds
        cur.execute(f"SELECT {index_ops.STORED_CODE.format(vector='%(q)s::halfvec', centre='%(c)s', dims=DIMS)}::text",
                    {"q": text_of(queries[0]), "c": ann_centre(cur, TABLE, MODEL)})
        assert "".join(str(b) for b in np.unpackbits(codes.code_of(text_of(queries[0])).view(np.uint8))) == cur.fetchone()[0]
        # and every candidate is as close as the ones Postgres finds by sorting the whole table
        for query in queries[:5]:
            for scope, rows in ((None, "true"), (retrievers.Scope(collection="MVK"), "keyframe_id %% 3 = 0")):
                params = {"q": text_of(query), "c": ann_centre(cur, TABLE, MODEL),
                          "ids": codes.nearest(text_of(query), 200, scope)}
                distance = (f"{index_ops.STORED_CODE.format(vector='embedding', centre='%(c)s', dims=DIMS)} <~> "
                            f"{index_ops.STORED_CODE.format(vector='%(q)s::halfvec', centre='%(c)s', dims=DIMS)}")
                cur.execute(f"SELECT {distance} FROM {TABLE} WHERE keyframe_id = ANY (%(ids)s) AND {rows} "
                            f"ORDER BY 1", params)
                mine = cur.fetchall()
                assert len(mine) == 200
                cur.execute(f"SELECT {distance} FROM {TABLE} WHERE {rows} ORDER BY 1 LIMIT 200", params)
                assert mine == cur.fetchall()
    for query in queries[:5]:
        found = retrievers._ann_rerank(conn, CAPTION_ANN, CAPTION_RERANK, text_of(query), MODEL, DIMS, 400,
                                       lookup=retrievers.Lookup(codes=store))[:20]
        exact = (np.argsort(-(stored @ query))[:20] + 1).tolist()
        assert len(set(found) & set(exact)) >= 18
    conn.commit()

    with conn.cursor() as cur:  # an update in place, as an import of new captions does
        cur.execute(f"UPDATE {TABLE} SET embedding = embedding WHERE keyframe_id = 1")
        cur.execute("SELECT pg_stat_force_next_flush()")
    conn.commit()
    with conn.cursor() as cur:
        assert store.of(cur, TABLE, MODEL) is None
        assert loaded().of(cur, TABLE, MODEL)
    conn.commit()
