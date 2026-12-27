const interactionLog = require('../interactionLog');

/** What the operator did in the frontend, see ACTIONS in interactionLog.js. */
exports.logInteractions = (req, res) => {
    const events = req.body?.events;
    if (!Array.isArray(events) || events.some((event) => !event?.action)) {
        return res.status(400).json({error: "'events' must be a list of {action, at, ...}"});
    }
    interactionLog.interactions(events);
    res.status(204).end();
};

exports.logState = (req, res) => res.status(200).json(interactionLog.state());
