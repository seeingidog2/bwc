from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from typer.testing import CliRunner

from casefile import cli
from casefile.cli import agency as agency_cli
from casefile.cli import asset as asset_cli
from casefile.cli import case as case_cli
from casefile.cli import common
from casefile.cli import export as export_cli
from casefile.cli import flag as flag_cli
from casefile.cli import inbox as inbox_cli
from casefile.cli import redact as redact_cli
from casefile.cli import render as render_cli
from casefile.cli import request as request_cli
from casefile.cli import youtube as youtube_cli
from casefile.config import get_settings
from casefile.enums import RequestStatus
from casefile.lifecycle import body_hash
from casefile.models import Agency, Case, RecordsRequest

ROOT = Path(__file__).resolve().parents[1]
pytest_plugins = ["tests.exportkit"]  # `ready` case + `settings` with a temp data dir
NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Deterministic settings for every test, regardless of the developer's .env."""
    monkeypatch.setenv("CASEFILE_REPLY_TO", "records@example.invalid")
    monkeypatch.delenv("CASEFILE_REQUESTER_NAME", raising=False)
    monkeypatch.setenv("CASEFILE_DEFAULT_MAX_OPEN_PER_AGENCY", "3")
    monkeypatch.setenv("CASEFILE_DEFAULT_MAX_NEW_PER_WEEK", "5")
    monkeypatch.setenv("CASEFILE_FOLLOW_UP_DAYS", "10")
    monkeypatch.setenv("CASEFILE_OPERATOR_NAME", "tester")
    # Real secrets in .env must never reach a test (env beats .env; blank means unset).
    for k in (
        "OPENROUTER_API_KEY",
        "CASEFILE_OPENROUTER_API_KEY",
        "HF_TOKEN",
        "CASEFILE_HF_TOKEN",
        "ELEVENLABS_API_KEY",
        "CASEFILE_ELEVENLABS_API_KEY",
    ):
        monkeypatch.setenv(k, "")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(scope="session")
def engine() -> Iterator[Engine]:
    url = get_settings().test_database_url
    eng = create_engine(url)
    try:
        with eng.connect() as c:
            c.execute(text("select 1"))
    except OperationalError:
        pytest.skip("test database unreachable; run `docker compose up -d`")
    # Fresh schema every run, built by the real migrations (so triggers/views are tested too).
    with eng.begin() as c:
        c.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.cmd_opts = type("o", (), {"x": [f"url={url}"]})()  # type: ignore[assignment]
    command.upgrade(cfg, "head")
    yield eng
    eng.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    """Each test runs in a transaction that is rolled back (savepoints for nested commits)."""
    conn = engine.connect()
    trans = conn.begin()
    s = Session(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False)
    try:
        yield s
    finally:
        s.close()
        trans.rollback()
        conn.close()


@pytest.fixture
def agency(session: Session) -> Agency:
    a = Agency(state="FL", name="Test County Sheriff's Office", max_open=3, max_new_per_week=5)
    session.add(a)
    session.flush()
    return a


@pytest.fixture
def case(session: Session) -> Case:
    c = Case(slug="test-pursuit", title="Test pursuit", state="FL")
    session.add(c)
    session.flush()
    return c


def make_request(
    session: Session,
    case: Case,
    agency: Agency,
    status: RequestStatus = RequestStatus.DRAFTED,
    *,
    body: str = "Pursuant to Fla. Stat. ch. 119, I request ...",
    submitted_at: datetime | None = None,
) -> RecordsRequest:
    """Insert a request directly in a given status (test setup only; bypasses lifecycle)."""
    h = body_hash(body)
    approved = status not in (RequestStatus.DRAFTED,)
    if submitted_at is None and status not in (RequestStatus.DRAFTED, RequestStatus.APPROVED):
        submitted_at = NOW - timedelta(days=30)
    r = RecordsRequest(
        case_id=case.id,
        agency_id=agency.id,
        state="FL",
        statute="Fla. Stat. ch. 119",
        body=body,
        body_sha256=h,
        status=status,
        approved_body_sha256=h if approved else None,
        approved_at=NOW - timedelta(days=31) if approved else None,
        submitted_at=submitted_at,
    )
    session.add(r)
    session.flush()
    return r


@pytest.fixture
def run(session, monkeypatch):
    @contextmanager
    def test_session() -> Iterator[Session]:
        with session.begin_nested():
            yield session

    for mod in (
        cli,
        case_cli,
        request_cli,
        agency_cli,
        inbox_cli,
        asset_cli,
        flag_cli,
        export_cli,
        render_cli,
        redact_cli,
        youtube_cli,
    ):
        monkeypatch.setattr(mod, "session", test_session)
    # Rich wraps at the (fake) terminal width; widen so assertions see whole lines.
    for c in (common.console, common.err):
        monkeypatch.setattr(c, "width", 300)

    def _run(*args: str, input: str | None = None, ok: bool = True):
        res = CliRunner().invoke(cli.app, list(args), input=input)
        if ok:
            assert res.exit_code == 0, res.output
        return res

    return _run
