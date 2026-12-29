const aiPicks = require('../aiPicks');

const COLLECTIONS = ["V3C", "MVK", "LHE"];

exports.state = (req, res) => res.status(200).json({enabled: aiPicks.enabled});

/** Starts checking the results for a text, or answers with the check that is running or done already. */
exports.start = async (req, res) => {
    if (!aiPicks.enabled) return res.status(404).json({error: "AI picks are off, see CLIMB_AI_PICKS"});
    const text = String(req.body?.text || "").trim();
    if (!text) return res.status(400).json({error: "'text' is required"});
    const problem = await aiPicks.missing();
    if (problem) return res.status(503).json({error: problem});

    const asked = String(req.body.collection || "").toUpperCase();
    const collection = COLLECTIONS.includes(asked) ? asked : null;
    const sources = (Array.isArray(req.body.sources) ? req.body.sources : []).map(String).sort();
    res.status(202).json(aiPicks.view(aiPicks.start({text, collection, sources})));
};

const withRun = (answer) => (req, res) => {
    const run = aiPicks.get(req.params.id);
    if (!run) return res.status(404).json({error: "No such check"});
    answer(run);
    res.status(200).json(aiPicks.view(run));
};

exports.get = withRun(() => {
});
exports.stop = withRun(aiPicks.stop);
