"""`casefile flag …`: review PII/profanity suggestions. Every flag ends confirmed or rejected
by a named human; detectors only ever create `suggested` flags."""

from __future__ import annotations

from typing import Annotated

import typer
from rich.markup import escape
from rich.table import Table
from sqlalchemy import select

from casefile.cli.asset import aid, get_asset
from casefile.cli.common import (
    console,
    die,
    fmt_ts,
    get_case,
    operator,
    parse_ref,
    parse_ts,
    session,
)
from casefile.enums import FlagKind, FlagStatus
from casefile.media.prep import PrepError, add_manual_flag, review_flag
from casefile.models import Asset, Flag

app = typer.Typer(no_args_is_help=True, help="Review PII / profanity flags.")
Opt = typer.Option
Arg = typer.Argument


def fid(f: Flag) -> str:
    return f"F-{f.id}"


def _kind(v: str) -> FlagKind:
    try:
        return FlagKind(v.lower())
    except ValueError:
        die(f"bad kind {v!r}; one of: {', '.join(k.value for k in FlagKind)}")


def _status(v: str) -> FlagStatus | None:
    if v == "all":
        return None
    try:
        return FlagStatus(v)
    except ValueError:
        die("status must be suggested, confirmed, rejected or all")


@app.command("list")
def list_cmd(
    asset_ref: Annotated[str | None, Opt("--asset")] = None,
    case_ref: Annotated[str | None, Opt("--case")] = None,
    status: Annotated[str, Opt(help="suggested | confirmed | rejected | all")] = "suggested",
    kind: Annotated[str | None, Opt()] = None,
) -> None:
    """Flags in time order, with the words that triggered them."""
    if bool(asset_ref) == bool(case_ref):
        die("give exactly one of --asset or --case")
    st = _status(status)
    with session() as s:
        q = select(Flag).join(Asset, Asset.id == Flag.asset_id)
        if asset_ref:
            q = q.where(Flag.asset_id == get_asset(s, asset_ref).id)
        else:
            q = q.where(Asset.case_id == get_case(s, case_ref or "").id)
        if st:
            q = q.where(Flag.status == st)
        if kind:
            q = q.where(Flag.kind == _kind(kind))
        flags = list(s.scalars(q.order_by(Flag.asset_id, Flag.t_start, Flag.id)))
        t = Table(title=f"flags ({status})")
        for col in ("id", "asset", "at", "len", "kind", "text", "detector", "status"):
            t.add_column(col)
        for f in flags:
            p = f.payload or {}
            extra = f" [{p['role']}]" if p.get("role") else ""
            t.add_row(
                fid(f),
                f"A-{f.asset_id}",
                fmt_ts(f.t_start),
                f"{f.t_end - f.t_start:.1f}s",
                f.kind,
                escape((p.get("text") or p.get("note") or "") + extra),
                escape(f.detector),
                f.status + (f" ({f.reviewed_by})" if f.reviewed_by else ""),
            )
        console.print(t)
        console.print(f"{len(flags)} flag(s)")


@app.command("show")
def show(ref: Annotated[str, Arg(metavar="FLAG")]) -> None:
    """One flag with its transcript context and decision history."""
    with session() as s:
        f = s.get(Flag, parse_ref(ref, "F"))
        if f is None:
            die(f"no flag {ref}")
        p = f.payload or {}
        for k, v in [
            ("asset", f"A-{f.asset_id}"),
            ("kind", f.kind),
            ("region", f"{fmt_ts(f.t_start)} - {fmt_ts(f.t_end)}"),
            ("status", f.status),
            ("detector", f.detector),
            ("text", p.get("text", "")),
            ("context", p.get("context", "")),
            ("action", p.get("action", "")),
        ]:
            console.print(f"{k:>9}: {v}", highlight=False, markup=False, soft_wrap=True)
        if p.get("approx_timing"):
            console.print("  timing is interpolated (no word timestamps): widen before muting")
        for h in p.get("history", []):
            note = f" — {h['note']}" if h.get("note") else ""
            console.print(
                f"  {h['at'][:19]} {h['by']}: {h['from']} → {h['to']}{note}",
                highlight=False,
                markup=False,
            )


def _decide(
    refs: list[str], asset_ref: str | None, kind: str | None, decision: FlagStatus, note: str | None
) -> None:
    if refs and (asset_ref or kind):
        die("give flag ids, or --asset with --kind for a bulk decision, not both")
    who = operator()
    with session() as s:
        if refs:
            flags = []
            for r in refs:
                f = s.get(Flag, parse_ref(r, "F"))
                if f is None:
                    die(f"no flag {r}")
                flags.append(f)
        else:
            if not (asset_ref and kind):
                die("bulk decisions need both --asset and --kind (only pending suggestions)")
            a = get_asset(s, asset_ref)
            flags = list(
                s.scalars(
                    select(Flag)
                    .where(
                        Flag.asset_id == a.id,
                        Flag.kind == _kind(kind),
                        Flag.status == FlagStatus.SUGGESTED,
                    )
                    .order_by(Flag.t_start)
                )
            )
            if not flags:
                die(f"no pending {kind} suggestions on {aid(a)}")
        for f in flags:
            try:
                review_flag(s, f, decision, who, note)
            except PrepError as e:
                die(str(e))
        console.print(
            f"{decision.value} {len(flags)} flag(s) as {who}: " + ", ".join(fid(f) for f in flags),
            highlight=False,
        )


@app.command("confirm")
def confirm(
    refs: Annotated[list[str] | None, Arg(metavar="FLAG…")] = None,
    asset_ref: Annotated[str | None, Opt("--asset", help="Bulk: all pending of --kind")] = None,
    kind: Annotated[str | None, Opt()] = None,
    note: Annotated[str | None, Opt()] = None,
) -> None:
    """Confirm flags: they will be muted/blurred in the export."""
    _decide(refs or [], asset_ref, kind, FlagStatus.CONFIRMED, note)


@app.command("reject")
def reject(
    refs: Annotated[list[str] | None, Arg(metavar="FLAG…")] = None,
    asset_ref: Annotated[str | None, Opt("--asset")] = None,
    kind: Annotated[str | None, Opt()] = None,
    note: Annotated[str | None, Opt()] = None,
) -> None:
    """Reject flags (false positives). Re-running `asset detect` won't suggest them again."""
    _decide(refs or [], asset_ref, kind, FlagStatus.REJECTED, note)


@app.command("add")
def add(
    asset_ref: Annotated[str, Arg(metavar="ASSET")],
    kind: Annotated[str, Opt()],
    start: Annotated[str, Opt(help="Seconds or M:SS.s")],
    end: Annotated[str, Opt()],
    note: Annotated[str | None, Opt()] = None,
) -> None:
    """Add a region the detectors missed (confirmed immediately, by you)."""
    with session() as s:
        a = get_asset(s, asset_ref)
        try:
            f = add_manual_flag(s, a, _kind(kind), parse_ts(start), parse_ts(end), operator(), note)
        except PrepError as e:
            die(str(e))
        console.print(
            f"{fid(f)} confirmed: {f.kind} {fmt_ts(f.t_start)}-{fmt_ts(f.t_end)} on {aid(a)}"
        )
