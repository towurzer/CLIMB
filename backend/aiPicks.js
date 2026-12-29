/**
 * AI picks: an AI looks through the results for the text of a task and says which frames are most likely from the
 * scene. It only shows them, submitting stays with the operator.
 *
 * Two looks: the first scores all frames on numbered sheets of thumbnails, the second compares the best ones with every
 * detail of the text and gives a percentage. How often that finds the scene: EXPERIMENTS.md, 2026-12-28. Which AI does
 * it is a setting, off without one: ai/index.js.
 */
const crypto = require('crypto');
const fs = require('fs');
const path = require('path');
const ai = require('./ai');
const {LimitReached} = require('./ai/errors');
const queries = require('./models/queries');
const {shardOf, keyframeName} = require('./mediaPaths');

const MEDIA_DIR = process.env.CLIMB_MEDIA_DIR || path.resolve(__dirname, '../dataset/media');

// `every`: all frames get a score, otherwise only the ones that fit. `spread`: frames this close in one video are the
// same pick; null means one pick per video.
const PLANS = {
    // The operations look alike: more frames, one per 20 s, and a stronger first look
    LHE: {frames: 2500, windowMs: 20_000, firstLook: "strong", every: true, best: 50, spread: 20_000},
    other: {frames: 500, windowMs: null, firstLook: "fast", every: false, best: 25, spread: null}
};
const SECOND_LOOK = "best";

const CELL_WIDTH = 284, CELL_HEIGHT = 160;
const KEPT_RUNS = 50;

const SYSTEM = "You compare numbered video frames with the description of one scene. You answer only with the JSON that is asked for.";
const asQuote = (text) => `"${text}"`;
const firstPrompt = (text, every) => `Somebody looks for one scene in a video archive and describes it like this:
${asQuote(text)}
The scene lasts several seconds and the description may cover several shots, so one frame can show only a part of it. The sheets above show frames from different videos, each with its number in the top left corner.
${every
        ? "How well does each frame fit this scene? Give every frame a score from 0 to 10: 10 = the details of the description are there, 5 = fits in general, 0 = does not fit. Leave out no number, and use the whole range, so that the best frames stand out."
        : "Which frames could be from this scene? Score them from 1 to 10: 10 = the details of the description are there, 5 = fits in general, 1 = a weak similarity. Leave out frames that do not fit."} Answer with {"frames": {"<number>": <score>, ...}}.`;
const secondPrompt = (text, count) => `Somebody looks for one scene in a video archive and describes it like this:
${asQuote(text)}
The scene lasts several seconds and the description may cover several shots, so one frame can show only a part of it. Above are the ${count} most promising frames, each after its number. Compare them with every detail of the description.
How likely is it, in percent, that a frame is from exactly this scene? Most descriptions fit one video only, and often none of the frames is from it: then all numbers are low. Answer with {"frames": {"<number>": <percent>, ...}} for all of them.`;

// Only loaded when the picks are on, so a backend without it runs as before
const sharp = () => require('sharp');

const pictureOf = (result, kind) =>
    path.join(MEDIA_DIR, kind, shardOf(result.video_id), result.video_id, keyframeName(result.shot_index, result.kf_index));

/** One sheet of numbered thumbnails, `side` by `side`. A thumbnail that is missing leaves its cell black. */
async function sheetOf(frames, firstNumber, side) {
    const cells = await Promise.all(frames.map(async (frame, index) => {
        const left = index % side * CELL_WIDTH;
        const top = Math.floor(index / side) * CELL_HEIGHT;
        const input = await sharp()(pictureOf(frame, "thumbs"))
            .resize(CELL_WIDTH - 2, CELL_HEIGHT - 2, {fit: "inside", withoutEnlargement: true}).toBuffer().catch(() => null);
        return input && {input, left, top};
    }));
    const numbers = frames.map((_, index) => {
        const label = String(firstNumber + index);
        const x = index % side * CELL_WIDTH, y = Math.floor(index / side) * CELL_HEIGHT;
        return `<rect x="${x}" y="${y}" width="${12 * label.length + 6}" height="22" fill="black"/>`
            + `<text x="${x + 3}" y="${y + 18}" font-family="sans-serif" font-size="20" fill="yellow">${label}</text>`;
    });
    const width = side * CELL_WIDTH, height = side * CELL_HEIGHT;
    const overlay = Buffer.from(`<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}">${numbers.join("")}</svg>`);
    return {jpeg: await sharp()({create: {width, height, channels: 3, background: "black"}})
        .composite([...cells.filter(Boolean), {input: overlay, left: 0, top: 0}]).jpeg({quality: 85}).toBuffer()};
}

