"""Workstation and cloud posture: the latest result of each check, the
cloud providers and scopes read, and risks recorded against results."""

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
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class AgentPostureObservation(Base):
    """Latest evidence pointer per agent/provider/scope; deleted with its evidence."""

    __tablename__ = "agent_posture_observations"
    agent_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("keen_agents.id", ondelete="CASCADE"), primary_key=True
    )
    stream_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    event_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("events.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    observed_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    # When KEEN first received this stream's current run of attention results,
    # by its own clock; empty while the stream meets its target.
    attention_since: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class PostureRiskLink(Base):
    """A risk recorded against a posture result; removed with the risk.

    The origin says which posture produced the result: ``workstation`` keys are
    KEEN Agent identities and ``cloud`` keys are cloud providers, such as
    ``aws``. An empty ``subject_key`` means the risk covers the whole check in
    that scope.
    """

    __tablename__ = "posture_risk_links"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    origin: Mapped[str] = mapped_column(String(16), nullable=False)
    origin_key: Mapped[str] = mapped_column(String(96), nullable=False)
    scope_key: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    check_key: Mapped[str] = mapped_column(String(64), nullable=False)
    subject_key: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    risk_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("risks.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    __table_args__ = (
        CheckConstraint(
            "origin IN ('workstation','cloud')", name="ck_posture_risk_origin"
        ),
        UniqueConstraint(
            "origin",
            "origin_key",
            "scope_key",
            "check_key",
            "subject_key",
            "risk_id",
            name="uq_posture_risk_link",
        ),
        Index("ix_posture_risk_links_origin", "origin", "origin_key"),
    )


class CloudProvider(Base):
    """A cloud vendor KEEN reads posture from, and the Vendor that shows it.

    The provider key is the event source, such as ``aws``. Removing the Vendor
    clears the link; the next refresh links or creates one again.
    """

    __tablename__ = "cloud_providers"
    provider: Mapped[str] = mapped_column(String(32), primary_key=True)
    vendor_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_vendors.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    attempted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    error: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    refresh_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime, nullable=True
    )
    activity_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    activity_error: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    activity_truncated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )


class CloudPostureScope(Base):
    """The latest checks and identities for one account, subscription or
    project. Rows not refreshed for a while are removed."""

    __tablename__ = "cloud_posture_scopes"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    provider: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("cloud_providers.provider", ondelete="CASCADE"),
        nullable=False,
    )
    scope_key: Mapped[str] = mapped_column(String(128), nullable=False)
    label: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    # What the scope is, such as "tenant", when it differs from the
    # provider's usual scope.
    kind: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    checked_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    checks: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    identities: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    __table_args__ = (
        UniqueConstraint("provider", "scope_key", name="uq_cloud_posture_scope"),
    )
