from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from casefile.enums import (
    Act,
    ActorKind,
    CardKind,
    CitationKind,
    FlagKind,
    FlagStatus,
    Layout,
    RecordKind,
    RedactionKind,
    RedactionSource,
    RedactionStatus,
    ShotKind,
    SourceKind,
)
from casefile.models.base import Base, created_at, enum_check, pk


class Asset(Base):
    __tablename__ = "asset"
    __table_args__ = (enum_check("kind", RecordKind), enum_check("screen_kind", SourceKind))

    id: Mapped[int] = pk()
    case_id: Mapped[int] = mapped_column(ForeignKey("cases.id"), index=True)
    request_id: Mapped[int | None] = mapped_column(ForeignKey("records_request.id"), index=True)
    kind: Mapped[str] = mapped_column(String(16))
    uri: Mapped[str] = mapped_column(Text)  # file:///... or gs://...
    sha256: Mapped[str] = mapped_column(String(64), unique=True)
    bytes: Mapped[int | None]
    duration_s: Mapped[float | None]
    device_id: Mapped[str | None] = mapped_column(Text)
    recorded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source_url: Mapped[str | None] = mapped_column(Text)
    original_filename: Mapped[str | None] = mapped_column(Text)
    meta: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)  # ffprobe output etc.
    # Production hand-off (M6)
    person_id: Mapped[int | None] = mapped_column(  # wearer / unit owner
        ForeignKey("case_person.id", ondelete="SET NULL")
    )
    screen_kind: Mapped[str | None] = mapped_column(String(16))  # needed when kind is "other"
    # {"by", "at", "note", "digest"}: a human watched the file with every redaction track shown
    # and found nothing missing. Valid only while "digest" matches the tracks (M8).
    redaction_signoff: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = created_at()


class SpeakerMap(Base):
    """Diarization label → person, per asset. person_id NULL = leave these lines out of captions.
    speaker "" stands for segments without a label (transcribed without diarization)."""

    __tablename__ = "speaker_map"
    __table_args__ = (UniqueConstraint("asset_id", "speaker", name="asset_speaker"),)

    id: Mapped[int] = pk()
    asset_id: Mapped[int] = mapped_column(ForeignKey("asset.id", ondelete="CASCADE"))
    speaker: Mapped[str] = mapped_column(Text)
    person_id: Mapped[int | None] = mapped_column(ForeignKey("case_person.id", ondelete="CASCADE"))
    mapped_by: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at()


class CaseEvent(Base):
    """A beat on the case timeline (chapter line, act starts). Placed at a moment in a source
    (asset + its own time), or at a wall-clock time when no footage covers it."""

    __tablename__ = "case_event"
    __table_args__ = (
        enum_check("act", Act),
        CheckConstraint(
            "(asset_id IS NOT NULL AND t_asset IS NOT NULL) OR at IS NOT NULL", name="placed"
        ),
    )

    id: Mapped[int] = pk()
    case_id: Mapped[int] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"), index=True)
    act: Mapped[str] = mapped_column(String(16))
    title: Mapped[str] = mapped_column(Text)
    detail: Mapped[str | None] = mapped_column(Text)
    asset_id: Mapped[int | None] = mapped_column(ForeignKey("asset.id", ondelete="CASCADE"))
    t_asset: Mapped[float | None]
    at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at()


class TranscriptSegment(Base):
    __tablename__ = "transcript_segment"
    __table_args__ = (
        CheckConstraint("t_end >= t_start", name="t_order"),
        Index("ix_transcript_segment_asset_t", "asset_id", "t_start"),
    )

    id: Mapped[int] = pk()
    asset_id: Mapped[int] = mapped_column(ForeignKey("asset.id", ondelete="CASCADE"))
    t_start: Mapped[float]
    t_end: Mapped[float]
    speaker: Mapped[str | None] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)
    words: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)  # [{w,start,end,p}]
    model: Mapped[str] = mapped_column(Text)


