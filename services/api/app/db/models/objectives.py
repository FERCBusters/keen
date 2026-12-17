"""ISMS objectives and the accounts that resource them."""

from __future__ import annotations

import uuid
from datetime import date, datetime

from mosp.core.datetime_utils import utc_now_naive as utcnow
from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base


class IsmsObjective(Base):
    __tablename__ = "isms_objectives"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    requirement: Mapped[str] = mapped_column(Text, nullable=False, default="")
    goal: Mapped[str] = mapped_column(Text, nullable=False, default="")
    metric: Mapped[str] = mapped_column(Text, nullable=False, default="")
    completion_method: Mapped[str] = mapped_column(Text, nullable=False, default="")
    resource_requirements_text: Mapped[str] = mapped_column(
        Text, nullable=False, default=""
    )
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    start_date: Mapped[date | None] = mapped_column(Date)
    completion_target_date: Mapped[str | None] = mapped_column(
        String(64), nullable=True, index=True
    )
    evaluation_method: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="not_started", index=True
    )
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    owner = relationship("User", foreign_keys=[owner_user_id])
    created_by = relationship("User", foreign_keys=[created_by_user_id])
    resource_users = relationship(
        "IsmsObjectiveResourceUser",
        back_populates="objective",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        CheckConstraint(
            "status in ('not_started','defined','planned','in_progress','under_review','completed','deferred','superseded')",
            name="ck_isms_objectives_status",
        ),
    )


class IsmsObjectiveResourceUser(Base):
    __tablename__ = "isms_objective_resource_users"

    objective_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_objectives.id", ondelete="CASCADE"),
        primary_key=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )

    objective = relationship("IsmsObjective", back_populates="resource_users")
    user = relationship("User")
