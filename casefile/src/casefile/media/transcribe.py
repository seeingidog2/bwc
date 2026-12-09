"""ASR + diarization behind small protocols, so the pipeline is testable without models.

- WhisperTranscriber: faster-whisper (CTranslate2), local, CPU int8 on macOS. Word timestamps
  are required: flags are placed per word.
- PyannoteDiarizer: pyannote.audio (optional extra `diarize`, needs a free Hugging Face token
  and accepting the gated model's terms). Local inference; nothing is uploaded.
- split_by_speaker: assigns each word a speaker by time overlap and splits Whisper segments at
  speaker changes (Whisper segments often span two people talking).
"""

from __future__ import annotations

import os
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol


@dataclass
class Word:
    w: str
    start: float
    end: float
    p: float | None = None
    speaker: str | None = None

    def as_json(self) -> dict[str, Any]:
        d: dict[str, Any] = {"w": self.w, "start": round(self.start, 3), "end": round(self.end, 3)}
        if self.p is not None:
            d["p"] = round(self.p, 3)
        return d


@dataclass
class Seg:
    start: float
    end: float
    text: str
    words: list[Word] = field(default_factory=list)
    speaker: str | None = None


@dataclass
class Transcript:
    segments: list[Seg]
    language: str | None
    language_p: float | None
    model: str


@dataclass(frozen=True)
class Turn:
    start: float
    end: float
    speaker: str


class Transcriber(Protocol):
    name: str

    def transcribe(self, wav: Path, *, language: str | None, prompt: str | None) -> Transcript: ...


class Diarizer(Protocol):
    name: str

    def diarize(self, wav: Path) -> list[Turn]: ...


class ASRUnavailable(RuntimeError):
    pass


# --- faster-whisper --------------------------------------------------------------------------


class WhisperTranscriber:
    def __init__(self, model: str, *, device: str = "auto", compute_type: str = "int8"):
        self.model_name = model
        self.name = f"faster-whisper:{model}"
        self.device = device
        self.compute_type = compute_type
        self._model: Any = None

    def _load(self) -> Any:
        if self._model is None:
            try:
                from faster_whisper import WhisperModel
            except ImportError as e:  # pragma: no cover
                raise ASRUnavailable("faster-whisper is not installed") from e
            # First use downloads the model from the Hugging Face hub (free, no token needed).
            self._model = WhisperModel(
                self.model_name, device=self.device, compute_type=self.compute_type
            )
        return self._model

    def transcribe(self, wav: Path, *, language: str | None, prompt: str | None) -> Transcript:
        from casefile.media.ffmpeg import load_audio

        # Decode with our ffmpeg rather than faster-whisper's PyAV path (one decoder to trust,
        # and PyAV API changes have broken faster-whisper's decode_audio before).
        audio = load_audio(wav, 16000)
        model = self._load()
        # Temperature fallback re-decodes by *sampling* when a window looks bad; unseeded, the
        # same file gave different text on two runs (seen live). Seed it: reruns reproduce.
        import ctranslate2

        ctranslate2.set_random_seed(0)
        segments, info = model.transcribe(
            audio,
            language=language,
            word_timestamps=True,
            vad_filter=True,  # skips silence: fewer "thanks for watching" hallucinations
            condition_on_previous_text=False,  # stops one bad segment from looping
            initial_prompt=prompt,
            beam_size=5,
        )
        out: list[Seg] = []
        for s in segments:
            words = [
                Word(w.word.strip(), w.start, w.end, w.probability)
                for w in (s.words or [])
                if w.word.strip()
            ]
            out.append(Seg(s.start, s.end, s.text.strip(), words))
        return Transcript(out, info.language, info.language_probability, self.name)


# --- pyannote -----------------------------------------------------------------------------------


