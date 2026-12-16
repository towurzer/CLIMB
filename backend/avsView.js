const avsClient = require('./avsSessionClient');
const teamClient = require('./teamClient');

// The name this backend's submissions are recorded under
const me = () => teamClient.currentUser() || avsClient.defaultUser;

// A session service from before `submissions` only knows one user per scene.
const submissionsOf = (scene) => scene.submissions || [{user: scene.user ?? null, status: scene.status}];

/**
 * A session's scenes, split into this operator's submissions and the teammates'. DRES scores every
 * user on their own, so a teammate's hit still has to be submitted here. Rejected submissions
 * (WRONG, UNDECIDABLE) are in neither. For MVK a video is one clip, not the whole dive.
 *
 * Returns {scenes: Set, videos: Set, teamHits: Map<video_id, Map<user, status>>}. teamHits leaves
 * out the videos this operator has submitted too.
 */
function splitByUser(scenes, user = me()) {
    const own = {scenes: new Set(), videos: new Set()};
    const teamHits = new Map();
    for (const scene of scenes) {
        for (const submission of submissionsOf(scene)) {
            if (!avsClient.holdsVideo(submission.status)) continue;
            if (submission.user === user) {
                own.scenes.add(scene.scene_id);
                own.videos.add(scene.video_id);
                continue;
            }
            if (!teamHits.has(scene.video_id)) teamHits.set(scene.video_id, new Map());
            const users = teamHits.get(scene.video_id);
            if (users.get(submission.user) !== "CORRECT") users.set(submission.user, submission.status);
        }
    }
    for (const video of own.videos) teamHits.delete(video);
    return {...own, teamHits};
}

/** A session snapshot as the frontend gets it. */
function forFrontend(snapshot) {
    const {scenes, videos, teamHits} = splitByUser(snapshot.scenes);
    return {
        ...snapshot,
        mine: {scenes: [...scenes], videos: [...videos]},
        teamHits: Object.fromEntries([...teamHits].map(([video, users]) =>
            [video, [...users].map(([user, status]) => ({user, status}))]))
    };
}

/**
 * Drop what the session says not to submit again.
 *
 * mode "hide": every scene somebody in the session submitted.
 * mode "highlight": every video this operator submitted. The teammates' stay.
 *
 * Reads the local mirror and nothing else, meaning this is synchronous,
 * no network, no awaiting, the mirror gets pulled not asked every query.
 */
function filterResults(results, code, mode) {
    const session = avsClient.getMirror(code);
    if (!session) return results;
    if (mode === "highlight") {
        const {videos} = splitByUser(session.scenes.values());
        return results.filter((r) => !videos.has(r.video_id));
    }
    return results.filter((r) => {
        const scene = session.scenes.get(avsClient.sceneKey(r.scene_id));
        return !(scene && avsClient.holdsVideo(scene.status));
    });
}

/** Whether anyone in the session already has a submission on this video that was not rejected. */
function isVideoHeld(code, videoId) {
    const session = avsClient.getMirror(code);
    if (!session) return false;
    return [...session.scenes.values()].some((scene) => scene.video_id === videoId &&
        submissionsOf(scene).some((submission) => avsClient.holdsVideo(submission.status)));
}

module.exports = {forFrontend, filterResults, isVideoHeld};
