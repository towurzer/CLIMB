"""
The interaction log (backend/interactionLog.js): what is written, and what the mock DRES receives.

The mock refuses a log entry that is not exactly in the format of DRES's API description, so an entry
it took is one DRES would take.
"""

import json
import re
import time
from urllib.parse import urlencode

import pytest

from conftest import REPO_ROOT, free_port, get_json, post_json, spawn_backend

pytestmark = pytest.mark.integration


class Log:
    def __init__(self, base, directory, dres):
        self.base, self.directory, self.dres = base, directory, dres

    def login(self):
        status, body = post_json(f"{self.base}/climb/dres/connect", {
            "username": "admin", "password": "password", "dres_url": self.dres, "dres_name": "IVADL26"})
        assert status == 200, body

    def search(self, q, **params):
        status, body = get_json(f"{self.base}/climb/search?{urlencode({'q': q, **params})}")
        assert status == 200, body
        return body

    def report(self, *events):
        return post_json(f"{self.base}/climb/log", {"events": list(events)})

    def written(self):
        return [json.loads(line) for file in sorted(self.directory.glob("*.jsonl"))
                for line in file.read_text().splitlines()]

    def received(self):
        return get_json(f"{self.dres}/mock/logs")[1]

    def await_entries(self, read, kind, count=1, seconds=5):
        """The entries of `kind`, once there are `count`: they are written after the answer."""
        end = time.time() + seconds
        while time.time() < end:
            found = [entry for entry in read() if entry["kind"] == kind]
            if len(found) >= count:
                return found
            time.sleep(0.05)
        raise AssertionError(f"{len(found)} of {count} {kind} entries")


@pytest.fixture(scope="module")
def backends(tmp_path_factory, dres):
    """{mode: a backend in that mode}, one process each for all tests of this file."""
    running = {}
    contexts = []
    for mode in ("dres", "file", "off"):
        directory = tmp_path_factory.mktemp(mode) / "logs"
        context = spawn_backend(free_port(), CLIMB_INTERACTION_LOG=mode,
                                CLIMB_INTERACTION_LOG_DIR=directory)
        running[mode] = Log(context.__enter__(), directory, dres)
        contexts.append(context)
    yield running
    for context in contexts:
        context.__exit__(None, None, None)


@pytest.fixture
def sent(backends, dres):
    """A backend that sends, logged in to the freshly reset mock and with nothing logged yet."""
    post_json(f"{dres}/mock/reset", {})
    log = backends["dres"]
    log.login()
    log.await_entries(log.written, "login")
    for file in log.directory.glob("*.jsonl"):
        file.write_text("")
    return log


def events_of(entry):
    return [(e["category"], e["type"], e["value"]) for e in entry["body"]["events"]]


def test_a_search_is_logged_as_a_query_and_with_its_whole_result_list(sent, worker, corpus):
    body = sent.search("a man", per_page=10)
    result = sent.await_entries(sent.received, "result")[0]
    query = sent.await_entries(sent.received, "query")[0]

    assert result["problem"] is None and query["problem"] is None
    assert result["body"]["events"] == query["body"]["events"]
    assert ("TEXT", "jointEmbedding", "a man") in events_of(result)
    assert result["body"]["sortType"] == "fusion"
    assert result["body"]["resultSetAvailability"] == "all"

    ranked = result["body"]["results"]
    assert len(ranked) == body["total"]
    assert [entry["rank"] for entry in ranked] == list(range(1, len(ranked) + 1))
    for entry, shown in zip(ranked, body["results"]):
        assert entry["answer"]["mediaItemName"] == shown["video_id"]
        assert entry["answer"]["start"] == entry["answer"]["end"] == round(shown["keyframe_time_ms"])


def test_the_next_page_is_not_a_new_result_list(sent, worker, corpus):
    sent.search("a man", per_page=10)
    sent.search("a man", per_page=10, page=2, offset=10)
    sent.search("a woman", per_page=10)
    values = [entry["query"]["q"] for entry in sent.await_entries(sent.written, "result", 2)]
    assert values == ["a man", "a woman"]


def test_one_event_per_type_of_the_format(sent, worker, corpus):
    sent.search('text:"exit" textfilter:police a man -video:00191', sources="visual,ocr",
                collection="V3C", exclude="00193")
    assert events_of(sent.await_entries(sent.received, "result")[0]) == [
        ("TEXT", "jointEmbedding", "a man"),
        ("TEXT", "OCR", "exit; a man"),
        ("FILTER", "OCR", "police"),
        ("FILTER", "excludeVideo", "00191,00193"),
        ("FILTER", "dataset", "V3C"),
    ]


def test_a_sequence_is_one_value_and_its_results_span_the_stages(sent, worker, corpus):
    body = sent.search("a man >> a woman", sources="visual")
    entry = sent.await_entries(sent.received, "result")[0]
    assert events_of(entry) == [("TEXT", "jointEmbedding", "a man >> a woman")]
    assert entry["body"]["sortType"] == "jointEmbedding"
    assert body["total"] == len(entry["body"]["results"]) > 0
    assert all(r["answer"]["end"] > r["answer"]["start"] for r in entry["body"]["results"])


def test_find_similar_names_its_picture(sent, worker, corpus):
    source = sent.search("a man")["results"][0]
    status, _ = get_json(f"{sent.base}/climb/search/similar/{source['keyframe_id']}")
    assert status == 200
    entry = sent.await_entries(sent.received, "result", 2)[1]
    assert events_of(entry) == [
        ("IMAGE", "globalFeatures", f"VId{source['video_id']},FN{source['frame_number']}")]
    assert entry["body"]["sortType"] == "globalFeatures"


