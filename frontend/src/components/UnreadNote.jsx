import {SIGNAL_LABELS} from "../sources";

const FIRST_WORDS = 6;

/** Where a search text got too long for a model, one line per model and stage of a sequence. */
function UnreadNote({unread}) {
    if (!unread?.length) return null;
    return (
        <div className="unread-note">
            {unread.map(({signal, stage, text}) => {
                const label = SIGNAL_LABELS[signal] || signal;
                const words = text.split(/\s+/);
                const start = words.slice(0, FIRST_WORDS).join(" ") + (words.length > FIRST_WORDS ? " ..." : "");
                return (
                    <div key={`${signal}-${stage}`} title={`${label} searched without: ${text}`}>
                        <b>Too long for {label}</b>{stage != null && ` in stage ${stage}`}. It did not read the
                        last {words.length === 1 ? "word" : `${words.length} words`}, from{" "}
                        <span className="unread-text">"{start}"</span> on. Put what you would see first.
                    </div>
                );
            })}
        </div>
    );
}

export default UnreadNote;
