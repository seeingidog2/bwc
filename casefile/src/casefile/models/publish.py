from datetime import date, datetime
from typing import Any

from sqlalchemy import BigInteger, Date, DateTime, ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from casefile.models.base import Base, created_at, pk


class Video(Base):
    """A published YouTube video. Uploaded by hand in Studio, then linked here (M9)."""

    __tablename__ = "video"

    id: Mapped[int] = pk()
    youtube_id: Mapped[str | None] = mapped_column(Text, unique=True)
    title: Mapped[str] = mapped_column(Text)  # the youtube_id until the first sync
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    title_variants: Mapped[list[str]] = mapped_column(JSONB, default=list)
    thumbnail_variants: Mapped[list[str]] = mapped_column(JSONB, default=list)
    created_at: Mapped[datetime] = created_at()
    # From the Data API on each sync
    channel_id: Mapped[str | None] = mapped_column(Text)
    privacy_status: Mapped[str | None] = mapped_column(Text)  # public | unlisted | private
    duration_s: Mapped[float | None]
    # Lifetime counters (views, likes, comments): real time, unlike the daily analytics
    lifetime: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sync_note: Mapped[str | None] = mapped_column(Text)  # why analytics are missing or partial
    # Which export bundle the episode was cut from (manifest.json sha256 + where it was)
    linked_by: Mapped[str | None] = mapped_column(Text)
    export_manifest_sha256: Mapped[str | None] = mapped_column(String(64))
    export_path: Mapped[str | None] = mapped_column(Text)


class VideoCase(Base):
    __tablename__ = "video_case"

    video_id: Mapped[int] = mapped_column(
        ForeignKey("video.id", ondelete="CASCADE"), primary_key=True
    )
    case_id: Mapped[int] = mapped_column(ForeignKey("cases.id"), primary_key=True)


class VideoMetric(Base):
    __tablename__ = "video_metric"

    video_id: Mapped[int] = mapped_column(
        ForeignKey("video.id", ondelete="CASCADE"), primary_key=True
    )
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    views: Mapped[int | None] = mapped_column(BigInteger)
    watch_minutes: Mapped[float | None]
    avg_view_duration_s: Mapped[float | None]
    subscribers_gained: Mapped[int | None]
    estimated_revenue: Mapped[float | None]  # USD; None when not monetized / no access
    raw: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    fetched_at: Mapped[datetime] = created_at()  # last (re)fetch: recent days get revised
