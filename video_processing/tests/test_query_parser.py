"""
Query parsing.

The cases that matter are the ones where a plausible simpler implementation would be silently
wrong: splitting a quoted phrase that contains `>>`, treating a bare `(120)` as milliseconds, or
letting `A >>` become a two-stage sequence whose empty half matches nothing.
"""

import pytest
from retrieval.query_parser import distinctive_tokens, ocr_terms, parse, parse_temporal

DEFAULT_DELTA = 30_000
MAX_DELTA = 600_000
MAX_STAGES = 4


def temporal(query, default=DEFAULT_DELTA, maximum=MAX_DELTA, stages=MAX_STAGES):
    return parse_temporal(query, default, maximum, stages)


# --- field extraction --------------------------------------------------------------------------

def test_plain_query_is_all_free_text():
    parsed = parse("a dog runs across a beach")
    assert parsed.free_text == "a dog runs across a beach"
    assert parsed.ocr_phrases == []
    assert parsed.asr_phrases == []
    assert parsed.has_content
    assert not parsed.targeted


def test_text_prefix_is_lifted_out_of_free_text():
    parsed = parse('text:"Boulangerie Dupont"')
    assert parsed.ocr_phrases == ["Boulangerie Dupont"]
    assert parsed.free_text == ""
    # Nothing left to search generally, so this is a targeted OCR query.
    assert parsed.targeted


def test_said_prefix_is_lifted_out_of_free_text():
    parsed = parse('said:"ladies and gentlemen"')
    assert parsed.asr_phrases == ["ladies and gentlemen"]
    assert parsed.free_text == ""
    assert parsed.targeted


def test_prefix_alongside_free_text_is_not_targeted():
    parsed = parse('text:"Dupont" a man walks past')
    assert parsed.ocr_phrases == ["Dupont"]
    assert parsed.free_text == "a man walks past"
    assert not parsed.targeted


# --- unquoted operators ------------------------------------------------------------------------
#
# The colon is what makes it an operator. Before this, `said: after the earthquake` parsed as free
# text with `said` among its distinctive tokens, which sent the word to the lexical retriever at
# four times the visual weight -- a wrong search that still returned results.

@pytest.mark.parametrize("query", [
    'said:"perfect execution"',
    'said: "perfect execution"',
    "said:perfect execution",
    "said: perfect execution",
    "SAID: perfect execution",
])
def test_said_takes_the_phrase_with_or_without_quotes(query):
    parsed = parse(query)
    assert parsed.asr_phrases == ["perfect execution"]
    assert parsed.free_text == ""


def test_bare_text_operator_takes_the_rest_of_the_stage():
    parsed = parse("text:Boulangerie Dupont")
    assert parsed.ocr_phrases == ["Boulangerie Dupont"]
    assert parsed.free_text == ""


def test_a_bare_phrase_stops_at_the_next_operator():
    parsed = parse("text:BANK said:we are live")
    assert parsed.ocr_phrases == ["BANK"]
    assert parsed.asr_phrases == ["we are live"]
    assert parsed.free_text == ""


def test_a_bare_phrase_stops_at_an_exclusion():
    parsed = parse("said: hello -video:00191")
    assert parsed.asr_phrases == ["hello"]
    assert parsed.exclude_videos == ["00191"]
    assert parsed.free_text == ""


def test_quotes_are_still_how_a_phrase_and_free_text_share_a_stage():
    """The bare form is greedy by design, so quoting is what keeps the two apart."""
    assert parse('text:"Dupont" a man walks past').free_text == "a man walks past"
    assert parse("text:Dupont a man walks past").ocr_phrases == ["Dupont a man walks past"]


@pytest.mark.parametrize("query", ["text:", "said:", "text: ", "said:  "])
def test_an_operator_with_no_phrase_is_not_a_search_term(query):
    parsed = parse(query)
    assert parsed.ocr_phrases == []
    assert parsed.asr_phrases == []
    assert not parsed.has_content


def test_a_bare_phrase_does_not_swallow_the_next_stage():
    query = temporal("said: he is leaving >> text:EXIT")
    assert [stage.asr_phrases for stage in query.stages] == [["he is leaving"], []]
    assert [stage.ocr_phrases for stage in query.stages] == [[], ["EXIT"]]


