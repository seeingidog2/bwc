"""Caption scrubbing and mute windows from word timings + confirmed flags."""

from casefile.export.captions import (
    FlagWindow,
    caption,
    find_names,
    locate_words,
    mute_windows,
    name_tokens,
)
from casefile.media.flags import NOT_NAMES


def W(*items):
    return [{"w": w, "start": s, "end": e, "p": 0.9} for w, s, e in items]


TEXT = "Get the fuck out, Reyes, now."
WORDS = W(
    ("Get", 0.0, 0.2),
    ("the", 0.2, 0.3),
    ("fuck", 0.3, 0.6),
    ("out,", 0.6, 0.8),
    ("Reyes,", 0.9, 1.3),
    ("now.", 1.4, 1.6),
)


def test_locate_words_handles_whisper_tokens():
    spans = locate_words(
        "a U.S. Border Patrol -involved shooting",
        W(
            ("a", 0, 1),
            ("U", 1, 2),
            (".S.", 2, 3),
            ("Border", 3, 4),
            ("-involved", 4, 5),
            ("missing", 5, 6),
        ),
    )
    assert [(a, b) for a, b, _ in spans] == [(0, 1), (2, 3), (3, 6), (7, 13), (21, 30)]


def test_profanity_kept_and_muted():
    # Padded window (what gets silenced) reaches over "the"; the core is the word itself.
    cap = caption(TEXT, WORDS, [FlagWindow(1, "profanity", 0.2, 0.7, core=(0.3, 0.6))])
    assert cap.text == TEXT
    assert [cap.text[a:b] for a, b in cap.muted] == ["fuck"]
    assert cap.hit == {1}


def test_pii_replaced_keeps_punctuation_and_neighbours():
    cap = caption(TEXT, WORDS, [FlagWindow(2, "pii_name", 0.65, 1.55, core=(0.9, 1.3))])
    # Padding reaches over "out," and into "now."; only the core picks words.
    assert cap.text == "Get the fuck out, [name], now."
    assert [cap.text[a:b] for a, b in cap.muted] == ["[name]"]
    assert "Reyes" not in cap.text


def test_multiword_pii_collapses_and_both_kinds_mix():
    text = "I live at 412 Palmetto Street, shit."
    words = W(
        ("I", 0, 0.1),
        ("live", 0.1, 0.3),
        ("at", 0.3, 0.4),
        ("412", 0.5, 0.8),
        ("Palmetto", 0.8, 1.2),
        ("Street,", 1.2, 1.5),
        ("shit.", 1.6, 1.9),
    )
    flags = [FlagWindow(3, "pii_address", 0.45, 1.55), FlagWindow(4, "profanity", 1.55, 1.95)]
    cap = caption(text, words, flags)
    assert cap.text == "I live at [address], shit."
    assert [cap.text[a:b] for a, b in cap.muted] == ["[address]", "shit."]


def test_manual_region_uses_its_window():
    cap = caption(TEXT, WORDS, [FlagWindow(6, "pii_name", 0.85, 1.35)])
    assert cap.text == "Get the fuck out, [name], now."


def test_flag_without_words_hits_nothing():
    cap = caption(TEXT, [], [FlagWindow(5, "pii_name", 0.9, 1.3)])
    assert cap.text == TEXT and not cap.hit and not cap.muted


def test_mute_windows_merge_and_keep_pii_kind():
    ws = mute_windows(
        [
            FlagWindow(1, "profanity", 1.0, 1.4),
            FlagWindow(2, "pii_name", 1.42, 2.0),  # within 50 ms: merged
            FlagWindow(3, "profanity", 5.0, 5.3),
        ]
    )
    assert [(w.t0, w.t1, w.kind) for w in ws] == [(1.0, 2.0, "pii"), (5.0, 5.3, "language")]


def test_name_tokens_and_matching():
    toks = name_tokens("Officer Will Reyes-Smith", NOT_NAMES)
    assert toks == ["Will", "Reyes-Smith"]
    assert find_names("Deputy A · BWC", toks) == []
    assert find_names("Will you stop? Reyes-Smith is here", toks) == ["Will", "Reyes-Smith"]
    assert find_names("I will go", toks) == []  # lowercase word is not the name
