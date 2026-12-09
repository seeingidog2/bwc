"""Redaction review page (M8): every detected track drawn over the video, decided by a human.

Decisions and drawn boxes post as small JSON requests (the page keeps the video position);
everything else is a form post that redirects back.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from casefile.cli.common import now_local, operator
from casefile.config import get_settings
from casefile.enums import RedactionKind, RedactionStatus
from casefile.models import Asset, Case, RedactionTrack
from casefile.redact import review


def _track_json(t: RedactionTrack) -> dict[str, Any]:
    return {
        "id": t.id,
        "kind": t.kind,
        "source": t.source,
        "status": t.status,
        "boxes": t.boxes,
        "hold": t.hold_s,
        "t0": t.t_start,
        "t1": t.t_end,
        "hits": t.hits,
        "score": t.score_max,
        "note": t.note,
        "by": t.decided_by,
    }


def _state_json(s: Session, a: Asset) -> dict[str, Any]:
    st = review.state(s, a)
    return {**st.__dict__, "blockers": review.blockers(s, a)}


def register(app: FastAPI, db: Callable[[], Any], page: Callable[..., HTMLResponse]) -> None:
    def _asset(s: Session, aid: int) -> Asset:
        a = s.get(Asset, aid)
        if a is None:
            raise HTTPException(404, f"no asset A-{aid}")
        return a

    def _track(s: Session, a: Asset, tid: int) -> RedactionTrack:
        t = s.get(RedactionTrack, tid)
        if t is None or t.asset_id != a.id:
            raise review.RedactError("no such track on this file")
        return t

    def _render(
        request: Request, s: Session, a: Asset, *, error: str | None = None, code: int = 200
    ) -> HTMLResponse:
        trs = review.tracks(s, a)
        return page(
            request,
            "redact.html",
            status_code=code,
            a=a,
            case=s.get(Case, a.case_id),
            tracks=trs,
            st=review.state(s, a),
            blockers=review.blockers(s, a),
            run=review.run_info(a),
            has_proxy=bool((a.meta or {}).get("proxy")),
            data={"asset": a.id, "tracks": [_track_json(t) for t in trs]},
            kinds=[k.value for k in RedactionKind],
            error=error,
            flash=request.query_params.get("ok"),
        )

    @app.get("/assets/{aid}/redact", response_class=HTMLResponse)
    def redact_page(request: Request, aid: int) -> HTMLResponse:
        with db() as s:
            a = _asset(s, aid)
            if not review.has_video(a):
                raise HTTPException(404, f"A-{aid} has no picture")
            return _render(request, s, a)

    @app.get("/redact/thumbs/{tid}.jpg")
    def thumb(tid: int) -> FileResponse:
        with db() as s:
            t = s.get(RedactionTrack, tid)
            path = Path(t.thumb) if t is not None and t.thumb else None
        root = (Path(get_settings().data_dir) / "media" / "redact").resolve()
        if path is None or not path.is_file() or root not in path.resolve().parents:
            raise HTTPException(404, "no thumbnail")
        return FileResponse(path, media_type="image/jpeg")

    def _json(aid: int, fn: Callable[[Session, Asset], Any]) -> JSONResponse:
        with db() as s:
            a = _asset(s, aid)
            try:
                with s.begin_nested():
                    out = fn(s, a)
            except (ValueError, review.RedactError) as e:
                return JSONResponse({"error": str(e)}, 400)
            return JSONResponse({"ok": True, **(out or {}), "state": _state_json(s, a)})

    @app.post("/assets/{aid}/redact/tracks/{tid}")
    def decide(
        aid: int,
        tid: int,
        status: Annotated[str, Form()],
        note: Annotated[str, Form()] = "",
    ) -> JSONResponse:
        def do(s: Session, a: Asset) -> dict[str, Any]:
            if status not in {k.value for k in RedactionStatus}:
                raise ValueError("status: blur, keep, false or pending")
            t = _track(s, a, tid)
            review.decide(t, status, by=operator(), now=now_local(), note=note)
            return {"track": _track_json(t)}

        return _json(aid, do)

    @app.post("/assets/{aid}/redact/bulk")
    def bulk(
        aid: int, kind: Annotated[str, Form()], status: Annotated[str, Form()] = "blur"
    ) -> JSONResponse:
        """Decide every pending track of one kind (e.g. blur all remaining plates)."""

        def do(s: Session, a: Asset) -> dict[str, Any]:
            if status not in (RedactionStatus.BLUR, RedactionStatus.FALSE):
                raise ValueError("bulk decisions: blur or false only")
            ts = [t for t in review.tracks(s, a) if t.kind == kind and t.status == "pending"]
            for t in ts:
                review.decide(t, status, by=operator(), now=now_local(), note="bulk")
            return {"tracks": [_track_json(t) for t in ts]}

        return _json(aid, do)

    @app.post("/assets/{aid}/redact/manual")
    def manual(
        aid: int,
        t: Annotated[float, Form()],
        x: Annotated[float, Form()],
        y: Annotated[float, Form()],
        w: Annotated[float, Form()],
        h: Annotated[float, Form()],
        kind: Annotated[str, Form()] = "face",
        track: Annotated[str, Form()] = "",
    ) -> JSONResponse:
        def do(s: Session, a: Asset) -> dict[str, Any]:
            if kind not in {k.value for k in RedactionKind}:
                raise ValueError("unknown kind")
            existing = _track(s, a, int(track)) if track else None
            if existing is not None and existing.source != "manual":
                raise ValueError("boxes can only be added to tracks drawn by hand")
            tr = review.add_manual(
                s, a, kind, t, (x, y, w, h), by=operator(), now=now_local(), track=existing
            )
            return {"track": _track_json(tr)}

        return _json(aid, do)

    def _form(request: Request, aid: int, fn: Callable[[Session, Asset], str]) -> Response:
        with db() as s:
            a = _asset(s, aid)
            try:
                with s.begin_nested():
                    msg = fn(s, a)
            except (ValueError, review.RedactError) as e:
                return _render(request, s, a, error=str(e), code=400)
            return RedirectResponse(f"/assets/{a.id}/redact?ok={quote(msg)}", 303)

    @app.post("/assets/{aid}/redact/tracks/{tid}/trim")
    def trim(
        request: Request,
        aid: int,
        tid: int,
        start: Annotated[str, Form()],
        end: Annotated[str, Form()],
    ) -> Response:
        from casefile.cli.common import ts_seconds

        def do(s: Session, a: Asset) -> str:
            t = _track(s, a, tid)
            review.trim(t, ts_seconds(start), ts_seconds(end))
            return f"R-{t.id} trimmed."

        return _form(request, aid, do)

    @app.post("/assets/{aid}/redact/tracks/{tid}/delete")
    def delete(request: Request, aid: int, tid: int) -> Response:
        def do(s: Session, a: Asset) -> str:
            t = _track(s, a, tid)
            if t.source != "manual":
                raise ValueError("detected tracks are decided, not deleted (mark them false)")
            s.delete(t)
            return f"R-{tid} deleted."

        return _form(request, aid, do)

    @app.post("/assets/{aid}/redact/signoff")
    def signoff(
        request: Request,
        aid: int,
        note: Annotated[str, Form()] = "",
        revoke: Annotated[str, Form()] = "",
    ) -> Response:
        def do(s: Session, a: Asset) -> str:
            if revoke:
                a.redaction_signoff = None
                return "Sign-off withdrawn."
            review.sign_off(s, a, by=operator(), now=now_local(), note=note)
            return f"A-{a.id}: redaction signed off by {operator()}."

        return _form(request, aid, do)
