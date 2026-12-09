from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Annotated

import typer
from rich.table import Table
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from casefile import ratelimit
from casefile.cli.common import (
    console,
    die,
    edit_text,
    err,
    fmt_d,
    fmt_dt,
    get_agency,
    get_case,
    get_request,
    now_local,
    operator,
    parse_when,
    require_tty,
    rid,
    session,
    tz,
)
from casefile.config import get_settings
from casefile.enums import ActorKind, ItemStatus, RecordKind, RequestStatus
from casefile.lifecycle import (
    CLOSED,
    OPEN_WITH_AGENCY,
    TransitionError,
    add_note,
    create_draft,
    edit_body,
    set_item_status,
    transition,
    update_fields,
)
from casefile.models import Agency, RecordsRequest
from casefile.render import DEFAULT_KINDS, TemplateValidationError, build_input, render

app = typer.Typer(no_args_is_help=True, help="Public records requests.")
Opt = typer.Option
HUMAN = ActorKind.HUMAN
S = RequestStatus


# --- display helpers ----------------------------------------------------------------------


def _plain(text: str) -> None:
    """Print request text verbatim (no rich markup: bodies may contain [brackets])."""
    console.print(text, markup=False, highlight=False, end="" if text.endswith("\n") else "\n")


def _usage_line(s: Session, agency: Agency, stage: ratelimit.Stage, exclude: int | None) -> str:
    now = now_local()
    u = ratelimit.usage(s, agency.id, now=now, exclude_request_id=exclude)
    max_open, max_new = ratelimit.limits_for(agency)
    pending = f", {u['approved_pending']} approved-pending" if u["approved_pending"] else ""
    return (
        f"{agency.name}: {u['open']}/{max_open} open, "
        f"{u['submitted_7d']}/{max_new} submitted in 7d{pending}"
    )


def _checklist(r: RecordsRequest) -> None:
    a = r.agency
    console.print(f"\n[bold]Submission checklist for {rid(r)} → {a.name}[/bold]")
    if a.portal_url and a.portal_url != "TODO":
        console.print(f"  [ ] Portal ({a.portal_type}): {a.portal_url}", markup=False)
    else:
        console.print(
            f"  [ ] Portal URL not set. Find it on the agency's site, then: "
            f"casefile agency edit {a.id} --portal-url <url> --portal-type <type>",
            markup=False,
        )
    if a.records_email:
        console.print(f"  [ ] or email: {a.records_email}", markup=False)
    console.print(f"  [ ] Paste the text:  casefile request show {rid(r)} --body | pbcopy",
                  markup=False)  # fmt: skip
    kinds = ", ".join(i.kind for i in r.items)
    console.print(f"  [ ] Confirm the form lists every record type: {kinds}", markup=False)
    console.print("  [ ] Use the reply-to address in the letter as the contact email", markup=False)
    console.print("  [ ] Note the agency's tracking number", markup=False)
    console.print(f"  [ ] Then: casefile request mark-submitted {rid(r)} --portal-ref <number>",
                  markup=False)  # fmt: skip


def _print_header(r: RecordsRequest) -> None:
    console.print(
        f"[bold]{rid(r)}[/bold]  [cyan]{r.status}[/cyan]  {r.agency.name} ({r.state})  "
        f"case: {r.case.slug}"
    )
    console.print(f"statute: {r.statute}", markup=False)
    pairs = [
        ("approved", fmt_dt(r.approved_at)), ("submitted", fmt_dt(r.submitted_at)),
        ("fulfilled", fmt_dt(r.fulfilled_at)), ("follow-up", fmt_d(r.follow_up_at)),
        ("due", fmt_d(r.due_at)), ("portal ref", r.portal_ref or ""),
        ("fee quoted", f"${r.fee_quoted}" if r.fee_quoted is not None else ""),
        ("fee paid", f"${r.fee_paid}" if r.fee_paid is not None else ""),
        ("denial basis", r.denial_basis or ""),
    ]  # fmt: skip
    shown = "  ".join(f"{k}: {v}" for k, v in pairs if v)
    if shown:
        console.print(shown, markup=False)
    console.print("items: " + ", ".join(f"{i.kind}={i.status}" for i in r.items), markup=False)


