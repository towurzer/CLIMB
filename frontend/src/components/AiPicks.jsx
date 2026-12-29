import {useEffect, useRef, useState} from "react";
import {seenAs} from "../interactionLog";
import {formatTimecode} from "../timecode";
import {isRunning, SHOWN_CHOICES, SURE} from "../useAiPicks";

const percent = (part) => `${Math.round(part * 100)}%`;

const clock = (ms) => new Date(ms).toLocaleTimeString("en-GB", {hour: "2-digit", minute: "2-digit"});

/** One line on how it is going. */
function describe(run, startsAt, now) {
    if (startsAt) return `starts in ${Math.max(Math.ceil((startsAt - now) / 1000), 0)} s, if you have not found it by then`;
    if (!run) return "starts with a search for the whole task text";
    switch (run.state) {
        case "searching":
            return "searching...";
        case "looking":
            return `${run.checked} of ${run.frames} frames checked`;
        case "comparing":
            return "comparing the best ones";
        case "failed":
            return run.error;
        case "stopped":
            return "stopped";
        default: {
            const sure = run.picks.filter((pick) => pick.certainty >= SURE).length;
            const found = sure ? `${sure} likely` : `nothing convincing, best ${run.picks[0]?.certainty ?? 0}%`;
            return `${found} · ${run.seconds} s${run.note ? ` · ${run.note}` : ""}`;
        }
    }
}

/**
 * The frames the AI finds likely, above the results. One line until there are picks, unlikely ones included.
 */
function AiPicks({ai, picks, selectedKeyframeId, onSelect, onCheckSearch}) {
    const {run, startsAt} = ai;
    const activeRef = useRef(null);
    const [now, setNow] = useState(Date.now());

    useEffect(() => {
        if (!startsAt) return;
        setNow(Date.now());
        const timer = setInterval(() => setNow(Date.now()), 1000);
        return () => clearInterval(timer);
    }, [startsAt]);

    // P goes on past the cards that are in view
    useEffect(() => {
        activeRef.current?.scrollIntoView({block: "nearest", inline: "nearest"});
    }, [selectedKeyframeId]);

    if (!ai.enabled) return null;
    const running = isRunning(run);
    const limit = run?.limit;

    return (
        <div className="ai-picks">
            <div className="ai-picks-bar">
                <strong title="An AI looks through the results for a long description. Check every pick yourself, it is a guess">AI picks</strong>
                <span className={`ai-picks-state${run?.state === "failed" ? " failed" : ""}`} title={run?.text}>
                    {describe(run, startsAt, now)}
                </span>
                {limit?.five_hour != null && (
                    <span className={limit.five_hour >= 0.9 ? "ai-picks-limit high" : "ai-picks-limit"}
                          title={`Weekly limit: ${limit.week == null ? "unknown" : percent(limit.week)} used`}>
                        5-hour limit {percent(limit.five_hour)}{limit.resets_at ? `, new at ${clock(limit.resets_at)}` : ""}
                    </span>
                )}
                {picks.length > 0 && <span className="source-key">P next · Shift+P back</span>}
                {startsAt && <button className="avs-session-btn" onClick={ai.checkNow}>Start now</button>}
                {running && <button className="avs-session-btn" onClick={ai.stop}>Stop</button>}
                {!running && onCheckSearch && (
                    <button className="avs-session-btn ghost" onClick={onCheckSearch}
                            title="Let the AI look through the results of the search on screen. It helps with long descriptions, not with a few words">
                        Check my search
                    </button>
                )}
                <select className="ai-picks-shown" value={ai.shown} title="How many picks to show"
                        onChange={(e) => ai.changeShown(Number(e.target.value))}>
                    {SHOWN_CHOICES.map((count) => <option key={count} value={count}>{count} picks</option>)}
                </select>
                <button className="avs-session-btn ghost" onClick={ai.toggleAuto}
                        title="On: a search of 15 words or more is checked by itself, in V3C after a minute, in MVK and LHE at once">
                    Auto: {ai.auto ? "on" : "off"}
                </button>
            </div>
            {picks.length > 0 && (
                <div className="ai-picks-row">
                    {picks.map((pick) => {
                        const active = pick.keyframe_id === selectedKeyframeId;
                        return (
                            <button
                                key={pick.keyframe_id}
                                type="button"
                                {...seenAs(pick.video_id, pick.frame_number)}
                                ref={active ? activeRef : null}
                                className={`ai-pick${pick.certainty >= SURE ? " sure" : ""}${active ? " active" : ""}`}
                                onClick={() => onSelect(pick)}
                                title={`${pick.certainty}% sure · place ${pick.search_rank} of the search`}
                            >
                                <img src={pick.thumbnail_url} alt={`AI pick ${pick.video_id}`}/>
                                <span className="ai-pick-certainty">{pick.certainty}%</span>
                                <span className="ai-pick-label">{pick.video_id} · {formatTimecode(pick.keyframe_time_ms)}</span>
                            </button>
                        );
                    })}
                </div>
            )}
            {running && <span className="ai-picks-progress" style={{width: percent(run.frames ? run.checked / run.frames : 0)}}/>}
        </div>
    );
}

export default AiPicks;