const largeOf = async (frame) => ({jpeg: await sharp()(pictureOf(frame, "kf"))
    .resize(683, 384, {fit: "inside", withoutEnlargement: true}).jpeg({quality: 85}).toBuffer()});

/** The numbers in an answer: [[number, value], ...]. */
const numbersIn = (answer) => {
    const json = answer.match(/\{[\s\S]*\}/);
    const frames = json ? JSON.parse(json[0]).frames : null;
    if (!frames || typeof frames !== "object") throw new Error("the answer holds no scores");
    return Object.entries(frames).map(([number, value]) => [parseInt(number, 10), Number(value)])
        .filter(([number, value]) => Number.isInteger(number) && Number.isFinite(value));
};

const ask = async (look, parts, signal) => numbersIn(await ai.ask(look, {system: SYSTEM, parts, signal}));

/** A second try for anything but a used up limit or a stopped run. */
const askTwice = async (look, parts, signal) => {
    try {
        return await ask(look, parts, signal);
    } catch (error) {
        if (signal.aborted || error instanceof LimitReached) throw error;
        console.warn(`AI picks: trying again: ${error.message}`);
        return ask(look, parts, signal);
    }
};

/** Runs `work` for every item, `count` at a time. */
async function inParallel(items, count, work) {
    const queue = [...items.entries()];
    await Promise.all(Array.from({length: Math.min(count, items.length)}, async () => {
        for (let next = queue.shift(); next; next = queue.shift()) await work(next[1], next[0]);
    }));
}

const samePick = (a, b, spread) =>
    a.video_id === b.video_id && (spread == null || Math.abs(a.keyframe_time_ms - b.keyframe_time_ms) <= spread);

/** Best first, by the percentage, then the first look, then the search; one per video or moment. */
function picksOf(frames, scores, percents, spread) {
    const order = [...percents.keys()].filter((number) => percents.get(number) > 0)
        .sort((a, b) => percents.get(b) - percents.get(a) || scores.get(b) - scores.get(a) || a - b);
    const picks = [];
    for (const number of order) {
        const frame = frames[number - 1];
        if (picks.some((pick) => samePick(pick, frame, spread))) continue;
        picks.push({...frame, certainty: Math.min(Math.round(percents.get(number)), 100), search_rank: number});
    }
    return picks;
}

