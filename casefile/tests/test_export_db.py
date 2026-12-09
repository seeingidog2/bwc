"""`casefile export`: checklist, case.json contents, privacy guards, muted mezzanine media."""

import json
from pathlib import Path

import numpy as np
import pytest

from casefile.enums import FlagStatus, RecordKind
from casefile.export import bundle, mezzanine
from casefile.export.bundle import ExportError, build, write
from casefile.export.captions import MuteWindow
from casefile.media import ffmpeg, prep
from casefile.models import (
    SpeakerMap,
)
from tests.conftest import make_request
from tests.exportkit import T0, flag, reviewed, seg
from tests.mediakit import make_video, needs_ffmpeg

ROOT = Path(__file__).resolve().parents[1]


def blockers(exp) -> list[str]:
    return [c.message for c in exp.blockers]


# --- the happy path --------------------------------------------------------------------------


def test_ready_case_builds_a_valid_case_file(session, case, ready):
    exp = build(session, case)
    assert blockers(exp) == []
    d = exp.doc
    assert not list(bundle.validator().iter_errors(d))
    assert d["incident"]["t0"] == "2025-02-12T18:43:00-06:00"
    assert d["incident"]["location"]["state"] == "Texas"
    assert d["incident"]["agency"] == "Test County Sheriff's Office"

    src = {s["id"]: s for s in d["sources"]}
    a1, a2 = ready["a1"], ready["a2"]
    assert src[f"bwc-{a1.id}"] == {
        "id": f"bwc-{a1.id}",
        "kind": "bwc",
        "badge": "Agent A · BWC",
        "personId": f"p{ready['dep'].id}",
        "offset": 30.0,
    }
    # A-2 started 2 s after the ref (offset_s = -2) → its t=0 is incident 32 s.
    assert src[f"bwc-{a2.id}"]["offset"] == 32.0 and src[f"bwc-{a2.id}"]["badge"] == "BWC 2"

    people = {p["id"]: p for p in d["people"]}
    assert people[f"p{ready['sub'].id}"] == {
        "id": f"p{ready['sub'].id}",
        "label": "Driver",
        "role": "suspect",
    }  # no age: not charged
    assert "Whitfield" not in json.dumps(d) and "Delgado" not in json.dumps(d)

    lines = d["transcript"]
    assert [x["t"] for x in lines] == [31.0, 35.0, 35.0]
    first = lines[0]
    assert first["text"] == "Get the fuck out now"
    assert [first["text"][a:b] for a, b in first["muted"]] == ["fuck"]
    named = next(x for x in lines if "[name]" in x["text"])
    assert named["text"] == "Is that you [name]" and named["speakerId"] == f"p{ready['sub'].id}"

    assert d["mutes"] == [
        {"t": 31.5, "end": 32.0, "sourceId": f"bwc-{a1.id}", "kind": "language"},
        {"t": 35.65, "end": 36.75, "sourceId": f"bwc-{a1.id}", "kind": "pii"},
    ]
    assert d["timeline"] == [
        {
            "act": "contact",
            "title": "Agents approach the car",
            "t": 34.0,
            "sourceId": f"bwc-{a2.id}",
        }
    ]
    assert exp.flags_confirmed == sorted([ready["f_prof"].id, ready["f_name"].id])
    assert len(exp.flags_rejected) == 1


def test_write_without_media(session, case, ready, settings, tmp_path):
    exp = build(session, case)
    out = write(exp, tmp_path / "bundle", settings, operator="tester", encode=False)
    doc = json.loads((out / "case.json").read_text())
    assert doc == exp.doc
    man = json.loads((out / "manifest.json").read_text())
    assert man["format"] == "casefile-export/1" and man["exported_by"] == "tester"
    assert man["media"] == {} and len(man["media_missing"]) == 2
    assert {s["sourceId"] for s in man["sources"]} == {s["id"] for s in doc["sources"]}
    assert (out / "casefile.schema.json").read_text() == bundle.schema_text()
    assert "original_filename" not in json.dumps(man)  # filenames can carry names


# --- blockers --------------------------------------------------------------------------------


def test_empty_case_lists_what_is_missing(session, case):
    msgs = " | ".join(blockers(build(session, case)))
    for want in ("no footage", "timezone", "incident type", "latitude", "no agency", "t0"):
        assert want in msgs


def test_unreviewed_flags_block(session, case, ready):
    flag(session, ready["a2"], "profanity", 3.0, 3.3, status=FlagStatus.SUGGESTED)
    assert any("1 flags still to review" in m for m in blockers(build(session, case)))


def test_unmapped_speaker_blocks_and_none_mapping_drops_lines(session, case, ready):
    seg(session, ready["a2"], 9.0, "Who is that", "SPEAKER_07")
    session.flush()
    assert any("SPEAKER_07 (1 lines) is not mapped" in m for m in blockers(build(session, case)))
    session.add(
        SpeakerMap(
            asset_id=ready["a2"].id, speaker="SPEAKER_07", person_id=None, mapped_by="tester"
        )
    )
    session.flush()
    exp = build(session, case)
    assert blockers(exp) == []
    assert all(x["text"] != "Who is that" for x in exp.doc["transcript"])


def test_real_name_in_a_label_blocks(session, case, ready):
    ready["dep"].label = "Agent Whitfield"
    session.flush()
    assert any("'Whitfield'" in m for m in blockers(build(session, case)))
    ready["dep"].publicly_charged = True  # charged people may be named
    session.flush()
    assert blockers(build(session, case)) == []


def test_missing_label_and_redaction_signoff_block(session, case, ready):
    ready["sub"].label = None
    ready["a2"].redaction_signoff = None
    session.flush()
    msgs = " | ".join(blockers(build(session, case)))
    assert "has no on-screen label" in msgs and "redaction not signed off" in msgs


