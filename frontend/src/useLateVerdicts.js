import {useEffect, useRef} from "react";

const POLL_MS = 4000;

/**
 * Asks the backend what became of the submissions DRES had not judged yet, as long as there are any.
 * `onVerdict(submission, verdict)` is called once for each, with null when it will stay unknown.
 */
export function useLateVerdicts(apiUrl, submissions, onVerdict) {
    const open = submissions.filter((sub) => sub.status === "pending" && sub.verdict_id);
    const latest = useRef({open, onVerdict});
    latest.current = {open, onVerdict};

    useEffect(() => {
        if (!open.length) return;
        const poll = async () => {
            // One submitted while this request is under way may be missing in its answer
            const asked = latest.current.open;
            const res = await fetch(`${apiUrl}/climb/dres/verdicts`);
            if (!res.ok) return;
            const {waiting, verdicts} = await res.json();
            const stillOpen = new Set(latest.current.open.map((sub) => sub.verdict_id));
            for (const sub of asked) {
                if (!stillOpen.has(sub.verdict_id) || waiting.includes(sub.verdict_id)) continue;
                latest.current.onVerdict(sub, verdicts[sub.verdict_id] || null);
            }
        };
        const id = setInterval(() => poll().catch(() => {}), POLL_MS);
        return () => clearInterval(id);
    }, [apiUrl, open.length > 0]);
}