def _parse_money(v: str | None, name: str) -> Decimal | None:
    if v is None:
        return None
    try:
        d = Decimal(v.lstrip("$").replace(",", ""))
    except InvalidOperation:
        die(f"bad amount for {name}: {v!r}")
    if d < 0:
        die(f"{name} cannot be negative")
    return d.quantize(Decimal("0.01"))


def _parse_items(specs: list[str]) -> list[tuple[RecordKind, ItemStatus]]:
    out = []
    for spec in specs:
        k, _, st = spec.partition("=")
        try:
            out.append((RecordKind(k.strip().lower()), ItemStatus(st.strip().lower())))
        except ValueError:
            die(
                f"bad --item {spec!r}; expected kind=status, kinds: "
                f"{', '.join(RecordKind)}; statuses: {', '.join(ItemStatus)}"
            )
    return out


# --- commands -----------------------------------------------------------------------------


@app.command("draft")
def draft(
    case: Annotated[str, typer.Argument(help="Case id or slug")],
    agency: Annotated[str, typer.Argument(help="Agency id or (unique part of) name")],
    kind: Annotated[
        list[RecordKind] | None, Opt(help="Record kind (repeatable). Default: all five")
    ] = None,
    force: Annotated[bool, Opt(help="Allow a second live request to the same agency")] = False,
) -> None:
    """Render a request from the agency's state template and save it as a draft."""
    with session() as s:
        c, a = get_case(s, case), get_agency(s, agency)
        live = s.execute(
            select(RecordsRequest.id).where(
                RecordsRequest.case_id == c.id,
                RecordsRequest.agency_id == a.id,
                RecordsRequest.status.not_in(CLOSED),
            )
        ).scalars().all()  # fmt: skip
        if live and not force:
            die(f"case already has a live request to {a.name}: "
                f"{', '.join(f'R-{i}' for i in live)} (use --force)")  # fmt: skip

        kinds = kind or list(DEFAULT_KINDS)
        inp = build_input(c, a, kinds, get_settings(), today=now_local().date())
        try:
            rendered = render(inp)
        except TemplateValidationError as e:
            err.print(f"[red]Refusing to draft: missing required information for {a.state}[/red]")
            for m in e.result.errors:
                err.print(f"  ✗ {m}", markup=False)
            for m in e.result.warnings:
                err.print(f"  ! {m}", markup=False)
            err.print(f"Fix with `casefile case edit {c.slug} ...` and retry.", markup=False)
            raise typer.Exit(1) from None

        r = create_draft(
            s, case=c, agency=a, body=rendered.body, statute=rendered.statute, kinds=kinds,
            actor=HUMAN, actor_name=operator(), payload={"warnings": rendered.warnings},
        )  # fmt: skip
        _plain(rendered.body)
        console.rule()
        for w in rendered.warnings:
            console.print(f"[yellow]! {w}[/yellow]", markup=True, highlight=False)
        violations = ratelimit.check(s, a, ratelimit.Stage.APPROVE, now=now_local(),
                                     exclude_request_id=r.id)  # fmt: skip
        console.print(_usage_line(s, a, ratelimit.Stage.APPROVE, r.id), markup=False)
        for v in violations:
            console.print(f"[yellow]! approval would exceed a rate limit: {v}[/yellow]")
        console.print(f"drafted [bold]{rid(r)}[/bold]. Review, then: "
                      f"casefile request approve {rid(r)}")  # fmt: skip


