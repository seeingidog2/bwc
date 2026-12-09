"""PII/profanity detectors on word-timed transcripts (no DB, no models)."""

import pytest

from casefile.enums import FlagKind
from casefile.media.flags import (
    DetectConfig,
    KnownPerson,
    SegIn,
    Wordlist,
    build_doc,
    detect,
    normalize,
    token_matches,
)

WL = Wordlist.load(None)


def seg(text: str, start: float = 0.0, step: float = 0.5, sid: int | None = 1) -> SegIn:
    """A segment whose words are evenly timed, `step` seconds each."""
    words = [
        {"w": w, "start": start + i * step, "end": start + (i + 1) * step}
        for i, w in enumerate(text.split())
    ]
    return SegIn(sid, start, start + len(words) * step, text, words)


def run(*segs: SegIn, people=(), ner=None):
    return detect(list(segs), DetectConfig(WL, list(people), ner))


def kinds(sugs) -> list[tuple[FlagKind, str]]:
    return [(s.kind, s.text) for s in sugs]


def covers(sugs, kind: FlagKind, text: str) -> bool:
    """Some suggestion of `kind` contains `text` (context windows may widen the region)."""
    return any(s.kind == kind and text in s.text for s in sugs)


# --- tokens / matching -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "norm"),
    [
        ("Fuck,", "fuck"),
        ("“Shit!”", "shit"),
        ("can't", "cant"),
        ("Cabrón", "cabron"),
        ("f***", "f***"),
        ("Hello...", "hello"),
    ],
)
def test_normalize(raw, norm):
    assert normalize(raw) == norm


@pytest.mark.parametrize(
    ("pattern", "tok", "ok"),
    [
        ("ass", "ass", True),
        ("ass", "assist", False),
        ("bitch*", "bitches", True),
        ("*fuck*", "motherfucker", True),
        ("*fuck*", "fun", False),
        ("*shit", "bullshit", True),
    ],
)
def test_token_matches(pattern, tok, ok):
    assert token_matches(pattern, tok) is ok


def test_build_doc_keeps_char_spans_and_times():
    doc = build_doc([seg("hello there", 0), seg("general Kenobi", 5, sid=2)])
    assert doc.text == "hello there\ngeneral Kenobi"
    t = doc.toks[3]
    assert doc.text[t.c0 : t.c1] == "Kenobi" and (t.start, t.end) == (5.5, 6.0) and t.seg == 1


def test_build_doc_interpolates_when_no_word_times():
    doc = build_doc([SegIn(1, 10.0, 12.0, "one two three four", [])])
    assert [(t.start, t.end) for t in doc.toks][1] == (10.5, 11.0)
    assert all(t.approx for t in doc.toks)


# --- profanity --------------------------------------------------------------------------------


def test_profanity_word_times_and_wildcards():
    out = run(seg("get the fuck out of the car you motherfucker"))
    assert kinds(out) == [(FlagKind.PROFANITY, "fuck"), (FlagKind.PROFANITY, "motherfucker")]
    assert (out[0].t_start, out[0].t_end) == (1.0, 1.5)  # third word at 0.5 s steps


def test_profanity_ignores_innocent_substrings():
    assert run(seg("please assist the class with the cocktail glass")) == []


def test_profanity_censored_transcript_is_flagged():
    out = run(seg("what the f*** man"))
    assert kinds(out) == [(FlagKind.PROFANITY, "f***")]
    assert out[0].detectors == ["censored"]


def test_profanity_phrase_entry():
    out = run(seg("oh my god damn it"))
    assert kinds(out) == [(FlagKind.PROFANITY, "god damn")]


def test_custom_wordlist(tmp_path):
    f = tmp_path / "list.txt"
    f.write_text("# mine\nheck*\n")
    wl = Wordlist.load(f)
    out = detect([seg("what the heck is this")], DetectConfig(wl))
    assert kinds(out) == [(FlagKind.PROFANITY, "heck")]
    assert out[0].detectors == ["wordlist:list"]


