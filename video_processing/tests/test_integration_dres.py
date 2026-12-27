"""
DRES submission and AVS session tests, driven through the real backend against the mock DRES
server (`backend/mock-dres-server.js`, port 8080).

What these can and cannot prove: the mock enforces the rules the real server documents -- a bad
session is a 401, an unknown evaluation a 404, and a submission naming a media item without
`mediaItemCollectionName` is a 400. Everything here is therefore **mock-verified**. Only a live
DRES can finally confirm the collection-name derivation.

Run with:

    node backend/mock-dres-server.js &
    (cd backend && npm start) &
    pytest -m integration tests/test_integration_dres.py
"""

import re
import time

import pytest

from conftest import free_port, get_json, post_json, spawn_backend

pytestmark = pytest.mark.integration

USERNAME = "admin"
PASSWORD = "password"


@pytest.fixture
def connected(backend, dres):
    """
    A backend connected to the mock, with the mock reset first.

    Function-scoped and not shared: `dresState` in the controller is module-level, so a test that
    disconnects would otherwise poison every test after it. Resetting the mock also clears its
    sessions, which is exactly why the connect has to come after the reset.
    """
    post_json(f"{dres}/mock/reset", {})
    status, body = post_json(f"{backend}/climb/dres/connect", {
        "username": USERNAME, "password": PASSWORD, "dres_url": dres, "dres_name": "IVADL26",
    })
    assert status == 200, body
    return body


def submissions(dres):
    _, body = get_json(f"{dres}/mock/submissions")
    return body


def _all_results(backend, query):
    """Every page of an unfiltered search, from the backend's cached result set."""
    results, page = [], 1
    while True:
        _, body = get_json(f"{backend}/climb/search?q={query}&per_page=100&page={page}")
        results += body["results"]
        if not body["has_more"]:
            return results
        page += 1


def submit_kis(backend, video_id="00043", start=1000, end=4000, **extra):
    return post_json(f"{backend}/climb/dres/submit/kis", {
        "video_id": video_id, "start_time_ms": start, "end_time_ms": end, **extra,
    })


# --- connect / status ---------------------------------------------------------------------------

def test_wrong_password_is_passed_through_not_swallowed(backend, dres):
    post_json(f"{dres}/mock/reset", {})
    status, body = post_json(f"{backend}/climb/dres/connect", {
        "username": USERNAME, "password": "wrong", "dres_url": dres,
    })
    assert status == 500
    assert body["dres_error"]["description"] == "Invalid credentials"


def test_connect_picks_the_named_evaluation(connected):
    assert connected["evaluation_id"] == "eval-ivadl26"
    assert connected["selected_name"] == "IVADL26"
    assert connected["defaulted"] is False


def test_connect_falls_back_to_the_first_evaluation_and_says_so(backend, dres):
    post_json(f"{dres}/mock/reset", {})
    status, body = post_json(f"{backend}/climb/dres/connect", {
        "username": USERNAME, "password": PASSWORD, "dres_url": dres,
        "dres_name": "NoSuchEvaluation",
    })
    assert status == 200
    assert body["defaulted"] is True
    assert body["evaluation_id"] == "eval-ivadl26"
    assert "not found" in body["message"]


def test_status_reports_the_connection(backend, dres, connected):
    status, body = get_json(f"{backend}/climb/dres/status")
    assert status == 200
    assert body["connected"] is True
    assert body["evaluation_id"] == "eval-ivadl26"
    assert body["evaluation_name"] == "IVADL26"
    assert body["dres_url"] == dres


# --- the mediaItemCollectionName derivation (WP11) -----------------------------------------------

def test_kis_submission_carries_the_collection_name(backend, dres, connected):
    status, body = submit_kis(backend)
    assert status == 200, body
    assert body["status"] == "success"

    delivered = submissions(dres)[-1]
    assert delivered["accepted"] is True
    assert delivered["answer"]["mediaItemName"] == "00043"
    assert delivered["answer"]["mediaItemCollectionName"] == "IVADL"


