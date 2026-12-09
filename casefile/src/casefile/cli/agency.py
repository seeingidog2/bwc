from __future__ import annotations

from typing import Annotated

import typer
from rich.table import Table
from sqlalchemy import select, text

from casefile import ratelimit
from casefile.cli.common import console, die, get_agency, now_local, session
from casefile.enums import AgencyType, PortalType
from casefile.models import Agency

app = typer.Typer(no_args_is_help=True, help="Agencies.")
Opt = typer.Option


@app.command("list")
def list_(state: str | None = None) -> None:
    """List agencies and their submission details."""
    with session() as s:
        stmt = select(Agency).order_by(Agency.state, Agency.name)
        if state:
            stmt = stmt.where(Agency.state == state.upper())
        t = Table("id", "st", "name", "portal", "portal url", "email", "limits")
        for a in s.execute(stmt).scalars():
            mo, mn = ratelimit.limits_for(a)
            url = "[yellow]TODO[/yellow]" if a.portal_url in (None, "TODO") else a.portal_url
            t.add_row(str(a.id), a.state, a.name, a.portal_type, url, a.records_email or "",
                      f"{mo} open, {mn}/wk")  # fmt: skip
        console.print(t)


@app.command("edit")
def edit(
    agency: str,
    portal_url: str | None = None,
    portal_type: PortalType | None = None,
    email: Annotated[str | None, Opt("--email", help="Records email")] = None,
    fee_notes: str | None = None,
    agency_type: AgencyType | None = None,
    max_open: Annotated[int | None, Opt(help="Override default open limit; 0 = reset")] = None,
    max_new_per_week: Annotated[int | None, Opt(help="Override weekly limit; 0 = reset")] = None,
) -> None:
    """Fill in agency details (portal URL, records email, limits)."""
    if portal_url and not (portal_url.startswith("https://") or portal_url == "TODO"):
        die("portal URL must start with https://")
    if email and "@" not in email:
        die(f"bad email {email!r}")
    with session() as s:
        a = get_agency(s, agency)
        for k, v in {"portal_url": portal_url, "portal_type": portal_type,
                     "records_email": email, "fee_notes": fee_notes,
                     "agency_type": agency_type}.items():  # fmt: skip
            if v is not None:
                setattr(a, k, v)
        if max_open is not None:
            a.max_open = max_open or None
        if max_new_per_week is not None:
            a.max_new_per_week = max_new_per_week or None
        console.print(f"updated {a.id}: {a.name}")


@app.command("stats")
def stats(
    state: str | None = None,
    active: Annotated[bool, Opt(help="Only agencies with at least one request")] = False,
) -> None:
    """Per-agency request outcomes, fulfilment time, fees and current rate-limit usage."""
    with session() as s:
        sql = "SELECT * FROM agency_stats"
        clauses, params = [], {}
        if state:
            clauses.append("state = :state")
            params["state"] = state.upper()
        if active:
            clauses.append("requests_total > 0")
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        rows = s.execute(text(sql + " ORDER BY state, name"), params).mappings().all()
        agencies = {a.id: a for a in s.execute(select(Agency)).scalars()}
        now = now_local()
        t = Table("id", "agency", "open", "7d", "total", "fulfilled", "partial", "denied",
                  "abandoned", "median days", "fees paid")  # fmt: skip
        for row in rows:
            a = agencies[row["agency_id"]]
            mo, mn = ratelimit.limits_for(a)
            u = ratelimit.usage(s, a.id, now=now)
            med = row["median_days_to_fulfil"]
            t.add_row(
                str(a.id), a.name, f"{u['open']}/{mo}", f"{u['submitted_7d']}/{mn}",
                str(row["requests_total"]), str(row["fulfilled"]),
                str(row["partially_fulfilled"]), str(row["denied"]), str(row["abandoned"]),
                f"{med:.1f}" if med is not None else "", f"${row['fees_paid_total']}",
            )  # fmt: skip
        console.print(t)