def test_adjacent_profanity_merges_into_one_region():
    out = run(seg("shit shit shit"))
    assert len(out) == 1 and (out[0].t_start, out[0].t_end) == (0.0, 1.5)


# --- names -----------------------------------------------------------------------------------


def test_case_names_full_and_partial():
    people = [KnownPerson("Marcus T. Delgado", "victim")]
    out = run(seg("Marcus Delgado lives here, ask Delgado"), people=people)
    # "T." is skipped (too short); the full run and the lone surname are both flagged.
    assert kinds(out) == [(FlagKind.PII_NAME, "Marcus Delgado"), (FlagKind.PII_NAME, "Delgado")]
    assert out[0].extra["role"] == "victim"


def test_officer_names_are_not_flagged():
    people = [KnownPerson("Dana Whitfield", "officer")]
    fake_ner = (
        "ner:fake",
        lambda text: [
            (text.index("Deputy Whitfield") + 7, text.index("Deputy Whitfield") + 16, "PERSON")
        ],
    )
    assert run(seg("Deputy Whitfield on scene"), people=people, ner=fake_ner) == []


def test_ner_person_is_flagged_and_merged_with_case_name():
    text = "his name is Tony Reyes okay"
    fake_ner = ("ner:fake", lambda t: [(t.index("Tony"), t.index("Reyes") + 5, "PERSON")])
    out = run(seg(text), people=[KnownPerson("Anthony Reyes", "subject")], ner=fake_ner)
    assert kinds(out) == [(FlagKind.PII_NAME, "Tony Reyes")]
    assert out[0].detectors == ["names:case", "ner:fake"]


# --- regex / spoken patterns ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "kind", "hit"),
    [
        ("call me at 813-555-0142 tonight", FlagKind.PII_PHONE, "813-555-0142"),
        ("it's (813) 555-0142 okay", FlagKind.PII_PHONE, "(813) 555-0142"),
        ("I live at 412 Palmetto Street with my mom", FlagKind.PII_ADDRESS, "412 Palmetto Street"),
        ("we're at 1200 N. Dale Mabry Hwy now", FlagKind.PII_ADDRESS, "1200 N. Dale Mabry Hwy"),
        ("apartment 4B upstairs", FlagKind.PII_ADDRESS, "apartment 4B"),
        ("social 123-45-6789", FlagKind.PII_OTHER, "123-45-6789"),
        ("the tag came back IXK4392 stolen", FlagKind.PII_PLATE, "IXK4392"),
        ("Florida plate LMN 4821 silver", FlagKind.PII_PLATE, "LMN 4821"),
    ],
)
def test_regex_detectors(text, kind, hit):
    out = run(seg(text))
    assert covers(out, kind, hit), kinds(out)


def test_phonetic_plate_run():
    out = run(seg("run tag Adam Boy Charles one two three please"))
    assert covers(out, FlagKind.PII_PLATE, "Adam Boy Charles one two three")
    assert "pattern:phonetic" in out[0].detectors


def test_spoken_digit_run():
    out = run(seg("it's eight one three five five five zero one four two"))
    assert [k for k, _ in kinds(out)] == [FlagKind.PII_OTHER]
    assert out[0].text == "eight one three five five five zero one four two"


def test_short_numbers_are_not_pii():
    assert run(seg("unit 12 is ten four on that, three cars, 2024")) == []


def test_context_trigger_stops_at_sentence_end():
    out = run(seg("date of birth is March third eighty five. okay thanks", 0))
    assert len(out) == 1
    s = out[0]
    assert s.kind == FlagKind.PII_OTHER and s.text == "is March third eighty five."
    assert s.segment_ids == [1]


# --- regressions from the live run on synthetic footage (DECISIONS.md, M4) ------------------


def whisper_seg(tokens: list[str], start: float, sid: int, step: float = 0.4) -> SegIn:
    """Like seg(), but with Whisper's own tokenisation (e.g. "813" "-555" "-0142.")."""
    words = [
        {"w": w, "start": start + i * step, "end": start + (i + 1) * step}
        for i, w in enumerate(tokens)
    ]
    return SegIn(sid, start, start + len(tokens) * step, "".join(tokens), words)