@app.command("show")
def show(
    request: str,
    body: Annotated[bool, Opt("--body", help="Print only the request text (for pbcopy)")] = False,
    events: Annotated[bool, Opt(help="Show the event timeline")] = True,
) -> None:
    """Show a request: header, items, body, timeline and (if approved) the checklist."""
    with session() as s:
        r = get_request(s, request)
        if body:
            _plain(r.body)
            return
        _print_header(r)
        console.rule("body")
        _plain(r.body)
        if events:
            console.rule("timeline")
            for e in r.events:
                arrow = f"{e.from_status or '∅'} → {e.to_status}" if e.to_status else e.kind
                who = f"{e.actor}:{e.actor_name}" if e.actor_name else e.actor
                extra = []
                if e.note:
                    extra.append(e.note)
                if e.kind in ("field_update", "item_update", "rate_limit_override"):
                    extra.append(str(e.payload))
                console.print(f"{fmt_dt(e.at)}  {arrow:<34} {who:<16} {' | '.join(extra)}",
                              markup=False, highlight=False)  # fmt: skip
        if r.status == S.APPROVED:
            _checklist(r)


@app.command("list")
def list_(
    status: Annotated[list[RequestStatus] | None, Opt(help="Filter (repeatable)")] = None,
    agency: str | None = None,
    case: str | None = None,
    open_: Annotated[bool, Opt("--open", help="Only requests not closed")] = False,
) -> None:
    """List requests."""
    with session() as s:
        stmt = select(RecordsRequest).order_by(RecordsRequest.id.desc())
        if status:
            stmt = stmt.where(RecordsRequest.status.in_(status))
        if open_:
            stmt = stmt.where(RecordsRequest.status.not_in(CLOSED))
        if agency:
            stmt = stmt.where(RecordsRequest.agency_id == get_agency(s, agency).id)
        if case:
            stmt = stmt.where(RecordsRequest.case_id == get_case(s, case).id)
        t = Table("id", "status", "agency", "case", "submitted", "follow-up", "fee")
        for r in s.execute(stmt).scalars():
            t.add_row(rid(r), r.status, r.agency.name, r.case.slug, fmt_d(r.submitted_at),
                      fmt_d(r.follow_up_at), f"{r.fee_quoted or ''}")  # fmt: skip
        console.print(t)


@app.command("edit")
def edit(
    request: str,
    file: Annotated[
        Path | None, Opt(help="Read the new body from a file instead of $EDITOR")
    ] = None,
) -> None:
    """Edit the request text. Editing an approved request sends it back to drafted."""
    with session() as s:
        r = get_request(s, request)
        new = file.read_text() if file else edit_text(r.body)
        if new is None or new == r.body:
            console.print("no changes")
            return
        was = r.status
        try:
            edit_body(s, r, new, actor=HUMAN, actor_name=operator())
        except TransitionError as e:
            die(str(e))
        console.print(f"{rid(r)} body updated")
        if was == S.APPROVED:
            console.print("[yellow]approval revoked: status is drafted again; re-approve[/yellow]")


@app.command("rerender")
def rerender(request: str) -> None:
    """Re-render the body from current case data (after `case edit`). Revokes approval."""
    with session() as s:
        r = get_request(s, request)
        kinds = [RecordKind(i.kind) for i in r.items]
        inp = build_input(r.case, r.agency, kinds, get_settings(), today=now_local().date())
        try:
            rendered = render(inp)
        except TemplateValidationError as e:
            die("; ".join(e.result.errors))
        if rendered.body == r.body:
            console.print("no changes")
            return
        try:
            edit_body(s, r, rendered.body, actor=HUMAN, actor_name=operator())
        except TransitionError as e:
            die(str(e))
        _plain(rendered.body)
        console.print(f"{rid(r)} re-rendered; status {r.status}")


