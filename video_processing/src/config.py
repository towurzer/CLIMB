import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

VIDEO_PROCESSING_ROOT = Path(__file__).resolve().parent.parent
PROJECT_ROOT = VIDEO_PROCESSING_ROOT.parent

load_dotenv(PROJECT_ROOT / ".env")

@dataclass
class Config:
    # --- KIS Model parameters ---
    # The visual model for machines with a GPU and the one for machines without. Both default to
    # SigLIP2 large, so `embed` embeds once and every machine searches with large. Naming a bigger
    # model in CLIMB_EMBED_MODEL adds a second pass after large, and machines with a GPU then
    # search with it (see search_model): the text tower runs on every query, which a CPU machine
    # keeps doing with large.
    KIS_MODEL_NAME: str = os.getenv("CLIMB_EMBED_MODEL") or "google/siglip2-large-patch16-384"
    KIS_CPU_MODEL_NAME: str = (os.getenv("CLIMB_EMBED_MODEL_CPU")
                               or "google/siglip2-large-patch16-384")
    EMBEDDING_BATCH_SIZE: int = int(os.getenv("CLIMB_EMBED_BATCH") or 16)
    # Threads decoding the next keyframes while the model works on this batch. On the laptop,
    # decoding ran at 522 keyframes/s with one thread, 1137 with two, 1310 with four and 1049
    # with eight.
    EMBED_LOADERS: int = int(os.getenv("CLIMB_EMBED_LOADERS") or 4)
    SEARCH_TOP_K: int = 48

    # --- Decode stage ---
    VIDEO_EXTENSIONS = {".mp4", ".webm", ".mkv", ".avi", ".mov"}  # valid video extensions
    CANDIDATE_FPS: int = 2
    CANDIDATE_HEIGHT: int = 384  # matches SigLIP2's 384px input
    CANDIDATE_JPEG_QUALITY: int = 3  # ffmpeg -q:v scale, 2 (best) to 31 (worst)
    # Audio exists only to be fed to Whisper, which resamples to 16 kHz mono anyway.
    AUDIO_SAMPLE_RATE: int = 16000
    AUDIO_BITRATE: str = "16k"

    # --- Keyframe selection (see pipeline/keyframe_selection.py) ---
    # k = clamp(ceil(shot_seconds / KEYFRAME_SECONDS_PER), MIN, MAX).
    KEYFRAME_SECONDS_PER: int = 4
    KEYFRAME_MIN_K: int = 2
    KEYFRAME_MAX_K: int = 32
    KEYFRAME_HEIGHT: int = 384   # detail panel + model input
    THUMBNAIL_HEIGHT: int = 160  # result grid
    WEBP_QUALITY: int = 80
    # libwebp encoder effort. OpenCV hardcodes 4; measured on 384px frames, method=2 is 2.4x
    # faster for 4% more bytes (12.9ms/11.9KB vs 30.7ms/11.4KB), (the testing took ages, but
    # running the whole thing would have taken longer) which is why these are written
    # through PIL. Encoding dominates this stage, so it is worth the 4%.
    WEBP_METHOD: int = 2
    # Fades and black frames are everywhere in V3C and make useless keyframes.
    DEGENERATE_LUMA_MIN: int = 16
    DEGENERATE_LUMA_MAX: int = 240
    DEGENERATE_STDDEV_MIN: int = 8
    # Escape hatch so title cards and credits are not mistaken for fades
    DEGENERATE_EDGE_MAX: float = 0.002
    SELECTION_WORKERS: int = int(os.getenv("CLIMB_SELECTION_WORKERS") or 6)

    # --- GPU stages  ---
    # Drop batch sizes via env
    OCR_BATCH_SIZE: int = int(os.getenv("CLIMB_OCR_BATCH") or 32)
    OCR_MIN_CONFIDENCE: float = 0.5
    # paddle only: text detection runs on the frame upscaled to this short side (see PaddleReader).
    OCR_DET_MIN_SIDE: int = int(os.getenv("CLIMB_OCR_DET_MIN_SIDE") or 736)
    # 'auto' prefers paddle and falls back to rapidocr-onnxruntime, so when a GPU is available it uses
    # the better model without configuration.
    OCR_BACKEND: str = os.getenv("CLIMB_OCR_BACKEND") or "auto"
    # 'all' = every keyframe, 'shot' = only kf_index 0.
    # OCR defaults to 'all': WP4 picks keyframes *by visual difference*, so the frames skipped by
    # 'shot' are exactly the ones most likely to show different text
    OCR_SCOPE: str = os.getenv("CLIMB_OCR_SCOPE") or "all"
    CAPTION_SCOPE: str = os.getenv("CLIMB_CAPTION_SCOPE") or "shot"
    CAPTION_MODEL: str = os.getenv("CLIMB_CAPTION_MODEL") or "Qwen/Qwen3-VL-4B-Instruct"
    CAPTION_BATCH_SIZE: int = int(os.getenv("CLIMB_CAPTION_BATCH") or 8)
    CAPTION_MAX_TOKENS: int = 64
    CAPTION_IMAGE_SPLITTING: bool = (os.getenv("CLIMB_CAPTION_IMAGE_SPLITTING") or "0") \
        .lower() in ("1", "true", "yes") # true takes 5xlonger without any benefit since there will be no new details found through upscaling
    CAPTION_PROMPT: str = ("Describe this video frame in one sentence. Name the objects, people "
                           "and setting, and how they relate to each other.")
    ASR_MODEL: str = os.getenv("CLIMB_ASR_MODEL") or "large-v3"
    ASR_BEAM_SIZE: int = 1
    # Segments per Whisper batch on one process. 1 is the sequential path. The batched path reports
    # the compression ratio per segment instead of per 30 s window, so ASR_MAX_COMPRESSION_RATIO
    # does not fire on it (highest ratio 1.6 against 3.7 on the same 15 clips, EXPERIMENTS.md).
    ASR_BATCH: int = int(os.getenv("CLIMB_ASR_BATCH") or 1)
    # When a segment counts as a Whisper hallucination rather than speech (pipeline/asr.py,
    # flag_hallucinations). Set from a probe over 61 MVK clips (every segment invented) and 14 V3C
    # videos with large-v3-turbo; changing them is `python main.py asr --reclassify`, no new
    # transcription. Whisper's no_speech_prob is stored but not used: it was 0.0 for every segment.
    # Above 2.4 Whisper itself treats a window as a repetition loop; the probe's highest was 2.34.
    ASR_MAX_COMPRESSION_RATIO: float = float(os.getenv("CLIMB_ASR_MAX_COMPRESSION_RATIO") or 2.4)
    # A segment with no other speech this close before or after it is isolated.
    ASR_ISOLATION_MS: int = int(os.getenv("CLIMB_ASR_ISOLATION_MS") or 30000)
    # An isolated segment below this mean log probability is dropped. The invented MVK segments
    # were -1.21 to -0.32, the V3C ones that may be real speech -0.63 and above.
    ASR_ISOLATED_MIN_AVG_LOGPROB: float = float(os.getenv("CLIMB_ASR_ISOLATED_MIN_AVG_LOGPROB")
                                                or -0.8)
    # The phrases Whisper makes from noise and music. An isolated one is dropped whatever its
    # confidence; inside a conversation it is kept, since people do say "Thank you." Compared
    # lowercased with whitespace collapsed.
    ASR_HALLUCINATION_PHRASES: tuple = (
        "thank you.", "thank you", "thank you!", "thanks for watching!", "thank you for watching!",
        "thank you for watching.", "you", "oh", "music", "we'll see you next time.",
        "продолжение следует...", "obrigado.", "ご視聴ありがとうございました",
        "subtitles by the amara.org community",
    )
    # Cross-lingual text encoder for OCR strings and transcripts. V3C signage and speech are
    # multilingual while the queries are English, so this has to be a multilingual model.
    TEXT_MODEL: str = os.getenv("CLIMB_TEXT_MODEL") or "intfloat/multilingual-e5-large"
    TEXT_BATCH_SIZE: int = int(os.getenv("CLIMB_TEXT_BATCH") or 128)
    TEXT_MAX_TOKENS: int = 256

    # --- Fetch stage ---
    # How the collection is reachable is a property of the server, not of this pipeline, so the
    # transfer is a command template rather than a hardcoded tool.
    FETCH_COMMAND: str = os.getenv("CLIMB_FETCH_COMMAND") or "rsync -a --partial {source} {dest}"
    FETCH_BATCH: int = int(os.getenv("CLIMB_FETCH_BATCH") or 50)

    # --- Retrieval (see retrieval/) ---
    # How many keyframes each retriever hands to the fusion. 500 against 200, over the 500 results the
    # UI holds: relevant shots found for the TRECVID topics 6.5% -> 7.9% (V3C1) and 8.5% -> 10.2%
    # (V3C2), KIS target among them 77.3% -> 78.5%, page 1 the same (EXPERIMENTS.md, 2026-12-27).
    RETRIEVER_DEPTH: int = int(os.getenv("CLIMB_RETRIEVER_DEPTH") or 500)
    ASR_SEGMENT_LIMIT: int = 500
    # A search restricted to at most this many videos (video:, or what text:/said:/tag: leave over)
    # ranks by exact distance over just their embeddings instead of the ANN index. ~150 keyframes
    # per V3C video, so 300 videos is ~45k exact distances: measured 170 ms on the laptop CPU for
    # 45k 1024-d halfvecs (23 ms for 4.5k), about what embedding the query costs there anyway.
    EXACT_SCOPE_MAX_VIDEOS: int = int(os.getenv("CLIMB_EXACT_SCOPE_MAX_VIDEOS") or 300)
    # A search limited to a collection with at most this many keyframes (the dataset dropdown: MVK
    # 82,733, LHE 149,068; V3C 1.35M is above) ranks by exact distance over that collection. The
    # ANN index holds every collection, so filtering its top ANN_OVERSAMPLE afterwards left a generic
    # query in MVK a median of 43 of 4000 candidates (recall@48 0.20). Exact costs 250-570 ms per
    # vector signal on the laptop CPU, which is why the retrievers run in parallel (below).
    EXACT_COLLECTION_MAX_KEYFRAMES: int = int(os.getenv("CLIMB_EXACT_COLLECTION_MAX_KEYFRAMES")
                                              or 300_000)
    # How many requests the worker answers at once, each on a connection of its own (db/pool.py);
    # the next one waits for a free connection. Opened on first use.
    SEARCH_CONNECTIONS: int = int(os.getenv("CLIMB_SEARCH_CONNECTIONS") or 8)
    # The retrievers of one search run side by side, each on its own database connection
    # (db/pool.py); 1 runs them one after another on the request's connection. The three exact scans
    # of an LHE search took 1,334 ms one after another and 709 ms in parallel on the laptop.
    RETRIEVER_CONNECTIONS: int = int(os.getenv("CLIMB_RETRIEVER_CONNECTIONS") or 4)
    # How many connections read the full vectors of the candidates side by side, all signals together;
    # 1 lets every retriever read its own alone. 4000 vectors from the laptop's SSD: 620-1360 ms one
    # after another, 137-270 ms with 16 (EXPERIMENTS.md, 2026-12-29).
    VECTOR_READERS: int = int(os.getenv("CLIMB_VECTOR_READERS") or 16)
    # Whether the search service keeps the 1-bit codes of all vectors in its own memory (retrieval/codes.py),
    # 1.6 GB for all of V3C, and finds the candidates there instead of in the HNSW index. `off` for a
    # machine that does not have the memory.
    CODES_IN_MEMORY: bool = (os.getenv("CLIMB_CODES_IN_MEMORY") or "on").strip().lower() not in ("off", "0", "false", "no")
    # Threads that compare them. All signals of a search share these.
    CODE_THREADS: int = int(os.getenv("CLIMB_CODE_THREADS") or min(6, max(1, (os.cpu_count() or 2) // 2)))
    # ts_rank_cd with normalisation 32 is in (0,1). The floor stops OCR noise that happens to
    # spell a real word from being promoted by the heavy lexical weight below. Tune with WP9.
    OCR_MIN_RANK: float = float(os.getenv("CLIMB_OCR_MIN_RANK") or 0.01)
    OCR_TRIGRAM_THRESHOLD: float = 0.45

    # RRF weights, set on the 83 public VBS textual KIS tasks of 2019-2026 in the full V3C, each asked
    # with the text of hint 1, 1-2 and 1-3 (EXPERIMENTS.md, 2026-12-25). A frame of the target is on
    # page 1 for 70% of the queries with these, for 34% with OCR 4.0 / 2.0 and the rest at 1.0.
    # Searched again over 25,200 settings on the centred indexes (2026-12-27): none is better on
    # tasks it was not chosen on.
    RRF_WEIGHT_VISUAL: float = float(os.getenv("CLIMB_W_VISUAL") or 1.0)
    # OCR's weight when the query has a mid-sentence capitalised word, which is then all it looks for.
    # Above 1.0 OCR-only hits push the target down even when the word is a name on screen.
    RRF_WEIGHT_OCR: float = float(os.getenv("CLIMB_W_OCR") or 1.0)
    # OCR's weight when it has none, so every content word is ORed against the OCR text ("a man
    # stands next to a bicycle"). 0 to 0.5 measure the same.
    RRF_WEIGHT_OCR_LOWERCASE: float = float(os.getenv("CLIMB_W_OCR_LOWERCASE") or 0.25)
    RRF_WEIGHT_CAPTION: float = float(os.getenv("CLIMB_W_CAPTION") or 1.0)
    # The KIS texts describe what is seen, hardly ever what is said; said:"..." has its own weight.
    RRF_WEIGHT_TRANSCRIPT: float = float(os.getenv("CLIMB_W_TRANSCRIPT") or 0.25)
    # Explicit text:"..." / said:"..." searches outrank everything -- the user told us what to find.
    RRF_WEIGHT_PHRASE: float = float(os.getenv("CLIMB_W_PHRASE") or 8.0)
    # The V3C uploader's title, tags and description, matched against the query. A video-level
    # prior: it re-orders keyframes the other signals found, never adds any.
    RRF_WEIGHT_INFO: float = float(os.getenv("CLIMB_W_INFO") or 0.25)
    # Query words that are tags of a video (retrievers.tags). Video-level like info, re-ordering
    # what the frame-level signals found.
    RRF_WEIGHT_TAGS: float = float(os.getenv("CLIMB_W_TAGS") or 0.25)
    # How many videos the info and tags retrievers rank.
    INFO_DEPTH: int = int(os.getenv("CLIMB_INFO_DEPTH") or 500)

    # --- Temporal queries (see retrieval/temporal.py) ---
    # Query-side only: no schema, no embeddings, nothing to re-index.
    TEMPORAL_DEFAULT_DELTA_MS: int = int(os.getenv("CLIMB_TEMPORAL_DELTA_MS") or 60_000)
    TEMPORAL_MAX_DELTA_MS: int = int(os.getenv("CLIMB_TEMPORAL_MAX_DELTA_MS") or 600_000)
    TEMPORAL_MAX_STAGES: int = int(os.getenv("CLIMB_TEMPORAL_MAX_STAGES") or 4)
    # Deeper than a normal search on purpose. A chain only exists where *every* stage
    # independently surfaced a hit in the same video, so stage depth is what buys recall here --
    # and it is the only knob that does, short of rescoring whole videos.
    TEMPORAL_STAGE_DEPTH: int = int(os.getenv("CLIMB_TEMPORAL_STAGE_DEPTH") or 500)
    TEMPORAL_STAGE_TOP_K: int = int(os.getenv("CLIMB_TEMPORAL_STAGE_TOP_K") or 1000)
    # A long video can contain dozens of legal chains; without a cap it owns the whole grid.
    TEMPORAL_MAX_PER_VIDEO: int = int(os.getenv("CLIMB_TEMPORAL_MAX_PER_VIDEO") or 3)

    # --- Best moments and the list of videos (see retrieval/moments.py) ---
    # The sidebar's best moments of the selected video: how many, and how far apart. In V3C the target
    # was among the best 4 of the right video for 85% (EXPERIMENTS.md, 2026-12-25).
    MOMENTS_SHOWN: int = int(os.getenv("CLIMB_MOMENTS_SHOWN") or 4)
    MOMENT_GAP_MS: int = int(os.getenv("CLIMB_MOMENT_GAP_MS") or 5_000)
    # The same for collections of long videos that all look alike: more moments, further apart, each
    # keyframe scored together with its neighbours. Of the right LHE video, one of the best 12 was in the
    # target for 38% and at most 20 s from it for 70%, of the best 24 for 47% and 82%.
    LONG_VIDEO_COLLECTIONS: tuple = tuple(
        name.strip().upper() for name in (os.getenv("CLIMB_LONG_VIDEO_COLLECTIONS")
                                          if os.getenv("CLIMB_LONG_VIDEO_COLLECTIONS") is not None
                                          else "LHE").split(",") if name.strip())
    LONG_MOMENTS_SHOWN: int = int(os.getenv("CLIMB_LONG_MOMENTS_SHOWN") or 24)
    LONG_MOMENT_GAP_MS: int = int(os.getenv("CLIMB_LONG_MOMENT_GAP_MS") or 20_000)
    LONG_MOMENT_SMOOTH_MS: int = int(os.getenv("CLIMB_LONG_MOMENT_SMOOTH_MS") or 5_000)
    # In the list of videos a video counts as much as the mean of this many of its best keyframes.
    BY_VIDEO_TOP_FRAMES: int = int(os.getenv("CLIMB_BY_VIDEO_TOP_FRAMES") or 5)

    # --- The background search that grows a sequence's results (retrieval/widen.py) ---
    # How many videos the stages' top frames pick for ranking by exact distance. For 3 stages that
    # took 2-3 s on the laptop CPU and added about 0.5 s to the next sequence, where the same ranking
    # over all of V3C took 19 s and made the next search take 6-9 s. The target was among the 600 in
    # 87 of 96 test queries (EXPERIMENTS.md, 2026-11-05).
    WIDEN_VIDEOS: int = int(os.getenv("CLIMB_WIDEN_VIDEOS") or 600)
    # How many frames of each stage's visual and caption lists pick those videos.
    WIDEN_SEED_DEPTH: int = int(os.getenv("CLIMB_WIDEN_SEED_DEPTH") or 4000)
    # The rungs: each retriever's list inside those videos is cut at each depth in turn, and the
    # chains that adds are appended. The depths below, then every WIDEN_DEPTH_STEP up to
    # WIDEN_MAX_DEPTH, so 4000, 8000, 10000, 15000 ... 30000. 0 switches the background search off.
    # On 24 test sequences 15000 reached every target among the videos; the rest only added chains.
    WIDEN_FIRST_DEPTHS: tuple = tuple(
        int(depth) for depth in (os.getenv("CLIMB_WIDEN_FIRST_DEPTHS") or "4000,8000").split(","))
    WIDEN_DEPTH_STEP: int = int(os.getenv("CLIMB_WIDEN_DEPTH_STEP") or 5000)
    WIDEN_MAX_DEPTH: int = int(os.getenv("CLIMB_WIDEN_MAX_DEPTH") or 30_000)
    # Connections of its own, so it never makes a foreground search queue for one.
    WIDEN_CONNECTIONS: int = int(os.getenv("CLIMB_WIDEN_CONNECTIONS") or 4)

    # How many query vectors to keep. Embedding a query string is the single most expensive part of
    # a search on my CPU only laptop, on GPU it's not that important but caching is not slower than not doing it.
    QUERY_EMBED_CACHE_SIZE: int = int(os.getenv("CLIMB_QUERY_EMBED_CACHE") or 512)

    # --- Per-collection visual models ---
    # A second visual model for one collection, searching next to SigLIP2 when the dataset
    # dropdown names that collection: PeskaVLP (surgical video lectures) for the hysterectomies.
    # `embed` embeds it for its collection only. Empty switches it off. MVK had BioCLIP 2.5 until
    # it was measured on MSC's described MVK clips (README 1.7).
    COLLECTION_MODELS_RAW: str = (os.getenv("CLIMB_COLLECTION_MODELS")
                                  if os.getenv("CLIMB_COLLECTION_MODELS") is not None
                                  else "LHE:camma/peskavlp")
    # The domain model's signal in the fusion, next to SigLIP2's RRF_WEIGHT_VISUAL. On GynSurg's
    # labelled frames 1.0 gave PeskaVLP + SigLIP2 54% of the first page and 2.0 56%, not
    # significantly more; 0.5 was significantly worse (README 1.7).
    RRF_WEIGHT_DOMAIN: float = float(os.getenv("CLIMB_W_DOMAIN") or 1.0)

    def embed_models(self) -> list:
        """
        The visual models `embed` embeds with, each once. The CPU one goes first: every machine
        can search with it, so a run stopped during the second pass still leaves one complete.
        """
        return list(dict.fromkeys([self.KIS_CPU_MODEL_NAME, self.KIS_MODEL_NAME]))

    def search_model(self, dev: str) -> str:
        """The visual model a search on this device prefers (see choose_visual_model)."""
        return self.KIS_CPU_MODEL_NAME if dev == "cpu" else self.KIS_MODEL_NAME

    def asr_hallucination_phrases(self) -> frozenset:
        return frozenset(" ".join(p.lower().split()) for p in self.ASR_HALLUCINATION_PHRASES)

    def collection_of(self, model_name: str) -> str | None:
        """The collection a domain model is for, or None for a model every collection uses."""
        return next((c for c, m in self.collection_models().items() if m == model_name), None)

    def collection_models(self) -> dict:
        mapping = {}
        for entry in self.COLLECTION_MODELS_RAW.split(","):
            entry = entry.strip()
            if not entry or ":" not in entry:
                continue
            collection, model = entry.split(":", 1)
            mapping[collection.strip().upper()] = model.strip()
        return mapping

    def rrf_weights(self) -> dict:
        return {
            "visual": self.RRF_WEIGHT_VISUAL,
            "ocr": self.RRF_WEIGHT_OCR,
            "ocr_lowercase": self.RRF_WEIGHT_OCR_LOWERCASE,
            "caption": self.RRF_WEIGHT_CAPTION,
            "transcript": self.RRF_WEIGHT_TRANSCRIPT,
            "ocr_phrase": self.RRF_WEIGHT_PHRASE,
            "asr_phrase": self.RRF_WEIGHT_PHRASE,
            "info": self.RRF_WEIGHT_INFO,
            "tags": self.RRF_WEIGHT_TAGS,
        }

    DECODE_WORKERS: int = int(os.getenv("CLIMB_DECODE_WORKERS") or 6)
    # Videos per decode -> select -> purge round in `run`. Candidate frames are ~130 MB per hour of
    # video and only exist between decode and purge, so this is what bounds work/ (200 V3C videos
    # are ~29 h, ~4 GB). See runner.process_in_batches.
    PROCESS_BATCH: int = int(os.getenv("CLIMB_PROCESS_BATCH") or 200)
    FFMPEG_THREADS: int = int(os.getenv("CLIMB_FFMPEG_THREADS") or 2)

    # --- Paths ---
    # Root of the source collections: videos, scene files, info JSONs. The layout under it is in
    # /datasets.json, see pipeline/datasets.py. Nothing is ever written here.
    SOURCE_ROOT: str = os.getenv("CLIMB_SOURCE_ROOT") or ""
    LOG_FOLDER: str = str(VIDEO_PROCESSING_ROOT / "logs")
    MIGRATIONS_DIR: str = str(VIDEO_PROCESSING_ROOT / "migrations")

    #   CLIMB_MEDIA_DIR  persistent -- keyframes, thumbnails
    #   CLIMB_WORK_DIR   transient -- raw downloads, candidate frames, extracted audio
    MEDIA_DIR: str = os.getenv("CLIMB_MEDIA_DIR") or str(PROJECT_ROOT / "dataset" / "media")
    WORK_DIR: str = os.getenv("CLIMB_WORK_DIR") or str(PROJECT_ROOT / "dataset" / "work")

    # --- Logging ---
    LOG_FILE: str = "CLIMB.log"
    ERROR_FILE: str = "CLIMB_ERROR.log"
    # Log Levels: DEBUG | INFO | WARN | ERROR | CRITICAL
    LOG_LEVEL_MIN: str = "DEBUG"  # logs with a lower level will be ignored before reaching the other loggers (i.e. console / file), DO NOT TOUCH
    LOG_LEVEL_CONSOLE: str = "INFO"
    LOG_LEVEL_FILE: str = "DEBUG"
    LOG_LEVEL_ERROR: str = "WARN"

    # --- Database ---
    DB_CONTAINER_NAME: str = os.getenv("CLIMB_DB_CONTAINER") or "climb"
    # The volume the cluster lives in; another name is another, empty database.
    DB_VOLUME: str = os.getenv("CLIMB_DB_VOLUME") or "postgres_data"
    # The host address the database port is published on, fixed when the container is created.
    # 127.0.0.1 keeps it to this machine; 0.0.0.0 lets shards on other machines write to it (README 1.7).
    DB_BIND_ADDRESS: str = os.getenv("CLIMB_DB_BIND") or "127.0.0.1"
    # The official postgres image (which pgvector/pgvector is built on) puts PGDATA at
    # /var/lib/postgresql/data. Mounting the parent instead leaves the cluster inside the
    # container's own filesystem, so the volume holds nothing and the data dies with the container.
    DB_CONTAINER_MOUNT_PATH: str = "/var/lib/postgresql/data"
    DB_IMAGE: str = "docker.io/pgvector/pgvector:pg17"
    # The container default is 64 MB, and a parallel HNSW build wants a shared segment the size of
    # maintenance_work_mem (PG_BUILD_MAINTENANCE_WORK_MEM), so `index build` dies with "No space
    # left on device" and falls back to a serial build. A limit, not a reservation.
    DB_SHM_SIZE: str = "8g"

    # --- Vector index ---
    # m=16 / ef_construction=64 are pgvector's defaults. For keyframes that graph loses hits the codes
    # still have: recall@20 at 4000 candidates on V3C1 0.951, 0.962 with 200, 0.968 for comparing every
    # code. The index is as large and as fast, the build takes three times as long. Captions are at
    # 0.992 of 0.996 with 64 (EXPERIMENTS.md, 2026-12-27). `index build` replaces an index built with
    # other values than these.
    HNSW_M: int = 16
    HNSW_EF_CONSTRUCTION = {"keyframe_embedding": 200, "caption_embedding": 64,
                            "transcript_embedding": 64}
    # How many candidates the ANN stage hands to the exact rerank. This is the recall/latency dial.
    # Measured over the 90 TRECVID AVS 2019-21 topics, mean recall@20 against exhaustive exact
    # search, median latency (EXPERIMENTS.md):
    #   35,558 keyframes, course subset, laptop CPU (2026-10-28):
    #     1000 -> 0.956 at 17 ms       2000 -> 0.983 at 33 ms
    #     4000 -> 0.994 at 63 ms      exact -> 1.000 at 73 ms
    #   1,353,460 keyframes, V3C1, shared server under load (2026-10-31):
    #     2000 -> 0.887 at 80 ms       4000 -> 0.938 at 159 ms
    #     8000 -> 0.971 at 309 ms     exact -> 1.000 at 2380 ms
    # The ANN stage ranks by hamming distance on 1-bit vectors, so the true nearest neighbours by
    # cosine are not all inside its top-N, and a fixed N is a shrinking share of a growing
    # collection. 4000 because at V3C1 size it buys 5 points of recall over 2000 for ~80 ms, on a
    # whole search of about half a second (442 ms at 1000 on the laptop CPU, 368 of them the text
    # encoding). Anything above HNSW_EF_SEARCH_MAX, this default included, runs as an iterative
    # scan (see retrievers._ann_rerank).
    ANN_OVERSAMPLE: int = int(os.getenv("CLIMB_ANN_OVERSAMPLE") or 4000)
    HNSW_EF_SEARCH_MAX: int = 1000
    HNSW_MAX_SCAN_TUPLES: int = int(os.getenv("CLIMB_HNSW_MAX_SCAN_TUPLES") or 100_000)

    # --- Postgres tuning: build profile ---
    # A parallel build takes all of it at once, whatever the graph needs (5.3M vectors: under 5 GB).
    PG_BUILD_MAINTENANCE_WORK_MEM: str = os.getenv("CLIMB_INDEX_BUILD_MEMORY") or "8GB"
    PG_BUILD_PARALLEL_WORKERS: int = 7

    # --- Postgres tuning: serve profile ---
    PG_SERVE_SHARED_BUFFERS: str = "4GB"
    PG_SERVE_WORK_MEM: str = "64MB"
    PG_SERVE_EFFECTIVE_CACHE_SIZE: str = "8GB"
    PG_SERVE_HNSW_EF_SEARCH: int = 1000 # hnsw.ef_search caps the rows an HNSW scan returns, silently; 1000 is pgvector's maximum, past it the retrievers switch on the iterative scan.

    @property
    def db_user(self) -> str:
        value = os.getenv("POSTGRES_USER")
        if not value:
            return "postgres"
        return value

    @property
    def db_host(self) -> str:
        value = os.getenv("DB_HOST")
        if not value:
            return "localhost"
        return value

    @property
    def db_port(self) -> str:
        value = os.getenv("DB_PORT")
        if not value:
            return "5432"
        return value

    @property
    def db_name(self) -> str:
        value = os.getenv("POSTGRES_DB_NAME")
        if not value:
            raise ValueError(
                "The property 'POSTGRES_DB_NAME' is required for database operations, please add it to your .env file in the project root directory")
        return value

    @property
    def db_password(self) -> str:
        value = os.getenv("POSTGRES_PASSWORD")
        if not value:
            raise ValueError(
                "The property 'POSTGRES_PASSWORD' is required for database operations, please add it to your .env file in the project root directory")
        return value

    # --- Search Engine URL ---
    @property
    def search_engine_url(self) -> str:
        value = os.getenv("SEARCH_ENGINE_URL")
        if not value:
            raise ValueError(
                "The property 'SEARCH_ENGINE_URL' is required to run the search engine, please add it to your .env file in the project root directory")
        return value

    @property
    def search_engine_port(self) -> int:
        value = os.getenv("SEARCH_ENGINE_PORT")
        if not value:
            raise ValueError(
                "The property 'SEARCH_ENGINE_PORT' is required to run the search engine, please add it to your .env file in the project root directory")
        try:
            return int(value)
        except ValueError as e:
            raise ValueError(
                "SEARCH_ENGINE_PORT must be an integer in your .env file, e.g. SEARCH_ENGINE_PORT=5000") from e

