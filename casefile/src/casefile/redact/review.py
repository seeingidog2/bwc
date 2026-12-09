"""Redaction tracks in the database: detection runs, human decisions, manual boxes, sign-off.

Policy (agreed 2026-12-08): blur civilians' faces and plates; on-duty officers stay visible.
Every track is a suggestion until a human decides it:

  blur   — burn a blur into the mezzanine
  keep   — real, but stays visible (an officer; an agency vehicle; an unreadable plate)
  false  — not a face / not a plate

Then the reviewer watches the whole file with every track drawn and signs off that nothing is
missing. The sign-off stores a digest of the tracks; any later change (new track, decision,
edited box, re-run) makes it stale, and the export blocks until it is signed again.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from casefile.config import Settings
from casefile.enums import RedactionKind, RedactionSource, RedactionStatus
from casefile.models import Asset, RedactionTrack
from casefile.redact import burn
from casefile.redact.detect import Detector
from casefile.redact.frames import Geometry, grab, read_frames
from casefile.redact.track import Box, Det, TrackParams, link

MANUAL_HOLD = 0.5
AUTO_HOLD = 0.3


class RedactError(ValueError):
    pass


def tracks(s: Session, a: Asset) -> list[RedactionTrack]:
    return list(
        s.scalars(
            select(RedactionTrack)
            .where(RedactionTrack.asset_id == a.id)
            .order_by(RedactionTrack.t_start, RedactionTrack.id)
        )
    )


def has_video(a: Asset) -> bool:
    return bool(((a.meta or {}).get("probe") or {}).get("has_video"))


def run_info(a: Asset) -> dict[str, Any] | None:
    return (a.meta or {}).get("redaction_run")


def digest(a: Asset, trs: Sequence[RedactionTrack]) -> str:
    blob = json.dumps(
        {
            "run": (run_info(a) or {}).get("at"),
            "tracks": [[t.id, t.kind, t.status, t.hold_s, t.boxes] for t in trs],
        },
        sort_keys=True,
    )
    return hashlib.sha256(blob.encode()).hexdigest()


@dataclass
class State:
    ran: bool
    pending: int
    blur: int
    keep: int
    false: int
    signed: bool  # signed off and still current
    stale: bool  # signed off, but tracks changed since


def state(s: Session, a: Asset) -> State:
    trs = tracks(s, a)
    by = {k: sum(1 for t in trs if t.status == k) for k in RedactionStatus}
    so = a.redaction_signoff or {}
    current = bool(so) and so.get("digest") == digest(a, trs)
    return State(
        ran=run_info(a) is not None,
        pending=by[RedactionStatus.PENDING],
        blur=by[RedactionStatus.BLUR],
        keep=by[RedactionStatus.KEEP],
        false=by[RedactionStatus.FALSE],
        signed=current,
        stale=bool(so) and not current,
    )


def blockers(s: Session, a: Asset) -> list[str]:
    """Why this video file cannot be exported yet (empty = ready)."""
    if not has_video(a):
        return []
    st = state(s, a)
    out = []
    if not st.ran:
        out.append(f"A-{a.id}: face/plate detection has not run (casefile redact detect {a.id})")
    if st.pending:
        out.append(f"A-{a.id}: {st.pending} redaction tracks to review")
    if not st.signed:
        out.append(
            f"A-{a.id}: redaction "
            + (
                "changed since the sign-off; watch it again and sign off"
                if st.stale
                else "not signed off"
            )
            + " (watch the file with every box shown)"
        )
    return out


def blur_tracks(s: Session, a: Asset) -> list[burn.BlurTrack]:
    return [
        burn.BlurTrack(t.kind, tuple(tuple(k) for k in t.boxes), t.hold_s)
        for t in tracks(s, a)
        if t.status == RedactionStatus.BLUR
    ]


# --- detection --------------------------------------------------------------------------------


@dataclass(frozen=True)
class RunParams:
    face_fps: float = 10.0
    plate_fps: float = 3.0
    face: TrackParams = field(
        default_factory=lambda: TrackParams(
            max_gap=1.0,
            min_hits=3,
            strong=0.85,
            merge_gap=3.0,
            move_floor=0.03,
            merge_floor=0.06,
        )
    )
    plate: TrackParams = field(
        default_factory=lambda: TrackParams(
            max_gap=2.0,
            min_hits=2,
            strong=0.75,
            merge_gap=8.0,
            move_floor=0.08,
            merge_floor=0.2,
        )
    )


def _thumb(frame: np.ndarray, d: Det) -> np.ndarray:
    H, W = frame.shape[:2]
    cx, cy = (d.x + d.w / 2) * W, (d.y + d.h / 2) * H
    side = max(d.w * W, d.h * H) * 1.6 + 8
    x0, y0 = int(max(0, cx - side / 2)), int(max(0, cy - side / 2))
    x1, y1 = int(min(W, cx + side / 2)), int(min(H, cy + side / 2))
    crop = frame[y0:y1, x0:x1]
    scale = 160 / max(1, max(crop.shape[:2]))
    return cv2.resize(crop, None, fx=scale, fy=scale) if scale < 1 else crop.copy()


def thumb_dir(settings: Settings, a: Asset) -> Path:
    return Path(settings.data_dir) / "media" / "redact" / str(a.id)


def raw_path(settings: Settings, a: Asset) -> Path:
    return thumb_dir(settings, a) / "detections.json.gz"


def _geometry(a: Asset) -> tuple[Geometry, float]:
    probe = (a.meta or {}).get("probe") or {}
    if not probe.get("has_video") or not probe.get("width") or not probe.get("height"):
        raise RedactError(f"A-{a.id} has no picture to scan")
    g = Geometry.for_source(int(probe["width"]), int(probe["height"]))
    a0 = float(probe.get("audio_start_s") or 0.0) if probe.get("has_audio") else 0.0
    return g, a0


def _check_replace(s: Session, a: Asset, replace: bool) -> list[RedactionTrack]:
    old = [t for t in tracks(s, a) if t.source == RedactionSource.AUTO]
    decided = [t for t in old if t.status != RedactionStatus.PENDING]
    if decided and not replace:
        raise RedactError(
            f"A-{a.id}: {len(decided)} detected tracks already have decisions; "
            "re-running would discard them (use --replace)"
        )
    return old


def detect(
    s: Session,
    a: Asset,
    src: Path,
    detectors: Sequence[Detector],
    settings: Settings,
    *,
    by: str,
    params: RunParams = RunParams(),
    replace: bool = False,
    progress: Callable[[str], None] | None = None,
) -> list[RedactionTrack]:
    """Scan the file, keep the raw detections (so tracking can be re-tuned without a
    re-scan) and store tracks as pending suggestions.

    A re-run replaces earlier auto tracks; if any of them was already decided it refuses
    unless replace=True (manual tracks are always kept)."""
    g, a0 = _geometry(a)
    _check_replace(s, a, replace)
    t_start = time.monotonic()
    raw: dict[str, Any] = {"version": 1, "geometry": [g.width, g.height], "scans": []}
    frames_seen = 0
    for det in detectors:
        fps = params.face_fps if det.kind == RedactionKind.FACE else params.plate_fps
        rows: list[list[Any]] = []
        for i, (t, fr) in enumerate(read_frames(src, a0=a0, fps=fps, g=g)):
            ds = det(fr)
            frames_seen += 1
            if ds:
                rows.append([round(t, 3), [[d.x, d.y, d.w, d.h, d.score] for d in ds]])
            if progress and i % int(fps * 30) == 0:
                progress(f"{det.kind}s: {t:.0f} s scanned")
        raw["scans"].append({"kind": det.kind, "detector": det.name, "fps": fps, "frames": rows})
    tdir = thumb_dir(settings, a)
    tdir.mkdir(parents=True, exist_ok=True)
    with gzip.open(raw_path(settings, a), "wt") as f:
        json.dump(raw, f, default=float)
    run = {
        "at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "by": by,
        "detectors": [d.name for d in detectors],
        "face_fps": params.face_fps,
        "plate_fps": params.plate_fps,
        "frames": frames_seen,
        "seconds": round(time.monotonic() - t_start, 1),
    }
    return retrack(s, a, src, settings, by=by, params=params, replace=replace, run=run)


def retrack(
    s: Session,
    a: Asset,
    src: Path,
    settings: Settings,
    *,
    by: str,
    params: RunParams = RunParams(),
    replace: bool = False,
    run: dict[str, Any] | None = None,
) -> list[RedactionTrack]:
    """Rebuild auto tracks from the saved detections of the last scan (seconds, not minutes)."""
    g, a0 = _geometry(a)
    old = _check_replace(s, a, replace)
    rp = raw_path(settings, a)
    if not rp.exists():
        raise RedactError(f"A-{a.id}: no saved detections; run `casefile redact detect {a.id}`")
    with gzip.open(rp, "rt") as f:
        raw = json.load(f)
    found: list[tuple[str, str, float, Any]] = []
    for scan in raw["scans"]:
        tp = params.face if scan["kind"] == RedactionKind.FACE else params.plate
        frames = ((t, [Det(*b) for b in ds], None) for t, ds in scan["frames"])
        for tr in link(frames, tp):
            found.append((scan["kind"], scan["detector"], scan["fps"], tr))
    for t in old:
        s.delete(t)
    s.flush()
    tdir = thumb_dir(settings, a)
    tdir.mkdir(parents=True, exist_ok=True)
    for f in tdir.glob("auto-*.jpg"):
        f.unlink()
    rows: list[RedactionTrack] = []
    for kind, name, fps, tr in found:
        keys = tr.keyframes()
        row = RedactionTrack(
            asset_id=a.id,
            kind=kind,
            source=RedactionSource.AUTO,
            detector=name,
            t_start=keys[0][0],
            t_end=keys[-1][0],
            boxes=keys,
            hold_s=round(AUTO_HOLD + 1.0 / fps, 3),
            score_max=round(tr.score_max, 3),
            hits=tr.hits,
            status=RedactionStatus.PENDING,
            created_by=by,
        )
        s.add(row)
        s.flush()
        t_best, d_best = tr.keys[tr.best]
        frame = grab(src, t_best, a0=a0, g=g)
        if frame is not None:
            p = tdir / f"auto-{row.id}.jpg"
            cv2.imwrite(str(p), _thumb(frame, d_best))
            row.thumb = str(p)
        rows.append(row)
    prev = run_info(a) or {}
    a.meta = {
        **(a.meta or {}),
        "redaction_run": {
            **(run or prev),
            "tracks": len(rows),
            "tracked_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        },
    }
    return rows


# --- human decisions ---------------------------------------------------------------------------


def decide(
    t: RedactionTrack, status: str, *, by: str, now: datetime, note: str | None = None
) -> None:
    status = RedactionStatus(status)
    if status == RedactionStatus.PENDING:
        t.status, t.decided_by, t.decided_at = status, None, None
    else:
        t.status, t.decided_by, t.decided_at = status, by, now
    t.note = (note or "").strip() or None


def _norm_box(box: Box) -> list[float]:
    x, y, w, h = box
    x0, y0 = min(max(x, 0.0), 1.0), min(max(y, 0.0), 1.0)
    x1, y1 = min(max(x + w, 0.0), 1.0), min(max(y + h, 0.0), 1.0)
    if x1 - x0 < 0.005 or y1 - y0 < 0.005:
        raise RedactError("box too small: drag a larger box")
    return [round(x0, 5), round(y0, 5), round(x1 - x0, 5), round(y1 - y0, 5)]


def add_manual(
    s: Session,
    a: Asset,
    kind: str,
    t: float,
    box: Box,
    *,
    by: str,
    now: datetime,
    track: RedactionTrack | None = None,
) -> RedactionTrack:
    """A box drawn by hand at time t: a new track, or a keyframe added to an existing one.
    Drawn boxes are a human decision already: they start as blur."""
    if not has_video(a):
        raise RedactError(f"A-{a.id} has no picture")
    dur = a.duration_s or 0.0
    if t < 0 or (dur and t > dur + 0.5):
        raise RedactError("time is outside the file")
    key = [round(t, 3), *_norm_box(box)]
    if track is None:
        track = RedactionTrack(
            asset_id=a.id,
            kind=RedactionKind(kind),
            source=RedactionSource.MANUAL,
            t_start=key[0],
            t_end=key[0],
            boxes=[key],
            hold_s=MANUAL_HOLD,
            hits=1,
            status=RedactionStatus.BLUR,
            decided_by=by,
            decided_at=now,
            created_by=by,
        )
        s.add(track)
    else:
        if track.asset_id != a.id:
            raise RedactError("that track belongs to another file")
        keys = [k for k in track.boxes if abs(k[0] - key[0]) > 1e-3] + [key]
        keys.sort(key=lambda k: k[0])
        track.boxes = keys
        track.t_start, track.t_end = keys[0][0], keys[-1][0]
        track.hits = len(keys)
    s.flush()
    return track


def trim(t: RedactionTrack, start: float, end: float) -> None:
    """Keep only keyframes within [start, end] (split a track that drifted onto someone
    else, by trimming it and drawing the rest by hand)."""
    if end <= start:
        raise RedactError("end must be after start")
    keys = [k for k in t.boxes if start - 1e-6 <= k[0] <= end + 1e-6]
    if not keys:
        raise RedactError("no boxes left in that range")
    t.boxes = keys
    t.t_start, t.t_end = keys[0][0], keys[-1][0]
    t.hits = len(keys)


def sign_off(s: Session, a: Asset, *, by: str, now: datetime, note: str | None = None) -> None:
    st = state(s, a)
    if not st.ran:
        raise RedactError("run detection first: a sign-off means the boxes were checked")
    if st.pending:
        raise RedactError(f"{st.pending} tracks are still undecided")
    a.redaction_signoff = {
        "by": by,
        "at": now.isoformat(timespec="seconds"),
        "note": (note or "").strip() or None,
        "digest": digest(a, tracks(s, a)),
    }
