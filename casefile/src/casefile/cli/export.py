"""`casefile export`: hand a case to the Remotion production side (M6)."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from rich.table import Table

from casefile.cli.common import console, die, get_case, operator, session
from casefile.config import get_settings
from casefile.export.bundle import Export, ExportError, build, default_out, write

app = typer.Typer(no_args_is_help=True, help="Export a case for the Remotion render (M6).")


def show_checks(exp: Export) -> None:
    if not exp.checks:
        console.print("[green]checklist clear[/green]")
        return
    t = Table(title=f"{exp.case.slug}: export checklist", show_lines=False)
    t.add_column("")
    t.add_column("area")
    t.add_column("what", overflow="fold")
    for c in exp.checks:
        mark = "[red]BLOCKER[/red]" if c.level == "blocker" else "[yellow]warning[/yellow]"
        t.add_row(mark, c.area, c.message)
    console.print(t)


@app.command("check")
def check(case_ref: Annotated[str, typer.Argument(metavar="CASE")]) -> None:
    """List what blocks the export and what the overlays will lack. Writes nothing."""
    with session() as s:
        exp = build(s, get_case(s, case_ref))
        show_checks(exp)
        d = exp.doc
        console.print(
            f"{len(d['people'])} people, {len(d['sources'])} sources, "
            f"{len(d['transcript'])} caption lines, {len(d['mutes'])} mutes, "
            f"{len(d['timeline'])} timeline events"
        )
        if exp.blockers:
            raise typer.Exit(1)


@app.command("run")
def run(
    case_ref: Annotated[str, typer.Argument(metavar="CASE")],
    out: Annotated[Path | None, typer.Option(help="Bundle directory")] = None,
    media: Annotated[
        bool,
        typer.Option(
            "--media/--no-media",
            help="Encode muted mezzanine media (--no-media still reuses ones already encoded)",
        ),
    ] = True,
) -> None:
    """Write case.json, manifest.json and (by default) muted media. Refuses on blockers."""
    settings = get_settings()
    with session() as s:
        c = get_case(s, case_ref)
        exp = build(s, c)
        show_checks(exp)
        if exp.blockers:
            die(f"not exported: {len(exp.blockers)} blockers")
        dst = out or default_out(settings, c)
        try:
            write(
                exp,
                dst,
                settings,
                operator=operator(),
                encode=media,
                progress=lambda m: console.print(m, markup=False),
            )
        except ExportError as e:
            die(str(e))
    console.print(f"exported to {dst}", markup=False, soft_wrap=True)
    if not media:
        console.print("media not encoded: run without --no-media before rendering")


@app.command("prune")
def prune(
    delete: Annotated[
        bool, typer.Option("--delete", help="Delete them (default: list only)")
    ] = False,
) -> None:
    """Cached mezzanines no case uses any more (old mutes, blur decisions or recipes).
    They are derived files: anything deleted is re-encoded when needed."""
    from casefile.export.bundle import cache_dir, cache_names
    from casefile.models import Case

    settings = get_settings()
    d = cache_dir(settings)
    with session() as s:
        used: set[str] = set()
        for c in s.query(Case).all():
            used |= cache_names(build(s, c))
    files = sorted(f for f in d.glob("*") if f.is_file()) if d.exists() else []
    stale = [f for f in files if f.name.removesuffix(".sha256") not in used]  # + hash sidecars
    total = sum(f.stat().st_size for f in stale)
    for f in stale:
        if delete:
            f.unlink()
    verb = "deleted" if delete else "unused (re-run with --delete)"
    media = [f for f in stale if not f.name.endswith(".sha256")]
    console.print(f"{len(media)} cached files, {total / 1e9:.2f} GB {verb}; {len(used)} in use")
