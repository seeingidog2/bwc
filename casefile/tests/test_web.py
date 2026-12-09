"""Web UI: access control, boards, approval ceremony, logging, flag review."""

from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from casefile.enums import FlagStatus, RequestStatus
from casefile.models import Asset, Flag, RequestEvent
from casefile.web.app import create_app
from tests.conftest import make_request
from tests.mediakit import needs_ffmpeg

TOKEN = "test-token"


@pytest.fixture
def app(session):
    @contextmanager
    def nested() -> Iterator:
        with session.begin_nested():
            yield session

    return create_app(session_factory=nested, token=TOKEN)


@pytest.fixture
def anon(app) -> TestClient:
    return TestClient(app, base_url="http://127.0.0.1:8765")


@pytest.fixture
def client(anon) -> TestClient:
    r = anon.get(f"/?token={TOKEN}", follow_redirects=False)
    assert r.status_code == 303 and "token" not in r.headers["location"]
    return anon


def events(session, req) -> list[RequestEvent]:
    return list(session.scalars(select(RequestEvent).where(RequestEvent.request_id == req.id)))


# --- access control ---------------------------------------------------------------------------


def test_needs_the_printed_token(anon):
    assert anon.get("/cases").status_code == 401
    assert anon.get("/?token=wrong").status_code == 401
    assert anon.post("/flags/1/decide", data={"decision": "confirmed"}).status_code == 401


def test_static_needs_no_token(anon):
    assert anon.get("/static/app.css").status_code == 200


def test_foreign_host_refused_even_with_cookie(client):
    # DNS rebinding: evil.example resolving to 127.0.0.1 sends Host: evil.example.
    assert client.get("/cases", headers={"host": "evil.example:8765"}).status_code == 400


def test_cross_site_posts_refused(client, session, case, agency):
    r = make_request(session, case, agency)
    for headers in ({"sec-fetch-site": "cross-site"}, {"origin": "https://evil.example"}):
        res = client.post(
            f"/requests/{r.id}/approve", data={"confirm": f"R-{r.id}"}, headers=headers
        )
        assert res.status_code == 403
    assert r.status == RequestStatus.DRAFTED


# --- boards -----------------------------------------------------------------------------------


def test_boards_render(client, session, case, agency):
    r = make_request(session, case, agency)
    page = client.get("/cases").text
    assert "Test pursuit" in page and "1 drafted" in page
    page = client.get("/requests").text
    assert f"R-{r.id}" in page and "needs your approval" in page
    assert client.get(f"/cases/{case.slug}").status_code == 200
    assert client.get("/cases/nope").status_code == 404


def test_case_status_move(client, session, case):
    client.post(f"/cases/{case.id}/status", data={"status": "requesting"})
    assert case.status == "requesting"
    assert client.post(f"/cases/{case.id}/status", data={"status": "bogus"}).status_code == 400


# --- approval ---------------------------------------------------------------------------------


def test_approve_needs_the_typed_id(client, session, case, agency):
    r = make_request(session, case, agency)
    res = client.post(f"/requests/{r.id}/approve", data={"confirm": "yes"})
    assert res.status_code == 400 and f"type R-{r.id}" in res.text
    assert r.status == RequestStatus.DRAFTED

    res = client.post(f"/requests/{r.id}/approve", data={"confirm": f"r-{r.id}"})
    assert res.status_code == 200 and "approved" in res.text
    assert r.status == RequestStatus.APPROVED
    assert r.approved_body_sha256 == r.body_sha256
    ev = [e for e in events(session, r) if e.to_status == "approved"]
    assert ev and ev[0].actor == "human" and ev[0].actor_name == "tester"


def test_approve_respects_rate_limit_and_logs_override(client, session, case, agency):
    for _ in range(3):  # agency.max_open == 3
        make_request(session, case, agency, RequestStatus.SUBMITTED)
    r = make_request(session, case, agency)
    res = client.post(f"/requests/{r.id}/approve", data={"confirm": f"R-{r.id}"})
    assert res.status_code == 409 and "rate limit" in res.text
    session.refresh(r)
    assert r.status == RequestStatus.DRAFTED

    data = {"confirm": f"R-{r.id}", "override_reason": "court deadline"}
    assert client.post(f"/requests/{r.id}/approve", data=data).status_code == 200
    assert r.status == RequestStatus.APPROVED
    kinds = [e.kind for e in events(session, r)]
    assert "rate_limit_override" in kinds


