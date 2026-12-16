import {sceneKey} from "./sceneKey";

const EMPTY_SET = new Set();
const EMPTY_MAP = new Map();

/** Submissions DRES did not reject: correct, or not judged yet. */
export const avsHolds = (verdict) => verdict === "CORRECT" || verdict === "INDETERMINATE";

/** What an AVS session says, for both modes. See `marksFor`. */
export const EMPTY_AVS_VIEW = {
    scenes: EMPTY_SET, // sceneKeys submitted by anyone
    videos: EMPTY_SET, // videos submitted by anyone
    myScenes: EMPTY_SET,
    myVideos: EMPTY_SET,
    teamHits: EMPTY_MAP, // video_id -> [{user, status}], without my own videos
};

export const avsViewOf = (session) => ({
    scenes: new Set((session.scenes || []).filter((s) => avsHolds(s.status)).map((s) => sceneKey(s.scene_id))),
    videos: new Set(session.coveredVideos || []),
    myScenes: new Set((session.mine?.scenes || []).map(sceneKey)),
    myVideos: new Set(session.mine?.videos || []),
    teamHits: new Map(Object.entries(session.teamHits || {})),
});

/** The view with a submission of mine added, ahead of the next poll. */
export const withMySubmission = (view, {scene_id, video_id}) => {
    const teamHits = new Map(view.teamHits);
    teamHits.delete(video_id);
    return {
        scenes: new Set(view.scenes).add(sceneKey(scene_id)),
        videos: new Set(view.videos).add(video_id),
        myScenes: new Set(view.myScenes).add(sceneKey(scene_id)),
        myVideos: new Set(view.myVideos).add(video_id),
        teamHits,
    };
};

/**
 * What to do with the results.
 *
 * "highlight": DRES scores every user on their own and ignores a second submission to the same
 * video. So a video I submitted is hidden, and one a teammate submitted is highlighted.
 * "hide": scenes anyone submitted are hidden, the rest of their videos is dimmed.
 */
export const marksFor = (view, mode) => (mode === "highlight"
    ? {submittedScenes: view.myScenes, coveredVideos: view.myVideos, hiddenVideos: view.myVideos, teamHits: view.teamHits, scenes: view.scenes}
    : {submittedScenes: view.scenes, coveredVideos: view.videos, hiddenVideos: EMPTY_SET, teamHits: EMPTY_MAP, scenes: view.scenes});

export const NO_MARKS = marksFor(EMPTY_AVS_VIEW, "hide");

export const isHidden = (marks, result) =>
    marks.submittedScenes.has(sceneKey(result.scene_id)) || marks.hiddenVideos.has(result.video_id);

/** Inside a video a teammate submitted and I have not: is this the scene they submitted? */
export const isTeamScene = (marks, videoId, sceneId) =>
    marks.teamHits.has(videoId) && marks.scenes.has(sceneKey(sceneId));