def test_a_submission_is_logged_and_its_verdict_stays_here(sent):
    post_json(f"{sent.base}/climb/dres/submit/kis",
              {"video_id": "00043", "start_time_ms": 1000, "end_time_ms": 1000})
    assert events_of(sent.await_entries(sent.received, "query")[0]) == [
        ("OTHER", "submission", "VId00043,1000ms")]
    event = sent.await_entries(sent.written, "query")[0]["events"][0]
    assert (event["verdict"], event["class"]) == ("CORRECT", "Other")
    assert "CORRECT" not in json.dumps(sent.received())


def test_what_the_frontend_reports(sent):
    status, _ = sent.report(
        {"action": "results", "at": 1000, "value": "scrollDown 25-48", "seen": ["00043,120"]},
        {"action": "loadMore", "at": 2000, "value": "page 2"},
        {"action": "play", "at": 3000, "video_id": "00043", "frame": 120},
        {"action": "new to the backend", "value": "kept"},
    )
    assert status == 204
    entry = sent.await_entries(sent.received, "query")[0]
    assert entry["problem"] is None
    assert events_of(entry) == [
        ("BROWSING", "rankedList", "scrollDown 25-48"),
        ("BROWSING", "rankedList", "loadMore page 2"),
        ("BROWSING", "videoPlayer", "play VId00043,FN120"),
        ("OTHER", "new to the backend", "kept"),
    ]
    assert [e["timestamp"] for e in entry["body"]["events"]][:3] == [1000, 2000, 3000]
    first = sent.await_entries(sent.written, "query")[0]["events"][0]
    assert (first["class"], first["seen"]) == ("Browsing", ["00043,120"])


@pytest.mark.parametrize("body", [{}, {"events": "x"}, {"events": [{}]}, {"events": [None]}])
def test_a_report_that_is_none_is_refused(sent, body):
    assert post_json(f"{sent.base}/climb/log", body)[0] == 400


def test_a_dres_that_does_not_take_it_costs_nothing(sent, dres):
    post_json(f"{dres}/mock/logging", {"httpStatus": 500})
    sent.report({"action": "back"})
    sent.await_entries(sent.received, "query", 1)
    post_json(f"{dres}/mock/logging", {"httpStatus": 200})
    sent.report({"action": "back"})
    assert [e["status"] for e in sent.await_entries(sent.received, "query", 2)] == [500, 200]
    assert len(sent.await_entries(sent.written, "query", 2)) == 2


def test_a_dres_that_forbids_it_is_asked_once(sent, dres):
    post_json(f"{dres}/mock/logging", {"httpStatus": 403})
    for _ in range(3):
        sent.report({"action": "back"})
        time.sleep(0.2)
    assert len(sent.await_entries(sent.written, "query", 3)) == 3
    assert len(sent.received()) == 1

    # The next login asks again
    post_json(f"{dres}/mock/logging", {"httpStatus": 200})
    sent.login()
    sent.report({"action": "back"})
    assert sent.await_entries(sent.received, "query", 2)[1]["status"] == 200


def test_without_the_switch_it_is_written_and_not_sent(backends, dres):
    post_json(f"{dres}/mock/reset", {})
    log = backends["file"]
    log.login()
    log.report({"action": "back"})
    assert log.await_entries(log.written, "query")[0]["evaluation"] == "eval-ivadl26"
    login = log.await_entries(log.written, "login")[0]
    assert abs(login["dres_clock_offset_ms"]) < 1000
    time.sleep(0.3)
    assert log.received() == []
    # Neither the login's session nor its password
    text = json.dumps(log.written())
    assert "sess-" not in text and "password" not in text


def test_switched_off_it_leaves_nothing(backends, dres):
    log = backends["off"]
    log.login()
    assert log.report({"action": "back"})[0] == 204
    time.sleep(0.3)
    assert not log.directory.exists()


def test_a_folder_that_cannot_be_written_stops_no_submission(tmp_path, dres):
    in_the_way = tmp_path / "logs"
    in_the_way.write_text("a file")
    post_json(f"{dres}/mock/reset", {})
    with spawn_backend(free_port(), CLIMB_INTERACTION_LOG="dres", CLIMB_INTERACTION_LOG_DIR=in_the_way) as base:
        log = Log(base, tmp_path, dres)
        log.login()
        status, body = post_json(f"{base}/climb/dres/submit/kis",
                                 {"video_id": "00043", "start_time_ms": 1000, "end_time_ms": 1000})
        assert (status, body["verdict"]) == (200, "CORRECT")
        assert events_of(log.await_entries(log.received, "query")[0])


def test_the_backend_knows_every_action_the_frontend_reports():
    known = set(re.findall(r"^    (\w+): \[\"", (REPO_ROOT / "backend/interactionLog.js").read_text(), re.M))
    sources = "\n".join(file.read_text() for file in (REPO_ROOT / "frontend/src").rglob("*.js*"))
    used = set(re.findall(r"(?:logAction|useLoggedValue|useLoggedText)\(\"(\w+)\"", sources))
    used |= set(re.findall(r"^    \[\".*\", \"(\w+)\", \"\.", sources, re.M))
    assert len(used) > 25
    assert used <= known
    assert known - used == {"submit"}
