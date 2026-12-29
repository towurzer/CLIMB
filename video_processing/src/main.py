"""
CLIMB pipeline entry point.

Subcommands rather than the previous chain of boolean flags, which had grown to the point where
`elif extract_keyframes is not extract_keyframes_no_db` was load-bearing.

With the collections on a mounted drive (CLIMB_SOURCE_ROOT), start to finish:

    python main.py migrate
    python main.py ingest-shots
    python main.py decode
    python main.py select
    python main.py purge
    python main.py embed
    python main.py ocr
    python main.py caption
    python main.py asr
    python main.py embed-text
    python main.py index build    # once, at the end, on a machine with RAM to spare

Every stage works on all collections unless given --collection V3C|MVK|LHE.

When the videos have to be downloaded instead, enqueue and fetch come first:

    python main.py enqueue --collection V3C --manifest videos.txt
    python main.py fetch
    python main.py ingest-shots
    python main.py decode
    python main.py select
    python main.py purge          # the downloaded video is dead weight from here on
    ...
"""

import argparse
from pathlib import Path

from dotenv import load_dotenv

import db_setup
import worker_http_endpoint
from config import Config
from custom_logger import setup_logging
from db.connection import connection_scope
from db.index_ops import build_indexes, drop_indexes, index_status
from db.migrate import migration_status, run_migrations
from pipeline import datasets, runner
from pipeline.asr import asr_pending, reclassify
from pipeline.caption import caption_pending
from pipeline.decode import decode_from_database
from pipeline.embed import embed_pending
from pipeline.keyframe_selection import select_from_database
from pipeline.ocr import ocr_pending
from pipeline.shot_boundaries import ingest_collection
from pipeline.text_embed import embed_text_pending
from pipeline.preflight import run_checks
from pipeline.video_info import ingest_info

# The order `run` applies stages in, regardless of the order they are listed on the command line.
RUN_ORDER = ["fetch", "ingest-shots", "decode", "select", "purge",
             "embed", "ocr", "caption", "asr", "embed-text"]
# The stages that take in videos. In `run`, --limit counts videos and applies to these; the stages
# after them finish what they produced, since keyframes and audio only exist for selected videos.
VIDEO_STAGES = {"fetch", "ingest-shots", "decode", "select"}


def add_common(parser, sharded=False, limit="videos"):
    parser.add_argument("--collection", default=None,
                        help="restrict to one collection: V3C, MVK or LHE (default: all)")
    parser.add_argument("--limit", type=int, default=None, help=f"at most this many {limit}")
    if sharded:
        parser.add_argument("--shard", type=int, default=0)
        parser.add_argument("--shards", type=int, default=1,
                            help="split the work N ways so several machines can run at once")
    return parser


def build_parser():
    parser = argparse.ArgumentParser(prog="main.py", description="CLIMB video processing pipeline")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("schema", help="print the podman command for the database")
    sub.add_parser("migrate", help="apply pending schema migrations")
    add_common(sub.add_parser("check", help="check everything a run needs, before running it"))
    sub.add_parser("serve", help="start the search engine HTTP worker")
    gynsurg = sub.add_parser("eval-gynsurg", help="SigLIP2 vs PeskaVLP on GynSurg's labelled "
                                                  "frames (README 1.7)")
    gynsurg.add_argument("--data", required=True,
                         help="folder with GynSurg's instrument and anatomy sets unpacked")
    msc = sub.add_parser("eval-msc", help="SigLIP2, and MVK's own model if one is set, on MSC's "
                                          "described MVK clips (README 1.7)")
    msc.add_argument("--data", required=True,
                     help="folder with the MSC download, laid out as on its server")
    msc.add_argument("--model", help="a second visual model to measure next to SigLIP2 "
                                     "(default: MVK's own from CLIMB_COLLECTION_MODELS, if any)")
    add_common(sub.add_parser("status", help="what is done and what is left"))

    enqueue = add_common(sub.add_parser("enqueue", help="load a manifest of videos into the queue"))
    enqueue.add_argument("--manifest", required=True)

    add_common(sub.add_parser("fetch", help="download queued videos"))
    add_common(sub.add_parser("ingest-shots", help="probe videos, load their scenes and info"))
    add_common(sub.add_parser("decode", help="one FFmpeg pass: candidate frames and audio"))
    add_common(sub.add_parser("select", help="pick keyframes and write images"))
    embed = add_common(sub.add_parser("embed", help="SigLIP2 vectors (GPU)"), sharded=True,
                       limit="keyframes, per model")
    embed.add_argument("--model", default=None,
                       help="embed with this model only (default: CLIMB_EMBED_MODEL_CPU, then "
                            "CLIMB_EMBED_MODEL)")
    asr = add_common(sub.add_parser("asr", help="Whisper transcripts (GPU)"), sharded=True)
    asr.add_argument("--reclassify", action="store_true",
                     help="no transcription: apply the hallucination rule (CLIMB_ASR_*) to the "
                          "stored segments again")
    add_common(sub.add_parser("embed-text", help="embed transcripts, captions and video info (GPU)"),
               sharded=True)

    for name, helptext in [("ocr", "read on-screen text (GPU)"),
                           ("caption", "describe each shot (GPU)")]:
        stage = add_common(sub.add_parser(name, help=helptext), sharded=True, limit="keyframes")
        stage.add_argument("--all-keyframes", action="store_true",
                           help="every keyframe rather than one per shot")

    purge = add_common(sub.add_parser("purge", help="delete transient files whose stage is done"))
    purge.add_argument("--keep-raw", action="store_true", help="do not delete downloaded videos")

    index = sub.add_parser("index", help="build, drop or inspect the search indexes")
    index.add_argument("action", choices=["build", "drop", "status"])

    run = add_common(sub.add_parser("run", help="run several stages in order"),
                     limit="videos taken in by fetch / ingest-shots / decode / select; the later "
                           "stages finish what those produced")
    run.add_argument("--stages", default="fetch,ingest-shots,decode,select,purge",
                     help=f"comma-separated; any of {','.join(RUN_ORDER)}")
    return parser


