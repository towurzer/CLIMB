"""
The best moments of a video and the list of videos (retrieval/moments.py), and how much of a long
text a model reads (visual_models.chars_read).
"""

import numpy as np
import pytest

from pipeline import visual_models
from retrieval import moments
from retrieval.moments import Spacing


def _frames(*recordings):
    """Frames of recordings given as (name, [ms, ...]); keyframe ids count up from 100."""
    rows = [(name, ms) for name, times in recordings for ms in times]
    return moments.frames_of([(100 + i, 1000 + i, name, ms) for i, (name, ms) in enumerate(rows)])


def test_frames_know_where_each_recording_starts():
    frames = _frames(("a", [0, 10]), ("b", [0]), ("c", [5, 6, 7]))
    assert frames.recordings == ["a", "b", "c"]
    assert list(frames.spans()) == [(0, 2), (2, 3), (3, 6)]


def test_no_frames():
    frames = moments.frames_of([])
    assert frames.recordings == [] and list(frames.spans()) == []


def test_similarities_follow_the_frames_and_a_missing_one_counts_as_the_lowest():
    frames = _frames(("a", [0, 10, 20]), ("b", [0]))
    rows = [(103, 0.9), (100, 0.1), (102, 0.3)]  # any order, 101 has no vector
    assert moments.aligned(frames, rows).tolist() == [0.1, 0.1, 0.3, 0.9]


def test_moments_keep_their_distance():
    values = np.array([1.0, 5.0, 4.0, 3.0, 2.0])
    at_ms = np.array([0, 1000, 2000, 6000, 20000])
    # 2000 is within 5 s of the better 1000, 6000 is exactly 5 s away
    assert moments.spaced(values, at_ms, Spacing(shown=4, gap_ms=5000)) == [1, 3, 4]
    assert moments.spaced(values, at_ms, Spacing(shown=2, gap_ms=5000)) == [1, 3]


def test_smoothing_is_the_mean_over_the_window_and_stops_at_the_ends():
    at_ms = np.array([0, 1000, 2000, 9000])
    values = np.array([3.0, 0.0, 6.0, 5.0])
    assert moments.smoothed(values, at_ms, 1000).tolist() == [1.5, 3.0, 3.0, 5.0]
    assert moments.smoothed(values, at_ms, 0).tolist() == values.tolist()


def test_a_lone_spike_loses_to_a_stretch_when_smoothed():
    frames = _frames(("a", [0, 1000, 2000, 60000, 61000, 62000]))
    similarities = {"visual": np.array([0.0, 1.0, 0.0, 0.8, 0.8, 0.8])}
    spike = moments.best_moments(frames, similarities, Spacing(1, 20_000))
    stretch = moments.best_moments(frames, similarities, Spacing(1, 20_000, smooth_ms=5000))
    assert spike[0].keyframe_id == 101
    assert stretch[0].keyframe_id in (103, 104, 105)


def test_signals_count_the_same_whatever_their_scale():
    """SigLIP2's cosines sit around 0.1 and e5's around 0.8, so neither may win by its size."""
    frames = _frames(("a", [0, 10_000, 20_000]))
    visual = np.array([0.10, 0.02, 0.02])
    caption = np.array([0.80, 0.80, 0.90])
    both = moments.best_moments(frames, {"visual": visual, "caption": caption}, Spacing(3, 5000))
    scaled = moments.best_moments(frames, {"visual": visual * 50, "caption": caption},
                                  Spacing(3, 5000))
    assert [m.keyframe_id for m in both] == [m.keyframe_id for m in scaled]


def test_moment_scores_are_a_share_of_the_best_one():
    frames = _frames(("a", [0, 10_000, 20_000]))
    found = moments.best_moments(frames, {"visual": np.array([0.1, 0.9, 0.5])}, Spacing(3, 5000))
    assert found[0].score == 1.0
    assert [m.score for m in found] == sorted((m.score for m in found), reverse=True)
    assert all(0.0 <= m.score <= 1.0 for m in found)


def test_a_video_without_any_difference_still_answers():
    frames = _frames(("a", [0, 10_000]))
    found = moments.best_moments(frames, {"visual": np.array([0.5, 0.5])}, Spacing(4, 5000))
    assert [m.keyframe_id for m in found] == [100, 101]
    assert [m.score for m in found] == [0.0, 0.0]


def test_one_result_per_recording_best_first():
    """Also for clips of the same length with the same keyframe times, which MVK has."""
    frames = _frames(("a", [0, 10_000]), ("b", [0, 10_000]), ("c", [0, 10_000]))
    similarities = {"visual": np.array([0.1, 0.2, 0.8, 0.9, 0.4, 0.5])}
    ranked, _ = moments.rank_recordings(frames, similarities, Spacing(4, 5000), top_frames=2)
    assert [m.keyframe_id for m in ranked] == [103, 105, 101]
    assert [m.signals for m in ranked] == [{"visual": 1}, {"visual": 2}, {"visual": 3}]
    assert ranked[0].score == 1.0


