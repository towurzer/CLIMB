"""
Turns a search box string into a structured query.

The important part is what goes to the *lexical* retriever. Handing it the whole sentence does not
work: `websearch_to_tsquery` builds a conjunction of every word, so "a man walks past a bakery with
a sign reading Boulangerie Dupont" becomes twelve ANDed terms and matches nothing at all -- not
even a sign that literally reads BOULANGERIE DUPONT. Measured, not theorised.

So free text is reduced to its distinctive tokens and ORed. Capitalised words in the middle of a
sentence are treated as the distinctive ones when present, because that is what a proper noun looks
like and proper nouns are exactly what OCR contributes that nothing else can.

Syntax:
    plain words              every retriever
    text:"..." / text:...    on-screen text, as a phrase (repeatable)
    textfilter:"..."         only videos showing that text, without ranking by it; one word unless
                             quoted
    said:"..." / said:...    transcripts, as a phrase (repeatable); spoken: is the same
    tag:bmx / tag:"a b"      the uploader's tags (V3C); one word unless quoted
    video:00191              only this video (repeatable: any of them)
    -video:00191             exclude a video (repeatable)
    A >> B                   A, then B within the default window, in the same video
    A >>(d120) B             the same, with a 120 second window

text:, textfilter:, said: and tag: are requirements at video level: `said:"hello darling" text:"they kissed"`
finds the videos where both hold, each possibly in a different scene, and ranks only within those.
Plain words rank and never exclude anything. video: and -video: take a clip id or a whole MVK
recording (`Ambon_Apr2012`); the engine resolves which.

The quotes are optional: the colon is what makes it an operator. Unquoted, the phrase runs to the
end of the stage or to the next operator, so `said: after the earthquake` is the whole sentence and
`text:BANK said:we are live` is two phrases. Quotes are still the way to put a phrase and free text
on the *same* stage -- `text:"Dupont" a man walks past` searches for both, where `text:Dupont a man
walks past` is one long phrase. Typing an operator and getting a free-text search instead was a
silent failure: the word `said` went to the lexical retriever, at four times the weight of the
visual one, and hunted for signs reading "said".

`>>` chains: `A >> B >> C` is three stages and two independent windows. Each stage is a complete
query in its own right -- `text:"Boulangerie" >> a dog runs past` is a legal sequence -- because a
stage is scored by the full fused search, not by the visual retriever alone.
"""

import re
from dataclasses import dataclass, field

# Where an unquoted phrase has to stop: the next operator, or the end of the stage. `>>` never
# appears here because stages are split before parse() sees them.
_NEXT_OPERATOR = r'(?=\s+(?:text:|textfilter:|said:|spoken:|tag:|video:|-video:|--exclude:)|$)'


def _phrase_prefix(keyword: str):
    """
    `keyword:"a phrase"` or the bare `keyword:a phrase`.

    The quoted branch is first and deliberately carries no terminator: it already knows where it
    ends, so `text:"Dupont" a man walks past` leaves the rest as free text. The bare branch cannot
    contain a quote, which is what keeps the two from fighting over the same string.
    """
    return re.compile(rf'\b{keyword}:\s*(?:"([^"]*)"|([^"]*?){_NEXT_OPERATOR})', re.I)


TEXT_PREFIX = _phrase_prefix("text")
SAID_PREFIX = _phrase_prefix("(?:said|spoken)")
# Tags and text filters are a word or a quoted phrase, never "the rest of the stage": `tag:bmx a rider jumps` is a
# tag and a description, not a tag nobody has.
TAG_PREFIX = re.compile(r'\btag:\s*(?:"([^"]*)"|([^\s"]+))', re.I)
TEXT_FILTER_PREFIX = re.compile(r'\btextfilter:\s*(?:"([^"]*)"|([^\s"]+))', re.I)
VIDEO_ID = r'([A-Za-z0-9_-]+)'
EXCLUDE_PREFIX = re.compile(rf'-video:{VIDEO_ID}')
# After the exclusions are gone, or `-video:` would read as `video:`.
ONLY_PREFIX = re.compile(rf'(?<![\w-])video:{VIDEO_ID}', re.I)
# Legacy syntax the frontend used to append (it writes `-video:` now); kept so an old client does not
# silently search for it.
#
# The list is comma separated *with spaces*: `--exclude: 00083, 00140, 00004`.
LEGACY_EXCLUDE = re.compile(r'--exclude:\s*([A-Za-z0-9_]*(?:\s*,\s*[A-Za-z0-9_]+)*)')

WORD = re.compile(r"[^\W\d_]+|\d+", re.UNICODE)

TEMPORAL_SEPARATOR = ">>"
# The window annotating a separator: (d120), (120), (d120s), (d500ms). A bare number is seconds,
# which is the unit anyone typing a VBS hint is thinking in.
TEMPORAL_DELTA = re.compile(r"\s*\(\s*d?\s*(\d+)\s*(ms|s)?\s*\)")

