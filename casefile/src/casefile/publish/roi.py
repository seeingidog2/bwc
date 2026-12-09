"""ROI per case, per agency and per case type (M9): views per $ of fees, views per day waited.

Definitions (also in DECISIONS.md):
- A video's views are its lifetime viewCount (Data API, real time); watch time and revenue
  are sums of the daily analytics. A video about N cases gives each case 1/N.
- A case's fees are everything paid on all its requests (dead ends included); its wait is
  the longest submitted → fulfilled time among its fulfilled requests (the case could not be
  produced before the last records arrived).
- An agency is credited with the published cases its fulfilled requests fed, split evenly
  between the agencies that supplied footage. Its fees are everything paid to it, published
  or not: that is the real price of working with it.
- "First N days" views (window) compare old and new videos fairly; a video younger than the
  window (plus the analytics lag) has none yet.
"""

from __future__ import annotations

import csv
import statistics
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from casefile.enums import RequestStatus
from casefile.models import Agency, Case, RecordsRequest, Video, VideoCase, VideoMetric

FULFILLED = {RequestStatus.FULFILLED, RequestStatus.PARTIALLY_FULFILLED}
NO_REQUEST = "(no request: public release)"
UNTYPED = "(no incident type)"
LAG_DAYS = 3  # analytics are about this far behind


def _ratio(a: float | None, b: float | None) -> float | None:
    return a / b if a is not None and b else None


def _wait_days(r: RecordsRequest) -> float | None:
    if r.status not in FULFILLED or not (r.submitted_at and r.fulfilled_at):
        return None
    return max(0.0, (r.fulfilled_at - r.submitted_at).total_seconds() / 86400)


@dataclass
class VideoStats:
    id: int
    youtube_id: str | None
    title: str
    published: date | None
    views: float
    watch_minutes: float
    revenue: float | None
    views_window: float | None
    cases: list[int]


@dataclass
class CaseRoi:
    case_id: int
    slug: str
    title: str
    incident_type: str
    videos: int = 0
    views: float = 0.0
    watch_minutes: float = 0.0
    revenue: float | None = None
    views_window: float | None = None
    requests: int = 0
    fees: float = 0.0
    wait_days: float | None = None
    agencies: list[str] = field(default_factory=list)  # that supplied footage

    @property
    def published(self) -> bool:
        return self.videos > 0

    @property
    def views_per_dollar(self) -> float | None:
        return _ratio(self.views, self.fees)

    @property
    def revenue_per_dollar(self) -> float | None:
        return _ratio(self.revenue, self.fees)

    @property
    def views_per_day_waited(self) -> float | None:
        return _ratio(self.views, self.wait_days)


@dataclass
class GroupRoi:
    """An agency or a case type."""

    name: str
    cases: int = 0
    published: int = 0
    requests: int = 0
    fulfilled: int = 0
    denied: int = 0
    views: float = 0.0
    watch_minutes: float = 0.0
    revenue: float | None = None
    fees: float = 0.0
    wait_days_total: float = 0.0  # summed over the published cases / fulfilled requests
    waits: list[float] = field(default_factory=list)  # every fulfilled wait, for the median

    @property
    def median_wait_days(self) -> float | None:
        return statistics.median(self.waits) if self.waits else None

    @property
    def views_per_dollar(self) -> float | None:
        return _ratio(self.views, self.fees)

    @property
    def revenue_per_dollar(self) -> float | None:
        return _ratio(self.revenue, self.fees)

    @property
    def views_per_day_waited(self) -> float | None:
        return _ratio(self.views, self.wait_days_total)


def _add_rev(a: float | None, b: float | None) -> float | None:
    return b if a is None else a if b is None else a + b


@dataclass
class Report:
    today: date
    window_days: int
    videos: list[VideoStats]
    cases: list[CaseRoi]
    agencies: list[GroupRoi]
    types: list[GroupRoi]

    def write_csv(self, out: Path) -> list[Path]:
        out.mkdir(parents=True, exist_ok=True)
        written = []
        for name, rows in (("cases", self.cases), ("agencies", self.agencies),
                           ("case_types", self.types)):  # fmt: skip
            p = out / f"roi_{name}.csv"
            dicts = [_row(r) for r in rows]
            with p.open("w", newline="") as f:
                if dicts:
                    w = csv.DictWriter(f, fieldnames=list(dicts[0]))
                    w.writeheader()
                    w.writerows(dicts)
            written.append(p)
        return written


def _row(r: CaseRoi | GroupRoi) -> dict[str, Any]:
    d = asdict(r)
    d.pop("waits", None)
    if isinstance(d.get("agencies"), list):
        d["agencies"] = "; ".join(d["agencies"])
    for k in ("views_per_dollar", "revenue_per_dollar", "views_per_day_waited"):
        d[k] = getattr(r, k)
    if isinstance(r, GroupRoi):
        d["median_wait_days"] = r.median_wait_days
    return d


