"""`casefile inbox` end-to-end with a scripted LLM."""

import pytest
from sqlalchemy import select

from casefile.cli import inbox as inbox_cli
from casefile.enums import ActorKind, InboundStatus, RecordKind
from casefile.enums import RequestStatus as S
from casefile.lifecycle import create_draft
from casefile.models import InboundEmail
from tests.conftest import NOW
from tests.mailkit import FakeLLM, cls, make_eml

pytestmark = pytest.mark.db


@pytest.fixture
def setup(session, case, agency, tmp_path, monkeypatch, run):
    monkeypatch.setenv("CASEFILE_DATA_DIR", str(tmp_path / "data"))
    from casefile.config import get_settings

    get_settings.cache_clear()
    r = create_draft(
        session,
        case=case,
        agency=agency,
        body="b",
        statute="s",
        kinds=[RecordKind.BWC, RecordKind.REPORT],
        actor=ActorKind.HUMAN,
    )
    r.status, r.approved_body_sha256, r.submitted_at = S.SUBMITTED, r.body_sha256, NOW
    r.portal_ref = "P26-0042"
    session.flush()
    mail = tmp_path / "mail"
    mail.mkdir()
    (mail / "1.eml").write_bytes(
        make_eml("Re: P26-0042", "Request P26-0042 received.", msgid="<1@x.invalid>")
    )
    (mail / "2.eml").write_bytes(
        make_eml("Records", "Something about records.", msgid="<2@x.invalid>")
    )

    def respond(prompt: str):
        if "Request P26-0042 received." in prompt:
            return cls(new_status="acknowledged", evidence=["Request P26-0042 received."])
        return cls(match_confidence=0.3, summary="unclear")

    monkeypatch.setattr(inbox_cli, "make_llm", lambda: FakeLLM(respond))
    return r, mail


def test_import_list_show_accept_ignore(run, session, setup):
    req, mail = setup
    res = run("inbox", "import", str(mail))
    assert "applied" in res.output and "needs_review" in res.output
    assert req.status == S.ACKNOWLEDGED

    # idempotent
    assert "no new email" in run("inbox", "import", str(mail)).output

    queued = session.execute(
        select(InboundEmail).where(InboundEmail.status == InboundStatus.NEEDS_REVIEW)
    ).scalar_one()
    res = run("inbox", "list")
    assert str(queued.id) in res.output and "Records" in res.output

    res = run("inbox", "show", str(queued.id))
    assert "Something about records." in res.output and "no matching request" in res.output

    res = run("inbox", "accept", str(queued.id), ok=False)
    assert "pass --request" in res.output
    res = run(
        "inbox",
        "accept",
        str(queued.id),
        "--request",
        f"R-{req.id}",
        "--status",
        "fee_quoted",
        "--fee",
        "12.00",
        "--due",
        "2026-12-31",
    )
    assert "→ fee_quoted" in res.output
    assert req.fee_quoted == 12 and queued.status == InboundStatus.APPLIED
    assert queued.reviewed_by == "tester"

    res = run("inbox", "accept", str(queued.id), ok=False)
    assert "only queued email" in res.output


def test_ignore(run, session, setup):
    _, mail = setup
    run("inbox", "import", str(mail / "2.eml"))
    e = session.execute(select(InboundEmail)).scalar_one()
    run("inbox", "ignore", str(e.id), "--reason", "newsletter")
    assert e.status == InboundStatus.IGNORED and "ignored: newsletter" in e.review_reasons


def test_dry_run_makes_no_llm_calls(run, session, setup, monkeypatch):
    _, mail = setup
    monkeypatch.setattr(inbox_cli, "make_llm", lambda: pytest.fail("LLM constructed"))
    res = run("inbox", "import", str(mail), "--dry-run")
    assert res.output.count("would ingest") == 2
    assert session.execute(select(InboundEmail)).first() is None
