"""Narration voice via ElevenLabs (paid; approved by the owner for M7).

One request per take, only when a human presses "voice it". Takes are cached on disk by
(text, voice, model, format): re-voicing unchanged text, re-exporting or re-rendering never
calls the API again. The key is read from ELEVENLABS_API_KEY and never logged.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

import httpx

from casefile.config import Settings
from casefile.media import ffmpeg
from casefile.models import ScriptDraft
from casefile.production.cut import text_sha


class TTSError(RuntimeError):
    pass


class Synth(Protocol):
    voice_id: str
    model: str
    output_format: str

    def synth(self, text: str) -> bytes: ...


class ElevenLabs:
    def __init__(self, settings: Settings, client: httpx.Client | None = None):
        if settings.elevenlabs_api_key is None:
            raise TTSError("ELEVENLABS_API_KEY not set (put it in .env)")
        if not settings.elevenlabs_voice_id:
            raise TTSError("CASEFILE_ELEVENLABS_VOICE_ID not set: pick a voice in ElevenLabs")
        self.voice_id = settings.elevenlabs_voice_id
        self.model = settings.elevenlabs_model
        self.output_format = settings.elevenlabs_output_format
        self.client = client or httpx.Client(
            base_url=settings.elevenlabs_base_url,
            timeout=settings.elevenlabs_timeout_s,
            headers={"xi-api-key": settings.elevenlabs_api_key.get_secret_value()},
        )

    def synth(self, text: str) -> bytes:
        try:
            r = self.client.post(
                f"/v1/text-to-speech/{self.voice_id}",
                params={"output_format": self.output_format},
                json={"text": text, "model_id": self.model},
                headers={"accept": "audio/mpeg"},
            )
        except httpx.HTTPError as e:
            raise TTSError(f"ElevenLabs request failed: {type(e).__name__}") from e
        if r.status_code != 200:
            detail = ""
            try:
                body = r.json().get("detail")
                detail = body.get("message", "") if isinstance(body, dict) else str(body or "")
            except (ValueError, AttributeError):
                detail = r.text[:200]
            raise TTSError(f"ElevenLabs answered {r.status_code}: {detail}".strip())
        if not r.content:
            raise TTSError("ElevenLabs returned no audio")
        return r.content


@dataclass
class Take:
    path: Path
    duration_s: float
    cached: bool


def cache_key(text: str, voice_id: str, model: str, output_format: str) -> str:
    blob = json.dumps(
        {"text": text.strip(), "voice": voice_id, "model": model, "format": output_format},
        sort_keys=True,
    )
    return hashlib.sha256(blob.encode()).hexdigest()


def tts_dir(settings: Settings) -> Path:
    return Path(settings.data_dir) / "media" / "tts"


def voice(d: ScriptDraft, synth: Synth, settings: Settings, *, by: str) -> Take:
    key = cache_key(d.body, synth.voice_id, synth.model, synth.output_format)
    ext = ".mp3" if synth.output_format.startswith("mp3") else ".audio"
    path = tts_dir(settings) / f"{key}{ext}"
    cached = path.exists()
    if not cached:
        audio = synth.synth(d.body.strip())
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".part")
        tmp.write_bytes(audio)
        tmp.replace(path)
    pr = ffmpeg.probe(path)
    if not pr.ok or not pr.duration_s:
        path.unlink(missing_ok=True)
        raise TTSError("the voice take is not playable audio")
    info: dict[str, Any] = {
        "path": str(path),
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "voice_id": synth.voice_id,
        "model": synth.model,
        "format": synth.output_format,
        "chars": len(d.body.strip()),
        "duration_s": round(pr.duration_s, 3),
        "text_sha256": text_sha(d.body),
        "by": by,
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "cached": cached,
    }
    d.tts = info
    return Take(path, pr.duration_s, cached)
