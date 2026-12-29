/**
 * The interaction log the VBS organizers ask for: every search with its ranked results, and what the
 * operator does with them.
 *
 *   CLIMB_INTERACTION_LOG=file   one JSON object per line in CLIMB_INTERACTION_LOG_DIR (the default)
 *   CLIMB_INTERACTION_LOG=dres   the same, and every entry also goes to the DRES one is logged in to
 *   CLIMB_INTERACTION_LOG=off    nothing
 *
 * Categories and types are the ones of the organizers' "VBS Logging" description. `class` is the
 * interaction class of Jäckl et al., ICMR 2026, and only in the file: DRES has no field for it, as for
 * everything else that toDres leaves out.
 *
 * Best effort: an entry is on the disk before it is sent, and nothing here can fail or delay a search
 * or a submission.
 */
const fs = require('fs');
const path = require('path');
const axios = require('axios');
require('./serviceUrls'); // loads .env
const queries = require('./models/queries');
const teamClient = require('./teamClient');

const MODES = ["file", "dres", "off"];
const asked = (process.env.CLIMB_INTERACTION_LOG || "file").trim().toLowerCase();
const MODE = MODES.includes(asked) ? asked : "file";
if (MODE !== asked) console.warn(`CLIMB_INTERACTION_LOG=${asked} is none of ${MODES.join(", ")}: using file`);

const DIR = process.env.CLIMB_INTERACTION_LOG_DIR || path.resolve(__dirname, '../dataset/logs');
// One file per start of the backend
const FILE = path.join(DIR,
    `interactions-${new Date().toISOString().slice(0, 19).replace(/:/g, "-")}-${process.env.BACKEND_PORT || 8000}.jsonl`);

// The format allows no more results than this
const MAX_RESULTS = 10_000;
const MAX_VALUE_LENGTH = 2000;
const SEND_TIMEOUT_MS = 10_000;
// Waiting for a DRES that does not answer. What falls out of the queue is still in the file.
const MAX_QUEUED = 500;

const frameOf = ({video_id, frame}) =>
    (video_id ? `VId${video_id}${frame == null ? "" : `,FN${frame}`}` : "");
const doing = (verb) => (details) => `${verb} ${frameOf(details)}`.trim();
const given = ({value}) => value;

// What the frontend reports: [class, category, type, value]
const ACTIONS = {
    typed: ["Formulation", "OTHER", "textInput", given],
    sources: ["Formulation", "OTHER", "sources", given],
    exclude: ["Browsing", "FILTER", "excludeVideo", given],
    history: ["Traversing", "BROWSING", "queryHistory", given],
    back: ["Traversing", "BROWSING", "toolLayout", () => "back"],

    // on screen: `value` is "scrollDown 25-48", by position; `seen` in the file names each frame
    results: ["Browsing", "BROWSING", "rankedList", given],
    loadMore: ["Browsing", "BROWSING", "rankedList", ({value}) => `loadMore ${value}`],
    openResult: ["Browsing", "BROWSING", "rankedList", doing("open")],
    // The frames the AI picked out of the results (aiPicks.js): what became of the check, and which one was opened
    aiPicks: ["Other", "OTHER", "aiPicks", given],
    openAiPick: ["Browsing", "BROWSING", "aiPicks", doing("open")],
    videos: ["Browsing", "BROWSING", "exploration", given],
    videoFilter: ["Browsing", "FILTER", "videoId", given],
    byVideo: ["Browsing", "BROWSING", "toolLayout", ({value}) => `one card per video ${value}`],

    // inside one video
    openKeyframes: ["Browsing", "BROWSING", "videoSummary", doing("open")],
    keyframes: ["Browsing", "BROWSING", "videoSummary", given],
    filmstrip: ["Browsing", "BROWSING", "videoSummary", given],
    moments: ["Browsing", "BROWSING", "videoSummary", given],
    openKeyframe: ["Browsing", "BROWSING", "videoSummary", doing("select")],
    openMoment: ["Browsing", "BROWSING", "videoSummary", doing("select")],
    stepKeyframe: ["Browsing", "BROWSING", "temporalContext", frameOf],
    play: ["Browsing", "BROWSING", "videoPlayer", doing("play")],
    pause: ["Browsing", "BROWSING", "videoPlayer", doing("pause")],
    seek: ["Browsing", "BROWSING", "videoPlayer", doing("seek")],
    loop: ["Browsing", "BROWSING", "videoPlayer", ({value}) => `loop ${value}`],
    closePlayer: ["Browsing", "BROWSING", "videoPlayer", () => "close"],

    sendHint: ["Other", "COOPERATION", "hint", doing("send")],
    openHint: ["Other", "COOPERATION", "hint", doing("open")],
    dismissHint: ["Other", "COOPERATION", "hint", doing("dismiss")],
    team: ["Other", "COOPERATION", "team", given],
    avsSession: ["Other", "COOPERATION", "avsSession", given],
    teamSubmissions: ["Other", "COOPERATION", "teamSubmissions", given],

    dataset: ["Other", "FILTER", "dataset", given],
    tab: ["Other", "BROWSING", "toolLayout", given],
    taskType: ["Other", "BROWSING", "toolLayout", given],
    task: ["Other", "OTHER", "task", given],
    reset: ["Other", "BROWSING", "resetAll", given],
    submit: ["Other", "OTHER", "submission", ({video_id, start_ms, text}) => [
        video_id && `VId${video_id}${start_ms == null ? "" : `,${start_ms}ms`}`, text
    ].filter(Boolean).join(" ")]
};