def test_pii_region_off_the_words_blocks(session, case, ready):
    # A manual PII region over a segment but not over half of any word.
    flag(session, ready["a1"], "pii_name", 1.0, 1.1)
    assert any("does not line up" in m for m in blockers(build(session, case)))


def test_unspoken_name_in_caption_warns(session, case, ready):
    seg(session, ready["a2"], 12.0, "Delgado ran", "SPEAKER_00")
    session.flush()
    exp = build(session, case)
    assert blockers(exp) == []
    assert any("'Delgado'" in c.message for c in exp.warnings)


def test_write_refuses_with_blockers(session, case, settings, tmp_path):
    with pytest.raises(ExportError, match="blockers"):
        write(build(session, case), tmp_path / "b", settings, operator="t", encode=False)
    assert not (tmp_path / "b").exists()


def test_cli_check_and_run(run, session, case, ready, settings, tmp_path):
    res = run("export", "check", case.slug)
    assert "caption lines" in res.output and "BLOCKER" not in res.output
    run("export", "run", case.slug, "--no-media", "--out", str(tmp_path / "o"))
    assert (tmp_path / "o" / "case.json").exists()
    ready["a1"].redaction_signoff = None
    session.flush()
    res = run("export", "run", case.slug, "--no-media", ok=False)
    assert res.exit_code == 1 and "not exported" in res.output


# --- schema contract -------------------------------------------------------------------------


def test_vendored_schema_matches_style_guide():
    """casefile vendors the schema generated from the zod source; drift fails here."""
    upstream = ROOT.parent / "style-guide" / "fixtures" / "casefile.schema.json"
    if not upstream.exists():
        pytest.skip("../style-guide not checked out next to casefile")
    assert bundle.schema_text() == upstream.read_text(), (
        "schema drift: run `npm run schema` in style-guide, then copy "
        "fixtures/casefile.schema.json to src/casefile/export/"
    )


# --- mezzanine media -------------------------------------------------------------------------


def test_gain_expression():
    assert mezzanine.gain_expr([]) == "1"
    e = mezzanine.gain_expr([MuteWindow(1.0, 2.0, "language")])
    assert e == "max(clip((1.0000-t)/0.02,0,1),clip((t-2.0000)/0.02,0,1))"


@needs_ffmpeg
def test_mezzanine_silences_exactly_the_window(session, case, settings, tmp_path):
    sr = 48000
    t = np.arange(int(sr * 6.0)) / sr
    tone = 0.5 * np.sin(2 * np.pi * 440 * t)
    src = make_video(tmp_path / "tone.mp4", tone, sr)
    a = prep.add_asset(session, case, src, RecordKind.BWC, settings).asset
    spec = bundle._media_spec(a, "bwc")
    assert spec is not None and spec.has_video and spec.audio_start_s == 0.0
    dst = mezzanine.make(
        prep.original_path(a), tmp_path / "m.mp4", spec, [MuteWindow(2.0, 3.0, "language")]
    )
    pr = ffmpeg.probe(dst)
    assert pr.fps == 30 and pr.duration_s == pytest.approx(6.0, abs=0.15)
    y = ffmpeg.load_audio(dst, sr)

    def rms(t0, t1):
        return float(np.sqrt(np.mean(y[int(t0 * sr) : int(t1 * sr)] ** 2)))

    assert rms(2.0, 3.0) < 1e-3  # silent for the whole window
    assert rms(0.5, 1.9) > 0.2 and rms(3.1, 4.5) > 0.2  # untouched around it
    full = rms(0.5, 1.9)
    # The 20 ms fade sits just outside the window, and nothing earlier is touched: this also
    # pins the mezzanine's t=0 to the asset's (AAC priming would shift it by ~21 ms).
    assert rms(1.90, 1.975) == pytest.approx(full, rel=0.05)
    assert 0.05 < rms(1.982, 1.998) < 0.8 * full
    assert 0.05 < rms(3.002, 3.018) < 0.8 * full


@needs_ffmpeg
def test_bundle_media_cache_and_stale_removal(session, case, agency, settings, tmp_path):
    sr = 48000
    t = np.arange(sr * 4) / sr
    src = make_video(tmp_path / "tone.mp4", 0.5 * np.sin(2 * np.pi * 300 * t), sr)
    a = prep.add_asset(session, case, src, RecordKind.BWC, settings).asset
    reviewed(session, a)
    a.recorded_at = T0
    case.incident_t0, case.timezone, case.incident_type = T0, "UTC", "Test"
    case.city, case.county, case.lat, case.lon = "X", "Y", 1.0, 2.0
    make_request(session, case, agency)
    flag(session, a, "profanity", 1.0, 1.5)
    out = tmp_path / "bundle"

    write(build(session, case), out, settings, operator="t")
    man = json.loads((out / "manifest.json").read_text())
    rel = man["media"][f"bwc-{a.id}"]
    assert rel == f"media/bwc-{a.id}.mp4" and man["media_missing"] == []
    row = man["sources"][0]
    assert row["file_sha256"] == bundle.sha256_file(out / rel) and row["mutes_applied"] == 1

    # A new confirmed mute changes the audio: the old file must not survive a no-encode export.
    flag(session, a, "profanity", 2.5, 3.0)
    write(build(session, case), out, settings, operator="t", encode=False)
    man = json.loads((out / "manifest.json").read_text())
    assert not (out / rel).exists() and man["media_missing"] == [f"bwc-{a.id}"]
    write(build(session, case), out, settings, operator="t")
    y = ffmpeg.load_audio(out / rel, sr)
    assert float(np.sqrt(np.mean(y[int(2.5 * sr) : int(3.0 * sr)] ** 2))) < 1e-3
