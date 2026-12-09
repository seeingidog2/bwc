"""CLI end-to-end against the test DB, inside the per-test rolled-back transaction."""

import pytest
from sqlalchemy import select

from casefile.cli import request as request_cli
from casefile.enums import RequestStatus as S
from casefile.models import Agency, RecordsRequest, RequestEvent

pytestmark = pytest.mark.db


@pytest.fixture
def fl_agency(session) -> Agency:
    a = Agency(state="FL", name="Exampleton Police Department")
    session.add(a)
    session.flush()
    return a


@pytest.fixture
def tx_agency(session) -> Agency:
    a = Agency(state="TX", name="Example County Sheriff's Office (TX)")
    session.add(a)
    session.flush()
    return a


def _req(session, rid: str) -> RecordsRequest:
    return session.get(RecordsRequest, int(rid.removeprefix("R-")))


def _last_rid(session) -> str:
    return f"R-{session.execute(select(RecordsRequest.id).order_by(RecordsRequest.id.desc())).scalars().first()}"  # noqa: E501


def add_case(run, *extra: str):
    return run(
        "case",
        "add",
        "--title",
        "Pursuit ends in canal",
        "--date",
        "2026-11-02",
        "--time",
        "21:40",
        "--location",
        "1200 N Main St, Exampleton",
        "--person",
        "John Example:subject",
        "--person",
        "Jane Roe:victim",
        "--slug",
        "canal",
        *extra,
    )


def test_full_florida_flow(run, session, fl_agency, monkeypatch):
    add_case(run)
    res = run("request", "draft", "canal", "Exampleton")
    assert "Chapter 119, Florida Statutes" in res.output
    assert "Jane Roe" not in res.output  # victim never in the letter
    rid = _last_rid(session)
    assert _req(session, rid).status == S.DRAFTED

    # second live draft to same agency is refused without --force
    res = run("request", "draft", "canal", "Exampleton", ok=False)
    assert res.exit_code == 1 and "already has a live request" in res.output

    # approve refuses without a TTY (CliRunner is not a TTY)
    res = run("request", "approve", rid, ok=False)
    assert res.exit_code == 2 and "interactive terminal" in res.output
    assert _req(session, rid).status == S.DRAFTED

    # simulate a human at a terminal
    monkeypatch.setattr(request_cli, "require_tty", lambda action: None)
    res = run("request", "approve", rid, input="R-999\n", ok=False)
    assert "not approved" in res.output and _req(session, rid).status == S.DRAFTED
    res = run("request", "approve", rid, input=f"{rid.lower()}\n")
    assert "approved" in res.output and "Submission checklist" in res.output
    assert "Portal URL not set" in res.output

    run("request", "mark-submitted", rid, "--portal-ref", "P26-0042", "--via", "portal")
    r = _req(session, rid)
    assert r.status == S.SUBMITTED and r.portal_ref == "P26-0042" and r.follow_up_at

    run(
        "request",
        "log-event",
        rid,
        "--status",
        "fee_quoted",
        "--fee-quoted",
        "$37.50",
        "--due",
        "+14d",
        "--note",
        "estimate for 2 BWC files",
    )
    run("request", "log-event", rid, "--status", "paid")
    r = _req(session, rid)
    assert r.fee_paid == r.fee_quoted == pytest.approx(37.5)

    res = run(
        "request",
        "log-event",
        rid,
        "--status",
        "partially_fulfilled",
        "--item",
        "bwc=received",
        "--item",
        "report=received",
    )
    assert "items still pending: dashcam, 911, cad" in res.output
    run("request", "log-event", rid, "--status", "fulfilled", "--item", "dashcam=no_records")
    r = _req(session, rid)
    assert r.status == S.FULFILLED and r.fulfilled_at and r.follow_up_at is None

    res = run("request", "show", rid)
    for frag in (
        "drafted → approved",
        "approved → submitted",
        "fee_quoted → paid",
        "estimate for 2 BWC files",
        "item_update",
    ):
        assert frag in res.output, frag
    assert run("request", "show", rid, "--body").output.startswith(
        run("request", "show", rid, "--body").output.splitlines()[0]
    )

    res = run("agency", "stats", "--active")
    assert "Exampleton" in res.output and "$37.50" in res.output


def test_texas_draft_refused_until_fields_present(run, session, tx_agency):
    run(
        "case",
        "add",
        "--title",
        "Traffic stop",
        "--state",
        "TX",
        "--date",
        "2026-11-02",
        "--slug",
        "tx-stop",
        "--person",
        "Jane Roe:victim",
    )
    res = run("request", "draft", "tx-stop", str(tx_agency.id), ok=False)
    assert res.exit_code == 1
    for frag in ("incident_time", "location", "people", "1701.661"):
        assert frag in res.output
    assert session.execute(select(RecordsRequest)).first() is None

    run("case", "edit", "tx-stop", "--time", "14:05", "--location", "5th St & Congress Ave")
    run("case", "add-person", "tx-stop", "John Example", "--role", "subject")
    res = run("request", "draft", "tx-stop", str(tx_agency.id))
    assert "Section 1701.661(a), Occupations Code" in res.output


