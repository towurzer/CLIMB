/**
 * Verdicts that arrive after the submission. DRES answers with INDETERMINATE while a judge still has to
 * look, and never tells the submitter what came of it: it has to be asked.
 *
 * What it can be asked for is the list of everybody's submissions to the current task, in AVS with the
 * other teams' videos and verdicts. ownSubmissions() is the only code that sees that list. It keeps this
 * login's submissions and nothing of the others, and nothing here logs or stores the answer.
 *
 * DRES is only asked while a submission of ours waits, and only for what is not older than that one.
 */
const crypto = require('crypto');
const axios = require('axios');

const POLL_MS = parseInt(process.env.DRES_VERDICT_POLL_MS || '10000', 10);
// A task's judges are done by then.
const GIVE_UP_MS = 15 * 60 * 1000;
// A submission DRES does not list by then is not going to be found.
const LISTED_WITHIN_MS = 60 * 1000;
// How far DRES's time for a submission may be from the time of its answer.
const SAME_SUBMISSION_MS = 5000;
const MAX_KEPT = 500;

const isFinal = (verdict) => Boolean(verdict) && verdict !== "INDETERMINATE";

let login = null; // {dres_url, sessionId, evaluationId, userId}
let refused = false; // this DRES does not let participants see submissions
let waiting = []; // {id, at, since, video_id, onVerdict, listed}, oldest first
const verdicts = new Map(); // id -> the verdict that came later
let timer = null;

/** When DRES answered, by its own clock. The header has whole seconds, so the middle of that second. */
const answeredAt = (response) => {
    const second = Date.parse(response.headers?.date);
    return second ? second + 500 : Date.now();
};

/** This login's submissions: [{at, video_id, verdict}]. video_id is null where DRES hides it. */
const ownSubmissions = (list, userId) => (Array.isArray(list) ? list : [])
    .filter((submission) => submission.memberId === userId)
    .map((submission) => ({
        at: submission.timestamp,
        video_id: submission.answers?.[0]?.answers?.[0]?.item?.name ?? null,
        verdict: submission.answers?.[0]?.status
    }));

/** The submission in DRES's list that is `mine`: the nearest in time, of the same video. */
const findSubmission = (own, mine) => own
    .filter((s) => Math.abs(s.at - mine.at) <= SAME_SUBMISSION_MS)
    .filter((s) => !s.video_id || !mine.video_id || s.video_id === mine.video_id)
    .sort((a, b) => Math.abs(a.at - mine.at) - Math.abs(b.at - mine.at))[0] || null;

const ask = async () => {
    const {dres_url, sessionId, evaluationId, userId} = login;
    const after = Math.min(...waiting.map((mine) => mine.at)) - SAME_SUBMISSION_MS;
    const response = await axios.get(
        `${dres_url}/api/v2/evaluation/${evaluationId}/submission/list/after/${after}`,
        {params: {session: sessionId}, timeout: 15_000}
    );
    return ownSubmissions(response.data, userId);
};

const drop = (mine) => {
    waiting = waiting.filter((other) => other !== mine);
};

const settle = (mine, verdict) => {
    drop(mine);
    verdicts.set(mine.id, verdict);
    if (verdicts.size > MAX_KEPT) verdicts.delete(verdicts.keys().next().value);
    console.log(`DRES verdict for ${mine.video_id || "a text answer"}, ` +
        `${Math.round((Date.now() - mine.since) / 1000)} s after submitting: ${verdict}`);
    mine.onVerdict?.(verdict);
};

const check = async () => {
    waiting = waiting.filter((mine) => Date.now() - mine.since < GIVE_UP_MS);
    if (!waiting.length) return;
    const asked = login;
    try {
        const own = await ask();
        if (login !== asked) return;
        for (const mine of [...waiting]) {
            const found = findSubmission(own, mine);
            if (isFinal(found?.verdict)) settle(mine, found.verdict);
            // Listed before and gone now: the next task has started, and DRES only lists the current one's
            else if (!found && (mine.listed || Date.now() - mine.since > LISTED_WITHIN_MS)) drop(mine);
            else mine.listed = Boolean(found);
        }
    } catch (error) {
        if (login !== asked) return;
        const status = error.response?.status;
        if (status === 403) {
            refused = true;
            waiting = [];
            console.log("DRES does not show participants their submissions: later verdicts stay unknown.");
        } else if (status !== 404) { // 404: no task at the moment
            console.warn("Could not ask DRES for later verdicts:", status || error.code || "no answer");
        }
    }
};

const schedule = () => {
    if (timer || !waiting.length) return;
    timer = setTimeout(async () => {
        await check();
        timer = null;
        schedule();
    }, POLL_MS);
    timer.unref();
};

/** After every DRES login. The same user in the same evaluation goes on waiting. */
const useLogin = (next) => {
    const same = login && ["dres_url", "evaluationId", "userId"].every((key) => login[key] === next[key]);
    if (!same) waiting = [];
    login = {...next};
    refused = false;
};

/**
 * Waits for the verdict of a submission DRES has just taken without one. `response` is its answer.
 * Returns the id the verdict will be found under, null if it cannot be learned.
 */
const waitFor = (response, {video_id = null, onVerdict = null} = {}) => {
    if (!login?.userId || refused) return null;
    const mine = {
        id: crypto.randomUUID(),
        at: answeredAt(response),
        since: Date.now(),
        video_id,
        onVerdict
    };
    waiting.push(mine);
    schedule();
    return mine.id;
};

/** {waiting: [id], verdicts: {id: verdict}} */
const state = () => ({
    waiting: waiting.map((mine) => mine.id),
    verdicts: Object.fromEntries(verdicts)
});

module.exports = {useLogin, waitFor, state, isFinal};
