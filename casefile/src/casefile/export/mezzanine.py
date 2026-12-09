"""Mezzanine media for the Remotion render: constant frame rate, starts at the asset's t=0
(the first audio sample, the same origin as transcripts, flags and sync), with every confirmed
mute already applied as silence.

Mute shape: full silence for the whole window, with a 20 ms fade *outside* it, so the muted
span is never audible and there is no click at the edges. The gain is evaluated every 64
samples (1.3 ms at 48 kHz) so the fade is smooth.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from casefile.export.captions import MuteWindow
from casefile.media import ffmpeg
from casefile.redact import burn
from casefile.redact.frames import Geometry

RECIPE = "mezz-v1"
FADE_S = 0.02
FPS = 30
MAX_HEIGHT = 1080
AUDIO_SR = 48000


@dataclass(frozen=True)
class MezzSpec:
    has_video: bool
    has_audio: bool
    audio_start_s: float = 0.0  # stream start_time of the first audio track
    fps: int = FPS
    max_height: int = MAX_HEIGHT
    width: int | None = None  # source frame size (from the probe); needed to burn in blur
    height: int | None = None

    @property
    def ext(self) -> str:
        return ".mp4" if self.has_video else ".m4a"


def gain_expr(windows: Sequence[MuteWindow], fade: float = FADE_S) -> str:
    """ffmpeg `volume` expression: 0 inside every window, ramping to 1 over `fade` outside."""
    terms = [
        f"max(clip(({w.t0:.4f}-t)/{fade},0,1),clip((t-{w.t1:.4f})/{fade},0,1))" for w in windows
    ]
    return "*".join(terms) if terms else "1"


def cache_key(
    sha256: str,
    spec: MezzSpec,
    windows: Sequence[MuteWindow],
    blur: Sequence[burn.BlurTrack] = (),
) -> str:
    d: dict = {
        "recipe": RECIPE,
        "src": sha256,
        "spec": [spec.has_video, spec.has_audio, spec.audio_start_s, spec.fps, spec.max_height],
        "fade": FADE_S,
        "mutes": [[round(w.t0, 4), round(w.t1, 4)] for w in windows],
    }
    if blur and spec.has_video:  # files with nothing to blur keep their M6 keys (and caches)
        d["redact"] = burn.digest(blur)
    return hashlib.sha256(json.dumps(d, sort_keys=True).encode()).hexdigest()


def geometry(spec: MezzSpec) -> Geometry:
    if not spec.width or not spec.height:
        raise ValueError("source frame size unknown (re-run `casefile asset prep`)")
    return Geometry.for_source(spec.width, spec.height, spec.max_height)


VIDEO_CODEC = [
    "-fps_mode",
    "cfr",
    "-c:v",
    "libx264",
    "-preset",
    "medium",
    "-crf",
    "18",
    "-pix_fmt",
    "yuv420p",
]


def _audio_args(spec: MezzSpec, windows: Sequence[MuteWindow], inp: int) -> list[str]:
    af = f"asetpts=PTS-STARTPTS,aresample={AUDIO_SR}"
    if windows:
        af += f",asetnsamples=n=64:p=0,volume='{gain_expr(windows)}':eval=frame"
    return ["-map", f"{inp}:a:0", "-af", af, "-c:a", "aac", "-b:a", "192k"]


def build_args(src: Path, dst: Path, spec: MezzSpec, windows: Sequence[MuteWindow]) -> list[str]:
    a0 = spec.audio_start_s if spec.has_audio else 0.0
    args = ["-nostdin", "-y", "-v", "error", "-i", str(src)]
    if spec.has_video:
        args += [
            "-map",
            "0:v:0",
            "-vf",
            # Shift so the first audio sample is t=0, then constant frame rate from 0
            # (the first frame is held if video starts late, early frames are dropped).
            f"setpts=PTS-{a0:.6f}/TB,fps={spec.fps}:start_time=0,"
            f"scale=-2:'min({spec.max_height},ih)'",
            "-fps_mode",
            "cfr",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "18",
            "-g",
            str(spec.fps),  # a keyframe every second: cheap seeking for OffthreadVideo
            "-pix_fmt",
            "yuv420p",
        ]
    if spec.has_audio:
        af = f"asetpts=PTS-STARTPTS,aresample={AUDIO_SR}"
        if windows:
            af += f",asetnsamples=n=64:p=0,volume='{gain_expr(windows)}':eval=frame"
        args += ["-map", "0:a:0", "-af", af, "-c:a", "aac", "-b:a", "192k"]
    if not spec.has_video:
        args += ["-vn"]
    args += ["-movflags", "+faststart", str(dst)]
    return args


def make(
    src: Path,
    dst: Path,
    spec: MezzSpec,
    windows: Sequence[MuteWindow],
    blur: Sequence[burn.BlurTrack] = (),
    progress: Callable[[float], None] | None = None,
) -> Path:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.stem + ".part" + dst.suffix)
    if blur and spec.has_video:
        burn.encode(
            src,
            tmp,
            a0=spec.audio_start_s if spec.has_audio else 0.0,
            fps=spec.fps,
            g=geometry(spec),
            tracks=blur,
            video_args=[*VIDEO_CODEC, "-g", str(spec.fps)],
            audio_args=_audio_args(spec, windows, 1) if spec.has_audio else [],
            progress=progress,
        )
    else:
        ffmpeg.run_ffmpeg(build_args(src, tmp, spec, windows))
    tmp.replace(dst)
    return dst
