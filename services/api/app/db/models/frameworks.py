"""Frameworks, their controls and clauses, who owns them, and how they
relate: within a framework, and across frameworks."""

from __future__ import annotations

import uuid
from datetime import datetime

from mosp.core.datetime_utils import utc_now_naive as utcnow
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base


class Framework(Base):
    __tablename__ = "frameworks"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    slug: Mapped[str] = mapped_column(
        String(64), unique=True, nullable=False
    )  # e.g. iso_27001_2022
    name: Mapped[str | None] = mapped_column(String(256), nullable=True)
    version: Mapped[str | None] = mapped_column(String(128), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    upstream_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )


class ControlItem(Base):
    __tablename__ = "control_items"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    framework_slug: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    type: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # clause | annex_control | custom
    ref: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    title: Mapped[str | None] = mapped_column(
        String(256), nullable=True
    )  # org-provided (SoA import)
    in_scope: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    tags: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    meta: Mapped[dict] = mapped_column("metadata", JSONB, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )

    clause_links = relationship(
        "ControlClauseLink", back_populates="control", cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint("framework_slug", "type", "ref", name="uq_controlitem_ref"),
    )


class CrossFrameworkControlLink(Base):
    """One-way, one-hop evidence inheritance between framework controls."""

    __tablename__ = "cross_framework_control_links"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    source_control_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("control_items.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    target_control_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("control_items.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    rationale: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    source = relationship("ControlItem", foreign_keys=[source_control_id])
    target = relationship("ControlItem", foreign_keys=[target_control_id])
    __table_args__ = (
        UniqueConstraint(
            "source_control_id", "target_control_id", name="uq_cross_framework_link"
        ),
        CheckConstraint(
            "source_control_id <> target_control_id", name="ck_cross_framework_distinct"
        ),
    )


class OsaControlMapping(Base):
    """Frozen OSA clause-to-NIST memberships; administrator nodes remain ordinary controls."""

    __tablename__ = "osa_control_mappings"
    control_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("control_items.id", ondelete="CASCADE"),
        primary_key=True,
    )
    nist_ref: Mapped[str] = mapped_column(String(64), primary_key=True, index=True)


class FrameworkClause(Base):
    __tablename__ = "framework_clauses"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    framework_slug: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    ref: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    parent_clause_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("framework_clauses.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    meta: Mapped[dict] = mapped_column("metadata", JSONB, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    parent = relationship(
        "FrameworkClause", remote_side=[id], back_populates="children"
    )
    children = relationship(
        "FrameworkClause",
        back_populates="parent",
        cascade="all, delete-orphan",
        order_by="FrameworkClause.sort_order, FrameworkClause.ref",
    )
    control_links = relationship(
        "ControlClauseLink", back_populates="clause", cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint("framework_slug", "ref", name="uq_framework_clause_ref"),
    )


class ControlOwner(Base):
    """A person answerable for a control or a clause; each has any number."""

    __tablename__ = "control_owners"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    control_item_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("control_items.id", ondelete="CASCADE"),
        nullable=True,
    )
    clause_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("framework_clauses.id", ondelete="CASCADE"),
        nullable=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "(control_item_id IS NULL) <> (clause_id IS NULL)",
            name="ck_control_owners_target",
        ),
        UniqueConstraint(
            "control_item_id", "user_id", name="uq_control_owners_control"
        ),
        UniqueConstraint("clause_id", "user_id", name="uq_control_owners_clause"),
        Index("ix_control_owners_user", "user_id"),
    )


class ControlClauseLink(Base):
    __tablename__ = "control_clause_links"

    control_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("control_items.id", ondelete="CASCADE"),
        primary_key=True,
    )
    clause_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("framework_clauses.id", ondelete="CASCADE"),
        primary_key=True,
    )
    applicability: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    control = relationship("ControlItem", back_populates="clause_links")
    clause = relationship("FrameworkClause", back_populates="control_links")

    __table_args__ = (
        CheckConstraint(
            "applicability in ('applicable','partially_applicable')",
            name="ck_control_clause_links_applicability",
        ),
    )
