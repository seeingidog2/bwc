"""`casefile redact`: face/plate detection and review from the command line (M8).

Reviewing is easier on the file's Redaction page (boxes drawn over the video); the CLI covers
detection runs, listing, decisions and model management.
"""

from __future__ import annotations

from typing import Annotated

import typer
from rich.table import Table

from casefile.cli.asset import get_asset
from casefile.cli.common import console, die, fmt_ts, now_local, operator, session
from casefile.config import get_settings
from casefile.enums import RedactionStatus
from casefile.media.prep import original_path
from casefile.models import RedactionTrack
from casefile.redact import detect as det
from casefile.redact import review

app = typer.Typer(no_args_is_help=True, help="Face and plate redaction (M8).")


@app.command("models")
def models(
    fetch: Annotated[bool, typer.Option(help="Download missing models (pinned sha256)")] = False,
) -> None:
    """Show the detector models and whether they are installed and intact."""
    d = get_settings().models_path
    for m in det.MODELS:
        if fetch:
            det.fetch(d, m)
        try:
            det.model_path(d, m)
            state = "[green]ok[/green]"
        except det.ModelError as e:
            state = f"[red]{e}[/red]"
        console.print(f"{m.name}: {m.file} ({m.bytes / 1e6:.1f} MB, {m.license}) {state}")


def load_detectors(faces: bool, plates: bool) -> list[det.Detector]:
    st = get_settings()
    out: list[det.Detector] = []
    try:
        if faces:
            out.append(
                det.YuNet(det.model_path(st.models_path, det.FACE_MODEL), coreml=st.redact_coreml)
            )
        if plates:
            out.append(det.YoloPlates(det.model_path(st.models_path, det.PLATE_MODEL)))
    except det.ModelError as e:
        die(str(e))
    return out


@app.command("detect")
def detect(
    asset_ref: Annotated[str, typer.Argument(metavar="ASSET")],
    faces: Annotated[bool, typer.Option(help="Look for faces")] = True,
    plates: Annotated[bool, typer.Option(help="Look for licence plates")] = True,
    face_fps: Annotated[float, typer.Option(help="Frames per second scanned for faces")] = 10.0,
    plate_fps: Annotated[float, typer.Option(help="Frames per second scanned for plates")] = 3.0,
    replace: Annotated[
        bool, typer.Option(help="Re-run even if detected tracks already have decisions")
    ] = False,
) -> None:
    """Scan a video file and store face/plate tracks as suggestions to review."""
    if not (faces or plates):
        die("nothing to look for")
    dets = load_detectors(faces, plates)
    with session() as s:
        a = get_asset(s, asset_ref)
        try:
            rows = review.detect(
                s,
                a,
                original_path(a),
                dets,
                get_settings(),
                by=operator(),
                params=review.RunParams(face_fps=face_fps, plate_fps=plate_fps),
                replace=replace,
                progress=lambda m: console.print(m, markup=False),
            )
        except review.RedactError as e:
            die(str(e))
        run = review.run_info(a) or {}
        n_face = sum(1 for r in rows if r.kind == "face")
        console.print(
            f"A-{a.id}: {n_face} face and {len(rows) - n_face} plate tracks to review "
            f"({run.get('frames')} frames in {run.get('seconds')} s). "
            "Review them on the file's Redaction page."
        )


@app.command("retrack")
def retrack(
    asset_ref: Annotated[str, typer.Argument(metavar="ASSET")],
    replace: Annotated[
        bool, typer.Option(help="Re-track even if detected tracks already have decisions")
    ] = False,
) -> None:
    """Rebuild tracks from the last scan's saved detections (after a tracker change)."""
    with session() as s:
        a = get_asset(s, asset_ref)
        try:
            rows = review.retrack(
                s, a, original_path(a), get_settings(), by=operator(), replace=replace
            )
        except review.RedactError as e:
            die(str(e))
        n_face = sum(1 for r in rows if r.kind == "face")
        console.print(f"A-{a.id}: {n_face} face and {len(rows) - n_face} plate tracks to review")


@app.command("list")
def list_(asset_ref: Annotated[str, typer.Argument(metavar="ASSET")]) -> None:
    """Tracks on a file and their decisions."""
    with session() as s:
        a = get_asset(s, asset_ref)
        st = review.state(s, a)
        t = Table(title=f"A-{a.id} redaction")
        for c in ("id", "kind", "source", "from", "to", "hits", "score", "status", "by"):
            t.add_column(c)
        for r in review.tracks(s, a):
            t.add_row(
                f"R-{r.id}",
                r.kind,
                r.source,
                fmt_ts(r.t_start),
                fmt_ts(r.t_end),
                str(r.hits),
                f"{r.score_max:.2f}" if r.score_max is not None else "",
                r.status,
                r.decided_by or "",
            )
        console.print(t)
        so = "signed off" if st.signed else ("sign-off is stale" if st.stale else "not signed off")
        console.print(
            f"{st.pending} pending, {st.blur} blur, {st.keep} keep, {st.false} false; {so}"
        )
        for b in review.blockers(s, a):
            console.print(f"[red]blocker[/red] {b}")


@app.command("decide")
def decide(
    track_ref: Annotated[str, typer.Argument(metavar="TRACK", help="R-12 or 12")],
    status: Annotated[str, typer.Argument(help="blur | keep | false | pending")],
    note: Annotated[str, typer.Option(help="Why (e.g. 'officer')")] = "",
) -> None:
    """Decide one track: blur it, keep it visible, or mark it a false detection."""
    if status not in {k.value for k in RedactionStatus}:
        die("status: blur, keep, false or pending")
    with session() as s:
        r = s.get(RedactionTrack, int(track_ref.upper().removeprefix("R-")))
        if r is None:
            die(f"no track {track_ref}")
        review.decide(r, status, by=operator(), now=now_local(), note=note)
        console.print(f"R-{r.id}: {r.status}")


@app.command("signoff")
def signoff(
    asset_ref: Annotated[str, typer.Argument(metavar="ASSET")],
    note: Annotated[str, typer.Option()] = "",
) -> None:
    """Confirm you watched the whole file with every box shown and nothing is missing."""
    with session() as s:
        a = get_asset(s, asset_ref)
        try:
            review.sign_off(s, a, by=operator(), now=now_local(), note=note)
        except review.RedactError as e:
            die(str(e))
        console.print(f"A-{a.id}: redaction signed off by {operator()}")