def test_mark_submitted_and_log(client, session, case, agency):
    r = make_request(session, case, agency, RequestStatus.APPROVED)
    page = client.get(f"/requests/{r.id}").text
    assert "Mark submitted" in page and "Submit it yourself" in page
    res = client.post(
        f"/requests/{r.id}/submitted", data={"portal_ref": "P25-0001", "via": "portal"}
    )
    assert res.status_code == 200
    assert r.status == RequestStatus.SUBMITTED and r.portal_ref == "P25-0001"

    res = client.post(
        f"/requests/{r.id}/log", data={"status": "fee_quoted", "fee_quoted": "$42.50"}
    )
    assert res.status_code == 200
    assert r.status == RequestStatus.FEE_QUOTED and str(r.fee_quoted) == "42.50"
    # Approval and submission only through their own forms.
    res = client.post(f"/requests/{r.id}/log", data={"status": "approved"})
    assert res.status_code == 409
    assert client.post(f"/requests/{r.id}/log", data={}).status_code == 409
    client.post(f"/requests/{r.id}/log", data={"note": "called, they said 2 weeks"})
    page = client.get(f"/requests/{r.id}").text
    assert "called, they said 2 weeks" in page and "submitted → fee quoted" in page


def test_illegal_transition_is_shown_not_applied(client, session, case, agency):
    r = make_request(session, case, agency, RequestStatus.FULFILLED)
    res = client.post(f"/requests/{r.id}/log", data={"status": "denied"})
    assert res.status_code == 409
    session.refresh(r)
    assert r.status == RequestStatus.FULFILLED


# --- flag review ------------------------------------------------------------------------------


@pytest.fixture
def asset(session, case, tmp_path) -> Asset:
    proxy = tmp_path / "p.mp4"
    proxy.write_bytes(bytes(range(256)) * 40)
    a = Asset(
        case_id=case.id,
        kind="bwc",
        uri="file:///x",
        sha256="ab" * 32,
        duration_s=60.0,
        meta={"proxy": str(proxy), "probe": {"has_audio": True}},
    )
    session.add(a)
    session.flush()
    return a


def add_flag(session, a, text="fuck", t0=3.0) -> Flag:
    f = Flag(
        asset_id=a.id,
        kind="profanity",
        t_start=t0,
        t_end=t0 + 0.5,
        payload={"text": text},
        detector="wordlist:x",
    )
    session.add(f)
    session.flush()
    return f


def test_review_page_escapes_transcript_text(client, session, asset):
    add_flag(session, asset, text="</script><script>alert(1)</script>")
    page = client.get(f"/assets/{asset.id}").text
    assert "<script>alert(1)" not in page
    assert "\\u003c/script\\u003e" in page


def test_decide_and_history(client, session, asset):
    f = add_flag(session, asset)
    res = client.post(f"/flags/{f.id}/decide", data={"decision": "confirmed"})
    assert res.status_code == 200 and res.json()["status"] == "confirmed"
    assert f.status == FlagStatus.CONFIRMED and f.reviewed_by == "tester"
    client.post(f"/flags/{f.id}/decide", data={"decision": "rejected"})
    assert [h["to"] for h in f.payload["history"]] == ["confirmed", "rejected"]
    res = client.post(f"/flags/{f.id}/decide", data={"decision": "suggested"})
    assert res.status_code == 400  # can't go back to "suggested"


def test_manual_flag(client, session, asset):
    res = client.post(f"/assets/{asset.id}/flags", data={"kind": "pii_name", "t0": 5, "t1": 6.5})
    assert res.status_code == 200 and res.json()["status"] == "confirmed"
    bad = client.post(f"/assets/{asset.id}/flags", data={"kind": "pii_name", "t0": 6, "t1": 5})
    assert bad.status_code == 400


def test_proxy_supports_range_requests(client, asset):
    res = client.get(f"/assets/{asset.id}/proxy.mp4", headers={"range": "bytes=100-199"})
    assert res.status_code == 206 and len(res.content) == 100
    assert res.content == (bytes(range(256)) * 40)[100:200]


# --- production hand-off (M6) -----------------------------------------------------------------


