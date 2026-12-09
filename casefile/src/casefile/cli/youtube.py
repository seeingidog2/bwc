"""`casefile youtube`: link uploaded videos to cases, sync their stats, report ROI (M9).

Read-only toward YouTube: you upload in Studio; casefile never uploads, edits or deletes.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Annotated

import typer
from rich.table import Table
from sqlalchemy import select

from casefile.cli.common import console, die, get_case, now_local, operator, session
from casefile.config import get_settings
from casefile.models import Case, Video
from casefile.publish import roi as roi_mod
from casefile.publish import youtube as yt

app = typer.Typer(no_args_is_help=True, help="YouTube stats and ROI (M9). Read-only.")


def connect() -> yt.Api:
    """The API client. Tests replace this."""
    s = get_settings()
    return yt.GoogleApi.connect(s.youtube_client_secrets_path, Path(s.youtube_token))


@app.command("auth")
def auth() -> None:
    """Authorize read-only YouTube Data + Analytics access (opens a browser once).

    Pick the channel's account (or brand account) on the consent screen."""
    from casefile.google_auth import credentials

    s = get_settings()
    try:
        credentials(s.youtube_client_secrets_path, Path(s.youtube_token), yt.SCOPES,
                    interactive=True, api="YouTube Data API v3 and YouTube Analytics API",
                    auth_cmd="casefile youtube auth")  # fmt: skip
    except FileNotFoundError as e:
        die(str(e))
    console.print(f"YouTube authorized (read-only). Token: {s.youtube_token}")


@app.command("link")
def link(
    video: Annotated[str, typer.Argument(help="YouTube URL or 11-character id")],
    cases: Annotated[list[str], typer.Argument(help="Case slug(s) or id(s) it covers")],
    bundle: Annotated[
        Path | None, typer.Option(help="Export bundle the episode was cut from")
    ] = None,
) -> None:
    """Tie an uploaded video to the case(s) it covers (run `sync` next for its stats)."""
    with session() as s:
        cs = [get_case(s, c) for c in cases]
        try:
            v = yt.link(s, video, cs, by=operator(), bundle=bundle)
        except yt.YouTubeError as e:
            die(str(e))
        names = ", ".join(c.slug for c in cs)
        extra = f"; bundle {v.export_manifest_sha256[:12]}" if v.export_manifest_sha256 else ""
        console.print(f"linked {v.youtube_id} → {names}{extra}")


@app.command("unlink")
def unlink(
    video: Annotated[str, typer.Argument(help="YouTube URL or id")],
    case: Annotated[str | None, typer.Argument(help="Only this case (default: forget it)")] = None,
) -> None:
    """Remove a case link, or forget the video and its stored metrics."""
    with session() as s:
        c = get_case(s, case) if case else None
        try:
            done = yt.unlink(s, video, c)
        except yt.YouTubeError as e:
            die(str(e))
        if not done:
            die("no such link")
        console.print("unlinked" if c else "video and its metrics removed from casefile")


@app.command("list")
def list_videos() -> None:
    """Linked videos with their cases and last sync."""
    t = Table("video", "title", "published", "cases", "views", "synced", "note")
    with session() as s:
        for v in s.scalars(select(Video).order_by(Video.published_at, Video.id)):
            slugs = [c.slug for cid in yt.case_ids(s, v) if (c := s.get(Case, cid))]
            t.add_row(
                v.youtube_id or "-",
                v.title[:50],
                v.published_at.date().isoformat() if v.published_at else "-",
                ", ".join(slugs),
                f"{v.lifetime['viewCount']:,}" if "viewCount" in (v.lifetime or {}) else "-",
                v.synced_at.strftime("%Y-%m-%d %H:%M") if v.synced_at else "never",
                v.sync_note or "",
            )
    console.print(t)


@app.command("sync")
def sync(
    video: Annotated[list[str] | None, typer.Argument(help="Only these videos")] = None,
    full: Annotated[bool, typer.Option(help="Re-fetch every day since publication")] = False,
) -> None:
    """Pull details, lifetime counters and daily analytics for linked videos."""
    st = get_settings()
    try:
        only = [yt.parse_video_id(v) for v in video or []]
        api = connect()
    except (yt.YouTubeError, PermissionError, FileNotFoundError) as e:
        die(str(e))
    with session() as s:
        try:
            rep = yt.sync(s, api, today=now_local().date(), now=now_local(),
                          refetch_days=st.youtube_refetch_days, full=full, only=only)  # fmt: skip
        except yt.YouTubeError as e:
            die(str(e))
    console.print(f"synced {rep.videos} videos, {rep.days} daily rows")
    for label, ids in (
        ("not found (deleted, or private on another channel)", rep.missing),
        ("on another channel: no analytics", rep.not_mine),
        ("no revenue access (not monetized?)", rep.no_revenue),
    ):
        if ids:
            console.print(f"[yellow]{label}:[/yellow] {', '.join(ids)}")
    for e in rep.errors:
        console.print(f"[red]{e}[/red]")
    if rep.errors:
        raise typer.Exit(1)


def _n(v: float | None, fmt: str = ",.0f") -> str:
    return "-" if v is None else format(v, fmt)


def _money(v: float | None) -> str:
    return "-" if v is None else f"${v:,.2f}"


@app.command("roi")
def roi(
    csv: Annotated[Path | None, typer.Option(help="Also write roi_*.csv to this folder")] = None,
    on: Annotated[str | None, typer.Option(help="Report date YYYY-MM-DD (default today)")] = None,
) -> None:
    """ROI per agency, case type and case: views per $ of fees and per day waited."""
    st = get_settings()
    today = date.fromisoformat(on) if on else now_local().date()
    with session() as s:
        rep = roi_mod.build(s, today=today, window_days=st.youtube_window_days)
    w = rep.window_days

    for title, groups in (("Per agency", rep.agencies), ("Per case type", rep.types)):
        t = Table("", "cases", "pub", "req", "ok", "denied", "fees", "views", "views/$",
                  "median wait d", "views/day waited", "revenue", "rev/$", title=title)  # fmt: skip
        for g in groups:
            t.add_row(g.name, str(g.cases), str(g.published), str(g.requests), str(g.fulfilled),
                      str(g.denied), _money(g.fees), _n(g.views), _n(g.views_per_dollar, ",.1f"),
                      _n(g.median_wait_days, ".0f"), _n(g.views_per_day_waited, ",.1f"),
                      _money(g.revenue), _n(g.revenue_per_dollar, ".2f"))  # fmt: skip
        console.print(t)
    t = Table("case", "type", "videos", "views", f"first {w}d", "fees", "views/$",
              "wait d", "views/day waited", "revenue", "agencies", title="Per case")  # fmt: skip
    for c in rep.cases:
        t.add_row(c.slug, c.incident_type, str(c.videos), _n(c.views), _n(c.views_window),
                  _money(c.fees), _n(c.views_per_dollar, ",.1f"), _n(c.wait_days, ".0f"),
                  _n(c.views_per_day_waited, ",.1f"), _money(c.revenue),
                  ", ".join(c.agencies))  # fmt: skip
    console.print(t)
    console.print(
        "[dim]Views: lifetime, split evenly between a video's cases and a case's agencies. "
        "Fees: everything paid, published or not. '-' = no data or nothing to divide by.[/dim]"
    )
    if csv:
        for p in rep.write_csv(csv):
            console.print(f"wrote {p}")
