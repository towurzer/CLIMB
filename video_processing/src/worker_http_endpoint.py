from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

import custom_logger
from config import Config
from db.connection import connect_to_database
from db.index_ops import apply_serve_tuning, outdated_ann_indexes
from db.migrate import migration_status
from retrieval.engine import SearchEngine

search_engine = None
# Migrations the database has not had. The engine queries what they create, so searching a
# database that is behind fails on SQL nobody can read; this turns it into an instruction.
pending_migrations = []


@asynccontextmanager
async def lifespan(app: FastAPI):
    global search_engine, pending_migrations
    from dotenv import load_dotenv
    load_dotenv()
    logger = custom_logger.get_logger("worker")

    conn = connect_to_database()
    if conn:
        # hnsw.ef_search must be raised before any search runs: pgvector returns at most ef_search
        # rows from an index scan, so at the default of 40 the oversample step asks for its
        # ANN_OVERSAMPLE candidates, quietly receives 40, and the rerank has almost nothing to work with.
        apply_serve_tuning(conn)
        pending_migrations = [f"{v} {n}" for v, n, applied in migration_status(conn) if not applied]
        conn.commit()
        if pending_migrations:
            logger.error(f"Database schema is behind ({', '.join(pending_migrations)}): "
                         f"run `python main.py migrate`. Searches are refused until then.")
        elif outdated := [index for index, *_ in outdated_ann_indexes(conn)]:
            logger.warning(f"Search works, but finds less than it could: run `python main.py index "
                           f"build` for {', '.join(outdated)}.")
        conn.commit()
        search_engine = SearchEngine(conn)
        search_engine.load_codes()
    else:
        logger.error("Could not connect to the database at startup.")
    yield


app = FastAPI(title="CLIMB search worker", lifespan=lifespan)


class SearchRequest(BaseModel):
    prompt: str
    exclude: list = []
    top_k: int = 48
    collection: str | None = None
    weights: dict | None = None   # per-retriever RRF weights, for tuning without a restart
    depth: int | None = None
    # Which sources to search: any of visual, ocr, asr, caption. None or empty means all of them.
    # A source left out is not run at all, so switching one off makes the search cheaper as well
    # as quieter. See SOURCE_RETRIEVERS in retrieval/engine.py.
    sources: list | None = None
    # One result per video instead of one per keyframe, for a dataset small enough to score whole.
    by_video: bool = False
    # The best keyframe of every this many milliseconds of a video, for the same datasets.
    window_ms: int | None = None


@app.get("/api/health")
def health():
    ready = search_engine is not None and search_engine.ready and not pending_migrations
    return {
        "status": "ok" if ready else "degraded",
        "search_engine_ready": ready,
        "device": search_engine.device if search_engine else None,
        "pending_migrations": pending_migrations,
    }


def _require_engine():
    if pending_migrations:
        raise HTTPException(status_code=503, detail=f"Database schema is behind "
                                                    f"({', '.join(pending_migrations)}): run "
                                                    f"`python main.py migrate`")
    if not search_engine or not search_engine.ready:
        raise HTTPException(status_code=500, detail="Search engine not initialized")


@app.post("/api/search")
def do_search(request: SearchRequest):
    _require_engine()

    result = search_engine.search(
        request.prompt, exclude=request.exclude, top_k=request.top_k,
        collection=request.collection, weights=request.weights, depth=request.depth,
        sources=request.sources, by_video=request.by_video, window_ms=request.window_ms,
    )
    return {
        "results": result.results,
        "signals": result.signals_used,
        "timings_ms": result.timings,
        "temporal": result.temporal, # Null unless the prompt used the `A >> B` sequence syntax.
        # Null unless the prompt had requirements (text:, said:, tag:, video:): each one and how
        # many videos satisfied it.
        "filters": result.filters,
        # Null unless it is a sequence: the first depth to ask /api/search/widen for.
        "widen_next_depth": result.widen_next_depth,
        # Null unless the text was too long for a model: which one, and the part it did not read.
        "unread": result.unread,
        # Null unless the results are one per video: the signals that ranked the videos.
        "by_video": result.by_video,
        "parsed": search_engine.read_query(request.prompt),
    }


class WidenRequest(BaseModel):
    prompt: str
    depth: int
    exclude: list = []
    collection: str | None = None
    sources: list | None = None
    # [recording id, anchor keyframe id] of every chain already shown
    seen: list = []
    # Who is asking, so that a new query stops that client's previous one and nobody else's.
    client: str = ""


@app.post("/api/search/widen")
def do_widen(request: WidenRequest):
    """One rung of a sequence's background search: the chains it adds. See retrieval/widen.py."""
    _require_engine()
    result = search_engine.widen(
        request.prompt, request.depth, exclude=request.exclude, collection=request.collection,
        sources=request.sources, seen=[tuple(chain) for chain in request.seen],
        client=request.client,
    )
    return {
        "results": result.results,
        "depth": result.depth,
        "next_depth": result.next_depth,
        "cancelled": result.cancelled,
        "timings_ms": result.timings,
    }


class MomentsRequest(BaseModel):
    prompt: str
    video_id: str
    collection: str | None = None
    sources: list | None = None


@app.post("/api/moments")
def do_moments(request: MomentsRequest):
    """The best moments of one video (an MVK dive counts as one) for the text of a search."""
    _require_engine()
    result = search_engine.moments(request.prompt, request.video_id, collection=request.collection,
                                   sources=request.sources)
    return {"results": result.results, "signals": result.signals_used, "timings_ms": result.timings}


class SimilarRequest(BaseModel):
    keyframe_id: int
    exclude: list = []
    top_k: int = 48
    collection: str | None = None


@app.post("/api/similar")
def do_similar(request: SimilarRequest):
    _require_engine()
    result = search_engine.similar(request.keyframe_id, exclude=request.exclude,
                                   top_k=request.top_k, collection=request.collection)
    return {"results": result.results, "timings_ms": result.timings}


def start():
    conf = Config()
    uvicorn.run(app, host=conf.search_engine_url, port=conf.search_engine_port)


if __name__ == "__main__":
    start()
