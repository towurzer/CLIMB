"""
Teams on the shared session service: joining or creating one, the team's AVS session that every
member follows, hints between members, and the same degradation contract as plain sessions (an
unreachable service keeps the last state, a team that is gone is reported as gone).

Spawns its own service and backends, like test_integration_avs_service.py. The submission tests
additionally need the mock DRES server, the search one also the worker and the database.
"""

import signal
import time

import pytest

from conftest import free_port, get_json, post_json, spawn_avs_service, spawn_backend

pytestmark = pytest.mark.integration

TOKEN = "pytest-shared-secret"


def auth(token=TOKEN):
    return {"Authorization": f"Bearer {token}"}


def _backend(service_url, user):
    return spawn_backend(free_port(), AVS_SESSION_SERVICE_URL=service_url, AVS_SESSION_TOKEN=TOKEN,
                         AVS_MIRROR_TTL_MS=0, CLIMB_USER=f"env-{user}")


@pytest.fixture
def service():
    with spawn_avs_service(free_port(), TOKEN) as (base, handle):
        yield base, handle


@pytest.fixture
def two(service):
    """Two teammates' backends on one service: (anna, ben, service_url, handle)."""
    service_url, handle = service
    with _backend(service_url, "anna") as anna, _backend(service_url, "ben") as ben:
        yield anna, ben, service_url, handle


def connect(backend, user, team="IVADL", password="pw"):
    return post_json(f"{backend}/climb/team/connect", {"team": team, "password": password, "user": user})


def team_of(backend):
    status, body = get_json(f"{backend}/climb/team")
    assert status == 200, body
    return body


def test_an_unknown_team_is_created_and_a_known_one_joined(two):
    anna, ben, _, _ = two
    status, created = connect(anna, "Anna")
    assert status == 201, created
    assert (created["name"], created["user"], created["connected"]) == ("IVADL", "Anna", True)

    # Same team whatever the spelling; the first spelling is the name
    status, joined = connect(ben, "Ben", team="ivadl")
    assert status == 200, joined
    assert joined["name"] == "IVADL"

    _, listing = get_json(f"{ben}/climb/team/list")
    assert [t["name"] for t in listing["teams"]] == ["IVADL"]
    assert listing["teams"][0]["expiresInMs"] > 24 * 3600 * 1000


def test_a_wrong_password_or_a_missing_username_is_refused(two):
    anna, ben, _, _ = two
    connect(anna, "Anna")
    status, body = connect(ben, "Ben", password="nope")
    assert status == 401 and "password" in body["error"].lower()
    status, body = connect(ben, "  ")
    assert status == 400
    assert team_of(ben)["connected"] is False


def test_members_share_the_session_and_follow_a_new_one(two):
    anna, ben, _, _ = two
    code = connect(anna, "Anna")[1]["session"]["code"]
    assert connect(ben, "Ben")[1]["session"]["code"] == code

    status, body = post_json(f"{ben}/climb/team/session", {})
    assert status == 200
    fresh = body["session"]["code"]
    assert fresh != code
    assert team_of(anna)["session"]["code"] == fresh


def test_a_teammates_submission_reaches_the_mirror_search_filters_against(two):
    anna, ben, service_url, _ = two
    code = connect(anna, "Anna")[1]["session"]["code"]
    connect(ben, "Ben")

    # Ben's backend records a delivered submission into the team's session
    post_json(f"{service_url}/avs/session/{code}/scene",
              {"scene_id": 77, "video_id": "00007", "status": "CORRECT", "user": "Ben"}, headers=auth())

    session = team_of(anna)["session"]
    assert [(s["scene_id"], s["user"]) for s in session["scenes"]] == [(77, "Ben")]
    assert session["coveredVideos"] == ["00007"]
    # The search filter reads the mirror by code; the team poll is what keeps it current
    status, mirrored = get_json(f"{anna}/climb/avs/session/{code}")
    assert status == 200 and [s["scene_id"] for s in mirrored["scenes"]] == [77]