// Which type of the format a source of ours is
const SOURCE_TYPES = {
    visual: "jointEmbedding",
    peskavlp: "jointEmbedding",
    caption: "caption",
    ocr: "OCR",
    asr: "ASR",
    info: "metadata"
};

let login = null; // {dres_url, sessionId, evaluationId, evaluationName}
let delivery = null; // {refused, reported, sent, failed}, since that login
let queue = [];
let sending = false;
let writable = true;
let written = 0;

const event = (timestamp, category, type, value) =>
    ({timestamp, category, type, value: String(value ?? "").slice(0, MAX_VALUE_LENGTH)});

const write = (entry) => {
    const line = {
        id: written + 1,
        ...entry,
        evaluation: login?.evaluationId ?? null,
        user: teamClient.currentUser()
    };
    try {
        if (written === 0) fs.mkdirSync(DIR, {recursive: true});
        fs.appendFileSync(FILE, `${JSON.stringify(line)}\n`);
        written += 1;
        writable = true;
    } catch (error) {
        if (writable) console.warn(`Interaction log: cannot write ${FILE}: ${error.message}`);
        writable = false;
    }
};

// What DRES accepts of an entry: it refuses fields it does not know
const toDresEvents = (events) =>
    events.map(({timestamp, category, type, value}) => ({timestamp, category, type, value}));
const toDres = {
    query: ({timestamp, events}) => ({timestamp, events: toDresEvents(events)}),
    result: ({timestamp, sortType, resultSetAvailability, results, events}) => ({
        timestamp, sortType, resultSetAvailability,
        results: results.map(({answer, rank}) => ({answer, rank})),
        events: toDresEvents(events)
    })
};

const report = (outcome, message) => {
    if (delivery.reported === outcome) return;
    delivery.reported = outcome;
    console.log(`Interaction log: ${message}`);
};

const sendNext = async () => {
    const {to, kind, body} = queue.shift();
    if (to !== login || delivery.refused) return;
    try {
        await axios.post(`${to.dres_url}/api/v2/log/${kind}/${to.evaluationId}`, body,
            {params: {session: to.sessionId}, timeout: SEND_TIMEOUT_MS});
        if (to !== login) return;
        delivery.sent += 1;
        report("taken", "DRES takes it");
    } catch (error) {
        if (to !== login) return;
        const status = error.response?.status;
        const reason = status ? `HTTP ${status}` : error.code || "no answer";
        delivery.failed += 1;
        delivery.refused = status === 403;
        report(reason, `DRES does not take it (${reason}), it is still written to ${FILE}`);
    }
};

const send = (kind, entry) => {
    if (MODE !== "dres" || !login || delivery.refused) return;
    queue.push({to: login, kind, body: toDres[kind](entry)});
    if (queue.length > MAX_QUEUED) queue.shift();
    if (sending) return;
    sending = true;
    // One after the other: in order, and never more than one request on top of the operator's own
    (async () => {
        while (queue.length) await sendNext();
    })().finally(() => {
        sending = false;
    });
};

const log = (kind, entry) => {
    write({kind, ...entry});
    send(kind, entry);
};

// A bug in the log must not reach the search or submission it is about
const safely = (record) => (...args) => {
    if (MODE === "off") return;
    Promise.resolve().then(() => record(...args))
        .catch((error) => console.warn("Interaction log:", error.message));
};

/** Interactions: [{action, at, ...details}], `action` one of ACTIONS. `at` is when it happened, in ms. */
const interactions = safely((list) => {
    const events = list.map(({action, at, ...details}) => {
        const [group, category, type, valueOf] = ACTIONS[action] || ["Other", "OTHER", String(action), given];
        return {
            ...details,
            ...event(Number.isInteger(at) ? at : Date.now(), category, type, valueOf(details)),
            class: group, action
        };
    });
    if (events.length) log("query", {timestamp: Date.now(), events});
});

// A sequence is one value with its stages in order, "a cat >> a dog"
const perStage = (stages, textsOf) => {
    const texts = stages.map((stage) => textsOf(stage).filter(Boolean).join("; "));
    return texts.some(Boolean) ? texts.join(" >> ").trim() : null;
};

