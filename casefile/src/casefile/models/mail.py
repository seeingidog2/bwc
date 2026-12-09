from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from casefile.enums import InboundStatus
from casefile.models.base import Base, created_at, enum_check, pk


class InboundEmail(Base):
    """One received email: the review queue and the idempotency key for ingestion."""

    __tablename__ = "inbound_email"
    __table_args__ = (
        enum_check("status", InboundStatus),
        Index("ix_inbound_email_status", "status"),
        Index("ix_inbound_email_thread_id", "thread_id"),
    )

    id: Mapped[int] = pk()
    source: Mapped[str] = mapped_column(String(16))  # gmail | eml
    message_id: Mapped[str] = mapped_column(Text, unique=True)  # gmail id or Message-ID/sha
    thread_id: Mapped[str | None] = mapped_column(Text)
    raw_sha256: Mapped[str] = mapped_column(String(64))
    raw_path: Mapped[str | None] = mapped_column(Text)
    from_addr: Mapped[str | None] = mapped_column(Text)
    to_addr: Mapped[str | None] = mapped_column(Text)
    subject: Mapped[str | None] = mapped_column(Text)
    received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    body_text: Mapped[str] = mapped_column(Text, default="")
    links: Mapped[list[str]] = mapped_column(JSONB, default=list)
    attachments: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)

    status: Mapped[str] = mapped_column(String(16), default=InboundStatus.NEW)
    match_method: Mapped[str | None] = mapped_column(Text)  # thread | portal_ref | llm | human
    matched_request_id: Mapped[int | None] = mapped_column(ForeignKey("records_request.id"))
    classification: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    confidence: Mapped[float | None]
    review_reasons: Mapped[list[str]] = mapped_column(JSONB, default=list)
    llm_meta: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)  # model, tokens, cost
    error: Mapped[str | None] = mapped_column(Text)

    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reviewed_by: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at()