def test_a_hint_reaches_the_team_with_its_sender(two):
    anna, ben, _, _ = two
    connect(anna, "Anna")
    connect(ben, "Ben")

    status, _ = post_json(f"{anna}/climb/team/hint", {
        "video_id": "Ambon_Apr2012_0003", "recording_id": "Ambon_Apr2012", "keyframe_id": 12,
        "scene_id": 3, "keyframe_time_ms": 4000, "note": "the turtle"})
    assert status == 200
    post_json(f"{anna}/climb/team/hint", {"video_id": "00191"})

    newest, older = team_of(ben)["hints"]
    assert (newest["user"], newest["video_id"], newest["keyframe_id"], newest["note"]) == \
           ("Anna", "00191", None, None)
    assert newest["recording_id"] == "00191"
    assert (older["recording_id"], older["keyframe_id"], older["keyframe_time_ms"], older["note"]) == \
           ("Ambon_Apr2012", 12, 4000, "the turtle")


def test_a_hint_needs_a_video(two):
    anna, _, _, _ = two
    connect(anna, "Anna")
    assert post_json(f"{anna}/climb/team/hint", {"note": "somewhere"})[0] == 400


def test_the_team_routes_need_the_service_token(service):
    service_url, _ = service
    assert get_json(f"{service_url}/teams")[0] == 401
    assert post_json(f"{service_url}/teams/connect", {"name": "x", "password": "y"})[0] == 401


def test_an_unreachable_service_keeps_the_team(two):
    anna, ben, _, handle = two
    code = connect(anna, "Anna")[1]["session"]["code"]
    post_json(f"{anna}/climb/team/hint", {"video_id": "00191"})
    handle.stop()

    team = team_of(anna)
    assert (team["connected"], team["session"]["code"], len(team["hints"]), team["collab"]) == \
           (True, code, 1, "offline")
    # Joining or listing cannot work without the service, and says so
    assert connect(ben, "Ben")[0] == 503
    assert get_json(f"{ben}/climb/team/list")[0] == 503


def test_a_restarted_service_reports_the_team_as_gone(two):
    anna, _, _, handle = two
    connect(anna, "Anna")
    handle.stop()
    handle.start()

    assert team_of(anna) == {"connected": False, "lost": True}
    assert team_of(anna)["connected"] is False


def test_an_idle_team_is_swept():
    with spawn_avs_service(free_port(), TOKEN,
                           AVS_TEAM_IDLE_TIMEOUT_MS=300, AVS_SWEEP_INTERVAL_MS=100) as (service_url, _):
        status, _ = post_json(f"{service_url}/teams/connect", {"name": "doomed", "password": "pw"},
                              headers=auth())
        assert status == 201
        # Watched through the listing, which does not count as activity
        deadline = time.time() + 5
        while time.time() < deadline:
            _, listing = get_json(f"{service_url}/teams", headers=auth())
            if not listing["teams"]:
                return
            time.sleep(0.1)
        pytest.fail("an idle team was never swept")


# --- who submitted what: DRES scores every user on their own -------------------------------------

def record(service_url, code, user, scene_id=77, video_id="00007", status="CORRECT"):
    """Write straight to the service, standing in for a teammate's delivered submission."""
    status_code, body = post_json(f"{service_url}/avs/session/{code}/scene", {
        "scene_id": scene_id, "video_id": video_id, "status": status, "user": user}, headers=auth())
    assert status_code == 200, body
    return body


def both_connected(anna, ben):
    code = connect(anna, "Anna")[1]["session"]["code"]
    connect(ben, "Ben")
    return code


def test_a_hit_is_mine_for_one_and_the_teams_for_the_other(two):
    anna, ben, service_url, _ = two
    code = both_connected(anna, ben)
    record(service_url, code, "Ben")

    assert team_of(ben)["session"]["mine"] == {"scenes": [77], "videos": ["00007"]}
    assert team_of(ben)["session"]["teamHits"] == {}
    assert team_of(anna)["session"]["mine"] == {"scenes": [], "videos": []}
    assert team_of(anna)["session"]["teamHits"] == {"00007": [{"user": "Ben", "status": "CORRECT"}]}

    # Once Anna has submitted the video as well, it is done for her
    record(service_url, code, "Anna", scene_id=78)
    assert team_of(anna)["session"]["teamHits"] == {}
    assert team_of(anna)["session"]["mine"]["videos"] == ["00007"]


