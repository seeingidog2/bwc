"""`casefile export`: the hand-off bundle for the Remotion side (../style-guide).

    <out>/case.json              CaseFile, validated against casefile.schema.json
    <out>/casefile.schema.json   the schema it was validated against (generated from zod)
    <out>/media/<sourceId>.mp4   mezzanine: CFR, t=0 = asset t=0, confirmed mutes applied
    <out>/manifest.json          hashes, versions, offsets, which flags went in

`build()` assembles everything and a checklist without touching disk; `write()` refuses
while any blocker remains. Blockers protect people (unreviewed flags, real names on screen,
unreviewed faces) or correctness (no clock). Warnings name what the overlays will lack.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from importlib import metadata, resources
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from jsonschema import Draft202012Validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from casefile.config import Settings
from casefile.enums import FlagStatus, PersonRole, RedactionStatus, SourceKind
from casefile.export import mezzanine
from casefile.export.captions import (
    AUDIO_KINDS,
    FlagWindow,
    MuteWindow,
    caption,
    find_names,
    mute_windows,
    name_tokens,
)
from casefile.export.clock import ClockInput, Placement, SyncInfo, place
from casefile.media.flags import NOT_NAMES
from casefile.media.store import sha256_file
from casefile.models import (
    Asset,
    Case,
    CaseEvent,
    CasePerson,
    Flag,
    RecordsRequest,
    SpeakerMap,
    SyncOffset,
    TranscriptSegment,
)
from casefile.production.edit import EditBuild, build_edit, edit_schema_text, edit_validator
from casefile.redact import review as redact_review
from casefile.redact.burn import RECIPE as BURN_RECIPE
from casefile.redact.burn import BlurTrack

FORMAT = "casefile-export/1"
KIND_LABEL = {
    "bwc": "BWC",
    "dashcam": "Dashcam",
    "911": "911 call",
    "cad": "CAD",
    "report": "Report",
    "aerial": "Aerial",
    "cctv": "CCTV",
}
DOCUMENT_KINDS = {SourceKind.CAD, SourceKind.REPORT}
NOT_YET = "charges, outcome, CAD log, route, annotations"

STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia",
    "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois",
    "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana",
    "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan",
    "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri", "MT": "Montana",
    "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire", "NJ": "New Jersey",
    "NM": "New Mexico", "NY": "New York", "NC": "North Carolina", "ND": "North Dakota",
    "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania",
    "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee",
    "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington",
    "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
}  # fmt: skip


class ExportError(RuntimeError):
    pass


@dataclass(frozen=True)
class Check:
    level: str  # blocker | warning
    area: str  # incident | people | sources | speakers | flags | redaction | timeline | data
    message: str
    asset_id: int | None = None


@dataclass
class SourcePlan:
    asset: Asset
    source_id: str
    kind: str
    placement: Placement | None
    mutes: list[MuteWindow] = field(default_factory=list)  # asset time
    media: mezzanine.MezzSpec | None = None
    blur: list[BlurTrack] = field(default_factory=list)  # burned into the mezzanine (M8)
    blur_track_ids: list[int] = field(default_factory=list)


@dataclass
class SpeakerRow:
    asset_id: int
    speaker: str  # "" = no diarization label
    lines: int
    first_t: float
    sample: str
    person_id: int | None
    mapped: bool  # a row exists (person_id None + mapped = leave out of captions)


@dataclass
class Export:
    case: Case
    doc: dict[str, Any]
    checks: list[Check]
    sources: list[SourcePlan]
    flags_confirmed: list[int]
    flags_rejected: list[int]
    speaker_map: dict[str, dict[str, str | None]]
    edit: EditBuild = field(default_factory=lambda: EditBuild(None))
    caption_refs: list[tuple[int, int, float, float]] = field(default_factory=list)

    @property
    def blockers(self) -> list[Check]:
        return [c for c in self.checks if c.level == "blocker"]

    @property
    def warnings(self) -> list[Check]:
        return [c for c in self.checks if c.level == "warning"]


# --- small helpers ---------------------------------------------------------------------------


def person_id(p: CasePerson | int) -> str:
    return f"p{p if isinstance(p, int) else p.id}"


def screen_kind(a: Asset) -> str | None:
    if a.screen_kind:
        return a.screen_kind
    return a.kind if a.kind in {k.value for k in SourceKind} else None


def source_id(a: Asset, kind: str | None = None) -> str:
    return f"{kind or screen_kind(a) or a.kind}-{a.id}"


def _media_spec(a: Asset, kind: str | None) -> mezzanine.MezzSpec | None:
    meta = a.meta or {}
    probe = meta.get("probe") or {}
    if kind in DOCUMENT_KINDS or not meta.get("media"):
        return None
    has_v, has_a = bool(probe.get("has_video")), bool(probe.get("has_audio"))
    if not (has_v or has_a):
        return None
    a0 = float(probe.get("audio_start_s") or 0.0)
    return mezzanine.MezzSpec(
        has_video=has_v,
        has_audio=has_a,
        audio_start_s=a0,
        width=probe.get("width"),
        height=probe.get("height"),
    )


def _window(f: Flag) -> FlagWindow:
    raw = (f.payload or {}).get("raw")
    core = None
    if isinstance(raw, list) and len(raw) == 2:
        try:
            core = (float(raw[0]), float(raw[1]))
        except (TypeError, ValueError):
            core = None
    return FlagWindow(f.id, f.kind, f.t_start, f.t_end, core)


def _r(t: float) -> float:
    return round(t, 3)


def schema_text() -> str:
    return resources.files("casefile.export").joinpath("casefile.schema.json").read_text()


def validator() -> Draft202012Validator:
    return Draft202012Validator(json.loads(schema_text()))


def speakers(s: Session, case: Case) -> list[SpeakerRow]:
    """Every (asset, diarization label) with its line count, a sample and its mapping."""
    maps = {
        (m.asset_id, m.speaker): m
        for m in s.scalars(
            select(SpeakerMap)
            .join(Asset, Asset.id == SpeakerMap.asset_id)
            .where(Asset.case_id == case.id)
        )
    }
    rows: dict[tuple[int, str], SpeakerRow] = {}
    segs = s.scalars(
        select(TranscriptSegment)
        .join(Asset, Asset.id == TranscriptSegment.asset_id)
        .where(Asset.case_id == case.id)
        .order_by(TranscriptSegment.asset_id, TranscriptSegment.t_start)
    )
    for g in segs:
        key = (g.asset_id, g.speaker or "")
        row = rows.get(key)
        if row is None:
            m = maps.get(key)
            rows[key] = SpeakerRow(
                g.asset_id,
                key[1],
                1,
                g.t_start,
                g.text.strip(),
                m.person_id if m else None,
                m is not None,
            )
        else:
            row.lines += 1
            if len(row.sample) < 60 and len(g.text.strip()) > len(row.sample):
                row.sample, row.first_t = g.text.strip(), g.t_start
    return sorted(rows.values(), key=lambda r: (r.asset_id, -r.lines, r.speaker))


def _agency_name(s: Session, case: Case, assets: list[Asset]) -> str | None:
    by_req = Counter(a.request_id for a in assets if a.request_id)
    reqs = {
        r.id: r for r in s.scalars(select(RecordsRequest).where(RecordsRequest.case_id == case.id))
    }
    for rid, _ in by_req.most_common():
        if rid in reqs:
            return reqs[rid].agency.name
    if reqs:
        return reqs[min(reqs)].agency.name
    return None


# --- build -----------------------------------------------------------------------------------


def build(s: Session, case: Case) -> Export:
    checks: list[Check] = []

    def block(area: str, msg: str, asset_id: int | None = None) -> None:
        checks.append(Check("blocker", area, msg, asset_id))

    def warn(area: str, msg: str, asset_id: int | None = None) -> None:
        checks.append(Check("warning", area, msg, asset_id))

    assets = list(s.scalars(select(Asset).where(Asset.case_id == case.id).order_by(Asset.id)))
    people = {p.id: p for p in s.scalars(select(CasePerson).where(CasePerson.case_id == case.id))}
    offsets = {
        o.asset_id: o for o in s.scalars(select(SyncOffset).where(SyncOffset.case_id == case.id))
    }
    if not assets:
        block("sources", "no footage or records on this case yet")

    # --- incident ----------------------------------------------------------------------------
    tz: ZoneInfo | None = None
    if not case.timezone:
        block("incident", "timezone is not set")
    else:
        try:
            tz = ZoneInfo(case.timezone)
        except (ZoneInfoNotFoundError, ValueError):
            block("incident", f"unknown timezone {case.timezone!r} (use an IANA name)")
    missing = [
        n
        for n, v in (
            ("incident type", case.incident_type),
            ("city", case.city),
            ("county", case.county),
            ("latitude", case.lat),
            ("longitude", case.lon),
        )
        if v is None or v == ""
    ]
    if missing:
        block("incident", "missing " + ", ".join(missing))
    if case.state.upper() not in STATES:
        block("incident", f"unknown state {case.state!r}")
    agency = (case.agency_label or "").strip() or _agency_name(s, case, assets)
    if not agency:
        block("incident", "no agency: set the agency shown on screen (no records requests)")

    # --- clock ---------------------------------------------------------------------------------
    kinds = {a.id: screen_kind(a) for a in assets}
    for a in assets:
        if kinds[a.id] is None:
            block("sources", f"A-{a.id} is kind {a.kind!r}: choose what it is on screen", a.id)
    inputs = []
    for a in assets:
        o = offsets.get(a.id)
        inputs.append(
            ClockInput(
                a.id,
                a.recorded_at,
                SyncInfo(o.ref_asset_id, o.offset_s, o.confident, o.method) if o else None,
                document=_media_spec(a, kinds[a.id]) is None,
            )
        )
    anchor = (
        (case.t0_anchor_asset_id, case.t0_anchor_s or 0.0)
        if case.t0_anchor_asset_id is not None
        else None
    )
    placements, issues = place(case.incident_t0, anchor, inputs)
    for i in issues:
        (block if i.blocker else warn)(
            "incident" if i.asset_id is None else "sources", i.message, i.asset_id
        )

    # --- flags ---------------------------------------------------------------------------------
    flags_by_asset: dict[int, list[Flag]] = defaultdict(list)
    for f in s.scalars(
        select(Flag).join(Asset, Asset.id == Flag.asset_id).where(Asset.case_id == case.id)
    ):
        flags_by_asset[f.asset_id].append(f)
    confirmed_ids: list[int] = []
    rejected_ids: list[int] = []
    windows_by_asset: dict[int, list[FlagWindow]] = {}
    for a in assets:
        fl = flags_by_asset.get(a.id, [])
        pending = [f for f in fl if f.status == FlagStatus.SUGGESTED]
        if pending:
            block("flags", f"A-{a.id}: {len(pending)} flags still to review", a.id)
        rejected_ids += [f.id for f in fl if f.status == FlagStatus.REJECTED]
        conf = [f for f in fl if f.status == FlagStatus.CONFIRMED and f.kind in AUDIO_KINDS]
        confirmed_ids += [f.id for f in conf]
        windows_by_asset[a.id] = [_window(f) for f in conf]

    # --- sources -------------------------------------------------------------------------------
    plans: list[SourcePlan] = []
    for a in assets:
        k = kinds[a.id]
        spec = _media_spec(a, k)
        plan = SourcePlan(a, source_id(a, k), k or a.kind, placements.get(a.id), media=spec)
        plan.mutes = mute_windows(windows_by_asset.get(a.id, []))
        if spec and spec.has_video:
            for msg in redact_review.blockers(s, a):
                block("redaction", msg, a.id)
            blur_rows = [t for t in redact_review.tracks(s, a) if t.status == RedactionStatus.BLUR]
            plan.blur = redact_review.blur_tracks(s, a)
            plan.blur_track_ids = [t.id for t in blur_rows]
        if a.person_id is not None and a.person_id not in people:
            block("sources", f"A-{a.id}: wearer is not a person on this case", a.id)
        plans.append(plan)
    plan_by_asset = {p.asset.id: p for p in plans}

    # --- transcript ----------------------------------------------------------------------------
    maps = {
        (m.asset_id, m.speaker): m.person_id
        for m in s.scalars(
            select(SpeakerMap)
            .join(Asset, Asset.id == SpeakerMap.asset_id)
            .where(Asset.case_id == case.id)
        )
    }
    used_people: set[int] = {
        a.person_id for a in assets if a.person_id is not None and a.person_id in people
    }
    transcript: list[dict[str, Any]] = []
    unmapped: Counter[tuple[int, str]] = Counter()
    hit_flags: set[int] = set()
    caption_flag_overlap: dict[int, bool] = {}
    for a in assets:
        plan = plan_by_asset[a.id]
        segs = list(
            s.scalars(
                select(TranscriptSegment)
                .where(TranscriptSegment.asset_id == a.id)
                .order_by(TranscriptSegment.t_start, TranscriptSegment.id)
            )
        )
        wins = windows_by_asset.get(a.id, [])
        for g in segs:
            for f in wins:
                if f.pii and f.t0 < g.t_end and f.t1 > g.t_start:
                    caption_flag_overlap.setdefault(f.id, True)
            key = (a.id, g.speaker or "")
            if key not in maps:
                unmapped[key] += 1
                continue
            pid = maps[key]
            if pid is None:  # mapped to "leave out of captions"
                continue
            cap = caption(
                g.text, g.words or [], [f for f in wins if f.t0 < g.t_end and f.t1 > g.t_start]
            )
            hit_flags |= cap.hit
            if not cap.text.strip() or plan.placement is None:
                continue
            used_people.add(pid)
            off = plan.placement.offset
            transcript.append(
                {
                    "t": _r(g.t_start + off),
                    "end": _r(g.t_end + off),
                    "speakerId": person_id(pid),
                    "text": cap.text,
                    "sourceId": plan.source_id,
                    "muted": [list(r) for r in cap.muted],
                    "_ref": (a.id, g.id, g.t_start, g.t_end),
                }
            )
    for (aid, spk), n in sorted(unmapped.items()):
        who = spk or "(no speaker label)"
        block("speakers", f"A-{aid}: speaker {who} ({n} lines) is not mapped to a person", aid)
    for fid in caption_flag_overlap:
        if fid not in hit_flags:
            block(
                "flags",
                f"F-{fid}: confirmed PII region does not line up with any transcribed word, so "
                "the caption text cannot be scrubbed. Narrow the region to the words or fix the "
                "transcript",
            )
    transcript.sort(key=lambda x: (x["t"], x["sourceId"]))
    # (asset id, segment id, asset t_start, t_end) per caption line, for narration citations
    caption_refs = [x.pop("_ref") for x in transcript]

    # --- people ----------------------------------------------------------------------------------
    out_people: list[dict[str, Any]] = []
    for pid in sorted(used_people):
        p = people[pid]
        if not (p.label and p.label.strip()) or not p.screen_role:
            block(
                "people",
                f"{p.name} ({p.role}) appears in the export but has no on-screen label/role",
            )
            continue
        d: dict[str, Any] = {"id": person_id(p), "label": p.label.strip(), "role": p.screen_role}
        if p.unit:
            d["unit"] = p.unit
        if p.age is not None and p.publicly_charged:
            d["age"] = p.age  # style guide: age is reported for charged adults only
        out_people.append(d)

    # --- sources (doc) ----------------------------------------------------------------------------
    out_sources: list[dict[str, Any]] = []
    kind_counts = Counter(p.kind for p in plans)
    kind_seen: Counter[str] = Counter()
    for p in plans:
        a = p.asset
        kind_seen[p.kind] += 1
        wearer = people.get(a.person_id) if a.person_id else None
        label = KIND_LABEL.get(p.kind, p.kind)
        if wearer and wearer.label:
            badge = f"{wearer.label.strip()} · {label}"
        else:
            badge = label + (f" {kind_seen[p.kind]}" if kind_counts[p.kind] > 1 else "")
        d = {"id": p.source_id, "kind": p.kind, "badge": badge}
        if wearer:
            d["personId"] = person_id(wearer)
        d["offset"] = _r(p.placement.offset) if p.placement else 0.0
        out_sources.append(d)

    # --- mutes --------------------------------------------------------------------------------
    out_mutes = [
        {
            "t": _r(w.t0 + p.placement.offset),
            "end": _r(w.t1 + p.placement.offset),
            "sourceId": p.source_id,
            "kind": w.kind,
        }
        for p in plans
        if p.placement is not None
        for w in p.mutes
    ]
    out_mutes.sort(key=lambda m: (m["t"], m["sourceId"]))

    # --- timeline ------------------------------------------------------------------------------
    out_timeline: list[dict[str, Any]] = []
    for e in s.scalars(select(CaseEvent).where(CaseEvent.case_id == case.id)):
        d: dict[str, Any] = {"act": e.act, "title": e.title}
        if e.detail:
            d["detail"] = e.detail
        if e.asset_id is not None and e.t_asset is not None:
            p = plan_by_asset.get(e.asset_id)
            if p is None or p.placement is None:
                continue
            d["t"] = _r(e.t_asset + p.placement.offset)
            d["sourceId"] = p.source_id
        elif e.at is not None and case.incident_t0 is not None:
            d["t"] = _r((e.at - case.incident_t0).total_seconds())
        else:
            continue
        out_timeline.append(d)
    out_timeline.sort(key=lambda d: d["t"])
    if not out_timeline:
        warn("timeline", "no timeline events: the chapter line and act starts will be empty")
    warn("data", f"not tracked in casefile yet: {NOT_YET} (those overlays will have no data)")

    # --- cut list (M7) ---------------------------------------------------------------------------
    advisory = [a.strip() for a in (case.advisory or []) if a and a.strip()]
    eb = build_edit(
        s,
        case,
        sources={
            p.asset.id: (
                p.source_id,
                p.placement.offset if p.placement else None,
                p.asset.duration_s,
                bool(p.media and p.media.has_video),
            )
            for p in plans
        },
        advisory=advisory,
    )
    for c in eb.checks:
        (block if c.level == "blocker" else warn)("cut", c.message)

    # --- privacy: real names never on screen ---------------------------------------------------
    on_screen: list[tuple[str, str]] = [("title", case.title), ("type", case.incident_type or "")]
    on_screen += [(f"label of {d['id']}", d["label"]) for d in out_people]
    on_screen += [(f"unit of {d['id']}", d.get("unit", "")) for d in out_people]
    on_screen += [(f"badge of {d['id']}", d["badge"]) for d in out_sources]
    on_screen += [
        (f"timeline '{d['title']}'", d["title"] + " " + d.get("detail", "")) for d in out_timeline
    ]
    on_screen += [("advisory", a) for a in advisory]
    on_screen += [("narration", t) for t in eb.narration_text]
    for p in people.values():
        if p.publicly_charged:
            continue
        toks = name_tokens(p.name, NOT_NAMES)
        for where, text in on_screen:
            for t in find_names(text, toks):
                block(
                    "people",
                    f"{where} contains {t!r}, part of the real name of a {p.role} "
                    "who is not publicly charged",
                )
        if p.role == PersonRole.OFFICER:
            continue  # officers' names in speech are not auto-flagged either (M4)
        for line in transcript:
            for t in find_names(line["text"], toks):
                warn(
                    "flags",
                    f"caption at {line['t']:.1f}s ({line['sourceId']}) contains {t!r}, part of "
                    f"the name of a {p.role}: flag it on the review page if it should go",
                )

    st = case.state.upper()
    t0_iso = (
        case.incident_t0.astimezone(tz).isoformat()
        if case.incident_t0 is not None and tz is not None
        else ""
    )
    doc: dict[str, Any] = {
        "$schema": "./casefile.schema.json",
        "id": case.slug,
        "fictional": bool(case.fictional),
        "incident": {
            "title": case.title,
            "type": case.incident_type or "",
            "t0": t0_iso,
            "timezone": case.timezone or "",
            "location": {
                "city": case.city or "",
                "county": case.county or "",
                "state": STATES.get(st, st),
                "stateAbbr": st,
                "lat": case.lat if case.lat is not None else 0.0,
                "lng": case.lon if case.lon is not None else 0.0,
            },
            "agency": agency or "",
        },
        "advisory": advisory,
        "people": out_people,
        "sources": out_sources,
        "timeline": out_timeline,
        "transcript": transcript,
        "mutes": out_mutes,
    }
    smap: dict[str, dict[str, str | None]] = defaultdict(dict)
    for (aid, spk), pid in maps.items():
        if aid in plan_by_asset:
            smap[plan_by_asset[aid].source_id][spk] = person_id(pid) if pid else None
    return Export(
        case,
        doc,
        _dedupe(checks),
        plans,
        sorted(confirmed_ids),
        sorted(rejected_ids),
        dict(smap),
        eb,
        caption_refs,
    )


def _dedupe(checks: list[Check]) -> list[Check]:
    seen: set[tuple[str, str]] = set()
    out = []
    for c in checks:
        if (c.level, c.message) not in seen:
            seen.add((c.level, c.message))
            out.append(c)
    return sorted(out, key=lambda c: c.level != "blocker")


# --- write -----------------------------------------------------------------------------------


def default_out(settings: Settings, case: Case) -> Path:
    return Path(settings.data_dir) / "exports" / case.slug


def _write_json(path: Path, data: Any) -> None:
    tmp = path.with_name(path.name + ".part")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    tmp.replace(path)


def _place_file(src: Path, dst: Path) -> None:
    """Hard link (same disk) or copy the cached mezzanine into the bundle."""
    if dst.exists() or dst.is_symlink():
        dst.unlink()
    try:
        os.link(src, dst)
    except OSError:
        shutil.copyfile(src, dst)


def _cached_sha(path: Path) -> str:
    side = path.with_name(path.name + ".sha256")
    if side.exists() and side.stat().st_mtime >= path.stat().st_mtime:
        return side.read_text().strip()
    h = sha256_file(path)
    side.write_text(h + "\n")
    return h


def cache_dir(settings: Settings) -> Path:
    return Path(settings.data_dir) / "media" / "mezzanine"


def cache_names(exp: Export) -> set[str]:
    """Cached mezzanine file names this case would use now."""
    return {
        f"{mezzanine.cache_key(p.asset.sha256, p.media, p.mutes, p.blur)}{p.media.ext}"
        for p in exp.sources
        if p.media is not None
    }


def write(
    exp: Export,
    out: Path,
    settings: Settings,
    *,
    operator: str,
    encode: bool = True,
    progress: Callable[[str], None] | None = None,
) -> Path:
    """Write the bundle. Mezzanines are cached by (source, mute set); with encode=False only
    cached ones are placed and the rest are listed as missing. A media file whose mutes no
    longer match is always removed, never left behind."""
    if exp.blockers:
        raise ExportError(f"{len(exp.blockers)} blockers: fix them first (casefile export check)")
    errors = sorted(validator().iter_errors(exp.doc), key=lambda e: list(e.path))
    if errors:
        e = errors[0]
        where = "/".join(str(p) for p in e.path) or "(root)"
        raise ExportError(f"case.json fails the schema at {where}: {e.message}")

    if exp.edit.doc is not None:
        errors = sorted(edit_validator().iter_errors(exp.edit.doc), key=lambda e: list(e.path))
        if errors:
            e = errors[0]
            where = "/".join(str(p) for p in e.path) or "(root)"
            raise ExportError(f"edit.json fails the schema at {where}: {e.message}")

    out.mkdir(parents=True, exist_ok=True)
    mdir = out / "media"
    cache = cache_dir(settings)
    src_rows: list[dict[str, Any]] = []
    media_map: dict[str, str] = {}
    keep: set[str] = set()
    missing: list[str] = []
    for p in exp.sources:
        row: dict[str, Any] = {
            "sourceId": p.source_id,
            "asset_id": p.asset.id,
            "asset_sha256": p.asset.sha256,
            "offset": _r(p.placement.offset) if p.placement else None,
            "offset_basis": p.placement.basis if p.placement else None,
            "precise": p.placement.precise if p.placement else None,
            "mutes_applied": len(p.mutes),
            "redaction": None
            if p.media is None or not p.media.has_video
            else {
                "blur_tracks": p.blur_track_ids,
                "recipe": BURN_RECIPE if p.blur else None,
                "signoff": {
                    k: (p.asset.redaction_signoff or {}).get(k) for k in ("by", "at", "digest")
                },
                "run": redact_review.run_info(p.asset),
            },
        }
        if p.media is not None:
            key = mezzanine.cache_key(p.asset.sha256, p.media, p.mutes, p.blur)
            cached = cache / f"{key}{p.media.ext}"
            if not cached.exists() and not encode:
                missing.append(p.source_id)
                src_rows.append(row)
                continue
            if not cached.exists():
                if progress:
                    progress(
                        f"encoding {p.source_id} ({len(p.mutes)} mutes, {len(p.blur)} blur tracks)…"
                    )
                from casefile.media.prep import original_path

                pg = progress
                mezzanine.make(
                    original_path(p.asset),
                    cached,
                    p.media,
                    p.mutes,
                    p.blur,
                    progress=(lambda t, sid=p.source_id, pg=pg: pg(f"  {sid}: {t:.0f} s"))
                    if pg
                    else None,
                )
            name = f"{p.source_id}{p.media.ext}"
            mdir.mkdir(exist_ok=True)
            _place_file(cached, mdir / name)
            keep.add(name)
            rel = f"media/{name}"
            media_map[p.source_id] = rel
            row.update(
                file=rel,
                file_sha256=_cached_sha(cached),
                recipe=mezzanine.RECIPE,
                fps=p.media.fps if p.media.has_video else None,
            )
        src_rows.append(row)
    if mdir.exists():
        for f in mdir.iterdir():
            if f.name not in keep:
                f.unlink()

    ndir = out / "narration"
    narration_rows: list[dict[str, Any]] = []
    keep_n: set[str] = set()
    for rel, src in sorted(exp.edit.narration_audio.items()):
        ndir.mkdir(exist_ok=True)
        _place_file(src, out / rel)
        keep_n.add(Path(rel).name)
        narration_rows.append({"file": rel, "sha256": _cached_sha(src)})
    if ndir.exists():
        for f in ndir.iterdir():
            if f.name not in keep_n:
                f.unlink()
    edit_path = out / "edit.json"
    if exp.edit.doc is not None:
        (out / "edit.schema.json").write_text(edit_schema_text())
        _write_json(edit_path, exp.edit.doc)
    elif edit_path.exists():
        edit_path.unlink()

    schema = schema_text()
    (out / "casefile.schema.json").write_text(schema)
    _write_json(out / "case.json", exp.doc)
    manifest = {
        "format": FORMAT,
        "case": exp.case.slug,
        "exported_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "exported_by": operator,
        "casefile_version": metadata.version("casefile"),
        "schema_sha256": hashlib.sha256(schema.encode()).hexdigest(),
        "case_sha256": sha256_file(out / "case.json"),
        "media": media_map,
        "media_missing": missing,
        "sources": src_rows,
        "flags": {"confirmed": exp.flags_confirmed, "rejected": exp.flags_rejected},
        "speaker_map": exp.speaker_map,
        "edit": None
        if exp.edit.doc is None
        else {
            "shots": len(exp.edit.doc["shots"]),
            "narration": len(exp.edit.doc["narration"]),
            "drafts": exp.edit.drafts,
            "unvoiced": exp.edit.unvoiced,
            "edit_sha256": sha256_file(edit_path),
            "narration_files": narration_rows,
        },
        "warnings": [c.message for c in exp.warnings],
    }
    _write_json(out / "manifest.json", manifest)
    return out