def test_a_submission_is_one_answer_in_one_answer_set(backend, dres, connected):
    """DRES grades `answers.first()` only, so AVS sends N POSTs rather than one POST of N."""
    for index in range(3):
        status, _ = submit_kis(backend, video_id=f"0004{index}")
        assert status == 200

    delivered = submissions(dres)
    assert len(delivered) == 3, "three shots must be three POSTs"
    for record in delivered:
        assert record["shape"] == {"answerSets": 1, "answersInFirstSet": 1, "maxAnswersInAnySet": 1}


def test_without_a_collection_on_the_task_dres_rejects_the_submission(dres):
    """
    The negative control: what every CLIMB submission looked like before the derivation existed.
    The mock rejects it with the real server's error, which is the whole point of the mock.

    On its own backend, because the shared one has a warm collection cache from earlier tests and
    the controller deliberately prefers a stale name to no name.
    """
    post_json(f"{dres}/mock/reset", {})
    post_json(f"{dres}/mock/task", {"collectionName": None, "mediaCollectionName": None,
                                    "mediaItemCollectionName": None, "collection": None})

    with spawn_backend(8012) as base:
        assert post_json(f"{base}/climb/dres/connect", {
            "username": USERNAME, "password": PASSWORD, "dres_url": dres, "dres_name": "IVADL26",
        })[0] == 200

        status, body = submit_kis(base)
        assert status == 400
        assert body["dres_status"] == 400
        assert "mediaItemCollectionName" in body["details"]

    delivered = submissions(dres)[-1]
    assert delivered["accepted"] is False
    assert "mediaItemCollectionName" not in delivered["answer"]


def test_the_collection_name_follows_a_task_change_rather_than_sticking(dres):
    """
    A competition switches tasks, and a task can switch collection with it. The cache is 30 s, so
    this test has to outlast it -- caching for the session would eventually submit the old name
    against the new task, which is a wrong answer that looks like a right one.

    On its own backend so the 30 s cache it leaves behind cannot decide what a later test sees.
    """
    post_json(f"{dres}/mock/reset", {})
    with spawn_backend(8013) as base:
        assert post_json(f"{base}/climb/dres/connect", {
            "username": USERNAME, "password": PASSWORD, "dres_url": dres, "dres_name": "IVADL26",
        })[0] == 200

        assert submit_kis(base)[0] == 200
        assert submissions(dres)[-1]["answer"]["mediaItemCollectionName"] == "IVADL"

        post_json(f"{dres}/mock/task", {"collectionName": "V3C1", "mediaCollectionName": "V3C1"})
        time.sleep(31)  # longer than COLLECTION_TTL_MS in dres.controller.js

        assert submit_kis(base)[0] == 200
        assert submissions(dres)[-1]["answer"]["mediaItemCollectionName"] == "V3C1"


# --- verdicts -------------------------------------------------------------------------------

@pytest.mark.parametrize("verdict", ["CORRECT", "WRONG", "UNDECIDABLE", "INDETERMINATE"])
def test_the_verdict_is_passed_back_untouched(backend, dres, connected, verdict):
    post_json(f"{dres}/mock/verdict", {"verdict": verdict, "httpStatus": 200})
    status, body = submit_kis(backend)
    assert status == 200
    assert body["verdict"] == verdict
    assert body["dres_status"] == 200


def test_a_202_is_reported_as_pending(backend, dres, connected):
    post_json(f"{dres}/mock/verdict", {"verdict": "INDETERMINATE", "httpStatus": 202})
    status, body = submit_kis(backend)
    assert status == 200
    assert body["status"] == "pending"
    assert body["status_summary"] == "Accepted - awaiting verdict"


def test_submitting_without_a_connection_is_a_401(backend, dres):
    """Point the controller at a dead server so its connect fails, then submit."""
    post_json(f"{backend}/climb/dres/connect", {
        "username": USERNAME, "password": PASSWORD, "dres_url": "http://localhost:9",
    })
    status, body = submit_kis(backend)
    assert status == 401
    assert "Not connected" in body["error"]


# --- VQA ------------------------------------------------------------------------------------

def test_vqa_text_only_needs_no_collection(backend, dres, connected):
    status, body = post_json(f"{backend}/climb/dres/submit/vqa/text", {"text_answer": "a red bus"})
    assert status == 200, body

    answer = submissions(dres)[-1]["answer"]
    assert answer["text"] == "a red bus"
    assert "mediaItemName" not in answer or answer["mediaItemName"] is None


