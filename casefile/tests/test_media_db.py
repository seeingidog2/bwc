"""Asset ingest, transcription storage, flag lifecycle and case sync against Postgres."""

import os
import stat
from datetime import UTC, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from casefile.config import get_settings
from casefile.enums import FlagKind, FlagStatus, PersonRole, RecordKind
from casefile.media import prep
from casefile.media.prep import PrepError
from casefile.media.store import uri_path
from casefile.media.transcribe import Turn
from casefile.models import Asset, CasePerson, Flag, SyncOffset, TranscriptSegment
from tests.audiokit import SR, scene, take
from tests.mediakit import FakeDiarizer, FakeTranscriber, make_video, needs_ffmpeg

pytestmark = needs_ffmpeg


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("CASEFILE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("CASEFILE_NER_MODEL", "")  # spaCy covered in test_flags
    get_settings.cache_clear()
    return get_settings()


@pytest.fixture(scope="module")
def clips(tmp_path_factory):
    """Two angles of one scene (B starts 7.25 s after A) and an unrelated clip."""
    d = tmp_path_factory.mktemp("clips")
    world = scene(60, seed=21)
    a = make_video(
        d / "Axon_Body_3_Video_2026-11-02_2214_X60123456.mp4",
        take(world, 0, 30, seed=1),
        SR,
        creation_time="2026-11-03T03:14:00Z",
    )
    b = make_video(d / "dashcam.mp4", take(world, 7.25, 30, seed=2, gain=0.4, colour=True), SR)
    other = make_video(d / "other.mp4", take(scene(20, seed=99), 0, 20, seed=3), SR)
    return {"a": a, "b": b, "other": other}


def add(session, case, path, settings, kind=RecordKind.BWC, **kw):
    return prep.add_asset(session, case, path, kind, settings, **kw)


# --- add / store / derive -------------------------------------------------------------------


def test_add_asset_stores_content_addressed_read_only(session, case, clips, settings):
    r = add(session, case, clips["a"], settings)
    a = r.asset
    assert r.created and a.kind == "bwc" and a.duration_s == pytest.approx(30, abs=0.2)
    stored = uri_path(a.uri)
    assert stored.name == f"{a.sha256}.mp4" and stored.parent.name == a.sha256[:2]
    assert not stat.S_IMODE(os.stat(stored).st_mode) & 0o222  # read-only
    assert clips["a"].exists()  # copied, not moved
    assert (a.original_filename or "").startswith("Axon_Body_3")
    # Hints are recorded but never promoted to facts.
    assert r.hints["device_serial"] == "X60123456"
    assert r.hints["datetime"] == "2026-11-02T22:14:00"
    assert r.hints["container_creation_time"].startswith("2026-11-03T03:14")
    assert a.device_id is None and a.recorded_at is None
    assert a.meta["probe"]["has_video"] and a.meta["probe"]["has_audio"]


def test_add_asset_is_idempotent_and_case_scoped(session, case, clips, settings):
    first = add(session, case, clips["a"], settings).asset
    again = add(session, case, clips["a"], settings)
    assert not again.created and again.asset.id == first.id
    from casefile.models import Case

    other = Case(slug="other-case", title="Other", state="FL")
    session.add(other)
    session.flush()
    with pytest.raises(PrepError, match="another case"):
        add(session, other, clips["a"], settings)


def test_add_refuses_non_media_as_footage_but_stores_documents(session, case, tmp_path, settings):
    pdf = tmp_path / "report.pdf"
    pdf.write_bytes(b"%PDF-1.4\n% not really\n")
    with pytest.raises(PrepError, match="not an audio/video"):
        add(session, case, pdf, settings)
    a = add(session, case, pdf, settings, kind=RecordKind.REPORT).asset
    assert a.meta["media"] is False and a.duration_s is None
    assert prep.derive(a, settings) == []


def test_derive_builds_wav_and_proxy_once(session, case, clips, settings):
    a = add(session, case, clips["a"], settings).asset
    assert prep.derive(a, settings) == ["audio", "proxy"]
    assert uri_path("file://" + a.meta["audio"]).exists()
    assert prep.derive(a, settings) == []  # cached
    assert prep.derive(a, settings, force=True) == ["audio", "proxy"]


# --- transcription --------------------------------------------------------------------------


def test_transcribe_stores_segments_with_speakers(session, case, clips, settings):
    case.people.append(CasePerson(name="Marcus Delgado", role=PersonRole.VICTIM))
    session.flush()
    a = add(session, case, clips["a"], settings).asset
    fake = FakeTranscriber()
    dz = FakeDiarizer([Turn(0, 3.5, "SPEAKER_00"), Turn(3.6, 20, "SPEAKER_01")])
    n = prep.transcribe_asset(session, a, case, fake, settings, diarizer=dz)
    assert n == 2
    segs = prep.segments(session, a)
    assert [g.speaker for g in segs] == ["SPEAKER_00", "SPEAKER_01"]
    assert segs[0].model == "fake-whisper+fake-pyannote"
    assert segs[1].words[0] == {"w": "my", "start": 4.0, "end": 4.4, "p": 0.9}
    # Names prime Whisper's spelling (local model).
    assert fake.calls[0]["prompt"] == "Names: Marcus Delgado."
    assert a.meta["transcript"]["speakers"] == ["SPEAKER_00", "SPEAKER_01"]
    with pytest.raises(PrepError, match="already transcribed"):
        prep.transcribe_asset(session, a, case, fake, settings)
    prep.transcribe_asset(session, a, case, FakeTranscriber([(1, "redo")]), settings, force=True)
    assert [g.text for g in prep.segments(session, a)] == ["redo"]


class _BrokenDiarizer:
    name = "broken"

    def diarize(self, wav):
        raise ModuleNotFoundError("No module named 'torch'")


def test_diarizer_failure_keeps_the_transcript(session, case, clips, settings):
    a = add(session, case, clips["a"], settings).asset
    n = prep.transcribe_asset(
        session, a, case, FakeTranscriber(), settings, diarizer=_BrokenDiarizer()
    )
    assert n == 2
    segs = prep.segments(session, a)
    assert all(g.speaker is None for g in segs)
    assert segs[0].model == "fake-whisper"  # not labelled as diarized
    meta = a.meta["transcript"]
    assert meta["diarized"] is False
    assert meta["diarize_error"] == "ModuleNotFoundError: No module named 'torch'"


def test_transcribe_needs_audio(session, case, tmp_path, settings):
    pdf = tmp_path / "cad.pdf"
    pdf.write_bytes(b"%PDF-1.4\n")
    a = add(session, case, pdf, settings, kind=RecordKind.CAD).asset
    with pytest.raises(PrepError, match="no audio"):
        prep.transcribe_asset(session, a, case, FakeTranscriber(), settings)


# --- flags ------------------------------------------------------------------------------------


@pytest.fixture
def transcribed(session, case, clips, settings):
    case.people.append(CasePerson(name="Marcus Delgado", role=PersonRole.VICTIM))
    case.people.append(CasePerson(name="Dana Whitfield", role=PersonRole.OFFICER))
    session.flush()
    a = add(session, case, clips["a"], settings).asset
    prep.transcribe_asset(session, a, case, FakeTranscriber(), settings)
    return a


def flags(session, a, status=None):
    q = select(Flag).where(Flag.asset_id == a.id)
    if status:
        q = q.where(Flag.status == status)
    return list(session.scalars(q.order_by(Flag.t_start)))


def test_flag_asset_creates_padded_suggestions(session, case, transcribed, settings):
    run = prep.flag_asset(session, transcribed, prep.detect_config(case, settings), settings)
    fs = flags(session, transcribed)
    assert run.created == len(fs) == 3
    assert [f.kind for f in fs] == ["profanity", "pii_name", "pii_address"]
    prof = fs[0]
    assert prof.status == "suggested" and prof.reviewed_at is None
    # "fuck" is word index 6 of the first line: 0.5 + 6*0.4 = 2.9 .. 3.3, padded by 0.1
    assert (prof.t_start, prof.t_end) == pytest.approx((2.8, 3.4))
    assert prof.payload["raw"] == [2.9, 3.3] and prof.payload["action"] == "mute"
    assert fs[1].payload["text"] == "Marcus Delgado" and fs[1].payload["role"] == "victim"
    assert fs[1].payload["segment_ids"]


def test_rerun_keeps_decisions_and_does_not_resuggest(session, case, transcribed, settings):
    cfg = prep.detect_config(case, settings)
    prep.flag_asset(session, transcribed, cfg, settings)
    prof, _name, addr = flags(session, transcribed)
    prep.review_flag(session, prof, FlagStatus.CONFIRMED, "ian")
    prep.review_flag(session, addr, FlagStatus.REJECTED, "ian", "public business address")
    manual = prep.add_manual_flag(session, transcribed, FlagKind.PII_OTHER, 10, 11, "ian")
    run = prep.flag_asset(session, transcribed, cfg, settings)
    assert run.replaced == 1  # only the pending name suggestion
    assert run.created == 1 and run.covered == 2
    fs = flags(session, transcribed)
    assert sorted((f.kind, f.status) for f in fs) == sorted(
        [
            ("profanity", "confirmed"),
            ("pii_address", "rejected"),
            ("pii_name", "suggested"),
            ("pii_other", "confirmed"),
        ]
    )
    assert manual in fs


def test_retranscribe_drops_pending_suggestions_only(session, case, transcribed, settings):
    prep.flag_asset(session, transcribed, prep.detect_config(case, settings), settings)
    first = flags(session, transcribed)[0]
    prep.review_flag(session, first, FlagStatus.CONFIRMED, "ian")
    prep.transcribe_asset(session, transcribed, case, FakeTranscriber(), settings, force=True)
    assert [(f.id, f.status) for f in flags(session, transcribed)] == [(first.id, "confirmed")]


def test_review_history_and_redecision(session, case, transcribed, settings):
    prep.flag_asset(session, transcribed, prep.detect_config(case, settings), settings)
    f = flags(session, transcribed)[0]
    prep.review_flag(session, f, FlagStatus.CONFIRMED, "ian")
    prep.review_flag(session, f, FlagStatus.REJECTED, "sam", "bleeped in source already")
    assert f.status == "rejected" and f.reviewed_by == "sam"
    hist = f.payload["history"]
    assert [(h["from"], h["to"], h["by"]) for h in hist] == [
        ("suggested", "confirmed", "ian"),
        ("confirmed", "rejected", "sam"),
    ]
    assert hist[1]["note"] == "bleeped in source already"
    with pytest.raises(PrepError):
        prep.review_flag(session, f, FlagStatus.SUGGESTED, "ian")


def test_db_enforces_reviewed_iff_decided(session, transcribed):
    session.add(
        Flag(
            asset_id=transcribed.id,
            kind="profanity",
            t_start=1,
            t_end=2,
            detector="x",
            status="confirmed",
        )
    )
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


def test_manual_flag_validation(session, transcribed):
    with pytest.raises(PrepError, match="after start"):
        prep.add_manual_flag(session, transcribed, FlagKind.PII_NAME, 5, 5, "ian")
    with pytest.raises(PrepError, match="past the end"):
        prep.add_manual_flag(session, transcribed, FlagKind.PII_NAME, 99, 100, "ian")


def test_flag_needs_transcript(session, case, clips, settings):
    a = add(session, case, clips["b"], settings, kind=RecordKind.DASHCAM).asset
    with pytest.raises(PrepError, match="no transcript"):
        prep.flag_asset(session, a, prep.detect_config(case, settings), settings)


# --- sync ---------------------------------------------------------------------------------------


def test_sync_case_stores_offsets(session, case, clips, settings):
    a = add(session, case, clips["a"], settings).asset
    b = add(session, case, clips["b"], settings, kind=RecordKind.DASHCAM).asset
    a.recorded_at = datetime(2026, 11, 2, 22, 14, 0, tzinfo=UTC)
    b.recorded_at = datetime(2026, 11, 2, 22, 14, 30, tzinfo=UTC)  # wrong clock: +30 s
    for x in (a, b):
        prep.derive(x, settings, proxy=False)
    rows = prep.sync_case(session, case, settings, ref=a)
    by = {r.asset.id: r for r in rows}
    # B started 7.25 s after A → offset -7.25 (AAC adds a few ms of priming; allow 5 ms).
    assert by[b.id].placed.offset_s == pytest.approx(-7.25, abs=0.005)
    offs = {o.asset_id: o for o in session.scalars(select(SyncOffset))}
    assert offs[a.id].offset_s == 0 and offs[a.id].ref_asset_id == a.id
    assert offs[b.id].confident and offs[b.id].peak_ratio > 3
    assert offs[b.id].meta["metadata_offset_s"] == -30.0
    assert offs[b.id].meta["metadata_disagrees"] is True
    assert offs[b.id].meta["source"] == "audio"  # confident audio beats a wrong clock
    # Re-running replaces the table rather than appending.
    prep.sync_case(session, case, settings, ref=a)
    assert len(list(session.scalars(select(SyncOffset)))) == 2


def test_sync_flags_unrelated_angle_as_not_confident(session, case, clips, settings):
    a = add(session, case, clips["a"], settings).asset
    o = add(session, case, clips["other"], settings).asset
    rows = {r.asset.id: r for r in prep.sync_case(session, case, settings)}
    assert rows[a.id].placed.confident  # longest = reference
    assert not rows[o.id].placed.confident


def test_sync_falls_back_to_clocks_when_audio_has_nothing(session, case, clips, settings):
    # Live case (CBP Brownsville): the angles' shared minutes were silent pre-event buffer,
    # so the best audio peak was noise. Operator-set clocks are the better estimate.
    a = add(session, case, clips["a"], settings).asset
    o = add(session, case, clips["other"], settings).asset
    a.recorded_at = datetime(2025, 2, 12, 19, 43, 31, 50000, tzinfo=UTC)
    o.recorded_at = datetime(2025, 2, 12, 19, 43, 32, 980000, tzinfo=UTC)
    rows = {r.asset.id: r for r in prep.sync_case(session, case, settings, ref=a)}
    assert rows[o.id].source == "recorded_at"
    assert rows[o.id].offset_s == pytest.approx(-1.93)
    off = session.scalars(select(SyncOffset).where(SyncOffset.asset_id == o.id)).one()
    assert off.offset_s == pytest.approx(-1.93) and off.method == "recorded_at"
    assert not off.confident  # a clock estimate is never "confident"
    assert off.meta["audio_offset_s"] == pytest.approx(rows[o.id].placed.offset_s, abs=1e-4)
    assert off.meta["source"] == "recorded_at"


def test_sync_needs_two_tracks(session, case, clips, settings):
    add(session, case, clips["a"], settings)
    with pytest.raises(PrepError, match="at least two"):
        prep.sync_case(session, case, settings)


def test_asset_rows_cascade(session, transcribed):
    assert session.scalars(select(TranscriptSegment)).first() is not None
    session.delete(transcribed)
    session.flush()
    assert session.scalars(select(TranscriptSegment)).first() is None
    assert session.get(Asset, transcribed.id) is None
