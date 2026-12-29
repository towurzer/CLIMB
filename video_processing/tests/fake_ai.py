#!/usr/bin/env python3
"""
Stands in for the AIs in test_integration_ai_picks.py and appends what it was asked to $FAKE_AI_LOG.

As a command it is `codex exec` or `claude -p --output-format stream-json`, by its arguments; `serve` is a server with the
OpenAI chat API. $FAKE_AI_MODE: ok, limit (the plan is used up), broken (never an answer).
"""

import contextlib
import json
import os
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def answer(text):
    """The scores for a question, as a model would write them."""
    compared = [int(n) for n in re.findall(r"\bFrame (\d+):$", text, re.MULTILINE)]
    if compared:
        # The one the first look liked least of them is the scene
        frames = {str(n): (80 if n == max(compared) else 10) for n in compared}
    else:
        # Numbers of every sheet, whatever this question was about
        frames = {str(n): 5 for n in range(1, 3000, 100)}
    return "```json\n" + json.dumps({"frames": frames}) + "\n```"


def note(path, source, model, images, prompt, keys=()):
    with open(path, "a") as log:
        log.write(json.dumps({"source": source, "model": model, "images": images, "prompt": prompt,
                              "key": any(key in os.environ for key in keys)}) + "\n")


def given_model():
    return sys.argv[sys.argv.index("--model") + 1] if "--model" in sys.argv else None


def codex(mode, log):
    prompt = sys.stdin.read()
    images = [arg.split("=", 1)[1] for arg in sys.argv if arg.startswith("--image=")]
    assert all(open(image, "rb").read(2) == b"\xff\xd8" for image in images), "not a JPEG"
    note(log, "codex", given_model(), len(images), prompt, ("OPENAI_API_KEY", "CODEX_API_KEY"))
    print("thinking...", file=sys.stderr)
    if mode == "limit":
        sys.exit("You've hit your usage limit. Try again later.")
    if mode == "broken":
        sys.exit("Codex ran out of memory")
    print(answer(prompt))


def claude(mode, log):
    content = json.loads(sys.stdin.readline())["message"]["content"]
    texts = [part["text"] for part in content if part["type"] == "text"]
    note(log, "claude", given_model(), sum(part["type"] == "image" for part in content), texts[-1],
         ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"))

    def say(message):
        print(json.dumps(message), flush=True)

    say({"type": "system", "subtype": "init"})
    say({"type": "rate_limit_event", "rate_limit_info": {
        "status": "rejected" if mode == "limit" else "allowed", "resetsAt": 1893456000,
        "unifiedWindows": {"five_hour": {"utilization": 0.42}, "seven_day": {"utilization": 0.1}}}})
    if mode == "limit":
        say({"type": "result", "is_error": True, "result": "You've hit your session limit"})
        sys.exit(1)
    if mode == "broken":
        sys.exit("Claude Code ran out of memory")
    say({"type": "result", "is_error": False, "result": answer("\n".join(texts))})


@contextlib.contextmanager
def serve(log, models=("qwen3-vl:8b",), mode="ok"):
    """A server with these models. Yields its CLIMB_AI_URL. `mode`: ok, broken (never an answer), slow (takes 60 s)."""

    class Handler(BaseHTTPRequestHandler):
        def reply(self, status, body):
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self.reply(200 if self.path == "/v1/models" else 404, {"data": [{"id": model} for model in models]})

        def do_POST(self):
            asked = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path != "/v1/chat/completions" or asked["model"] not in models:
                return self.reply(404, {"error": {"message": f"model {asked['model']} not found"}})
            content = asked["messages"][-1]["content"]
            texts = [part["text"] for part in content if part["type"] == "text"]
            images = [part["image_url"]["url"] for part in content if part["type"] == "image_url"]
            assert all(image.startswith("data:image/jpeg;base64,/9j/") for image in images), "not a JPEG"
            note(log, "local", asked["model"], len(images), texts[-1])
            if mode == "broken":
                return self.reply(500, {"error": f"{asked['model']} ran out of memory"})
            if mode == "slow":
                time.sleep(60)
            self.reply(200, {"choices": [{"finish_reason": "stop", "message": {
                "content": "<think>{maybe}</think>" + answer("\n".join(texts))}}]})

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("localhost", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://localhost:{server.server_port}/v1"
    finally:
        server.shutdown()


if __name__ == "__main__":
    play = codex if sys.argv[1] == "exec" else claude
    play(os.environ.get("FAKE_AI_MODE", "ok"), os.environ["FAKE_AI_LOG"])