def test_vqa_with_a_shot_gets_the_collection_name_too(backend, dres, connected):
    status, body = post_json(f"{backend}/climb/dres/submit/vqa", {
        "text_answer": "a red bus", "video_id": "00043",
        "start_time_ms": 1000, "end_time_ms": 4000,
    })
    assert status == 200, body

    answer = submissions(dres)[-1]["answer"]
    assert answer["text"] == "a red bus"
    assert answer["mediaItemCollectionName"] == "IVADL"


@pytest.mark.parametrize("path", ["/climb/dres/submit/vqa", "/climb/dres/submit/vqa/text"])
def test_vqa_refuses_an_empty_answer(backend, connected, path):
    status, body = post_json(f"{backend}{path}", {"text_answer": "   "})
    assert status == 400
    assert "VQA text is required" in body["error"]


# --- AVS sessions -----------------------------------------------------------------------------

CODE_PATTERN = re.compile(r"^[BCDFGHJKLMNPQRSTVWXYZ]{4}$")


@pytest.fixture
def avs_session(backend):
    status, body = post_json(f"{backend}/climb/avs/session", {"name": "pytest"})
    assert status == 201, body
    return body


def test_a_new_session_gets_a_four_letter_code(avs_session):
    assert CODE_PATTERN.match(avs_session["code"]), avs_session["code"]
    assert avs_session["name"] == "pytest"
    assert avs_session["scenes"] == []
    assert avs_session["counts"] == {"instances": 0, "distinctVideos": 0}
    # Two hours, not the five minutes this store used while it lived in the backend. Once the
    # heartbeat can cross a network, a blip must not delete the team's exclusion list mid-task.
    assert 0 < avs_session["expiresInMs"] <= 2 * 60 * 60 * 1000


def test_joining_by_code_is_case_insensitive(backend, avs_session):
    code = avs_session["code"]
    status, body = post_json(f"{backend}/climb/avs/session/{code.lower()}/join", None)
    assert status == 200
    assert body["code"] == code


def test_joining_an_unknown_code_is_a_404(backend):
    status, body = post_json(f"{backend}/climb/avs/session/ZZZZ/join", None)
    assert status == 404
    assert "not found" in body["error"]


def test_a_session_appears_in_the_listing(backend, avs_session):
    status, body = get_json(f"{backend}/climb/avs/sessions")
    assert status == 200
    assert avs_session["code"] in {s["code"] for s in body["sessions"]}


@pytest.mark.parametrize("verdict,holds", [("CORRECT", True), ("INDETERMINATE", True),
                                           ("WRONG", False), ("UNDECIDABLE", False)])
def test_only_a_holding_verdict_covers_the_video(backend, dres, connected, avs_session,
                                                 verdict, holds):
    """
    CORRECT and INDETERMINATE take the video off the table; WRONG and UNDECIDABLE leave it, so its
    other shots can still be tried. Every verdict is recorded either way -- the scene is marked in
    Browse regardless, it just is not hidden.
    """
    post_json(f"{dres}/mock/verdict", {"verdict": verdict, "httpStatus": 200})
    status, _ = submit_kis(backend, video_id="00043", scene_id=4242,
                           start_frame=100, end_frame=400, avs_session=avs_session["code"])
    assert status == 200

    _, session = get_json(f"{backend}/climb/avs/session/{avs_session['code']}")
    recorded = {str(s["scene_id"]): s for s in session["scenes"]}
    assert "4242" in recorded, "the submission was not recorded into the session at all"
    assert recorded["4242"]["status"] == verdict
    assert ("00043" in session["coveredVideos"]) is holds


def test_an_mvk_submission_covers_only_its_clip(backend, dres, connected, avs_session, db):
    """DRES knows an MVK dive as separate clips, so the dive's other clips can still be submitted."""
    with db.cursor() as cur:
        cur.execute("SELECT array_agg(video_id ORDER BY video_id) FROM videos WHERE collection = "
                    "'MVK' GROUP BY recording_id HAVING count(*) > 1 LIMIT 1")
        row = cur.fetchone()
    db.rollback()
    if not row:
        pytest.skip("no MVK recording with more than one clip in the database")
    clips = row[0]

    post_json(f"{dres}/mock/verdict", {"verdict": "CORRECT", "httpStatus": 200})
    status, _ = submit_kis(backend, video_id=clips[0], scene_id=4343,
                           start_frame=1, end_frame=10, avs_session=avs_session["code"])
    assert status == 200

    _, session = get_json(f"{backend}/climb/avs/session/{avs_session['code']}")
    assert session["coveredVideos"] == [clips[0]]
    assert session["mine"]["videos"] == [clips[0]]