STOPWORDS = {
    "a", "an", "the", "and", "or", "of", "in", "on", "at", "to", "for", "with", "by", "from",
    "is", "are", "was", "were", "be", "been", "being", "as", "that", "this", "these", "those",
    "it", "its", "he", "she", "they", "them", "his", "her", "their", "there", "here",
    "some", "someone", "somebody", "something", "person", "people", "man", "woman", "men", "women",
    "shows", "showing", "shown", "seen", "sees", "video", "shot", "scene", "frame", "clip",
    "while", "during", "then", "into", "onto", "over", "under", "near", "next", "past", "up",
    "down", "out", "off", "about", "very", "more", "most", "also", "not", "no",
}

MIN_TOKEN_LENGTH = 3

# What stands between two words when the second one starts a sentence.
SENTENCE_END = re.compile(r"""[.!?…]["'”’)\]]*\s|\n""")
# Their full stop does not end a sentence: "Dr. Oetker". Nor does an initial's, "J. Smith".
ABBREVIATIONS = {"dr", "mr", "mrs", "ms", "prof", "st", "mt", "vs"}


@dataclass
class ParsedQuery:
    raw: str
    free_text: str = ""
    ocr_phrases: list = field(default_factory=list)
    asr_phrases: list = field(default_factory=list)
    tags: list = field(default_factory=list)
    # On-screen text a video must have, which no retriever ranks by
    ocr_filters: list = field(default_factory=list)
    only_videos: list = field(default_factory=list)
    exclude_videos: list = field(default_factory=list)

    @property
    def has_free_text(self) -> bool:
        return bool(self.free_text.strip())

    @property
    def has_filters(self) -> bool:
        """Anything that narrows which videos may answer, as opposed to how they rank."""
        return bool(self.ocr_phrases or self.ocr_filters or self.asr_phrases or self.tags)

    @property
    def targeted(self) -> bool:
        """True when the user asked for one specific retriever rather than a general search."""
        return bool(self.ocr_phrases or self.asr_phrases) and not self.has_free_text

    @property
    def has_content(self) -> bool:
        """False when nothing here would run a retriever or filter, only exclusions or nothing."""
        return bool(self.has_free_text or self.has_filters)


@dataclass
class TemporalQuery:
    """
    One or more stages that must occur in this order, in the same video.

    A plain query is the single-stage case, so the engine has one code path to parse and only
    branches on `is_temporal`.
    """
    raw: str
    stages: list = field(default_factory=list)
    # One window per gap, so len(gaps_ms) == len(stages) - 1.
    gaps_ms: list = field(default_factory=list)
    # Global: an exclusion written on any stage excludes the video from all of them, and a
    # `video:` on any stage restricts all of them (a chain lives in one video anyway).
    exclude_videos: list = field(default_factory=list)
    only_videos: list = field(default_factory=list)

    @property
    def is_temporal(self) -> bool:
        return len(self.stages) > 1


def distinctive_tokens(text: str) -> list:
    """
    The words worth handing to a lexical index.

    Prefers mid-sentence capitalised words when there are any -- in "a man walks past a bakery
    with a sign reading Boulangerie Dupont" that is exactly {Boulangerie, Dupont}, which is the
    part OCR can actually match. Falls back to all content words when the query is lowercase.
    """
    return ocr_terms(text)[0]


def ocr_terms(text: str) -> tuple:
    """
    (distinctive_tokens(text), named): named is True when the tokens are mid-sentence capitalised
    words and False for the all-content-words fallback. The engine weights the two differently
    (RRF_WEIGHT_OCR vs RRF_WEIGHT_OCR_LOWERCASE).
    """
    words = WORD.findall(text)
    if not words:
        return [], False

    proper = [w for w in _mid_sentence(text) if w[:1].isupper() and w.lower() not in STOPWORDS]
    if proper:
        return _dedupe(w.lower() for w in proper), True

    return _dedupe(w.lower() for w in words
                   if len(w) >= MIN_TOKEN_LENGTH and w.lower() not in STOPWORDS), False


def _mid_sentence(text: str) -> list:
    """The words that do not start a sentence, where a capital letter would mean nothing."""
    words = list(WORD.finditer(text))
    kept = []
    for previous, word in zip(words, words[1:]):
        abbreviated = len(previous[0]) == 1 or previous[0].lower() in ABBREVIATIONS
        between = text[previous.end():word.start()]
        if not SENTENCE_END.search(between) or (abbreviated and between.startswith(".")):
            kept.append(word[0])
    return kept


# Tags run up to four words ("of monsters and men"), and 30% of the local V3C tags have more than one.
TAG_TERM_MAX_WORDS = 4


