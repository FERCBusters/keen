"""SWOT analysis: items and their relationships to other records."""

from __future__ import annotations

import uuid
from datetime import date, datetime

from mosp.core.datetime_utils import utc_now_naive as utcnow
from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class IsmsSwot(Base):
    __tablename__ = "isms_swot"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    response: Mapped[str] = mapped_column(Text, nullable=False, default="")
    kind: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    significance: Mapped[int] = mapped_column(
        Integer, nullable=False, default=3, index=True
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="defined", index=True
    )
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("isms_swot.id", ondelete="RESTRICT"), index=True
    )
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    start_date: Mapped[date | None] = mapped_column(Date)
    target_date: Mapped[date | None] = mapped_column(Date, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    __table_args__ = (
        CheckConstraint(
            "kind in ('strength','weakness','opportunity','threat')",
            name="ck_swot_kind",
        ),
        CheckConstraint("significance between 1 and 5", name="ck_swot_significance"),
        CheckConstraint(
            "status in ('defined','planned','in_progress','under_review','completed','deferred','superseded')",
            name="ck_swot_status",
        ),
        CheckConstraint("parent_id <> id", name="ck_swot_parent"),
        CheckConstraint("target_date >= start_date", name="ck_swot_dates"),
    )


class IsmsSwotLink(Base):
    __tablename__ = "isms_swot_links"
    swot_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_swot.id", ondelete="CASCADE"),
        primary_key=True,
    )
    target_type: Mapped[str] = mapped_column(String(24), primary_key=True)
    target_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    __table_args__ = (
        Index("ix_swot_link_target", "target_type", "target_id"),
        CheckConstraint(
            "target_type in ('objective','document','asset','person','vendor','risk')",
            name="ck_swot_link_type",
        ),
    )