def test_a_recording_is_worth_its_best_frames_not_its_single_best():
    frames = _frames(("spike", [0, 10_000, 20_000]), ("steady", [0, 10_000, 20_000]))
    similarities = {"visual": np.array([1.0, 0.0, 0.0, 0.8, 0.8, 0.8])}
    by_three, _ = moments.rank_recordings(frames, similarities, Spacing(4, 5000), top_frames=3)
    by_one, _ = moments.rank_recordings(frames, similarities, Spacing(4, 5000), top_frames=1)
    assert by_three[0].keyframe_id == 103
    assert by_one[0].keyframe_id == 100


def test_a_recording_shorter_than_the_top_frames_counts_with_what_it_has():
    frames = _frames(("short", [0]), ("long", [0, 10_000, 20_000]))
    ranked, _ = moments.rank_recordings(frames, {"visual": np.array([0.9, 0.1, 0.2, 0.3])},
                                     Spacing(4, 5000), top_frames=5)
    assert [m.keyframe_id for m in ranked] == [100, 103]


def test_the_card_is_the_first_of_the_recordings_moments():
    rng = np.random.default_rng(3)
    frames = _frames(("a", range(0, 300_000, 1500)), ("b", range(0, 500_000, 1700)))
    n = len(frames.keyframe_ids)
    similarities = {"visual": rng.random(n), "caption": rng.random(n)}
    spacing = Spacing(12, 20_000, 5000)
    cards = {m.keyframe_id for m in moments.rank_recordings(frames, similarities, spacing, 5)[0]}
    firsts = {moments.best_moments(frames, similarities, spacing, a, b)[0].keyframe_id
              for a, b in frames.spans()}
    assert cards == firsts


def test_the_same_video_under_two_ids_is_one_result():
    times = [0, 7_000, 31_000]
    frames = _frames(("LHE25", times), ("LHE26", [0, 9_000]), ("LHE39", times))
    # One keyframe of three came out differently, as in LHE33 and LHE40
    similarities = {"visual": np.array([0.1, 0.9, 0.2, 0.3, 0.4, 0.1, 0.9, 0.21])}
    ranked, twins = moments.rank_recordings(frames, similarities, Spacing(4, 5000), top_frames=1)
    assert [m.keyframe_id for m in ranked] == [101, 104]
    assert twins == {101: ["LHE39"]}


class _Tokenizer:
    """One token per four characters, spaces included, and one at the end that stands for no text."""

    def __call__(self, texts, truncation, max_length, return_offsets_mapping, **padding):
        assert truncation and return_offsets_mapping
        spans = [(i, min(i + 4, len(texts[0]))) for i in range(0, len(texts[0]), 4)]
        kept = spans[:max_length - 1]
        return {"offset_mapping": [kept + [(0, 0)] * (max_length - len(kept))]}


@pytest.mark.parametrize("text, tokens, read", [
    ("a red car", 10, "a red car"),
    ("a red car", 4, "a red car"),  # 3 tokens of text: 12 characters
    ("a red car drives past", 4, "a red car "),  # cut inside "drives"
    ("a red car   ", 4, "a red car   "),  # nothing but spaces left over is nothing left out
    ("", 4, ""),
])
def test_chars_read_stops_at_a_word(text, tokens, read):
    assert text[:visual_models.chars_read(_Tokenizer(), text, tokens)] == read


def test_a_word_longer_than_the_limit_is_not_read():
    assert visual_models.chars_read(_Tokenizer(), "abcdefghijklmnopqrst", 3) == 0


def test_the_best_keyframe_of_every_window():
    # a: 0-20 s holds 100 and 101, 20-40 s holds 102, 40-60 s nothing, 60-80 s holds 103
    frames = _frames(("a", [0, 19_999, 20_000, 60_000]), ("b", [5_000, 6_000]))
    similarities = {"visual": np.array([0.1, 0.5, 0.2, 0.9, 0.3, 0.4])}
    ranked = moments.best_per_window(frames, similarities, 20_000)
    assert [r.keyframe_id for r in ranked] == [103, 101, 105, 102]
    assert ranked[0].score == 1.0 and ranked[0].signals == {"visual": 1}


def test_windows_leave_out_the_second_copy_of_a_video():
    times = [0, 30_000, 60_000]
    frames = _frames(("x1", times), ("x2", times))
    similarities = {"visual": np.array([0.1, 0.9, 0.3, 0.1, 0.9, 0.3])}
    assert [r.keyframe_id for r in moments.best_per_window(frames, similarities, 20_000)] == [101, 102, 100]