@app.command("approve")
def approve(
    request: str,
    override_reason: Annotated[
        str | None, Opt(help="Approve despite a rate limit; logged with the violations")
    ] = None,
) -> None:
    """Approve a draft for submission. Interactive only: you must type the request id."""
    require_tty("approval")
    with session() as s:
        r = get_request(s, request)
        if r.status != S.DRAFTED:
            die(f"{rid(r)} is {r.status}; only drafted requests can be approved")
        _print_header(r)
        console.rule("body")
        _plain(r.body)
        console.rule()
        console.print(_usage_line(s, r.agency, ratelimit.Stage.APPROVE, r.id), markup=False)
        if override_reason:
            console.print(f"[yellow]override reason: {override_reason}[/yellow]")
        typed = typer.prompt(f"Type {rid(r)} to approve sending this to {r.agency.name}")
        if typed.strip().upper() != rid(r):
            die("not approved")
        try:
            transition(s, r, S.APPROVED, actor=HUMAN, actor_name=operator(),
                       override_reason=override_reason)  # fmt: skip
        except ratelimit.RateLimitExceeded as e:
            err.print("[red]rate limit:[/red]")
            for v in e.violations:
                err.print(f"  ✗ {v}", markup=False)
            die("not approved. Wait, or rerun with --override-reason '...' (logged)")
        except TransitionError as e:
            die(str(e))
        console.print(f"[green]{rid(r)} approved[/green]")
        _checklist(r)


@app.command("mark-submitted")
def mark_submitted(
    request: str,
    portal_ref: Annotated[str | None, Opt(help="Agency tracking number")] = None,
    via: Annotated[str | None, Opt(help="portal / email / mail / phone")] = None,
    at: Annotated[str | None, Opt(help="When you submitted (default now)")] = None,
    override_reason: Annotated[str | None, Opt(help="Interactive only; logged")] = None,
) -> None:
    """Record that you submitted an approved request (casefile never submits for you)."""
    if override_reason:
        require_tty("a rate-limit override")
    when = parse_when(at) or now_local()
    if when > now_local() + timedelta(minutes=5):
        die("--at is in the future")
    with session() as s:
        r = get_request(s, request)
        try:
            transition(s, r, S.SUBMITTED, actor=HUMAN, actor_name=operator(), now=when,
                       payload={"via": via} if via else None,
                       override_reason=override_reason)  # fmt: skip
        except ratelimit.RateLimitExceeded as e:
            die("; ".join(e.violations) + " (run interactively with --override-reason to proceed)")
        except TransitionError as e:
            die(str(e))
        if portal_ref:
            update_fields(s, r, actor=HUMAN, actor_name=operator(), now=when,
                          portal_ref=portal_ref)  # fmt: skip
        console.print(f"{rid(r)} submitted {fmt_dt(when)}; follow up {fmt_d(r.follow_up_at)}")


