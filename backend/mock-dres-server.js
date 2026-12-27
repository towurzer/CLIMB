/**
 * A mock DRES v2 server, for developing and testing submission without a live competition.
 *
 * It implements only what `controller/dres.controller.js` and `dresVerdicts.js` actually call --
 * login, the client evaluation list, currentTask, submit, the list of submissions, the server's time and the
 * two log routes of `interactionLog.js` -- but it implements them strictly: a wrong session is
 * a 401, an unknown evaluation is a 404, and a submission that omits `mediaItemCollectionName`
 * while naming a media item, or a log entry that is not exactly in DRES's format, is a 400.
 *
 *   node backend/mock-dres-server.js            # port 8080
 *   MOCK_DRES_PORT=9090 node ...                # somewhere else
 *   MOCK_REQUIRE_COLLECTION=0 node ...          # accept payloads without a collection name
 *   MOCK_EVALUATION_NAME=MMM2027 node ...       # instead of IVADL26
 *
 * Test hooks, all outside /api so they can never collide with the real surface:
 *   POST /mock/verdict     {verdict, httpStatus}  what the next submissions answer
 *   POST /mock/task        {name, collectionName, ...} swap the current task
 *   GET  /mock/submissions                       everything received, newest last
 *   POST /mock/judge       {video_id, verdict}    a judge decides on everything sent for that video
 *   POST /mock/viewing     {allowed}              whether participants may list the submissions
 *   GET  /mock/logs                              every log entry received, newest last
 *   POST /mock/logging     {httpStatus}           what the next log entries are answered with
 *   POST /mock/reset                             back to defaults, submissions cleared
 */

const express = require('express');

const app = express();
// A result log holds up to 10,000 results
app.use(express.json({limit: '5mb'}));

const PORT = process.env.MOCK_DRES_PORT || 8080;
const REQUIRE_COLLECTION = process.env.MOCK_REQUIRE_COLLECTION !== '0';
const EVALUATION_NAME = process.env.MOCK_EVALUATION_NAME || 'IVADL26';

// `rival` is on another team
const USERS = {admin: 'password', rival: 'password'};
const DEFAULTS = {
    verdict: 'CORRECT',
    httpStatus: 200,
    task: {
        id: 'task-001',
        name: 'KIS Task 1',
        taskGroup: 'KIS-Visual',
        taskType: 'KIS',
        duration: 300,
        status: 'RUNNING',
        collectionId: 'c-ivadl-01',
        collectionName: 'IVADL',
        mediaCollectionName: 'IVADL'
    },
    // What evaluation/{id}/state and the task's hint answer with
    elapsed: 0,
    hints: [],
    // DRES locks a running task's hint for participants; hintLocked makes the mock do the same.
    hintLocked: false,
    viewingAllowed: true,
    logStatus: 200
};

let sessions = new Map();
let state = structuredClone(DEFAULTS);
let submissions = [];
let logs = [];

const EVALUATIONS = [
    {id: `eval-${EVALUATION_NAME.toLowerCase()}`, name: EVALUATION_NAME, status: 'ACTIVE', templateId: 'tpl-1'},
    {id: 'eval-other', name: 'SomeOtherEvaluation', status: 'ACTIVE', templateId: 'tpl-2'}
];

const log = (...args) => console.log(`[mock-dres ${new Date().toISOString().slice(11, 19)}]`, ...args);

/** DRES carries the session as a query parameter, not a header. */
const requireSession = (req, res) => {
    const session = req.query.session;
    if (!session || !sessions.has(session)) {
        res.status(401).json({status: false, description: 'Unauthorized: invalid session'});
        return null;
    }
    return session;
};

// login

app.post('/api/v2/login', (req, res) => {
    const {username, password} = req.body || {};
    if (!username || USERS[username] !== password) {
        log(`login REJECTED for ${username}`);
        return res.status(401).json({status: false, description: 'Invalid credentials'});
    }
    const sessionId = `sess-${Math.random().toString(36).slice(2, 12)}`;
    sessions.set(sessionId, {username, since: Date.now()});
    log(`login ok  ${username} -> ${sessionId}`);
    res.status(200).json({id: `user-${username}`, username, role: 'PARTICIPANT', sessionId});
});

