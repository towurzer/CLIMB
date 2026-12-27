import {useEffect, useRef} from "react";
import {NO_MARKS} from "../avsView";
import {sceneKey} from "../sceneKey";
import {scrollWithin} from "../scrollWithin";
import {formatTimecode} from "../timecode";
import {seenAs} from "../interactionLog";

/** Where in the selected video the search fits best, best first. A click selects that keyframe. */
function BestMoments({moments, currentKeyframeId, onSelect, marks = NO_MARKS}) {
    const gridRef = useRef(null);
    const activeRef = useRef(null);
    const {results, loading} = moments;

    // Shift+D goes on past the rows that are in view
    useEffect(() => {
        scrollWithin(gridRef.current, activeRef.current, "nearest");
    }, [currentKeyframeId, results]);

    if (!loading && !results.length) return null;

    return (
        <div className="best-moments">
            <div className="best-moments-title" title="The keyframes of this video that fit the search best, the best one first">
                Best moments in this video <span className="source-key">Shift+A back · Shift+D next</span>
            </div>
            <div className="best-moments-grid" ref={gridRef}>
                {results.map((moment, index) => {
                    const submitted = marks.submittedScenes.has(sceneKey(moment.scene_id));
                    return (
                        <button
                            key={moment.keyframe_id}
                            type="button"
                            {...seenAs(moment.video_id, moment.frame_number)}
                            ref={moment.keyframe_id === currentKeyframeId ? activeRef : null}
                            className={`best-moment${moment.keyframe_id === currentKeyframeId ? " active" : ""}${submitted ? " submitted" : ""}`}
                            onClick={() => onSelect(moment)}
                            title={`Moment ${index + 1}, scene ${moment.shot_index}, ${formatTimecode(moment.keyframe_time_ms)}`}
                        >
                            <img src={moment.thumbnail_url} alt={`Moment ${index + 1}`}/>
                            <span className="shot-label">{index + 1}</span>
                            <span className="shot-time">{formatTimecode(moment.keyframe_time_ms)}</span>
                            {submitted && <span className="submitted-badge">✓</span>}
                        </button>
                    );
                })}
            </div>
        </div>
    );
}

export default BestMoments;
