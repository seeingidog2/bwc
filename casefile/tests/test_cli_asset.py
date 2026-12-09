"""`casefile asset …` and `casefile flag …` end to end (fake ASR, real ffmpeg)."""

import re

import pytest
from sqlalchemy import select

from casefile.cli import asset as asset_cli
from casefile.config import get_settings
from casefile.models import Asset, Flag
from tests.audiokit import SR, scene, take
from tests.mediakit import FakeTranscriber, make_video, needs_ffmpeg

pytestmark = needs_ffmpeg


@pytest.fixture(autouse=True)
def media_env(tmp_path, monkeypatch):
    monkeypatch.setenv("CASEFILE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("CASEFILE_NER_MODEL", "")
    get_settings.cache_clear()
    fake = FakeTranscriber()
    monkeypatch.setattr(asset_cli, "make_transcriber", lambda settings, model=None: fake)
    return fake


@pytest.fixture(scope="module")
def two_angles(tmp_path_factory):
    d = tmp_path_factory.mktemp("angles")
    world = scene(50, seed=31)
    a = make_video(d / "bwc_X60999999.mp4", take(world, 0, 25, seed=1), SR)
    b = make_video(d / "dash.mp4", take(world, 4.5, 25, seed=2, gain=0.5), SR)
    return a, b


def asset_ids(out: str) -> list[str]:
    return re.findall(r"\bA-\d+\b", out)


def test_full_prep_flow(run, case, two_angles, session):
    a, b = two_angles
    run("case", "add-person", case.slug, "Marcus Delgado", "--role", "victim")
    out = run("asset", "add", case.slug, str(a)).output
    assert "hint device_serial: X60999999" in out
    assert "built audio, proxy" in out
    a_id = asset_ids(out)[0]
    out = run("asset", "add", case.slug, str(b), "--kind", "dashcam", "--no-derive").output
    b_id = asset_ids(out)[0]
    # Adding the same file again is a no-op.
    assert "already stored" in run("asset", "add", case.slug, str(a)).output

    run("asset", "edit", a_id, "--device", "X60999999", "--recorded-at", "2026-11-02T22:14")
    out = run("asset", "prep", case.slug).output
    assert "no HF_TOKEN" in out
    assert f"{a_id}: 2 segments" in out and f"{b_id}: 2 segments" in out
    assert "suggestions (pii_address 1, pii_name 1, profanity 1)" in out
    assert "+4.5" in out or "-4.5" in out  # sync table printed
    off = re.search(rf"{b_id}\s+│\s+dashcam\s+│\s+0:04\.5\s+│\s+(-4\.\d+)", out)
    assert off and float(off.group(1)) == pytest.approx(-4.5, abs=0.01), out

    out = run("asset", "list", case.slug).output
    assert "3 to review / 0 done" in out and "ref" in out and "@0:04.5" in out
    out = run("asset", "show", a_id).output
    assert "device: X60999999" in out and "2 segments, fake-whisper" in out
    out = run("asset", "transcript", a_id).output
    assert "[0:00.5-0:03.7] show me your hands get the fuck out" in out
    srt = run("asset", "transcript", a_id, "--srt").output
    assert "00:00:00,500 --> 00:00:03,700" in srt

    # Flag review
    out = run("flag", "list", "--asset", a_id).output
    ids = re.findall(r"\bF-\d+\b", out)
    assert len(ids) == 3 and "[victim]" in out
    run("flag", "confirm", "--asset", a_id, "--kind", "profanity")
    run("flag", "reject", ids[2], "--note", "business address")
    out = run("flag", "show", ids[2]).output
    assert "suggested → rejected — business address" in out
    out = run("flag", "add", a_id, "--kind", "pii_name", "--start", "0:10", "--end", "10.8").output
    assert "confirmed: pii_name 0:10.0-0:10.8" in out
    out = run("flag", "list", "--case", case.slug, "--status", "all").output
    assert "7 flag(s)" in out and "confirmed (tester)" in out and "rejected (tester)" in out

    # Detect again: decisions stay, only the pending one is re-suggested.
    out = run("asset", "detect", a_id).output
    assert "1 suggestions (pii_name 1); 2 already decided" in out
    statuses = sorted(
        f.status
        for f in session.scalars(
            select(Flag).join(Asset).where(Asset.case_id == case.id, Asset.kind == "bwc")
        )
    )
    assert statuses == ["confirmed", "confirmed", "rejected", "suggested"]


def test_transcribe_refuses_redo_without_force(run, case, two_angles):
    a, _ = two_angles
    a_id = asset_ids(run("asset", "add", case.slug, str(a), "--no-derive").output)[0]
    run("asset", "transcribe", a_id, "--no-diarize")
    res = run("asset", "transcribe", a_id, ok=False)
    assert res.exit_code == 1 and "already transcribed" in res.output
    run("asset", "transcribe", a_id, "--force", "--no-diarize")


def test_bulk_decision_needs_kind_and_flag_list_needs_scope(run, case, two_angles):
    a, _ = two_angles
    a_id = asset_ids(run("asset", "add", case.slug, str(a), "--no-derive").output)[0]
    assert "bulk decisions need" in run("flag", "confirm", "--asset", a_id, ok=False).output
    assert "exactly one of" in run("flag", "list", ok=False).output


def test_add_rejects_document_as_footage(run, case, tmp_path):
    pdf = tmp_path / "x.pdf"
    pdf.write_bytes(b"%PDF-1.4\n")
    res = run("asset", "add", case.slug, str(pdf), ok=False)
    assert "not an audio/video file" in res.output
    assert asset_ids(run("asset", "add", case.slug, str(pdf), "--kind", "report").output)


def test_fetch_refuses_html_and_http(run, case, monkeypatch):
    res = run("asset", "fetch", case.slug, "http://example.invalid/a.mp4", ok=False)
    assert "only https" in res.output


def test_sync_needs_two_angles(run, case, two_angles):
    a, _ = two_angles
    run("asset", "add", case.slug, str(a))
    assert "at least two" in run("asset", "sync", case.slug, ok=False).output


class _GatedDiarizer:
    name = "gated"

    def preflight(self) -> None:
        from casefile.media.transcribe import ASRUnavailable

        raise ASRUnavailable("could not load model (GatedRepoError)")

    def diarize(self, wav):  # pragma: no cover - preflight turns it off
        raise AssertionError("diarize must not run after a failed preflight")


def test_unusable_diarizer_is_dropped_before_transcribing(run, case, two_angles, monkeypatch):
    # Regression: HF_TOKEN set but the extra missing / terms not accepted used to crash
    # *after* a long transcription and lose it.
    monkeypatch.setattr(asset_cli, "make_diarizer", lambda settings: _GatedDiarizer())
    a, _ = two_angles
    a_id = asset_ids(run("asset", "add", case.slug, str(a), "--no-derive").output)[0]
    res = run("asset", "transcribe", a_id)
    assert "speaker labels off" in res.output and "GatedRepoError" in res.output
    assert re.search(rf"{a_id}: \d+ segments", res.output)