def video_stats(s: Session, today: date, window_days: int) -> list[VideoStats]:
    links: dict[int, list[int]] = defaultdict(list)
    for vid, cid in s.execute(select(VideoCase.video_id, VideoCase.case_id)):
        links[vid].append(cid)
    sums = {
        vid: (views, minutes, revenue)
        for vid, views, minutes, revenue in s.execute(
            select(
                VideoMetric.video_id,
                func.sum(VideoMetric.views),
                func.sum(VideoMetric.watch_minutes),
                func.sum(VideoMetric.estimated_revenue),
            ).group_by(VideoMetric.video_id)
        )
    }
    out = []
    for v in s.scalars(select(Video).order_by(Video.published_at, Video.id)):
        pub = v.published_at.date() if v.published_at else None
        d_views, d_min, d_rev = sums.get(v.id, (None, None, None))
        views = v.lifetime.get("viewCount") if v.lifetime else None
        window = None
        if pub and today - pub >= timedelta(days=window_days + LAG_DAYS):
            window = s.scalar(
                select(func.coalesce(func.sum(VideoMetric.views), 0)).where(
                    VideoMetric.video_id == v.id,
                    VideoMetric.day < pub + timedelta(days=window_days),
                )
            )
        out.append(
            VideoStats(
                id=v.id,
                youtube_id=v.youtube_id,
                title=v.title,
                published=pub,
                views=float(views if views is not None else d_views or 0),
                watch_minutes=float(d_min or 0),
                revenue=float(d_rev) if d_rev is not None else None,
                views_window=float(window) if window is not None else None,
                cases=sorted(links.get(v.id, [])),
            )
        )
    return out


def build(s: Session, *, today: date, window_days: int = 28) -> Report:
    vids = video_stats(s, today, window_days)
    reqs = list(s.scalars(select(RecordsRequest).order_by(RecordsRequest.id)))
    agency_name = {a.id: a.name for a in s.scalars(select(Agency))}
    by_case: dict[int, list[RecordsRequest]] = defaultdict(list)
    for r in reqs:
        by_case[r.case_id].append(r)

    cases: dict[int, CaseRoi] = {}
    for c in s.scalars(select(Case).order_by(Case.id)):
        rs = by_case.get(c.id, [])
        waits = [w for r in rs if (w := _wait_days(r)) is not None]
        cases[c.id] = CaseRoi(
            case_id=c.id,
            slug=c.slug,
            title=c.title,
            incident_type=c.incident_type or UNTYPED,
            requests=len(rs),
            fees=float(sum(r.fee_paid or 0 for r in rs)),
            wait_days=max(waits) if waits else None,
            agencies=sorted({agency_name[r.agency_id] for r in rs if r.status in FULFILLED}),
        )
    for v in vids:
        if not v.cases:
            continue
        share = 1 / len(v.cases)
        win_share = v.views_window * share if v.views_window is not None else None
        for cid in v.cases:
            c = cases[cid]
            c.videos += 1
            c.views += v.views * share
            c.watch_minutes += v.watch_minutes * share
            c.revenue = _add_rev(c.revenue, v.revenue * share if v.revenue is not None else None)
            c.views_window = _add_rev(c.views_window, win_share)

    # agencies: all requests count toward cost and speed; views come via published cases
    ag: dict[str, GroupRoi] = {}

    def group(d: dict[str, GroupRoi], name: str) -> GroupRoi:
        return d.setdefault(name, GroupRoi(name=name))

    for r in reqs:
        g = group(ag, agency_name[r.agency_id])
        g.requests += 1
        g.fees += float(r.fee_paid or 0)
        g.fulfilled += int(r.status in FULFILLED)
        g.denied += int(r.status == RequestStatus.DENIED)
        if (w := _wait_days(r)) is not None:
            g.waits.append(w)
    for c in cases.values():
        names = c.agencies or ([NO_REQUEST] if c.published else [])
        for name in names:
            g = group(ag, name)
            g.cases += 1
        if not c.published:
            continue
        share = 1 / len(names)
        for name in names:
            g = group(ag, name)
            g.published += 1
            g.views += c.views * share
            g.watch_minutes += c.watch_minutes * share
            g.revenue = _add_rev(g.revenue, c.revenue * share if c.revenue is not None else None)
            for r in by_case.get(c.case_id, []):
                w = _wait_days(r)
                if w is not None and agency_name[r.agency_id] == name:
                    g.wait_days_total += w

    types: dict[str, GroupRoi] = {}
    for c in cases.values():
        g = group(types, c.incident_type)
        g.cases += 1
        g.requests += c.requests
        g.fees += c.fees
        rs = by_case.get(c.case_id, [])
        g.fulfilled += sum(1 for r in rs if r.status in FULFILLED)
        g.denied += sum(1 for r in rs if r.status == RequestStatus.DENIED)
        if c.wait_days is not None:
            g.waits.append(c.wait_days)
        if c.published:
            g.published += 1
            g.views += c.views
            g.watch_minutes += c.watch_minutes
            g.revenue = _add_rev(g.revenue, c.revenue)
            g.wait_days_total += c.wait_days or 0.0

    def order(gs: dict[str, GroupRoi]) -> list[GroupRoi]:
        return sorted(gs.values(), key=lambda g: (-g.views, -g.fees, g.name))

    return Report(
        today=today,
        window_days=window_days,
        videos=vids,
        cases=sorted(
            (c for c in cases.values() if c.published or c.requests),
            key=lambda c: (-c.views, -c.fees, c.slug),
        ),
        agencies=order(ag),
        types=order(types),
    )
