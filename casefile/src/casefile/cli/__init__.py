"""Typer CLI entry point."""

from pathlib import Path
from typing import Annotated

import typer

from casefile.cli import agency, asset, case, export, flag, inbox, request
from casefile.cli import redact as redact_cli
from casefile.cli import render as render_cli
from casefile.cli import youtube as youtube_cli
from casefile.cli.common import console, session
from casefile.seed import SEED_DIR, load_agencies

app = typer.Typer(no_args_is_help=True, help="casefile: records requests → production.")
db_app = typer.Typer(no_args_is_help=True, help="Database utilities.")
app.add_typer(db_app, name="db")
app.add_typer(case.app, name="case")
app.add_typer(request.app, name="request")
app.add_typer(agency.app, name="agency")
app.add_typer(inbox.app, name="inbox")
app.add_typer(asset.app, name="asset")
app.add_typer(flag.app, name="flag")
app.add_typer(export.app, name="export")
app.add_typer(redact_cli.app, name="redact")
app.add_typer(youtube_cli.app, name="youtube")
app.command("render")(render_cli.render)


@app.command("web")
def web(
    port: Annotated[int, typer.Option(help="Port on 127.0.0.1")] = 8765,
    open_browser: Annotated[bool, typer.Option("--open/--no-open")] = False,
) -> None:
    """Local web UI: case/request boards, request timeline, flag review.

    Listens on 127.0.0.1 only and needs the one-time link it prints (a random token), so
    other sites and users on this machine cannot use it."""
    import webbrowser

    import uvicorn

    from casefile.web.app import create_app

    app_ = create_app(port=port)
    url = f"http://127.0.0.1:{port}/?token={app_.state.token}"
    console.print(f"casefile web UI: {url}", markup=False, soft_wrap=True)
    if open_browser:
        webbrowser.open(url)
    uvicorn.run(app_, host="127.0.0.1", port=port, log_level="warning")


@db_app.command("seed")
def seed(
    path: Annotated[Path, typer.Option(exists=True)] = SEED_DIR / "fl_agencies.yaml",
) -> None:
    """Load agencies from a seed YAML (idempotent)."""
    with session() as s:
        created, skipped = load_agencies(s, path)
    console.print(f"agencies: {created} created, {skipped} already present")
