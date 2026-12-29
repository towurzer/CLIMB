const {spawn} = require('child_process');

/** Runs the command line tool of an AI with `input` on stdin, and answers with what it wrote: {out, err, code}. */
module.exports = function run(command, args, input, {signal, timeout, env, cwd}) {
    return new Promise((resolve, reject) => {
        const child = spawn(command, args, {cwd, env, signal, timeout, stdio: ["pipe", "pipe", "pipe"]});
        let out = "", err = "";
        child.stdout.setEncoding("utf8").on("data", (part) => out += part);
        child.stderr.setEncoding("utf8").on("data", (part) => err += part);
        child.stdin.on("error", () => {
        }); // it ended before reading everything, `close` says why
        child.on("error", (error) => reject(error.code === "ENOENT"
            ? new Error("The AI command is not installed, see README 2.8") : error));
        child.on("close", (code) => resolve({out, err, code}));
        child.stdin.end(input);
    });
};
