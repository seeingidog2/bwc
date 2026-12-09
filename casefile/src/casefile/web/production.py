"""Production page (M6): everything the hand-off to Remotion needs a human to decide.

Incident clock, on-screen labels, speaker → person mapping, source wearers, timeline beats,
a link to each file's redaction review, and the export checklist. Every form posts here and
redirects back (POST/redirect/GET); a refused value re-renders the page with the reason.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from casefile.cli.common import operator, ts_seconds
from casefile.config import get_settings
from casefile.enums import Act, PersonRole, ScreenRole, SourceKind
from casefile.export import bundle
from casefile.models import Asset, Case, CaseEvent, CasePerson, SpeakerMap, SyncOffset
from casefile.redact import review as redact_review

OMIT = "omit"


def _opt(v: str) -> str | None:
    v = v.strip()
    return v or None


def _float(v: str, what: str) -> float | None:
    v = v.strip()
    if not v:
        return None
    try:
        return float(v)
    except ValueError as e:
        raise ValueError(f"{what}: not a number: {v!r}") from e


def _local(value: str, tz: str | None) -> datetime | None:
    """A datetime-local value ("2025-02-12T18:43:05") read in the case's timezone."""
    value = value.strip()
    if not value:
        return None
    if not tz:
        raise ValueError("set the timezone first: the time is read in it")
    try:
        dt = datetime.fromisoformat(value)
    except ValueError as e:
        raise ValueError(f"not a date and time: {value!r}") from e
    return dt if dt.tzinfo else dt.replace(tzinfo=ZoneInfo(tz))


