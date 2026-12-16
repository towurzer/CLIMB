// What DRES answered: the verdict on the first line, everything else underneath.
function SubmitResult({status, message}) {
    if (!status || !message) return null;
    return (
        <div className={`submit-result-box ${status}`}>
            <div className="submit-result-headline">{message.headline}</div>
            {message.info && (
                <>
                    <div>Info:</div>
                    <div className="submit-result-info">{message.info}</div>
                </>
            )}
        </div>
    );
}

export default SubmitResult;
