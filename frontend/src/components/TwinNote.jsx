/** The other ids of the selected video, and the way to the same keyframe there. */
function TwinNote({twins, onOpen}) {
    if (!twins?.length) return null;
    return (
        <div className="twin-note" title="The same file has two ids in this dataset, and DRES may accept only one of them">
            Same video as {twins.join(", ")}. If DRES says wrong here, submit it there.
            {twins.map((id) => (
                <button key={id} type="button" onClick={() => onOpen(id)}>Go to {id}</button>
            ))}
        </div>
    );
}

export default TwinNote;