def tag_terms(text: str) -> list:
    """
    The pieces of a query that could be a V3C tag: every content word, and every run of two to
    four words. A word also comes with and without a trailing s, since tags are as often "bikes" as
    "bike". The database turns each into the same key it made of the tags (migration 012), so the
    spacing and accents here do not matter.
    """
    words = [w.lower() for w in WORD.findall(text)]
    terms = []
    for i, word in enumerate(words):
        if len(word) >= 2 and word not in STOPWORDS:
            terms.append(word)
            terms.append(word[:-1] if word.endswith("s") and len(word) > 3 else word + "s")
        for n in range(2, TAG_TERM_MAX_WORDS + 1):
            run = words[i:i + n]
            if len(run) == n and not all(w in STOPWORDS for w in run):
                terms.append(" ".join(run))
    return _dedupe(terms)


def _dedupe(values) -> list:
    seen, out = set(), []
    for value in values:
        if value not in seen:
            seen.add(value)
            out.append(value)
    return out


def _phrase(match) -> str | None:
    """The quoted group or the bare one, whichever branch fired."""
    if not match:
        return None
    quoted, bare = match.group(1), match.group(2)
    return (quoted if quoted is not None else bare).strip()


def _take_all(pattern, text, extract) -> tuple:
    """Every match of `pattern`, extracted, and the text with them removed."""
    found = [value for value in (extract(m) for m in pattern.finditer(text)) if value]
    return found, pattern.sub(" ", text)


def parse(query: str) -> ParsedQuery:
    raw = query or ""

    ocr_phrases, remainder = _take_all(TEXT_PREFIX, raw, _phrase)
    asr_phrases, remainder = _take_all(SAID_PREFIX, remainder, _phrase)
    tags, remainder = _take_all(TAG_PREFIX, remainder, _phrase)
    ocr_filters, remainder = _take_all(TEXT_FILTER_PREFIX, remainder, _phrase)
    exclude, remainder = _take_all(EXCLUDE_PREFIX, remainder, lambda m: m.group(1))

    legacy, remainder = _take_all(LEGACY_EXCLUDE, remainder, lambda m: m.group(1))
    exclude += [v for group in legacy for v in (p.strip() for p in group.split(",")) if v]

    only, remainder = _take_all(ONLY_PREFIX, remainder, lambda m: m.group(1))

    return ParsedQuery(
        raw=raw,
        free_text=" ".join(remainder.split()),
        ocr_phrases=_dedupe(ocr_phrases),
        asr_phrases=_dedupe(asr_phrases),
        tags=_dedupe(t.lower() for t in tags),
        ocr_filters=_dedupe(ocr_filters),
        only_videos=_dedupe(only),
        exclude_videos=_dedupe(exclude),
    )


def _split_stages(text: str) -> list:
    """
    Splits on `>>` outside double quotes, returning [(segment, delta_ms | None)].

    Quote-aware, and scanned rather than regex-split, because `text:"a >> b"` is a phrase that
    happens to contain the separator. A bare split would cut the phrase in half and search for two
    things nobody asked for -- and it would do it silently.

    The delta rides with the segment *after* the separator it annotates, which is what makes the
    bookkeeping survive an empty stage being dropped later.
    """
    segments = []
    start, index, delta = 0, 0, None
    in_quotes = False

    while index < len(text):
        if text[index] == '"':
            in_quotes = not in_quotes
            index += 1
            continue
        if not in_quotes and text.startswith(TEMPORAL_SEPARATOR, index):
            segments.append((text[start:index], delta))
            index += len(TEMPORAL_SEPARATOR)
            match = TEMPORAL_DELTA.match(text, index)
            delta = _delta_ms(match) if match else None
            index = match.end() if match else index
            start = index
            continue
        index += 1

    segments.append((text[start:], delta))
    return segments


def _delta_ms(match) -> int:
    value = int(match.group(1))
    return value if match.group(2) == "ms" else value * 1000


def parse_temporal(query: str, default_delta_ms: int, max_delta_ms: int,
                   max_stages: int) -> TemporalQuery:
    """
    Parses a whole search box, sequence syntax included.

    Always returns at least one stage, so a caller can treat a plain query as the degenerate
    sequence and only branch on `is_temporal`.
    """
    raw = query or ""
    parsed = [(parse(text), delta) for text, delta in _split_stages(raw)]

    exclude = [video for stage, _ in parsed for video in stage.exclude_videos]
    only = [video for stage, _ in parsed for video in stage.only_videos]

    # An empty stage is not a stage: `A >>` is a search for A, not a sequence whose second half
    # matches nothing and therefore returns nothing at all.
    kept = [(stage, delta) for stage, delta in parsed if stage.has_content]
    if not kept:
        kept = parsed[:1]
    kept = kept[:max_stages]

    gaps = [min(default_delta_ms if delta is None else delta, max_delta_ms)
            for _, delta in kept[1:]]

    return TemporalQuery(raw=raw, stages=[stage for stage, _ in kept], gaps_ms=gaps,
                         exclude_videos=_dedupe(exclude), only_videos=_dedupe(only))
