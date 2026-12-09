from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Annotated

import typer
from rich.table import Table
from sqlalchemy import select
from sqlalchemy.orm import Session

from casefile.cli.common import (
    console,
    die,
    fmt_dt,
    get_request,
    operator,
    parse_when,
    rid,
    session,
)
from casefile.config import get_settings
from casefile.enums import InboundStatus, RequestStatus
from casefile.mail.classify import Classification
from casefile.mail.ingest import Facts, accept, ignore, process, reload_message, store
from casefile.mail.llm import JSONLLM, LLMError, OpenRouterLLM
from casefile.mail.message import MailMessage
from casefile.mail.sources import EmlSource, GmailSource, Source, gmail_credentials
from casefile.models import InboundEmail

app = typer.Typer(no_args_is_help=True, help="Agency email: ingest, classify, review queue.")
Opt = typer.Option


def make_llm() -> JSONLLM:
    """Factory (tests replace it)."""
    try:
        return OpenRouterLLM(get_settings())
    except LLMError as e:
        die(str(e))


def _known_ids() -> set[str]:
    with session() as s:
        return set(s.execute(select(InboundEmail.message_id)).scalars())


def _run(messages: Iterable[MailMessage], llm: JSONLLM, dry_run: bool) -> None:
    settings = get_settings()
    counts: dict[str, int] = {}
    for msg in messages:
        if dry_run:
            console.print(f"would ingest: {msg.received_at}  {msg.from_addr}  {msg.subject}",
                          markup=False)  # fmt: skip
            continue
        # One transaction per email: a failure on one never loses the others.
        with session() as s:
            e = store(s, msg, Path(settings.data_dir))
            if e is None:
                counts["duplicate"] = counts.get("duplicate", 0) + 1
                continue
            outcome = process(s, e, msg, llm, settings)
            counts[outcome] = counts.get(outcome, 0) + 1
            req = f"R-{e.matched_request_id}" if e.matched_request_id else "unmatched"
            colour = {"applied": "green", "needs_review": "yellow", "error": "red"}.get(outcome)
            console.print(f"[{colour}]{outcome:<12}[/{colour}] #{e.id} {req:<10} "
                          f"{(e.subject or '')[:70]}", highlight=False)  # fmt: skip
    if counts:
        console.print(", ".join(f"{k}: {v}" for k, v in sorted(counts.items())))
    elif not dry_run:
        console.print("no new email")


@app.command("auth")
def auth() -> None:
    """Authorize read-only Gmail access (opens a browser once; token saved under .secrets/)."""
    s = get_settings()
    try:
        gmail_credentials(Path(s.gmail_client_secrets), Path(s.gmail_token), interactive=True)
    except FileNotFoundError as e:
        die(str(e))
    console.print(f"Gmail authorized (read-only). Token: {s.gmail_token}")


@app.command("pull")
def pull(
    limit: Annotated[int | None, Opt(help="Max new emails this run")] = None,
    dry_run: Annotated[bool, Opt(help="List what would be ingested; no LLM calls")] = False,
) -> None:
    """Fetch new email from the Gmail label, classify, apply or queue."""
    s = get_settings()
    try:
        src: Source = GmailSource.connect(Path(s.gmail_client_secrets), Path(s.gmail_token),
                                          s.gmail_label)  # fmt: skip
        msgs = list(src.fetch(_known_ids(), limit))
    except (PermissionError, LookupError, FileNotFoundError) as e:
        die(str(e))
    _run(msgs, make_llm() if not dry_run else None, dry_run)  # type: ignore[arg-type]


@app.command("import")
def import_(
    paths: Annotated[list[Path], typer.Argument(exists=True, help=".eml files or directories")],
    limit: int | None = None,
    dry_run: bool = False,
) -> None:
    """Ingest .eml files (forwarded/exported mail) through the same pipeline."""
    msgs = list(EmlSource(paths).fetch(_known_ids(), limit))
    _run(msgs, make_llm() if not dry_run else None, dry_run)  # type: ignore[arg-type]


@app.command("list")
def list_(
    status: Annotated[InboundStatus | None, Opt(help="Default: needs_review")] = None,
    all_: Annotated[bool, Opt("--all", help="Every status")] = False,
    limit: int = 50,
) -> None:
    """The review queue (or all ingested email with --all)."""
    with session() as s:
        stmt = select(InboundEmail).order_by(InboundEmail.id.desc()).limit(limit)
        if not all_:
            stmt = stmt.where(InboundEmail.status == (status or InboundStatus.NEEDS_REVIEW))
        t = Table("#", "received", "status", "from", "subject", "req", "proposed", "conf", "why")
        for e in s.execute(stmt).scalars():
            c = e.classification or {}
            t.add_row(
                str(e.id), fmt_dt(e.received_at), e.status, (e.from_addr or "")[:30],
                (e.subject or "")[:50],
                f"R-{e.matched_request_id}" if e.matched_request_id else "",
                c.get("new_status") or "", f"{e.confidence:.2f}" if e.confidence else "",
                "; ".join(e.review_reasons)[:80],
            )  # fmt: skip
        console.print(t)


def _get(s: Session, inbound_id: int) -> InboundEmail:
    e = s.get(InboundEmail, inbound_id)
    if e is None:
        die(f"no inbound email #{inbound_id}")
    return e


