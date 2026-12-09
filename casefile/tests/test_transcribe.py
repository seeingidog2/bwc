"""Speaker assignment / splitting (no models)."""

from casefile.media.transcribe import Seg, Turn, Word, speaker_at, split_by_speaker


def W(w, a, b):
    return Word(w, a, b)


def test_speaker_at_prefers_overlap_then_nearest():
    turns = [Turn(0, 2, "A"), Turn(2, 5, "B")]
    assert speaker_at(turns, 1.5, 2.2) == "A"  # 0.5 s with A vs 0.2 s with B
    assert speaker_at(turns, 5.2, 5.4) == "B"  # gap, but within 0.5 s of B
    assert speaker_at(turns, 9, 10) is None


def test_split_segment_at_speaker_change():
    seg = Seg(
        0,
        3,
        "stop right there okay okay",
        [
            W("stop", 0, 0.4),
            W("right", 0.4, 0.8),
            W("there", 0.8, 1.2),
            W("okay", 1.6, 2.0),
            W("okay", 2.0, 2.4),
        ],
    )
    out = split_by_speaker([seg], [Turn(0, 1.3, "SPEAKER_00"), Turn(1.4, 3, "SPEAKER_01")])
    assert [(s.speaker, s.text, s.start, s.end) for s in out] == [
        ("SPEAKER_00", "stop right there", 0, 1.2),
        ("SPEAKER_01", "okay okay", 1.6, 2.4),
    ]


def test_no_turns_leaves_segments_alone():
    seg = Seg(0, 1, "hi", [W("hi", 0, 1)])
    assert split_by_speaker([seg], []) == [seg]


def test_segment_without_words_gets_majority_speaker():
    out = split_by_speaker([Seg(0, 4, "noise", [])], [Turn(0, 1, "A"), Turn(1, 4, "B")])
    assert out[0].speaker == "B"


def test_stray_words_at_fuzzy_turn_boundaries_are_absorbed():
    # Seen live: "…to see if you can stop the" | "wound." and "You're" | "okay."
    seg = Seg(
        0,
        3,
        "stop the wound",
        [W("stop", 0, 0.4), W("the", 0.4, 0.6), W("wound", 1.45, 1.8)],
    )
    out = split_by_speaker([seg], [Turn(0, 1.4, "A"), Turn(1.4, 5, "B")])
    assert [(s.speaker, s.text) for s in out] == [("A", "stop the wound")]
    seg = Seg(0, 1, "you're okay", [W("you're", 0, 0.3), W("okay", 0.35, 0.7)])
    out = split_by_speaker([seg], [Turn(0, 0.32, "A"), Turn(0.32, 2, "B")])
    assert len(out) == 1  # not two one-word segments


def test_a_real_speaker_change_still_splits():
    text = "get the shears yes got them"
    words = [W(w, i * 0.4, i * 0.4 + 0.35) for i, w in enumerate(text.split(" "))]
    seg = Seg(0, 3, text, words)
    out = split_by_speaker([seg], [Turn(0, 1.15, "A"), Turn(1.15, 3, "B")])
    assert [(s.speaker, s.text) for s in out] == [("A", "get the shears"), ("B", "yes got them")]
