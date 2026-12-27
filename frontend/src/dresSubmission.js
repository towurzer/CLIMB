const joinParts = (parts) => parts.filter(Boolean).join(" · ");

const stateOf = (verdict) => {
    if (verdict === "CORRECT") return "success";
    return verdict === "INDETERMINATE" ? "pending" : "error";
};

// A judge's verdict on a submission that was INDETERMINATE when it was sent
export const describeLateVerdict = (verdict) =>
    ({state: stateOf(verdict), message: {headline: verdict, info: "Judged after submitting"}});

// Turns a successful backend response into a box state and its message: the verdict as the headline,
// the rest as info. Without a verdict the plain language summary takes the headline.
export function describeDresResult(data) {
    const verdict = data.verdict || data.dres_response?.submission || null;
    const code = data.dres_status;
    const summary = data.status_summary || "";
    const detail = data.dres_response?.description || data.message || "";

    let state;
    if (verdict) {
        state = stateOf(verdict);
    } else if (code === 202) {
        state = "pending";
    } else {
        // graded without a verdict field - trust the status code
        state = code === 200 ? "success" : "error";
    }

    return {
        state,
        message: verdict
            ? {headline: verdict, info: joinParts([code, summary, detail])}
            : {headline: summary || detail, info: joinParts([code, summary && detail])},
    };
}

// Whether two selections are the same keyframe. DRES answers after the selection may have moved on,
// and the answer belongs only to the keyframe it was submitted from.
export const sameKeyframe = (a, b) =>
    Boolean(a && b) && a.video_id === b.video_id && a.keyframe_id === b.keyframe_id;

export function describeDresError(data, fallbackMessage) {
    const code = data?.dres_status;
    const summary = data?.status_summary || "";
    const detail = data?.details || data?.error || fallbackMessage;

    return {
        state: "error",
        message: {headline: summary || detail, info: joinParts([code, summary && detail])},
    };
}