@app.command("show")
def show(inbound_id: int, full: Annotated[bool, Opt(help="Whole body")] = False) -> None:
    """Show an email, the LLM's proposal, and why it was queued."""
    with session() as s:
        e = _get(s, inbound_id)
        console.print(f"[bold]#{e.id}[/bold] {e.status}  {fmt_dt(e.received_at)}")
        console.print(f"From: {e.from_addr}\nSubject: {e.subject}", markup=False)
        if e.matched_request_id:
            console.print(f"Matched: R-{e.matched_request_id} via {e.match_method}")
        for a in e.attachments:
            console.print(f"Attachment: {a['filename']} ({a['bytes']} bytes) {a['path']}",
                          markup=False)  # fmt: skip
        console.rule("body")
        body = e.body_text if full else e.body_text[:3000]
        console.print(body, markup=False, highlight=False)
        if not full and len(e.body_text) > 3000:
            console.print("[dim]… truncated; --full for all[/dim]")
        console.rule("proposal")
        if e.classification:
            c = Classification.model_validate(e.classification)
            rows = {
                "summary": c.summary, "request": c.request_id, "status": c.new_status,
                "fee": c.fee_amount,
                "due": f"{c.due_date} ({c.due_reason})" if c.due_date else None,
                "agency ref": c.portal_ref, "denial basis": c.denial_basis,
                "items": ", ".join(f"{i.kind.value}={i.status.value}" for i in c.items) or None,
                "links": "\n  ".join(c.download_links) or None, "action": c.action_needed,
                "confidence": f"{e.confidence:.2f}" if e.confidence is not None else None,
            }  # fmt: skip
            for k, v in rows.items():
                if v not in (None, ""):
                    console.print(f"{k:>13}: {v}", markup=False, highlight=False)
            for q in c.evidence:
                console.print(f"     evidence: “{q}”", markup=False, highlight=False)
        if e.error:
            console.print(f"[red]error:[/red] {e.error}")
        for r in e.review_reasons:
            console.print(f"[yellow]! {r}[/yellow]", highlight=False)
        if e.status == InboundStatus.NEEDS_REVIEW:
            console.print(f"\nAccept: casefile inbox accept {e.id} [--request R-n] [--status s] "
                          f"[--fee x] [--due d]   Ignore: casefile inbox ignore {e.id}",
                          markup=False)  # fmt: skip
        if e.llm_meta:
            m = e.llm_meta
            console.print(f"[dim]{m.get('model')} tokens {m.get('prompt_tokens')}/"
                          f"{m.get('completion_tokens')} cost {m.get('cost')}[/dim]")  # fmt: skip


@app.command("accept")
def accept_(
    inbound_id: int,
    request: Annotated[str | None, Opt(help="Assign/override the matched request")] = None,
    status: Annotated[str | None, Opt(help="Override status ('none' = no status change)")] = None,
    fee: Annotated[str | None, Opt(help="Override fee ('none' to drop)")] = None,
    due: Annotated[str | None, Opt(help="Override due date ('none' to drop)")] = None,
    denial_basis: str | None = None,
    no_items: Annotated[bool, Opt(help="Do not apply per-record outcomes")] = False,
) -> None:
    """Accept a queued email's proposal, with corrections. You are recorded as the actor."""
    settings = get_settings()
    with session() as s:
        e = _get(s, inbound_id)
        if e.status not in (InboundStatus.NEEDS_REVIEW, InboundStatus.ERROR):
            die(f"#{e.id} is {e.status}; only queued email can be accepted")
        c = Classification.model_validate(e.classification) if e.classification else None
        facts = Facts.from_classification(c) if c else Facts()
        if request:
            req = get_request(s, request)
        elif e.matched_request_id:
            req = get_request(s, str(e.matched_request_id))
        else:
            die("no matched request; pass --request R-n")
        if status is not None:
            try:
                facts.new_status = None if status == "none" else RequestStatus(status)
            except ValueError:
                die(f"bad status {status!r}")
        if fee is not None:
            try:
                facts.fee_amount = None if fee == "none" else Decimal(fee.lstrip("$"))
            except InvalidOperation:
                die(f"bad fee {fee!r}")
        if due is not None:
            dt = None if due == "none" else parse_when(due)
            facts.due_date = dt.date() if dt else None
        if denial_basis is not None:
            facts.denial_basis = denial_basis
        if no_items:
            facts.items = ()
        try:
            accept(s, e, req, facts, reviewer=operator(), settings=settings)
        except (ValueError, RuntimeError) as err:
            die(str(err))
        console.print(f"#{e.id} applied to {rid(req)} → {req.status}")


@app.command("ignore")
def ignore_(inbound_id: int, reason: str | None = None) -> None:
    """Drop a queued email (kept in the DB, marked ignored)."""
    with session() as s:
        e = _get(s, inbound_id)
        ignore(s, e, reviewer=operator(), reason=reason)
        console.print(f"#{e.id} ignored")


@app.command("reclassify")
def reclassify(inbound_id: int) -> None:
    """Run the classifier again on a queued/errored email (e.g. after adding a portal ref)."""
    settings = get_settings()
    llm = make_llm()
    with session() as s:
        e = _get(s, inbound_id)
        if e.status not in (InboundStatus.NEEDS_REVIEW, InboundStatus.ERROR):
            die(f"#{e.id} is {e.status}; only queued/errored email can be reclassified")
        msg = reload_message(e)
        e.review_reasons, e.error = [], None
        outcome = process(s, e, msg, llm, settings)
        console.print(f"#{e.id} → {outcome}")