def dispatch(args, conn=None):
    conf = Config()
    collection = (getattr(args, "collection", None) or "").upper() or None
    limit = getattr(args, "limit", None)
    shard = getattr(args, "shard", 0)
    shards = getattr(args, "shards", 1)
    scope = "all" if getattr(args, "all_keyframes", False) else None
    # getattr throughout: `run` rebuilds the namespace from its own parser, which does not carry
    # stage-specific arguments like --keep-raw. Reading them directly makes `run --stages purge`
    # die with an AttributeError.
    keep_raw = getattr(args, "keep_raw", False)
    raw_dir = str(Path(conf.WORK_DIR) / "raw")

    if args.command == "schema":
        return db_setup.get_container_command()
    if args.command == "serve":
        return worker_http_endpoint.start()
    if args.command == "eval-gynsurg":
        from evaluation import gynsurg
        from pipeline import device
        return gynsurg.run(args.data, device.pick_device())
    if args.command == "eval-msc":
        from evaluation import msc
        from pipeline import device
        return msc.run(args.data, device.pick_device(), args.model)
    if args.command == "check":
        # Owns its database connection: an unreachable database is one of the things it reports.
        raise SystemExit(0 if run_checks(collection) else 1)

    if conn is None:
        with connection_scope() as owned:
            return dispatch(args, conn=owned)

    if args.command == "migrate":
        run_migrations(conn)
        for version, name, applied in migration_status(conn):
            print(f"  {version}  {name}  {'applied' if applied else 'PENDING'}")
    elif args.command == "status":
        runner.status(conn, collection)
    elif args.command == "enqueue":
        if not collection:
            raise SystemExit("enqueue needs --collection: a manifest does not say what it holds")
        runner.enqueue(conn, getattr(args, 'manifest', None), collection)
    elif args.command == "fetch":
        runner.fetch(conn, limit=limit, collection=collection)
    elif args.command == "ingest-shots":
        run_migrations(conn)
        # Info rides along with the scenes, so there is no separate command to forget. It only
        # loads for videos already in `videos`, which is why it comes second.
        for dataset in datasets.selected(collection):
            queued = runner.queued_video_ids(conn, dataset.name)
            results, _ = ingest_collection(conn, dataset, raw_dir=raw_dir, limit=limit,
                                           video_ids=queued)
            ingest_info(conn, dataset, video_ids=queued if limit is None
                        else [r.video_id for r in results])
    elif args.command == "decode":
        decode_from_database(conn, collection=collection, limit=limit)
    elif args.command == "select":
        select_from_database(conn, collection=collection, limit=limit)
    elif args.command == "embed":
        embed_pending(conn, model_name=getattr(args, "model", None), collection=collection,
                      limit=limit, shard=shard, shards=shards)
    elif args.command == "ocr":
        ocr_pending(conn, collection=collection, limit=limit, shard=shard, shards=shards, scope=scope)
    elif args.command == "caption":
        caption_pending(conn, collection=collection, limit=limit, shard=shard, shards=shards,
                        scope=scope)
    elif args.command == "asr":
        if getattr(args, "reclassify", False):
            reclassify(conn)
        else:
            asr_pending(conn, collection=collection, limit=limit, shard=shard, shards=shards)
    elif args.command == "embed-text":
        embed_text_pending(conn, collection=collection, shard=shard, shards=shards)
    elif args.command == "purge":
        runner.purge(conn, collection=collection, keep_raw=keep_raw)
    elif args.command == "index":
        if args.action == "build":
            run_migrations(conn)  # the indexes are built on a function one of them creates
            build_indexes(conn)
        elif args.action == "drop":
            drop_indexes(conn)
        for name, state, size in index_status(conn):
            print(f"  {name:34s} {state:8s} {size}")
    elif args.command == "run":
        stages = [s.strip() for s in args.stages.split(",") if s.strip()]
        unknown = [s for s in stages if s not in RUN_ORDER]
        if unknown:
            raise SystemExit(f"unknown stage(s): {unknown}\nknown: {', '.join(RUN_ORDER)}")
        # Sorted into pipeline order: listing them the wrong way round should not try to select
        # keyframes from a video that has not been decoded yet.
        ordered = sorted(stages, key=RUN_ORDER.index)
        if limit is not None and not VIDEO_STAGES & set(ordered):
            raise SystemExit("run --limit counts videos, and none of these stages takes in videos.\n"
                             "Run the stage on its own to limit it, e.g. `embed --limit 500` "
                             "(keyframes).")
        # With both decode and select asked for, those two and purge run as one loop over batches
        # (runner.process_in_batches) instead of each stage over every video in turn.
        batched = {"decode", "select"} <= set(ordered)
        for stage in ordered:
            if batched and stage in ("decode", "select", "purge"):
                if stage == "decode":
                    print("--- decode, select" + (", purge" if "purge" in ordered else "")
                          + " in batches ---")
                    runner.process_in_batches(conn, collection=collection, limit=limit,
                                              purge_after="purge" in ordered, keep_raw=keep_raw)
                continue
            print(f"--- {stage} ---")
            stage_limit = limit if stage in VIDEO_STAGES else None
            dispatch(argparse.Namespace(**{**vars(args), "command": stage, "limit": stage_limit}),
                     conn=conn)


if __name__ == "__main__":
    setup_logging()
    load_dotenv()
    dispatch(build_parser().parse_args())
