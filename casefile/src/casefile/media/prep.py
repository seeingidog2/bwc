"""DB-facing pre-production steps: add/derive assets, transcribe, detect flags, review, sync.

Each step is a function taking a Session; the caller (CLI, later the web UI) owns the
transaction. Long ffmpeg / model runs happen outside any meaningful lock: the only rows touched
are the asset's own.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import numpy as np
from sqlalchemy import CursorResult, delete, select
from sqlalchemy.orm import Session

from casefile.config import Settings
from casefile.enums import FlagKind, FlagStatus, RecordKind
from casefile.media import ffmpeg
from casefile.media.flags import DetectConfig, KnownPerson, SegIn, Suggestion, Wordlist, detect
from casefile.media.flags import spacy_ner as _spacy_ner
from casefile.media.store import MediaStore, file_uri, sha256_file, uri_path
from casefile.media.sync import Placed, align_many
from casefile.media.transcribe import Diarizer, Transcriber, Turn, split_by_speaker
from casefile.models import Asset, Case, Flag, RecordsRequest, SyncOffset, TranscriptSegment

MEDIA_KINDS = {RecordKind.BWC, RecordKind.DASHCAM, RecordKind.CALL_911, RecordKind.OTHER}
SYNC_KINDS = {RecordKind.BWC, RecordKind.DASHCAM, RecordKind.OTHER}
SYNC_SR = 8000


class PrepError(ValueError):
    pass


def store_for(settings: Settings) -> MediaStore:
    return MediaStore(Path(settings.data_dir).resolve() / "media")


def _now() -> datetime:
    return datetime.now(UTC)


def _merge_meta(a: Asset, **kv: Any) -> None:
    a.meta = {**(a.meta or {}), **kv}  # reassign so SQLAlchemy sees the JSONB change


# --- add / derive ----------------------------------------------------------------------------


@dataclass
class Added:
    asset: Asset
    created: bool
    hints: dict[str, Any] = field(default_factory=dict)


def add_asset(
    s: Session,
    case: Case,
    path: Path,
    kind: RecordKind,
    settings: Settings,
    *,
    request: RecordsRequest | None = None,
    source_url: str | None = None,
    device_id: str | None = None,
    recorded_at: datetime | None = None,
    move: bool = False,
) -> Added:
    """Hash, store (content-addressed, read-only) and register a file. Idempotent by sha256."""
    if not path.is_file():
        raise PrepError(f"{path} is not a file")
    if request is not None and request.case_id != case.id:
        raise PrepError(f"R-{request.id} belongs to a different case")
    sha = sha256_file(path)
    existing = s.scalar(select(Asset).where(Asset.sha256 == sha))
    if existing is not None:
        if existing.case_id != case.id:
            raise PrepError(f"this file is already asset #{existing.id} on another case")
        return Added(existing, False)
    pr = ffmpeg.probe(path)
    if kind in MEDIA_KINDS and not pr.ok and kind != RecordKind.OTHER:
        raise PrepError(
            f"{path.name} is not an audio/video file ffprobe can read; "
            "use --kind report/cad for documents"
        )
    stored = store_for(settings).put(path, sha, move=move)
    hints: dict[str, Any] = {**ffmpeg.filename_hints(path.name)}
    if pr.creation_time:
        hints["container_creation_time"] = pr.creation_time.isoformat()
    if pr.device_hint:
        hints["container_device"] = pr.device_hint
    meta: dict[str, Any] = {"media": pr.ok, "hints": hints}
    if pr.ok:
        meta["probe"] = pr.summary()
    a = Asset(
        case_id=case.id,
        request_id=request.id if request else None,
        kind=kind,
        uri=file_uri(stored),
        sha256=sha,
        bytes=stored.stat().st_size,
        duration_s=pr.duration_s,
        # Container/filename hints are shown, never silently promoted to facts.
        device_id=device_id,
        recorded_at=recorded_at,
        source_url=source_url,
        original_filename=path.name,
        meta=meta,
    )
    s.add(a)
    s.flush()
    return Added(a, True, hints)


def original_path(a: Asset) -> Path:
    return uri_path(a.uri)


def has_audio(a: Asset) -> bool:
    return bool((a.meta or {}).get("probe", {}).get("has_audio"))


def derive(a: Asset, settings: Settings, *, force: bool = False, proxy: bool = True) -> list[str]:
    """16 kHz mono WAV (ASR + sync) and a 720p review proxy. Returns what was (re)built."""
    meta = a.meta or {}
    if not meta.get("media"):
        return []
    st = store_for(settings)
    src = original_path(a)
    built: list[str] = []
    probe = meta.get("probe", {})
    if probe.get("has_audio"):
        wav = st.audio(a.sha256)
        if force or not wav.exists():
            ffmpeg.extract_audio(src, wav)
            built.append("audio")
        _merge_meta(a, audio=str(wav))
    if proxy:
        px = st.proxy(a.sha256)
        if force or not px.exists():
            ffmpeg.make_proxy(
                src, px, settings.proxy_height, has_video=bool(probe.get("has_video"))
            )
            built.append("proxy")
        _merge_meta(a, proxy=str(px))
    return built


def audio_path(a: Asset, settings: Settings) -> Path:
    if not has_audio(a):
        raise PrepError(f"asset #{a.id} has no audio track")
    p = Path((a.meta or {}).get("audio") or store_for(settings).audio(a.sha256))
    if not p.exists():
        derive(a, settings, proxy=False)
    return p


# --- transcription -----------------------------------------------------------------------------


def asr_prompt(case: Case) -> str | None:
    """Spelling hints for Whisper. Local model only: names never leave the machine here."""
    names = sorted({p.name for p in case.people if p.name.strip()})
    return f"Names: {', '.join(names)}." if names else None


def transcribe_asset(
    s: Session,
    a: Asset,
    case: Case,
    transcriber: Transcriber,
    settings: Settings,
    *,
    diarizer: Diarizer | None = None,
    force: bool = False,
) -> int:
    existing = s.scalar(select(TranscriptSegment.id).where(TranscriptSegment.asset_id == a.id))
    if existing is not None and not force:
        raise PrepError(f"asset #{a.id} is already transcribed (use --force to redo)")
    wav = audio_path(a, settings)
    prompt = asr_prompt(case) if settings.asr_prompt_names else None
    t = transcriber.transcribe(wav, language=settings.asr_language, prompt=prompt)
    turns: list[Turn] = []
    diarize_error: str | None = None
    if diarizer is not None:
        # Speaker labels are a nice-to-have: never throw away a (long) transcription for them.
        try:
            turns = diarizer.diarize(wav)
        except Exception as e:  # any diarizer failure degrades to "no speakers"
            diarize_error = f"{type(e).__name__}: {e}"[:500]
    diarized = diarizer is not None and diarize_error is None
    segs = split_by_speaker(t.segments, turns)
    model = t.model + (f"+{diarizer.name}" if diarizer is not None and diarized else "")
    s.execute(delete(TranscriptSegment).where(TranscriptSegment.asset_id == a.id))
    # Pending suggestions point at the old segments: drop them (re-run detect). Human
    # decisions are kept; they are about time regions, not segment ids.
    s.execute(
        delete(Flag).where(
            Flag.asset_id == a.id, Flag.status == FlagStatus.SUGGESTED, Flag.detector != "manual"
        )
    )
    s.add_all(
        TranscriptSegment(
            asset_id=a.id,
            t_start=round(sg.start, 3),
            t_end=round(max(sg.end, sg.start), 3),
            speaker=sg.speaker,
            text=sg.text,
            words=[w.as_json() for w in sg.words],
            model=model,
        )
        for sg in segs
    )
    _merge_meta(
        a,
        transcript={
            "model": model,
            "language": t.language,
            "language_p": None if t.language_p is None else round(t.language_p, 3),
            "diarized": diarized,
            "diarize_error": diarize_error,
            "speakers": sorted({sg.speaker for sg in segs if sg.speaker}),
            "segments": len(segs),
            "at": _now().isoformat(),
        },
    )
    s.flush()
    return len(segs)


def segments(s: Session, a: Asset) -> list[TranscriptSegment]:
    return list(
        s.scalars(
            select(TranscriptSegment)
            .where(TranscriptSegment.asset_id == a.id)
            .order_by(TranscriptSegment.t_start, TranscriptSegment.id)
        )
    )


# --- flags ------------------------------------------------------------------------------------


def detect_config(case: Case, settings: Settings, *, ner: bool = True) -> DetectConfig:
    return DetectConfig(
        wordlist=Wordlist.load(settings.profanity_wordlist),
        people=[KnownPerson(p.name, p.role) for p in case.people],
        ner=_spacy_ner(settings.ner_model) if ner and settings.ner_model else None,
    )


@dataclass
class FlagRun:
    created: int = 0
    replaced: int = 0  # stale suggestions removed before re-detection
    covered: int = 0  # suggestions skipped because a human already decided that region
    by_kind: dict[str, int] = field(default_factory=dict)


def _pad(kind: FlagKind, settings: Settings) -> float:
    return settings.flag_pad_profanity_s if kind == FlagKind.PROFANITY else settings.flag_pad_pii_s


def _covered(sug: Suggestion, t0: float, t1: float, reviewed: list[Flag]) -> bool:
    """A reviewed flag of the same kind covers at least half of this suggestion."""
    span = max(t1 - t0, 1e-6)
    for f in reviewed:
        if f.kind != sug.kind:
            continue
        ov = max(0.0, min(t1, f.t_end) - max(t0, f.t_start))
        if ov / span >= 0.5:
            return True
    return False


def flag_asset(s: Session, a: Asset, cfg: DetectConfig, settings: Settings) -> FlagRun:
    """(Re)run detectors. Pending suggestions are replaced; human decisions are never touched,
    and regions a human already confirmed/rejected are not suggested again."""
    segs = segments(s, a)
    if not segs:
        raise PrepError(f"asset #{a.id} has no transcript; run `casefile asset transcribe` first")
    sugs = detect([SegIn(g.id, g.t_start, g.t_end, g.text, g.words) for g in segs], cfg)
    run = FlagRun()
    res = s.execute(
        delete(Flag).where(
            Flag.asset_id == a.id, Flag.status == FlagStatus.SUGGESTED, Flag.detector != "manual"
        )
    )
    run.replaced = cast(CursorResult[Any], res).rowcount
    reviewed = list(
        s.scalars(select(Flag).where(Flag.asset_id == a.id, Flag.status != FlagStatus.SUGGESTED))
    )
    dur = a.duration_s
    for sug in sugs:
        pad = _pad(sug.kind, settings)
        t0 = max(0.0, sug.t_start - pad)
        t1 = sug.t_end + pad if dur is None else min(dur, sug.t_end + pad)
        if _covered(sug, t0, t1, reviewed):
            run.covered += 1
            continue
        s.add(
            Flag(
                asset_id=a.id,
                kind=sug.kind,
                t_start=round(t0, 3),
                t_end=round(max(t1, t0), 3),
                detector="+".join(sug.detectors),
                status=FlagStatus.SUGGESTED,
                payload={
                    "text": sug.text,
                    "context": sug.context,
                    "segment_ids": sug.segment_ids,
                    "raw": [round(sug.t_start, 3), round(sug.t_end, 3)],
                    "pad_s": pad,
                    "action": "mute",  # spoken content; faces/plates on screen → blur (later)
                    "approx_timing": sug.approx_timing,
                    **sug.extra,
                },
            )
        )
        run.created += 1
        run.by_kind[sug.kind] = run.by_kind.get(sug.kind, 0) + 1
    s.flush()
    return run


def review_flag(
    s: Session, f: Flag, decision: FlagStatus, by: str, note: str | None = None
) -> None:
    """Confirm or reject. Re-deciding is allowed; every decision is kept in payload.history."""
    if decision == FlagStatus.SUGGESTED:
        raise PrepError("a flag can only be confirmed or rejected")
    now = _now()
    hist = list((f.payload or {}).get("history", []))
    hist.append(
        {
            "from": f.status,
            "to": decision.value,
            "by": by,
            "at": now.isoformat(),
            **({"note": note} if note else {}),
        }
    )
    f.payload = {**(f.payload or {}), "history": hist}
    f.status = decision
    f.reviewed_at = now
    f.reviewed_by = by
    s.flush()


def add_manual_flag(
    s: Session, a: Asset, kind: FlagKind, t0: float, t1: float, by: str, note: str | None = None
) -> Flag:
    """A human-placed region (e.g. a name the detectors missed): confirmed on creation."""
    if t1 <= t0:
        raise PrepError("end must be after start")
    if a.duration_s is not None and t0 >= a.duration_s:
        raise PrepError(f"start is past the end of the asset ({a.duration_s:.1f}s)")
    now = _now()
    f = Flag(
        asset_id=a.id,
        kind=kind,
        t_start=round(t0, 3),
        t_end=round(t1, 3),
        detector="manual",
        status=FlagStatus.CONFIRMED,
        reviewed_at=now,
        reviewed_by=by,
        payload={
            "action": "mute",
            "note": note,
            "history": [{"from": None, "to": "confirmed", "by": by, "at": now.isoformat()}],
        },
    )
    s.add(f)
    s.flush()
    return f


# --- sync ---------------------------------------------------------------------------------------


@dataclass
class SyncRow:
    asset: Asset
    placed: Placed
    metadata_offset_s: float | None  # from recorded_at, when both are known
    offset_s: float  # what was stored
    source: str  # "audio", or "recorded_at" when audio was inconclusive and clocks are known


def sync_case(
    s: Session,
    case: Case,
    settings: Settings,
    *,
    ref: Asset | None = None,
    include_911: bool = False,
) -> list[SyncRow]:
    kinds = SYNC_KINDS | ({RecordKind.CALL_911} if include_911 else set())
    assets = [
        a
        for a in s.scalars(select(Asset).where(Asset.case_id == case.id).order_by(Asset.id))
        if a.kind in kinds and has_audio(a)
    ]
    if ref is not None and ref not in assets:
        raise PrepError(f"asset #{ref.id} is not a syncable track of this case")
    if len(assets) < 2:
        raise PrepError("need at least two audio/video assets on the case to sync")
    ref = ref or max(assets, key=lambda a: a.duration_s or 0.0)
    audio = {
        a.id: ffmpeg.load_audio(audio_path(a, settings), SYNC_SR).astype(np.float64) for a in assets
    }
    placed = align_many(
        audio,
        ref.id,
        SYNC_SR,
        min_ratio=settings.sync_min_peak_ratio,
        max_lag_s=settings.sync_max_lag_s,
    )
    s.execute(delete(SyncOffset).where(SyncOffset.case_id == case.id))
    rows: list[SyncRow] = []
    for a in assets:
        p = placed.get(a.id)
        if p is None:
            continue
        md = None
        if a.recorded_at and ref.recorded_at:
            # Asset started D s after ref → offset = -D.
            md = -(a.recorded_at - ref.recorded_at).total_seconds()
        meta: dict[str, Any] = {"via": p.via}
        if p.alignment is not None:
            meta.update(p.alignment.meta())
        offset, source, method = p.offset_s, "audio", "onset_xcorr+gcc_phat"
        if md is not None:
            meta["metadata_offset_s"] = round(md, 3)
            meta["metadata_disagrees"] = bool(abs(md - p.offset_s) > 2.0)
            if not p.confident and a.id != ref.id:
                # Audio found nothing usable (no shared sound, e.g. a silent pre-event buffer):
                # the operator-set clocks (±1 s, burned-in overlay) beat a random peak. Still
                # not confident; the audio attempt is kept.
                meta["audio_offset_s"] = round(p.offset_s, 5)
                offset, source, method = md, "recorded_at", "recorded_at"
        meta["source"] = source
        s.add(
            SyncOffset(
                case_id=case.id,
                asset_id=a.id,
                ref_asset_id=ref.id,
                offset_s=round(offset, 5),
                peak_ratio=None if p.peak_ratio == float("inf") else round(p.peak_ratio, 3),
                confident=p.confident,
                method=method,
                meta=meta,
            )
        )
        rows.append(SyncRow(a, p, md, offset, source))
    s.flush()
    return rows