def test_empty_query_has_no_content():
    assert not parse("").has_content
    assert not parse("   ").has_content


def test_exclusion_only_query_has_no_content():
    # Excluding a video is not something to search for.
    parsed = parse("-video:00191")
    assert parsed.exclude_videos == ["00191"]
    assert not parsed.has_content


def test_exclusions_are_collected_and_deduped():
    parsed = parse("a dog -video:00191 -video:00042 -video:00191")
    assert parsed.exclude_videos == ["00191", "00042"]
    assert parsed.free_text == "a dog"


def test_legacy_exclude_syntax_still_understood():
    # The frontend still appends this form; dropping it would silently search for the literal text.
    parsed = parse("a dog --exclude:00191,00042")
    assert parsed.exclude_videos == ["00191", "00042"]
    assert parsed.free_text == "a dog"


def test_legacy_exclude_list_is_separated_by_comma_and_space():
    # The exact string the exclude button writes -- `join(", ")`, spaces and all. This test used to
    # exist only in the no-space form, which is a form the frontend has never produced: the pattern
    # stopped at the first space, so only 00083 was excluded and the other two stayed in the query.
    parsed = parse("a skier doing a backflip --exclude: 00083, 00140, 00004")
    assert parsed.exclude_videos == ["00083", "00140", "00004"]
    # And the ids must not survive as search terms: as free text they reach the text embedding, and
    # `00004` is a token the OCR retriever will happily go looking for.
    assert parsed.free_text == "a skier doing a backflip"


def test_legacy_exclude_leaves_the_rest_of_the_query_alone():
    parsed = parse("a dog --exclude: 00191, 00042 chasing a car")
    assert parsed.exclude_videos == ["00191", "00042"]
    assert parsed.free_text == "a dog chasing a car"


def test_legacy_exclude_marker_without_a_list_is_not_a_search_term():
    parsed = parse("a dog --exclude:")
    assert parsed.exclude_videos == []
    assert parsed.free_text == "a dog"


# --- distinctive tokens ------------------------------------------------------------------------

def test_proper_nouns_win_when_present():
    tokens = distinctive_tokens("a man walks past a bakery with a sign reading Boulangerie Dupont")
    assert tokens == ["boulangerie", "dupont"]


def test_falls_back_to_content_words_when_all_lowercase():
    tokens = distinctive_tokens("a man walks past a bakery")
    # Stopwords and sub-3-character words are dropped; "man" is a stopword here on purpose.
    assert "bakery" in tokens
    assert "walks" in tokens
    assert "a" not in tokens
    assert "man" not in tokens


def test_first_word_capital_is_not_a_proper_noun():
    # Sentence case is not evidence of anything, so the i > 0 guard must hold.
    tokens = distinctive_tokens("Bakery with a sign")
    assert tokens == ["bakery", "sign"]


@pytest.mark.parametrize("text, tokens, named", [
    ("a man on a bridge. Two boats pass. When it ends", ["bridge", "two", "boats", "pass", "when", "ends"], False),
    ("a shop! Red door? Blue car… Green tree", ["shop", "red", "door", "blue", "car", "green", "tree"], False),
    ('he says "stop." Two cars wait', ["says", "stop", "two", "cars", "wait"], False),
    ("a red door\nTwo cars", ["red", "door", "two", "cars"], False),
    ("a sign reading Dupont. Two men enter", ["dupont"], True),
    ("Two men enter. The sign reads Dupont", ["dupont"], True),
])
def test_the_first_word_of_any_sentence_is_not_a_proper_noun(text, tokens, named):
    assert ocr_terms(text) == (tokens, named)


@pytest.mark.parametrize("text, tokens", [
    ("a pack of Dr. Oetker pizza", ["dr", "oetker"]),
    ("a book by J. Smith", ["j", "smith"]),
    ("the U.S. Army marches", ["u", "s", "army"]),
    ("the page www.Example.com", ["example"]),
    ("a sign (Dupont) and St. Pauli", ["dupont", "st", "pauli"]),
])
def test_a_full_stop_inside_a_name_does_not_end_the_sentence(text, tokens):
    assert ocr_terms(text) == (tokens, True)


