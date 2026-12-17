"""The risk register: risks with their framework-specific control and clause
links, the people, vendors and assets they affect, the register's
settings and the reusable risk library."""

from __future__ import annotations

import uuid
from datetime import date, datetime

from mosp.core.datetime_utils import utc_now_naive as utcnow
from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base


class Risk(Base):
    __tablename__ = "risks"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    asset_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("risk_assets.id"), nullable=False, index=True
    )
    # A short name for the register; the threat summary carries the detail.
    title: Mapped[str] = mapped_column(
        String(256), nullable=False, default="", server_default=""
    )
    # CIA associations; a general register entry has none.
    risk_types: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    risk_owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    threat_summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    risk_score: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    residual_risk_score: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    # The conventional 5x5 register ratings, from which the risk scores and
    # the three-factor score columns follow.
    register_likelihood: Mapped[int | None] = mapped_column(Integer, nullable=True)
    register_impact: Mapped[int | None] = mapped_column(Integer, nullable=True)
    register_residual_likelihood: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )
    register_residual_impact: Mapped[int | None] = mapped_column(Integer, nullable=True)
    treatment_strategy: Mapped[str] = mapped_column(
        String(32), nullable=False, default=""
    )
    treatment_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="open"
    )
    treatment_plan: Mapped[str] = mapped_column(Text, nullable=False, default="")
    treatment_due_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    # When the treatment status last became closed; empty while it is not.
    # services.risks.set_treatment_status keeps the two together.
    closed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    mitigator_context: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    asset = relationship("RiskAsset", back_populates="risks")
    risk_owner_role_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_org_nodes.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    owner_role = relationship("IsmsOrgNode", foreign_keys=[risk_owner_role_id])
    owner = relationship("User", foreign_keys=[risk_owner_user_id])
    created_by = relationship("User", foreign_keys=[created_by_user_id])
    control_links = relationship(
        "RiskControlLink", back_populates="risk", cascade="all, delete-orphan"
    )
    clause_links = relationship(
        "RiskClauseLink", back_populates="risk", cascade="all, delete-orphan"
    )
    affected_links = relationship(
        "AffectedLink",
        back_populates="risk",
        cascade="all, delete-orphan",
        order_by="AffectedLink.created_at, AffectedLink.id",
    )

    __table_args__ = (
        CheckConstraint(
            "risk_owner_user_id IS NULL OR risk_owner_role_id IS NULL",
            name="ck_risks_one_owner",
        ),
        CheckConstraint(
            "register_likelihood between 1 and 5", name="ck_risks_register_likelihood"
        ),
        CheckConstraint(
            "register_impact between 1 and 5", name="ck_risks_register_impact"
        ),
        CheckConstraint(
            "register_residual_likelihood between 1 and 5",
            name="ck_risks_register_residual_likelihood",
        ),
        CheckConstraint(
            "register_residual_impact between 1 and 5",
            name="ck_risks_register_residual_impact",
        ),
    )


class RiskRegisterSettings(Base):
    __tablename__ = "risk_register_settings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    low_max: Mapped[int] = mapped_column(Integer, nullable=False, default=4)
    moderate_max: Mapped[int] = mapped_column(Integer, nullable=False, default=9)
    high_max: Mapped[int] = mapped_column(Integer, nullable=False, default=16)


class AffectedLink(Base):
    """Who or what a risk or a PESTLE(E) item affects.

    A link has exactly one owner (a risk or a PESTLE(E) item) and exactly one
    target (a person, a vendor or an asset); it disappears with either.
    """

    __tablename__ = "affected_links"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    risk_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("risks.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    pestle_item_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("pestle_items.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    person_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_people.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    vendor_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_vendors.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    asset_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("risk_assets.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )

    risk = relationship("Risk", back_populates="affected_links")
    pestle_item = relationship("PestleItem", back_populates="affected_links")
    person = relationship("IsmsPerson")
    vendor = relationship("IsmsVendor")
    asset = relationship("RiskAsset")

    __table_args__ = (
        CheckConstraint(
            "(CASE WHEN risk_id IS NULL THEN 0 ELSE 1 END)"
            " + (CASE WHEN pestle_item_id IS NULL THEN 0 ELSE 1 END) = 1",
            name="ck_affected_links_one_owner",
        ),
        CheckConstraint(
            "(CASE WHEN person_id IS NULL THEN 0 ELSE 1 END)"
            " + (CASE WHEN vendor_id IS NULL THEN 0 ELSE 1 END)"
            " + (CASE WHEN asset_id IS NULL THEN 0 ELSE 1 END) = 1",
            name="ck_affected_links_one_target",
        ),
    )


class RiskLibraryEntry(Base):
    __tablename__ = "risk_library_entries"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    name: Mapped[str] = mapped_column(String(256), nullable=False, unique=True)
    threat_summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # "risk" templates seed register entries (with or without CIA types);
    # "pestle" templates seed PESTLE(E) items.
    method: Mapped[str] = mapped_column(
        String(16), nullable=False, default="risk", server_default="risk"
    )
    pestle_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="", server_default=""
    )
    lens: Mapped[str] = mapped_column(
        String(16), nullable=False, default="", server_default=""
    )
    risk_types: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    treatment_guidance: Mapped[str] = mapped_column(Text, nullable=False, default="")
    suggested_assessment: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )


class RiskControlLink(Base):
    __tablename__ = "risk_control_links"

    risk_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("risks.id", ondelete="CASCADE"),
        primary_key=True,
    )
    framework_slug: Mapped[str] = mapped_column(
        String(64), primary_key=True, nullable=False, index=True
    )
    control_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("control_items.id", ondelete="CASCADE"),
        primary_key=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )

    risk = relationship("Risk", back_populates="control_links")
    control = relationship("ControlItem")


class RiskClauseLink(Base):
    """A framework clause a risk bears on, as RiskControlLink is for a control."""

    __tablename__ = "risk_clause_links"

    risk_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("risks.id", ondelete="CASCADE"),
        primary_key=True,
    )
    framework_slug: Mapped[str] = mapped_column(
        String(64), primary_key=True, nullable=False, index=True
    )
    clause_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("framework_clauses.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )

    risk = relationship("Risk", back_populates="clause_links")
    clause = relationship("FrameworkClause")
