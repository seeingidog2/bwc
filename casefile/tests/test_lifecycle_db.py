"""State machine against Postgres: side effects, events, approval binding, DB guards."""

from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from casefile.enums import ActorKind, EventKind
from casefile.enums import RequestStatus as S
from casefile.lifecycle import (
    ActorNotAllowed,
    ApprovalMismatch,
    IllegalTransition,
    NotEditable,
    edit_body,
    transition,
)
from casefile.models import Agency, Case, RequestEvent
from tests.conftest import NOW, make_request

pytestmark = pytest.mark.db
H = ActorKind.HUMAN


def events(session: Session, request_id: int) -> list[RequestEvent]:
    stmt = select(RequestEvent).where(RequestEvent.request_id == request_id)
    return list(session.execute(stmt.order_by(RequestEvent.id)).scalars())


def test_happy_path_sets_timestamps_and_logs_every_step(session, case, agency):
    r = make_request(session, case, agency)
    path = [S.APPROVED, S.SUBMITTED, S.ACKNOWLEDGED, S.FEE_QUOTED, S.PAID, S.FULFILLED]
    for i, to in enumerate(path):
        actor = ActorKind.LLM if to in (S.ACKNOWLEDGED, S.FEE_QUOTED, S.FULFILLED) else H
        transition(session, r, to, actor=actor, now=NOW + timedelta(days=i))

    assert r.status == S.FULFILLED
    assert r.approved_at == NOW
    assert r.approved_body_sha256 == r.body_sha256
    assert r.submitted_at == NOW + timedelta(days=1)
    assert r.fulfilled_at == r.closed_at == NOW + timedelta(days=5)
    ev = events(session, r.id)
    assert [(e.from_status, e.to_status) for e in ev] == list(
        zip([S.DRAFTED, *path[:-1]], path, strict=True)
    )
    assert all(e.kind == EventKind.STATUS_CHANGE for e in ev)


def test_illegal_transition_writes_nothing(session, case, agency):
    r = make_request(session, case, agency)
    with pytest.raises(IllegalTransition):
        transition(session, r, S.SUBMITTED, actor=H, now=NOW)
    assert r.status == S.DRAFTED
    assert events(session, r.id) == []


def test_llm_cannot_approve(session, case, agency):
    r = make_request(session, case, agency)
    with pytest.raises(ActorNotAllowed):
        transition(session, r, S.APPROVED, actor=ActorKind.LLM, now=NOW)


def test_edit_after_approval_reverts_to_draft(session, case, agency):
    r = make_request(session, case, agency)
    transition(session, r, S.APPROVED, actor=H, now=NOW)
    edit_body(session, r, r.body + "\nAlso the CAD log.", actor=H, now=NOW)
    assert r.status == S.DRAFTED
    assert r.approved_body_sha256 is None
    kinds = [(e.kind, e.to_status) for e in events(session, r.id)]
    assert kinds[-2:] == [(EventKind.STATUS_CHANGE, S.DRAFTED), (EventKind.BODY_EDIT, None)]
    # and must be re-approved before submit
    with pytest.raises(IllegalTransition):
        transition(session, r, S.SUBMITTED, actor=H, now=NOW)


def test_submit_refuses_if_body_tampered_outside_lifecycle(session, case, agency):
    r = make_request(session, case, agency)
    transition(session, r, S.APPROVED, actor=H, now=NOW)
    session.execute(
        text("UPDATE records_request SET body = body || ' extra' WHERE id = :id"), {"id": r.id}
    )
    with pytest.raises(ApprovalMismatch):
        transition(session, r, S.SUBMITTED, actor=H, now=NOW)


def test_cannot_edit_after_submission(session, case, agency):
    r = make_request(session, case, agency, S.SUBMITTED)
    with pytest.raises(NotEditable):
        edit_body(session, r, "new text", actor=H, now=NOW)


def test_appeal_reopens_denied(session, case, agency):
    r = make_request(session, case, agency, S.SUBMITTED)
    transition(session, r, S.DENIED, actor=ActorKind.LLM, now=NOW)
    assert r.closed_at == NOW
    transition(session, r, S.APPEALED, actor=H, now=NOW + timedelta(days=1))
    assert r.closed_at is None


def test_request_event_is_append_only(session, case, agency):
    r = make_request(session, case, agency)
    transition(session, r, S.APPROVED, actor=H, now=NOW)
    for stmt in (
        "UPDATE request_event SET note = 'x' WHERE request_id = :id",
        "DELETE FROM request_event WHERE request_id = :id",
    ):
        with pytest.raises(DBAPIError, match="append-only"), session.begin_nested():
            session.execute(text(stmt), {"id": r.id})
    with pytest.raises(DBAPIError, match="append-only"), session.begin_nested():
        session.execute(text("TRUNCATE request_event CASCADE"))


