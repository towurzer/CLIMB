import {useCallback, useEffect, useRef, useState} from "react";
import {ALL_SOURCE_KEYS, sourcesForTaskText, startingSources} from "./sources";
import {logAction} from "./interactionLog";

const AUTO_KEY = "climb-ai-picks";
const SHOWN_KEY = "climb-ai-picks-shown";
const POLL_MS = 1000;
const RETRY_MS = 5000;

export const SHOWN_CHOICES = [3, 5, 10, 20];
// From here on a pick is highlighted. Below it, it is wrong far more often than right.
export const SURE = 50;

// Many V3C tasks are found within the first minute, and a check saved is a part of the limit of the AI's plan saved. LHE and
// MVK start at once.
const WAIT_SECONDS = {LHE: 0, MVK: 0};
const waitFor = (dataset) => WAIT_SECONDS[dataset] ?? 60;

// Shorter texts gain nothing from a check (EXPERIMENTS.md, 2026-12-28), they only run when asked for.
const MIN_WORDS = 15;

/** What is described: an excluded video is no part of it. */
export const describedIn = (query) => query.replace(/(^|\s)-video:\S+/g, " ").replace(/\s+/g, " ").trim();

const wordsOf = (text) => text.toLowerCase().match(/[\p{L}\p{N}]+/gu) ?? [];

/**
 * Whether a search is worth a check of its own: a description, and not the last one checked with words taken out.
 * DRES shows a text in parts, each with more words than the one before, so those are.
 */
export function wantsCheck(text, lastChecked) {
    const words = wordsOf(text);
    if (words.length < MIN_WORDS) return false;
    const known = new Set(wordsOf(lastChecked));
    return words.some((word) => !known.has(word));
}

export const isRunning = (run) => Boolean(run) && !["done", "failed", "stopped"].includes(run.state);

const NOTHING = {text: "", collection: ""};

const post = (url, body) => fetch(url, {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(body ?? {}),
});

/**
 * What the AI picked out of the results for a description (backend/aiPicks.js). A text search that describes a scene
 * starts it, unless `auto` is off; `check` does for any text. DRES does not hand out the text of a running task, so it
 * is the search that brings it. `search` is {text, collection}, null when there is nothing to check, and `task` the
 * task on DRES, null without one.
 */
