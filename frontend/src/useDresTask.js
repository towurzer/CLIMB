import {useEffect, useState} from "react";

const POLL_MS = 2000;

/** The task running on DRES: {id, name, dataset, kind, text, time_elapsed, time_left}, null between tasks. */
export function useDresTask(apiUrl, connected) {
    const [current, setCurrent] = useState({task: null, error: null});

    useEffect(() => {
        if (!connected) {
            setCurrent({task: null, error: null});
            return;
        }
        let stopped = false;
        let timer = null;
        // One request after the other, so a slow DRES never has two waiting
        const poll = async () => {
            try {
                const res = await fetch(`${apiUrl}/climb/dres/task`);
                const data = await res.json();
                if (stopped) return;
                if (res.ok) setCurrent({task: data.task, error: data.connected ? null : "Not logged in to DRES"});
                else setCurrent((last) => ({...last, error: data.error}));
            } catch {
                if (!stopped) setCurrent((last) => ({...last, error: "Backend unreachable"}));
            }
            if (!stopped) timer = setTimeout(poll, POLL_MS);
        };
        poll();
        return () => {
            stopped = true;
            clearTimeout(timer);
        };
    }, [apiUrl, connected]);

    return current;
}
