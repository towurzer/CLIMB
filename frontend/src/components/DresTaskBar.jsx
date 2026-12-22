const KINDS = {kist: "KIS text", kisv: "KIS video", avs: "AVS", qa: "Question"};

const clock = (seconds) =>
    `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, "0")}`;

// The task running on DRES and the text it has shown so far
function DresTaskBar({task, error, autoFill, onToggleAutoFill, onUse}) {
    return (
        <div className="dres-task-bar">
            {task ? (
                <>
                    <strong title={task.name}>{KINDS[task.kind] || "Task"}</strong>
                    <span className={task.dataset ? "" : "dres-task-warning"}>
                        {task.dataset || "dataset not named, pick it yourself"}
                    </span>
                    {/* the test tasks run for days */}
                    {task.time_left < 3600 && <span>{clock(task.time_left)}</span>}
                    <span className="dres-task-text" title={task.text}>
                        {task.text || (task.kind === "kisv" ? "Watch the video on DRES" : "No text yet")}
                    </span>
                    {task.text && (
                        <button className="avs-session-btn" onClick={() => onUse(task)}
                                title="Put this text into the search bar and pick the task's dataset; Tab Tab from outside the search bar also searches">
                            Use as query
                        </button>
                    )}
                </>
            ) : (
                <span className="dres-task-text">No task running</span>
            )}
            {error && <span className="dres-task-warning">DRES: {error}</span>}
            <button className="avs-session-btn ghost" onClick={onToggleAutoFill}
                    title="On: a new task clears the last results, picks its dataset and KIS / AVS, and fills in its text">
                Auto-fill: {autoFill ? "on" : "off"}
            </button>
        </div>
    );
}

export default DresTaskBar;
