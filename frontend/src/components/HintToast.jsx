import {useState} from "react";
import {hintLine} from "../hints";

/**
 * A teammate's hint (red) or AVS submission (green), bottom centre, with a frame around the whole screen. It stays
 * until it is opened, submitted or dismissed: someone deep in their own search has to decide to ignore it, not miss it.
 * Clicking anywhere but the buttons opens it; it stays in the inbox either way. Several at once are shown
 * one after the other.
 */
function HintToast({hint, pending = 1, onOpen, onSubmit, onDismiss}) {
    const [submittingId, setSubmittingId] = useState(null);
    if (!hint) return null;
    const kind = hint.result ? "submission" : "";
    const submitting = submittingId === hint.id;

    const submit = async (e) => {
        e.stopPropagation();
        setSubmittingId(hint.id);
        await onSubmit(hint);
        setSubmittingId(null);
    };

    return (
        <>
            <div className={`hint-frame ${kind}`} aria-hidden="true"/>
            <div className={`hint-toast ${kind}`} role="alertdialog" tabIndex={0}
                 onClick={() => onOpen(hint)}
                 onKeyDown={(e) => e.key === "Enter" && e.target === e.currentTarget && onOpen(hint)}>
                <div className="hint-toast-text">
                    <div className="hint-toast-title">
                        {hint.result ? "Submitted by your team" : "Hint from your team"}{pending > 1 ? ` (${pending} waiting)` : ""}
                    </div>
                    <div className="hint-toast-line">{hintLine(hint)}</div>
                    {hint.note && <div className="hint-toast-note">“{hint.note}”</div>}
                    <div className="hint-toast-action">Click to open</div>
                </div>
                {hint.result && (
                    <button
                        className="hint-toast-submit"
                        title="Submit this keyframe yourself, without opening it"
                        disabled={submitting}
                        // the cursor stays where it is, e.g. in the search bar
                        onMouseDown={(e) => e.preventDefault()}
                        onClick={submit}
                    >
                        {submitting ? "Submitting..." : "Submit"}
                    </button>
                )}
                <button
                    className="hint-toast-close"
                    title="Ignore this (it stays in the inbox)"
                    onClick={(e) => {
                        e.stopPropagation();
                        onDismiss(hint.id);
                    }}
                >
                    ×
                </button>
            </div>
        </>
    );
}

export default HintToast;
