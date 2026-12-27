import {useEffect, useState} from "react";

const EMPTY = {videoId: null, search: null, results: []};

/**
 * The best moments of the selected video for the search on screen, best first.
 *
 * `search` is that search's query string (q, sources, collection), null when nothing was searched by
 * text. `videoId` is the recording, so stepping through the clips of an MVK dive fetches nothing.
 */
export function useMoments(videoId, search, apiUrl) {
    const [moments, setMoments] = useState(EMPTY);

    useEffect(() => {
        if (!videoId || !search) return;

        const controller = new AbortController();
        fetch(`${apiUrl}/climb/search/moments/${encodeURIComponent(videoId)}?${search}`,
            {signal: controller.signal})
            .then((res) => {
                if (!res.ok) throw new Error(`moments answered ${res.status}`);
                return res.json();
            })
            .then((data) => setMoments({videoId, search, results: data.results || []}))
            .catch((err) => {
                if (err.name === "AbortError") return;
                console.error("Failed to load the best moments:", err);
                setMoments({videoId, search, results: []});
            });
        return () => controller.abort();
    }, [videoId, search, apiUrl]);

    if (!videoId || !search) return {results: [], loading: false};
    const current = moments.videoId === videoId && moments.search === search;
    return {results: current ? moments.results : [], loading: !current};
}

/** The moment to go to from `keyframeId`: the one after it, or the first. Null without any. */
export function nextMoment(results, keyframeId, lastKeyframeId, back = false) {
    if (!results.length) return null;
    const at = (id) => results.findIndex((moment) => moment.keyframe_id === id);
    // Off the moments (A and D walk there) it carries on from the last one visited.
    const from = at(keyframeId) >= 0 ? at(keyframeId) : at(lastKeyframeId);
    if (from < 0) return results[back ? results.length - 1 : 0];
    return results[(from + (back ? -1 : 1) + results.length) % results.length];
}
