/**
 * Codex (`codex exec`) with the login of this machine, so it counts towards the limits of that plan.
 *
 *   CLIMB_CODEX_COMMAND=codex
 */
const fs = require('fs');
const os = require('os');
const path = require('path');
const run = require('../command');
const {LimitReached, saysLimitReached} = require('../errors');

const COMMAND = process.env.CLIMB_CODEX_COMMAND || "codex";

module.exports = {
    // null: the model Codex uses by itself
    models: {fast: null, strong: null, best: null},
    parallel: 5,
    sheetSide: 5,
    sheetsPerQuestion: 5,
    timeout: 180,
    names: ["Codex", "ChatGPT", "OpenAI"],

    async ask({model, system, parts, signal, timeout}) {
        // With a key in the environment Codex could bill the API account instead of using the plan
        const {OPENAI_API_KEY, CODEX_API_KEY, ...env} = process.env;
        const dir = await fs.promises.mkdtemp(path.join(os.tmpdir(), "climb-ai-"));
        try {
            // It takes the pictures as files, all before the text, so the text says what belongs to which
            const files = [], lines = [];
            let label = null;
            for (const part of parts) {
                if (part.jpeg) {
                    const file = path.join(dir, `${files.length + 1}.jpg`);
                    await fs.promises.writeFile(file, part.jpeg);
                    files.push(file);
                    if (label) lines.push(`Image #${files.length} is ${label}`);
                    label = null;
                } else {
                    if (label) lines.push(label);
                    label = part.text;
                }
            }
            if (label) lines.push(label);
            // Nothing of it is kept, and it neither writes files nor searches the web
            const {out, err, code} = await run(COMMAND, ["exec", ...(model ? ["--model", model] : []),
                "--effort", "low", "--sandbox", "read-only", "--web-search", "disabled", "--ephemeral",
                "--ignore-user-config", "--ignore-rules", "--skip-git-repo-check", "--color", "never", "--cd", dir,
                ...files.map((file) => `--image=${file}`), "-"],
            `${system}\nThe attached pictures are all you need, do not run commands.\n\n${lines.join("\n")}\n`,
            {signal, timeout, env, cwd: dir});
            if (code === 0 && out.trim()) return out;
            // The last line has the reason, the ones before it are its progress
            const reason = err.trim().split("\n").pop() || "no answer in time";
            throw saysLimitReached(err) ? new LimitReached() : new Error(reason.slice(0, 300));
        } finally {
            await fs.promises.rm(dir, {recursive: true, force: true});
        }
    }
};
