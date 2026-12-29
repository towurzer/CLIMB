const axios = require('axios')
const avsClient = require('../avsSessionClient');
const avsView = require('../avsView');
const teamClient = require('../teamClient');
const dresTask = require('../dresTask');
const dresVerdicts = require('../dresVerdicts');
const interactionLog = require('../interactionLog');

let dresState = {
    connected: false,
    dres_url: "https://vbs.videobrowsing.org",
    sessionId: null,
    userId: null,
    evaluationId: null,
    evaluationName: null
};

// DRES answers every submission with a meaningful HTTP status, see https://raw.githubusercontent.com/dres-dev/DRES/master/doc/oas-client.json; under "/api/v2/submit/{evaluationId}"
const DRES_STATUS_SUMMARY = {
    200: "Accepted & graded",
    202: "Accepted - awaiting verdict",
    400: "Bad request - malformed submission",
    401: "Unauthorized - DRES session expired",
    404: "Not found - no active task or evaluation",
    412: "Rejected by the server"
};

const summarizeDresStatus = (code) => {
    if (!code) return "No response from DRES";
    return DRES_STATUS_SUMMARY[code] || `DRES responded with HTTP ${code}`;
};

// DRES requires mediaItemCollectionName alongside mediaItemName whenever the server hosts more
// than one collection, and it is a property of the running task rather than of the shot, so it
// is read from currentTask rather than hardcoded. Cached briefly: every submission would otherwise
// pay a round trip, but a competition switches tasks (and can switch collection with them) often
// enough that caching it for the whole session would eventually submit against the wrong one.
const COLLECTION_TTL_MS = 30_000;
let collectionCache = {at: 0, name: null};

const resolveCollectionName = async () => {
    if (Date.now() - collectionCache.at < COLLECTION_TTL_MS && collectionCache.name) {
        return collectionCache.name;
    }
    try {
        const taskRes = await axios.get(
            `${dresState.dres_url}/api/v2/client/evaluation/currentTask/${dresState.evaluationId}`,
            {params: {session: dresState.sessionId}}
        );
        const task = taskRes.data || {};
        // The spelling has moved between DRES versions; take the first that is actually present.
        const name = task.collectionName || task.mediaCollectionName
            || task.mediaItemCollectionName || task.collection?.name || null;
        if (name) collectionCache = {at: Date.now(), name};
        return name;
    } catch (error) {
        console.warn("Could not read currentTask for the collection name:",
            error.response?.data || error.message);
        return collectionCache.name;
    }
};

const logSubmission = (answer, verdict) => interactionLog.interactions([{
    action: "submit",
    at: Date.now(),
    video_id: answer.mediaItemName,
    start_ms: answer.start,
    end_ms: answer.end,
    text: answer.text,
    verdict
}]);

const submitAnswerSet = async (res, answer, {successMessage, errorLabel, record = null}) => {
    if (!dresState.connected || !dresState.evaluationId) {
        return res.status(401).json({error: "Not connected to DRES. Please login first."});
    }

    if (answer.mediaItemName && !answer.mediaItemCollectionName) {
        const collectionName = await resolveCollectionName();
        if (collectionName) {
            answer = {...answer, mediaItemCollectionName: collectionName};
        } else {
            console.warn("Submitting without mediaItemCollectionName: currentTask named no collection.");
        }
    }

    const payload = {answerSets: [{answers: [answer]}]};
    const submitUrl = `${dresState.dres_url}/api/v2/submit/${dresState.evaluationId}`;

    console.log("DRES submit payload:", JSON.stringify({url: submitUrl, payload}, null, 2));

    try {
        // axios resolves 200 and 202 alike, so the status has to be read off the response
        const response = await axios.post(submitUrl, payload, {
            params: {session: dresState.sessionId}
        });

        // Without a verdict DRES has not judged it yet
        const status = response.data?.submission || "INDETERMINATE";
        logSubmission(answer, status);
        const scene = record && {
            scene_id: record.scene_id,
            video_id: record.video_id,
            start_frame: record.start_frame,
            end_frame: record.end_frame,
            // The team login's username; without one the record falls back to CLIMB_USER
            user: teamClient.currentUser()
        };

        // The DRES answer is what scores; recording the delivered scene into the AVS session is a
        // best-effort overlay that must never block or alter this response. Deliberately not
        // awaited: the recording may now travel to a remote session service, and the operator gets
        // their verdict back immediately instead of waiting on it. It cannot reject.
        if (record) {
            // The team hears about a video once, from whoever submitted it first. Asked before
            // recording, which puts this submission into the session.
            const tellTeam = avsClient.holdsVideo(status)
                && !avsView.isVideoHeld(record.avs_session, record.video_id);

            avsClient.record(record.avs_session, {...scene, status}).then(() => tellTeam && teamClient.sendHint({
                video_id: record.video_id,
                scene_id: record.scene_id,
                keyframe_id: record.keyframe_id,
                result: status
            })).catch((err) => console.error("AVS record failed (non-fatal):", err.message));
        }

        // A judge's verdict comes later. It goes into the session too, so a video that turns out
        // wrong is shown again.
        const verdictId = dresVerdicts.isFinal(status) ? null : dresVerdicts.waitFor(response, {
            video_id: answer.mediaItemName || null,
            onVerdict: scene && ((verdict) => avsClient.record(record.avs_session, {...scene, status: verdict}))
        });

        return res.status(200).json({
            status: response.status === 202 ? "pending" : "success",
            dres_status: response.status,
            status_summary: summarizeDresStatus(response.status),
            verdict: response.data?.submission || null,
            verdict_id: verdictId,
            message: successMessage,
            dres_response: response.data
        });

    } catch (error) {
        const dresStatus = error.response?.status || null;
        console.error(`${errorLabel}:`, error.response?.data || error.message);
        logSubmission(answer, `not taken (${dresStatus || "no answer"})`);

        return res.status(400).json({
            error: errorLabel,
            dres_status: dresStatus,
            status_summary: summarizeDresStatus(dresStatus),
            details: error.response?.data?.description || error.message
        });
    }
};