class PyannoteDiarizer:
    def __init__(self, model: str, token: str, device: str = "auto"):
        self.model_name = model
        self.name = f"pyannote:{model}"
        self.token = token
        self.device = device
        self._pipeline: Any = None

    def _load(self) -> Any:
        if self._pipeline is None:
            os.environ.setdefault("PYANNOTE_METRICS_ENABLED", "0")  # opt out of telemetry
            os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")  # ops MPS lacks → CPU
            try:
                from pyannote.audio import Pipeline  # pyright: ignore[reportMissingImports]
            except ImportError as e:
                raise ASRUnavailable(
                    "pyannote.audio is not installed: `uv sync --extra diarize`"
                ) from e
            try:
                try:
                    self._pipeline = Pipeline.from_pretrained(self.model_name, token=self.token)
                except TypeError:  # pyannote.audio 3.x
                    self._pipeline = Pipeline.from_pretrained(
                        self.model_name,
                        use_auth_token=self.token,  # pyright: ignore[reportCallIssue]
                    )
            except ASRUnavailable:
                raise
            except Exception as e:  # gated repo (403), bad token (401), offline, ...
                raise ASRUnavailable(
                    f"could not load {self.model_name} ({type(e).__name__}): accept its terms "
                    "on huggingface.co and check HF_TOKEN"
                ) from e
            if self._pipeline is None:
                raise ASRUnavailable(
                    f"could not load {self.model_name}: accept its terms on huggingface.co "
                    "and check HF_TOKEN"
                )
            import torch  # pyright: ignore[reportMissingImports]

            dev = self.device
            if dev == "auto":
                dev = "mps" if torch.backends.mps.is_available() else "cpu"
            # Measured on a real 3-min clip: MPS 26 s vs CPU 101 s, identical turns.
            self._pipeline.to(torch.device(dev))
            self.device = dev
        return self._pipeline

    def preflight(self) -> None:
        """Load the pipeline now, so a missing extra or gated model shows up before a long
        transcription instead of after it. Raises ASRUnavailable."""
        self._load()

    def diarize(self, wav: Path) -> list[Turn]:
        import torch  # pyright: ignore[reportMissingImports]

        from casefile.media.ffmpeg import load_audio

        pipeline = self._load()
        audio = load_audio(wav, 16000)
        # In-memory waveform: avoids pyannote's own decoder (torchcodec) needing ffmpeg libs.
        result = pipeline(
            {"waveform": torch.from_numpy(audio.copy())[None, :], "sample_rate": 16000}
        )
        annotation = getattr(result, "speaker_diarization", result)  # 4.x wraps the output
        return [
            Turn(float(seg.start), float(seg.end), str(label))
            for seg, _, label in annotation.itertracks(yield_label=True)
        ]


# --- speaker assignment ---------------------------------------------------------------------


def _overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


def speaker_at(turns: Iterable[Turn], t0: float, t1: float, *, slack: float = 0.5) -> str | None:
    """Speaker with the most overlap with [t0, t1]; else the nearest turn within `slack` s."""
    best, best_ov = None, 0.0
    nearest, nearest_d = None, slack
    for t in turns:
        ov = _overlap(t0, t1, t.start, t.end)
        if ov > best_ov:
            best, best_ov = t.speaker, ov
        d = max(t.start - t1, t0 - t.end, 0.0)
        if d < nearest_d:
            nearest, nearest_d = t.speaker, d
    return best if best is not None else nearest


def split_by_speaker(segments: list[Seg], turns: list[Turn]) -> list[Seg]:
    if not turns:
        return segments
    turns = sorted(turns, key=lambda t: t.start)
    out: list[Seg] = []
    for seg in segments:
        if not seg.words:
            out.append(Seg(seg.start, seg.end, seg.text, [], speaker_at(turns, seg.start, seg.end)))
            continue
        for w in seg.words:
            w.speaker = speaker_at(turns, w.start, w.end)
        runs: list[list[Word]] = []
        for w in seg.words:
            if runs and w.speaker == runs[-1][-1].speaker:
                runs[-1].append(w)
            else:
                runs.append([w])
        out.extend(_seg_from(r) for r in _absorb_stray_words(runs))
    return out


STRAY_WORD_S = 0.6


def _absorb_stray_words(runs: list[list[Word]]) -> list[list[Word]]:
    """Give a lone short word between/next to another speaker's words to its neighbour.

    Turn boundaries from diarization are fuzzy by a few hundred ms, so per-word assignment
    chops the last word off a sentence ("…to see if you can stop the" | "wound.") or splits
    "You're" | "okay." between two people (seen live). Trade-off: a genuine one-word reply
    inside the same Whisper segment is attributed to the other speaker."""
    if len(runs) < 2:
        return runs
    labels = [r[0].speaker for r in runs]
    for i, r in enumerate(runs):
        if len(r) == 1 and r[0].end - r[0].start < STRAY_WORD_S:
            prev = runs[i - 1] if i > 0 else None
            nxt = runs[i + 1] if i + 1 < len(runs) else None
            # the bigger neighbour wins; previous on a tie
            if prev is not None and (nxt is None or len(prev) >= len(nxt)):
                labels[i] = labels[i - 1]
            elif nxt is not None:
                labels[i] = nxt[0].speaker
    merged: list[list[Word]] = []
    for r, lab in zip(runs, labels, strict=True):
        for w in r:
            w.speaker = lab
        if merged and merged[-1][-1].speaker == lab:
            merged[-1].extend(r)
        else:
            merged.append(list(r))
    return merged


def _seg_from(words: list[Word]) -> Seg:
    return Seg(
        start=words[0].start,
        end=words[-1].end,
        text=" ".join(w.w for w in words),
        words=words,
        speaker=words[0].speaker,
    )
