/**
 * Claude Code (`claude -p`) with the login of this machine, so it counts towards the limits of that plan.
 *
 *   CLIMB_CLAUDE_COMMAND=claude
 */
const os = require('os');
const run = require('../command');
const {LimitReached, saysLimitReached} = require('../errors');

const COMMAND = process.env.CLIMB_CLAUDE_COMMAND || "claude";

const contentOf = (part) => part.jpeg
    ? {type: "image", source: {type: "base64", media_type: "image/jpeg", data: part.jpeg.toString("base64")}}
    : {type: "text", text: part.text};

const limitOf = (info) => ({
    five_hour: info.unifiedWindows?.five_hour?.utilization ?? null,
    week: info.unifiedWindows?.seven_day?.utilization ?? null,
    resets_at: info.resetsAt ? info.resetsAt * 1000 : null
});

module.exports = {
    // null: the model Claude Code uses by itself
    models: {fast: null, strong: null, best: null},
    parallel: 10, // about 160 MB of memory each
    sheetSide: 5,
    sheetsPerQuestion: 5,
    timeout: 120,
    names: ["Claude Code", "Claude AI", "Claude", "Anthropic", "Haiku", "Sonnet", "Opus"],

    async ask({model, system, parts, signal, timeout, onLimit}) {
        // With a key in the environment Claude Code would bill the API account instead of using the plan
        const {ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN, ...env} = process.env;
        // Without tools, settings or a saved session
        const {out, err} = await run(COMMAND, ["-p", ...(model ? ["--model", model] : []), "--effort", "low", "--tools", "",
            "--strict-mcp-config", "--no-session-persistence", "--setting-sources", "", "--input-format", "stream-json",
            "--output-format", "stream-json", "--verbose", "--system-prompt", system],
        `${JSON.stringify({type: "user", message: {role: "user", content: parts.map(contentOf)}})}\n`,
        {signal, timeout, env, cwd: os.tmpdir()});

        let result = null, limit = null, usedUp = false;
        for (const line of out.split("\n")) {
            if (!line.startsWith("{")) continue;
            let message;
            try {
                message = JSON.parse(line);
            } catch {
                continue; // cut off by the timeout
            }
            if (message.type === "rate_limit_event") {
                limit = limitOf(message.rate_limit_info || {});
                usedUp = message.rate_limit_info?.status === "rejected";
                onLimit(limit);
            }
            if (message.type === "result") result = message;
        }
        if (result && !result.is_error) return result.result;
        const reason = (result?.result || err || "no answer in time").trim();
        throw usedUp || saysLimitReached(reason) ? new LimitReached(limit?.resets_at) : new Error(reason.slice(0, 300));
    }
};