def test_tokens_are_deduped_in_order():
    assert distinctive_tokens("bakery bakery bridge bakery") == ["bakery", "bridge"]


def test_no_words_yields_no_tokens():
    assert distinctive_tokens("") == []
    assert distinctive_tokens("!!! ???") == []


def test_ocr_terms_say_which_branch_the_tokens_came_from():
    # The engine weights a name (4.0) above an OR over every lowercase word (2.0).
    assert ocr_terms("a sign reading Boulangerie Dupont") == (["boulangerie", "dupont"], True)
    assert ocr_terms("a man walks past a bakery") == (["walks", "bakery"], False)
    assert ocr_terms("Bakery with a sign") == (["bakery", "sign"], False)
    assert ocr_terms("") == ([], False)


# --- >> splitting ------------------------------------------------------------------------------

def test_plain_query_is_a_single_stage_sequence():
    query = temporal("a dog runs")
    assert len(query.stages) == 1
    assert not query.is_temporal
    assert query.gaps_ms == []


def test_two_stages_split_on_separator():
    query = temporal("a dog runs >> a car drives")
    assert query.is_temporal
    assert [s.free_text for s in query.stages] == ["a dog runs", "a car drives"]
    assert query.gaps_ms == [DEFAULT_DELTA]


def test_separator_inside_quotes_does_not_split():
    # The whole point of the hand-written scanner rather than a regex split.
    query = temporal('text:"a >> b"')
    assert not query.is_temporal
    assert query.stages[0].ocr_phrases == ["a >> b"]


def test_quoted_separator_and_a_real_one_coexist():
    query = temporal('text:"a >> b" >> a dog runs')
    assert query.is_temporal
    assert len(query.stages) == 2
    assert query.stages[0].ocr_phrases == ["a >> b"]
    assert query.stages[1].free_text == "a dog runs"


def test_three_stage_chain_has_two_gaps():
    query = temporal("a >> b >> c")
    assert len(query.stages) == 3
    assert len(query.gaps_ms) == len(query.stages) - 1


# --- gap parsing -------------------------------------------------------------------------------

@pytest.mark.parametrize("annotation,expected", [
    ("(d120)", 120_000),   # documented form
    ("(120)", 120_000),    # bare number is seconds -- what a VBS hint is written in
    ("(120s)", 120_000),
    ("(500ms)", 500),
    ("( d 120 s )", 120_000),  # whitespace tolerant
])
def test_gap_annotations(annotation, expected):
    query = temporal(f"a dog >>{annotation} a car")
    assert query.gaps_ms == [expected]


def test_unannotated_gap_uses_the_default():
    assert temporal("a >> b").gaps_ms == [DEFAULT_DELTA]


def test_gap_is_clamped_to_the_maximum():
    query = temporal("a >>(9999) b")
    assert query.gaps_ms == [MAX_DELTA]


def test_gaps_are_per_separator_not_shared():
    query = temporal("a >>(10) b >>(20) c")
    assert query.gaps_ms == [10_000, 20_000]


# --- dropped empty stages ----------------------------------------------------------------------

def test_trailing_separator_does_not_create_a_stage():
    # `A >>` is a search for A. A second empty stage would match nothing and return nothing.
    query = temporal("a dog runs >>")
    assert not query.is_temporal
    assert len(query.stages) == 1
    assert query.gaps_ms == []


def test_leading_separator_does_not_create_a_stage():
    query = temporal(">> a dog runs")
    assert not query.is_temporal
    assert query.stages[0].free_text == "a dog runs"


def test_empty_middle_stage_is_dropped_and_its_gap_goes_with_it():
    query = temporal("a >>(10) >>(20) c")
    assert len(query.stages) == 2
    # The dropped stage took its own annotation with it; the surviving gap is the one that
    # annotated the stage that survived. This is why the delta rides with the following segment.
    assert query.gaps_ms == [20_000]


def test_entirely_empty_query_still_yields_one_stage():
    # Callers treat a plain query as the degenerate sequence, so stages must never be empty.
    query = temporal("")
    assert len(query.stages) == 1
    assert not query.stages[0].has_content


