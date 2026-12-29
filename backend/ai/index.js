/**
 * Which AI answers, from .env:
 *
 *   CLIMB_AI_PICKS=local                        the source, off if left out
 *   CLIMB_AI_MODEL=qwen3-vl:8b-instruct         one model for all three jobs, or one each:
 *   CLIMB_AI_MODEL_FAST=qwen3-vl:4b-instruct    reads the sheets of V3C and MVK
 *   CLIMB_AI_MODEL_STRONG=qwen3-vl:8b-instruct  reads the sheets of LHE
 *   CLIMB_AI_MODEL_BEST=qwen3-vl:32b-instruct   compares the best frames
 *   CLIMB_AI_PARALLEL=8                         questions at once
 *   CLIMB_AI_SHEET=3                            thumbnails per side of a sheet
 *   CLIMB_AI_SHEETS=1                           sheets per question
 *   CLIMB_AI_TIMEOUT=300                        seconds per question
 *
 * A job can have a source of its own, written in front of the model: CLIMB_AI_MODEL_BEST=local:qwen3-vl:32b-instruct.
 *
 * Every file in sources/ is a source, named like its file: local, codex, claude. It exports
 *
 *   models             {fast, strong, best}: what it uses for the jobs unless .env says otherwise, null for "its own
 *                      choice"
 *   parallel, sheetSide, sheetsPerQuestion, timeout
 *                      the same for the numbers above
 *   names              words that name it: they are taken out of errors before those reach the screen
 *   missing(models)    optional: why it cannot answer (null if it can), looked up before every check
 *   ask({model, system, parts, signal, timeout, onLimit})
 *                      asks one question and resolves to the text of the answer. `parts` are {text} and {jpeg: Buffer}, in
 *                      order, `timeout` is in ms. Throws LimitReached (errors.js) if a plan is used up, and calls
 *                      onLimit({five_hour, week, resets_at}) if it knows how much of it is
 */
const fs = require('fs');
const path = require('path');
require('../serviceUrls'); // loads .env

const SOURCES = Object.fromEntries(fs.readdirSync(path.join(__dirname, "sources")).filter((file) => file.endsWith(".js"))
    .map((file) => [path.basename(file, ".js"), require(`./sources/${file}`)]));
const JOBS = ["fast", "strong", "best"];

const setting = (name) => (process.env[name] || "").trim();
const numberOf = (name) => Math.max(parseInt(setting(name), 10) || 0, 0) || null;

const asked = setting("CLIMB_AI_PICKS").toLowerCase();
const enabled = !["", "off", "0", "false"].includes(asked);
const known = Object.hasOwn(SOURCES, asked);

/** {source, model} for a job. */
function choiceFor(job) {
    const wanted = setting(`CLIMB_AI_MODEL_${job.toUpperCase()}`) || setting("CLIMB_AI_MODEL");
    // A model can have a colon of its own (qwen3-vl:8b-instruct), so only the name of a source counts as one
    const [, name, model] = wanted.match(/^([^:]+)(?::(.*))?$/) || [];
    if (Object.hasOwn(SOURCES, name ?? "")) return {source: name, model: model || SOURCES[name].models[job]};
    return {source: asked, model: wanted || SOURCES[asked].models[job]};
}

const choices = enabled && known ? Object.fromEntries(JOBS.map((job) => [job, choiceFor(job)])) : null;
const used = [...new Set(Object.values(choices || {}).map(({source}) => source))];

/** Why nobody can be asked, null if it works. */
async function missing() {
    if (!known) {
        console.warn(`AI picks: CLIMB_AI_PICKS can be ${Object.keys(SOURCES).join(", ")}`);
        return `CLIMB_AI_PICKS=${asked} is no AI source, the backend's output lists them`;
    }
    for (const name of used) {
        const models = Object.values(choices).filter(({source}) => source === name).map(({model}) => model);
        const problem = await SOURCES[name].missing?.(models);
        if (problem) return problem;
    }
    return null;
}

const describe = () => {
    const jobs = JOBS.map((job) => `${job} ${choices[job].source}${choices[job].model ? `:${choices[job].model}` : ""}`);
    return `${jobs.join(", ")}, ${settingsFor("fast").parallel} questions at once`;
};

/** How the source of a job is asked. */
const settingsFor = (job) => {
    const source = SOURCES[choices[job].source];
    return {
        parallel: numberOf("CLIMB_AI_PARALLEL") || source.parallel,
        sheetSide: numberOf("CLIMB_AI_SHEET") || source.sheetSide,
        sheetsPerQuestion: numberOf("CLIMB_AI_SHEETS") || source.sheetsPerQuestion
    };
};

let limit = null; // what a source last said about its plan

/** One question for a job, answered with a text. */
const ask = (job, {system, parts, signal}) => {
    const {source, model} = choices[job];
    return SOURCES[source].ask({
        model, system, parts, signal,
        timeout: (numberOf("CLIMB_AI_TIMEOUT") || SOURCES[source].timeout) * 1000,
        onLimit: (now) => limit = now
    });
};

/** An error as the screen shows it: which AI it was is only in the backend's output. */
const neutral = (message) => {
    if (!message || !choices) return message;
    const names = [...Object.values(choices).map(({model}) => model).filter(Boolean), ...used.flatMap((name) => SOURCES[name].names)]
        .sort((a, b) => b.length - a.length).map((name) => name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
    if (!names.length) return message;
    return message.replace(new RegExp(`(?<!\\w)(${names.join("|")})(?!\\w)`, "gi"), "AI").replace(/\bAI( AI)+\b/g, "AI");
};

module.exports = {enabled, missing, describe, settingsFor, ask, neutral, limit: () => limit};