def register(app: FastAPI, db: Callable[[], Any], page: Callable[..., HTMLResponse]) -> None:
    def _case(s: Session, slug: str) -> Case:
        c = s.scalar(select(Case).where(Case.slug == slug))
        if c is None:
            raise HTTPException(404, f"no case {slug}")
        return c

    def _render(
        request: Request, s: Session, c: Case, *, error: str | None = None, code: int = 200
    ) -> HTMLResponse:
        assets = list(s.scalars(select(Asset).where(Asset.case_id == c.id).order_by(Asset.id)))
        people = list(
            s.scalars(select(CasePerson).where(CasePerson.case_id == c.id).order_by(CasePerson.id))
        )
        exp = bundle.build(s, c)
        plans = {p.asset.id: p for p in exp.sources}
        events = list(
            s.scalars(select(CaseEvent).where(CaseEvent.case_id == c.id).order_by(CaseEvent.id))
        )
        ev_t: dict[int, float] = {}
        for e in events:
            pl = plans.get(e.asset_id) if e.asset_id is not None else None
            if pl is not None and pl.placement is not None and e.t_asset is not None:
                ev_t[e.id] = e.t_asset + pl.placement.offset
            elif e.at is not None and c.incident_t0 is not None:
                ev_t[e.id] = (e.at - c.incident_t0).total_seconds()
        offsets = {
            o.asset_id: o for o in s.scalars(select(SyncOffset).where(SyncOffset.case_id == c.id))
        }
        tz = None
        if c.timezone:
            try:
                tz = ZoneInfo(c.timezone)
            except (ZoneInfoNotFoundError, ValueError):
                tz = None
        # Keep milliseconds: re-saving the form must not move the clock (t0 is often x.050 s).
        t0_local = (
            c.incident_t0.astimezone(tz).replace(tzinfo=None).isoformat(timespec="milliseconds")
            if c.incident_t0 and tz
            else ""
        )
        out = bundle.default_out(get_settings(), c)
        redact = {a.id: redact_review.state(s, a) for a in assets if redact_review.has_video(a)}
        return page(
            request,
            "production.html",
            redact=redact,
            status_code=code,
            case=c,
            assets=assets,
            people=people,
            person_by_id={p.id: p for p in people},
            speakers=bundle.speakers(s, c),
            plans=plans,
            offsets=offsets,
            events=events,
            ev_t=ev_t,
            exp=exp,
            t0_local=t0_local,
            screen_roles=[r.value for r in ScreenRole],
            source_kinds=[k.value for k in SourceKind],
            roles=[r.value for r in PersonRole],
            acts=[a.value for a in Act],
            out_dir=out,
            exported=(out / "manifest.json").exists(),
            error=error,
            flash=request.query_params.get("ok"),
        )

    def _done(c: Case, msg: str) -> RedirectResponse:
        from urllib.parse import quote

        return RedirectResponse(f"/cases/{c.slug}/production?ok={quote(msg)}", 303)

    def _apply(request: Request, slug: str, fn: Callable[[Session, Case], str]) -> Response:
        with db() as s:
            c = _case(s, slug)
            try:
                with s.begin_nested():
                    msg = fn(s, c)
            except ValueError as e:
                s.refresh(c)
                return _render(request, s, c, error=str(e), code=400)
            return _done(c, msg)

    @app.get("/cases/{slug}/production", response_class=HTMLResponse)
    def production(request: Request, slug: str) -> HTMLResponse:
        with db() as s:
            return _render(request, s, _case(s, slug))

    @app.post("/cases/{slug}/incident")
    def set_incident(
        request: Request,
        slug: str,
        timezone: Annotated[str, Form()] = "",
        t0: Annotated[str, Form()] = "",
        anchor_asset: Annotated[str, Form()] = "",
        anchor_t: Annotated[str, Form()] = "",
        incident_type: Annotated[str, Form()] = "",
        city: Annotated[str, Form()] = "",
        county: Annotated[str, Form()] = "",
        agency: Annotated[str, Form()] = "",
        lat: Annotated[str, Form()] = "",
        lon: Annotated[str, Form()] = "",
        fictional: Annotated[str, Form()] = "",
    ) -> Response:
        def do(s: Session, c: Case) -> str:
            tz = _opt(timezone)
            if tz:
                try:
                    ZoneInfo(tz)
                except (ZoneInfoNotFoundError, ValueError) as e:
                    raise ValueError(f"unknown timezone {tz!r}: use e.g. America/Chicago") from e
            c.timezone = tz
            c.incident_t0 = _local(t0, tz)
            if anchor_asset.strip():
                a = s.get(Asset, int(anchor_asset))
                if a is None or a.case_id != c.id:
                    raise ValueError("anchor must be a file of this case")
                c.t0_anchor_asset_id = a.id
                c.t0_anchor_s = ts_seconds(anchor_t) if anchor_t.strip() else 0.0
            else:
                c.t0_anchor_asset_id, c.t0_anchor_s = None, None
            c.incident_type, c.city, c.county = _opt(incident_type), _opt(city), _opt(county)
            c.agency_label = _opt(agency)
            la, lo = _float(lat, "latitude"), _float(lon, "longitude")
            if la is not None and not -90 <= la <= 90:
                raise ValueError("latitude must be between -90 and 90")
            if lo is not None and not -180 <= lo <= 180:
                raise ValueError("longitude must be between -180 and 180")
            c.lat, c.lon = la, lo
            c.fictional = bool(fictional)
            return "Incident saved."

        return _apply(request, slug, do)

    @app.post("/cases/{slug}/advisory")
    def set_advisory(request: Request, slug: str, items: Annotated[str, Form()] = "") -> Response:
        def do(s: Session, c: Case) -> str:
            lines = [ln.strip(" -•\t") for ln in items.splitlines()]
            c.advisory = [ln for ln in lines if ln]
            return f"Advisory saved ({len(c.advisory)} items)."

        return _apply(request, slug, do)

    @app.post("/cases/{slug}/people")
    def add_person(
        request: Request,
        slug: str,
        name: Annotated[str, Form()] = "",
        role: Annotated[str, Form()] = "",
    ) -> Response:
        def do(s: Session, c: Case) -> str:
            if not name.strip():
                raise ValueError("a person needs a name (kept private; the label is what shows)")
            s.add(CasePerson(case_id=c.id, name=name.strip(), role=PersonRole(role).value))
            return f"Added {name.strip()}."

        return _apply(request, slug, do)

    @app.post("/cases/{slug}/people/{pid}")
    def edit_person(
        request: Request,
        slug: str,
        pid: int,
        label: Annotated[str, Form()] = "",
        screen_role: Annotated[str, Form()] = "",
        unit: Annotated[str, Form()] = "",
        age: Annotated[str, Form()] = "",
        publicly_charged: Annotated[str, Form()] = "",
    ) -> Response:
        def do(s: Session, c: Case) -> str:
            p = s.get(CasePerson, pid)
            if p is None or p.case_id != c.id:
                raise ValueError("no such person on this case")
            p.label = _opt(label)
            p.screen_role = ScreenRole(screen_role).value if screen_role else None
            p.unit = _opt(unit)
            a = _float(age, "age")
            if a is not None and not (a.is_integer() and 0 <= a <= 130):
                raise ValueError("age must be a whole number of years")
            p.age = int(a) if a is not None else None
            p.publicly_charged = bool(publicly_charged)
            return f"Saved {p.label or p.name}."

        return _apply(request, slug, do)

    @app.post("/cases/{slug}/assets/{aid}/source")
    def edit_source(
        request: Request,
        slug: str,
        aid: int,
        person_id: Annotated[str, Form()] = "",
        screen_kind: Annotated[str, Form()] = "",
    ) -> Response:
        def do(s: Session, c: Case) -> str:
            a = s.get(Asset, aid)
            if a is None or a.case_id != c.id:
                raise ValueError("no such file on this case")
            if person_id:
                p = s.get(CasePerson, int(person_id))
                if p is None or p.case_id != c.id:
                    raise ValueError("wearer must be a person on this case")
                a.person_id = p.id
            else:
                a.person_id = None
            a.screen_kind = SourceKind(screen_kind).value if screen_kind else None
            return f"Saved A-{a.id}."

        return _apply(request, slug, do)

    @app.post("/cases/{slug}/assets/{aid}/speakers")
    def map_speaker(
        request: Request,
        slug: str,
        aid: int,
        speaker: Annotated[str, Form()] = "",
        person: Annotated[str, Form()] = "",
    ) -> Response:
        def do(s: Session, c: Case) -> str:
            a = s.get(Asset, aid)
            if a is None or a.case_id != c.id:
                raise ValueError("no such file on this case")
            m = s.scalar(
                select(SpeakerMap).where(SpeakerMap.asset_id == a.id, SpeakerMap.speaker == speaker)
            )
            who = speaker or "(no label)"
            if not person:
                if m is not None:
                    s.delete(m)
                return f"A-{a.id} {who}: unmapped."
            pid: int | None = None
            if person != OMIT:
                p = s.get(CasePerson, int(person))
                if p is None or p.case_id != c.id:
                    raise ValueError("speaker must map to a person on this case")
                pid = p.id
            if m is None:
                s.add(
                    SpeakerMap(asset_id=a.id, speaker=speaker, person_id=pid, mapped_by=operator())
                )
            else:
                m.person_id, m.mapped_by = pid, operator()
            return f"A-{a.id} {who}: mapped."

        return _apply(request, slug, do)

    @app.post("/cases/{slug}/events")
    def add_event(
        request: Request,
        slug: str,
        act: Annotated[str, Form()] = "",
        title: Annotated[str, Form()] = "",
        detail: Annotated[str, Form()] = "",
        asset_id: Annotated[str, Form()] = "",
        t: Annotated[str, Form()] = "",
        at: Annotated[str, Form()] = "",
    ) -> Response:
        def do(s: Session, c: Case) -> str:
            if not title.strip():
                raise ValueError("a timeline event needs a title")
            e = CaseEvent(
                case_id=c.id,
                act=Act(act).value,
                title=title.strip(),
                detail=_opt(detail),
                created_by=operator(),
            )
            if asset_id:
                a = s.get(Asset, int(asset_id))
                if a is None or a.case_id != c.id:
                    raise ValueError("no such file on this case")
                if not t.strip():
                    raise ValueError("give the time within that file (M:SS)")
                e.asset_id, e.t_asset = a.id, ts_seconds(t)
            else:
                e.at = _local(at, c.timezone)
                if e.at is None:
                    raise ValueError("place the event: pick a file and time, or a date and time")
            s.add(e)
            return f"Added “{e.title}”."

        return _apply(request, slug, do)

    @app.post("/cases/{slug}/events/{eid}/delete")
    def delete_event(request: Request, slug: str, eid: int) -> Response:
        def do(s: Session, c: Case) -> str:
            e = s.get(CaseEvent, eid)
            if e is None or e.case_id != c.id:
                raise ValueError("no such event")
            s.delete(e)
            return "Event removed."

        return _apply(request, slug, do)

    @app.post("/cases/{slug}/export")
    def export(request: Request, slug: str) -> Response:
        """Write case.json + manifest. Media already encoded by the CLI is reused; encoding
        new media (minutes per file) stays in `casefile export run`."""
        settings = get_settings()

        def do(s: Session, c: Case) -> str:
            exp = bundle.build(s, c)
            if exp.blockers:
                raise ValueError(f"not exported: {len(exp.blockers)} blockers below")
            out = bundle.default_out(settings, c)
            try:
                bundle.write(exp, out, settings, operator=operator(), encode=False)
            except bundle.ExportError as e:
                raise ValueError(str(e)) from e
            return f"Exported to {out}."

        return _apply(request, slug, do)
