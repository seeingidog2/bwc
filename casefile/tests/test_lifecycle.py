"""Pure state-machine tests: no database."""

from collections import deque
from itertools import product

import pytest

from casefile.enums import ActorKind
from casefile.enums import RequestStatus as S
from casefile.lifecycle import (
    CLOSED,
    HUMAN_ONLY_TARGETS,
    OPEN_WITH_AGENCY,
    PRE_SUBMIT,
    TERMINAL,
    TRANSITIONS,
    ActorNotAllowed,
    IllegalTransition,
    body_hash,
    check_transition,
)

ALL = set(S)


def test_every_status_has_a_transition_entry():
    assert set(TRANSITIONS) == ALL


def test_buckets_partition_all_statuses():
    buckets = [PRE_SUBMIT, OPEN_WITH_AGENCY, CLOSED]
    assert set().union(*buckets) == ALL, "a status was added without being bucketed"
    assert sum(len(b) for b in buckets) == len(ALL), "a status is in two buckets"


def test_terminal_set():
    assert {S.FULFILLED, S.WITHDRAWN, S.CLOSED_ABANDONED} == TERMINAL
    assert TERMINAL <= CLOSED


def test_no_self_loops_and_targets_valid():
    for src, targets in TRANSITIONS.items():
        assert src not in targets
        assert targets <= ALL


@pytest.mark.parametrize(("src", "dst"), list(product(S, S)))
def test_transition_matrix_for_human(src: S, dst: S):
    if dst in TRANSITIONS[src]:
        check_transition(src, dst, ActorKind.HUMAN)
    else:
        with pytest.raises(IllegalTransition):
            check_transition(src, dst, ActorKind.HUMAN)


@pytest.mark.parametrize("actor", [ActorKind.LLM, ActorKind.SYSTEM])
def test_machines_cannot_reach_human_only_targets(actor: ActorKind):
    for src, targets in TRANSITIONS.items():
        for dst in targets & HUMAN_ONLY_TARGETS:
            with pytest.raises(ActorNotAllowed):
                check_transition(src, dst, actor)


@pytest.mark.parametrize("actor", [ActorKind.LLM, ActorKind.SYSTEM])
def test_machines_can_record_agency_outcomes(actor: ActorKind):
    for src, targets in TRANSITIONS.items():
        for dst in targets - HUMAN_ONLY_TARGETS:
            check_transition(src, dst, actor)


def test_approve_and_submit_are_human_only():
    assert {S.APPROVED, S.SUBMITTED} <= HUMAN_ONLY_TARGETS


def test_nothing_reaches_submitted_without_approval():
    assert [s for s, t in TRANSITIONS.items() if S.SUBMITTED in t] == [S.APPROVED]
    assert [s for s, t in TRANSITIONS.items() if S.APPROVED in t] == [S.DRAFTED]


def test_withdraw_reachable_from_every_live_status():
    for s in PRE_SUBMIT | OPEN_WITH_AGENCY:
        assert S.WITHDRAWN in TRANSITIONS[s], s


def test_every_status_can_reach_a_closed_state():
    for start in ALL:
        seen, q = {start}, deque([start])
        while q:
            for nxt in TRANSITIONS[q.popleft()]:
                if nxt not in seen:
                    seen.add(nxt)
                    q.append(nxt)
        assert seen & CLOSED, start


@pytest.mark.parametrize(
    ("src", "dst"),
    [
        (S.PARTIALLY_FULFILLED, S.FULFILLED),  # installments
        (S.PARTIALLY_FULFILLED, S.FEE_QUOTED),  # next installment's fee
        (S.DENIED, S.APPEALED),
        (S.PARTIALLY_FULFILLED, S.APPEALED),
        (S.SUBMITTED, S.FEE_QUOTED),  # acknowledged is skippable
        (S.SUBMITTED, S.FULFILLED),
        (S.FEE_QUOTED, S.CLOSED_ABANDONED),
        (S.FEE_QUOTED, S.FULFILLED),  # fee waived
        (S.APPROVED, S.DRAFTED),  # revoke / edit
    ],
)
def test_specific_allowed(src: S, dst: S):
    check_transition(src, dst, ActorKind.HUMAN)


@pytest.mark.parametrize(
    ("src", "dst"),
    [
        (S.DRAFTED, S.SUBMITTED),  # skipping approval
        (S.FULFILLED, S.APPEALED),
        (S.DENIED, S.WITHDRAWN),
        (S.WITHDRAWN, S.DRAFTED),
        (S.DRAFTED, S.FULFILLED),
    ],
)
def test_specific_forbidden(src: S, dst: S):
    with pytest.raises(IllegalTransition):
        check_transition(src, dst, ActorKind.HUMAN)


def test_body_hash_is_stable_sha256():
    assert body_hash("abc") == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
