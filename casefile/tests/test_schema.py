"""Guard against drift between Python enums and the DB CHECK constraints.

Alembic autogenerate does not diff CHECK constraints, so adding an enum value without a
hand-written migration would only fail at runtime. This catches it in CI.
"""

import re

import pytest
from sqlalchemy import CheckConstraint, text

from casefile.models import Base

pytestmark = pytest.mark.db
IN_RE = re.compile(r"^(\w+) IN \((.*)\)$")


def _enum_checks():
    for table in Base.metadata.sorted_tables:
        for c in table.constraints:
            if isinstance(c, CheckConstraint) and (m := IN_RE.match(str(c.sqltext))):
                yield table.name, m.group(1), set(re.findall(r"'([^']*)'", m.group(2)))


CHECKS = list(_enum_checks())


def test_found_enum_checks():
    assert (
        "records_request",
        "status",
    ) in {(t, c) for t, c, _ in CHECKS}
    assert len(CHECKS) >= 15


@pytest.mark.parametrize(
    ("table", "column", "expected"), CHECKS, ids=[f"{t}.{c}" for t, c, _ in CHECKS]
)
def test_db_check_matches_enum(session, table, column, expected):
    defn = session.execute(
        text("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = :n"),
        {"n": f"ck_{table}_{column}"},
    ).scalar_one()
    assert set(re.findall(r"'([^']*)'", defn)) == expected