async function look(run, signal) {
    const plan = PLANS[run.collection] || PLANS.other;
    const {results: frames} = await queries.searchByText(
        run.text, [], plan.frames, run.sources, run.collection, false, plan.windowMs);
    signal.throwIfAborted();
    run.frames = frames.length;
    if (!frames.length) return [];

    run.state = "looking";
    const {parallel, sheetSide, sheetsPerQuestion} = ai.settingsFor(plan.firstLook);
    const perSheet = sheetSide ** 2, perQuestion = perSheet * sheetsPerQuestion;
    const questions = [];
    for (let at = 0; at < frames.length; at += perQuestion) questions.push(at);
    const scores = new Map();
    let failed = 0, lastError = null;
    await inParallel(questions, parallel, async (from) => {
        const part = frames.slice(from, from + perQuestion);
        try {
            const sheets = [];
            for (let at = 0; at < part.length; at += perSheet) {
                sheets.push(await sheetOf(part.slice(at, at + perSheet), from + at + 1, sheetSide));
            }
            for (const [number, score] of await askTwice(plan.firstLook, [...sheets, {text: firstPrompt(run.text, plan.every)}], signal)) {
                // A number of another sheet is a slip of the model
                if (number > from && number <= from + part.length && score > 0) scores.set(number, score);
            }
        } catch (error) {
            if (signal.aborted || error instanceof LimitReached) throw error;
            failed += part.length;
            lastError = error;
        }
        run.checked += part.length;
    });
    if (failed === frames.length) throw lastError;
    if (failed) run.note = `${failed} of ${frames.length} frames could not be checked`;

    run.state = "comparing";
    const best = [...scores.keys()].sort((a, b) => scores.get(b) - scores.get(a) || a - b).slice(0, plan.best);
    if (!best.length) return [];
    const pictures = await Promise.all(best.map(async (number) => [{text: `Frame ${number}:`}, await largeOf(frames[number - 1])]));
    const answer = await askTwice(SECOND_LOOK, [...pictures.flat(), {text: secondPrompt(run.text, best.length)}], signal);
    return picksOf(frames, scores, new Map(answer.filter(([number]) => scores.has(number))), plan.spread);
}

const runs = new Map(); // id -> run, oldest first
const FINISHED = ["done", "failed", "stopped"];
const isRunning = (run) => !FINISHED.includes(run.state);

const stop = (run) => {
    if (!run || !isRunning(run)) return;
    run.state = "stopped";
    run.controller.abort();
};

/** Checks a text, or hands back what is known: the same text, dataset and sources are never checked twice. */
function start({text: asked, collection, sources}) {
    const id = crypto.createHash('sha1').update(JSON.stringify([asked, collection, sources])).digest('hex');
    const known = runs.get(id);
    if (known && (known.state === "done" || isRunning(known))) return known;

    // One text at a time: a new one is what the operator is after now
    runs.forEach(stop);
    const run = {id, text: asked, collection, sources, state: "searching", frames: 0, checked: 0, picks: [], note: null,
        error: null, started: Date.now(), seconds: null, controller: new AbortController()};
    runs.delete(id);
    runs.set(id, run);
    for (const old of runs.keys()) if (runs.size > KEPT_RUNS) runs.delete(old);

    look(run, run.controller.signal).then((picks) => {
        if (!isRunning(run)) return;
        run.picks = picks;
        run.state = "done";
    }).catch((error) => {
        if (!isRunning(run)) return;
        run.controller.abort(); // the other calls of a run that failed
        run.error = error.response?.data?.detail || error.message;
        run.state = "failed";
    }).finally(() => {
        run.seconds = Math.round((Date.now() - run.started) / 100) / 10;
        console.log(`AI picks: ${run.state} after ${run.seconds} s, ${run.checked} of ${run.frames} frames, `
            + `${run.picks.length} picks, best ${run.picks[0]?.certainty ?? 0}%${run.error ? `, ${run.error}` : ""}`
            + (ai.limit()?.five_hour != null ? `, 5-hour limit at ${Math.round(ai.limit().five_hour * 100)}%` : ""));
    });
    return run;
}

/** Why the picks cannot run, null if they can. Checked when asked for: mounting the drive or starting a server needs no restart. */
const missing = async () => {
    try {
        sharp();
    } catch {
        return "sharp is not installed: run npm install in backend/";
    }
    if (!fs.existsSync(MEDIA_DIR)) return `${MEDIA_DIR} does not exist (is the drive mounted?)`;
    return ai.missing();
};

const view = ({controller, sources, ...run}) => ({...run, error: ai.neutral(run.error), limit: ai.limit()});

module.exports = {
    enabled: ai.enabled,
    describe: async () => ai.enabled ? `on, ${await missing() || ai.describe()}` : "off",
    missing, start, stop, view,
    get: (id) => runs.get(id) || null
};
