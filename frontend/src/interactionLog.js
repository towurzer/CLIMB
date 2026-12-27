import {useEffect, useRef} from "react";

// What the operator does, for the interaction log (backend/interactionLog.js, which also holds the
// list of actions). Searches and submissions are logged there, everything else is reported from here.

const SEND_EVERY_MS = 2000;
const TYPING_PAUSE_MS = 800;
const LOOK_EVERY_MS = 300;
const MAX_UNSENT = 1000; // while the backend is away
const MAX_AT_ONCE = 100; // a request stays below what the backend and `keepalive` take

let url = null;
let unsent = [];
let timer = null;

/** `details` are what the action needs: `value`, or `video_id` and `frame`. */
export function logAction(action, details = {}, at = Date.now()) {
    unsent.push({action, at, ...details});
    timer ??= setTimeout(send, SEND_EVERY_MS);
}

function send(pageCloses = false) {
    clearTimeout(timer);
    timer = null;
    if (!url || !unsent.length) return;
    const events = unsent.sort((a, b) => a.at - b.at).splice(0, MAX_AT_ONCE);
    fetch(url, {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({events}),
        keepalive: pageCloses,
    }).then(() => {
        if (unsent.length) timer ??= setTimeout(send, SEND_EVERY_MS);
    }).catch(() => {
        // They go with the next action
        unsent = [...events, ...unsent].slice(-MAX_UNSENT);
    });
}

const sendLast = () => send(true);

/** Which frame a result, scene or keyframe is. */
export const frameOf = (result) => ({video_id: result?.video_id, frame: result?.frame_number});

/** The same for a card on screen, read by watchScreen below. */
export const seenAs = (videoId, frame) => ({"data-seen": frame == null ? videoId : `${videoId},${frame}`});

/** Logs `value` whenever it changes, whatever changed it. */
export function useLoggedValue(action, value) {
    const last = useRef(value);
    useEffect(() => {
        if (last.current === value) return;
        last.current = value;
        logAction(action, {value: String(value)});
    }, [action, value]);
}

/** Logs a text once nobody has typed for a moment, with the time of the last key. */
export function useLoggedText(action, text) {
    const last = useRef(text);
    useEffect(() => {
        if (last.current === text) return;
        const at = Date.now();
        const id = setTimeout(() => {
            last.current = text;
            logAction(action, {value: text}, at);
        }, TYPING_PAUSE_MS);
        return () => clearTimeout(id);
    }, [action, text]);
}

// The scrolling places of the page and what looking at them is called
const PLACES = [
    [".results-panel:has(.result-card)", "results", ".result-card"],
    [".results-panel:has(.browse-card[data-keyframe-id])", "keyframes", ".browse-card"],
    [".results-panel:has(.browse-card:not([data-keyframe-id]))", "videos", ".browse-card"],
    [".shot-strip", "filmstrip", ".shot-thumb"],
    [".best-moments-grid", "moments", ".best-moment"],
];

// Its middle is in view
const isInView = (card, view) => {
    const box = card.getBoundingClientRect();
    const middle = {x: box.left + box.width / 2, y: box.top + box.height / 2};
    return middle.x > view.left && middle.x < view.right && middle.y > view.top && middle.y < view.bottom;
};

const framesOf = (card) =>
    [card, ...card.querySelectorAll("[data-seen]")].map((element) => element.dataset.seen).filter(Boolean);

/** What of `place` is on screen: {first, last} by position, `list` names what is scrolled, `seen` the frames. */
function look([selector, , cardSelector]) {
    const place = document.querySelector(selector);
    if (!place) return null;
    const view = place.getBoundingClientRect();
    const cards = [...place.querySelectorAll(cardSelector)];
    const first = cards.findIndex((card) => isInView(card, view));
    if (first < 0) return null;
    let last = first;
    while (last + 1 < cards.length && isInView(cards[last + 1], view)) last++;
    return {
        first: first + 1,
        last: last + 1,
        list: framesOf(cards[0])[0],
        seen: cards.slice(first, last + 1).flatMap(framesOf),
    };
}

// What is ranked is named by position, the keyframes of a video, which are in order, by frame
const rangeOf = (action, {first, last, seen}) => {
    if (action === "results" || action === "videos") return `${first}-${last}`;
    if (action === "moments") return `VId${seen[0].split(",")[0]}, best moments ${first}-${last}`;
    const [from, to] = [seen[0], seen[seen.length - 1]].map((frame) => `VId${frame.replace(",", ",FN")}`);
    return from === to ? from : `${from}-${to}`;
};

/** Logs which frames are on screen, each time that changes. */
function watchScreen() {
    const before = {};
    let looking = null;

    const lookAround = () => {
        looking = null;
        for (const place of PLACES) {
            const action = place[1];
            const now = look(place);
            const last = before[action];
            before[action] = now;
            if (!now || (last && last.seen.join() === now.seen.join())) continue;
            const isSameList = last && last.list === now.list && last.first !== now.first;
            const move = !isSameList ? "show" : now.first > last.first ? "scrollDown" : "scrollUp";
            logAction(action, {value: `${move} ${rangeOf(action, now)}`, seen: now.seen});
        }
    };
    const lookSoon = () => {
        looking ??= setTimeout(lookAround, LOOK_EVERY_MS);
    };

    const observer = new MutationObserver(lookSoon);
    observer.observe(document.querySelector(".main-content"), {childList: true, subtree: true});
    document.addEventListener("scroll", lookSoon, {capture: true, passive: true});
    window.addEventListener("resize", lookSoon);
    return () => {
        observer.disconnect();
        document.removeEventListener("scroll", lookSoon, {capture: true});
        window.removeEventListener("resize", lookSoon);
        clearTimeout(looking);
    };
}

/** Once, in App. */
export function useInteractionLog(apiUrl) {
    useEffect(() => {
        url = `${apiUrl}/climb/log`;
        window.addEventListener("pagehide", sendLast);
        const stopWatching = watchScreen();
        return () => {
            window.removeEventListener("pagehide", sendLast);
            stopWatching();
        };
    }, [apiUrl]);
}