// evaluations

app.get('/api/v2/client/evaluation/list', (req, res) => {
    if (!requireSession(req, res)) return;
    res.status(200).json(EVALUATIONS);
});

/**
 * Both shapes are served: DRES puts the evaluation in the path, but answering the bare form too
 * costs nothing and means a client that has not been updated still gets a task rather than a 404
 * it would silently swallow.
 */
const currentTask = (req, res) => {
    if (!requireSession(req, res)) return;
    const evaluationId = req.params.evaluationId || req.query.evaluationId;
    if (evaluationId && !EVALUATIONS.some(e => e.id === evaluationId)) {
        return res.status(404).json({status: false, description: `No evaluation ${evaluationId}`});
    }
    res.status(200).json(state.task);
};

app.get('/api/v2/client/evaluation/currentTask/:evaluationId', currentTask);
app.get('/api/v2/client/evaluation/currentTask', currentTask);

const forEvaluation = (answer) => (req, res) => {
    if (!requireSession(req, res)) return;
    const evaluation = EVALUATIONS.find(e => e.id === req.params.evaluationId);
    if (!evaluation) return res.status(404).json({status: false, description: 'No such evaluation'});
    res.status(200).json(answer(evaluation));
};

app.get('/api/v2/evaluation/:evaluationId/state', forEvaluation((evaluation) => ({
    evaluationId: evaluation.id,
    evaluationStatus: 'ACTIVE',
    taskId: state.task.id,
    taskStatus: state.task.status,
    taskTemplateId: `tpl-${state.task.id}`,
    timeLeft: state.task.duration - state.elapsed,
    timeElapsed: state.elapsed
})));

app.get('/api/v2/evaluation/:evaluationId/info', forEvaluation((evaluation) => ({
    ...evaluation,
    taskTemplates: [{...state.task, templateId: `tpl-${state.task.id}`}]
})));

// All texts at once, whatever their offset, like DRES. DRES, though, denies a participant the hint
// of a task that has not ended yet; hintLocked reproduces that 403 so the task bar can be tested
// against it.
app.get('/api/v2/evaluation/:evaluationId/template/task/:templateId/hint', (req, res) => {
    if (!requireSession(req, res)) return;
    const evaluation = EVALUATIONS.find(e => e.id === req.params.evaluationId);
    if (!evaluation) return res.status(404).json({status: false, description: 'No such evaluation'});
    if (state.hintLocked) {
        return res.status(403).json({status: false,
            description: 'Access denied; participants can only access the hint of a task after the task has ended.'});
    }
    res.status(200).json({taskId: `tpl-${state.task.id}`, sequence: state.hints, loop: false});
});

// submission

app.post('/api/v2/submit/:evaluationId', (req, res) => {
    if (!requireSession(req, res)) return;

    const {evaluationId} = req.params;
    if (!EVALUATIONS.some(e => e.id === evaluationId)) {
        return res.status(404).json({status: false, description: `No evaluation ${evaluationId}`});
    }

    const answerSets = req.body?.answerSets;
    if (!Array.isArray(answerSets) || answerSets.length === 0) {
        return res.status(400).json({status: false, description: 'answerSets must be a non-empty array'});
    }

    // DRES reads answers.first() and ignores the rest, which is why CLIMB sends one POST per
    // answer for AVS rather than one POST with many answers. Warn loudly if that ever regresses.
    for (const set of answerSets) {
        if (!Array.isArray(set.answers) || set.answers.length === 0) {
            return res.status(400).json({status: false, description: 'answers must be a non-empty array'});
        }
        if (set.answers.length > 1) {
            log(`WARNING: answer set carried ${set.answers.length} answers; DRES grades only the first`);
        }
    }

    const answer = answerSets[0].answers[0];
    const hasMediaItem = answer.mediaItemName !== undefined && answer.mediaItemName !== null;

    // The rule this mock exists for.
    // Recorded so a test can assert the one-answer-per-POST shape AVS depends on, rather than
    // having to read the server log for the warning above.
    const shape = {
        answerSets: answerSets.length,
        answersInFirstSet: answerSets[0].answers.length,
        maxAnswersInAnySet: Math.max(...answerSets.map((set) => set.answers.length))
    };

    if (REQUIRE_COLLECTION && hasMediaItem && !answer.mediaItemCollectionName) {
        log(`submit REJECTED: mediaItemName=${answer.mediaItemName} without mediaItemCollectionName`);
        submissions.push({at: Date.now(), evaluationId, answer, shape, accepted: false, verdict: null});
        return res.status(400).json({
            status: false,
            description: 'Field mediaItemCollectionName is required when mediaItemName is set'
        });
    }
    if (!hasMediaItem && !answer.text) {
        return res.status(400).json({
            status: false, description: 'An answer needs either a media item or a text answer'
        });
    }

    const verdict = state.verdict;
    const httpStatus = state.httpStatus;
    submissions.push({
        at: Date.now(), evaluationId, answer, shape, accepted: true, verdict,
        username: sessions.get(req.query.session).username, taskId: state.task.id
    });
    log(`submit ok  ${JSON.stringify(answer)} -> ${verdict} (${httpStatus})`);

    res.status(httpStatus).json({
        status: true,
        submission: verdict,
        description: `Submission received: ${verdict}`
    });
});

