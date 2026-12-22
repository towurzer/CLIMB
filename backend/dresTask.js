/**
 * The task running on DRES, reduced to what the search needs: dataset, task type and its text. DRES has no field for the collection a task is from, only names such as
 * "__vbs27-lhe-kist-TEST01" in the evaluation "kist-lhe-test".
 */
const DATASETS = ["V3C", "MVK", "LHE"];

// Task groups on the VBS server contain zero-width spaces.
const wordsOf = (name) => String(name || "")
    .replace(/[\u200B-\u200D\u2060\uFEFF]/g, "")
    .toUpperCase()
    .split(/[^A-Z0-9]+/);

/** The first of the names that contains exactly one dataset decides; null if none does. */
const datasetOf = (...names) => {
    for (const name of names) {
        const words = wordsOf(name);
        const found = DATASETS.filter((dataset) => words.includes(dataset));
        if (found.length === 1) return found[0];
    }
    return null;
};

/** "avs", "qa", "kisv" (shows a video), "kist" (shows text), or null. */
const kindOf = (...names) => {
    for (const name of names) {
        const words = wordsOf(name);
        if (words.includes("AVS")) return "avs";
        if (words.includes("QA") || words.includes("VQA")) return "qa";
        if (words.includes("KISV") || (words.includes("KIS") && words.includes("VISUAL"))) return "kisv";
        if (words.includes("KIST") || words.includes("KIS")) return "kist";
    }
    return null;
};

/** The texts, each with the second it is shown at. Videos are dropped. */
const textHintsOf = (hint) => (hint?.sequence || [])
    .filter((element) => element.contentType === "TEXT" && element.content?.trim())
    .map((element) => ({offset: element.offset || 0, text: element.content.replace(/\s+/g, " ").trim()}))
    .sort((a, b) => a.offset - b.offset);

/** The last text up to that second. Each one repeats the ones before it. */
const latestText = (hints, elapsedSeconds) =>
    hints.filter((hint) => hint.offset <= elapsedSeconds).at(-1)?.text || "";

module.exports = {datasetOf, kindOf, textHintsOf, latestText};
