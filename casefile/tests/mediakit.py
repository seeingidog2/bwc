"""Generated media files + fake ASR for DB/CLI tests (needs ffmpeg on PATH)."""

from __future__ import annotations

import shutil
import subprocess
import wave
from pathlib import Path

import numpy as np
import pytest

from casefile.media.transcribe import Seg, Transcript, Turn, Word

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


def write_wav(path: Path, x: np.ndarray, sr: int) -> Path:
    pcm = np.clip(x / (np.abs(x).max() or 1) * 0.8, -1, 1)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((pcm * 32767).astype("<i2").tobytes())
    return path


def make_video(path: Path, audio: np.ndarray, sr: int, *, creation_time: str | None = None) -> Path:
    """A tiny test-pattern video carrying `audio`."""
    wav = write_wav(path.with_suffix(".src.wav"), audio, sr)
    dur = len(audio) / sr
    args = [
        "ffmpeg",
        "-nostdin",
        "-y",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"testsrc=size=160x120:rate=10:duration={dur}",
        "-i",
        str(wav),
        "-shortest",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-c:a",
        "aac",
        "-b:a",
        "64k",
    ]
    if creation_time:
        args += ["-metadata", f"creation_time={creation_time}"]
    subprocess.run([*args, str(path)], check=True)
    wav.unlink()
    return path


def words(text: str, start: float, step: float = 0.4) -> list[Word]:
    return [
        Word(w, start + i * step, start + (i + 1) * step, 0.9) for i, w in enumerate(text.split())
    ]


class FakeTranscriber:
    name = "fake-whisper"

    def __init__(self, lines: list[tuple[float, str]] | None = None):
        self.lines = lines or [
            (0.5, "show me your hands get the fuck out"),
            (4.0, "my name is Marcus Delgado I live at 412 Palmetto Street"),
        ]
        self.calls: list[dict] = []

    def transcribe(self, wav: Path, *, language: str | None, prompt: str | None) -> Transcript:
        self.calls.append({"wav": wav, "language": language, "prompt": prompt})
        segs = []
        for start, text in self.lines:
            ws = words(text, start)
            segs.append(Seg(start, ws[-1].end, text, ws))
        return Transcript(segs, "en", 0.98, self.name)


class FakeDiarizer:
    name = "fake-pyannote"

    def __init__(self, turns: list[Turn]):
        self.turns = turns

    def diarize(self, wav: Path) -> list[Turn]:
        return self.turns
