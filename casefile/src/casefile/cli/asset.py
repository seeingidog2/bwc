"""`casefile asset …`: ingest footage/documents and run pre-production."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Annotated

import typer
from rich.markup import escape
from rich.table import Table
from sqlalchemy import func, select

from casefile.cli.common import (
    console,
    die,
    err,
    fmt_dt,
    fmt_ts,
    get_case,
    get_request,
    parse_ref,
    parse_when,
    session,
)
from casefile.config import Settings, get_settings
from casefile.enums import FlagStatus, RecordKind
from casefile.media.prep import (
    PrepError,
    add_asset,
    derive,
    detect_config,
    flag_asset,
    has_audio,
    segments,
    sync_case,
    transcribe_asset,
)
from casefile.media.store import FetchError, fetch
from casefile.media.sync import asset_start_in_ref
from casefile.media.transcribe import (
    ASRUnavailable,
    Diarizer,
    PyannoteDiarizer,
    Transcriber,
    WhisperTranscriber,
)
from casefile.models import Asset, Case, Flag, SyncOffset, TranscriptSegment

app = typer.Typer(
    no_args_is_help=True, help="Footage and documents: ingest, transcribe, flag, sync."
)
Opt = typer.Option
Arg = typer.Argument


# --- factories (tests replace these) -----------------------------------------------------------


def make_transcriber(settings: Settings, model: str | None = None) -> Transcriber:
    return WhisperTranscriber(
        model or settings.whisper_model,
        device=settings.whisper_device,
        compute_type=settings.whisper_compute_type,
    )


def make_diarizer(settings: Settings) -> Diarizer | None:
    if settings.hf_token is None:
        return None
    return PyannoteDiarizer(
        settings.diarize_model, settings.hf_token.get_secret_value(), settings.diarize_device
    )


# --- helpers ---------------------------------------------------------------------------------


def aid(a: Asset) -> str:
    return f"A-{a.id}"


def get_asset(s, ref: str) -> Asset:
    a = s.get(Asset, parse_ref(ref, "A"))
    if a is None:
        die(f"no asset {ref}")
    return a


def _kind(v: str) -> RecordKind:
    try:
        return RecordKind(v.lower())
    except ValueError:
        die(f"bad kind {v!r}; one of: {', '.join(k.value for k in RecordKind)}")


def _size(n: int | None) -> str:
    if n is None:
        return ""
    f = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if f < 1024 or unit == "GB":
            return f"{f:.0f} {unit}" if unit == "B" else f"{f:.1f} {unit}"
        f /= 1024
    return str(n)


def srt_ts(t: float) -> str:
    ms = round(t * 1000)
    h, m, sec = ms // 3_600_000, ms // 60_000 % 60, ms // 1000 % 60
    return f"{h:02d}:{m:02d}:{sec:02d},{ms % 1000:03d}"


def _targets(s, refs: list[str], case_ref: str | None) -> list[Asset]:
    if refs and case_ref:
        die("give asset ids or --case, not both")
    if case_ref:
        c = get_case(s, case_ref)
        return [
            a
            for a in s.scalars(select(Asset).where(Asset.case_id == c.id).order_by(Asset.id))
            if (a.meta or {}).get("media") and has_audio(a)
        ]
    if not refs:
        die("give one or more asset ids, or --case")
    return [get_asset(s, r) for r in refs]


def _derive_and_report(a_id: int, settings: Settings) -> None:
    """Build the WAV + proxy in its own transaction, so a failed ffmpeg run keeps the asset."""
    t0 = time.monotonic()
    try:
        with session() as s:
            a = s.get(Asset, a_id)
            assert a is not None
            built = derive(a, settings)
    except Exception as e:  # ffmpeg errors: report, keep going
        err.print(f"[yellow]warning:[/yellow] A-{a_id}: derivatives failed: {e}", markup=True)
        return
    if built:
        console.print(f"  built {', '.join(built)} in {time.monotonic() - t0:.0f}s")


# --- commands ------------------------------------------------------------------------------------


@app.command("add")
def add(
    case_ref: Annotated[str, Arg(metavar="CASE")],
    files: Annotated[list[Path], Arg(exists=True, dir_okay=False, resolve_path=True)],
    kind: Annotated[str, Opt(help="bwc, dashcam, 911, cad, report, other")] = "bwc",
    request_ref: Annotated[str | None, Opt("--request", help="Request that produced it")] = None,
    device: Annotated[
        str | None, Opt(help="Device id/serial (e.g. from the Axon filename)")
    ] = None,
    recorded_at: Annotated[str | None, Opt(help="Recording start, YYYY-MM-DDTHH:MM[:SS]")] = None,
    source_url: Annotated[str | None, Opt(help="Where it came from")] = None,
    move: Annotated[bool, Opt(help="Move into the store instead of copying")] = False,
    no_derive: Annotated[bool, Opt("--no-derive", help="Skip WAV/proxy generation")] = False,
) -> None:
    """Hash and store files (content-addressed, read-only), probe them, build WAV + proxy."""
    settings = get_settings()
    k = _kind(kind)
    when = parse_when(recorded_at) if recorded_at else None
    if when and len(files) > 1:
        die("--recorded-at applies to one file at a time")
    new_ids: list[int] = []
    had_hints = False
    for f in files:
        try:
            with session() as s:
                c = get_case(s, case_ref)
                req = get_request(s, request_ref) if request_ref else None
                r = add_asset(
                    s,
                    c,
                    f,
                    k,
                    settings,
                    request=req,
                    source_url=source_url,
                    device_id=device,
                    recorded_at=when,
                    move=move,
                )
                a = r.asset
                if not r.created:
                    console.print(f"{aid(a)} already stored ({f.name})", highlight=False)
                    continue
                dur = fmt_ts(a.duration_s) if a.duration_s else "-"
                console.print(
                    f"[green]{aid(a)}[/green] {a.kind:<7} {dur:>9}  {_size(a.bytes):>9}  "
                    + escape(f.name),
                    highlight=False,
                )
                for key, val in r.hints.items():
                    console.print(f"  hint {key}: {val}", highlight=False, markup=False)
                had_hints = had_hints or bool(r.hints)
                new_ids.append(a.id)
        except PrepError as e:
            die(f"{f.name}: {e}")
    if not no_derive:
        for i in new_ids:
            _derive_and_report(i, settings)
    if had_hints:
        console.print(
            "hints are not applied automatically; set them with "
            "`casefile asset edit A-N --device … --recorded-at …`"
        )


@app.command("fetch")
def fetch_cmd(
    case_ref: Annotated[str, Arg(metavar="CASE")],
    url: str,
    kind: Annotated[str, Opt()] = "bwc",
    request_ref: Annotated[str | None, Opt("--request")] = None,
) -> None:
    """Download a direct https file link and add it.

    Share/portal *pages* are refused: download those in a browser and use `asset add`
    (v1 does no portal automation)."""
    settings = get_settings()
    incoming = Path(settings.data_dir).resolve() / "media" / "incoming"
    console.print(f"downloading from {url.split('?')[0]} …", highlight=False, markup=False)
    try:
        path = fetch(url, incoming, max_bytes=settings.fetch_max_bytes)
    except FetchError as e:
        die(str(e))
    try:
        with session() as s:
            c = get_case(s, case_ref)
            req = get_request(s, request_ref) if request_ref else None
            r = add_asset(s, c, path, _kind(kind), settings, request=req, source_url=url, move=True)
            a_id, created = r.asset.id, r.created
    except PrepError as e:
        die(str(e))
    finally:
        path.unlink(missing_ok=True)  # moved into the store, or a duplicate
    console.print(
        f"{'[green]A-' + str(a_id) + '[/green] added' if created else f'A-{a_id} already stored'}"
    )
    if created:
        _derive_and_report(a_id, settings)


@app.command("list")
def list_cmd(case_ref: Annotated[str, Arg(metavar="CASE")]) -> None:
    """Assets of a case, with transcript / flag / sync status."""
    with session() as s:
        c = get_case(s, case_ref)
        assets = list(s.scalars(select(Asset).where(Asset.case_id == c.id).order_by(Asset.id)))
        segs = dict(
            s.execute(
                select(TranscriptSegment.asset_id, func.count()).group_by(
                    TranscriptSegment.asset_id
                )
            ).all()
        )
        pending = dict(
            s.execute(
                select(Flag.asset_id, func.count())
                .where(Flag.status == FlagStatus.SUGGESTED)
                .group_by(Flag.asset_id)
            ).all()
        )
        decided = dict(
            s.execute(
                select(Flag.asset_id, func.count())
                .where(Flag.status != FlagStatus.SUGGESTED)
                .group_by(Flag.asset_id)
            ).all()
        )
        offsets = {
            o.asset_id: o for o in s.scalars(select(SyncOffset).where(SyncOffset.case_id == c.id))
        }
        t = Table(title=f"{c.slug}: assets")
        for col in (
            "id",
            "kind",
            "duration",
            "size",
            "device",
            "recorded",
            "segs",
            "flags",
            "sync",
            "file",
        ):
            t.add_column(col)
        for a in assets:
            o = offsets.get(a.id)
            sync = ""
            if o:
                sync = (
                    "ref"
                    if o.asset_id == o.ref_asset_id
                    else f"@{fmt_ts(asset_start_in_ref(o.offset_s))}"
                )
                if not o.confident:
                    sync += " ?"
            p, d = pending.get(a.id, 0), decided.get(a.id, 0)
            t.add_row(
                aid(a),
                a.kind,
                fmt_ts(a.duration_s),
                _size(a.bytes),
                escape(a.device_id or ""),
                fmt_dt(a.recorded_at),
                str(segs.get(a.id, "")),
                f"{p} to review / {d} done" if p or d else "",
                sync,
                escape(a.original_filename or ""),
            )
        console.print(t)


@app.command("show")
def show(ref: Annotated[str, Arg(metavar="ASSET")]) -> None:
    """Details, hints and derivative paths of one asset."""
    with session() as s:
        a = get_asset(s, ref)
        c = s.get(Case, a.case_id)
        assert c is not None
        m = a.meta or {}
        rows = [
            ("case", c.slug),
            ("kind", a.kind),
            ("request", f"R-{a.request_id}" if a.request_id else ""),
            ("file", a.original_filename or ""),
            ("sha256", a.sha256),
            ("size", _size(a.bytes)),
            ("duration", fmt_ts(a.duration_s)),
            ("device", a.device_id or ""),
            ("recorded_at", fmt_dt(a.recorded_at)),
            ("source_url", a.source_url or ""),
            ("stored", a.uri),
            ("audio", m.get("audio", "")),
            ("proxy", m.get("proxy", "")),
        ]
        for k, v in rows:
            console.print(f"{k:>12}: {v}", highlight=False, markup=False)
        for k, v in (m.get("hints") or {}).items():
            console.print(f"{'hint':>12}: {k} = {v}", highlight=False, markup=False)
        if tr := m.get("transcript"):
            console.print(
                f"{'transcript':>12}: {tr.get('segments')} segments, {tr.get('model')}, "
                f"language {tr.get('language')} ({tr.get('language_p')}), "
                f"speakers {', '.join(tr.get('speakers') or []) or 'not diarized'}",
                highlight=False,
                markup=False,
            )


@app.command("edit")
def edit(
    ref: Annotated[str, Arg(metavar="ASSET")],
    device: Annotated[str | None, Opt()] = None,
    recorded_at: Annotated[
        str | None, Opt(help="Recording start (local time unless offset)")
    ] = None,
    kind: Annotated[str | None, Opt()] = None,
    request_ref: Annotated[str | None, Opt("--request")] = None,
) -> None:
    """Set device / recording time / kind / request (e.g. after checking the hints)."""
    with session() as s:
        a = get_asset(s, ref)
        if device is not None:
            a.device_id = device or None
        if recorded_at is not None:
            a.recorded_at = parse_when(recorded_at) if recorded_at else None
        if kind is not None:
            a.kind = _kind(kind)
        if request_ref is not None:
            req = get_request(s, request_ref)
            if req.case_id != a.case_id:
                die(f"R-{req.id} belongs to a different case")
            a.request_id = req.id
        console.print(f"{aid(a)} updated")


@app.command("transcribe")
def transcribe(
    refs: Annotated[list[str] | None, Arg(metavar="ASSET…")] = None,
    case_ref: Annotated[
        str | None, Opt("--case", help="Every untranscribed track of a case")
    ] = None,
    model: Annotated[str | None, Opt(help="faster-whisper model (default from settings)")] = None,
    diarize: Annotated[bool, Opt(help="Speaker labels (HF_TOKEN + diarize extra)")] = True,
    force: Annotated[bool, Opt(help="Redo an existing transcript")] = False,
) -> None:
    """Local Whisper transcription with word timestamps (+ pyannote speakers if configured)."""
    settings = get_settings()
    with session() as s:
        ids = [a.id for a in _targets(s, refs or [], case_ref)]
        if case_ref and not force:
            done = set(
                s.scalars(
                    select(TranscriptSegment.asset_id).where(TranscriptSegment.asset_id.in_(ids))
                )
            )
            ids = [i for i in ids if i not in done]
    if not ids:
        console.print("nothing to transcribe")
        return
    tr = make_transcriber(settings, model)
    dz = make_diarizer(settings) if diarize else None
    if diarize and dz is None:
        err.print("[yellow]note:[/yellow] no HF_TOKEN: transcribing without speaker labels")
    preflight = getattr(dz, "preflight", None)
    if preflight is not None:
        try:
            preflight()
        except ASRUnavailable as e:
            err.print(f"[yellow]note:[/yellow] speaker labels off: {escape(str(e))}")
            dz = None
    for i in ids:
        t0 = time.monotonic()
        try:
            with session() as s:
                a = s.get(Asset, i)
                assert a is not None
                c = s.get(Case, a.case_id)
                assert c is not None
                console.print(f"A-{i}: transcribing {fmt_ts(a.duration_s)} with {tr.name} …")
                n = transcribe_asset(s, a, c, tr, settings, diarizer=dz, force=force)
                dur = a.duration_s or 0
                meta_t = (a.meta or {}).get("transcript", {})
                lang, dz_err = meta_t.get("language"), meta_t.get("diarize_error")
        except (PrepError, ASRUnavailable) as e:
            die(f"A-{i}: {e}")
        took = time.monotonic() - t0
        speed = f", {dur / took:.1f}x realtime" if dur and took else ""
        console.print(f"[green]A-{i}[/green]: {n} segments, language {lang} ({took:.0f}s{speed})")
        if dz_err:
            err.print(f"[yellow]A-{i}: speaker labels failed:[/yellow] {escape(dz_err)}")


@app.command("detect")
def detect_cmd(
    refs: Annotated[list[str] | None, Arg(metavar="ASSET…")] = None,
    case_ref: Annotated[str | None, Opt("--case")] = None,
    ner: Annotated[bool, Opt(help="spaCy PERSON detection")] = True,
) -> None:
    """Suggest profanity / PII flags from the transcript.

    Re-running replaces pending suggestions and never touches confirmed/rejected flags."""
    settings = get_settings()
    with session() as s:
        targets = _targets(s, refs or [], case_ref)
        if not targets:
            console.print("no assets")
            return
        for a in targets:
            c = s.get(Case, a.case_id)
            assert c is not None
            if case_ref and not segments(s, a):
                console.print(f"A-{a.id}: no transcript, skipped")
                continue
            try:
                r = flag_asset(s, a, detect_config(c, settings, ner=ner), settings)
            except PrepError as e:
                die(str(e))
            kinds = ", ".join(f"{k} {n}" for k, n in sorted(r.by_kind.items())) or "none"
            extra = f"; {r.covered} already decided" if r.covered else ""
            console.print(f"[green]{aid(a)}[/green]: {r.created} suggestions ({kinds}){extra}")
    console.print(
        "review with `casefile flag list --asset A-N` then `flag confirm` / `flag reject`"
    )


@app.command("transcript")
def transcript(
    ref: Annotated[str, Arg(metavar="ASSET")],
    srt: Annotated[bool, Opt(help="Print as SRT")] = False,
) -> None:
    """Print the transcript with timestamps and speakers."""
    with session() as s:
        a = get_asset(s, ref)
        segs = segments(s, a)
        if not segs:
            die(f"{aid(a)} has no transcript")
        for n, g in enumerate(segs, 1):
            who = f"{g.speaker}: " if g.speaker else ""
            if srt:
                console.print(
                    f"{n}\n{srt_ts(g.t_start)} --> {srt_ts(g.t_end)}\n{who}{g.text}\n",
                    highlight=False,
                    markup=False,
                    soft_wrap=True,
                )
            else:
                console.print(
                    f"[{fmt_ts(g.t_start)}-{fmt_ts(g.t_end)}] {who}{g.text}",
                    highlight=False,
                    markup=False,
                    soft_wrap=True,
                )


@app.command("sync")
def sync_cmd(
    case_ref: Annotated[str, Arg(metavar="CASE")],
    ref: Annotated[str | None, Opt("--ref", help="Reference asset (default: longest)")] = None,
    include_911: Annotated[bool, Opt("--include-911")] = False,
) -> None:
    """Align every angle of a case by audio cross-correlation; stores the offset table."""
    settings = get_settings()
    with session() as s:
        c = get_case(s, case_ref)
        r = get_asset(s, ref) if ref else None
        try:
            rows = sync_case(s, c, settings, ref=r, include_911=include_911)
        except PrepError as e:
            die(str(e))
        t = Table(title=f"{c.slug}: sync (t_asset = t_ref + offset)")
        for col in (
            "asset",
            "kind",
            "starts at (ref time)",
            "offset s",
            "confidence",
            "via",
            "notes",
        ):
            t.add_column(col)
        for row in rows:
            p, a = row.placed, row.asset
            notes = list(p.alignment.notes) if p.alignment else []
            if p.alignment and p.alignment.drift_s_per_hour is not None:
                notes.append(f"drift {p.alignment.drift_s_per_hour * 1000:+.0f} ms/h")
            if row.source == "recorded_at":
                notes = [
                    f"no usable audio match (best guess {p.offset_s:+.2f}s): "
                    "using recorded_at clocks, about ±1 s"
                ]
            elif row.metadata_offset_s is not None and abs(row.metadata_offset_s - p.offset_s) > 2:
                notes.append(f"recorded_at implies {row.metadata_offset_s:+.1f}s")
            conf = (
                "ref"
                if not p.alignment
                else f"{p.peak_ratio:.1f}" + ("" if p.confident else " LOW")
            )
            t.add_row(
                aid(a),
                a.kind,
                fmt_ts(asset_start_in_ref(row.offset_s)),
                f"{row.offset_s:+.4f}",
                conf,
                " → ".join(f"A-{v}" for v in p.via),
                "; ".join(notes),
            )
        console.print(t)
        if any(not row.placed.confident for row in rows):
            console.print(
                "[yellow]LOW confidence offsets are guesses: check them by eye before "
                "cutting (try --ref with a different angle).[/yellow]"
            )


@app.command("prep")
def prep(
    case_ref: Annotated[str, Arg(metavar="CASE")],
    model: Annotated[str | None, Opt()] = None,
    diarize: Annotated[bool, Opt()] = True,
) -> None:
    """Everything for a case: missing derivatives → transcripts → flag suggestions → sync."""
    settings = get_settings()
    with session() as s:
        c = get_case(s, case_ref)
        media = [
            a.id
            for a in s.scalars(select(Asset).where(Asset.case_id == c.id).order_by(Asset.id))
            if (a.meta or {}).get("media")
        ]
    for i in media:
        _derive_and_report(i, settings)
    transcribe(None, case_ref, model, diarize, False)
    detect_cmd(None, case_ref, True)
    with session() as s:
        c = get_case(s, case_ref)
        n = sum(
            1
            for a in s.scalars(select(Asset).where(Asset.case_id == c.id))
            if a.kind in ("bwc", "dashcam", "other") and has_audio(a)
        )
    if n >= 2:
        sync_cmd(case_ref, None, False)
    else:
        console.print("sync: skipped (needs two or more video angles)")
