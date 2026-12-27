// The things a search can look at, and what they are called on screen.
//
// `key` is what the backend expects -- see SOURCE_RETRIEVERS in video_processing/src/retrieval/
// engine.py, which has to agree with this list. `label` is shared with the signal badges on a
// result card, so the picker and the badges can never end up calling the same encoder two names.
export const SOURCES = [
    {key: "visual", label: "Visual", title: "SigLIP2 embeddings of the keyframes"},
    {key: "caption", label: "Caption", title: "VLM shot descriptions, matched by meaning"},
    {key: "ocr", label: "OCR", title: "Text read off the keyframes -- signs, chyrons, subtitles"},
    {key: "asr", label: "ASR", title: "What people said, from the Whisper transcripts"},
    {key: "info", label: "Info", title: "The uploader's title, tags and description (V3C), and query words that are its tags. Re-orders what the others found, by how well the whole video matches"},
];

// The second visual model of a dataset (CLIMB_COLLECTION_MODELS), searching next to SigLIP2. Its
// tickbox only shows while that dataset is picked; `key` is the model's signal name in engine.py.
export const DOMAIN_SOURCES = {
    LHE: {key: "peskavlp", label: "PeskaVLP", title: "PeskaVLP, trained on surgical video lectures and their narration, next to SigLIP2"},
};

export const ALL_SOURCE_KEYS = SOURCES.map((source) => source.key);

// The tickboxes a dataset shows: the five above, with its own model, if it has one, second,
// next to the Visual one it searches beside.
export const sourcesFor = (collection) =>
    DOMAIN_SOURCES[collection]
        ? [SOURCES[0], DOMAIN_SOURCES[collection], ...SOURCES.slice(1)]
        : SOURCES;

export const sourceKeysFor = (collection) => sourcesFor(collection).map((source) => source.key);

// Sources that start unticked for some datasets or task types. Choosing a dataset or switching
// between KIS and AVS applies these; they can still be flipped by hand afterwards. A dataset's own
// model starts ticked unless it is listed here.
//   info: only V3C has info files.
//   asr:  MVK is filmed underwater; its "transcripts" are Whisper hallucinations ("Thank you.").
//         LHE has no sound.
//   ocr and info in AVS: on the 86 TRECVID AVS 2019-21 topics OCR found no relevant shot, and
//         leaving both out raised condensed AP by 0.017 and the relevant shots on the first page by
//         0.8 (EXPERIMENTS.md, 2026-10-28).
//   ocr in MVK and LHE: "bipolar forceps coagulating tissue" in LHE gave 47 OCR-only results of
//         the 48 on the first page, at the lowercase OCR weight 2.0 as at 4.0 (EXPERIMENTS.md,
//         2026-11-02).
//   peskavlp in KIS: it knows instruments, which AVS asks for (54% of the first page against SigLIP2's
//         46% on GynSurg, README 1.7), but not the scene a KIS text describes: on 31 described LHE
//         scenes it put the right video at chance (EXPERIMENTS.md, 2026-12-25).
const OFF_FOR = {
    info: (collection, task) => collection !== "V3C" || task === "avs",
    asr: (collection) => collection === "MVK" || collection === "LHE",
    ocr: (collection, task) => task === "avs" || collection === "MVK" || collection === "LHE",
    peskavlp: (collection, task) => task !== "avs",
};

const startsTicked = (key, collection, task) => !(key in OFF_FOR) || !OFF_FOR[key](collection, task);

export const startingSources = (collection, task, sources) => {
    const own = DOMAIN_SOURCES[collection]?.key;
    const keys = sourceKeysFor(collection);
    const next = keys.filter((key) =>
        key in OFF_FOR ? startsTicked(key, collection, task) : key === own || sources.includes(key));
    // Never leave nothing ticked: fall back to everything this dataset starts with
    return next.length ? next : keys.filter((key) => startsTicked(key, collection, task));
};

// The datasets that can be searched by video, one card per video. In LHE every operation looks like
// the next, so the first page of keyframes hardly ever held the right one. For AVS, which wants many
// keyframes, it is never offered.
const BY_VIDEO_DATASETS = ["LHE"];

export const canSearchByVideo = (collection, task) =>
    task !== "avs" && BY_VIDEO_DATASETS.includes(collection);

// Unticked when the text of a DRES task is filled in: it describes what is seen, and OCR and ASR would
// look for its words on screen and in the speech.
const OFF_FOR_TASK_TEXT = ["ocr", "asr"];

export const sourcesForTaskText = (sources) => {
    const next = sources.filter((key) => !OFF_FOR_TASK_TEXT.includes(key));
    return next.length ? next : sources;
};

// The collections a search can be limited to. `key` is what videos.collection holds (see
// /datasets.json); "" means all of them. At VBS the task says which one it is from.
export const COLLECTIONS = [
    {key: "", label: "All datasets"},
    {key: "V3C", label: "V3C"},
    {key: "MVK", label: "MVK (marine)"},
    {key: "LHE", label: "LHE (medical)"},
];

export const SIGNAL_LABELS = {
    visual: "Visual",
    peskavlp: "PeskaVLP",
    ocr: "OCR",
    ocr_phrase: "OCR",
    transcript: "ASR",
    asr_phrase: "ASR",
    caption: "Caption",
    info: "Info",
    tags: "Tags",
    listing: "Listing",
    similar: "Similar",
};