def test_a_submission_without_a_session_code_records_nothing(backend, dres, connected,
                                                             avs_session):
    post_json(f"{dres}/mock/verdict", {"verdict": "CORRECT", "httpStatus": 200})
    assert submit_kis(backend, scene_id=777, start_frame=1, end_frame=2)[0] == 200

    _, session = get_json(f"{backend}/climb/avs/session/{avs_session['code']}")
    assert session["scenes"] == []


def test_a_held_scene_disappears_from_search_for_the_whole_session(backend, dres, connected,
                                                                   corpus, avs_session):
    """The cross-user rule: filtering is server-side, so every client polling sees it vanish."""
    query = "a+man+talking"
    _, before = get_json(f"{backend}/climb/search?q={query}&per_page=5")
    if not before["results"]:
        pytest.skip("no results to hide")
    victim = before["results"][0]

    post_json(f"{dres}/mock/verdict", {"verdict": "CORRECT", "httpStatus": 200})
    status, _ = submit_kis(backend, video_id=victim["video_id"], scene_id=victim["scene_id"],
                           start_frame=victim["start_frame"], end_frame=victim["end_frame"],
                           avs_session=avs_session["code"])
    assert status == 200

    _, after = get_json(
        f"{backend}/climb/search?q={query}&per_page=5&avs_session={avs_session['code']}")
    assert victim["scene_id"] not in {r["scene_id"] for r in after["results"]}
    # Results are keyframes, so the scene takes every one of its keyframes with it, not one row.
    victim_rows = sum(1 for r in _all_results(backend, query) if r["scene_id"] == victim["scene_id"])
    assert after["total"] == before["total"] - victim_rows

    # ...and only inside that session. Another client with no session still sees it.
    _, unfiltered = get_json(f"{backend}/climb/search?q={query}&per_page=5")
    assert victim["scene_id"] in {r["scene_id"] for r in unfiltered["results"]}


def test_a_wrong_verdict_leaves_the_scene_searchable(backend, dres, connected, corpus,
                                                     avs_session):
    query = "a+man+talking"
    _, before = get_json(f"{backend}/climb/search?q={query}&per_page=5")
    if not before["results"]:
        pytest.skip("no results to hide")
    victim = before["results"][0]

    post_json(f"{dres}/mock/verdict", {"verdict": "WRONG", "httpStatus": 200})
    assert submit_kis(backend, video_id=victim["video_id"], scene_id=victim["scene_id"],
                      start_frame=victim["start_frame"], end_frame=victim["end_frame"],
                      avs_session=avs_session["code"])[0] == 200

    _, after = get_json(
        f"{backend}/climb/search?q={query}&per_page=5&avs_session={avs_session['code']}")
    assert victim["scene_id"] in {r["scene_id"] for r in after["results"]}


def test_activity_pushes_the_expiry_out(backend, avs_session):
    """The idle timer is per-session, not per-user: one teammate polling keeps it alive for all."""
    time.sleep(1.2)
    _, first = get_json(f"{backend}/climb/avs/session/{avs_session['code']}")
    _, second = get_json(f"{backend}/climb/avs/session/{avs_session['code']}")
    assert second["expiresInMs"] >= first["expiresInMs"]
    assert second["expiresInMs"] > 2 * 60 * 60 * 1000 - 2000


def test_the_sweeper_really_deletes_an_idle_session():
    """
    Spawns its own backend with a two-second idle window, because asserting the real two-hour one
    would mean a two-hour test. `AVS_IDLE_TIMEOUT_MS` exists for exactly this.
    """
    with spawn_backend(free_port(), AVS_IDLE_TIMEOUT_MS=2000,
                       AVS_SWEEP_INTERVAL_MS=300) as base:
        status, session = post_json(f"{base}/climb/avs/session", {"name": "sweeper"}, timeout=5)
        assert status == 201
        assert session["expiresInMs"] <= 2000

        time.sleep(3.5)
        status, body = get_json(f"{base}/climb/avs/session/{session['code']}", timeout=5)
        assert status == 404, f"session survived the idle window: {body}"


