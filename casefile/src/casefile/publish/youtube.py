"""YouTube Data + Analytics sync (M9). Read-only: casefile never uploads or edits videos.

You upload in YouTube Studio and link the video to its case(s); `sync` then fills in the
video's details, its lifetime counters (Data API, real time) and a daily metric row per day
(Analytics API, 2-3 days behind and revised for weeks, so the last N days are re-fetched).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import parse_qs, urlparse

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from casefile.models import Case, Video, VideoCase, VideoMetric

SCOPES = [
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
    "https://www.googleapis.com/auth/yt-analytics-monetary.readonly",
]
METRICS = ["views", "estimatedMinutesWatched", "averageViewDuration", "subscribersGained"]
MONETARY = ["estimatedRevenue"]

_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")


class YouTubeError(Exception):
    pass


class MonetaryUnavailable(YouTubeError):
    """Revenue metrics refused (channel not monetized, or the token lacks the scope)."""


def parse_video_id(ref: str) -> str:
    """A bare id or any common YouTube URL form → the 11-character video id."""
    ref = ref.strip()
    if _ID.match(ref):
        return ref
    u = urlparse(ref if "://" in ref else "https://" + ref)
    host = (u.hostname or "").removeprefix("www.").removeprefix("m.")
    cand = None
    if host == "youtu.be":
        cand = u.path.strip("/").split("/")[0]
    elif host in ("youtube.com", "music.youtube.com", "studio.youtube.com"):
        if u.path == "/watch":
            cand = (parse_qs(u.query).get("v") or [""])[0]
        else:
            parts = [p for p in u.path.split("/") if p]
            # /shorts/ID, /live/ID, /embed/ID; Studio: /video/ID/edit
            for i, p in enumerate(parts[:-1]):
                if p in ("shorts", "live", "embed", "v", "video"):
                    cand = parts[i + 1]
                    break
    if cand and _ID.match(cand):
        return cand
    raise YouTubeError(f"not a YouTube video id or URL: {ref!r}")


def iso_duration_s(v: str | None) -> float | None:
    """ISO 8601 duration (PT1H2M3S) → seconds."""
    m = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?)?", v or "")
    if not v or not m:
        return None
    d, h, mi, s = (float(x) if x else 0.0 for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + s


class Api(Protocol):
    def my_channel_id(self) -> str: ...

    def videos(self, ids: Sequence[str]) -> list[dict[str, Any]]:
        """Data API videos.list items (snippet, contentDetails, statistics, status)."""
        ...

    def daily(self, video_id: str, start: date, end: date, *, monetary: bool) -> list[dict]:
        """One dict per day: {"day": "YYYY-MM-DD", <metric>: value}. Raises
        MonetaryUnavailable if monetary metrics are refused."""
        ...


class GoogleApi:
    """The real thing: googleapiclient resources built from the OAuth token."""

    def __init__(self, data: Any, analytics: Any):
        self.data, self.analytics = data, analytics

    @classmethod
    def connect(cls, client_secrets: Path, token: Path) -> GoogleApi:
        from googleapiclient.discovery import build

        from casefile.google_auth import credentials

        creds = credentials(client_secrets, token, SCOPES, interactive=False,
                            api="YouTube Data API v3 and YouTube Analytics API",
                            auth_cmd="casefile youtube auth")  # fmt: skip
        return cls(
            build("youtube", "v3", credentials=creds, cache_discovery=False),
            build("youtubeAnalytics", "v2", credentials=creds, cache_discovery=False),
        )

    def my_channel_id(self) -> str:
        items = self.data.channels().list(part="id", mine=True).execute().get("items", [])
        if not items:
            raise YouTubeError("the authorized Google account has no YouTube channel")
        return items[0]["id"]

    def videos(self, ids: Sequence[str]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for i in range(0, len(ids), 50):  # API maximum per call
            resp = (
                self.data.videos()
                .list(part="snippet,contentDetails,statistics,status", id=",".join(ids[i : i + 50]))
                .execute()
            )
            out += resp.get("items", [])
        return out

    def daily(self, video_id: str, start: date, end: date, *, monetary: bool) -> list[dict]:
        from googleapiclient.errors import HttpError

        metrics = METRICS + (MONETARY if monetary else [])
        try:
            resp = (
                self.analytics.reports()
                .query(
                    ids="channel==MINE",
                    startDate=start.isoformat(),
                    endDate=end.isoformat(),
                    metrics=",".join(metrics),
                    dimensions="day",
                    filters=f"video=={video_id}",
                    sort="day",
                )
                .execute()
            )
        except HttpError as e:
            if monetary and e.resp.status in (400, 403):
                raise MonetaryUnavailable(str(e)) from e
            raise YouTubeError(f"analytics query failed for {video_id}: {e}") from e
        names = [h["name"] for h in resp.get("columnHeaders", [])]
        return [dict(zip(names, row, strict=True)) for row in resp.get("rows", [])]


# ---------------------------------------------------------------------------------- linking


def manifest_info(bundle: Path) -> tuple[str, str | None]:
    """(sha256 of manifest.json, the case slug it names) for an export bundle directory."""
    m = bundle / "manifest.json" if bundle.is_dir() else bundle
    if not m.exists():
        raise YouTubeError(f"{m}: no manifest.json (pass an export bundle directory)")
    raw = m.read_bytes()
    try:
        doc = json.loads(raw)
    except json.JSONDecodeError as e:
        raise YouTubeError(f"{m}: not JSON: {e}") from e
    slug = doc.get("case") if isinstance(doc, dict) else None  # the case slug
    return hashlib.sha256(raw).hexdigest(), slug if isinstance(slug, str) else None


def link(
    s: Session,
    ref: str,
    cases: Iterable[Case],
    *,
    by: str,
    bundle: Path | None = None,
) -> Video:
    """Create (or extend) a video and tie it to case(s). Idempotent."""
    vid = parse_video_id(ref)
    cases = list(cases)
    if not cases:
        raise YouTubeError("link a video to at least one case")
    v = s.scalar(select(Video).where(Video.youtube_id == vid))
    if v is None:
        v = Video(youtube_id=vid, title=vid, linked_by=by)
        s.add(v)
        s.flush()
    if bundle is not None:
        sha, slug = manifest_info(bundle)
        if slug and slug not in {c.slug for c in cases}:
            raise YouTubeError(f"the bundle is for case {slug!r}, not {[c.slug for c in cases]}")
        v.export_manifest_sha256, v.export_path = sha, str(bundle.resolve())
    have = set(s.scalars(select(VideoCase.case_id).where(VideoCase.video_id == v.id)))
    for c in cases:
        if c.id not in have:
            s.add(VideoCase(video_id=v.id, case_id=c.id))
    s.flush()
    return v


def unlink(s: Session, ref: str, case: Case | None = None) -> bool:
    """Drop one case link, or (no case) the video and its metrics. True if anything went."""
    v = s.scalar(select(Video).where(Video.youtube_id == parse_video_id(ref)))
    if v is None:
        return False
    if case is not None:
        vc = s.get(VideoCase, (v.id, case.id))
        if vc is None:
            return False
        s.delete(vc)
        s.flush()
    else:  # case links and metrics go with it (ON DELETE CASCADE)
        s.execute(delete(Video).where(Video.id == v.id))
        s.expunge(v)
    return True


def case_ids(s: Session, v: Video) -> list[int]:
    return list(s.scalars(select(VideoCase.case_id).where(VideoCase.video_id == v.id)))


# ------------------------------------------------------------------------------------- sync


@dataclass
class SyncReport:
    videos: int = 0
    days: int = 0
    missing: list[str] = field(default_factory=list)  # deleted, or private on another channel
    not_mine: list[str] = field(default_factory=list)  # no analytics for other channels
    no_revenue: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _int(v: Any) -> int | None:
    return None if v is None else int(v)


def _float(v: Any) -> float | None:
    return None if v is None else float(v)


def _apply_details(v: Video, item: dict[str, Any], now: datetime) -> None:
    sn, st = item.get("snippet", {}), item.get("statistics", {})
    v.title = sn.get("title") or v.title
    if sn.get("publishedAt"):
        v.published_at = datetime.fromisoformat(sn["publishedAt"].replace("Z", "+00:00"))
    v.channel_id = sn.get("channelId")
    v.privacy_status = item.get("status", {}).get("privacyStatus")
    v.duration_s = iso_duration_s(item.get("contentDetails", {}).get("duration"))
    # counts come back as strings; likes/comments can be hidden (absent)
    v.lifetime = {
        k: int(st[k]) for k in ("viewCount", "likeCount", "commentCount") if st.get(k) is not None
    }
    v.synced_at = now


def _upsert_days(s: Session, v: Video, rows: list[dict], now: datetime) -> int:
    for r in rows:
        values = {
            "video_id": v.id,
            "day": date.fromisoformat(r["day"]),
            "views": _int(r.get("views")),
            "watch_minutes": _float(r.get("estimatedMinutesWatched")),
            "avg_view_duration_s": _float(r.get("averageViewDuration")),
            "subscribers_gained": _int(r.get("subscribersGained")),
            "estimated_revenue": _float(r.get("estimatedRevenue")),
            "raw": r,
            "fetched_at": now,
        }
        stmt = insert(VideoMetric).values(**values)
        keep = {k: stmt.excluded[k] for k in values if k not in ("video_id", "day")}
        if "estimatedRevenue" not in r:  # a views-only fetch must not erase revenue we had
            keep.pop("estimated_revenue")
        s.execute(stmt.on_conflict_do_update(index_elements=["video_id", "day"], set_=keep))
    return len(rows)


def sync(
    s: Session,
    api: Api,
    *,
    today: date,
    now: datetime | None = None,
    refetch_days: int = 35,
    full: bool = False,
    only: Sequence[str] = (),
) -> SyncReport:
    """Refresh details and daily metrics for every linked video (or `only` these ids).

    Days already stored and older than `refetch_days` are not fetched again unless `full`."""
    now = now or datetime.now(UTC)
    rep = SyncReport()
    q = select(Video).where(Video.youtube_id.is_not(None)).order_by(Video.id)
    vids = [v for v in s.scalars(q) if not only or v.youtube_id in only]
    if not vids:
        return rep
    mine = api.my_channel_id()
    items = {it["id"]: it for it in api.videos([v.youtube_id for v in vids if v.youtube_id])}
    for v in vids:
        assert v.youtube_id is not None
        item = items.get(v.youtube_id)
        if item is None:
            rep.missing.append(v.youtube_id)
            v.sync_note = "not returned by the Data API (deleted, or private on another channel)"
            continue
        _apply_details(v, item, now)
        rep.videos += 1
        if v.channel_id != mine:
            rep.not_mine.append(v.youtube_id)
            v.sync_note = "on another channel: lifetime counters only, no daily analytics"
            continue
        if v.published_at is None:
            continue
        first = v.published_at.astimezone(UTC).date()
        start = first
        if not full:
            last = s.scalar(
                select(VideoMetric.day)
                .where(VideoMetric.video_id == v.id)
                .order_by(VideoMetric.day.desc())
                .limit(1)
            )
            if last is not None:
                start = max(first, min(last, today - timedelta(days=refetch_days)))
        if start > today:
            continue
        note = None
        try:
            try:
                rows = api.daily(v.youtube_id, start, today, monetary=True)
            except MonetaryUnavailable:
                rows = api.daily(v.youtube_id, start, today, monetary=False)
                rep.no_revenue.append(v.youtube_id)
                note = "revenue not available (channel not monetized, or no monetary access)"
        except YouTubeError as e:
            rep.errors.append(f"{v.youtube_id}: {e}")
            v.sync_note = f"analytics failed: {e}"
            continue
        rep.days += _upsert_days(s, v, rows, now)
        v.sync_note = note
    s.flush()
    return rep
