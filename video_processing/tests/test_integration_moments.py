"""
Best moments of a video, one result per video, and the unread end of a long text, against the
running worker and backend. The examples come out of the database, a corpus without them skips.
"""

import urllib.parse

import pytest

from config import Config
from conftest import get_json, post_json

pytestmark = pytest.mark.integration

QUERY = "a person standing next to a table"
LONG = " ".join(["a silver instrument grasps the tissue on the left while blood runs down"] * 12)


def _post(worker, path, **body):
    status, answer = post_json(f"{worker}/api/{path}", body)
    assert status == 200, answer
    return answer


def _one(db, sql, params=()):
    with db.cursor() as cur:
        cur.execute(sql, params)
        row = cur.fetchone()
    db.rollback()
    return row


@pytest.fixture
def small_collection(corpus, db):
    """A collection small enough to score whole, of long videos if there is one."""
    row = _one(db, "SELECT v.collection FROM keyframes k JOIN videos v USING (video_id) "
                   "GROUP BY 1 HAVING count(*) <= %s ORDER BY v.collection = ANY (%s) DESC, 1 LIMIT 1",
               (Config().EXACT_COLLECTION_MAX_KEYFRAMES, list(Config().LONG_VIDEO_COLLECTIONS)))
    if row is None:
        pytest.skip("every collection is too large to score whole")
    return row[0]


@pytest.fixture
def ordinary_video(corpus, db):
    """A video of 100 or more keyframes outside the collections of long videos."""
    row = _one(db, "SELECT v.video_id FROM videos v JOIN keyframes k USING (video_id) "
                   "WHERE NOT v.collection = ANY (%s) AND v.recording_id = v.video_id "
                   "GROUP BY 1 HAVING count(*) >= 100 ORDER BY 1 LIMIT 1",
               (list(Config().LONG_VIDEO_COLLECTIONS),))
    if row is None:
        pytest.skip("no video with 100 keyframes")
    return row[0]


# --- best moments ----------------------------------------------------------------------------------

def test_moments_are_the_videos_own_best_first_and_apart(worker, ordinary_video):
    body = _post(worker, "moments", prompt=QUERY, video_id=ordinary_video)
    found = body["results"]
    assert 1 <= len(found) <= Config().MOMENTS_SHOWN
    assert {r["video_id"] for r in found} == {ordinary_video}
    assert found[0]["score"] == 1.0
    assert [r["score"] for r in found] == sorted((r["score"] for r in found), reverse=True)
    times = sorted(r["ts_ms"] for r in found)
    assert all(b - a >= Config().MOMENT_GAP_MS for a, b in zip(times, times[1:]))
    assert set(body["signals"]) == {"visual", "caption"}


def test_moments_follow_the_ticked_sources(worker, ordinary_video):
    assert _post(worker, "moments", prompt=QUERY, video_id=ordinary_video,
                 sources=["visual", "ocr"])["signals"] == ["visual"]
    # Neither is ticked, and there is nothing else to score by
    assert set(_post(worker, "moments", prompt=QUERY, video_id=ordinary_video,
                     sources=["ocr"])["signals"]) == {"visual", "caption"}


@pytest.mark.parametrize("prompt", [f"{QUERY} >> a dog", 'text:"exit"', "video:00191"])
def test_no_moments_without_one_plain_text(worker, ordinary_video, prompt):
    assert _post(worker, "moments", prompt=prompt, video_id=ordinary_video)["results"] == []


def test_no_moments_for_a_video_that_is_not_there(worker, corpus):
    assert _post(worker, "moments", prompt=QUERY, video_id="nope")["results"] == []


def test_moments_of_an_mvk_dive_come_from_all_its_clips(worker, corpus, db):
    row = _one(db, "SELECT recording_id, array_agg(video_id ORDER BY video_id) FROM videos "
                   "GROUP BY 1 HAVING count(*) > 3 ORDER BY 1 LIMIT 1")
    if row is None:
        pytest.skip("no recording of several clips")
    recording, clips = row
    of_clip = _post(worker, "moments", prompt="a fish", video_id=clips[0])["results"]
    of_dive = _post(worker, "moments", prompt="a fish", video_id=recording)["results"]
    assert [r["keyframe_id"] for r in of_clip] == [r["keyframe_id"] for r in of_dive]
    assert {r["recording_id"] for r in of_clip} == {recording}


def test_the_backend_passes_the_moments_on(backend, ordinary_video):
    query = urllib.parse.urlencode({"q": QUERY, "sources": "visual,caption"})
    status, body = get_json(f"{backend}/climb/search/moments/{ordinary_video}?{query}")
    assert status == 200 and body["results"]
    first = body["results"][0]
    assert first["video_id"] == ordinary_video
    # A complete result, so selecting one needs nothing else
    assert first["thumbnail_url"] and first["video_url"] and first["keyframe_time_ms"] is not None
    assert get_json(f"{backend}/climb/search/moments/{ordinary_video}")[0] == 400


# --- one result per video --------------------------------------------------------------------------