@pytest.mark.parametrize("status,counts", [("CORRECT", True), ("INDETERMINATE", True),
                                           ("WRONG", False), ("UNDECIDABLE", False)])
def test_everything_dres_did_not_reject_counts(two, status, counts):
    anna, ben, service_url, _ = two
    code = both_connected(anna, ben)
    record(service_url, code, "Ben", status=status)

    assert ("00007" in team_of(anna)["session"]["teamHits"]) is counts
    assert ("00007" in team_of(ben)["session"]["mine"]["videos"]) is counts


def test_a_teammates_wrong_verdict_does_not_touch_mine(two):
    """Both submit the same scene, with different times: one verdict per user, not the last one."""
    anna, ben, service_url, _ = two
    code = both_connected(anna, ben)
    record(service_url, code, "Anna", status="CORRECT")
    body = record(service_url, code, "Ben", status="WRONG")

    assert body["scenes"][0]["status"] == "CORRECT"
    assert team_of(anna)["session"]["mine"]["videos"] == ["00007"]
    assert team_of(ben)["session"]["mine"]["videos"] == []
    assert team_of(ben)["session"]["teamHits"] == {"00007": [{"user": "Anna", "status": "CORRECT"}]}


def test_a_later_undecidable_does_not_undo_my_correct_hit(two):
    """What DRES answers to a second submission on a video the user already has."""
    anna, ben, service_url, _ = two
    code = both_connected(anna, ben)
    record(service_url, code, "Anna", status="CORRECT")
    record(service_url, code, "Anna", status="UNDECIDABLE")
    assert team_of(anna)["session"]["mine"]["videos"] == ["00007"]


def submit(backend, dres, code, verdict="CORRECT", video_id="00043", scene_id=4242, keyframe_id=9, **extra):
    post_json(f"{dres}/mock/verdict", {"verdict": verdict, "httpStatus": 200})
    status, body = post_json(f"{backend}/climb/dres/submit/kis", {
        "video_id": video_id, "start_time_ms": 1000, "end_time_ms": 4000, "scene_id": scene_id,
        "keyframe_id": keyframe_id, "start_frame": 25, "end_frame": 100, "avs_session": code, **extra})
    assert status == 200, body


@pytest.fixture
def submitting(two, dres):
    """Anna and Ben in one team, both logged in to the mock DRES: (anna, ben, dres, code)."""
    anna, ben, _, _ = two
    code = both_connected(anna, ben)
    post_json(f"{dres}/mock/reset", {})
    for backend in (anna, ben):
        status, body = post_json(f"{backend}/climb/dres/connect", {
            "username": "admin", "password": "password", "dres_url": dres})
        assert status == 200, body
    return anna, ben, dres, code


def hints_of(backend, count, timeout=5.0):
    """The team's hints, once there are `count`: telling the team is not awaited by the submission."""
    deadline = time.time() + timeout
    while True:
        hints = team_of(backend)["hints"]
        if len(hints) >= count or time.time() > deadline:
            assert len(hints) == count, hints
            return hints
        time.sleep(0.05)


@pytest.mark.parametrize("verdict", ["CORRECT", "INDETERMINATE"])
def test_a_submission_reaches_the_team_like_a_hint(submitting, verdict):
    anna, ben, dres, code = submitting
    submit(anna, dres, code, verdict)

    hint = hints_of(ben, 1)[0]
    assert (hint["user"], hint["video_id"], hint["scene_id"], hint["keyframe_id"], hint["result"],
            hint["session"]) == ("Anna", "00043", 4242, 9, verdict, code)


def test_a_rejected_submission_is_not_sent_to_the_team(submitting):
    anna, ben, dres, code = submitting
    submit(anna, dres, code, "WRONG", video_id="00001", scene_id=1)
    submit(anna, dres, code, "UNDECIDABLE", video_id="00002", scene_id=2)
    submit(anna, dres, code, "CORRECT", video_id="00003", scene_id=3)
    assert [h["video_id"] for h in hints_of(ben, 1)] == ["00003"]


