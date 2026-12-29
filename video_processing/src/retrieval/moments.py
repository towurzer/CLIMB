"""
Ranking by similarity instead of by rank: the best moments of one video, and a small collection
ranked video by video.

Both score every keyframe in question by exact distance, one z-score per signal, summed. The fusion's
ranks (retrieval/fusion.py) are not needed here: with every keyframe scored, a signal's own mean and
spread put the signals on one scale.
"""

from collections import namedtuple
from dataclasses import dataclass

import numpy as np

from retrieval.fusion import FusedResult
from retrieval.retrievers import KEYFRAME_SCOPE

# One signal to score by: where its vectors are, and the query's vector as a pgvector literal.
Signal = namedtuple("Signal", "name table model_id dims vector")

# Two similarities closer than this are the same vector's.
SAME_SIMILARITY = 1e-6

# Everything the scope leaves over, recording by recording on the recording's clock.
FRAMES = """
    SELECT k.keyframe_id, k.scene_id, t.recording_id, k.ts_ms + t.offset_ms AS at_ms
    FROM keyframes k
             JOIN videos v ON v.video_id = k.video_id
             JOIN video_timeline t ON t.video_id = k.video_id
    WHERE {scope}
    ORDER BY t.recording_id, at_ms, k.keyframe_id;
""".format(scope=KEYFRAME_SCOPE)

SIMILARITIES = """
    SELECT e.keyframe_id, 1 - (e.embedding::halfvec(%(dims)s) <=> %(query)s::halfvec(%(dims)s))
    FROM {table} e
             JOIN keyframes k ON k.keyframe_id = e.keyframe_id
             JOIN videos v ON v.video_id = k.video_id
    WHERE {scope}
      AND e.model_id = %(model_id)s;
"""


@dataclass(frozen=True)
class Spacing:
    """
    What counts as a moment of its own. Two moments are at least `gap_ms` apart, a keyframe's score is
    the mean over the keyframes within `smooth_ms` of it, and `shown` is how many are wanted.
    """
    shown: int
    gap_ms: int
    smooth_ms: int = 0


@dataclass(frozen=True)
class Frames:
    """Keyframes in order of recording and time, `starts[i]:starts[i + 1]` being recording i."""
    keyframe_ids: np.ndarray
    scene_ids: np.ndarray
    recordings: list
    starts: np.ndarray
    at_ms: np.ndarray

    def spans(self):
        return zip(self.starts[:-1], self.starts[1:])


def fetch_frames(conn, scope) -> list:
    with conn.cursor() as cur:
        cur.execute(FRAMES, scope.params)
        return cur.fetchall()


def fetch_similarities(conn, scope, signal) -> list:
    with conn.cursor() as cur:
        cur.execute(SIMILARITIES.format(table=signal.table, scope=KEYFRAME_SCOPE),
                    {**scope.params, "query": signal.vector, "dims": signal.dims,
                     "model_id": signal.model_id})
        return cur.fetchall()


def frames_of(rows) -> Frames:
    recording = [row[2] for row in rows]
    starts = [i for i, name in enumerate(recording) if i == 0 or name != recording[i - 1]]
    return Frames(keyframe_ids=np.array([row[0] for row in rows], dtype=np.int64),
                  scene_ids=np.array([row[1] for row in rows], dtype=np.int64),
                  recordings=[recording[i] for i in starts],
                  starts=np.array(starts + [len(rows)]),
                  at_ms=np.array([row[3] for row in rows], dtype=np.int64))


def aligned(frames, rows) -> np.ndarray:
    """One signal's similarities in the order of `frames`. A keyframe without a vector gets the lowest."""
    ids = np.array([row[0] for row in rows], dtype=np.int64)
    values = np.array([row[1] for row in rows], dtype=float)
    order = np.argsort(ids)
    ids, values = ids[order], values[order]
    at = np.minimum(np.searchsorted(ids, frames.keyframe_ids), len(ids) - 1)
    return np.where(ids[at] == frames.keyframe_ids, values[at], values.min())


def standardised(values) -> np.ndarray:
    """z-scores; all 0 when every value is the same."""
    spread = values.std()
    return (values - values.mean()) / spread if spread > 0 else np.zeros(len(values))


def smoothed(values, at_ms, window_ms) -> np.ndarray:
    """The mean over the keyframes at most `window_ms` away, `at_ms` ascending."""
    if not window_ms:
        return values
    total = np.concatenate([[0.0], np.cumsum(values)])
    first = np.searchsorted(at_ms, at_ms - window_ms, "left")
    last = np.searchsorted(at_ms, at_ms + window_ms, "right")
    return (total[last] - total[first]) / (last - first)


def spaced(values, at_ms, spacing) -> list:
    """Indices of the best keyframes, best first, none within `gap_ms` of a better one."""
    picked = []
    open_ = np.ones(len(values), dtype=bool)
    for index in np.argsort(-values, kind="stable"):
        if len(picked) == spacing.shown:
            break
        if open_[index]:
            picked.append(int(index))
            open_ &= np.abs(at_ms - at_ms[index]) >= spacing.gap_ms
    return picked


