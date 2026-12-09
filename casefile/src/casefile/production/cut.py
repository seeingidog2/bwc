"""Cut list (M7): ordered shots for the Episode composition, and narration placed on them.

Writes go through these functions (web UI and tests); they raise ValueError with a message
meant for a person. Footage shots keep their times in the active asset's own clock.
"""

from __future__ import annotations

import hashlib
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from casefile.enums import ActorKind, CardKind, Layout, ShotKind
from casefile.models import Asset, Case, CutShot, ScriptCitation, ScriptDraft

LAYOUT_COUNT: dict[str, tuple[int, int]] = {
    Layout.SINGLE: (1, 1),
    Layout.SPLIT: (2, 2),
    Layout.PIP: (2, 2),
    Layout.GRID: (3, 4),
}
MAX_NARRATION_WORDS = 120


def text_sha(text: str) -> str:
    return hashlib.sha256(text.strip().encode()).hexdigest()


def shots(s: Session, case: Case) -> list[CutShot]:
    return list(
        s.scalars(
            select(CutShot).where(CutShot.case_id == case.id).order_by(CutShot.position, CutShot.id)
        )
    )


def _next_position(s: Session, case: Case) -> int:
    cur = s.scalar(select(func.max(CutShot.position)).where(CutShot.case_id == case.id))
    return (cur or 0) + 1


def _check_footage(
    case: Case, active: Asset, shown: list[Asset], t_in: float, t_out: float, layout: str
) -> None:
    lo, hi = LAYOUT_COUNT[Layout(layout)]
    if not lo <= len(shown) <= hi:
        need = str(lo) if lo == hi else f"{lo}-{hi}"
        raise ValueError(f"layout {layout} shows {need} files; {len(shown)} chosen")
    if active.id not in {a.id for a in shown}:
        raise ValueError("the active file (whose sound plays) must be one of the files shown")
    if len({a.id for a in shown}) != len(shown):
        raise ValueError("a file is listed twice")
    for a in shown:
        if a.case_id != case.id:
            raise ValueError(f"A-{a.id} is not a file of this case")
        if not ((a.meta or {}).get("probe") or {}).get("has_video"):
            raise ValueError(f"A-{a.id} has no picture to show")
    if not t_out > t_in:
        raise ValueError("out must be after in")
    if t_in < 0 or (active.duration_s is not None and t_out > active.duration_s + 0.05):
        raise ValueError(
            f"A-{active.id} runs 0 to {active.duration_s:.1f} s; the shot is outside it"
        )


def add_footage(
    s: Session,
    case: Case,
    *,
    active: Asset,
    t_in: float,
    t_out: float,
    shown: list[Asset] | None = None,
    layout: str = Layout.SINGLE,
    captions: bool = True,
    location: str | None = None,
    jump_note: str | None = None,
    by: str,
    position: int | None = None,
) -> CutShot:
    shown = shown or [active]
    _check_footage(case, active, shown, t_in, t_out, layout)
    if position is not None:
        _make_room(s, case, position)
    shot = CutShot(
        case_id=case.id,
        position=position or _next_position(s, case),
        kind=ShotKind.FOOTAGE,
        active_asset_id=active.id,
        t_in=round(t_in, 3),
        t_out=round(t_out, 3),
        asset_ids=[a.id for a in shown],
        layout=Layout(layout).value,
        captions=captions,
        location=location,
        jump_note=jump_note,
        created_by=by,
    )
    s.add(shot)
    s.flush()
    return shot


def update_footage(
    s: Session,
    shot: CutShot,
    *,
    active: Asset,
    t_in: float,
    t_out: float,
    shown: list[Asset],
    layout: str,
    captions: bool,
    location: str | None,
    jump_note: str | None,
) -> None:
    case = s.get(Case, shot.case_id)
    assert case is not None
    if shot.kind != ShotKind.FOOTAGE:
        raise ValueError("not a footage shot")
    _check_footage(case, active, shown, t_in, t_out, layout)
    shot.active_asset_id = active.id
    shot.t_in, shot.t_out = round(t_in, 3), round(t_out, 3)
    shot.asset_ids = [a.id for a in shown]
    shot.layout, shot.captions = Layout(layout).value, captions
    shot.location, shot.jump_note = location, jump_note
    s.flush()


