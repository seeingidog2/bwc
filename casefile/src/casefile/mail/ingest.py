"""Ingestion pipeline: store → match → classify → verify → apply or queue for review."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from casefile.config import Settings
from casefile.enums import ActorKind, EventKind, InboundStatus, ItemStatus, RecordKind
from casefile.enums import RequestStatus as S
from casefile.lifecycle import (
    TransitionError,
    check_transition,
    set_item_status,
    transition,
    update_fields,
)
from casefile.mail.classify import Classification, ItemOutcome, classify, verify
from casefile.mail.llm import JSONLLM, LLMError
from casefile.mail.match import candidates, deterministic_match
from casefile.mail.message import MailMessage
from casefile.models import InboundEmail, RecordsRequest, RequestEvent


def _safe_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._")[:120] or "attachment"


def store(session: Session, msg: MailMessage, data_dir: Path) -> InboundEmail | None:
    """Persist the email (raw .eml + attachments on disk). None if already stored."""
    if session.execute(
        select(InboundEmail.id).where(InboundEmail.message_id == msg.message_id)
    ).first():
        return None
    inbox = data_dir / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    raw_path = inbox / f"{msg.raw_sha256}.eml"
    raw_path.write_bytes(msg.raw)
    atts = []
    for a in msg.attachments:
        d = inbox / msg.raw_sha256
        d.mkdir(exist_ok=True)
        p = d / _safe_name(a.filename)
        p.write_bytes(a.data)
        atts.append({"filename": a.filename, "content_type": a.content_type,
                     "bytes": len(a.data), "sha256": a.sha256, "path": str(p),
                     "has_text": bool(a.text)})  # fmt: skip
    e = InboundEmail(
        source=msg.source, message_id=msg.message_id, thread_id=msg.thread_id,
        raw_sha256=msg.raw_sha256, raw_path=str(raw_path), from_addr=msg.from_addr,
        to_addr=msg.to_addr, subject=msg.subject, received_at=msg.received_at,
        body_text=msg.full_text(), links=msg.links, attachments=atts,
        status=InboundStatus.NEW,
    )  # fmt: skip
    session.add(e)
    session.flush()
    return e


@dataclass
class Facts:
    """What gets written to a request, whether proposed by the LLM or entered by a human."""

    new_status: S | None = None
    fee_amount: Decimal | None = None
    due_date: date | None = None
    portal_ref: str | None = None
    denial_basis: str | None = None
    items: tuple[ItemOutcome, ...] = ()

    @classmethod
    def from_classification(cls, c: Classification) -> Facts:
        return cls(
            new_status=S(c.new_status) if c.new_status else None, fee_amount=c.fee_amount,
            due_date=c.due_date, portal_ref=c.portal_ref, denial_basis=c.denial_basis,
            items=tuple(c.items),
        )  # fmt: skip


def problems_applying(req: RecordsRequest, f: Facts, actor: ActorKind) -> list[str]:
    """Reasons these facts cannot be applied as-is (checked before writing anything)."""
    out = []
    if f.new_status and f.new_status != req.status:
        try:
            check_transition(S(req.status), f.new_status, actor)
        except TransitionError as e:
            out.append(f"cannot apply status: {e}")
    asked = {i.kind for i in req.items}
    extra = [i.kind.value for i in f.items if i.kind.value not in asked]
    if extra:
        out.append(f"email mentions record kinds the request did not ask for: {extra}")
    if f.portal_ref and req.portal_ref and f.portal_ref != req.portal_ref:
        out.append(f"agency ref {f.portal_ref!r} differs from stored {req.portal_ref!r}")
    return out


def _end_of_day(d: date, tz: str) -> datetime:
    return datetime.combine(d, time(23, 59), ZoneInfo(tz))


def apply_facts(
    session: Session, req: RecordsRequest, f: Facts, *, actor: ActorKind,
    actor_name: str | None, confidence: float | None, email: InboundEmail, tz: str,
    now: datetime,
) -> None:  # fmt: skip
    who = {"actor": actor, "actor_name": actor_name, "inbound_email_id": email.id, "now": now}
    if f.new_status and f.new_status != req.status:
        transition(session, req, f.new_status, confidence=confidence,
                   note=f"from email: {email.subject or ''}"[:200], **who)  # type: ignore[arg-type]  # fmt: skip
    fields: dict[str, object] = {}
    if f.fee_amount is not None:
        fields["fee_quoted"] = f.fee_amount.quantize(Decimal("0.01"))
    if f.due_date:
        fields["due_at"] = _end_of_day(f.due_date, tz)
    if f.portal_ref and not req.portal_ref:
        fields["portal_ref"] = f.portal_ref
    if f.denial_basis:
        fields["denial_basis"] = f.denial_basis
    if fields:
        update_fields(session, req, confidence=confidence, **who, **fields)  # type: ignore[arg-type]
    for it in f.items:
        set_item_status(session, req, RecordKind(it.kind), ItemStatus(it.status), **who)  # type: ignore[arg-type]


def _email_event(
    session: Session, req: RecordsRequest, email: InboundEmail, c: Classification | None,
    *, queued: bool, now: datetime,
) -> None:  # fmt: skip
    """The one event every matched email gets, applied or not."""
    session.add(
        RequestEvent(
            request_id=req.id, at=now, kind=EventKind.EMAIL_IN, actor=ActorKind.SYSTEM,
            inbound_email_id=email.id, confidence=email.confidence,
            note=(email.subject or "")[:200],
            payload={
                "from": email.from_addr, "summary": c.summary if c else None,
                "action_needed": c.action_needed if c else None,
                "download_links": c.download_links if c else [],
                "queued_for_review": queued,
            },
        )
    )  # fmt: skip
    session.flush()


def process(
    session: Session, email: InboundEmail, msg: MailMessage, llm: JSONLLM, settings: Settings,
    now: datetime | None = None,
) -> InboundStatus:  # fmt: skip
    now = now or datetime.now(UTC)
    today = now.astimezone(ZoneInfo(settings.timezone)).date()
    det, method = deterministic_match(session, msg)
    cands = candidates(session, msg, now)
    if det and det not in cands:
        cands.insert(0, det)

    try:
        raw, res = classify(llm, msg, cands, today)
    except (LLMError, ValueError) as e:
        email.status = InboundStatus.ERROR
        email.error = str(e)[:2000]
        session.flush()
        return InboundStatus(email.status)

    c, reasons = verify(raw, msg, {r.id for r in cands})
    email.llm_meta = res.meta

    req: RecordsRequest | None = det
    if det:
        email.match_method = method
        if c.request_id is not None and c.request_id != det.id:
            reasons.append(f"LLM matched R-{c.request_id} but {method} says R-{det.id}")
        match_conf = 1.0
    elif c.request_id is not None:
        req = session.get(RecordsRequest, c.request_id)
        email.match_method = "llm"
        match_conf = c.match_confidence
    else:
        reasons.append("no matching request")
        match_conf = 0.0

    facts = Facts.from_classification(c)
    changes_status = bool(req and facts.new_status and facts.new_status != req.status)
    conf = min(match_conf, c.status_confidence) if changes_status else match_conf
    email.confidence = conf
    email.classification = c.model_dump(mode="json")
    email.matched_request_id = req.id if req else None

    if not c.is_records_correspondence:
        reasons.append("LLM thinks this is not records correspondence")
    if conf < settings.classify_threshold:
        reasons.append(f"confidence {conf:.2f} below threshold {settings.classify_threshold}")
    if req:
        reasons.extend(problems_applying(req, facts, ActorKind.LLM))
    if not settings.auto_apply:
        reasons.append("auto-apply disabled")

    queued = bool(reasons)
    if req:
        _email_event(session, req, email, c, queued=queued, now=now)
    if queued:
        email.status = InboundStatus.NEEDS_REVIEW
        email.review_reasons = reasons
    else:
        assert req is not None
        apply_facts(session, req, facts, actor=ActorKind.LLM, actor_name=settings.llm_model,
                    confidence=conf, email=email, tz=settings.timezone, now=now)  # fmt: skip
        email.status = InboundStatus.APPLIED
    session.flush()
    return InboundStatus(email.status)


def accept(
    session: Session, email: InboundEmail, req: RecordsRequest, facts: Facts, *,
    reviewer: str, settings: Settings, now: datetime | None = None,
) -> None:  # fmt: skip
    """A human accepts (possibly corrected) facts for a queued email."""
    now = now or datetime.now(UTC)
    problems = problems_applying(req, facts, ActorKind.HUMAN)
    if problems:
        raise ValueError("; ".join(problems))
    already = session.execute(
        select(RequestEvent.id).where(RequestEvent.inbound_email_id == email.id,
                                      RequestEvent.kind == EventKind.EMAIL_IN,
                                      RequestEvent.request_id == req.id)
    ).first()  # fmt: skip
    c = Classification.model_validate(email.classification) if email.classification else None
    if not already:
        _email_event(session, req, email, c, queued=False, now=now)
    apply_facts(session, req, facts, actor=ActorKind.HUMAN, actor_name=reviewer,
                confidence=None, email=email, tz=settings.timezone, now=now)  # fmt: skip
    if email.matched_request_id != req.id:
        email.match_method = "human"
    email.matched_request_id = req.id
    email.status = InboundStatus.APPLIED
    email.reviewed_at = now
    email.reviewed_by = reviewer
    session.flush()


def ignore(session: Session, email: InboundEmail, *, reviewer: str, reason: str | None) -> None:
    email.status = InboundStatus.IGNORED
    email.reviewed_at = datetime.now(UTC)
    email.reviewed_by = reviewer
    if reason:
        email.review_reasons = [*email.review_reasons, f"ignored: {reason}"]
    session.flush()


def reload_message(email: InboundEmail) -> MailMessage:
    """Rebuild a MailMessage from the stored raw file (for reclassification)."""
    from casefile.mail.message import parse_eml

    if not email.raw_path or not Path(email.raw_path).exists():
        raise FileNotFoundError(f"raw email missing for inbound {email.id}")
    return parse_eml(Path(email.raw_path).read_bytes(), source=email.source,
                     message_id=email.message_id, thread_id=email.thread_id)  # fmt: skip
