import {useEffect, useRef} from "react";
import {isHidden, NO_MARKS} from "../avsView";
import {teamHitLabel} from "../hints";
import {SIGNAL_LABELS} from "../sources";
import {seenAs} from "../interactionLog";

// A gap between two scenes of an `A >> B` chain, not a position in the video, so it reads as a
// duration ("+12s"), not as a timecode.
function formatGap(ms) {
    const seconds = Math.round((ms || 0) / 1000);
    if (seconds < 60) return `+${seconds}s`;
    return `+${Math.floor(seconds / 60)}m ${String(seconds % 60).padStart(2, "0")}s`;
}

/**
 * Which encoders found this scene, most responsible first.
 *
 * Ordered by contribution rather than by rank, because the RRF weights differ
 */
function describeSignals(signals, contributions) {
    const shares = contributions || {};
    const merged = new Map();
    for (const [name, rank] of Object.entries(signals || {})) {
        const label = SIGNAL_LABELS[name] || name;
        const share = shares[name] || 0;
        const previous = merged.get(label);
        merged.set(label, previous
            ? {label, rank: Math.min(previous.rank, rank), share: previous.share + share}
            : {label, rank, share});
    }
    return [...merged.values()].sort((a, b) => b.share - a.share || a.rank - b.rank);
}

const isSameScene = (a, b) =>
    Boolean(a && b && a.video_id === b.video_id && a.keyframe_id === b.keyframe_id);

function ResultsGrid({
    results,
    selectedResult,
    onSelect,
    onOpenKeyframes,
    onExcludeVideo,
    marks = NO_MARKS,
    byVideo = false, // one card per video, which stays selected wherever in the video one goes
}) {
    const selectedRef = useRef(null);

    // Scroll selected card into view when it changes
    useEffect(() => {
        if (selectedRef.current) {
            selectedRef.current.scrollIntoView({
                behavior: "smooth",
                block: "nearest",
            });
        }
    }, [selectedResult]);

    // Client-side on top of the server filter, for what was submitted since the search.
    const visible = results.filter((r) => !isHidden(marks, r));

    if (visible.length === 0) {
        return null;
    }

    return (
        <div className="results-grid">
            {visible.map((result, index) => {
                // For a sequence hit the card is the anchor scene; the rest of the chain rides
                // along and any of them can be the one selected, so selection is per thumbnail.
                const partners = result.temporal_partners || [];
                const gaps = result.temporal_gaps_ms || [];
                const anchorSelected = isSameScene(selectedResult, result);
                const isSelected =
                    anchorSelected || partners.some((p) => isSameScene(selectedResult, p))
                    || (byVideo && [result.video_id, ...(result.twins || [])].includes(selectedResult?.video_id));
                const isCovered = marks.coveredVideos.has(result.video_id);
                const teamHits = marks.teamHits.get(result.video_id);
                // Not for a chain: the anchor's own signals explain why *it* matched, which says nothing about why the sequence did
                const found = partners.length
                    ? []
                    : describeSignals(result.signals, result.contributions);

                return (
                    <div
                        key={result.keyframe_id ?? `${result.video_id}_${result.scene_id}`}
                        ref={isSelected ? selectedRef : null}
                        data-keyframe-id={result.keyframe_id}
                        {...seenAs(result.video_id, result.frame_number)}
                        className={`result-card ${isSelected ? "selected" : ""} ${isCovered ? "covered" : ""} ${teamHits ? "team-hit" : ""}`}
                        onClick={() => onSelect(result)}
                    >
                        <div className={`thumbnail-wrapper${partners.length && anchorSelected ? " temporal-active" : ""}`}>
                            <img
                                src={result.thumbnail_url}
                                alt={`${result.video_id} scene ${result.scene_id}`}
                                loading="lazy"
                            />
                            <span className="score-badge">
                {(result.score * 100).toFixed(0)}%
              </span>
                            <span className="rank-badge">{index + 1}</span>
                            {isCovered && <span className="covered-badge" title="Video already submitted">covered</span>}
                            {teamHits && (
                                <span className="team-hit-badge" title="Submitted by your team, submit it too">
                                    {teamHitLabel(teamHits)}
                                </span>
                            )}
                            <button
                                className="keyframes-btn"
                                title="Open all keyframes of this video in fullscreen"
                                onClick={(e) => {
                                    e.stopPropagation();
                                    onOpenKeyframes(result);
                                }}
                            >
                                All keyframes
                            </button>
                            <button
                                className="exclude-icon"
                                title="Exclude video from search"
                                onClick={(e) => {
                                    e.stopPropagation();
                                    onExcludeVideo(result);
                                }}
                            >
                                ✕
                            </button>
                        </div>
                        {partners.length > 0 && (
                            <div className="temporal-strip">
                                {partners.map((partner, stage) => (
                                    <button
                                        key={partner.keyframe_id ?? `${partner.video_id}_${partner.scene_id}`}
                                        type="button"
                                        {...seenAs(partner.video_id, partner.frame_number)}
                                        className={`temporal-partner${isSameScene(selectedResult, partner) ? " temporal-active" : ""}`}
                                        title={`Scene ${partner.scene_id}, ${formatGap(gaps[stage])} after the previous match`}
                                        onClick={(e) => {
                                            // Partners are complete results, so selecting one moves
                                            // the player and the submission fields with no special case.
                                            e.stopPropagation();
                                            onSelect(partner);
                                        }}
                                    >
                                        <img
                                            src={partner.thumbnail_url}
                                            alt={`${partner.video_id} scene ${partner.scene_id}`}
                                            loading="lazy"
                                        />
                                        <span className="temporal-gap">{formatGap(gaps[stage])}</span>
                                    </button>
                                ))}
                            </div>
                        )}
                        <div className="result-label">
                            {[result.video_id, ...(result.twins || [])].join(" = ")} / scene {result.scene_id}
                        </div>
                        {found.length > 0 && (
                            <div
                                className="result-signals"
                                title={found.map((s) => `${s.label} rank ${s.rank}`).join(" · ")}
                            >
                                {found.map((signal) => (
                                    <span className="signal-badge" key={signal.label}>
                                        {signal.label} ({signal.rank})
                                    </span>
                                ))}
                            </div>
                        )}
                    </div>
                );
            })}
        </div>
    );
}

export default ResultsGrid;