def test_production_page_and_forms(client, session, case, asset, tmp_path, monkeypatch):
    from casefile.config import get_settings
    from casefile.models import CaseEvent, CasePerson, SpeakerMap, TranscriptSegment

    monkeypatch.setenv("CASEFILE_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    asset.meta = {**asset.meta, "media": True, "probe": {"has_video": True, "has_audio": True}}
    session.add(
        TranscriptSegment(
            asset_id=asset.id,
            t_start=1.0,
            t_end=2.0,
            speaker="SPEAKER_00",
            text="Hands up",
            words=[],
            model="x",
        )
    )
    session.flush()
    page = client.get(f"/cases/{case.slug}/production").text
    assert "timezone is not set" in page and "SPEAKER_00" in page and "Write case.json" in page

    base = f"/cases/{case.slug}"
    r = client.post(f"{base}/incident", data={"timezone": "Mars/Base"})
    assert r.status_code == 400 and "unknown timezone" in r.text
    r = client.post(
        f"{base}/incident",
        data={
            "timezone": "America/New_York",
            "t0": "2025-02-12T18:43:05",
            "anchor_asset": asset.id,
            "anchor_t": "0:12.5",
            "incident_type": "Traffic stop",
            "city": "Tampa",
            "county": "Hillsborough",
            "lat": "27.9",
            "lon": "-82.4",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303 and "Incident%20saved" in r.headers["location"]
    assert case.incident_t0.isoformat() == "2025-02-12T18:43:05-05:00"
    # The form shows t0 to the millisecond, so saving it again does not move the clock.
    case.incident_t0 = case.incident_t0.replace(microsecond=50000)
    session.flush()
    assert 'value="2025-02-12T18:43:05.050"' in client.get(f"{base}/production").text
    assert case.t0_anchor_asset_id == asset.id and case.t0_anchor_s == 12.5

    client.post(f"{base}/people", data={"name": "Pat Quinn", "role": "officer"})
    p = session.query(CasePerson).filter_by(case_id=case.id).one()
    client.post(f"{base}/people/{p.id}", data={"label": "Deputy A", "screen_role": "deputy"})
    assert p.label == "Deputy A" and p.screen_role == "deputy"
    assert client.post(f"{base}/people/{p.id}", data={"age": "3.5"}).status_code == 400

    client.post(f"{base}/assets/{asset.id}/source", data={"person_id": p.id})
    client.post(
        f"{base}/assets/{asset.id}/speakers", data={"speaker": "SPEAKER_00", "person": p.id}
    )
    m = session.query(SpeakerMap).filter_by(asset_id=asset.id).one()
    assert m.person_id == p.id and m.mapped_by == "tester"
    client.post(
        f"{base}/assets/{asset.id}/speakers", data={"speaker": "SPEAKER_00", "person": "omit"}
    )
    assert m.person_id is None

    r = client.post(
        f"{base}/events", data={"act": "contact", "title": "Stop", "asset_id": asset.id}
    )
    assert r.status_code == 400 and "M:SS" in r.text
    client.post(
        f"{base}/events",
        data={"act": "contact", "title": "Stop", "asset_id": asset.id, "t": "0:20"},
    )
    e = session.query(CaseEvent).filter_by(case_id=case.id).one()
    assert e.t_asset == 20.0

    # Still blocked: no agency (no request) and no redaction sign-off.
    r = client.post(f"{base}/export")
    assert r.status_code == 400 and "blockers" in r.text
    page = client.get(f"{base}/production").text
    assert "not scanned" in page and f"/assets/{asset.id}/redact" in page
    r = client.post(f"/assets/{asset.id}/redact/signoff", data={"note": "only agents"})
    assert r.status_code == 400 and "run detection first" in r.text
    asset.meta = {**asset.meta, "redaction_run": {"at": "x", "by": "tester", "tracks": 0}}
    session.flush()
    client.post(f"/assets/{asset.id}/redact/signoff", data={"note": "only agents"})
    assert asset.redaction_signoff["by"] == "tester"
    page = client.get(f"{base}/production").text
    assert "redaction not signed off" not in page and "signed off" in page and "no agency" in page
    assert "0:07.5" in page  # event: 20 s into the file, t0 is 12.5 s into it


def test_production_page_escapes_names(client, session, case):
    from casefile.models import CasePerson

    session.add(CasePerson(case_id=case.id, name="<img src=x onerror=alert(1)>", role="witness"))
    session.flush()
    page = client.get(f"/cases/{case.slug}/production").text
    assert "<img src=x" not in page and "&lt;img src=x" in page


# --- cut page (M7) ------------------------------------------------------------------------------


@pytest.fixture
def cut_client(session, tmp_path, monkeypatch):
    from casefile.config import get_settings
    from tests.test_cut import FakeLLM, FakeSynth

    monkeypatch.setenv("CASEFILE_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()

    @contextmanager
    def nested() -> Iterator:
        with session.begin_nested():
            yield session

    llm = FakeLLM({"text": "Agent A orders the driver out.", "citations": [1]})
    synth = FakeSynth()
    app = create_app(
        session_factory=nested, token=TOKEN, llm_factory=lambda: llm, tts_factory=lambda: synth
    )
    c = TestClient(app, base_url="http://127.0.0.1:8765")
    c.get(f"/?token={TOKEN}")
    c.synth = synth  # type: ignore[attr-defined]
    return c


def test_cut_page_flow(cut_client, session, case, ready):
    from casefile.models import CutShot, ScriptDraft

    c, base = cut_client, f"/cases/{case.slug}"
    a1, a2 = ready["a1"], ready["a2"]
    page = c.get(f"{base}/cut").text
    assert "No shots yet" in page and "Add shot" in page

    r = c.post(
        f"{base}/cut/footage",
        data={"active": a1.id, "t_in": "0:00.5", "t_out": "0:07"},
        follow_redirects=False,
    )
    assert r.status_code == 303 and "Shot%201%20added" in r.headers["location"]
    r = c.post(f"{base}/cut/footage", data={"active": a1.id, "t_in": "8", "t_out": "7"})
    assert r.status_code == 400 and "out must be after in" in r.text
    r = c.post(f"{base}/cut/footage", data={"active": a1.id, "t_in": "nope", "t_out": "7"})
    assert r.status_code == 400 and "in: bad timestamp" in r.text
    c.post(
        f"{base}/cut/footage",
        data={
            "active": a2.id,
            "shown": [a2.id, a1.id],
            "t_in": "3",
            "t_out": "8",
            "layout": "split",
            "show_location": "1",
        },
    )
    c.post(f"{base}/cut/card", data={"card": "casefile", "duration": "6", "position": "1"})
    shots = session.query(CutShot).order_by(CutShot.position).all()
    assert [s.kind for s in shots] == ["card", "footage", "footage"]
    assert shots[2].asset_ids == [a2.id, a1.id] and shots[2].location == ""

    s1 = shots[1]
    c.post(f"{base}/cut/{s1.id}/suggest")
    d = session.query(ScriptDraft).one()
    assert d.author == "llm" and d.is_draft
    page = c.get(f"{base}/cut").text
    assert "Agent A orders the driver out." in page and "LLM · fake/model" in page
    assert f'href="/assets/{a1.id}#t=1.0"' in page  # the citation links to the moment

    r = c.post(f"/cases/{case.slug}/narration/{d.id}/voice", follow_redirects=False)
    assert r.status_code == 303 and "characters%20billed" in r.headers["location"]
    assert c.synth.calls == 1
    assert c.get(f"/narration/{d.id}.mp3").content == c.synth.audio
    c.post(f"/cases/{case.slug}/narration/{d.id}/approve", data={"decision": "approve"})
    assert not d.is_draft and d.approved_by == "tester"

    c.post(
        f"/cases/{case.slug}/narration/{d.id}/update",
        data={"text": "Agent A orders him out.", "at": "1", "shot": s1.id},
    )
    assert d.is_draft and d.tts is None  # edited text: draft again, take dropped

    c.post(f"{base}/cut/{shots[0].id}/move", data={"delta": "2"})
    assert [s.kind for s in session.query(CutShot).order_by(CutShot.position)] == [
        "footage",
        "footage",
        "card",
    ]
    r = c.post(f"{base}/cut/{s1.id}/delete", follow_redirects=False)
    assert "narration%20blocks%20are%20kept" in r.headers["location"]
    assert d.shot_id is None


def test_cut_page_escapes_narration(cut_client, session, case, ready):
    from casefile.production import cut

    sh = cut.add_footage(session, case, active=ready["a1"], t_in=0, t_out=5, by="t")
    cut.add_narration(session, case, sh, "<script>alert(1)</script>", 0)
    page = cut_client.get(f"/cases/{case.slug}/cut").text
    assert "<script>alert(1)" not in page and "&lt;script&gt;alert(1)" in page


def test_advisory_form(client, session, case):
    client.post(
        f"/cases/{case.slug}/advisory", data={"items": "- Graphic content\n\n• A person is shot\n"}
    )
    assert case.advisory == ["Graphic content", "A person is shot"]
    assert (
        "Graphic content\nA person is shot</textarea>"
        in client.get(f"/cases/{case.slug}/production").text
    )


# --- redaction page (M8) ------------------------------------------------------------------------


@needs_ffmpeg
def test_redaction_page_flow(client, session, case, settings, tmp_path):
    import numpy as np

    from casefile.enums import RecordKind
    from casefile.media import prep
    from casefile.models import RedactionTrack
    from casefile.redact import review
    from tests.mediakit import make_video
    from tests.test_redact import FakeFaces

    sr = 48000
    src = make_video(tmp_path / "v.mp4", 0.5 * np.sin(np.arange(sr * 3) / sr * 1900), sr)
    a = prep.add_asset(session, case, src, RecordKind.BWC, settings).asset
    page = client.get(f"/assets/{a.id}/redact").text
    assert "Not scanned yet" in page and f"casefile redact detect {a.id}" in page

    (tr,) = review.detect(session, a, prep.original_path(a), [FakeFaces()], settings, by="t")
    page = client.get(f"/assets/{a.id}/redact").text
    assert f'id="r-{tr.id}"' in page and f"/redact/thumbs/{tr.id}.jpg" in page
    assert client.get(f"/redact/thumbs/{tr.id}.jpg").headers["content-type"] == "image/jpeg"

    r = client.post(
        f"/assets/{a.id}/redact/tracks/{tr.id}", data={"status": "keep", "note": "officer"}
    )
    j = r.json()
    assert j["track"]["status"] == "keep" and j["state"]["keep"] == 1 and tr.decided_by == "tester"
    r = client.post(f"/assets/{a.id}/redact/tracks/{tr.id}", data={"status": "maybe"})
    assert r.status_code == 400 and "status" in r.json()["error"]

    r = client.post(
        f"/assets/{a.id}/redact/manual",
        data={"t": "2.0", "x": "0.1", "y": "0.1", "w": "0.2", "h": "0.1", "kind": "plate"},
    )
    m = session.get(RedactionTrack, r.json()["track"]["id"])
    assert m.source == "manual" and m.status == "blur"
    r = client.post(
        f"/assets/{a.id}/redact/manual",
        data={"t": "2.5", "x": "0.1", "y": "0.1", "w": "0.2", "h": "0.1", "track": tr.id},
    )
    assert r.status_code == 400 and "drawn by hand" in r.json()["error"]

    r = client.post(
        f"/assets/{a.id}/redact/signoff", data={"note": "watched"}, follow_redirects=False
    )
    assert r.status_code == 303 and review.state(session, a).signed
    r = client.post(f"/assets/{a.id}/redact/tracks/{tr.id}/delete")
    assert r.status_code == 400 and "decided, not deleted" in r.text
    client.post(f"/assets/{a.id}/redact/tracks/{m.id}/delete")
    assert review.state(session, a).stale  # a track went away after the sign-off


def test_redaction_thumb_route_stays_in_its_folder(client, session, case, tmp_path):
    from casefile.models import Asset, RedactionTrack

    a = Asset(
        case_id=case.id,
        kind="bwc",
        uri="file:///x",
        sha256="f" * 64,
        meta={"probe": {"has_video": True}},
    )
    session.add(a)
    session.flush()
    secret = tmp_path / "secret.jpg"
    secret.write_bytes(b"x")
    t = RedactionTrack(
        asset_id=a.id,
        kind="face",
        source="auto",
        t_start=0,
        t_end=1,
        boxes=[[0, 0, 0, 0.1, 0.1]],
        thumb=str(secret),
        created_by="t",
    )
    session.add(t)
    session.flush()
    assert client.get(f"/redact/thumbs/{t.id}.jpg").status_code == 404
