"""Raw frames through ffmpeg pipes, on the mezzanine's clock and geometry.

Frame n of a stream decoded at `fps` is at asset time n / fps: the same shift as the
mezzanine (first audio sample = t 0), so tracks found here line up with what is burned in.
"""

from __future__ import annotations

import subprocess
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from casefile.media.ffmpeg import FFmpegError, _bin


@dataclass(frozen=True)
class Geometry:
    width: int
    height: int

    @classmethod
    def for_source(cls, width: int, height: int, max_height: int = 1080) -> Geometry:
        h = min(max_height, height)
        h -= h % 2
        w = round(width * h / height)
        w -= w % 2
        return cls(w, h)

    @property
    def frame_bytes(self) -> int:
        return self.width * self.height * 3


def video_filter(a0: float, fps: float, g: Geometry) -> str:
    return f"setpts=PTS-{a0:.6f}/TB,fps={fps}:start_time=0,scale={g.width}:{g.height}"


def read_frames(
    src: Path,
    *,
    a0: float,
    fps: float,
    g: Geometry,
    start: float = 0.0,
    end: float | None = None,
    yuv: bool = False,
) -> Iterator[tuple[float, np.ndarray]]:
    """Yield (t, frame) at `fps` from t=0 (or from `start`): BGR (H, W, 3), or with yuv=True
    planar yuv420p as one (H*3/2, W) array (what x264 encodes: no colour conversion)."""
    vf = video_filter(a0, fps, g)
    if start > 0 or end is not None:
        vf += f",trim=start={start:.3f}" + (f":end={end:.3f}" if end is not None else "")
    args = [_bin("ffmpeg"), "-nostdin", "-v", "error", "-i", str(src), "-map", "0:v:0"]
    args += ["-vf", vf, "-f", "rawvideo", "-pix_fmt", "yuv420p" if yuv else "bgr24", "-"]
    size = g.width * g.height * 3 // 2 if yuv else g.frame_bytes
    shape = (g.height * 3 // 2, g.width) if yuv else (g.height, g.width, 3)
    with tempfile.TemporaryFile() as err:
        p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=err)
        assert p.stdout is not None
        n = round(start * fps)
        try:
            while True:
                buf = p.stdout.read(size)
                if len(buf) < size:
                    break
                yield n / fps, np.frombuffer(buf, np.uint8).reshape(shape)
                n += 1
        finally:
            p.stdout.close()
            code = p.wait()
        if code not in (0, -13, 255) and code is not None:  # -13/255: we closed the pipe early
            err.seek(0)
            tail = err.read().decode(errors="replace").strip().splitlines()[-3:]
            raise FFmpegError("ffmpeg decode failed: " + " | ".join(tail))


def grab(src: Path, t: float, *, a0: float, g: Geometry) -> np.ndarray | None:
    """One BGR frame at asset time t (fast input seek), or None past the end."""
    args = [_bin("ffmpeg"), "-nostdin", "-v", "error", "-ss", f"{max(0.0, t + a0):.3f}"]
    args += [
        "-i",
        str(src),
        "-map",
        "0:v:0",
        "-frames:v",
        "1",
        "-vf",
        f"scale={g.width}:{g.height}",
    ]
    args += ["-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    p = subprocess.run(args, capture_output=True, check=False)
    if p.returncode != 0 or len(p.stdout) < g.frame_bytes:
        return None
    return np.frombuffer(p.stdout[: g.frame_bytes], np.uint8).reshape(g.height, g.width, 3)