export function useAiPicks(apiUrl, search, task) {
    const [enabled, setEnabled] = useState(false);
    const [auto, setAuto] = useState(() => localStorage.getItem(AUTO_KEY) !== "off");
    const [shown, setShown] = useState(() => {
        const saved = Number(localStorage.getItem(SHOWN_KEY));
        return SHOWN_CHOICES.includes(saved) ? saved : 10;
    });
    const [run, setRun] = useState(null);
    // {text, collection, at}: a check that starts at `at`. Other searches in the meantime leave it alone.
    const [waiting, setWaiting] = useState(null);
    const last = useRef(NOTHING); // the last text that was checked or waits for it, and its dataset
    const onScreen = useRef("");
    useEffect(() => {
        onScreen.current = search?.text ?? "";
    }, [search]);
    const earlier = useRef(""); // what was searched for when the task began, so for the one before it
    const runRef = useRef(null);
    const asked = useRef(0); // an answer to an older request than this one is dropped

    const show = useCallback((next) => {
        runRef.current = next;
        setRun(next);
    }, []);

    useEffect(() => {
        let timer = null;
        const load = () => fetch(`${apiUrl}/climb/ai-picks`)
            .then((res) => res.json())
            .then((data) => setEnabled(Boolean(data.enabled)))
            .catch(() => {
                timer = setTimeout(load, RETRY_MS); // the page can be there before the backend
            });
        load();
        return () => clearTimeout(timer);
    }, [apiUrl]);

    const check = useCallback(async (text, collection) => {
        setWaiting(null);
        last.current = {text, collection};
        const request = ++asked.current;
        const sources = sourcesForTaskText(startingSources(collection, "kis", ALL_SOURCE_KEYS));
        try {
            const res = await post(`${apiUrl}/climb/ai-picks`, {text, collection, sources});
            const data = await res.json();
            if (request !== asked.current) return;
            show(res.ok ? data : {state: "failed", error: data.error, picks: []});
        } catch {
            if (request === asked.current) show({state: "failed", error: "Backend unreachable", picks: []});
        }
    }, [apiUrl, show]);

    const stop = useCallback(() => {
        setWaiting(null);
        asked.current += 1;
        const current = runRef.current;
        if (!isRunning(current)) return;
        show({...current, state: "stopped"});
        post(`${apiUrl}/climb/ai-picks/${current.id}/stop`).catch(() => {
        });
    }, [apiUrl, show]);

    // How far it is
    const running = isRunning(run);
    useEffect(() => {
        if (!running) return;
        const id = run.id;
        let timer = null, ended = false;
        const poll = async () => {
            try {
                const res = await fetch(`${apiUrl}/climb/ai-picks/${id}`);
                if (ended) return;
                if (res.ok) show(await res.json());
                else if (res.status === 404) show({state: "failed", error: "The backend was restarted", picks: []});
            } catch {
                // the backend is away for a moment
            }
            if (!ended) timer = setTimeout(poll, POLL_MS);
        };
        timer = setTimeout(poll, POLL_MS);
        return () => {
            ended = true;
            clearTimeout(timer);
        };
    }, [apiUrl, running, run?.id, show]);

    const state = run?.state;
    useEffect(() => {
        if (!state || !["done", "failed", "stopped"].includes(state)) return;
        const picks = runRef.current.picks;
        logAction("aiPicks", {value: state === "done" ? `${picks.length} picks, best ${picks[0]?.certainty ?? 0}%` : state});
    }, [state, run?.id]);

    // The picks go when the next task starts, and nothing is checked for one that is over
    const lastTask = useRef(null); // kept between tasks
    const taskId = task?.id ?? null;
    useEffect(() => {
        const another = lastTask.current !== null && lastTask.current !== taskId;
        if (another) stop();
        if (!taskId) return;
        lastTask.current = taskId;
        if (!another) return;
        show(null);
        last.current = NOTHING;
        earlier.current = onScreen.current;
    }, [taskId, stop, show]);

    // A question or a video is not described by what is searched for
    const text = !task?.kind || task.kind === "kist" ? search?.text ?? "" : "";
    const collection = search?.collection ?? "";
    useEffect(() => {
        if (text && text === earlier.current) return;
        const known = last.current.collection === collection ? last.current.text : "";
        if (!enabled || !auto || !wantsCheck(text, known)) return;
        last.current = {text, collection};
        const wait = Math.max(waitFor(collection) - (task?.time_elapsed ?? 0), 0) * 1000;
        if (wait) setWaiting({text, collection, at: Date.now() + wait});
        else check(text, collection);
        // The elapsed time counts from when it was searched
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [enabled, auto, text, collection, check]);

    useEffect(() => {
        if (!waiting) return;
        const timer = setTimeout(() => check(waiting.text, waiting.collection), waiting.at - Date.now());
        return () => clearTimeout(timer);
    }, [waiting, check]);

    const toggleAuto = useCallback(() => {
        localStorage.setItem(AUTO_KEY, auto ? "off" : "on");
        logAction("aiPicks", {value: auto ? "off" : "on"});
        if (auto) stop();
        last.current = NOTHING;
        earlier.current = "";
        setAuto(!auto);
    }, [auto, stop]);

    const changeShown = useCallback((count) => {
        localStorage.setItem(SHOWN_KEY, String(count));
        setShown(count);
    }, []);

    return {
        enabled, auto, toggleAuto, shown, changeShown, run, startsAt: waiting?.at ?? null, check, stop,
        checkNow: () => waiting && check(waiting.text, waiting.collection)
    };
}
