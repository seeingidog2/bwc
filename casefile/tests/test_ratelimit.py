"""Per-agency rate limits, enforced inside lifecycle.transition()."""

from datetime import timedelta

import pytest
from sqlalchemy import select

from casefile.enums import ActorKind, EventKind
from casefile.enums import RequestStatus as S
from casefile.lifecycle import transition
from casefile.models import Agency, RequestEvent
from casefile.ratelimit import RateLimitExceeded
from tests.conftest import NOW, make_request

pytestmark = pytest.mark.db
H = ActorKind.HUMAN


def test_max_open_blocks_approval(session, case, agency):
    agency.max_open = 2
    make_request(session, case, agency, S.SUBMITTED)
    make_request(session, case, agency, S.FEE_QUOTED)
    r = make_request(session, case, agency)
    with pytest.raises(RateLimitExceeded, match="max_open 2"):
        transition(session, r, S.APPROVED, actor=H, now=NOW)
    assert r.status == S.DRAFTED


def test_closed_requests_do_not_count_as_open(session, case, agency):
    agency.max_open = 1
    for st in (S.FULFILLED, S.DENIED, S.WITHDRAWN, S.CLOSED_ABANDONED):
        make_request(session, case, agency, st)
    r = make_request(session, case, agency)
    transition(session, r, S.APPROVED, actor=H, now=NOW)


@pytest.mark.parametrize("st", [S.PARTIALLY_FULFILLED, S.APPEALED, S.PAID, S.ACKNOWLEDGED])
def test_in_flight_statuses_count_as_open(session, case, agency, st):
    agency.max_open = 1
    make_request(session, case, agency, st)
    r = make_request(session, case, agency)
    with pytest.raises(RateLimitExceeded):
        transition(session, r, S.APPROVED, actor=H, now=NOW)


def test_approved_pending_counts_at_approve_time(session, case, agency):
    agency.max_open = 2
    make_request(session, case, agency, S.SUBMITTED)
    make_request(session, case, agency, S.APPROVED)
    r = make_request(session, case, agency)
    with pytest.raises(RateLimitExceeded):
        transition(session, r, S.APPROVED, actor=H, now=NOW)


def test_submit_stage_ignores_other_approved_pending(session, case, agency):
    agency.max_open = 2
    make_request(session, case, agency, S.SUBMITTED)
    make_request(session, case, agency, S.APPROVED)  # someone else's pending approval
    r = make_request(session, case, agency, S.APPROVED)
    transition(session, r, S.SUBMITTED, actor=H, now=NOW)
    assert r.status == S.SUBMITTED


def test_submit_blocked_if_limit_filled_since_approval(session, case, agency):
    agency.max_open = 1
    r = make_request(session, case, agency, S.APPROVED)
    make_request(session, case, agency, S.SUBMITTED)
    with pytest.raises(RateLimitExceeded):
        transition(session, r, S.SUBMITTED, actor=H, now=NOW)


def test_weekly_window_counts_closed_requests_too(session, case, agency):
    agency.max_new_per_week = 2
    agency.max_open = 99
    for _ in range(2):
        make_request(session, case, agency, S.FULFILLED, submitted_at=NOW - timedelta(days=3))
    r = make_request(session, case, agency)
    with pytest.raises(RateLimitExceeded, match="max_new_per_week 2"):
        transition(session, r, S.APPROVED, actor=H, now=NOW)


def test_weekly_window_rolls_off(session, case, agency):
    agency.max_new_per_week = 2
    agency.max_open = 99
    for _ in range(2):
        make_request(session, case, agency, S.FULFILLED, submitted_at=NOW - timedelta(days=8))
    r = make_request(session, case, agency)
    transition(session, r, S.APPROVED, actor=H, now=NOW)


def test_limits_are_per_agency(session, case, agency):
    agency.max_open = 1
    other = Agency(state="FL", name="Other PD", max_open=1)
    session.add(other)
    session.flush()
    make_request(session, case, other, S.SUBMITTED)
    r = make_request(session, case, agency)
    transition(session, r, S.APPROVED, actor=H, now=NOW)


def test_default_limits_apply_when_agency_has_none(session, case, agency):
    agency.max_open = None  # default 3
    for _ in range(3):
        make_request(session, case, agency, S.SUBMITTED)
    r = make_request(session, case, agency)
    with pytest.raises(RateLimitExceeded, match="max_open 3"):
        transition(session, r, S.APPROVED, actor=H, now=NOW)


def test_human_override_with_reason_is_logged(session, case, agency):
    agency.max_open = 1
    make_request(session, case, agency, S.SUBMITTED)
    r = make_request(session, case, agency)
    transition(
        session,
        r,
        S.APPROVED,
        actor=H,
        actor_name="ian",
        now=NOW,
        override_reason="follow-up angle for same incident, agency asked for separate request",
    )
    ev = (
        session.execute(
            select(RequestEvent).where(RequestEvent.request_id == r.id).order_by(RequestEvent.id)
        )
        .scalars()
        .all()
    )
    assert [e.kind for e in ev] == [EventKind.RATE_LIMIT_OVERRIDE, EventKind.STATUS_CHANGE]
    assert ev[0].payload["stage"] == "approve"
    assert "max_open 1" in ev[0].payload["violations"][0]


def test_override_without_reason_still_blocked(session, case, agency):
    agency.max_open = 1
    make_request(session, case, agency, S.SUBMITTED)
    r = make_request(session, case, agency)
    with pytest.raises(RateLimitExceeded):
        transition(session, r, S.APPROVED, actor=H, now=NOW, override_reason="")
