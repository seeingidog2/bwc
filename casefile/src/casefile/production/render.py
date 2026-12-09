"""Render an episode: stage the export bundle inside the Remotion project and run its
render script (../style-guide/scripts/render-episode.mjs).

Staging hard-links the bundle into <remotion>/public/bundles/<case>/ (Remotion serves media
from public/; that folder is gitignored there). Footage never leaves this machine.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from casefile.config import Settings


class RenderError(RuntimeError):
    pass


def remotion_dir(settings: Settings) -> Path:
    d = Path(settings.remotion_dir).expanduser().resolve()
    if not (d / "scripts" / "render-episode.mjs").exists():
        raise RenderError(f"no Remotion project with scripts/render-episode.mjs at {d}")
    if not (d / "node_modules").exists():
        raise RenderError(f"run `npm install` in {d} first")
    if shutil.which("node") is None:
        raise RenderError("node not found on PATH")
    return d


def stage(bundle: Path, rdir: Path, slug: str) -> Path:
    dst = rdir / "public" / "bundles" / slug
    dst.mkdir(parents=True, exist_ok=True)
    wanted: set[Path] = set()
    for src in bundle.rglob("*"):
        if src.is_dir():
            continue
        rel = src.relative_to(bundle)
        wanted.add(rel)
        to = dst / rel
        to.parent.mkdir(parents=True, exist_ok=True)
        if to.exists() and os.path.samefile(src, to):
            continue
        to.unlink(missing_ok=True)
        try:
            os.link(src, to)
        except OSError:
            shutil.copyfile(src, to)
    for f in sorted(dst.rglob("*"), reverse=True):
        rel = f.relative_to(dst)
        if f.is_file() and rel not in wanted:
            f.unlink()
        elif f.is_dir() and not any(f.iterdir()):
            f.rmdir()
    return dst


def default_output(settings: Settings, slug: str, *, final: bool, now: datetime) -> Path:
    tag = "final" if final else "draft"
    return Path(settings.data_dir) / "renders" / slug / f"{slug}-{now:%Y%m%d-%H%M%S}-{tag}.mp4"


def run(
    rdir: Path,
    staged: Path,
    *,
    out: Path | None = None,
    final: bool = False,
    check: bool = False,
    stills: list[int] | None = None,
    frames: tuple[int, int] | None = None,
    progress: Callable[[str], None] | None = None,
) -> dict:
    args = ["node", "scripts/render-episode.mjs", f"--bundle={staged}"]
    if final:
        args.append("--final")
    if check:
        args.append("--check")
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        args.append(f"--out={out.resolve()}")
    if stills:
        args.append("--stills=" + ",".join(str(f) for f in stills))
    if frames:
        args.append(f"--frames={frames[0]}-{frames[1]}")
    p = subprocess.Popen(args, cwd=rdir, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    err_lines: list[str] = []
    assert p.stderr is not None and p.stdout is not None
    for line in p.stderr:
        line = line.rstrip()
        err_lines.append(line)
        if progress and (line.startswith("rendering") or line.startswith("Bundling")):
            progress(line)
    stdout = p.stdout.read()
    code = p.wait()
    if code != 0:
        tail = [x for x in err_lines if x.strip()][-12:]
        raise RenderError("render failed:\n" + "\n".join(tail))
    last = [x for x in stdout.splitlines() if x.startswith("{")]
    if not last:
        raise RenderError("render script printed no result")
    return json.loads(last[-1])