// Everybody's submissions to the current task, each with its verdict as it is now
const submissionList = (req, res) => {
    if (!requireSession(req, res)) return;
    const {evaluationId, timestamp = 0} = req.params;
    if (!EVALUATIONS.some(e => e.id === evaluationId)) {
        return res.status(404).json({status: false, description: 'No such evaluation'});
    }
    if (!state.viewingAllowed) return res.status(403).json({status: false, description: 'Access denied.'});
    res.status(200).json(submissions
        .filter((s) => s.accepted && s.evaluationId === evaluationId && s.taskId === state.task.id
            && s.at >= Number(timestamp))
        .map((s, i) => ({
            submissionId: `submission-${i}`,
            teamId: `team-${s.username}`,
            teamName: s.username,
            memberId: `user-${s.username}`,
            memberName: s.username,
            timestamp: s.at,
            answers: [{
                id: `set-${i}`,
                status: s.verdict,
                taskId: state.task.id,
                answers: [{
                    type: s.answer.mediaItemName ? 'TEMPORAL' : 'TEXT',
                    item: s.answer.mediaItemName ? {name: s.answer.mediaItemName} : null,
                    text: s.answer.text || null,
                    start: s.answer.start ?? null,
                    end: s.answer.end ?? null
                }]
            }]
        })));
};
app.get('/api/v2/evaluation/:evaluationId/submission/list', submissionList);
app.get('/api/v2/evaluation/:evaluationId/submission/list/after/:timestamp', submissionList);

// interaction and result log

app.get('/api/v2/status/time', (req, res) => res.status(200).json({timeStamp: Date.now()}));

const isText = (value) => typeof value === 'string';
const isInt64 = (value) => Number.isSafeInteger(value);
const isInt32 = (value) => Number.isInteger(value) && Math.abs(value) < 2 ** 31;
const listOf = (check) => (value) => {
    if (!Array.isArray(value)) return 'must be a list';
    for (const [i, item] of value.entries()) {
        const problem = check(item);
        if (problem) return `[${i}] ${problem}`;
    }
    return null;
};
const is = (test, what) => (value) => (test(value) ? null : `must be ${what}`);
// Every field there and no other, as DRES's API description has it (additionalProperties: false)
const shapeOf = (required, optional = {}) => (value) => {
    if (typeof value !== 'object' || value === null) return 'must be an object';
    const unknown = Object.keys(value).find((key) => !(key in required) && !(key in optional));
    if (unknown) return `has an unknown field ${unknown}`;
    for (const [key, check] of Object.entries(required)) {
        const problem = value[key] == null ? 'is missing' : check(value[key]);
        if (problem) return `${key} ${problem}`;
    }
    for (const [key, check] of Object.entries(optional)) {
        const problem = value[key] == null ? null : check(value[key]);
        if (problem) return `${key} ${problem}`;
    }
    return null;
};

