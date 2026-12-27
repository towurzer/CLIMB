import {useState, useEffect, useRef} from "react";
import {describeDresResult, describeDresError, sameKeyframe} from "../dresSubmission";
import {MODIFIER_KEYS} from "../shortcuts";
import SubmitResult from "./SubmitResult";

const SUBMIT_MODES = {
    media: {
        path: "/climb/dres/submit/vqa",
        buttonLabel: "Submit image + text",
        confirmSuffix: "+ shot",
        confirmFirst: true,
    },
    text: {
        path: "/climb/dres/submit/vqa/text",
        buttonLabel: "Submit text only",
        confirmSuffix: "only",
        confirmFirst: false,
    },
};

// [confirm, cancel] in the order that keeps confirm under the submit button that was clicked
const orderConfirmRow = (mode, [confirmButton, cancelButton]) =>
    SUBMIT_MODES[mode].confirmFirst ? [confirmButton, cancelButton] : [cancelButton, confirmButton];

// startTimeMs/endTimeMs come from the keyframe time fields above the submit button,
// so a media submission carries exactly the time the user sees there (null while it does not parse)
function VqaAnswer({apiUrl, selectedResult, startTimeMs, endTimeMs, onSubmitted, datasetWarning}) {
    const [answer, setAnswer] = useState("");
    const [confirmMode, setConfirmMode] = useState(null);
    const [vqaStatus, setVqaStatus] = useState(null);
    const [vqaMessage, setVqaMessage] = useState(null);
    const confirmButton = useRef(null);
    // The selection when DRES answers, which may no longer be the one submitted from
    const selectedRef = useRef(selectedResult);

    // The submit button that opened this is gone, and the keyboard would be left with nothing.
    useEffect(() => {
        if (confirmMode) confirmButton.current?.focus();
    }, [confirmMode]);

    // Tab goes round the field and the buttons. While "Yes, submit" is up, only Enter and Tab keep it.
    const handleKeyDown = (e) => {
        if (e.key === "Tab") {
            e.preventDefault();
            const stops = [...e.currentTarget.querySelectorAll("input, button:not(:disabled)")];
            const at = stops.indexOf(document.activeElement);
            stops[(at + (e.shiftKey ? -1 : 1) + stops.length) % stops.length]?.focus();
        } else if (confirmMode && e.key !== "Enter" && !MODIFIER_KEYS.has(e.key.toLowerCase())) {
            setConfirmMode(null);
            // Ends here: the focused button is about to go, App would no longer see this as ours
            // and deselect, which clears the answer.
            if (e.key === "Escape") e.stopPropagation();
        }
    };

    useEffect(() => {
        selectedRef.current = selectedResult;
        setAnswer("");
        setConfirmMode(null);
        setVqaStatus(null);
        setVqaMessage(null);
    }, [selectedResult]);

    // Auto-fill shot info when selection changes
    const shotInfo = selectedResult
        ? `${selectedResult.video_id} / scene ${selectedResult.scene_id}`
        : "No shot selected";

    const submitText = answer.trim();
    const canSubmit = Boolean(submitText && selectedResult);
    // text only never carries a time, so only the media submission cares about a broken timecode
    const canSubmitMedia = canSubmit && startTimeMs != null && endTimeMs != null;

    // Submit answer to DRES, either with or without the selected shot
    const handleVqaSubmit = async (mode) => {
        if (!canSubmit) return;
        if (mode === "media" && !canSubmitMedia) return;
        setVqaStatus("submitting");
        setConfirmMode(null);
        setVqaMessage(null);
        const submittedFrom = selectedResult;
        // Another keyframe selected in the meantime: the answer goes to the submission log only
        const show = (state, message) => {
            if (!sameKeyframe(selectedRef.current, submittedFrom)) return;
            setVqaStatus(state);
            setVqaMessage(message);
        };

        const body = mode === "text"
            ? {text_answer: submitText}
            : {
                text_answer: submitText,
                video_id: selectedResult?.video_id || null,
                start_time_ms: startTimeMs ?? null,
                end_time_ms: endTimeMs ?? null,
            };

        try {
            const res = await fetch(`${apiUrl}${SUBMIT_MODES[mode].path}`, {
                method: "POST",
                headers: {"Content-Type": "application/json"},
                body: JSON.stringify(body),
            });
            const data = await res.json();

            const {state, message} = res.ok
                ? describeDresResult(data)
                : describeDresError(data, "DRES VQA Submission failed");

            show(state, message);
            if (onSubmitted) onSubmitted(submitText, state, mode, data.verdict_id);
        } catch (err) {
            console.error("VQA submit failed:", err);
            const {state, message} = describeDresError(
                null,
                `DRES VQA Submission failed: ${err.message || "Please check DRES connection."}`
            );
            show(state, message);
            if (onSubmitted) onSubmitted(submitText, state, mode);
        }
    };

    // A submit button per mode, both need an answer and a selected shot
    const renderSubmitButton = (mode) => (
        <button
            key={mode}
            className={`vqa-submit-btn ${vqaStatus || ""}`}
            onClick={() => {
                if (mode === "media" && !canSubmitMedia) return;
                if (!vqaStatus || vqaStatus === "error") setConfirmMode(mode);
            }}
            disabled={(mode === "media" ? !canSubmitMedia : !canSubmit) || vqaStatus === "submitting" || vqaStatus === "success"}
        >
            {vqaStatus === "submitting"
                ? "Submitting..."
                : vqaStatus === "success"
                    ? "Submitted!"
                    : vqaStatus === "error"
                        ? "Error - try again?"
                        : SUBMIT_MODES[mode].buttonLabel}
        </button>
    );

    return (
        <div className="vqa-section" onKeyDown={handleKeyDown}>
            <div className="vqa-label">VQA</div>

            {/* Shot reference - auto-filled */}
            <div className="vqa-shot-info">
                <span className="vqa-field-label">Keyframe:</span>
                <span className={`vqa-shot-id ${selectedResult ? "" : "empty"}`}>
                    {shotInfo}
                </span>
            </div>

            {/* Answer field - the text submitted to DRES */}
            <div className="vqa-field-label">VQA-Answer:</div>
            <div className="vqa-input-row">
                <input
                    type="text"
                    className="vqa-input"
                    placeholder="Enter the answer to submit with the selected scene..."
                    value={answer}
                    onChange={(e) => {
                        setAnswer(e.target.value);
                        setConfirmMode(null);
                        setVqaStatus(null);
                        setVqaMessage(null);
                    }}
                    disabled={vqaStatus === "submitting"}
                />
            </div>

            {/* text only names no video */}
            {confirmMode === "media" && datasetWarning && (
                <div className="duplicate-warning">{datasetWarning}</div>
            )}

            {/* Submit to DRES */}
            {!confirmMode ? (
                <div className="confirm-row">
                    {renderSubmitButton("media")}
                    {renderSubmitButton("text")}
                </div>
            ) : (
                <div className="confirm-row">
                    {orderConfirmRow(confirmMode, [
                        <button key="confirm" ref={confirmButton} className="vqa-submit-btn confirm"
                                onClick={() => handleVqaSubmit(confirmMode)}>
                            {`Yes, submit "${submitText}" ${SUBMIT_MODES[confirmMode].confirmSuffix}`}
                        </button>,
                        <button key="cancel" className="vqa-submit-btn cancel"
                                onClick={() => setConfirmMode(null)}>
                            Cancel
                        </button>,
                    ])}
                </div>
            )}

            <SubmitResult status={vqaStatus} message={vqaMessage}/>
        </div>
    );
}

export default VqaAnswer;
