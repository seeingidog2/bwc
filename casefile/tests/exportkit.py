"""Shared fixtures for export / cut tests: a case that passes the export checklist."""

from datetime import UTC, datetime, timedelta

import pytest

from casefile.config import get_settings
from casefile.enums import FlagStatus, RecordKind, RequestStatus
from casefile.models import (
    Asset,
    CaseEvent,
    CasePerson,
    Flag,
    SpeakerMap,
    SyncOffset,
    TranscriptSegment,
)
from tests.conftest import make_request

T0 = datetime(2025, 2, 13, 0, 43, 0, tzinfo=UTC)


def reviewed(session, a, by: str = "tester") -> None:
    """Mark a video asset as scanned (no tracks found) and signed off, as M8 requires."""
    from casefile.redact import review

    a.meta = {
        **(a.meta or {}),
        "redaction_run": {"at": "2026-12-07T12:00:00+00:00", "by": by, "tracks": 0},
    }
    session.flush()
    review.sign_off(session, a, by=by, now=T0)


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("CASEFILE_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    return get_settings()


def W(text: str, start: float, step: float = 0.3) -> list[dict]:
    return [
        {"w": w, "start": round(start + i * step, 3), "end": round(start + (i + 1) * step, 3)}
        for i, w in enumerate(text.split())
    ]


def seg(session, a, t, text, speaker="SPEAKER_00"):
    ws = W(text, t)
    g = TranscriptSegment(
        asset_id=a.id,
        t_start=t,
        t_end=ws[-1]["end"],
        speaker=speaker,
        text=text,
        words=ws,
        model="fake",
    )
    session.add(g)
    return g


def flag(session, a, kind, t0, t1, status=FlagStatus.CONFIRMED, raw=None):
    f = Flag(
        asset_id=a.id,
        kind=kind,
        t_start=t0,
        t_end=t1,
        detector="test",
        payload={"raw": raw} if raw else {},
        status=status,
        reviewed_at=None if status == FlagStatus.SUGGESTED else T0,
        reviewed_by=None if status == FlagStatus.SUGGESTED else "tester",
    )
    session.add(f)
    session.flush()
    return f


def media_asset(session, case, n, kind=RecordKind.BWC, **kw):
    a = Asset(
        case_id=case.id,
        kind=kind,
        uri=f"file:///x{n}",
        sha256=f"{n:02d}" * 32,
        duration_s=60.0,
        meta={"media": True, "probe": {"has_video": True, "has_audio": True}},
        **kw,
    )
    session.add(a)
    session.flush()
    return a


@pytest.fixture
def ready(session, case, agency):
    """A case that passes the checklist: two synced angles, people, speakers, flags reviewed."""
    case.state = "TX"
    case.incident_t0 = T0
    case.timezone = "America/Chicago"
    case.incident_type = "Use of force"
    case.city, case.county, case.lat, case.lon = "Brownsville", "Cameron", 25.9, -97.5
    req = make_request(session, case, agency, RequestStatus.FULFILLED)
    dep = CasePerson(
        case_id=case.id,
        name="Dana Whitfield",
        role="officer",
        label="Agent A",
        screen_role="officer",
    )
    sub = CasePerson(
        case_id=case.id,
        name="Marcus Delgado",
        role="subject",
        label="Driver",
        screen_role="suspect",
        age=34,
    )
    session.add_all([dep, sub])
    session.flush()
    a1 = media_asset(
        session,
        case,
        1,
        recorded_at=T0 + timedelta(seconds=30),
        person_id=dep.id,
        request_id=req.id,
    )
    a2 = media_asset(session, case, 2)
    reviewed(session, a1)
    reviewed(session, a2)
    session.add_all(
        [
            SyncOffset(
                case_id=case.id,
                asset_id=a1.id,
                ref_asset_id=a1.id,
                offset_s=0.0,
                confident=True,
                method="onset_xcorr+gcc_phat",
            ),
            SyncOffset(
                case_id=case.id,
                asset_id=a2.id,
                ref_asset_id=a1.id,
                offset_s=-2.0,
                confident=True,
                method="onset_xcorr+gcc_phat",
            ),
        ]
    )
    seg(session, a1, 1.0, "Get the fuck out now")  # fuck = 1.6-1.9
    seg(session, a1, 5.0, "Is that you Marcus Delgado", "SPEAKER_01")  # name = 5.9-6.5
    seg(session, a2, 3.0, "Copy that", "SPEAKER_00")
    f_prof = flag(session, a1, "profanity", 1.5, 2.0, raw=[1.6, 1.9])
    f_name = flag(session, a1, "pii_name", 5.65, 6.75, raw=[5.9, 6.5])
    flag(session, a1, "profanity", 3.0, 3.2, status=FlagStatus.REJECTED)
    for a, spk, p in ((a1, "SPEAKER_00", dep), (a1, "SPEAKER_01", sub), (a2, "SPEAKER_00", dep)):
        session.add(SpeakerMap(asset_id=a.id, speaker=spk, person_id=p.id, mapped_by="tester"))
    session.add(
        CaseEvent(
            case_id=case.id,
            act="contact",
            title="Agents approach the car",
            asset_id=a2.id,
            t_asset=2.0,
            created_by="tester",
        )
    )
    session.flush()
    return {"a1": a1, "a2": a2, "dep": dep, "sub": sub, "f_prof": f_prof, "f_name": f_name}