def test_following_a_teammate_does_not_tell_the_team_again(submitting):
    anna, ben, dres, code = submitting
    submit(anna, dres, code)
    hints_of(ben, 1)
    submit(ben, dres, code, scene_id=4243)
    submit(ben, dres, code, video_id="00044", scene_id=5)
    assert [(h["user"], h["video_id"]) for h in hints_of(anna, 2)] == [("Ben", "00044"), ("Anna", "00043")]


def wait_for(condition, timeout=10.0):
    deadline = time.time() + timeout
    while not condition():
        assert time.time() < deadline, "did not happen in time"
        time.sleep(0.05)


def my_videos(backend):
    return sorted(team_of(backend)["session"]["mine"]["videos"])


def test_a_submission_counts_here_while_the_service_is_down(submitting, two):
    anna, ben, dres, code = submitting
    submit(ben, dres, code, video_id="00007", scene_id=77)
    hints_of(anna, 1)
    two[3].stop()

    submit(anna, dres, code)
    submit(anna, dres, code, video_id="00044", scene_id=5)
    # Every poll from now on, not just the first one
    for _ in range(3):
        team = team_of(anna)
        assert team["collab"] == "offline"
        assert sorted(team["session"]["mine"]["videos"]) == ["00043", "00044"]
        assert team["session"]["teamHits"] == {"00007": [{"user": "Ben", "status": "CORRECT"}]}
        assert team["session"]["counts"] == {"instances": 3, "distinctVideos": 3}
    # The same without a team login, where the browser asks for the session itself
    _, session = get_json(f"{anna}/climb/avs/session/{code}")
    assert sorted(session["mine"]["videos"]) == ["00043", "00044"]


def test_the_team_gets_it_once_the_service_answers_again(submitting, two):
    anna, ben, dres, code = submitting
    service = two[3].process
    service.send_signal(signal.SIGSTOP)  # gone without losing its memory, as when the network drops
    try:
        submit(anna, dres, code)
        submit(anna, dres, code, video_id="00044", scene_id=5)
        assert my_videos(anna) == ["00043", "00044"]
    finally:
        service.send_signal(signal.SIGCONT)

    wait_for(lambda: team_of(anna) and sorted(team_of(ben)["session"]["teamHits"]) == ["00043", "00044"])
    assert my_videos(anna) == ["00043", "00044"]
    assert team_of(ben)["session"]["counts"] == {"instances": 2, "distinctVideos": 2}


def test_a_hint_sent_by_hand_has_no_result(two):
    anna, _, _, _ = two
    connect(anna, "Anna")
    post_json(f"{anna}/climb/team/hint", {"video_id": "00191", "result": "CORRECT"})
    hint = team_of(anna)["hints"][0]
    assert (hint["result"], hint["session"]) == (None, None)


def test_search_hides_my_video_and_keeps_the_teammates(submitting, worker, corpus):
    anna, ben, dres, code = submitting
    # A query of its own: cached results carry this backend's port in their image URLs, and other
    # tests fetch those images after this backend is gone.
    search = "climb/search?q=two+people+in+a+rowing+boat&per_page=100"
    _, before = get_json(f"{anna}/{search}")
    victim = before["results"][0]
    submit(ben, dres, code, video_id=victim["video_id"], scene_id=victim["scene_id"])
    hints_of(anna, 1)

    def found(backend, mode):
        _, body = get_json(f"{backend}/{search}&avs_session={code}{mode}")
        return body

    highlight = "&avs_mode=highlight"
    assert found(anna, highlight)["total"] == before["total"]
    assert victim["video_id"] not in {r["video_id"] for r in found(ben, highlight)["results"]}
    # "hide", also the default, drops the scene for both
    for mode in ("&avs_mode=hide", ""):
        for backend in (anna, ben):
            assert victim["scene_id"] not in {r["scene_id"] for r in found(backend, mode)["results"]}
