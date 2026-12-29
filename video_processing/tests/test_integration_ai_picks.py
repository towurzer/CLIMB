"""
AI picks (backend/aiPicks.js) through a backend of our own, with fake_ai.py in place of the AIs: nothing is
sent anywhere. Needs the worker and the thumbnails of the corpus.

    pytest -m integration tests/test_integration_ai_picks.py
"""

import contextlib
import json
import time
from pathlib import Path

import pytest

import fake_ai
from conftest import free_port, get_json, post_json, spawn_backend

pytestmark = pytest.mark.integration

TEXT = "a person standing next to a table in a bright room, then a car drives by"
FAKE = Path(fake_ai.__file__)
MODEL = "qwen3-vl:8b"


@pytest.fixture
def picks(worker, corpus, tmp_path):
    """Starts a backend with the picks on and the stand-ins in a mode: (base url, what they were asked)."""
    log = tmp_path / "asked.jsonl"
    open_backends = []

    def start(source="local", mode="ok", models=(MODEL,), **env):
        backend = spawn_backend(free_port(), **{
            "CLIMB_AI_PICKS": source, "CLIMB_AI_URL": servers.enter_context(fake_ai.serve(log, models, mode)),
            "CLIMB_CODEX_COMMAND": FAKE, "CLIMB_CLAUDE_COMMAND": FAKE, "FAKE_AI_MODE": mode, "FAKE_AI_LOG": log,
            "OPENAI_API_KEY": "must-not-be-used", "ANTHROPIC_API_KEY": "must-not-be-used",
            # What the .env of this machine sets
            **{f"CLIMB_AI_{name}": "" for name in ("MODEL", "MODEL_FAST", "MODEL_STRONG", "MODEL_BEST", "PARALLEL", "SHEET",
                                                   "SHEETS", "TIMEOUT", "KEY", "OPTIONS")}, **env})
        base = backend.__enter__()
        open_backends.append(backend)
        return base, lambda: [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    with contextlib.ExitStack() as servers:
        yield start
        for backend in open_backends:
            backend.__exit__(None, None, None)


def _check(base, text=TEXT, collection="V3C", sources=("visual", "caption")):
    status, run = post_json(f"{base}/climb/ai-picks", {"text": text, "collection": collection, "sources": list(sources)})
    assert status == 202, run
    return run


def _finished(base, run, seconds=60):
    for _ in range(seconds * 5):
        _, run = get_json(f"{base}/climb/ai-picks/{run['id']}")
        if run["state"] in ("done", "failed", "stopped"):
            return run
        time.sleep(0.2)
    raise AssertionError(f"still {run['state']} after {seconds} s")


def test_off_unless_asked_for(worker):
    with spawn_backend(free_port(), CLIMB_AI_PICKS="") as base:
        assert get_json(f"{base}/climb/ai-picks") == (200, {"enabled": False})
        assert post_json(f"{base}/climb/ai-picks", {"text": TEXT})[0] == 404


@pytest.mark.parametrize("source", ["local", "codex", "claude"])
def test_the_best_frames_come_back_as_results(picks, source):
    base, asked = picks(source, CLIMB_AI_SHEET=5)
    run = _finished(base, _check(base))
    assert run["state"] == "done", run
    assert run["frames"] == run["checked"] == 500 and run["note"] is None
    assert [pick["certainty"] for pick in run["picks"]] == sorted((p["certainty"] for p in run["picks"]), reverse=True)
    best = run["picks"][0]
    assert best["certainty"] == 80 and best["thumbnail_url"] and best["video_url"] and best["keyframe_time_ms"] is not None
    # One pick per video
    assert len({pick["video_id"] for pick in run["picks"]}) == len(run["picks"])
    # The place it has in the search
    _, page = get_json(f"{base}/climb/search?q={TEXT.replace(' ', '%20')}&collection=V3C&sources=visual,caption"
                       f"&per_page=1&offset={best['search_rank'] - 1}")
    assert page["results"][0]["keyframe_id"] == best["keyframe_id"]

    calls = asked()
    first, second = calls[:-1], calls[-1]
    # 500 frames are 20 sheets, a server gets them one by one
    assert [c["images"] for c in first] == ([1] * 20 if source == "local" else [5] * 4)
    assert {c["model"] for c in calls} == {MODEL if source == "local" else None}
    # Of the numbers the fake names only the ones each question was about count: 1, 101, ... 401
    assert second["images"] == 5
    assert all(c["source"] == source and TEXT in c["prompt"] and not c["key"] for c in calls)


def test_the_same_text_is_checked_once(picks):
    base, asked = picks()
    run = _finished(base, _check(base))
    calls = len(asked())
    again = _check(base)
    assert again["id"] == run["id"] and again["state"] == "done" and again["picks"] == run["picks"]
    assert len(asked()) == calls
    assert _check(base, collection="MVK")["id"] != run["id"]


def test_lhe_gets_one_frame_per_twenty_seconds_and_the_stronger_first_look(picks, db):
    with db.cursor() as cur:
        cur.execute("SELECT count(*) FROM videos WHERE collection = 'LHE'")
        if not cur.fetchone()[0]:
            pytest.skip("no LHE videos")
    base, asked = picks(models=["small", "large"], CLIMB_AI_MODEL="small", CLIMB_AI_MODEL_STRONG="large")
    run = _finished(base, _check(base, "a metal grasper holds the uterus while blood runs down", "LHE"))
    assert run["state"] == "done", run
    assert run["checked"] == run["frames"] <= 2500
    # The sheets go to the strong one, the comparison to the other
    assert {c["model"] for c in asked()[:-1]} == {"large"} and asked()[-1]["model"] == "small"
    for pick in run["picks"]:
        near = [p for p in run["picks"] if p["video_id"] == pick["video_id"]
                and abs(p["keyframe_time_ms"] - pick["keyframe_time_ms"]) <= 20_000]
        assert near == [pick]


@pytest.mark.parametrize("source", ["codex", "claude"])
def test_a_used_up_limit_says_so_and_is_not_tried_again(picks, source):
    base, asked = picks(source, "limit", CLIMB_AI_PARALLEL=1)
    run = _finished(base, _check(base))
    assert run["state"] == "failed" and run["error"].startswith("The AI limit is used up")
    # Only one of them says until when, and how much is gone
    assert ("until" in run["error"]) == (source == "claude") == (run["limit"] is not None)
    assert len(asked()) == 1


@pytest.mark.parametrize("source", ["local", "codex", "claude"])
def test_without_an_answer_it_fails_after_a_second_try_and_can_be_repeated(picks, source):
    base, asked = picks(source, "broken", CLIMB_AI_SHEET=5, CLIMB_AI_SHEETS=5)
    run = _finished(base, _check(base))
    # The screen does not say which AI it was
    assert run["state"] == "failed" and run["error"] == "AI ran out of memory"
    assert len(asked()) == 8
    assert _check(base)["state"] != "failed"


@pytest.mark.parametrize("source", ["codex", "claude"])
def test_a_missing_command_says_so(picks, source):
    base, _ = picks(source, CLIMB_CODEX_COMMAND="no-such-command", CLIMB_CLAUDE_COMMAND="no-such-command")
    run = _finished(base, _check(base))
    assert run["state"] == "failed" and "AI command is not installed" in run["error"]


def _refused(base):
    status, body = post_json(f"{base}/climb/ai-picks", {"text": TEXT})
    assert status == 503, body
    return body["error"]


def test_what_is_wrong_with_the_settings_is_said(picks):
    base, asked = picks("on")
    assert "CLIMB_AI_PICKS=on is no AI source" in _refused(base)
    base, _ = picks(CLIMB_AI_URL=f"http://localhost:{free_port()}/v1")
    assert "AI server does not answer" in _refused(base)
    base, _ = picks(CLIMB_AI_MODEL="another")
    assert "none of the AI server's models" in _refused(base)
    base, _ = picks(CLIMB_AI_OPTIONS="{")
    assert "CLIMB_AI_OPTIONS" in _refused(base)
    base, _ = picks(models=["small", "large"])
    assert "CLIMB_AI_MODEL" in _refused(base)
    assert asked() == []


def test_every_job_can_have_a_source_and_a_model_of_its_own(picks):
    base, asked = picks("codex", CLIMB_AI_MODEL_FAST="claude:quick", CLIMB_AI_MODEL_BEST=f"local:{MODEL}")
    assert _finished(base, _check(base))["state"] == "done"
    assert [(c["source"], c["model"]) for c in asked()] == [("claude", "quick")] * 4 + [("local", MODEL)]


def test_sheets_can_be_smaller(picks):
    base, asked = picks(CLIMB_AI_SHEET=3, CLIMB_AI_SHEETS=2)
    run = _finished(base, _check(base))
    assert run["state"] == "done" and run["checked"] == 500
    # 500 frames are 56 sheets of 9
    assert [c["images"] for c in asked()[:-1]] == [2] * 28


def test_a_new_text_stops_the_check_before_it(picks):
    base, _ = picks(mode="slow")
    old = _check(base)
    new = _check(base, "another text")
    assert _finished(base, old, 5)["state"] == "stopped"
    assert get_json(f"{base}/climb/ai-picks/{new['id']}")[1]["state"] in ("searching", "looking")
    assert post_json(f"{base}/climb/ai-picks/{new['id']}/stop", {})[1]["state"] == "stopped"


def test_a_text_is_needed(picks):
    base, _ = picks()
    assert post_json(f"{base}/climb/ai-picks", {"text": "  "})[0] == 400
    assert get_json(f"{base}/climb/ai-picks/unknown")[0] == 404
