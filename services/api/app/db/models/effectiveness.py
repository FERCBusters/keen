"""Effectiveness measures, their submission secrets and the metric entries
recorded against them."""

from __future__ import annotations

import uuid
from datetime import date, datetime

from mosp.core.datetime_utils import utc_now_naive as utcnow
from sqlalchemy import CheckConstraint, Date, DateTime, Float, ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base


class IsmsEffectivenessMeasure(Base):
    __tablename__ = "isms_effectiveness_measures"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    framework_slug: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    metric_key: Mapped[str | None] = mapped_column(
        String(128), nullable=True, unique=True, index=True
    )
    # The Keen evidence source expected to supply this measure's values, or
    # "other"; new metric entries default to it.
    source_type: Mapped[str] = mapped_column(
        String(64), nullable=False, default="other", server_default="other"
    )
    target_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    target_unit: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    threshold_operator: Mapped[str] = mapped_column(
        String(16), nullable=False, default=""
    )
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    frequency: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False, index=True
    )

    owner = relationship("User", foreign_keys=[owner_user_id])
    created_by = relationship("User", foreign_keys=[created_by_user_id])
    metric_entries = relationship(
        "IsmsEffectivenessMetricEntry",
        back_populates="measure",
        cascade="all, delete-orphan",
        order_by="IsmsEffectivenessMetricEntry.recorded_at",
    )

    __table_args__ = (
        CheckConstraint(
            "threshold_operator in ('','lt','lte','eq','gte','gt')",
            name="ck_isms_effectiveness_threshold_operator",
        ),
    )


class IsmsEffectivenessMeasureSecret(Base):
    """A measure's submission secret, encrypted with KEEN_INTEGRATION_SECRET_KEY.

    Reporting jobs sign submissions with it. It lives apart from the measure so
    that the measure's serialisers, exports and changelog never carry it.
    """

    __tablename__ = "isms_effectiveness_measure_secrets"

    measure_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_effectiveness_measures.id", ondelete="CASCADE"),
        primary_key=True,
    )
    secret_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )


class IsmsEffectivenessMetricEntry(Base):
    __tablename__ = "isms_effectiveness_metric_entries"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    measure_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_effectiveness_measures.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False, index=True
    )
    period_start: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    period_end: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    metric_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    metric_unit: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    qualitative_value: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source_type: Mapped[str] = mapped_column(
        String(64), nullable=False, default="other", index=True
    )
    source_title: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    source_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    source_reference: Mapped[str] = mapped_column(
        String(256), nullable=False, default=""
    )
    source_event_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("events.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    raw_payload: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    measure = relationship("IsmsEffectivenessMeasure", back_populates="metric_entries")
    created_by = relationship("User", foreign_keys=[created_by_user_id])

    __table_args__ = (
        CheckConstraint(
            "metric_value is not null or qualitative_value <> ''",
            name="ck_isms_effectiveness_metric_entry_has_value",
        ),
    )