def best_moments(frames, similarities, spacing, start=0, end=None) -> list:
    """
    The best moments of one recording, best first, as FusedResults. `similarities` is
    {signal: aligned values}, `start:end` the recording.
    """
    end = len(frames.keyframe_ids) if end is None else end
    at_ms = frames.at_ms[start:end]
    total = sum(standardised(values[start:end]) for values in similarities.values())
    total = smoothed(total, at_ms, spacing.smooth_ms)
    picked = spaced(total, at_ms, spacing)
    return [FusedResult(keyframe_id=int(frames.keyframe_ids[start + i]),
                        scene_id=int(frames.scene_ids[start + i]),
                        score=_share(total[i], total[picked[0]]))
            for i in picked]


def twins_of(frames, similarities) -> dict:
    """
    {recording index: names of the recordings that are the same video under another id}, for LHE, which
    has five files twice: the same keyframe times, and exactly the same similarities for at least half
    of the keyframes. The times alone are not enough, two different MVK clips of 10 s share them.
    """
    spans = list(frames.spans())
    twins = {index: [] for index in range(len(spans))}
    same_times = {}
    for index, (start, end) in enumerate(spans):
        for other in same_times.setdefault(frames.at_ms[start:end].tobytes(), []):
            begin, stop = spans[other]
            if all(np.median(np.abs(values[start:end] - values[begin:stop])) < SAME_SIMILARITY
                   for values in similarities.values()):
                twins[index].append(frames.recordings[other])
                twins[other].append(frames.recordings[index])
        same_times[frames.at_ms[start:end].tobytes()].append(index)
    return twins


def rank_recordings(frames, similarities, spacing, top_frames) -> tuple:
    """
    One FusedResult per recording, best first: its best moment, scored by the recording. Returns
    (results, {keyframe id: names of the recording's twins}); of twins only the first by name is there.

    A recording counts as much as the mean of its `top_frames` best keyframes, z-scored over all of
    `frames`. `signals` says where each signal alone would have put the recording.
    """
    each = {name: _of_recordings(frames, standardised(values), top_frames)
            for name, values in similarities.items()}
    total = _of_recordings(
        frames, sum(standardised(values) for values in similarities.values()), top_frames)
    ranks = {name: _ranks(values) for name, values in each.items()}
    spans = list(frames.spans())
    order = np.argsort(-total, kind="stable")
    one = Spacing(shown=1, gap_ms=spacing.gap_ms, smooth_ms=spacing.smooth_ms)
    twins = twins_of(frames, similarities)
    ranked, twins_at = [], {}
    for index in order:
        if any(name < frames.recordings[index] for name in twins[index]):
            continue
        moment = best_moments(frames, similarities, one, *spans[index])[0]
        moment.score = _share(total[index], total[order[0]])
        moment.signals = {name: int(values[index]) for name, values in ranks.items()}
        moment.contributions = {name: float(values[index]) for name, values in each.items()}
        ranked.append(moment)
        if twins[index]:
            twins_at[moment.keyframe_id] = twins[index]
    return ranked, twins_at


def best_per_window(frames, similarities, window_ms) -> list:
    """
    The best keyframe of every `window_ms` of every recording, best first, as FusedResults; of twins
    only the first recording by name. Scored like rank_recordings: z-scores over all of `frames`.
    """
    total = sum(standardised(values) for values in similarities.values())
    each = {name: _ranks(values) for name, values in similarities.items()}
    twins = twins_of(frames, similarities)
    best = []
    for index, (start, end) in enumerate(frames.spans()):
        if any(name < frames.recordings[index] for name in twins[index]):
            continue
        window = frames.at_ms[start:end] // window_ms
        order = np.lexsort((-total[start:end], window))
        _, first = np.unique(window[order], return_index=True)
        best.append(start + order[first])
    best = np.concatenate(best) if best else np.array([], dtype=int)
    best = best[np.argsort(-total[best], kind="stable")]
    return [FusedResult(keyframe_id=int(frames.keyframe_ids[i]), scene_id=int(frames.scene_ids[i]),
                        score=_share(total[i], total[best[0]]),
                        signals={name: int(ranks[i]) for name, ranks in each.items()})
            for i in best]


def _of_recordings(frames, values, top_frames) -> np.ndarray:
    return np.array([np.sort(values[a:b])[-top_frames:].mean() for a, b in frames.spans()])


def _ranks(values) -> np.ndarray:
    ranks = np.empty(len(values), dtype=int)
    ranks[np.argsort(-values, kind="stable")] = np.arange(1, len(values) + 1)
    return ranks


def _share(value, best) -> float:
    """`value` as a part of the best one, for the score on the card: 1.0 is the best, 0.0 the floor."""
    return float(max(value, 0.0) / best) if best > 0 else 0.0