def add_card(
    s: Session, case: Case, card: str, duration_s: float, *, by: str, position: int | None = None
) -> CutShot:
    if not 1 <= duration_s <= 30:
        raise ValueError("a card lasts 1 to 30 s")
    if position is not None:
        _make_room(s, case, position)
    shot = CutShot(
        case_id=case.id,
        position=position or _next_position(s, case),
        kind=ShotKind.CARD,
        card=CardKind(card).value,
        duration_s=duration_s,
        asset_ids=[],
        created_by=by,
    )
    s.add(shot)
    s.flush()
    return shot


def _make_room(s: Session, case: Case, position: int) -> None:
    for sh in shots(s, case):
        if sh.position >= position:
            sh.position += 1
    s.flush()


def renumber(s: Session, case: Case) -> None:
    for i, sh in enumerate(shots(s, case), 1):
        sh.position = i
    s.flush()


def move(s: Session, shot: CutShot, delta: int) -> None:
    case = s.get(Case, shot.case_id)
    assert case is not None
    renumber(s, case)
    order = shots(s, case)
    i = next(k for k, x in enumerate(order) if x.id == shot.id)
    j = max(0, min(len(order) - 1, i + delta))
    order.insert(j, order.pop(i))
    for k, x in enumerate(order, 1):
        x.position = k
    s.flush()


def delete(s: Session, shot: CutShot) -> int:
    """Delete a shot. Its narration is kept (unplaced), never lost: it may hold a paid take."""
    case = s.get(Case, shot.case_id)
    assert case is not None
    kept = 0
    for d in s.scalars(select(ScriptDraft).where(ScriptDraft.shot_id == shot.id)):
        d.shot_id = None
        kept += 1
    s.delete(shot)
    s.flush()
    renumber(s, case)
    return kept


def shot_length(shot: CutShot) -> float:
    if shot.kind == ShotKind.CARD:
        return float(shot.duration_s or 0.0)
    return float((shot.t_out or 0.0) - (shot.t_in or 0.0))


# --- narration ---------------------------------------------------------------------------------


def _clean_text(text: str) -> str:
    text = " ".join(text.split())
    if not text:
        raise ValueError("narration text is empty")
    if len(text.split()) > MAX_NARRATION_WORDS:
        raise ValueError(f"keep a narration block under {MAX_NARRATION_WORDS} words; split it")
    return text


def add_narration(
    s: Session,
    case: Case,
    shot: CutShot | None,
    text: str,
    at_s: float,
    *,
    author: ActorKind = ActorKind.HUMAN,
    model: str | None = None,
    llm_meta: dict | None = None,
) -> ScriptDraft:
    if at_s < 0:
        raise ValueError("narration starts at 0 s or later into its shot")
    d = ScriptDraft(
        case_id=case.id,
        author=author,
        model=model,
        body=_clean_text(text),
        is_draft=True,
        shot_id=shot.id if shot else None,
        at_s=round(at_s, 2),
        llm_meta=llm_meta or {},
    )
    s.add(d)
    s.flush()
    return d


def edit_narration(
    s: Session, d: ScriptDraft, *, text: str, at_s: float, shot: CutShot | None
) -> bool:
    """Returns True if the text changed (then it is a draft again and its voice take is gone)."""
    new = _clean_text(text)
    if at_s < 0:
        raise ValueError("narration starts at 0 s or later into its shot")
    changed = new != d.body
    if changed:
        d.body = new
        d.version += 1
        d.is_draft = True
        d.approved_by = d.approved_at = None
        d.tts = None
    d.at_s = round(at_s, 2)
    d.shot_id = shot.id if shot else None
    s.flush()
    return changed


def approve_narration(s: Session, d: ScriptDraft, *, by: str, now: datetime) -> None:
    """A human has read the text against its sources. LLM text needs citations to approve."""
    if d.author == ActorKind.LLM:
        n = s.scalar(select(func.count()).where(ScriptCitation.draft_id == d.id)) or 0
        if not n:
            raise ValueError("LLM narration without source links cannot be approved")
    d.is_draft = False
    d.approved_by, d.approved_at = by, now
    s.flush()


def unapprove_narration(s: Session, d: ScriptDraft) -> None:
    d.is_draft = True
    d.approved_by = d.approved_at = None
    s.flush()


def voiced(d: ScriptDraft) -> bool:
    """The stored take matches the current text."""
    return bool(d.tts and d.tts.get("text_sha256") == text_sha(d.body))
