"""Shared CLI plumbing: sessions, lookups, time parsing, output."""

from __future__ import annotations

import getpass
import os
import shlex
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import NoReturn
from zoneinfo import ZoneInfo

import typer
from rich.console import Console
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from casefile.config import get_settings
from casefile.db import session_scope
from casefile.models import Agency, Case, RecordsRequest
from casefile.timefmt import fmt_ts as fmt_ts

console = Console()
err = Console(stderr=True)


@contextmanager
def session() -> Iterator[Session]:
    """Unit of work for one command. Tests replace this to run inside a rolled-back txn."""
    with session_scope() as s:
        yield s


def die(msg: str, code: int = 1) -> NoReturn:
    err.print(f"[red]error:[/red] {msg}")
    raise typer.Exit(code)


def operator() -> str:
    return get_settings().operator_name or getpass.getuser()


def require_tty(action: str) -> None:
    """Refuse unless a human is at an interactive terminal (no pipes, no scripts, no agents)."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        die(f"{action} requires an interactive terminal; it cannot be scripted or piped", 2)


# --- lookups --------------------------------------------------------------------------------


def get_case(s: Session, ref: str) -> Case:
    stmt = (
        select(Case).where(Case.id == int(ref))
        if ref.isdigit()
        else select(Case).where(Case.slug == ref)
    )
    c = s.execute(stmt).scalar_one_or_none()
    if c is None:
        die(f"no case {ref!r} (use id or slug; see `casefile case list`)")
    return c


def get_agency(s: Session, ref: str) -> Agency:
    if ref.isdigit():
        a = s.get(Agency, int(ref))
        if a is None:
            die(f"no agency with id {ref}")
        return a
    matches = list(
        s.execute(select(Agency).where(func.lower(Agency.name).contains(ref.lower()))).scalars()
    )
    exact = [a for a in matches if a.name.lower() == ref.lower()]
    if len(exact) == 1:
        return exact[0]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        die(f"no agency matching {ref!r} (see `casefile agency list`)")
    names = "\n  ".join(f"{a.id}: {a.name} ({a.state})" for a in matches)
    die(f"{ref!r} is ambiguous; use the id:\n  {names}")


def parse_request_ref(ref: str) -> int:
    r = ref.upper().removeprefix("R-").removeprefix("R")
    if not r.isdigit():
        die(f"bad request id {ref!r}; expected e.g. R-12 or 12")
    return int(r)


def get_request(s: Session, ref: str) -> RecordsRequest:
    r = s.get(RecordsRequest, parse_request_ref(ref))
    if r is None:
        die(f"no request {ref}")
    return r


def rid(req: RecordsRequest) -> str:
    return f"R-{req.id}"


# --- time -----------------------------------------------------------------------------------


def tz() -> ZoneInfo:
    return ZoneInfo(get_settings().timezone)


def now_local() -> datetime:
    return datetime.now(tz())


def parse_when(value: str | None, *, date_time: time = time(12, 0)) -> datetime | None:
    """ISO date or datetime; naive values are local time. A bare date gets `date_time`.

    Also accepts 'today' and relative '+Nd' / '-Nd'.
    """
    if value is None:
        return None
    v = value.strip().lower()
    base: date | datetime
    if v == "today":
        base = now_local().date()
    elif v[:1] in "+-" and v.endswith("d") and v[1:-1].isdigit():
        base = now_local().date() + timedelta(days=int(v[:-1]))
    else:
        try:
            base = datetime.fromisoformat(value) if "t" in v or ":" in v else date.fromisoformat(v)
        except ValueError:
            die(f"cannot parse date/time {value!r}; use YYYY-MM-DD[THH:MM], today, or +Nd")
    if not isinstance(base, datetime):
        base = datetime.combine(base, date_time)
    return base if base.tzinfo else base.replace(tzinfo=tz())


def fmt_dt(dt: datetime | None) -> str:
    return "" if dt is None else dt.astimezone(tz()).strftime("%Y-%m-%d %H:%M")


def fmt_d(dt: datetime | None) -> str:
    return "" if dt is None else dt.astimezone(tz()).strftime("%Y-%m-%d")


def edit_text(text: str) -> str | None:
    """Open text in $VISUAL/$EDITOR; return the edited text, or None if unchanged."""
    editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi"
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "request.txt"
        path.write_text(text)
        if subprocess.call([*shlex.split(editor), str(path)]) != 0:
            die("editor exited with an error; nothing changed")
        new = path.read_text()
    return None if new == text else new


# --- media helpers ------------------------------------------------------------------------------


def ts_seconds(v: str) -> float:
    """'83.5', '1:23.5' or '0:01:23.5' → seconds; ValueError otherwise."""
    try:
        parts = [float(p) for p in v.strip().split(":")]
    except ValueError:
        parts = []
    if not 1 <= len(parts) <= 3 or any(p < 0 for p in parts):
        raise ValueError(f"bad timestamp {v!r}; use seconds or M:SS(.s)")
    total = 0.0
    for p in parts:
        total = total * 60 + p
    return total


def parse_ts(v: str) -> float:
    try:
        return ts_seconds(v)
    except ValueError as e:
        die(str(e))


def parse_ref(ref: str, prefix: str) -> int:
    r = ref.upper().removeprefix(f"{prefix}-").removeprefix(prefix).removeprefix("#")
    if not r.isdigit():
        die(f"bad id {ref!r}; expected e.g. {prefix}-12 or 12")
    return int(r)
