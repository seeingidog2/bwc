"""Burn blur into frames, and encode a redacted mezzanine (decode → blur → encode pipes).

The blur is destructive on purpose: each region is first shrunk to a handful of pixels,
then scaled back and Gaussian-blurred. A plain Gaussian blur can sometimes be partly
inverted; a 1/16 downsample cannot. Faces get a soft-edged ellipse, everything else a
rectangle. Boxes are padded so tracker jitter never exposes an edge.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from casefile.media.ffmpeg import FFmpegError, _bin
from casefile.redact.frames import Geometry, read_frames
from casefile.redact.track import box_at, pad

RECIPE = "redact-v2"  # v2: per yuv420p plane, smoothing at the reduced size
PAD = {"face": 0.3, "plate": 0.2}
PAD_DEFAULT = 0.1
MIN_PX = 28
SHRINK = 16  # region is reduced to ~1/16 of its size before blurring


@dataclass(frozen=True)
class BlurTrack:
    kind: str
    boxes: tuple[tuple[float, ...], ...]
    hold: float

    @property
    def t0(self) -> float:
        return self.boxes[0][0] - self.hold

    @property
    def t1(self) -> float:
        return self.boxes[-1][0] + self.hold


def digest(tracks: Sequence[BlurTrack]) -> str:
    blob = json.dumps(
        [
            RECIPE,
            PAD,
            PAD_DEFAULT,
            MIN_PX,
            SHRINK,
            sorted([t.kind, t.hold, t.boxes] for t in tracks),
        ],
        sort_keys=True,
        default=list,
    )
    return hashlib.sha256(blob.encode()).hexdigest()


def blur_region(frame: np.ndarray, x0: int, y0: int, x1: int, y1: int, ellipse: bool) -> None:
    w, h = x1 - x0, y1 - y0
    if w < 2 or h < 2:
        return
    roi = frame[y0:y1, x0:x1]
    small = cv2.resize(
        roi, (max(2, w // SHRINK), max(2, h // SHRINK)), interpolation=cv2.INTER_AREA
    )
    # Smooth at the small size (cheap at any region size), then a capped full-size pass to
    # hide the upscale's blockiness. A full-size sigma of size/8 cost ~2 s per frame on a
    # near-full-frame box.
    small = cv2.GaussianBlur(small, (0, 0), sigmaX=1.0)
    big = cv2.resize(small, (w, h), interpolation=cv2.INTER_LINEAR)
    big = cv2.GaussianBlur(big, (0, 0), sigmaX=min(12.0, max(2.0, min(w, h) / 8)))
    if not ellipse:
        roi[:] = big
        return
    m = np.zeros((h, w), np.float32)
    cv2.ellipse(m, (w // 2, h // 2), (max(1, w // 2 - 1), max(1, h // 2 - 1)), 0, 0, 360, 1.0, -1)
    m = cv2.GaussianBlur(m, (0, 0), sigmaX=min(8.0, max(1.0, min(w, h) / 24)))
    # keep the core fully covered: feather only the outer ring
    m = np.clip(m * 1.6, 0, 1)
    if roi.ndim == 3:
        m = m[..., None]
    roi[:] = (big * m + roi * (1 - m)).astype(np.uint8)


def _regions(
    t: float, tracks: Sequence[BlurTrack], W: int, H: int
) -> list[tuple[float, float, float, float, bool]]:
    """Padded regions (frame fractions x0, y0, x1, y1, is_face) active at t."""
    out = []
    for tr in tracks:
        if not tr.t0 <= t <= tr.t1:
            continue
        b = box_at(tr.boxes, t, tr.hold)
        if b is None:
            continue
        x, y, w, h = pad(b, PAD.get(tr.kind, PAD_DEFAULT), MIN_PX, (W, H))
        out.append((x, y, x + w, y + h, tr.kind == "face"))
    return out


def apply_yuv(frame: np.ndarray, t: float, tracks: Sequence[BlurTrack], W: int, H: int) -> int:
    """Blur active tracks into a planar yuv420p frame (H*3/2, W), each plane separately."""
    regs = _regions(t, tracks, W, H)
    if not regs:
        return 0
    y_plane = frame[:H]
    uv = frame[H:].reshape(2, H // 2, W // 2)
    for x0, y0, x1, y1, face in regs:
        for plane, pw, ph in ((y_plane, W, H), (uv[0], W // 2, H // 2), (uv[1], W // 2, H // 2)):
            px0, py0 = max(0, int(np.floor(x0 * pw))), max(0, int(np.floor(y0 * ph)))
            px1, py1 = min(pw, int(np.ceil(x1 * pw))), min(ph, int(np.ceil(y1 * ph)))
            blur_region(plane, px0, py0, px1, py1, face)
    return len(regs)


def apply(frame: np.ndarray, t: float, tracks: Sequence[BlurTrack]) -> int:
    """Blur every track active at t into frame (in place). Returns regions drawn."""
    H, W = frame.shape[:2]
    n = 0
    for tr in tracks:
        if not tr.t0 <= t <= tr.t1:
            continue
        b = box_at(tr.boxes, t, tr.hold)
        if b is None:
            continue
        x, y, w, h = pad(b, PAD.get(tr.kind, PAD_DEFAULT), MIN_PX, (W, H))
        x0, y0 = int(np.floor(x * W)), int(np.floor(y * H))
        x1, y1 = int(np.ceil((x + w) * W)), int(np.ceil((y + h) * H))
        blur_region(frame, max(0, x0), max(0, y0), min(W, x1), min(H, y1), tr.kind == "face")
        n += 1
    return n


def encode(
    src: Path,
    dst: Path,
    *,
    a0: float,
    fps: int,
    g: Geometry,
    tracks: Sequence[BlurTrack],
    video_args: list[str],
    audio_args: list[str],
    progress: Callable[[float], None] | None = None,
) -> None:
    """Decode src at fps (mezzanine clock), blur, encode with video_args; audio_args map and
    filter input 1 (the original file) exactly as the plain mezzanine does."""
    enc = [_bin("ffmpeg"), "-nostdin", "-y", "-v", "error"]
    enc += ["-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", f"{g.width}x{g.height}", "-r", str(fps)]
    enc += ["-i", "-", "-i", str(src), "-map", "0:v:0", *video_args, *audio_args]
    enc += ["-movflags", "+faststart", str(dst)]
    ordered = sorted(tracks, key=lambda t: t.t0)
    with tempfile.TemporaryFile() as err:
        p = subprocess.Popen(enc, stdin=subprocess.PIPE, stderr=err)
        assert p.stdin is not None
        try:
            frames = read_frames(src, a0=a0, fps=fps, g=g, yuv=True)
            for i, (t, frame) in enumerate(frames):
                if any(tr.t0 <= t <= tr.t1 for tr in ordered):
                    buf = frame.copy()
                    apply_yuv(buf, t, ordered, g.width, g.height)
                    p.stdin.write(buf.data)
                else:
                    p.stdin.write(frame.data)  # nothing to blur: no copy
                if progress and i % (fps * 10) == 0:
                    progress(t)
        finally:
            p.stdin.close()
            code = p.wait()
        if code != 0:
            err.seek(0)
            tail = err.read().decode(errors="replace").strip().splitlines()[-3:]
            raise FFmpegError("ffmpeg encode failed: " + " | ".join(tail))
