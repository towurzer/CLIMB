const clock = (ms) => new Date(ms).toLocaleTimeString("en-GB", {hour: "2-digit", minute: "2-digit"});

/** The plan behind an AI is used up. Asking again is no use before `resetsAt` (ms, null if unknown). */
class LimitReached extends Error {
    constructor(resetsAt = null) {
        super(`The AI limit is used up${resetsAt ? ` until ${clock(resetsAt)}` : ""}`);
    }
}

const saysLimitReached = (message) => /(hit|reached) your .*limit|limit (was )?reached/i.test(message);

module.exports = {LimitReached, saysLimitReached};
