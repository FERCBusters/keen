"""Evidence: collected events, the artifacts kept with them, the controls
they map to, and each control's evidence counts."""

from __future__ import annotations

import uuid
from datetime import datetime

from mosp.core.datetime_utils import utc_now_naive as utcnow
from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base


class Event(Base):
    __tablename__ = "events"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )

    timestamp: Mapped[datetime] = mapped_column(DateTime, index=True, nullable=False)
    # Snapshots survive connection deletion and identify the origin of historical evidence.
    connection_id: Mapped[str | None] = mapped_column(
        String(96), nullable=True, index=True
    )
    connection_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    source: Mapped[str] = mapped_column(
        String(64), index=True, nullable=False
    )  # loki, webhook:something, etc.
    system: Mapped[str | None] = mapped_column(String(128), index=True, nullable=True)
    actor: Mapped[str | None] = mapped_column(String(128), index=True, nullable=True)
    action: Mapped[str | None] = mapped_column(String(128), index=True, nullable=True)
    outcome: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    severity: Mapped[int | None] = mapped_column(Integer, index=True, nullable=True)

    summary: Mapped[str] = mapped_column(Text, nullable=False)
    raw_pointer: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    normalized_payload: Mapped[dict] = mapped_column(
        JSONB, default=dict, nullable=False
    )

    external_id: Mapped[str] = mapped_column(
        String(128), nullable=False
    )  # stable dedupe key per source
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False, index=True
    )

    artifacts = relationship(
        "Artifact", back_populates="event", cascade="all, delete-orphan"
    )
    mappings = relationship(
        "Mapping", back_populates="event", cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint("source", "external_id", name="uq_event_source_external"),
        # Source pages, source-filtered event lists and per-source insights all
        # read one source over a time range.
        Index("ix_events_source_timestamp", "source", "timestamp"),
        # Retention ranks and ages an event by its own date, bounded by the
        # moment Keen collected it (services.evidence_retention._counted).
        Index(
            "ix_events_retention_time",
            sql_text('LEAST("timestamp", created_at)'),
            "id",
        ),
    )


class Artifact(Base):
    __tablename__ = "artifacts"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    event_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("events.id"), nullable=False, index=True
    )

    # Optional lineage (see migration 0002_artifact_lineage)
    parent_artifact_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("artifacts.id"), nullable=True, index=True
    )

    kind: Mapped[str] = mapped_column(
        String(64), nullable=False
    )  # log_line, webhook_payload, json_response, screenshot, ...
    storage_uri: Mapped[str] = mapped_column(
        String(512), nullable=False
    )  # s3://bucket/key
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    content_type: Mapped[str] = mapped_column(
        String(128), nullable=False, default="application/octet-stream"
    )
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    captured_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    captured_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    redaction_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="unknown"
    )

    # Free-form metadata (e.g. lineage notes, tool versions)
    meta: Mapped[dict] = mapped_column("metadata", JSONB, default=dict, nullable=False)

    event = relationship("Event", back_populates="artifacts")
    parent = relationship("Artifact", remote_side=[id], backref="children")


class ControlEvidenceStats(Base):
    __tablename__ = "control_evidence_stats"

    control_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("control_items.id", ondelete="CASCADE"),
        primary_key=True,
    )
    evidence_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_evidence: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    control = relationship("ControlItem")

    __table_args__ = (
        CheckConstraint(
            "evidence_count >= 0",
            name="ck_control_evidence_stats_count_nonnegative",
        ),
    )


class Mapping(Base):
    __tablename__ = "mappings"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    event_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("events.id"), nullable=False, index=True
    )
    control_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("control_items.id"), nullable=False, index=True
    )

    confidence: Mapped[float] = mapped_column(Float, default=0.5, nullable=False)
    method: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # rule | manual | import
    rationale: Mapped[str] = mapped_column(Text, nullable=False, default="")
    mapped_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    mapped_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )

    event = relationship("Event", back_populates="mappings")

    __table_args__ = (
        UniqueConstraint("event_id", "control_item_id", name="uq_mapping_unique"),
    )
