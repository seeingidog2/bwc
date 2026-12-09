"""Videos and ROI pages (M9). Read-only toward YouTube: link, sync, report."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from casefile.cli.common import now_local, operator
from casefile.config import get_settings
from casefile.models import Case, Video
from casefile.publish import roi as roi_mod
from casefile.publish import youtube as yt


def register(app: FastAPI, db: Callable[[], Any], page: Callable[..., HTMLResponse]) -> None:
    def _api() -> yt.Api:
        factory = getattr(app.state, "youtube_factory", None)
        if factory is not None:  # tests: no network
            return factory()
        from casefile.cli.youtube import connect

        return connect()

    def _back(ok: str | None = None, error: str | None = None) -> RedirectResponse:
        q = f"?ok={quote(ok)}" if ok else f"?error={quote(error or '')}" if error else ""
        return RedirectResponse(f"/videos{q}", status_code=303)

    def _videos(s: Session) -> list[dict[str, Any]]:
        out = []
        for v in s.scalars(select(Video).order_by(Video.published_at.desc(), Video.id.desc())):
            cases = [c for cid in yt.case_ids(s, v) if (c := s.get(Case, cid))]
            out.append({"v": v, "cases": cases})
        return out

    @app.get("/videos", response_class=HTMLResponse)
    def videos(request: Request) -> HTMLResponse:
        with db() as s:
            return page(
                request,
                "videos.html",
                nav="videos",
                rows=_videos(s),
                cases=list(s.scalars(select(Case).order_by(Case.slug))),
                ok=request.query_params.get("ok"),
                error=request.query_params.get("error"),
            )

    @app.post("/videos/link")
    def link(video: Annotated[str, Form()], case: Annotated[list[str], Form()]) -> RedirectResponse:
        with db() as s:
            cs = [c for slug in case if (c := s.scalar(select(Case).where(Case.slug == slug)))]
            try:
                v = yt.link(s, video, cs, by=operator())
            except yt.YouTubeError as e:
                return _back(error=str(e))
            return _back(ok=f"linked {v.youtube_id}: sync to fetch its stats")

    @app.post("/videos/{vid}/unlink")
    def unlink(vid: int, case: Annotated[str, Form()] = "") -> RedirectResponse:
        with db() as s:
            v = s.get(Video, vid)
            if v is None or v.youtube_id is None:
                return _back(error="no such video")
            c = s.scalar(select(Case).where(Case.slug == case)) if case else None
            yt.unlink(s, v.youtube_id, c)
            return _back(ok="unlinked" if c else "video removed from casefile")

    @app.post("/videos/sync")
    def sync() -> RedirectResponse:
        try:
            api = _api()
        except (PermissionError, FileNotFoundError, yt.YouTubeError) as e:
            return _back(error=str(e))
        with db() as s:
            try:
                rep = yt.sync(s, api, today=now_local().date(), now=now_local(),
                              refetch_days=get_settings().youtube_refetch_days)  # fmt: skip
            except yt.YouTubeError as e:
                return _back(error=str(e))
        msg = f"synced {rep.videos} videos, {rep.days} daily rows"
        if rep.missing:
            msg += f"; not found: {', '.join(rep.missing)}"
        if rep.errors:
            return _back(error=msg + "; " + "; ".join(rep.errors))
        return _back(ok=msg)

    @app.get("/roi", response_class=HTMLResponse)
    def roi(request: Request) -> HTMLResponse:
        st = get_settings()
        with db() as s:
            rep = roi_mod.build(s, today=now_local().date(), window_days=st.youtube_window_days)
            return page(request, "roi.html", nav="roi", rep=rep)
