"""Local web UI (milestone 5): case/request Kanban, request timeline, flag review.

Server-rendered Jinja, plain HTML forms, and one small vanilla-JS file for the player.
Every write goes through the same functions as the CLI (lifecycle.transition,
prep.review_flag, ...), so the rules - human-only approval bound to the body hash, rate
limits, append-only events - are enforced once.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, selectinload

from casefile import ratelimit
from casefile.cli.common import fmt_d, fmt_dt, fmt_ts, now_local, operator, parse_when
from casefile.config import get_settings
from casefile.db import session_scope
from casefile.enums import ActorKind, CaseStatus, FlagKind, FlagStatus, RequestStatus
from casefile.lifecycle import (
    CLOSED,
    OPEN_WITH_AGENCY,
    TRANSITIONS,
    TransitionError,
    add_note,
    transition,
    update_fields,
)
from casefile.media.prep import PrepError, add_manual_flag, review_flag
from casefile.models import (
    Asset,
    Case,
    Flag,
    RecordsRequest,
    RequestEvent,
    SyncOffset,
    TranscriptSegment,
    Video,
    VideoCase,
)
from casefile.web import cut, production, publish, redact
from casefile.web.security import LocalOnly, new_token

HERE = Path(__file__).parent
HUMAN = ActorKind.HUMAN
S = RequestStatus

SessionFactory = Callable[[], AbstractContextManager[Session]]

REQUEST_COLUMNS: list[tuple[str, str, frozenset[S]]] = [
    ("drafted", "Drafted: needs your approval", frozenset({S.DRAFTED})),
    ("approved", "Approved: submit by hand", frozenset({S.APPROVED})),
    ("open", "With the agency", OPEN_WITH_AGENCY),
    ("closed", "Closed", CLOSED),
]
# Statuses with their own form on the request page (approve needs the typed-id ceremony).
DEDICATED = {S.APPROVED, S.SUBMITTED}


def rid(r: RecordsRequest) -> str:
    return f"R-{r.id}"


def _money(v: str | None) -> Decimal | None:
    if not v or not v.strip():
        return None
    try:
        d = Decimal(v.strip().lstrip("$"))
    except InvalidOperation as e:
        raise ValueError(f"not an amount: {v!r}") from e
    if d < 0:
        raise ValueError("amount must be positive")
    return d


def create_app(
    *,
    session_factory: SessionFactory | None = None,
    token: str | None = None,
    port: int | None = None,
    llm_factory: Callable[[], Any] | None = None,
    tts_factory: Callable[[], Any] | None = None,
    youtube_factory: Callable[[], Any] | None = None,
) -> FastAPI:
    app = FastAPI(title="casefile", docs_url=None, redoc_url=None, openapi_url=None)
    db: SessionFactory = session_factory or session_scope
    app.state.token = token or new_token()
    if llm_factory is not None:  # tests: no network, no paid calls
        app.state.llm_factory = llm_factory
    if tts_factory is not None:
        app.state.tts_factory = tts_factory
    if youtube_factory is not None:
        app.state.youtube_factory = youtube_factory
    app.add_middleware(LocalOnly, token=app.state.token, port=port)
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")

    templates = Jinja2Templates(directory=HERE / "templates")
    env = templates.env
    env.filters.update(dt=fmt_dt, d=fmt_d, ts=fmt_ts)
    env.globals.update(
        rid=rid, S=S, operator=operator, db_name=make_url(get_settings().database_url).database
    )

    def page(request: Request, name: str, status_code: int = 200, **ctx: Any) -> HTMLResponse:
        return templates.TemplateResponse(request, name, ctx, status_code=status_code)

    # --- boards -----------------------------------------------------------------------------

    @app.get("/")
    def home() -> RedirectResponse:
        return RedirectResponse("/cases", 303)

    @app.get("/cases", response_class=HTMLResponse)
    def cases_board(request: Request) -> HTMLResponse:
        with db() as s:
            cases = list(s.scalars(select(Case).order_by(Case.incident_date.desc().nulls_last())))
            req_counts: dict[int, Counter[str]] = defaultdict(Counter)
            for cid, st, n in s.execute(
                select(RecordsRequest.case_id, RecordsRequest.status, func.count()).group_by(
                    RecordsRequest.case_id, RecordsRequest.status
                )
            ):
                req_counts[cid][st] = n
            assets = dict(
                s.execute(select(Asset.case_id, func.count()).group_by(Asset.case_id)).all()
            )
            to_review = dict(
                s.execute(
                    select(Asset.case_id, func.count())
                    .join(Flag, Flag.asset_id == Asset.id)
                    .where(Flag.status == FlagStatus.SUGGESTED)
                    .group_by(Asset.case_id)
                ).all()
            )
            columns = [(st, [c for c in cases if c.status == st]) for st in CaseStatus]
            return page(
                request,
                "cases.html",
                columns=columns,
                req_counts=req_counts,
                assets=assets,
                to_review=to_review,
                statuses=list(CaseStatus),
            )

    @app.post("/cases/{case_id}/status")
    def case_status(case_id: int, status: Annotated[str, Form()]) -> RedirectResponse:
        try:
            st = CaseStatus(status)
        except ValueError as e:
            raise HTTPException(400, f"bad status {status!r}") from e
        with db() as s:
            c = s.get(Case, case_id)
            if c is None:
                raise HTTPException(404)
            c.status = st
        return RedirectResponse("/cases", 303)

    @app.get("/requests", response_class=HTMLResponse)
    def requests_board(request: Request) -> HTMLResponse:
        with db() as s:
            reqs = list(
                s.scalars(
                    select(RecordsRequest)
                    .options(selectinload(RecordsRequest.case), selectinload(RecordsRequest.agency))
                    .order_by(RecordsRequest.id.desc())
                )
            )
            now = now_local()
            columns = [
                (key, title, [r for r in reqs if S(r.status) in sts])
                for key, title, sts in REQUEST_COLUMNS
            ]
            return page(request, "requests.html", columns=columns, now=now)

    # --- case -------------------------------------------------------------------------------

    @app.get("/cases/{slug}", response_class=HTMLResponse)
    def case_detail(request: Request, slug: str) -> HTMLResponse:
        with db() as s:
            c = s.scalar(
                select(Case)
                .where(Case.slug == slug)
                .options(selectinload(Case.people), selectinload(Case.requests))
            )
            if c is None:
                raise HTTPException(404, f"no case {slug}")
            assets = list(s.scalars(select(Asset).where(Asset.case_id == c.id).order_by(Asset.id)))
            flag_counts: dict[int, Counter[str]] = defaultdict(Counter)
            for aid, st, n in s.execute(
                select(Flag.asset_id, Flag.status, func.count())
                .join(Asset)
                .where(Asset.case_id == c.id)
                .group_by(Flag.asset_id, Flag.status)
            ):
                flag_counts[aid][st] = n
            offsets = {
                o.asset_id: o
                for o in s.scalars(select(SyncOffset).where(SyncOffset.case_id == c.id))
            }
            return page(
                request,
                "case.html",
                case=c,
                assets=assets,
                flag_counts=flag_counts,
                offsets=offsets,
                requests=sorted(c.requests, key=lambda r: r.id),
                videos=list(
                    s.scalars(
                        select(Video)
                        .join(VideoCase)
                        .where(VideoCase.case_id == c.id)
                        .order_by(Video.published_at)
                    )
                ),
            )

    # --- request ----------------------------------------------------------------------------

    def _request(s: Session, req_id: int) -> RecordsRequest:
        r = s.get(RecordsRequest, req_id)
        if r is None:
            raise HTTPException(404, f"no request R-{req_id}")
        return r

    def _request_page(
        request: Request,
        s: Session,
        r: RecordsRequest,
        *,
        error: str | None = None,
        flash: str | None = None,
        status_code: int = 200,
    ) -> HTMLResponse:
        events = list(
            s.scalars(
                select(RequestEvent)
                .where(RequestEvent.request_id == r.id)
                .order_by(RequestEvent.at, RequestEvent.id)
            )
        )
        now = now_local()
        u = ratelimit.usage(s, r.agency_id, now=now, exclude_request_id=r.id)
        max_open, max_new = ratelimit.limits_for(r.agency)
        targets = [t for t in sorted(TRANSITIONS[S(r.status)]) if t not in DEDICATED]
        return page(
            request,
            "request.html",
            status_code=status_code,
            r=r,
            events=events,
            usage=u,
            max_open=max_open,
            max_new=max_new,
            targets=targets,
            error=error,
            flash=flash,
            settings=get_settings(),
        )

    @app.get("/requests/{req_id}", response_class=HTMLResponse)
    def request_detail(request: Request, req_id: int) -> HTMLResponse:
        with db() as s:
            return _request_page(request, s, _request(s, req_id))

    def _attempt(s: Session, fn: Callable[[], object]) -> str | None:
        """Run one write in a savepoint; a refused action rolls back alone and is reported."""
        try:
            with s.begin_nested():
                fn()
        except ratelimit.RateLimitExceeded as e:
            return (
                "Rate limit: "
                + "; ".join(e.violations)
                + ". Wait, or give an override reason (it is logged)."
            )
        except (TransitionError, ValueError) as e:
            return str(e)
        return None

    def _after(
        request: Request, s: Session, req_id: int, err: str | None, ok: str, code: int = 409
    ) -> HTMLResponse:
        r = _request(s, req_id)
        s.refresh(r)
        if err:
            return _request_page(request, s, r, error=err, status_code=code)
        return _request_page(request, s, r, flash=ok)

    @app.post("/requests/{req_id}/approve", response_class=HTMLResponse)
    def approve(
        request: Request,
        req_id: int,
        confirm: Annotated[str, Form()] = "",
        override_reason: Annotated[str, Form()] = "",
    ) -> HTMLResponse:
        """Same ceremony as `casefile request approve`: the human types the request id."""
        with db() as s:
            r = _request(s, req_id)
            if confirm.strip().upper() != rid(r):
                err = f"Not approved: type {rid(r)} to confirm."
                return _after(request, s, req_id, err, "", code=400)
            err = _attempt(
                s,
                lambda: transition(
                    s,
                    r,
                    S.APPROVED,
                    actor=HUMAN,
                    actor_name=operator(),
                    override_reason=override_reason.strip() or None,
                ),
            )
            return _after(
                request,
                s,
                req_id,
                err and f"Not approved. {err}",
                f"{rid(r)} approved. Now submit it by hand.",
            )

    @app.post("/requests/{req_id}/submitted", response_class=HTMLResponse)
    def mark_submitted(
        request: Request,
        req_id: int,
        portal_ref: Annotated[str, Form()] = "",
        via: Annotated[str, Form()] = "",
        at: Annotated[str, Form()] = "",
    ) -> HTMLResponse:
        with db() as s:
            r = _request(s, req_id)

            def do() -> None:
                when = parse_when(at.strip() or None) or now_local()
                if when > now_local() + timedelta(minutes=5):
                    raise ValueError("submission time is in the future")
                transition(
                    s,
                    r,
                    S.SUBMITTED,
                    actor=HUMAN,
                    actor_name=operator(),
                    now=when,
                    payload={"via": via} if via else None,
                )
                if portal_ref.strip():
                    update_fields(
                        s,
                        r,
                        actor=HUMAN,
                        actor_name=operator(),
                        now=when,
                        portal_ref=portal_ref.strip(),
                    )

            return _after(request, s, req_id, _attempt(s, do), f"{rid(r)} marked submitted.")

    @app.post("/requests/{req_id}/log", response_class=HTMLResponse)
    def log_event(
        request: Request,
        req_id: int,
        status: Annotated[str, Form()] = "",
        note: Annotated[str, Form()] = "",
        fee_quoted: Annotated[str, Form()] = "",
        denial_basis: Annotated[str, Form()] = "",
        portal_ref: Annotated[str, Form()] = "",
    ) -> HTMLResponse:
        """Record what happened: a status change and/or fields and/or a note (like log-event)."""
        with db() as s:
            r = _request(s, req_id)
            note_v = note.strip() or None
            who: dict[str, Any] = {"actor": HUMAN, "actor_name": operator()}

            def do() -> None:
                fields: dict[str, Any] = {}
                if (fq := _money(fee_quoted)) is not None:
                    fields["fee_quoted"] = fq
                if denial_basis.strip():
                    fields["denial_basis"] = denial_basis.strip()
                if portal_ref.strip():
                    fields["portal_ref"] = portal_ref.strip()
                if not (status or note_v or fields):
                    raise ValueError("nothing to log: pick a status, write a note or set a field")
                if status:
                    to = S(status)
                    if to in DEDICATED:
                        raise ValueError(f"use the {to} form above")
                    transition(s, r, to, note=note_v, **who)
                if fields:
                    update_fields(s, r, **who, **fields)
                if note_v and not status:
                    add_note(s, r, note_v, **who)

            return _after(request, s, req_id, _attempt(s, do), "Logged.")

    # --- footage review ---------------------------------------------------------------------

    def _asset(s: Session, asset_id: int) -> Asset:
        a = s.get(Asset, asset_id)
        if a is None:
            raise HTTPException(404, f"no asset A-{asset_id}")
        return a

    def _flag_json(f: Flag) -> dict[str, Any]:
        p = f.payload or {}
        return {
            "id": f.id,
            "kind": f.kind,
            "t0": f.t_start,
            "t1": f.t_end,
            "status": f.status,
            "detector": f.detector,
            "text": p.get("text") or p.get("note") or "",
            "context": p.get("context") or "",
            "reviewed_by": f.reviewed_by,
        }

    @app.get("/assets/{asset_id}", response_class=HTMLResponse)
    def asset_review(request: Request, asset_id: int) -> HTMLResponse:
        with db() as s:
            a = _asset(s, asset_id)
            case = s.get(Case, a.case_id)
            flags = list(
                s.scalars(select(Flag).where(Flag.asset_id == a.id).order_by(Flag.t_start, Flag.id))
            )
            segs = list(
                s.scalars(
                    select(TranscriptSegment)
                    .where(TranscriptSegment.asset_id == a.id)
                    .order_by(TranscriptSegment.t_start, TranscriptSegment.id)
                )
            )
            meta = a.meta or {}
            proxy = meta.get("proxy")
            return page(
                request,
                "asset.html",
                a=a,
                case=case,
                has_proxy=bool(proxy and Path(proxy).is_file()),
                flags=[_flag_json(f) for f in flags],
                segments=[
                    {"t0": g.t_start, "t1": g.t_end, "speaker": g.speaker, "text": g.text}
                    for g in segs
                ],
                kinds=[k.value for k in FlagKind if k != FlagKind.FACE],
                transcript_meta=meta.get("transcript") or {},
            )

    @app.get("/assets/{asset_id}/proxy.mp4")
    def asset_proxy(asset_id: int) -> FileResponse:
        with db() as s:
            proxy = (_asset(s, asset_id).meta or {}).get("proxy")
        if not proxy or not Path(proxy).is_file():
            raise HTTPException(404, "no review proxy: run `casefile asset prep`")
        # FileResponse answers Range requests, so the player can seek without downloading.
        return FileResponse(proxy, media_type="video/mp4")

    @app.post("/flags/{flag_id}/decide")
    def decide(
        flag_id: int, decision: Annotated[str, Form()], note: Annotated[str, Form()] = ""
    ) -> JSONResponse:
        with db() as s:
            f = s.get(Flag, flag_id)
            if f is None:
                raise HTTPException(404)
            try:
                review_flag(s, f, FlagStatus(decision), operator(), note.strip() or None)
            except (ValueError, PrepError) as e:
                raise HTTPException(400, str(e)) from e
            return JSONResponse(_flag_json(f))

    @app.post("/assets/{asset_id}/flags")
    def add_flag(
        asset_id: int,
        kind: Annotated[str, Form()],
        t0: Annotated[float, Form()],
        t1: Annotated[float, Form()],
        note: Annotated[str, Form()] = "",
    ) -> JSONResponse:
        with db() as s:
            a = _asset(s, asset_id)
            try:
                f = add_manual_flag(s, a, FlagKind(kind), t0, t1, operator(), note.strip() or None)
            except (ValueError, PrepError) as e:
                raise HTTPException(400, str(e)) from e
            return JSONResponse(_flag_json(f))

    production.register(app, db, page)
    cut.register(app, db, page)
    redact.register(app, db, page)
    publish.register(app, db, page)

    @app.exception_handler(HTTPException)
    def http_error(request: Request, exc: HTTPException) -> HTMLResponse | JSONResponse:
        if request.method != "GET":
            return JSONResponse({"error": exc.detail}, exc.status_code)
        return page(request, "error.html", status_code=exc.status_code, detail=exc.detail)

    return app