class Flag(Base):
    """A suggestion (PII/profanity/face) that a human must confirm or reject."""

    __tablename__ = "flag"
    __table_args__ = (
        enum_check("kind", FlagKind),
        enum_check("status", FlagStatus),
        CheckConstraint("t_end >= t_start", name="t_order"),
        CheckConstraint(
            "(status = 'suggested') = (reviewed_at IS NULL)", name="reviewed_iff_decided"
        ),
        Index("ix_flag_asset_status", "asset_id", "status"),
    )

    id: Mapped[int] = pk()
    asset_id: Mapped[int] = mapped_column(ForeignKey("asset.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(16))
    t_start: Mapped[float]
    t_end: Mapped[float]
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)  # matched text, bbox...
    detector: Mapped[str] = mapped_column(Text)  # wordlist:v1, regex:phone, ner:spacy...
    status: Mapped[str] = mapped_column(String(16), default=FlagStatus.SUGGESTED)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reviewed_by: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at()


class SyncOffset(Base):
    """asset time = ref_asset time + offset_s."""

    __tablename__ = "sync_offset"
    __table_args__ = (UniqueConstraint("case_id", "asset_id", name="case_asset"),)

    id: Mapped[int] = pk()
    case_id: Mapped[int] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"))
    asset_id: Mapped[int] = mapped_column(ForeignKey("asset.id", ondelete="CASCADE"))
    ref_asset_id: Mapped[int] = mapped_column(ForeignKey("asset.id", ondelete="CASCADE"))
    offset_s: Mapped[float]
    peak_ratio: Mapped[float | None]  # correlation peak / next-best peak; confidence proxy
    confident: Mapped[bool] = mapped_column(default=False, server_default="false")
    method: Mapped[str] = mapped_column(Text, default="fft_xcorr")
    meta: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    created_at: Mapped[datetime] = created_at()


class CutShot(Base):
    """One shot of the episode cut list (M7), in play order.

    Footage shots are stored in the *active asset's own time* (t_in/t_out), not on the incident
    clock, so changing t0 or re-syncing never moves a shot off the footage it was cut from.
    The export converts to incident time. Card shots are full-screen cards with a duration."""

    __tablename__ = "cut_shot"
    __table_args__ = (
        enum_check("kind", ShotKind),
        enum_check("layout", Layout),
        enum_check("card", CardKind),
        CheckConstraint(
            "(kind = 'footage' AND active_asset_id IS NOT NULL AND t_out > t_in"
            " AND card IS NULL)"
            " OR (kind = 'card' AND card IS NOT NULL AND duration_s > 0)",
            name="shape",
        ),
        Index("ix_cut_shot_case_position", "case_id", "position"),
    )

    id: Mapped[int] = pk()
    case_id: Mapped[int] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(8))
    # footage
    active_asset_id: Mapped[int | None] = mapped_column(ForeignKey("asset.id", ondelete="CASCADE"))
    t_in: Mapped[float | None]
    t_out: Mapped[float | None]
    asset_ids: Mapped[list[int]] = mapped_column(JSONB, default=list)  # shown, tile order
    layout: Mapped[str] = mapped_column(String(8), default="single", server_default="single")
    captions: Mapped[bool] = mapped_column(default=True, server_default="true")
    location: Mapped[str | None] = mapped_column(Text)  # None: no lower-third; "": city only
    jump_note: Mapped[str | None] = mapped_column(Text)
    # card
    card: Mapped[str | None] = mapped_column(String(16))
    duration_s: Mapped[float | None]
    created_by: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at()