# --- the running task ---------------------------------------------------------------------------

HINTS = [
    {"contentType": "TEXT", "content": "A house.", "offset": 0},
    {"contentType": "TEXT", "content": "A house. It is red.", "offset": 60},
    {"contentType": "VIDEO", "content": "AAAA", "offset": 0},
]


def running_task(backend, dres, **task):
    post_json(f"{dres}/mock/task", {"status": "RUNNING", "elapsed": 0, "hints": HINTS, **task})
    status, body = get_json(f"{backend}/climb/dres/task")
    assert status == 200, body
    return body["task"]


KIST = {"name": "vbs27-v3c-kist01", "taskType": "VBS27_KIST_TYPE"}


def test_every_text_dres_sent_is_shown(connected, backend, dres):
    assert running_task(backend, dres, **KIST, id="all-texts")["text"] == "A house. It is red."


def test_task_text_can_be_held_back_until_dres_shows_it(connected, dres):
    with spawn_backend(free_port(), CLIMB_HOLD_BACK_TASK_TEXT="1") as own:
        post_json(f"{own}/climb/dres/connect", {
            "username": USERNAME, "password": PASSWORD, "dres_url": dres, "dres_name": "IVADL26",
        })
        task = {**KIST, "id": "held-back"}
        assert running_task(own, dres, **task, elapsed=59)["text"] == "A house."
        assert running_task(own, dres, **task, elapsed=60)["text"] == "A house. It is red."


def test_a_running_task_survives_a_locked_hint(connected, backend, dres):
    """
    DRES denies a participant the hint of a task until it has ended. The task bar must still show
    the kind, dataset and time left (those come from info and state), only the text goes missing.
    """
    task = running_task(backend, dres, **KIST, id="locked-hint", hintLocked=True)
    assert task["dataset"] == "V3C"
    assert task["kind"] == "kist"
    assert task["time_left"] > 0
    assert task["text"] == ""


@pytest.mark.parametrize("name, group, task_type, dataset, kind", [
    ("__vbs27-lhe-kist-TEST01", "VBS27_\u200b\u200bKIST_\u200bGRP", "VBS27_KIST_TYPE", "LHE", "kist"),
    ("vbs27-avs01", "VBS27_\u200bMVK_GRP", "VBS27_AVS_TYPE", "MVK", "avs"),
    ("test", "VBS27_KISV_V3C_GRP", "VBS27_KISV_TYPE", "V3C", "kisv"),
    ("vbs27-qa01", "VBS27_QA_GRP", "VBS27_QA_TYPE", None, "qa"),
])
def test_dataset_and_type_come_from_the_names(connected, backend, dres, name, group, task_type,
                                              dataset, kind):
    task = running_task(backend, dres, id=f"names-{name}", name=name, taskGroup=group, taskType=task_type)
    assert (task["dataset"], task["kind"]) == (dataset, kind)


def test_no_task_between_tasks(connected, backend, dres):
    assert running_task(backend, dres, status="ENDED") is None


# --- verdicts that come after the submission ----------------------------------------------------

@pytest.fixture
def judged(dres):
    """A connected backend that asks for later verdicts often, on a DRES whose answers have to wait."""
    post_json(f"{dres}/mock/reset", {})
    post_json(f"{dres}/mock/verdict", {"verdict": "INDETERMINATE", "httpStatus": 202})
    with spawn_backend(free_port(), AVS_SESSION_SERVICE_URL="", DRES_VERDICT_POLL_MS=150) as backend:
        status, body = post_json(f"{backend}/climb/dres/connect", {
            "username": USERNAME, "password": PASSWORD, "dres_url": dres, "dres_name": "IVADL26"})
        assert status == 200, body
        yield backend
    post_json(f"{dres}/mock/reset", {})


def later(backend):
    return get_json(f"{backend}/climb/dres/verdicts")[1]


def wait_until(condition, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.05)
    return False


