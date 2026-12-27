/**
 * Scrolls `container`, and nothing around it, until `element` is in its middle or, with "nearest",
 * just in view. scrollIntoView moves every scrollable parent, and the sidebar with it.
 */
export function scrollWithin(container, element, where = "center") {
    if (!container || !element) return;
    const outer = container.getBoundingClientRect();
    const inner = element.getBoundingClientRect();
    const middle = (from, size, outerFrom, outerSize) => from + size / 2 - outerFrom - outerSize / 2;
    const nearest = (from, size, outerFrom, outerSize) =>
        Math.min(0, from - outerFrom) || Math.max(0, from + size - outerFrom - outerSize);
    const by = where === "center" ? middle : nearest;
    const left = by(inner.left, inner.width, outer.left, outer.width);
    const top = by(inner.top, inner.height, outer.top, outer.height);
    // From one end of an LHE filmstrip to the other the animation takes about two seconds.
    const isFar = Math.abs(left) > 2 * outer.width || Math.abs(top) > 2 * outer.height;
    // From where it is now, also in the middle of the last scroll
    container.scrollTo({
        left: container.scrollLeft + left,
        top: container.scrollTop + top,
        behavior: isFar ? "auto" : "smooth",
    });
}
