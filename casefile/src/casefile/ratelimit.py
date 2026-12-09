"""Per-agency rate limits on outbound requests.

* max_open: requests currently with the agency (OPEN_WITH_AGENCY statuses).
* max_new_per_week: requests submitted in the trailing 7 days.

At APPROVE time, approved-but-not-yet-submitted requests count against both limits, so you
can't approve a pile and then submit them all at once. At SUBMIT time only real
submissions count. Caller must hold a row lock on the agency (lifecycle does this).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from enum import StrEnum

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from casefile.config import get_settings
from casefile.enums import RequestStatus
from casefile.models import Agency, RecordsRequest

WINDOW = timedelta(days=7)


class Stage(StrEnum):
    APPROVE = "approve"
    SUBMIT = "submit"


class RateLimitExceeded(Exception):
    def __init__(self, violations: list[str]):
        self.violations = violations
        super().__init__("; ".join(violations))


def limits_for(agency: Agency) -> tuple[int, int]:
    s = get_settings()
    return (
        agency.max_open if agency.max_open is not None else s.default_max_open_per_agency,
        agency.max_new_per_week
        if agency.max_new_per_week is not None
        else s.default_max_new_per_week,
    )


def _count(session: Session, *where: object) -> int:
    stmt = select(func.count()).select_from(RecordsRequest).where(*where)  # type: ignore[arg-type]
    return session.execute(stmt).scalar_one()


def usage(
    session: Session, agency_id: int, *, now: datetime, exclude_request_id: int | None = None
) -> dict[str, int]:
    # Imported here to avoid a cycle (lifecycle imports ratelimit).
    from casefile.lifecycle import OPEN_WITH_AGENCY

    base = [RecordsRequest.agency_id == agency_id]
    if exclude_request_id is not None:
        base.append(RecordsRequest.id != exclude_request_id)
    return {
        "open": _count(session, *base, RecordsRequest.status.in_(OPEN_WITH_AGENCY)),
        "approved_pending": _count(session, *base, RecordsRequest.status == RequestStatus.APPROVED),
        "submitted_7d": _count(session, *base, RecordsRequest.submitted_at > now - WINDOW),
    }


def check(
    session: Session,
    agency: Agency,
    stage: Stage,
    *,
    now: datetime,
    exclude_request_id: int | None = None,
) -> list[str]:
    """Return human-readable violations if one more request would exceed a limit."""
    max_open, max_new = limits_for(agency)
    u = usage(session, agency.id, now=now, exclude_request_id=exclude_request_id)
    pending = u["approved_pending"] if stage is Stage.APPROVE else 0

    violations = []
    projected_open = u["open"] + pending + 1
    if projected_open > max_open:
        violations.append(
            f"{agency.name}: {u['open']} open + {pending} approved-pending + this one "
            f"= {projected_open} > max_open {max_open}"
        )
    projected_new = u["submitted_7d"] + pending + 1
    if projected_new > max_new:
        violations.append(
            f"{agency.name}: {u['submitted_7d']} submitted in 7d + {pending} approved-pending "
            f"+ this one = {projected_new} > max_new_per_week {max_new}"
        )
    return violations