class ScriptDraft(Base):
    """LLM- or human-written narration. Always a draft until a human marks it reviewed.

    M7: a draft placed on a cut shot (shot_id, at_s) is one narration block. Approving sets
    is_draft False and records who; changing the text makes it a draft again and drops the
    voice take (tts), which no longer matches."""

    __tablename__ = "script_draft"
    __table_args__ = (
        enum_check("author", ActorKind),
        CheckConstraint("is_draft OR approved_by IS NOT NULL", name="approved_has_reviewer"),
    )

    id: Mapped[int] = pk()
    case_id: Mapped[int] = mapped_column(ForeignKey("cases.id"), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    author: Mapped[str] = mapped_column(String(8))
    model: Mapped[str | None] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    is_draft: Mapped[bool] = mapped_column(default=True)
    shot_id: Mapped[int | None] = mapped_column(ForeignKey("cut_shot.id", ondelete="SET NULL"))
    at_s: Mapped[float] = mapped_column(default=0.0, server_default="0")
    approved_by: Mapped[str | None] = mapped_column(Text)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # {"path", "sha256", "voice_id", "model", "chars", "duration_s", "text_sha256", "at"}
    tts: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    llm_meta: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    created_at: Mapped[datetime] = created_at()


class ScriptCitation(Base):
    """Links a claim (character span of the draft) to its source."""

    __tablename__ = "script_citation"
    __table_args__ = (
        enum_check("kind", CitationKind),
        CheckConstraint(
            "(kind IN ('transcript', 'asset_time')"
            " AND asset_id IS NOT NULL AND t_start IS NOT NULL)"
            " OR (kind = 'report_page' AND asset_id IS NOT NULL AND page IS NOT NULL)"
            " OR (kind = 'url' AND url IS NOT NULL)",
            name="source_present",
        ),
    )

    id: Mapped[int] = pk()
    draft_id: Mapped[int] = mapped_column(ForeignKey("script_draft.id", ondelete="CASCADE"))
    span_start: Mapped[int]
    span_end: Mapped[int]
    kind: Mapped[str] = mapped_column(String(16))
    asset_id: Mapped[int | None] = mapped_column(ForeignKey("asset.id"))
    segment_id: Mapped[int | None] = mapped_column(ForeignKey("transcript_segment.id"))
    t_start: Mapped[float | None]
    t_end: Mapped[float | None]
    page: Mapped[int | None]
    url: Mapped[str | None] = mapped_column(Text)
    quote: Mapped[str | None] = mapped_column(Text)


class RedactionTrack(Base):
    """A region to blur over time in one file: a detector suggestion or a box drawn by hand.

    boxes: [[t, x, y, w, h], ...] keyframes, t in the asset's own time (t=0 = first audio
    sample, as everywhere), x/y/w/h normalized to the frame. Between keyframes the box is
    interpolated; it holds `hold_s` past either end. Decisions are human: pending until then.
    """

    __tablename__ = "redaction_track"
    __table_args__ = (
        enum_check("kind", RedactionKind),
        enum_check("status", RedactionStatus),
        enum_check("source", RedactionSource),
        CheckConstraint("t_end >= t_start", name="t_order"),
        CheckConstraint(
            "(status = 'pending') = (decided_at IS NULL)", name="decided_iff_not_pending"
        ),
        Index("ix_redaction_track_asset_status", "asset_id", "status"),
    )

    id: Mapped[int] = pk()
    asset_id: Mapped[int] = mapped_column(ForeignKey("asset.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(16))
    source: Mapped[str] = mapped_column(String(16))
    detector: Mapped[str | None] = mapped_column(Text)  # model + recipe, for auto tracks
    t_start: Mapped[float]
    t_end: Mapped[float]
    boxes: Mapped[list[list[float]]] = mapped_column(JSONB)
    hold_s: Mapped[float] = mapped_column(default=0.3)
    score_max: Mapped[float | None]
    hits: Mapped[int] = mapped_column(Integer, default=0)
    thumb: Mapped[str | None] = mapped_column(Text)  # path to a JPEG crop (local only)
    status: Mapped[str] = mapped_column(String(16), default=RedactionStatus.PENDING)
    note: Mapped[str | None] = mapped_column(Text)
    decided_by: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at()