const loggedIn = () => {
    dresState.connected = true;
    dresVerdicts.useLogin(dresState);
    interactionLog.useLogin(dresState);
};

exports.connectDres = async (req, res) => {
    const {username, password, dres_url, dres_name} = req.body;

    if (dres_url) dresState.dres_url = dres_url;

    // requested evaluation name (frontend defaults to IVADL26)
    const requestedName = dres_name || "IVADL26";

    try {
        console.log(`Connecting to DRES at ${dresState.dres_url}...`);

        // Login
        const loginRes = await axios.post(`${dresState.dres_url}/api/v2/login`, {
            username,
            password
        });

        dresState.sessionId = loginRes.data.sessionId;
        dresState.userId = loginRes.data.id || null;

        // Active Sessions
        const evalRes = await axios.get(`${dresState.dres_url}/api/v2/client/evaluation/list`, {
            params: {session: dresState.sessionId}
        });

        const evaluations = evalRes.data;

        // try to find requested evaluation by name or id
        const targetEval = evaluations.find(e => e.name === requestedName || e.id === requestedName);

        if (targetEval) {
            dresState.evaluationId = targetEval.id;
            dresState.evaluationName = targetEval.name;
        } else if (evaluations.length > 0) {
            // default to first available evaluation and inform the client
            dresState.evaluationId = evaluations[0].id;
            dresState.evaluationName = evaluations[0].name;
            console.log(`${requestedName} not found. Defaulting to: ${dresState.evaluationName}`);
            // return with info that we defaulted
            loggedIn();

            return res.status(200).json({
                status: "success",
                evaluation_id: dresState.evaluationId,
                selected_name: dresState.evaluationName,
                defaulted: true,
                message: `Requested evaluation '${requestedName}' not found. Defaulting to first: ${dresState.evaluationName}`
            });
        } else {
            dresState.connected = false;
            return res.status(404).json({error: "No active evaluations found on the DRES server."});
        }

        loggedIn();

        res.status(200).json({
            status: "success",
            evaluation_id: dresState.evaluationId,
            selected_name: dresState.evaluationName || requestedName,
            defaulted: false,
            message: `Connected to DRES successfully. Evaluation: ${dresState.evaluationName || requestedName} (${dresState.evaluationId})`
        });

    } catch (error) {
        // prefer the DRES server response if available
        const dresErr = error.response?.data;
        console.error("DRES Connection Error:", dresErr || error.message);
        dresState.connected = false;
        if (dresErr) {
            // forward the original DRES response inside our error payload
            return res.status(500).json({
                error: "Failed to connect to DRES.",
                details: error.message,
                dres_error: dresErr
            });
        }
        return res.status(500).json({error: "Failed to connect to DRES.", details: error.message});
    }
};

exports.dresStatus = async (req, res) => {
    res.status(200).json({
        connected: dresState.connected,
        evaluation_id: dresState.evaluationId,
        evaluation_name: dresState.evaluationName,
        dres_url: dresState.dres_url
    });
};

/** What came of the submissions DRES had not judged yet, by the `verdict_id` they were answered with. */
exports.laterVerdicts = (req, res) => res.status(200).json(dresVerdicts.state());

// CLIMB_HOLD_BACK_TASK_TEXT=1 keeps back the texts whose time has not come. Without it every text DRES
// has sent is shown.
const HOLD_BACK_TEXT = process.env.CLIMB_HOLD_BACK_TASK_TEXT === "1";