@app.command("log-event")
def log_event(
    request: str,
    status: Annotated[RequestStatus | None, Opt(help="New status")] = None,
    note: Annotated[str | None, Opt(help="Free text (what they said, who you spoke to)")] = None,
    fee_quoted: Annotated[str | None, Opt(help="Amount quoted, e.g. 42.50")] = None,
    fee_paid: Annotated[str | None, Opt(help="Amount paid")] = None,
    due: Annotated[str | None, Opt(help="Deadline, e.g. pay-by date")] = None,
    follow_up: Annotated[str | None, Opt(help="Next follow-up (date or +Nd)")] = None,
    denial_basis: Annotated[str | None, Opt(help="Exemption cited, e.g. 119.071(2)(c)")] = None,
    portal_ref: str | None = None,
    item: Annotated[
        list[str] | None, Opt(help="Record kind outcome, e.g. bwc=received (repeatable)")
    ] = None,
    at: Annotated[str | None, Opt(help="When it happened (default now)")] = None,
) -> None:
    """Record what happened: a status change, fee, deadline, item outcome and/or a note."""
    if not any([status, note, fee_quoted, fee_paid, due, follow_up, denial_basis, portal_ref,
                item]):  # fmt: skip
        die("nothing to log; pass --status, --note, --fee-quoted, --item, ...")
    when = parse_when(at) or now_local()
    fields: dict[str, object] = {}
    if (v := _parse_money(fee_quoted, "--fee-quoted")) is not None:
        fields["fee_quoted"] = v
    if (v := _parse_money(fee_paid, "--fee-paid")) is not None:
        fields["fee_paid"] = v
    if due:
        fields["due_at"] = parse_when(due, date_time=datetime.max.time().replace(microsecond=0))
    if denial_basis:
        fields["denial_basis"] = denial_basis
    if portal_ref:
        fields["portal_ref"] = portal_ref
    items = _parse_items(item or [])

    with session() as s:
        r = get_request(s, request)
        who = {"actor": HUMAN, "actor_name": operator(), "now": when}
        if status == S.PAID and "fee_paid" not in fields and r.fee_paid is None and r.fee_quoted:
            fields["fee_paid"] = r.fee_quoted
            console.print(f"assuming fee paid = quoted ${r.fee_quoted}")
        try:
            if status:
                transition(s, r, status, note=note, **who)  # type: ignore[arg-type]
            # after the transition, so an explicit --follow-up wins over the automatic one
            if follow_up:
                fields["follow_up_at"] = parse_when(follow_up, date_time=datetime.min.time())
            if fields:
                update_fields(s, r, **who, **fields)  # type: ignore[arg-type]
            for k, st in items:
                set_item_status(s, r, k, st, **who)  # type: ignore[arg-type]
            if note and not status:
                add_note(s, r, note, **who)  # type: ignore[arg-type]
        except (TransitionError, ValueError) as e:
            die(str(e))

        console.print(f"{rid(r)} → {r.status}", markup=False)
        if status == S.DENIED and not r.denial_basis:
            console.print("[yellow]! record the exemption cited with --denial-basis[/yellow]")
        if status in (S.FULFILLED, S.PARTIALLY_FULFILLED):
            pending = [i.kind for i in r.items if i.status == ItemStatus.PENDING]
            if pending:
                console.print(
                    f"[yellow]! items still pending: {', '.join(pending)} "
                    "(set with --item kind=received|denied|no_records)[/yellow]"
                )


@app.command("due")
def due(
    days: Annotated[int, Opt(help="Look ahead N days")] = 0,
) -> None:
    """What needs attention: follow-ups, deadlines, approved-but-unsubmitted requests."""
    settings = get_settings()
    now = now_local()
    horizon = datetime.combine(now.date() + timedelta(days=days), datetime.max.time(), tz())
    stale = now - timedelta(days=settings.approved_stale_days)
    with session() as s:
        reqs = s.execute(
            select(RecordsRequest).where(
                or_(
                    (RecordsRequest.follow_up_at <= horizon)
                    & RecordsRequest.status.in_(OPEN_WITH_AGENCY),
                    (RecordsRequest.due_at <= horizon) & RecordsRequest.status.not_in(CLOSED),
                    (RecordsRequest.status == S.APPROVED) & (RecordsRequest.approved_at <= stale),
                )
            )
        ).scalars().all()  # fmt: skip
        rows: list[tuple[datetime, str, RecordsRequest]] = []
        for r in reqs:
            if r.status in OPEN_WITH_AGENCY and r.follow_up_at and r.follow_up_at <= horizon:
                rows.append((r.follow_up_at, "follow up", r))
            if r.status not in CLOSED and r.due_at and r.due_at <= horizon:
                rows.append((r.due_at, "deadline", r))
            if r.status == S.APPROVED and r.approved_at and r.approved_at <= stale:
                rows.append((r.approved_at, "approved, not submitted", r))
        if not rows:
            console.print("nothing due")
            return
        t = Table("when", "", "id", "why", "status", "agency", "case", "contact")
        for when, why, r in sorted(rows, key=lambda x: x[0]):
            overdue = "[red]overdue[/red]" if when < now else ""
            contact = r.agency.records_email or (
                r.agency.portal_url if r.agency.portal_url != "TODO" else ""
            )
            ref = f" #{r.portal_ref}" if r.portal_ref else ""
            t.add_row(fmt_d(when), overdue, rid(r), why, r.status, r.agency.name + ref,
                      r.case.slug, contact or "")  # fmt: skip
        console.print(t)
