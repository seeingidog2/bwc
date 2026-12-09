"""Thin ffprobe/ffmpeg wrappers. ffmpeg must be on PATH (brew install ffmpeg)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np


class FFmpegError(RuntimeError):
    pass


def _bin(name: str) -> str:
    path = shutil.which(name)
    if path is None:
        raise FFmpegError(f"{name} not found on PATH (brew install ffmpeg)")
    return path


def _run(args: list[str]) -> subprocess.CompletedProcess[bytes]:
    p = subprocess.run(args, capture_output=True, check=False)
    if p.returncode != 0:
        tail = p.stderr.decode(errors="replace").strip().splitlines()[-5:]
        raise FFmpegError(f"{Path(args[0]).name} failed: " + " | ".join(tail))
    return p


def run_ffmpeg(args: list[str]) -> None:
    """Run ffmpeg with these arguments (no shell); raises FFmpegError with stderr's tail."""
    _run([_bin("ffmpeg"), *args])


@dataclass
class Probe:
    ok: bool  # ffprobe recognised the file as media
    duration_s: float | None = None
    has_video: bool = False
    has_audio: bool = False
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    creation_time: datetime | None = None
    device_hint: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    def summary(self) -> dict[str, Any]:
        return {
            "has_video": self.has_video,
            "has_audio": self.has_audio,
            "width": self.width,
            "height": self.height,
            "fps": self.fps,
            "format": self.raw.get("format", {}).get("format_name"),
            "codecs": [s.get("codec_name") for s in self.raw.get("streams", [])],
            "tags": self.raw.get("format", {}).get("tags", {}),
            "audio_start_s": self.audio_start_s,
        }

    @property
    def audio_start_s(self) -> float:
        """start_time of the first audio stream: transcripts and sync count from here."""
        for st in self.raw.get("streams", []):
            if st.get("codec_type") == "audio":
                try:
                    return float(st.get("start_time") or 0.0)
                except ValueError:
                    return 0.0
        return 0.0


MUXER_TAGS = ("Lavf", "Lavc", "HandBrake")  # software that wrote the file, not a camera
DEVICE_TAGS = ("com.apple.quicktime.model", "model", "device", "encoder", "comment", "title")


def _fps(rate: str | None) -> float | None:
    if not rate or rate == "0/0":
        return None
    num, _, den = rate.partition("/")
    try:
        return round(float(num) / float(den or 1), 3)
    except (ValueError, ZeroDivisionError):
        return None


def probe(path: Path) -> Probe:
    p = subprocess.run(
        [
            _bin("ffprobe"),
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(path),
        ],
        capture_output=True,
        check=False,
    )
    if p.returncode != 0:
        return Probe(ok=False)
    raw = json.loads(p.stdout or b"{}")
    streams = raw.get("streams", [])
    fmt = raw.get("format", {})
    # Still images / PDFs can be "media" to ffprobe; require a real duration or an audio stream.
    video = [
        s
        for s in streams
        if s.get("codec_type") == "video" and s.get("disposition", {}).get("attached_pic") != 1
    ]
    audio = [s for s in streams if s.get("codec_type") == "audio"]
    dur = fmt.get("duration")
    duration = float(dur) if dur not in (None, "N/A") else None
    if not audio and (duration is None or duration < 0.5):
        return Probe(ok=False, raw=raw)
    tags = {k.lower(): v for k, v in (fmt.get("tags") or {}).items()}
    created = None
    if ct := tags.get("creation_time"):
        try:
            created = datetime.fromisoformat(ct.replace("Z", "+00:00"))
        except ValueError:
            created = None
    hint = next(
        (
            str(tags[k])
            for k in DEVICE_TAGS
            if tags.get(k) and not str(tags[k]).startswith(MUXER_TAGS)
        ),
        None,
    )
    v0 = video[0] if video else {}
    return Probe(
        ok=True,
        duration_s=duration,
        has_video=bool(video),
        has_audio=bool(audio),
        width=v0.get("width"),
        height=v0.get("height"),
        fps=_fps(v0.get("avg_frame_rate")),
        creation_time=created,
        device_hint=hint,
        raw=raw,
    )


# Axon exports are commonly named like "Axon_Body_3_Video_2024-05-01_1530_X6012345A.mp4".
# Used only as a hint shown to the human; never overrides explicit --device / --recorded-at.
_SERIAL_RE = re.compile(r"(?<![A-Z0-9])(X\d{7,}[A-Z0-9]*|[A-Z]\d{2}[A-Z]\d{5,})(?![A-Z0-9])")


def filename_hints(name: str) -> dict[str, str]:
    hints: dict[str, str] = {}
    if m := _SERIAL_RE.search(name.upper()):
        hints["device_serial"] = m.group(1)
    if m := re.search(r"(20\d\d-\d\d-\d\d)[_ T]?(\d\d)(\d\d)(\d\d)?", name):
        hints["datetime"] = f"{m.group(1)}T{m.group(2)}:{m.group(3)}:{m.group(4) or '00'}"
    if "axon" in name.lower():
        hints["vendor"] = "axon"
    return hints


def extract_audio(src: Path, dst: Path, sr: int = 16000) -> Path:
    """Mono PCM WAV for ASR / sync (first audio stream)."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(".part.wav")
    _run(
        [
            _bin("ffmpeg"),
            "-nostdin",
            "-y",
            "-v",
            "error",
            "-i",
            str(src),
            "-map",
            "0:a:0",
            "-ac",
            "1",
            "-ar",
            str(sr),
            "-c:a",
            "pcm_s16le",
            str(tmp),
        ]
    )
    tmp.replace(dst)
    return dst


def make_proxy(src: Path, dst: Path, height: int = 720, has_video: bool = True) -> Path:
    """Browser-playable H.264/AAC proxy (faststart) for review; audio-only → AAC in MP4."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(".part.mp4")
    args = [_bin("ffmpeg"), "-nostdin", "-y", "-v", "error", "-i", str(src)]
    if has_video:
        args += [
            "-map",
            "0:v:0",
            "-map",
            "0:a?",
            "-vf",
            f"scale=-2:'min({height},ih)'",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "26",
            "-pix_fmt",
            "yuv420p",
        ]
    else:
        args += ["-map", "0:a:0", "-vn"]
    args += ["-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", str(tmp)]
    _run(args)
    tmp.replace(dst)
    return dst


def load_audio(path: Path, sr: int) -> np.ndarray:
    """Decode to mono float32 at `sr` via ffmpeg (any input format)."""
    p = _run(
        [
            _bin("ffmpeg"),
            "-nostdin",
            "-v",
            "error",
            "-i",
            str(path),
            "-map",
            "0:a:0",
            "-ac",
            "1",
            "-ar",
            str(sr),
            "-f",
            "f32le",
            "-",
        ]
    )
    return np.frombuffer(p.stdout, dtype=np.float32)
