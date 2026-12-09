"""Cut list → edit.json for the Episode composition (../style-guide src/schema/edit.ts).

Shots go to incident time through the same source placements as case.json, so the edit and
the case file cannot disagree. Narration carries its draft flag, author and citations; the
render watermarks drafts and a final render refuses them.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from casefile.enums import ActorKind, CardKind, CitationKind, ShotKind
from casefile.models import Case, CutShot, ScriptCitation, ScriptDraft
from casefile.production.cut import LAYOUT_COUNT, shot_length, shots, voiced
from casefile.timefmt import fmt_ts


@dataclass
class EditCheck:
    level: str  # blocker | warning
    message: str


@dataclass
class EditBuild:
    doc: dict[str, Any] | None
    checks: list[EditCheck] = field(default_factory=list)
    narration_audio: dict[str, Path] = field(default_factory=dict)  # bundle-relative → file
    narration_text: list[str] = field(default_factory=list)  # on screen as captions
    drafts: int = 0
    unvoiced: int = 0


def edit_schema_text() -> str:
    return resources.files("casefile.export").joinpath("edit.schema.json").read_text()


def edit_validator() -> Draft202012Validator:
    return Draft202012Validator(json.loads(edit_schema_text()))


def shot_id(shot: CutShot) -> str:
    return f"s{shot.id}"


def narration_id(d: ScriptDraft) -> str:
    return f"n{d.id}"


def _citation(c: ScriptCitation, badge: dict[int, str]) -> dict[str, str]:
    """Labels name sources by their on-screen badge, never by file name or quote."""
    if c.kind in (CitationKind.TRANSCRIPT, CitationKind.ASSET_TIME) and c.asset_id is not None:
        label = f"{badge.get(c.asset_id, f'A-{c.asset_id}')} {fmt_ts(c.t_start)}"
        ref = f"segment:{c.segment_id}" if c.segment_id else f"asset:{c.asset_id}@{c.t_start}"
    elif c.kind == CitationKind.REPORT_PAGE:
        label = f"{badge.get(c.asset_id or 0, f'A-{c.asset_id}')} p. {c.page}"
        ref = f"asset:{c.asset_id}#p{c.page}"
    else:
        label, ref = (c.url or "source"), (c.url or "")
    return {"label": label, "ref": ref}


def build_edit(
    s: Session,
    case: Case,
    *,
    sources: dict[int, tuple[str, float | None, float | None, bool]],
    advisory: list[str],
) -> EditBuild:
    """sources: asset id → (sourceId, offset or None if unplaced, duration, has_video)."""
    out = EditBuild(None)
    cut = shots(s, case)
    drafts = list(
        s.scalars(
            select(ScriptDraft).where(ScriptDraft.case_id == case.id).order_by(ScriptDraft.id)
        )
    )
    if not cut:
        if any(d.shot_id is None for d in drafts):
            out.checks.append(EditCheck("warning", "narration exists but there is no cut yet"))
        return out

    def block(msg: str) -> None:
        out.checks.append(EditCheck("blocker", msg))

    def warn(msg: str) -> None:
        out.checks.append(EditCheck("warning", msg))

    shots_doc: list[dict[str, Any]] = []
    lengths: dict[int, float] = {}
    for i, sh in enumerate(cut, 1):
        name = f"shot {i}"
        lengths[sh.id] = shot_length(sh)
        if sh.kind == ShotKind.CARD:
            if sh.card == CardKind.ADVISORY and not advisory:
                block(
                    f"{name}: advisory card, but the case has no advisory items (Production page)"
                )
            if sh.card == CardKind.OUTCOME:
                block(f"{name}: outcome card, but outcomes are not tracked in casefile yet")
            shots_doc.append(
                {"id": shot_id(sh), "kind": "card", "card": sh.card, "duration": sh.duration_s}
            )
            continue
        assert sh.active_asset_id is not None and sh.t_in is not None and sh.t_out is not None
        act = sources.get(sh.active_asset_id)
        if act is None or act[1] is None:
            block(f"{name}: its file A-{sh.active_asset_id} is not on the incident clock")
            continue
        off = act[1]
        t_in, t_out = sh.t_in + off, sh.t_out + off
        ids: list[str] = []
        for aid in sh.asset_ids:
            src = sources.get(aid)
            if src is None or src[1] is None:
                block(f"{name}: A-{aid} is not on the incident clock")
                continue
            sid, o, dur, has_video = src
            assert o is not None
            if not has_video:
                block(f"{name}: A-{aid} has no picture")
            if dur is not None and (t_in < o - 0.05 or t_out > o + dur + 0.05):
                block(
                    f"{name}: A-{aid} only covers {fmt_ts(o)} to {fmt_ts(o + dur)} on the incident "
                    f"clock; the shot is {fmt_ts(t_in)} to {fmt_ts(t_out)}"
                )
            ids.append(sid)
        lo, hi = LAYOUT_COUNT[sh.layout]
        if not lo <= len(ids) <= hi:
            block(f"{name}: layout {sh.layout} with {len(ids)} files")
        d: dict[str, Any] = {
            "id": shot_id(sh),
            "kind": "footage",
            "in": round(t_in, 3),
            "out": round(t_out, 3),
            "sources": ids,
            "layout": sh.layout,
            "active": act[0],
            "captions": sh.captions,
        }
        if sh.location is not None:
            d["location"] = sh.location
        if sh.jump_note:
            d["jumpNote"] = sh.jump_note
        shots_doc.append(d)

    badge = {aid: v[0] for aid, v in sources.items()}
    narr_doc: list[dict[str, Any]] = []
    unplaced = 0
    for dr in drafts:
        if dr.shot_id is None or dr.shot_id not in lengths:
            unplaced += 1
            continue
        cites = list(s.scalars(select(ScriptCitation).where(ScriptCitation.draft_id == dr.id)))
        n: dict[str, Any] = {
            "id": narration_id(dr),
            "shotId": f"s{dr.shot_id}",
            "at": dr.at_s,
            "text": dr.body,
            "draft": dr.is_draft,
            "author": "llm" if dr.author == ActorKind.LLM else "human",
            "citations": [_citation(c, badge) for c in cites],
        }
        out.narration_text.append(dr.body)
        if dr.author == ActorKind.LLM and not cites:
            block(f"narration n{dr.id}: LLM-written text without source links")
        if dr.is_draft:
            out.drafts += 1
        if voiced(dr) and dr.tts and Path(dr.tts["path"]).exists():
            rel = f"narration/{narration_id(dr)}{Path(dr.tts['path']).suffix}"
            n["audio"] = rel
            n["duration"] = dr.tts["duration_s"]
            out.narration_audio[rel] = Path(dr.tts["path"])
            end = dr.at_s + float(dr.tts["duration_s"])
        else:
            out.unvoiced += 1
            end = dr.at_s + len(dr.body.split()) / 155 * 60
        if end > lengths[dr.shot_id] + 0.05:
            warn(f"narration n{dr.id} runs {end - lengths[dr.shot_id]:.1f} s past its shot")
        narr_doc.append(n)
    if unplaced:
        warn(f"{unplaced} narration blocks are not placed on a shot (left out)")
    if out.drafts:
        warn(f"{out.drafts} narration blocks are drafts: renders are watermarked until approved")
    if out.unvoiced:
        warn(f"{out.unvoiced} narration blocks are not voiced yet (captions only)")

    out.doc = {
        "$schema": "./edit.schema.json",
        "caseId": case.slug,
        "fps": 30,
        "shots": shots_doc,
        "narration": narr_doc,
    }
    return out
