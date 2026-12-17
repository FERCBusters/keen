"""PESTLE(E) impact assessment: items and their relevance to clauses and
controls."""

from __future__ import annotations

import uuid
from datetime import datetime

from mosp.core.datetime_utils import utc_now_naive as utcnow
from sqlalchemy import DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base


class PestleRelevanceLevel(Base):
    __tablename__ = "pestle_relevance_levels"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    code: Mapped[str] = mapped_column(
        String(16), unique=True, nullable=False, index=True
    )
    label: Mapped[str] = mapped_column(String(32), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )


class PestleItem(Base):
    __tablename__ = "pestle_items"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    framework_slug: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    lens: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    item: Mapped[str] = mapped_column(Text, nullable=False, default="")
    overall_relevance_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("pestle_relevance_levels.id"),
        nullable=False,
        index=True,
    )
    rationale: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    overall_relevance = relationship("PestleRelevanceLevel")
    created_by = relationship("User", foreign_keys=[created_by_user_id])
    clause_links = relationship(
        "PestleClauseRelevance",
        back_populates="pestle_item",
        cascade="all, delete-orphan",
    )
    control_links = relationship(
        "PestleControlRelevance",
        back_populates="pestle_item",
        cascade="all, delete-orphan",
    )
    affected_links = relationship(
        "AffectedLink",
        back_populates="pestle_item",
        cascade="all, delete-orphan",
        order_by="AffectedLink.created_at, AffectedLink.id",
    )


class PestleClauseRelevance(Base):
    __tablename__ = "pestle_clause_relevance"

    pestle_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("pestle_items.id", ondelete="CASCADE"),
        primary_key=True,
    )
    clause_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("framework_clauses.id", ondelete="CASCADE"),
        primary_key=True,
    )
    relevance_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("pestle_relevance_levels.id"),
        nullable=False,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    pestle_item = relationship("PestleItem", back_populates="clause_links")
    clause = relationship("FrameworkClause")
    relevance = relationship("PestleRelevanceLevel")


class PestleControlRelevance(Base):
    """How relevant an item is to one control, as PestleClauseRelevance is for a clause."""

    __tablename__ = "pestle_control_relevance"

    pestle_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("pestle_items.id", ondelete="CASCADE"),
        primary_key=True,
    )
    control_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("control_items.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    relevance_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("pestle_relevance_levels.id"),
        nullable=False,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    pestle_item = relationship("PestleItem", back_populates="control_links")
    control = relationship("ControlItem")
    relevance = relationship("PestleRelevanceLevel")