/** The state of a text search as events, one per type of the format that ranks or filters. */
const queryEvents = (at, query, parsed, searchedBy) => {
    const {stages} = parsed;
    const types = new Set(searchedBy.map((source) => SOURCE_TYPES[source]));
    const plain = (type) => (stage) => (types.has(type) ? stage.free_text : null);
    const values = [
        ["TEXT", "jointEmbedding", perStage(stages, (s) => [plain("jointEmbedding")(s)])],
        ["TEXT", "caption", perStage(stages, (s) => [plain("caption")(s)])],
        ["TEXT", "OCR", perStage(stages, (s) => [...s.ocr_phrases, plain("OCR")(s)])],
        ["TEXT", "ASR", perStage(stages, (s) => [...s.asr_phrases, plain("ASR")(s)])],
        ["TEXT", "metadata", perStage(stages, (s) => [...s.tags, plain("metadata")(s)])],
        ["FILTER", "OCR", perStage(stages, (s) => s.ocr_filters)],
        ["FILTER", "videoId", parsed.only_videos.join(",")],
        ["FILTER", "excludeVideo", [...new Set([...parsed.exclude_videos, ...query.exclude])].join(",")],
        ["FILTER", "dataset", query.collection]
    ];
    return values.filter(([, , value]) => value)
        .map(([category, type, value]) => event(at, category, type, value));
};

const momentOf = (result) => Math.round(result.keyframe_time_ms ?? result.start_time_ms);

// A result is its keyframe, the moment that is submitted from it. A sequence goes on to the keyframe of
// its last stage.
const ranked = (result, index) => {
    const chain = [result, ...(result.temporal_partners || [])].filter((r) => r.video_id === result.video_id);
    return {
        answer: {mediaItemName: result.video_id, start: momentOf(result), end: momentOf(chain[chain.length - 1])},
        rank: index + 1,
        keyframe_id: result.keyframe_id,
        frame: result.frame_number,
        score: result.score,
        signals: result.signals
    };
};

/**
 * A new result list, whole: what is on the first page and everything one can page to. `query` is the
 * request as the search got it, for the file. `isNew` is false for a list that has grown in the
 * background, which nobody searched for.
 */
const resultList = ({at, query, results, events, isNew = true}) => {
    const rankedBy = events.filter(({category}) => category === "TEXT" || category === "IMAGE");
    if (isNew) {
        log("query", {
            timestamp: Date.now(),
            events: events.map((e) => ({...e, class: "Query Submission", action: "search"}))
        });
    }
    log("result", {
        timestamp: Date.now(),
        sortType: rankedBy.length === 1 ? rankedBy[0].type : "fusion",
        resultSetAvailability: "all",
        results: results.slice(0, MAX_RESULTS).map(ranked),
        events,
        query: {...query, at}
    });
};

const ALL_SOURCES = Object.keys(SOURCE_TYPES);

/** `at` is when the search came in, `payload` what the search worker answered. */
const textSearch = safely(({at, query, payload, results, isNew}) => {
    // One card per video is ranked by some of the sources only
    const searchedBy = payload.by_video?.signals ?? (query.sources.length ? query.sources : ALL_SOURCES);
    resultList({at, query, results, isNew, events: queryEvents(at, query, payload.parsed, searchedBy)});
});

const similarSearch = safely(async ({at, query, results}) => {
    const source = await queries.getKeyframePosition(query.keyframe_id);
    const events = [event(at, "IMAGE", "globalFeatures", frameOf(source ?? {}))];
    if (query.exclude.length) events.push(event(at, "FILTER", "excludeVideo", query.exclude.join(",")));
    if (query.collection) events.push(event(at, "FILTER", "dataset", query.collection));
    resultList({at, query, results, events});
});

/** How far this computer's clock is behind the one of DRES, null if DRES does not say. */
const clockOffset = async ({dres_url, sessionId}) => {
    try {
        const before = Date.now();
        const {data} = await axios.get(`${dres_url}/api/v2/status/time`,
            {params: {session: sessionId}, timeout: SEND_TIMEOUT_MS});
        const offset = Math.round(data.timeStamp - (before + Date.now()) / 2);
        return Number.isFinite(offset) ? offset : null;
    } catch (error) {
        return null;
    }
};

/** After every DRES login. */
const useLogin = safely(async ({dres_url, sessionId, evaluationId, evaluationName}) => {
    login = {dres_url, sessionId, evaluationId, evaluationName};
    delivery = {refused: false, reported: null, sent: 0, failed: 0};
    queue = [];
    const offset = await clockOffset(login);
    write({kind: "login", timestamp: Date.now(), dres_url, evaluation_name: evaluationName, dres_clock_offset_ms: offset});
});

const state = () => ({
    mode: MODE,
    file: written ? FILE : null,
    written,
    dres: MODE === "dres" && login
        ? {evaluation: login.evaluationName, sent: delivery.sent, failed: delivery.failed, waiting: queue.length}
        : null
});

const describe = () => ({
    file: `written to ${DIR}, not sent (CLIMB_INTERACTION_LOG=dres sends it to DRES as well)`,
    dres: `written to ${DIR} and sent to the DRES one is logged in to`,
    off: "off"
})[MODE];

module.exports = {interactions, textSearch, similarSearch, useLogin, state, describe, ACTIONS};
