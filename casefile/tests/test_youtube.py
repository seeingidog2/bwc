"""M9: YouTube linking, sync (fake API: no network) and the ROI math."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from casefile.cli import youtube as youtube_cli
from casefile.enums import RequestStatus
from casefile.models import Agency, Case, Video, VideoMetric
from casefile.publish import roi
from casefile.publish import youtube as yt
from tests.conftest import make_request

MINE = "UCmine"
TODAY = date(2026, 12, 9)
NOW = datetime(2026, 12, 9, 12, tzinfo=UTC)
VID, VID2 = "dQw4w9WgXcQ", "abcdefghijk"


class FakeApi:
    def __init__(self, items=None, days=None, monetized=True, fail=()):
        self.items = items or {}
        self.days = days or {}  # id -> {date: views}
        self.monetized = monetized
        self.fail = set(fail)
        self.calls: list[tuple[str, date, date, bool]] = []

    def my_channel_id(self):
        return MINE

    def videos(self, ids):
        return [self.items[i] for i in ids if i in self.items]

    def daily(self, video_id, start, end, *, monetary):
        self.calls.append((video_id, start, end, monetary))
        if video_id in self.fail:
            raise yt.YouTubeError("boom")
        if monetary and not self.monetized:
            raise yt.MonetaryUnavailable("403")
        out = []
        for d, views in sorted(self.days.get(video_id, {}).items()):
            if start <= d <= end:
                r = {"day": d.isoformat(), "views": views, "estimatedMinutesWatched": views * 2,
                     "averageViewDuration": 120, "subscribersGained": 1}  # fmt: skip
                if monetary:
                    r["estimatedRevenue"] = views / 1000
                out.append(r)
        return out


def item(vid, *, published="2026-11-01T15:00:00Z", views=1000, channel=MINE, title="Ep"):
    return {
        "id": vid,
        "snippet": {"title": title, "publishedAt": published, "channelId": channel},
        "contentDetails": {"duration": "PT12M30S"},
        "statistics": {"viewCount": str(views), "likeCount": "40"},  # comments hidden
        "status": {"privacyStatus": "public"},
    }


@pytest.mark.parametrize(
    "ref",
    [
        VID,
        f"https://www.youtube.com/watch?v={VID}&t=30s",
        f"https://youtu.be/{VID}?si=x",
        f"youtube.com/shorts/{VID}",
        f"https://m.youtube.com/watch?feature=share&v={VID}",
        f"https://www.youtube.com/live/{VID}",
        f"https://studio.youtube.com/video/{VID}/edit",
        f"https://www.youtube.com/embed/{VID}",
    ],
)
def test_parse_video_id(ref):
    assert yt.parse_video_id(ref) == VID


@pytest.mark.parametrize(
    "ref",
    [
        "",
        "short",
        "https://vimeo.com/123",
        "https://youtube.com/watch?v=bad",
        "https://youtube.com/@chan",
    ],
)
def test_parse_video_id_rejects(ref):
    with pytest.raises(yt.YouTubeError):
        yt.parse_video_id(ref)


def test_iso_duration():
    assert yt.iso_duration_s("PT12M30S") == 750
    assert yt.iso_duration_s("PT1H") == 3600
    assert yt.iso_duration_s("P1DT1S") == 86401
    assert yt.iso_duration_s(None) is None


def test_link_is_idempotent_and_checks_the_bundle(session, case, tmp_path):
    other = Case(slug="other", title="Other", state="FL")
    session.add(other)
    session.flush()
    b = tmp_path / "bundle"
    b.mkdir()
    (b / "manifest.json").write_text(json.dumps({"case": case.slug}))
    v = yt.link(session, f"https://youtu.be/{VID}", [case], by="ed", bundle=b)
    assert v.title == VID and len(v.export_manifest_sha256 or "") == 64
    assert yt.link(session, VID, [case, other], by="ed").id == v.id
    assert sorted(yt.case_ids(session, v)) == sorted([case.id, other.id])
    with pytest.raises(yt.YouTubeError, match="bundle is for case"):
        yt.link(session, VID, [other], by="ed", bundle=b)
    assert yt.unlink(session, VID, other)
    assert yt.case_ids(session, v) == [case.id]
    assert yt.unlink(session, VID)
    assert session.scalar(select(Video)) is None


def test_sync_fills_details_and_days(session, case):
    yt.link(session, VID, [case], by="ed")
    days = {date(2026, 11, 1) + timedelta(days=i): 100 for i in range(36)}
    api = FakeApi({VID: item(VID)}, {VID: days})
    rep = yt.sync(session, api, today=TODAY, now=NOW)
    v = session.scalar(select(Video))
    assert (rep.videos, rep.days) == (1, 36)
    assert v.title == "Ep" and v.duration_s == 750 and v.privacy_status == "public"
    assert v.lifetime == {"viewCount": 1000, "likeCount": 40}
    assert v.sync_note is None and v.synced_at == NOW
    m = session.get(VideoMetric, (v.id, date(2026, 11, 2)))
    assert m.views == 100 and m.watch_minutes == 200 and m.estimated_revenue == pytest.approx(0.1)
    assert api.calls[0][1:] == (date(2026, 11, 1), TODAY, True)

    # second run: only the revision window is fetched again, rows are updated not duplicated
    api.days[VID][date(2026, 12, 5)] = 999
    yt.sync(session, api, today=TODAY, now=NOW, refetch_days=10)
    assert api.calls[-1][1] == TODAY - timedelta(days=10)
    assert session.get(VideoMetric, (v.id, date(2026, 12, 5))).views == 999
    assert len(list(session.scalars(select(VideoMetric)))) == 36

    yt.sync(session, api, today=TODAY, now=NOW, full=True)
    assert api.calls[-1][1] == date(2026, 11, 1)


def test_sync_without_revenue_keeps_what_it_had(session, case):
    yt.link(session, VID, [case], by="ed")
    d = date(2026, 12, 1)
    api = FakeApi({VID: item(VID)}, {VID: {d: 500}})
    yt.sync(session, api, today=TODAY, now=NOW)
    api.monetized = False
    rep = yt.sync(session, api, today=TODAY, now=NOW)
    v = session.scalar(select(Video))
    assert rep.no_revenue == [VID] and "revenue not available" in (v.sync_note or "")
    assert [c[3] for c in api.calls[-2:]] == [True, False]
    assert session.get(VideoMetric, (v.id, d)).estimated_revenue == pytest.approx(0.5)


def test_sync_reports_missing_foreign_and_failing(session, case):
    for vid in (VID, VID2, "zzzzzzzzzzz"):
        yt.link(session, vid, [case], by="ed")
    api = FakeApi({VID: item(VID, channel="UCother"), VID2: item(VID2)}, fail={VID2})
    rep = yt.sync(session, api, today=TODAY, now=NOW)
    assert rep.missing == ["zzzzzzzzzzz"] and rep.not_mine == [VID]
    assert rep.errors and VID2 in rep.errors[0]
    assert all(c[0] == VID2 for c in api.calls)  # no analytics for another channel's video
    foreign = session.scalar(select(Video).where(Video.youtube_id == VID))
    assert foreign.lifetime["viewCount"] == 1000 and "another channel" in foreign.sync_note


def test_sync_only_selected(session, case):
    yt.link(session, VID, [case], by="ed")
    yt.link(session, VID2, [case], by="ed")
    api = FakeApi({VID: item(VID), VID2: item(VID2)})
    assert yt.sync(session, api, today=TODAY, now=NOW, only=[VID2]).videos == 1


# ---------------------------------------------------------------------------------- ROI


def _req(session, case, agency, status, *, fee=None, submitted=None, fulfilled=None):
    r = make_request(session, case, agency, status, submitted_at=submitted)
    r.fee_paid = Decimal(fee) if fee is not None else None
    r.fulfilled_at = fulfilled
    session.flush()
    return r


def _video(session, vid, cases, *, views, published=datetime(2026, 10, 1, tzinfo=UTC),
           daily=(), revenue=None):  # fmt: skip
    v = yt.link(session, vid, cases, by="t")
    v.published_at, v.lifetime = published, {"viewCount": views}
    for i, n in enumerate(daily):
        day = published.date() + timedelta(days=i)
        session.add(VideoMetric(video_id=v.id, day=day, views=n, watch_minutes=n * 3.0,
                                estimated_revenue=revenue))  # fmt: skip
    session.flush()
    return v


def test_roi_math(session, case, agency):
    """Two agencies, three cases, a video shared by two cases, a denied request."""
    other = Agency(state="FL", name="Other PD")
    session.add(other)
    case.incident_type = "Pursuit"
    c2 = Case(slug="c2", title="C2", state="FL", incident_type="Pursuit")
    c3 = Case(slug="c3", title="C3", state="FL", incident_type="Traffic stop")
    session.add_all([c2, c3])
    session.flush()
    t = datetime(2026, 9, 1, tzinfo=UTC)
    # case 1: footage from both agencies; 10 and 30 days; $20 + $0
    _req(session, case, agency, RequestStatus.FULFILLED, fee="20", submitted=t,
         fulfilled=t + timedelta(days=10))  # fmt: skip
    _req(session, case, other, RequestStatus.PARTIALLY_FULFILLED, submitted=t,
         fulfilled=t + timedelta(days=30))  # fmt: skip
    # case 2: agency only, 20 days, $10
    _req(session, c2, agency, RequestStatus.FULFILLED, fee="10", submitted=t,
         fulfilled=t + timedelta(days=20))  # fmt: skip
    # case 3: denied after paying $5 (a dead end: still a cost)
    _req(session, c3, other, RequestStatus.DENIED, fee="5", submitted=t)
    _video(session, VID, [case], views=3000, daily=[10] * 40, revenue=0.5)
    _video(session, VID2, [case, c2], views=1000, daily=[5] * 10)  # 10 days of data only

    rep = roi.build(session, today=TODAY, window_days=28)
    cases = {c.slug: c for c in rep.cases}
    c1 = cases["test-pursuit"]
    assert c1.videos == 2 and c1.views == 3500 and c1.fees == 20 and c1.wait_days == 30
    assert c1.views_per_dollar == 175 and c1.views_per_day_waited == pytest.approx(3500 / 30)
    assert c1.agencies == ["Other PD", "Test County Sheriff's Office"]
    assert c1.revenue == pytest.approx(40 * 0.5)  # 40 days x $0.50; the other video has none
    assert c1.views_window == pytest.approx(28 * 10 + 10 * 5 / 2)
    assert cases["c2"].views == 500 and cases["c2"].views_per_dollar == 50
    assert cases["c3"].views == 0 and not cases["c3"].published and cases["c3"].fees == 5

    ag = {g.name: g for g in rep.agencies}
    a, o = ag["Test County Sheriff's Office"], ag["Other PD"]
    assert a.views == 3500 / 2 + 500 and a.fees == 30 and a.published == 2
    assert a.wait_days_total == 30 and a.median_wait_days == 15
    assert a.views_per_dollar == pytest.approx(2250 / 30)
    assert o.views == 1750 and o.fees == 5 and o.denied == 1 and o.requests == 2
    assert o.views_per_day_waited == pytest.approx(1750 / 30)

    ty = {g.name: g for g in rep.types}
    assert ty["Pursuit"].views == 4000 and ty["Pursuit"].fees == 30
    assert ty["Pursuit"].wait_days_total == 50 and ty["Pursuit"].published == 2
    assert ty["Traffic stop"].views == 0 and ty["Traffic stop"].views_per_dollar == 0
    assert ty["Traffic stop"].views_per_day_waited is None


def test_roi_free_footage_and_young_videos(session, case):
    """A public release (no request, no fee) and a video too young for the window."""
    _video(session, VID, [case], views=800, published=datetime(2026, 12, 1, tzinfo=UTC),
           daily=[100] * 8)  # fmt: skip
    rep = roi.build(session, today=TODAY, window_days=28)
    (c,) = rep.cases
    assert c.views == 800 and c.views_per_dollar is None and c.views_window is None
    (g,) = rep.agencies
    assert g.name == roi.NO_REQUEST and g.views == 800 and g.views_per_day_waited is None
    (ty,) = rep.types
    assert ty.name == roi.UNTYPED


def test_roi_falls_back_to_daily_views(session, case):
    v = _video(session, VID, [case], views=0, daily=[7, 8])
    v.lifetime = {}
    session.flush()
    assert roi.build(session, today=TODAY).cases[0].views == 15


# ---------------------------------------------------------------------------------- CLI


def test_cli_link_sync_list_roi(run, session, case, agency, monkeypatch, tmp_path):
    t = datetime(2026, 10, 1, tzinfo=UTC)
    _req(session, case, agency, RequestStatus.FULFILLED, fee="12.50", submitted=t,
         fulfilled=t + timedelta(days=10))  # fmt: skip
    api = FakeApi({VID: item(VID, views=5000, title="The pursuit")},
                  {VID: {date(2026, 11, 1): 4000}}, monetized=False)  # fmt: skip
    monkeypatch.setattr(youtube_cli, "connect", lambda: api)

    assert (
        "linked dQw4w9WgXcQ → test-pursuit"
        in run("youtube", "link", f"https://youtu.be/{VID}", "test-pursuit").output
    )
    out = run("youtube", "sync").output
    assert "synced 1 videos, 1 daily rows" in out and "no revenue access" in out
    assert "The pursuit" in run("youtube", "list").output
    out = run("youtube", "roi", "--on", "2026-12-09", "--csv", str(tmp_path)).output
    assert "Per agency" in out and "$12.50" in out and "400.0" in out  # 5000 / 12.50
    rows = (tmp_path / "roi_cases.csv").read_text().splitlines()
    assert rows[0].startswith("case_id,slug") and "test-pursuit" in rows[1]
    assert (tmp_path / "roi_agencies.csv").exists() and (tmp_path / "roi_case_types.csv").exists()

    assert "not a YouTube" in run("youtube", "link", "nope", "test-pursuit", ok=False).output
    run("youtube", "unlink", VID)
    assert session.scalar(select(Video)) is None


def test_cli_sync_without_auth_says_how(run, monkeypatch, tmp_path):
    from casefile.config import get_settings

    monkeypatch.setattr(get_settings(), "youtube_token", str(tmp_path / "none.json"))
    res = run("youtube", "sync", ok=False)
    assert res.exit_code == 1 and "casefile youtube auth" in res.output


# ---------------------------------------------------------------------------------- web


def test_web_link_sync_roi(session, case, agency):
    from collections.abc import Iterator
    from contextlib import contextmanager

    from fastapi.testclient import TestClient

    from casefile.web.app import create_app

    @contextmanager
    def nested() -> Iterator:
        with session.begin_nested():
            yield session

    api = FakeApi({VID: item(VID, views=2500, title="Night pursuit")},
                  {VID: {date(2026, 11, 2): 2000}})  # fmt: skip
    app = create_app(session_factory=nested, token="t", youtube_factory=lambda: api)
    c = TestClient(app, base_url="http://127.0.0.1:8765")
    c.get("/?token=t")
    t = datetime(2026, 10, 1, tzinfo=UTC)
    _req(session, case, agency, RequestStatus.FULFILLED, fee="25", submitted=t,
         fulfilled=t + timedelta(days=5))  # fmt: skip

    assert "No videos linked yet" in c.get("/videos").text
    r = c.post("/videos/link", data={"video": f"https://youtu.be/{VID}", "case": [case.slug]})
    assert r.status_code == 200 and "linked dQw4w9WgXcQ" in r.text
    assert "not a YouTube" in c.post("/videos/link", data={"video": "x", "case": [case.slug]}).text
    r = c.post("/videos/sync")
    assert "synced 1 videos, 1 daily rows" in r.text and "Night pursuit" in r.text
    assert "2,500" in r.text
    assert "Night pursuit" in c.get(f"/cases/{case.slug}").text

    roi_page = c.get("/roi").text
    assert "Test County Sheriff" in roi_page and "100.0" in roi_page  # 2500 / $25
    assert "500.0" in roi_page  # 2500 views / 5 days waited

    v = session.scalar(select(Video))
    c.post(f"/videos/{v.id}/unlink", data={"case": case.slug})
    assert yt.case_ids(session, v) == []
    c.post(f"/videos/{v.id}/unlink")
    assert session.scalar(select(Video)) is None


def test_web_sync_without_auth_explains(session, monkeypatch, tmp_path):
    from collections.abc import Iterator
    from contextlib import contextmanager

    from fastapi.testclient import TestClient

    from casefile.config import get_settings
    from casefile.web.app import create_app

    @contextmanager
    def nested() -> Iterator:
        with session.begin_nested():
            yield session

    monkeypatch.setattr(get_settings(), "youtube_token", str(tmp_path / "none.json"))
    c = TestClient(create_app(session_factory=nested, token="t"), base_url="http://127.0.0.1:8765")
    c.get("/?token=t")
    assert "casefile youtube auth" in c.post("/videos/sync").text
