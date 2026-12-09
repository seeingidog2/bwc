from __future__ import annotations

import re
from datetime import date, time
from typing import Annotated

import typer
from rich.table import Table
from sqlalchemy import func, select

from casefile.cli.common import console, die, get_case, session
from casefile.enums import CaseStatus, DispositionStatus, PersonRole
from casefile.lifecycle import CLOSED
from casefile.models import Case, CasePerson, RecordsRequest

app = typer.Typer(no_args_is_help=True, help="Cases (incidents).")


def slugify(title: str, d: date | None) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:60].rstrip("-")
    return f"{d.isoformat()}-{base}" if d else base


def _person(spec: str) -> tuple[str, PersonRole]:
    name, _, role = spec.rpartition(":")
    if not name:
        return spec.strip(), PersonRole.SUBJECT
    try:
        return name.strip(), PersonRole(role.strip().lower())
    except ValueError:
        die(f"bad role in {spec!r}; one of: {', '.join(r.value for r in PersonRole)}")


def _date(v: str | None) -> date | None:
    try:
        return date.fromisoformat(v) if v else None
    except ValueError:
        die(f"bad date {v!r}; use YYYY-MM-DD")


def _time(v: str | None) -> time | None:
    try:
        return time.fromisoformat(v) if v else None
    except ValueError:
        die(f"bad time {v!r}; use HH:MM (24h, local to the incident)")


Opt = typer.Option


@app.command("add")
def add(
    title: Annotated[str, Opt(help="Short working title")],
    state: Annotated[str, Opt(help="Two-letter state")] = "FL",
    incident_date: Annotated[str | None, Opt("--date", help="YYYY-MM-DD")] = None,
    incident_time: Annotated[str | None, Opt("--time", help="HH:MM, approximate")] = None,
    location: Annotated[str | None, Opt(help="Street address or intersection, city")] = None,
    ref: Annotated[str | None, Opt("--ref", help="Agency case/report number")] = None,
    lat: float | None = None,
    lon: float | None = None,
    link: Annotated[list[str] | None, Opt(help="Source link (repeatable)")] = None,
    person: Annotated[
        list[str] | None, Opt(help="'Name' or 'Name:role' (repeatable); default role subject")
    ] = None,
    score: Annotated[int | None, Opt(help="Newsworthiness 0-100")] = None,
    slug: Annotated[str | None, Opt(help="Defaults to <date>-<title>")] = None,
) -> None:
    """Add a case."""
    d = _date(incident_date)
    with session() as s:
        c = Case(
            slug=slug or slugify(title, d),
            title=title,
            state=state.upper(),
            incident_date=d,
            incident_time_approx=_time(incident_time),
            location_text=location,
            incident_ref=ref,
            lat=lat,
            lon=lon,
            source_links=list(link or []),
            newsworthiness_score=score,
        )
        if s.execute(select(Case.id).where(Case.slug == c.slug)).first():
            die(f"slug {c.slug!r} exists; pass --slug")
        s.add(c)
        s.flush()
        for spec in person or []:
            name, role = _person(spec)
            c.people.append(CasePerson(name=name, role=role))
        console.print(f"case [bold]{c.id}[/bold] {c.slug}")


@app.command("edit")
def edit(
    case: str,
    title: str | None = None,
    incident_date: Annotated[str | None, Opt("--date")] = None,
    incident_time: Annotated[str | None, Opt("--time")] = None,
    location: str | None = None,
    ref: Annotated[str | None, Opt("--ref")] = None,
    status: CaseStatus | None = None,
    disposition: DispositionStatus | None = None,
    score: int | None = None,
    add_link: Annotated[list[str] | None, Opt("--link")] = None,
    notes: str | None = None,
) -> None:
    """Edit case fields (only the options given are changed)."""
    with session() as s:
        c = get_case(s, case)
        updates = {
            "title": title, "incident_date": _date(incident_date),
            "incident_time_approx": _time(incident_time), "location_text": location,
            "incident_ref": ref, "status": status, "disposition_status": disposition,
            "newsworthiness_score": score, "notes": notes,
        }  # fmt: skip
        for k, v in updates.items():
            if v is not None:
                setattr(c, k, v)
        if add_link:
            c.source_links = [*c.source_links, *add_link]
        console.print(f"updated case {c.id} {c.slug}")


@app.command("add-person")
def add_person(
    case: str,
    name: str,
    role: Annotated[PersonRole, Opt(help="Victims/witnesses are never named in requests")] = (
        PersonRole.SUBJECT
    ),
) -> None:
    """Add a person to a case."""
    with session() as s:
        c = get_case(s, case)
        c.people.append(CasePerson(name=name, role=role))
        console.print(f"added {name} ({role}) to {c.slug}")


@app.command("list")
def list_(status: CaseStatus | None = None) -> None:
    """List cases with open/total request counts."""
    with session() as s:
        open_ = func.count(RecordsRequest.id).filter(RecordsRequest.status.not_in(CLOSED))
        stmt = (
            select(Case, open_, func.count(RecordsRequest.id))
            .outerjoin(RecordsRequest)
            .group_by(Case.id)
            .order_by(Case.id.desc())
        )
        if status:
            stmt = stmt.where(Case.status == status)
        t = Table("id", "slug", "date", "status", "score", "requests open/total")
        for c, n_open, n_all in s.execute(stmt):
            t.add_row(str(c.id), c.slug, str(c.incident_date or ""), c.status,
                      str(c.newsworthiness_score or ""), f"{n_open}/{n_all}")  # fmt: skip
        console.print(t)


@app.command("show")
def show(case: str) -> None:
    """Show a case, its people and its requests."""
    with session() as s:
        c = get_case(s, case)
        console.print(f"[bold]{c.title}[/bold]  ({c.slug}, id {c.id})")
        console.print(
            f"{c.state}  {c.incident_date or '?'} {c.incident_time_approx or ''}  "
            f"{c.location_text or ''}  ref={c.incident_ref or '-'}"
        )
        console.print(f"status={c.status} disposition={c.disposition_status}")
        for link in c.source_links:
            console.print(f"  source: {link}")
        for p in c.people:
            console.print(f"  person: {p.name} ({p.role})")
        for r in c.requests:
            console.print(f"  R-{r.id}  {r.status:<20} {r.agency.name}")