def test_db_rejects_approved_without_hash(session, case: Case, agency: Agency):
    r = make_request(session, case, agency)
    with pytest.raises(IntegrityError), session.begin_nested():
        session.execute(
            text("UPDATE records_request SET status = 'approved' WHERE id = :id"), {"id": r.id}
        )


def test_db_rejects_unknown_status(session, case, agency):
    r = make_request(session, case, agency)
    with pytest.raises(IntegrityError), session.begin_nested():
        session.execute(
            text("UPDATE records_request SET status = 'lost' WHERE id = :id"), {"id": r.id}
        )


# --- milestone 2: drafts, field/item updates, follow-ups -------------------------------------

from decimal import Decimal  # noqa: E402

from casefile.enums import ItemStatus, RecordKind  # noqa: E402
from casefile.lifecycle import create_draft, set_item_status, update_fields  # noqa: E402


def test_create_draft_writes_items_and_creation_event(session, case, agency):
    r = create_draft(
        session,
        case=case,
        agency=agency,
        body="text",
        statute="Fla. Stat. ch. 119",
        kinds=[RecordKind.BWC, RecordKind.REPORT, RecordKind.BWC],
        actor=H,
        now=NOW,
    )
    assert r.status == S.DRAFTED and r.state == "FL"
    assert sorted(i.kind for i in r.items) == ["bwc", "report"]
    (ev,) = events(session, r.id)
    assert (ev.from_status, ev.to_status) == (None, S.DRAFTED)
    assert ev.payload["kinds"] == ["bwc", "report"]


def test_create_draft_needs_kinds(session, case, agency):
    with pytest.raises(ValueError, match="at least one"):
        create_draft(session, case=case, agency=agency, body="t", statute="s", kinds=[], actor=H)


def test_update_fields_logs_old_and_new(session, case, agency):
    r = make_request(session, case, agency, S.SUBMITTED)
    ev = update_fields(
        session,
        r,
        actor=ActorKind.LLM,
        confidence=0.9,
        now=NOW,
        fee_quoted=Decimal("42.50"),
        portal_ref="P-1",
    )
    assert ev is not None and ev.kind == EventKind.FIELD_UPDATE
    assert ev.payload["changes"]["fee_quoted"] == {"old": None, "new": "42.50"}
    assert r.fee_quoted == Decimal("42.50")
    # no-op returns None and logs nothing
    assert update_fields(session, r, actor=H, fee_quoted=Decimal("42.50")) is None


def test_update_fields_cannot_touch_status_or_body(session, case, agency):
    r = make_request(session, case, agency)
    bads: list[dict[str, Any]] = [
        {"status": "approved"},
        {"body": "x"},
        {"approved_body_sha256": "x"},
    ]
    for bad in bads:
        with pytest.raises(ValueError, match="not updatable"):
            update_fields(session, r, actor=H, **bad)


def test_update_fields_rejects_negative_fee(session, case, agency):
    r = make_request(session, case, agency, S.SUBMITTED)
    with pytest.raises(ValueError, match="negative"):
        update_fields(session, r, actor=H, fee_quoted=Decimal("-1"))


def test_item_status_update(session, case, agency):
    r = create_draft(
        session, case=case, agency=agency, body="t", statute="s", kinds=[RecordKind.BWC], actor=H
    )
    ev = set_item_status(session, r, RecordKind.BWC, ItemStatus.RECEIVED, actor=H)
    assert ev is not None and ev.payload == {"item": "bwc", "old": "pending", "new": "received"}
    with pytest.raises(ValueError, match="did not ask for"):
        set_item_status(session, r, RecordKind.CAD, ItemStatus.RECEIVED, actor=H)


def test_follow_up_set_on_submit_reset_on_reply_cleared_on_close(session, case, agency):
    r = make_request(session, case, agency, S.APPROVED, submitted_at=None)
    transition(session, r, S.SUBMITTED, actor=H, now=NOW)
    assert r.follow_up_at == NOW + timedelta(days=10)
    transition(session, r, S.ACKNOWLEDGED, actor=ActorKind.LLM, now=NOW + timedelta(days=4))
    assert r.follow_up_at == NOW + timedelta(days=14)
    transition(session, r, S.FULFILLED, actor=ActorKind.LLM, now=NOW + timedelta(days=6))
    assert r.follow_up_at is None