def submit_as_rival(dres, video_id):
    """Another team's submission, straight to DRES."""
    _, login = post_json(f"{dres}/api/v2/login", {"username": "rival", "password": "password"})
    status, _ = post_json(f"{dres}/api/v2/submit/eval-ivadl26?session={login['sessionId']}", {
        "answerSets": [{"answers": [{"mediaItemName": video_id, "mediaItemCollectionName": "IVADL",
                                     "start": 1000, "end": 4000}]}]})
    assert status in (200, 202)


@pytest.mark.parametrize("verdict, covered", [("CORRECT", ["00043"]), ("WRONG", []), ("UNDECIDABLE", [])])
def test_a_judges_verdict_reaches_the_submission_and_the_session(judged, dres, verdict, covered):
    _, session = post_json(f"{judged}/climb/avs/session", {"name": "pytest"})
    _, sent = submit_kis(judged, avs_session=session["code"], scene_id=77)
    assert sent["verdict"] == "INDETERMINATE"
    assert later(judged) == {"waiting": [sent["verdict_id"]], "verdicts": {}}

    def scenes():
        return get_json(f"{judged}/climb/avs/session/{session['code']}")[1]
    assert scenes()["coveredVideos"] == ["00043"]

    post_json(f"{dres}/mock/judge", {"video_id": "00043", "verdict": verdict})
    assert wait_until(lambda: later(judged)["verdicts"] == {sent["verdict_id"]: verdict})
    assert later(judged)["waiting"] == []
    assert scenes()["coveredVideos"] == covered
    assert [s["status"] for s in scenes()["scenes"]] == [verdict]


def test_another_teams_verdict_is_not_taken_for_ours(judged, dres):
    """DRES lists every team's submissions. Theirs must neither count here nor come out anywhere."""
    submit_as_rival(dres, "00043")
    _, sent = submit_kis(judged)
    submit_as_rival(dres, "00043")
    post_json(f"{dres}/mock/judge", {"video_id": "00043", "verdict": "CORRECT", "username": "rival"})
    time.sleep(1)
    assert later(judged) == {"waiting": [sent["verdict_id"]], "verdicts": {}}

    post_json(f"{dres}/mock/judge", {"video_id": "00043", "verdict": "WRONG", "username": USERNAME})
    assert wait_until(lambda: later(judged)["verdicts"] == {sent["verdict_id"]: "WRONG"})


def test_two_submissions_get_their_own_verdicts(judged, dres):
    _, one = submit_kis(judged, "00043")
    _, two = submit_kis(judged, "00044")
    post_json(f"{dres}/mock/judge", {"video_id": "00044", "verdict": "CORRECT"})
    assert wait_until(lambda: later(judged)["verdicts"] == {two["verdict_id"]: "CORRECT"})
    assert later(judged)["waiting"] == [one["verdict_id"]]
    post_json(f"{dres}/mock/judge", {"video_id": "00043", "verdict": "WRONG"})
    assert wait_until(lambda: later(judged)["verdicts"] == {
        one["verdict_id"]: "WRONG", two["verdict_id"]: "CORRECT"})


def test_a_text_answer_is_judged_later_too(judged, dres):
    _, sent = post_json(f"{judged}/climb/dres/submit/vqa/text", {"text_answer": "seven"})
    post_json(f"{dres}/mock/judge", {"verdict": "CORRECT"})
    assert wait_until(lambda: later(judged)["verdicts"] == {sent["verdict_id"]: "CORRECT"})


def test_an_immediate_verdict_waits_for_nothing(judged, dres):
    post_json(f"{dres}/mock/verdict", {"verdict": "WRONG", "httpStatus": 200})
    _, sent = submit_kis(judged)
    assert sent["verdict_id"] is None
    assert later(judged) == {"waiting": [], "verdicts": {}}


def test_a_dres_that_shows_no_submissions_is_asked_once(judged, dres):
    post_json(f"{dres}/mock/viewing", {"allowed": False})
    status, sent = submit_kis(judged)
    assert status == 200 and sent["verdict_id"]
    assert wait_until(lambda: later(judged)["waiting"] == [])
    assert submit_kis(judged)[1]["verdict_id"] is None


def test_the_next_task_ends_the_waiting(judged, dres):
    submit_kis(judged)
    time.sleep(0.5)
    assert later(judged)["waiting"]
    post_json(f"{dres}/mock/task", {"id": "task-002"})
    assert wait_until(lambda: later(judged) == {"waiting": [], "verdicts": {}})