def test_one_result_per_video_and_twins_once(worker, small_collection, db):
    body = _post(worker, "search", prompt=QUERY, collection=small_collection, by_video=True,
                 sources=["visual", "caption"], top_k=100_000)
    shown = [r["recording_id"] for r in body["results"]]
    twins = [t for r in body["results"] for t in r["twins"]]
    assert body["by_video"] == {"signals": ["visual", "caption"]}
    assert len(shown) == len(set(shown)) and not set(shown) & set(twins)
    recordings, = _one(db, "SELECT count(DISTINCT recording_id) FROM videos JOIN keyframes USING (video_id) "
                           "WHERE collection = %s", (small_collection,))
    assert len(shown) + len(set(twins)) == recordings
    assert [r["score"] for r in body["results"]] == sorted((r["score"] for r in body["results"]),
                                                           reverse=True)


def test_a_card_shows_the_videos_first_moment(worker, small_collection):
    sources = ["visual", "caption"]
    cards = _post(worker, "search", prompt=QUERY, collection=small_collection, by_video=True,
                  sources=sources, top_k=3)["results"]
    for card in cards:
        first = _post(worker, "moments", prompt=QUERY, video_id=card["video_id"],
                      collection=small_collection, sources=sources)["results"][0]
        assert first["keyframe_id"] == card["keyframe_id"]


def test_an_excluded_video_has_no_card(worker, small_collection):
    def cards(**more):
        return [r["recording_id"] for r in _post(
            worker, "search", prompt=QUERY, collection=small_collection, by_video=True, top_k=5,
            **more)["results"]]

    top = cards()[0]
    assert top not in cards(exclude=[top])


@pytest.mark.parametrize("change", [
    {"collection": None},  # too large to score whole
    {"prompt": f"{QUERY} >> a dog"},
    {"sources": ["ocr"]},
])
def test_what_cannot_be_ranked_by_video_is_searched_as_usual(worker, small_collection, change):
    body = _post(worker, "search", **{"prompt": QUERY, "collection": small_collection,
                                      "by_video": True, "top_k": 5, **change})
    assert body["by_video"] is None


def test_the_backend_keeps_the_two_views_apart(backend, small_collection):
    """The same text by video and by keyframe are two result sets, so two cache entries."""
    query = {"q": QUERY, "collection": small_collection, "sources": "visual,caption"}
    by_video = get_json(f"{backend}/climb/search?{urllib.parse.urlencode({**query, 'by_video': 1})}")[1]
    by_frame = get_json(f"{backend}/climb/search?{urllib.parse.urlencode(query)}")[1]
    assert by_video["by_video"] == {"signals": ["visual", "caption"]}
    assert by_frame["by_video"] is None


def test_the_backend_names_the_twins_of_a_video(worker, backend, small_collection):
    cards = _post(worker, "search", prompt=QUERY, collection=small_collection, by_video=True,
                  top_k=100_000)["results"]
    pair = next(((r["video_id"], r["twins"]) for r in cards if r["twins"]), None)
    if pair is None:
        pytest.skip("no video is there twice")
    video, twins = pair
    for one, others in ((video, twins), (twins[0], [video, *twins[1:]])):
        clips = get_json(f"{backend}/climb/videos/{one}/scenes")[1]["clips"]
        assert {c["video_id"]: c["twins"] for c in clips}[one] == sorted(others)
    alone = next(r["video_id"] for r in cards if not r["twins"])
    clips = get_json(f"{backend}/climb/videos/{alone}/scenes")[1]["clips"]
    assert {c["video_id"]: c["twins"] for c in clips}[alone] == []


# --- the unread end of a long text -----------------------------------------------------------------

def test_a_short_text_is_read_whole(worker, corpus):
    assert _post(worker, "search", prompt=QUERY, top_k=1)["unread"] is None


def test_a_long_text_says_what_was_not_read(worker, corpus):
    unread = _post(worker, "search", prompt=LONG, top_k=1, sources=["visual", "caption"])["unread"]
    assert [u["signal"] for u in unread] == ["visual"]
    assert unread[0]["stage"] is None
    assert LONG.endswith(unread[0]["text"])
    read = LONG[:-len(unread[0]["text"])]
    assert read.endswith(" ") and 30 <= len(read.split()) <= 64


def test_the_unread_end_changes_nothing_for_the_model_that_did_not_read_it(worker, corpus):
    unread = _post(worker, "search", prompt=LONG, top_k=1, sources=["visual"])["unread"][0]["text"]
    other = LONG[:-len(unread)] + "and now a red car on a bridge in the snow"

    def ids(prompt):
        return [r["keyframe_id"] for r in
                _post(worker, "search", prompt=prompt, top_k=20, sources=["visual"])["results"]]

    assert ids(LONG) == ids(other)


def test_a_sequence_names_the_stage(worker, corpus):
    unread = _post(worker, "search", prompt=f"{QUERY} >> {LONG}", top_k=1,
                   sources=["visual"])["unread"]
    assert [(u["signal"], u["stage"]) for u in unread] == [("visual", 2)]


def test_only_a_ticked_source_reports(worker, corpus):
    assert _post(worker, "search", prompt=LONG, top_k=1, sources=["ocr"])["unread"] is None