def test_stage_count_is_capped():
    query = temporal("a >> b >> c >> d >> e >> f", stages=4)
    assert len(query.stages) == 4
    assert len(query.gaps_ms) == 3


# --- exclusions are global ---------------------------------------------------------------------

def test_exclusion_on_one_stage_applies_to_the_whole_sequence():
    query = temporal("a dog -video:00191 >> a car")
    assert query.exclude_videos == ["00191"]


def test_exclusions_from_several_stages_are_merged_and_deduped():
    query = temporal("a -video:00191 >> b -video:00042 >> c -video:00191")
    assert query.exclude_videos == ["00191", "00042"]


def test_legacy_exclusions_survive_a_sequence_query():
    # The exclude button appends its list to whatever is in the box, sequence syntax included, so
    # the suffix lands on the last stage and still has to apply to all of them.
    query = temporal("a dog >> a car --exclude: 00191, 00042")
    assert query.exclude_videos == ["00191", "00042"]
    assert [stage.free_text for stage in query.stages] == ["a dog", "a car"]


# --- combining filters ------------------------------------------------------------------------

def test_the_professors_example_is_two_requirements():
    parsed = parse('said:"hello darling" text:"and they kissed"')
    assert parsed.asr_phrases == ["hello darling"]
    assert parsed.ocr_phrases == ["and they kissed"]
    assert parsed.has_filters and not parsed.has_free_text


def test_a_second_phrase_of_the_same_kind_is_kept():
    """It used to be dropped without a word: only the first text: was ever searched."""
    parsed = parse("text:BANK text:EXIT a man runs")
    assert parsed.ocr_phrases == ["BANK", "EXIT a man runs"]
    assert parse('text:"BANK" text:"EXIT" a man runs').free_text == "a man runs"


def test_spoken_is_said():
    assert parse("spoken:good evening").asr_phrases == ["good evening"]
    assert parse('spoken:"hi" said:"bye"').asr_phrases == ["hi", "bye"]


def test_tag_is_one_word_unless_quoted():
    parsed = parse("tag:bmx a rider jumps")
    assert parsed.tags == ["bmx"] and parsed.free_text == "a rider jumps"
    assert parse('tag:"Short Film" tag:Drama').tags == ["short film", "drama"]


def test_tag_alone_is_a_query():
    assert parse("tag:bmx").has_content


def test_video_restricts_and_minus_video_excludes():
    parsed = parse("-video:00191 video:00042 video:Ambon_Apr2012 a turtle")
    assert parsed.only_videos == ["00042", "Ambon_Apr2012"]
    assert parsed.exclude_videos == ["00191"]
    assert parsed.free_text == "a turtle"


def test_a_bare_phrase_stops_at_the_new_operators():
    parsed = parse("said:we are live video:00042 tag:news")
    assert parsed.asr_phrases == ["we are live"]
    assert parsed.only_videos == ["00042"] and parsed.tags == ["news"]


def test_video_restriction_is_global_across_stages():
    query = parse_temporal("a dog video:00042 >> a cat", 60_000, 600_000, 4)
    assert query.only_videos == ["00042"]
    assert [stage.free_text for stage in query.stages] == ["a dog", "a cat"]


# --- textfilter: ----------------------------------------------------------------------------------

@pytest.mark.parametrize("query, phrase", [
    ('textfilter:"OLYMPUS KeyMed" a silver instrument', "OLYMPUS KeyMed"),
    ("textfilter:OLYMPUS a silver instrument", "OLYMPUS"),
])
def test_textfilter_leaves_the_description_as_free_text(query, phrase):
    parsed = parse(query)
    assert parsed.ocr_filters == [phrase]
    assert parsed.ocr_phrases == []
    assert parsed.free_text == "a silver instrument"
    assert parsed.has_filters and parsed.has_content and not parsed.targeted


def test_a_bare_text_phrase_stops_at_textfilter():
    parsed = parse("text:BANK textfilter:EXIT a door")
    assert (parsed.ocr_phrases, parsed.ocr_filters, parsed.free_text) == (["BANK"], ["EXIT"], "a door")