const CATEGORIES = ['TEXT', 'IMAGE', 'SKETCH', 'FILTER', 'BROWSING', 'COOPERATION', 'OTHER'];
const text = is(isText, 'a text');
const time = is(isInt64, 'a whole number');
const queryEvents = listOf(shapeOf({
    timestamp: time,
    category: is((value) => CATEGORIES.includes(value), `one of ${CATEGORIES.join(', ')}`),
    type: text,
    value: text
}));
const answers = listOf(shapeOf({
    answer: shapeOf({}, {text, mediaItemName: text, mediaItemCollectionName: text, start: time, end: time})
}, {rank: is(isInt32, 'a whole number')}));
const LOG_FORMATS = {
    query: shapeOf({timestamp: time, events: queryEvents}),
    result: shapeOf({
        timestamp: time, sortType: text, resultSetAvailability: text, results: answers, events: queryEvents
    })
};

app.post('/api/v2/log/:kind/:evaluationId', (req, res) => {
    if (!requireSession(req, res)) return;
    const {kind, evaluationId} = req.params;
    if (!LOG_FORMATS[kind] || !EVALUATIONS.some(e => e.id === evaluationId)) {
        return res.status(404).json({status: false, description: 'No such evaluation'});
    }
    const problem = LOG_FORMATS[kind](req.body);
    const status = problem ? 400 : state.logStatus;
    logs.push({at: Date.now(), kind, evaluationId, status, problem, body: req.body});
    if (problem) log(`${kind} log REJECTED: ${problem}`);
    if (status !== 200) return res.status(status).json({status: false, description: problem || 'Not taken'});
    log(`${kind} log ok, ${kind === 'query'
        ? req.body.events.map((e) => `${e.category}/${e.type} ${e.value}`).join(' | ')
        : `${req.body.results.length} results by ${req.body.sortType}`}`);
    res.status(200).json({status: true, description: 'Log received'});
});

// test hooks

app.get('/mock/logs', (req, res) => res.status(200).json(logs));

app.post('/mock/logging', (req, res) => {
    state.logStatus = req.body?.httpStatus || 200;
    res.status(200).json({httpStatus: state.logStatus});
});

app.post('/mock/judge', (req, res) => {
    const {video_id, verdict, username} = req.body || {};
    const judged = submissions.filter((s) => s.accepted && s.verdict === 'INDETERMINATE'
        && (s.answer.mediaItemName ?? null) === (video_id ?? null) && (!username || s.username === username));
    judged.forEach((s) => { s.verdict = verdict; });
    log(`judged ${video_id || 'the text answers'}: ${verdict} (${judged.length})`);
    res.status(200).json({judged: judged.length});
});

app.post('/mock/viewing', (req, res) => {
    state.viewingAllowed = Boolean(req.body?.allowed);
    res.status(200).json({allowed: state.viewingAllowed});
});

app.post('/mock/verdict', (req, res) => {
    const {verdict, httpStatus} = req.body || {};
    if (verdict) state.verdict = verdict;
    if (httpStatus) state.httpStatus = httpStatus;
    log(`verdict set to ${state.verdict} (${state.httpStatus})`);
    res.status(200).json({verdict: state.verdict, httpStatus: state.httpStatus});
});

app.post('/mock/task', (req, res) => {
    const {hints, elapsed, hintLocked, ...task} = req.body || {};
    state.task = {...state.task, ...task};
    if (hints) state.hints = hints;
    if (elapsed !== undefined) state.elapsed = elapsed;
    if (hintLocked !== undefined) state.hintLocked = hintLocked;
    log(`task set to ${JSON.stringify(state.task)}`);
    res.status(200).json(state.task);
});

app.get('/mock/submissions', (req, res) => res.status(200).json(submissions));

app.post('/mock/reset', (req, res) => {
    state = structuredClone(DEFAULTS);
    submissions = [];
    logs = [];
    sessions = new Map();
    log('reset');
    res.status(200).json({ok: true});
});

app.get('/mock/health', (req, res) => res.status(200).json({
    ok: true, requireCollection: REQUIRE_COLLECTION, submissions: submissions.length
}));

app.listen(PORT, () => {
    log(`listening on http://localhost:${PORT}`);
    log(`login with admin/password; mediaItemCollectionName ${REQUIRE_COLLECTION ? 'REQUIRED' : 'optional'}`);
});