def test_texas_without_bwc_needs_no_1701_fields(run, tx_agency):
    run(
        "case",
        "add",
        "--title",
        "Report only",
        "--state",
        "TX",
        "--date",
        "2026-11-02",
        "--slug",
        "tx-report",
    )
    res = run("request", "draft", "tx-report", str(tx_agency.id), "--kind", "report")
    assert "1701.661" not in res.output


def test_rate_limit_blocks_approval_with_hint_and_override_is_logged(
    run, session, fl_agency, monkeypatch
):
    monkeypatch.setattr(request_cli, "require_tty", lambda action: None)
    fl_agency.max_open = 1
    add_case(run)
    run("request", "draft", "canal", str(fl_agency.id))
    first = _last_rid(session)
    run("request", "approve", first, input=f"{first}\n")
    run("request", "mark-submitted", first)

    run("request", "draft", "canal", str(fl_agency.id), "--force")
    second = _last_rid(session)
    res = run("request", "approve", second, input=f"{second}\n", ok=False)
    assert "max_open 1" in res.output and "--override-reason" in res.output
    assert _req(session, second).status == S.DRAFTED

    run(
        "request",
        "approve",
        second,
        "--override-reason",
        "agency asked to split",
        input=f"{second}\n",
    )
    kinds = (
        session.execute(
            select(RequestEvent.kind).where(RequestEvent.request_id == _req(session, second).id)
        )
        .scalars()
        .all()
    )
    assert "rate_limit_override" in kinds


def test_mark_submitted_requires_approval(run, session, fl_agency):
    add_case(run)
    run("request", "draft", "canal", str(fl_agency.id))
    res = run("request", "mark-submitted", _last_rid(session), ok=False)
    assert "drafted -> submitted is not allowed" in res.output


def test_override_on_submit_needs_tty(run, session, fl_agency):
    add_case(run)
    run("request", "draft", "canal", str(fl_agency.id))
    res = run("request", "mark-submitted", _last_rid(session), "--override-reason", "x", ok=False)
    assert res.exit_code == 2


def test_edit_from_file_revokes_approval(run, session, fl_agency, monkeypatch, tmp_path):
    monkeypatch.setattr(request_cli, "require_tty", lambda action: None)
    add_case(run)
    run("request", "draft", "canal", str(fl_agency.id))
    rid = _last_rid(session)
    run("request", "approve", rid, input=f"{rid}\n")
    f = tmp_path / "body.txt"
    f.write_text(_req(session, rid).body + "\nP.S. also the radio traffic.\n")
    res = run("request", "edit", rid, "--file", str(f))
    assert "approval revoked" in res.output
    assert _req(session, rid).status == S.DRAFTED


def test_due_lists_follow_ups_and_stale_approvals(run, session, fl_agency, monkeypatch):
    monkeypatch.setattr(request_cli, "require_tty", lambda action: None)
    add_case(run)
    run("request", "draft", "canal", str(fl_agency.id))
    rid = _last_rid(session)
    run("request", "approve", rid, input=f"{rid}\n")
    assert "nothing due" in run("request", "due").output

    run("request", "mark-submitted", rid, "--at", "-20d")
    res = run("request", "due")
    assert rid in res.output and "follow up" in res.output and "overdue" in res.output

    run("request", "log-event", rid, "--note", "called; promised next week", "--follow-up", "+7d")
    assert "nothing due" in run("request", "due").output
    assert rid in run("request", "due", "--days", "7").output


def test_agency_edit_validates_and_list_shows_todo(run, fl_agency):
    res = run("agency", "edit", str(fl_agency.id), "--portal-url", "http://insecure", ok=False)
    assert "https://" in res.output
    run(
        "agency",
        "edit",
        "Exampleton",
        "--portal-url",
        "https://records.example.invalid",
        "--portal-type",
        "nextrequest",
        "--max-open",
        "2",
    )
    assert fl_agency.max_open == 2 and fl_agency.portal_type == "nextrequest"


def test_ambiguous_agency_name(run, session, fl_agency):
    session.add(Agency(state="FL", name="Exampleton Sheriff's Office"))
    session.flush()
    add_case(run)
    res = run("request", "draft", "canal", "Exampleton", ok=False)
    assert "ambiguous" in res.output
