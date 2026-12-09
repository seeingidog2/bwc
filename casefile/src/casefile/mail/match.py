"""Deterministic request matching, and the candidate list offered to the LLM."""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from urllib.parse import urlparse

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from casefile.enums import RequestStatus
from casefile.mail.message import MailMessage, sender_domain
from casefile.models import Agency, InboundEmail, RecordsRequest

RECENTLY_CLOSED = timedelta(days=120)


def _ref_pattern(ref: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![\w-]){re.escape(ref)}(?![\w-])", re.I)


def deterministic_match(
    session: Session, msg: MailMessage
) -> tuple[RecordsRequest | None, str | None]:
    """Exact signals only: same Gmail thread as a matched email, or the agency's ref number."""
    if msg.thread_id:
        prior = session.execute(
            select(InboundEmail.matched_request_id)
            .where(InboundEmail.thread_id == msg.thread_id,
                   InboundEmail.matched_request_id.is_not(None))
            .order_by(InboundEmail.id.desc())
        ).scalars().first()  # fmt: skip
        if prior:
            return session.get(RecordsRequest, prior), "thread"

    haystack = f"{msg.subject or ''}\n{msg.full_text()}"
    with_refs = session.execute(
        select(RecordsRequest).where(RecordsRequest.portal_ref.is_not(None))
    ).scalars()
    hits = [r for r in with_refs if r.portal_ref and _ref_pattern(r.portal_ref).search(haystack)]
    if len(hits) == 1:
        return hits[0], "portal_ref"
    return None, None


def _agency_domains(a: Agency) -> set[str]:
    out = set()
    if a.records_email and "@" in a.records_email:
        out.add(a.records_email.rsplit("@", 1)[1].lower())
    if a.portal_url and a.portal_url.startswith("http"):
        host = urlparse(a.portal_url).hostname
        if host:
            out.add(host.lower())
    return out


def candidates(
    session: Session, msg: MailMessage, now: datetime, limit: int = 40
) -> list[RecordsRequest]:
    """Requests an email could plausibly be about: submitted (or later), not long closed.
    Requests at agencies whose email/portal domain matches the sender come first."""
    reqs = list(
        session.execute(
            select(RecordsRequest)
            .where(
                RecordsRequest.status.not_in([RequestStatus.DRAFTED, RequestStatus.WITHDRAWN]),
                or_(RecordsRequest.closed_at.is_(None),
                    RecordsRequest.closed_at > now - RECENTLY_CLOSED),
            )
            .order_by(RecordsRequest.submitted_at.desc().nulls_last())
        ).scalars()
    )  # fmt: skip
    dom = sender_domain(msg.from_addr)

    def domain_hit(r: RecordsRequest) -> bool:
        return bool(dom) and any(
            dom == d or dom.endswith("." + d) or d.endswith("." + dom)
            for d in _agency_domains(r.agency)
        )

    reqs.sort(key=lambda r: not domain_hit(r))  # stable: domain hits first
    return reqs[:limit]
