"""Records-request state machine.

This module is the ONLY code allowed to change ``records_request.status``. Every change
writes a ``request_event`` in the same transaction. Callers own the transaction (commit).

Rules enforced here:
  * only transitions listed in TRANSITIONS are legal;
  * human-only targets (approve, submit, pay, appeal, withdraw, revert-to-draft) cannot be
    reached by the system or an LLM;
  * approval binds to a sha256 of the body; submit refuses if the body changed since;
  * approve and submit are checked against per-agency rate limits (see ratelimit.py),
    under a row lock on the agency so concurrent approvals serialize.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from casefile import ratelimit
from casefile.config import get_settings
from casefile.enums import ActorKind, EventKind, ItemStatus, RecordKind
from casefile.enums import RequestStatus as S
from casefile.models import Agency, Case, RecordsRequest, RequestEvent, RequestItem

TRANSITIONS: Final[Mapping[S, frozenset[S]]] = {
    S.DRAFTED: frozenset({S.APPROVED, S.WITHDRAWN}),
    S.APPROVED: frozenset({S.SUBMITTED, S.DRAFTED, S.WITHDRAWN}),
    S.SUBMITTED: frozenset(
        {
            S.ACKNOWLEDGED,
            S.FEE_QUOTED,
            S.PARTIALLY_FULFILLED,
            S.FULFILLED,
            S.DENIED,
            S.WITHDRAWN,
            S.CLOSED_ABANDONED,
        }
    ),
    S.ACKNOWLEDGED: frozenset(
        {
            S.FEE_QUOTED,
            S.PARTIALLY_FULFILLED,
            S.FULFILLED,
            S.DENIED,
            S.WITHDRAWN,
            S.CLOSED_ABANDONED,
        }
    ),
    # Fee waived / quote dropped: agency may deliver without a paid step.
    S.FEE_QUOTED: frozenset(
        {S.PAID, S.PARTIALLY_FULFILLED, S.FULFILLED, S.DENIED, S.WITHDRAWN, S.CLOSED_ABANDONED}
    ),
    S.PAID: frozenset({S.PARTIALLY_FULFILLED, S.FULFILLED, S.DENIED, S.WITHDRAWN}),
    # Installments: a partial delivery can be followed by a new fee quote for the next batch.
    S.PARTIALLY_FULFILLED: frozenset(
        {S.FEE_QUOTED, S.FULFILLED, S.APPEALED, S.WITHDRAWN, S.CLOSED_ABANDONED}
    ),
    S.DENIED: frozenset({S.APPEALED}),
    S.APPEALED: frozenset({S.PARTIALLY_FULFILLED, S.FULFILLED, S.DENIED, S.WITHDRAWN}),
    S.FULFILLED: frozenset(),
    S.WITHDRAWN: frozenset(),
    S.CLOSED_ABANDONED: frozenset(),
}

# Every status belongs to exactly one bucket (asserted in tests).
PRE_SUBMIT: Final = frozenset({S.DRAFTED, S.APPROVED})
OPEN_WITH_AGENCY: Final = frozenset(
    {S.SUBMITTED, S.ACKNOWLEDGED, S.FEE_QUOTED, S.PAID, S.PARTIALLY_FULFILLED, S.APPEALED}
)
CLOSED: Final = frozenset({S.FULFILLED, S.DENIED, S.WITHDRAWN, S.CLOSED_ABANDONED})
TERMINAL: Final = frozenset(s for s, nxt in TRANSITIONS.items() if not nxt)

# Targets that only a human may cause. Agency-side outcomes (acknowledged, fee_quoted,
# fulfilled, denied, ...) may also come from the email classifier, via the review queue.
HUMAN_ONLY_TARGETS: Final = frozenset(
    {S.DRAFTED, S.APPROVED, S.SUBMITTED, S.PAID, S.APPEALED, S.WITHDRAWN}
)


class TransitionError(ValueError):
    pass


class IllegalTransition(TransitionError):
    pass


class ActorNotAllowed(TransitionError):
    pass


class ApprovalMismatch(TransitionError):
    pass


class NotEditable(TransitionError):
    pass


def body_hash(body: str) -> str:
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def check_transition(from_: S, to: S, actor: ActorKind) -> None:
    """Pure check: raises if from_ -> to is illegal for this actor."""
    if to not in TRANSITIONS[from_]:
        raise IllegalTransition(f"{from_} -> {to} is not allowed")
    if to in HUMAN_ONLY_TARGETS and actor is not ActorKind.HUMAN:
        raise ActorNotAllowed(f"only a human may move a request to {to} (actor={actor})")


def _now(now: datetime | None) -> datetime:
    return now or datetime.now(UTC)


def _lock(session: Session, req: RecordsRequest) -> RecordsRequest:
    stmt = (
        select(RecordsRequest)
        .where(RecordsRequest.id == req.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return session.execute(stmt).scalar_one()


def _lock_agency(session: Session, agency_id: int) -> Agency:
    stmt = (
        select(Agency)
        .where(Agency.id == agency_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return session.execute(stmt).scalar_one()


def transition(
    session: Session,
    req: RecordsRequest,
    to: S,
    *,
    actor: ActorKind,
    actor_name: str | None = None,
    note: str | None = None,
    payload: dict[str, Any] | None = None,
    confidence: float | None = None,
    inbound_email_id: int | None = None,
    override_reason: str | None = None,
    now: datetime | None = None,
) -> RequestEvent:
    """Move ``req`` to ``to``, enforcing every rule, and log a status_change event."""
    now = _now(now)
    if req.id is None:
        session.flush()
    req = _lock(session, req)
    from_ = S(req.status)
    check_transition(from_, to, actor)

    if to in (S.APPROVED, S.SUBMITTED):
        if body_hash(req.body) != req.body_sha256:
            raise ApprovalMismatch("stored body_sha256 does not match body; edit via edit_body()")
        if to is S.SUBMITTED and req.approved_body_sha256 != req.body_sha256:
            raise ApprovalMismatch("body changed since approval; re-approve before submitting")

        agency = _lock_agency(session, req.agency_id)
        stage = ratelimit.Stage.APPROVE if to is S.APPROVED else ratelimit.Stage.SUBMIT
        violations = ratelimit.check(session, agency, stage, exclude_request_id=req.id, now=now)
        if violations:
            if not override_reason or actor is not ActorKind.HUMAN:
                raise ratelimit.RateLimitExceeded(violations)
            session.add(
                RequestEvent(
                    request_id=req.id,
                    at=now,
                    kind=EventKind.RATE_LIMIT_OVERRIDE,
                    actor=actor,
                    actor_name=actor_name,
                    note=override_reason,
                    payload={"stage": stage.value, "violations": violations},
                )
            )

    # Side effects on timestamps / approval binding.
    match to:
        case S.APPROVED:
            req.approved_at = now
            req.approved_body_sha256 = req.body_sha256
        case S.DRAFTED:
            req.approved_at = None
            req.approved_body_sha256 = None
        case S.SUBMITTED:
            req.submitted_at = now
        case S.APPEALED:
            req.closed_at = None
        case S.FULFILLED:
            req.fulfilled_at = now
        case _:
            pass
    if to in CLOSED:
        req.closed_at = now
        req.follow_up_at = None
    elif to in OPEN_WITH_AGENCY:
        # Every submit / agency reply restarts the follow-up clock.
        req.follow_up_at = now + timedelta(days=get_settings().follow_up_days)

    req.status = to
    event = RequestEvent(
        request_id=req.id,
        at=now,
        kind=EventKind.STATUS_CHANGE,
        from_status=from_,
        to_status=to,
        actor=actor,
        actor_name=actor_name,
        note=note,
        payload={**(payload or {}), "follow_up_at": _jsonable(req.follow_up_at)},
        confidence=confidence,
        inbound_email_id=inbound_email_id,
    )
    session.add(event)
    session.flush()
    return event


def edit_body(
    session: Session,
    req: RecordsRequest,
    new_body: str,
    *,
    actor: ActorKind,
    actor_name: str | None = None,
    now: datetime | None = None,
) -> RequestEvent:
    """Change the request text. Editing an approved request reverts it to drafted."""
    now = _now(now)
    req = _lock(session, req)
    status = S(req.status)
    if status not in PRE_SUBMIT:
        raise NotEditable(f"cannot edit body of a request in {status}")
    new_hash = body_hash(new_body)
    if new_hash == req.body_sha256:
        raise NotEditable("body unchanged")
    if status is S.APPROVED:
        transition(
            session,
            req,
            S.DRAFTED,
            actor=actor,
            actor_name=actor_name,
            note="body edited after approval",
            now=now,
        )
    old_hash = req.body_sha256
    req.body = new_body
    req.body_sha256 = new_hash
    event = RequestEvent(
        request_id=req.id,
        at=now,
        kind=EventKind.BODY_EDIT,
        actor=actor,
        actor_name=actor_name,
        payload={"old_sha256": old_hash, "new_sha256": new_hash},
    )
    session.add(event)
    session.flush()
    return event


def create_draft(
    session: Session,
    *,
    case: Case,
    agency: Agency,
    body: str,
    statute: str,
    kinds: Iterable[RecordKind],
    actor: ActorKind,
    actor_name: str | None = None,
    payload: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> RecordsRequest:
    """Create a request in DRAFTED with one request_item per kind, and log its creation."""
    now = _now(now)
    kinds = list(dict.fromkeys(kinds))
    if not kinds:
        raise ValueError("a request needs at least one record kind")
    req = RecordsRequest(
        case_id=case.id,
        agency_id=agency.id,
        state=agency.state,
        statute=statute,
        body=body,
        body_sha256=body_hash(body),
        status=S.DRAFTED,
    )
    session.add(req)
    session.flush()
    for k in kinds:
        session.add(RequestItem(request_id=req.id, kind=RecordKind(k)))
    session.add(
        RequestEvent(
            request_id=req.id,
            at=now,
            kind=EventKind.STATUS_CHANGE,
            from_status=None,
            to_status=S.DRAFTED,
            actor=actor,
            actor_name=actor_name,
            payload={"kinds": [str(k) for k in kinds], **(payload or {})},
        )
    )
    session.flush()
    return req


# Plain data fields that may change outside a status transition. Each change is audited.
UPDATABLE_FIELDS: Final = frozenset(
    {"fee_quoted", "fee_paid", "due_at", "follow_up_at", "denial_basis", "portal_ref"}
)


def _jsonable(v: Any) -> Any:
    if isinstance(v, datetime | date):
        return v.isoformat()
    if isinstance(v, Decimal):
        return str(v)
    return v


def update_fields(
    session: Session,
    req: RecordsRequest,
    *,
    actor: ActorKind,
    actor_name: str | None = None,
    note: str | None = None,
    confidence: float | None = None,
    inbound_email_id: int | None = None,
    now: datetime | None = None,
    **changes: Any,
) -> RequestEvent | None:
    """Set data fields (fees, dates, refs) and log old/new values. None if nothing changed."""
    bad = set(changes) - UPDATABLE_FIELDS
    if bad:
        raise ValueError(f"not updatable here: {sorted(bad)} (status goes through transition())")
    for k in ("fee_quoted", "fee_paid"):
        if changes.get(k) is not None and Decimal(changes[k]) < 0:
            raise ValueError(f"{k} cannot be negative")
    now = _now(now)
    req = _lock(session, req)
    diff = {
        k: {"old": _jsonable(getattr(req, k)), "new": _jsonable(v)}
        for k, v in changes.items()
        if getattr(req, k) != v
    }
    if not diff:
        return None
    for k, v in changes.items():
        setattr(req, k, v)
    event = RequestEvent(
        request_id=req.id,
        at=now,
        kind=EventKind.FIELD_UPDATE,
        actor=actor,
        actor_name=actor_name,
        note=note,
        confidence=confidence,
        payload={"changes": diff},
        inbound_email_id=inbound_email_id,
    )
    session.add(event)
    session.flush()
    return event


def set_item_status(
    session: Session,
    req: RecordsRequest,
    kind: RecordKind,
    status: ItemStatus,
    *,
    actor: ActorKind,
    actor_name: str | None = None,
    note: str | None = None,
    inbound_email_id: int | None = None,
    now: datetime | None = None,
) -> RequestEvent | None:
    now = _now(now)
    item = session.execute(
        select(RequestItem).where(RequestItem.request_id == req.id, RequestItem.kind == kind)
    ).scalar_one_or_none()
    if item is None:
        raise ValueError(f"request {req.id} did not ask for {kind}")
    if item.status == status:
        return None
    old = item.status
    item.status = status
    event = RequestEvent(
        request_id=req.id,
        at=now,
        kind=EventKind.ITEM_UPDATE,
        actor=actor,
        actor_name=actor_name,
        note=note,
        payload={"item": str(kind), "old": old, "new": str(status)},
        inbound_email_id=inbound_email_id,
    )
    session.add(event)
    session.flush()
    return event


def add_note(
    session: Session,
    req: RecordsRequest,
    note: str,
    *,
    actor: ActorKind,
    actor_name: str | None = None,
    inbound_email_id: int | None = None,
    now: datetime | None = None,
) -> RequestEvent:
    event = RequestEvent(
        request_id=req.id,
        at=_now(now),
        kind=EventKind.NOTE,
        actor=actor,
        actor_name=actor_name,
        note=note,
        inbound_email_id=inbound_email_id,
    )
    session.add(event)
    session.flush()
    return event