// DRES locks a running task's hint for participants ("...only after the task has ended"), so the
// hint is read best-effort: without it the task still has its kind, dataset and time left, which
// come from info and state. A hint that does arrive may carry megabytes of video, so the result is
// cached once per task; the promise is shared so several tabs make one request.
let taskCache = {key: null, details: null};

const readFromDres = async (path) => (await axios.get(`${dresState.dres_url}/api/v2/${path}`, {
    params: {session: dresState.sessionId},
    timeout: 15_000
})).data;

const readHint = async (evaluationId, templateId) => {
    try {
        return await readFromDres(`evaluation/${evaluationId}/template/task/${templateId}/hint`);
    } catch (error) {
        return null;
    }
};

const loadTaskDetails = async (evaluationId, templateId) => {
    const [info, hint] = await Promise.all([
        readFromDres(`evaluation/${evaluationId}/info`),
        readHint(evaluationId, templateId)
    ]);
    const template = (info.taskTemplates || []).find((t) => t.templateId === templateId) || {};
    return {
        name: template.name || "",
        dataset: dresTask.datasetOf(template.name, template.taskGroup, info.name),
        kind: dresTask.kindOf(template.taskType, template.taskGroup, template.name),
        hints: dresTask.textHintsOf(hint)
    };
};

const logTexts = (details, state) => {
    const offsets = details.hints.map((hint) => `${hint.offset}s`).join(", ") || "none";
    console.log(`DRES task ${details.name}: texts for ${offsets} received ${state.timeElapsed}s into the task`);
    return details;
};

const taskDetails = (evaluationId, state) => {
    const key = `${dresState.dres_url} ${evaluationId} ${state.taskId}`;
    if (taskCache.key !== key) {
        const details = loadTaskDetails(evaluationId, state.taskTemplateId)
            .then((loaded) => logTexts(loaded, state));
        taskCache = {key, details};
        details.catch(() => {
            if (taskCache.details === details) taskCache = {key: null, details: null};
        });
    }
    return taskCache.details;
};

// The running task and its latest text. `task` is null between tasks.
exports.currentTask = async (req, res) => {
    const {connected, evaluationId} = dresState;
    if (!connected || !evaluationId) return res.status(200).json({connected: false, task: null});

    try {
        const state = await readFromDres(`evaluation/${evaluationId}/state`);
        if (state.taskStatus !== "RUNNING" || !state.taskId) {
            return res.status(200).json({connected: true, task: null});
        }
        const {hints, ...details} = await taskDetails(evaluationId, state);
        return res.status(200).json({
            connected: true,
            task: {
                id: `${evaluationId}/${state.taskId}`,
                ...details,
                text: dresTask.latestText(hints, HOLD_BACK_TEXT ? state.timeElapsed : Infinity),
                time_elapsed: state.timeElapsed,
                time_left: state.timeLeft
            }
        });
    } catch (error) {
        const status = error.response?.status;
        console.warn("Could not read the running task from DRES:", status || error.message);
        return res.status(502).json({error: summarizeDresStatus(status)});
    }
};

// Kis answer submitted (shot), also records it for avs sessions.
exports.submitToDres = async (req, res) => {
    const {scene_id, keyframe_id, video_id, start_frame, end_frame, start_time_ms, end_time_ms, avs_session} = req.body;

    return submitAnswerSet(res, {
        text: null,
        mediaItemName: video_id,
        start: start_time_ms,
        end: end_time_ms
    }, {
        successMessage: "Submitted successfully!",
        errorLabel: "DRES Submission failed",
        record: avs_session ? {avs_session, scene_id, keyframe_id, video_id, start_frame, end_frame} : null
    });
};

// VQA answer submitted together with the selected shot
exports.submitVqaToDres = async (req, res) => {
    const {text_answer, video_id, start_time_ms, end_time_ms} = req.body;
    const textToSubmit = (text_answer || "").trim();

    if (!textToSubmit) {
        return res.status(400).json({error: "VQA text is required for submission."});
    }

    return submitAnswerSet(res, {
        text: textToSubmit,
        mediaItemName: video_id || null,
        start: start_time_ms || null,
        end: end_time_ms || null
    }, {
        successMessage: `VQA Answer '${textToSubmit}' submitted successfully!`,
        errorLabel: "DRES VQA Submission failed"
    });
};

// VQA answer submitted on its own, DRES only needs the text property for these tasks
exports.submitVqaTextOnlyToDres = async (req, res) => {
    const {text_answer} = req.body;
    const textToSubmit = (text_answer || "").trim();

    if (!textToSubmit) {
        return res.status(400).json({error: "VQA text is required for submission."});
    }

    return submitAnswerSet(res, {text: textToSubmit}, {
        successMessage: `VQA Answer '${textToSubmit}' submitted successfully (text only)!`,
        errorLabel: "DRES VQA Submission failed"
    });
};
