from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    Time,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from casefile.enums import (
    ActorKind,
    AgencyType,
    CaseStatus,
    DispositionStatus,
    EventKind,
    ItemStatus,
    PersonRole,
    PortalType,
    RecordKind,
    RequestStatus,
    ScreenRole,
)
from casefile.models.base import Base, created_at, enum_check, pk


class Agency(Base):
    __tablename__ = "agency"
    __table_args__ = (
        UniqueConstraint("state", "name"),
        enum_check("portal_type", PortalType),
        enum_check("agency_type", AgencyType),
        CheckConstraint("length(state) = 2", name="state_len"),
    )

    id: Mapped[int] = pk()
    state: Mapped[str] = mapped_column(String(2))
    name: Mapped[str] = mapped_column(Text)
    county: Mapped[str | None] = mapped_column(Text)
    agency_type: Mapped[str] = mapped_column(String(16), default=AgencyType.OTHER)
    portal_type: Mapped[str] = mapped_column(String(16), default=PortalType.UNKNOWN)
    portal_url: Mapped[str | None] = mapped_column(Text)  # "TODO" until filled by hand
    records_email: Mapped[str | None] = mapped_column(Text)
    fee_notes: Mapped[str | None] = mapped_column(Text)
    # NULL = use the configured default
    max_open: Mapped[int | None] = mapped_column(Integer)
    max_new_per_week: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = created_at()

    requests: Mapped[list["RecordsRequest"]] = relationship(back_populates="agency")


class Case(Base):
    # "case" is an SQL reserved word; plural avoids quoting it in every hand-written query.
    __tablename__ = "cases"
    __table_args__ = (
        enum_check("status", CaseStatus),
        enum_check("disposition_status", DispositionStatus),
        CheckConstraint("lat BETWEEN -90 AND 90", name="lat_range"),
        CheckConstraint("lon BETWEEN -180 AND 180", name="lon_range"),
    )

    id: Mapped[int] = pk()
    slug: Mapped[str] = mapped_column(Text, unique=True)
    title: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(String(2))
    incident_date: Mapped[date | None] = mapped_column(Date)
    incident_time_approx: Mapped[time | None] = mapped_column(Time)
    location_text: Mapped[str | None] = mapped_column(Text)
    incident_ref: Mapped[str | None] = mapped_column(Text)  # agency case/report number
    lat: Mapped[float | None]
    lon: Mapped[float | None]
    source_links: Mapped[list[str]] = mapped_column(JSONB, default=list)
    newsworthiness_score: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(24), default=CaseStatus.CANDIDATE)
    disposition_status: Mapped[str] = mapped_column(String(24), default=DispositionStatus.UNKNOWN)
    notes: Mapped[str | None] = mapped_column(Text)
    # Production hand-off (M6). The incident clock: every `t` in the exported case file is
    # seconds from incident_t0. Placing the footage on it needs either an anchor (this moment
    # in that asset is t0) or recorded_at clocks.
    incident_t0: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    timezone: Mapped[str | None] = mapped_column(Text)  # IANA, e.g. America/Chicago
    t0_anchor_asset_id: Mapped[int | None] = mapped_column(
        ForeignKey("asset.id", ondelete="SET NULL", use_alter=True)
    )
    t0_anchor_s: Mapped[float | None]
    incident_type: Mapped[str | None] = mapped_column(Text)  # "Vehicle pursuit"
    city: Mapped[str | None] = mapped_column(Text)
    county: Mapped[str | None] = mapped_column(Text)
    # Shown on screen; defaults to the agency of the case's records requests (footage from a
    # public release has no request).
    agency_label: Mapped[str | None] = mapped_column(Text)
    advisory: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    fictional: Mapped[bool] = mapped_column(default=False, server_default="false")
    created_at: Mapped[datetime] = created_at()

    people: Mapped[list["CasePerson"]] = relationship(back_populates="case")
    requests: Mapped[list["RecordsRequest"]] = relationship(back_populates="case")