def test_whisper_split_phone_number_is_rejoined():
    out = run(whisper_seg(["Her", "number", "is", "813", "-555", "-0142."], 0, 1))
    assert [(s.kind, s.text, s.detectors) for s in out] == [
        (FlagKind.PII_PHONE, "813-555-0142.", ["regex:phone"])
    ]


def test_question_answered_in_next_segment():
    out = run(seg("Date of birth?", 25.5, 0.3, sid=1), seg("March 3rd, 1990.", 27.2, 0.7, sid=2))
    assert [(s.kind, s.text, s.segment_ids) for s in out] == [
        (FlagKind.PII_OTHER, "March 3rd, 1990.", [2])
    ]


def test_answer_too_late_is_not_taken():
    out = run(seg("Date of birth?", 0, sid=1), seg("never mind.", 30, sid=2))
    assert out == []


def test_whats_your_name_flags_the_answer_even_if_unknown():
    out = run(
        seg("What's your name?", 15.9, sid=1), seg("Martha Delgado. I live here", 18.3, sid=2)
    )
    assert [(s.kind, s.text) for s in out] == [(FlagKind.PII_NAME, "Martha Delgado.")]


def test_ner_person_inside_phonetic_run_is_dropped():
    text = "run tag Adam Boy Charles 1234."
    fake_ner = ("ner:fake", lambda t: [(t.index("Adam"), t.index("Charles") + 7, "PERSON")])
    out = run(seg(text), ner=fake_ner)
    assert [(s.kind, s.detectors) for s in out] == [(FlagKind.PII_PLATE, ["pattern:phonetic"])]


def test_goddammit():
    assert kinds(run(seg("stop resisting, goddammit."))) == [(FlagKind.PROFANITY, "goddammit.")]


def test_suggestions_are_sorted_and_carry_context():
    out = run(seg("shit, my number is 813-555-0142", 0, sid=7))
    assert [s.kind for s in out] == [FlagKind.PROFANITY, FlagKind.PII_PHONE]
    assert out[1].context.startswith("shit, my number")
    assert out[1].segment_ids == [7]
    assert out[1].detectors == ["regex:phone"]  # the precise span beats the context window
    assert out[1].text == "813-555-0142"


def test_empty_transcript():
    assert detect([], DetectConfig(WL)) == []


def test_spacy_ner_smoke():
    from casefile.media.flags import spacy_ner

    ner = spacy_ner()
    if ner is None:
        pytest.skip("spaCy model not installed")
    out = run(seg("My name is Marcus Delgado and I was not driving"), ner=ner)
    assert (FlagKind.PII_NAME, "Marcus Delgado") in kinds(out)


def _ner_on(*phrases):
    """Fake NER tagging each phrase as PERSON (as en_core_web_sm did on a real release)."""
    return (
        "ner:fake",
        lambda t: [(t.index(p), t.index(p) + len(p), "PERSON") for p in phrases if p in t],
    )


def test_ner_false_positives_seen_live_are_dropped():
    # CBP Brownsville release: every one of these came back as PERSON.
    text = (
        "Border Patrol on scene. Subject is down. Driver. Nah, what do you need? "
        "Camera's rolling. and.04 miles north. Bill, you got the shears?"
    )
    ner = _ner_on("Border Patrol", "Subject", "Driver", "Nah", "Camera's", "and.04 miles", "Bill")
    out = run(seg(text), ner=ner)
    assert [s.text for s in out] == ["Bill,"]  # a real first name still flags


def test_role_word_next_to_a_name_still_flags():
    out = run(seg("Tell Officer Reyes now"), ner=_ner_on("Officer Reyes"))
    assert [s.kind for s in out] == [FlagKind.PII_NAME]


def test_statute_citations_are_not_plates():
    text = "pursuing a Title 18 USC 111 charge and 49 CFR 392 violation, section ABC 123"
    assert run(seg(text)) == []
    assert [s.kind for s in run(seg("tag is KXR 4471"))] == [FlagKind.PII_PLATE]
