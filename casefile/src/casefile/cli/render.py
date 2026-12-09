"""`casefile render`: export, stage into the Remotion project, render the Episode (M7)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer

from casefile.cli.common import console, die, get_case, now_local, operator, session
from casefile.cli.export import show_checks
from casefile.config import get_settings
from casefile.export.bundle import ExportError, build, default_out, write
from casefile.production import render as rnd


def render(
    case_ref: Annotated[str, typer.Argument(metavar="CASE")],
    final: Annotated[
        bool, typer.Option(help="Publishable render: refuses draft or unvoiced narration")
    ] = False,
    check: Annotated[bool, typer.Option(help="Export and plan only; render nothing")] = False,
    out: Annotated[Path | None, typer.Option(help="Output .mp4")] = None,
    stills: Annotated[
        str | None, typer.Option(help="Comma-separated frames to render as PNGs instead")
    ] = None,
    frames: Annotated[str | None, typer.Option(help="Partial render, e.g. 0-299")] = None,
) -> None:
    """Render the case's cut with Remotion. Draft narration is watermarked; --final refuses it."""
    settings = get_settings()
    try:
        rdir = rnd.remotion_dir(settings)
    except rnd.RenderError as e:
        die(str(e))
    with session() as s:
        c = get_case(s, case_ref)
        exp = build(s, c)
        show_checks(exp)
        if exp.blockers:
            die(f"not rendered: {len(exp.blockers)} blockers")
        if exp.edit.doc is None:
            die("no cut list yet: build one on the case's Cut page")
        if final and (exp.edit.drafts or exp.edit.unvoiced):
            die(
                f"not a final render: {exp.edit.drafts} draft and {exp.edit.unvoiced} unvoiced "
                "narration blocks. Approve and voice them first"
            )
        bundle = default_out(settings, c)
        try:
            write(
                exp,
                bundle,
                settings,
                operator=operator(),
                progress=lambda m: console.print(m, markup=False),
            )
        except ExportError as e:
            die(str(e))
        slug = c.slug
    staged = rnd.stage(bundle, rdir, slug)
    dst = out or rnd.default_output(settings, slug, final=final, now=now_local())
    rng = None
    if frames:
        a, _, b = frames.partition("-")
        rng = (int(a), int(b))
    try:
        res = rnd.run(
            rdir,
            staged,
            out=None if check else dst,
            final=final,
            check=check,
            stills=[int(x) for x in stills.split(",")] if stills else None,
            frames=rng,
            progress=lambda m: console.print(m, markup=False),
        )
    except rnd.RenderError as e:
        die(str(e))
    console.print(
        f"{res['seconds']:.1f} s, {res['frames']} frames" + (" (plan only)" if check else ""),
        markup=False,
    )
    if not check:
        made = res.get("stills") or [res.get("out")]
        record = {"case": slug, "final": final, "by": operator(), "result": res}
        if not stills:
            Path(str(dst) + ".json").write_text(json.dumps(record, indent=2) + "\n")
        for m in made:
            console.print(f"wrote {m}", markup=False, soft_wrap=True)