class CasePerson(Base):
    __tablename__ = "case_person"
    __table_args__ = (
        enum_check("role", PersonRole),
        enum_check("screen_role", ScreenRole),
        CheckConstraint("age BETWEEN 0 AND 130", name="age_range"),
    )

    id: Mapped[int] = pk()
    case_id: Mapped[int] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(Text)  # real name: never leaves casefile
    role: Mapped[str] = mapped_column(String(16))
    notes: Mapped[str | None] = mapped_column(Text)
    # What the video shows instead of the name ("Deputy A", "Driver"); real names only for
    # people publicly charged (style guide, honesty rules).
    label: Mapped[str | None] = mapped_column(Text)
    screen_role: Mapped[str | None] = mapped_column(String(16))
    unit: Mapped[str | None] = mapped_column(Text)
    age: Mapped[int | None] = mapped_column(Integer)
    publicly_charged: Mapped[bool] = mapped_column(default=False, server_default="false")

    case: Mapped[Case] = relationship(back_populates="people")


class RecordsRequest(Base):
    __tablename__ = "records_request"
    __table_args__ = (
        enum_check("status", RequestStatus),
        CheckConstraint("fee_quoted >= 0", name="fee_quoted_nonneg"),
        CheckConstraint("fee_paid >= 0", name="fee_paid_nonneg"),
        # An approved/submitted request must carry the hash of the body that was approved.
        CheckConstraint(
            "status IN ('drafted', 'withdrawn') OR approved_body_sha256 IS NOT NULL",
            name="approved_hash_present",
        ),
        Index("ix_records_request_agency_status", "agency_id", "status"),
        Index("ix_records_request_follow_up_at", "follow_up_at"),
    )

    id: Mapped[int] = pk()
    case_id: Mapped[int] = mapped_column(ForeignKey("cases.id"), index=True)
    agency_id: Mapped[int] = mapped_column(ForeignKey("agency.id"))
    state: Mapped[str] = mapped_column(String(2))
    statute: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    body_sha256: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(24), default=RequestStatus.DRAFTED)

    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_body_sha256: Mapped[str | None] = mapped_column(String(64))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fulfilled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    follow_up_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    fee_quoted: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    fee_paid: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    denial_basis: Mapped[str | None] = mapped_column(Text)  # statute cited, e.g. "119.071(2)(l)"
    portal_ref: Mapped[str | None] = mapped_column(Text)  # agency's tracking number
    created_at: Mapped[datetime] = created_at()

    case: Mapped[Case] = relationship(back_populates="requests")
    agency: Mapped[Agency] = relationship(back_populates="requests")
    items: Mapped[list["RequestItem"]] = relationship(back_populates="request")
    events: Mapped[list["RequestEvent"]] = relationship(
        back_populates="request", order_by="RequestEvent.id"
    )


class RequestItem(Base):
    __tablename__ = "request_item"
    __table_args__ = (
        UniqueConstraint("request_id", "kind", name="request_kind"),
        enum_check("kind", RecordKind),
        enum_check("status", ItemStatus),
    )

    id: Mapped[int] = pk()
    request_id: Mapped[int] = mapped_column(ForeignKey("records_request.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default=ItemStatus.PENDING)
    notes: Mapped[str | None] = mapped_column(Text)

    request: Mapped[RecordsRequest] = relationship(back_populates="items")


class RequestEvent(Base):
    """Append-only audit log. A DB trigger rejects UPDATE/DELETE/TRUNCATE."""

    __tablename__ = "request_event"
    __table_args__ = (
        enum_check("kind", EventKind),
        enum_check("actor", ActorKind),
        CheckConstraint("confidence IS NULL OR confidence BETWEEN 0 AND 1", name="confidence"),
        Index("ix_request_event_request_id_at", "request_id", "at"),
    )

    id: Mapped[int] = pk()
    request_id: Mapped[int] = mapped_column(ForeignKey("records_request.id"))
    at: Mapped[datetime] = created_at()
    kind: Mapped[str] = mapped_column(String(24))
    from_status: Mapped[str | None] = mapped_column(String(24))
    to_status: Mapped[str | None] = mapped_column(String(24))
    actor: Mapped[str] = mapped_column(String(8))
    actor_name: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[float | None]
    note: Mapped[str | None] = mapped_column(Text)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    # Events produced by one inbound email share this link; idempotency is on inbound_email.
    inbound_email_id: Mapped[int | None] = mapped_column(ForeignKey("inbound_email.id"), index=True)

    request: Mapped[RecordsRequest] = relationship(back_populates="events")
