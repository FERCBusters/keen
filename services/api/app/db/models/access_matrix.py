"""The access control matrix: who holds which access, and its roles."""

from __future__ import annotations

import uuid
from datetime import datetime

from mosp.core.datetime_utils import utc_now_naive as utcnow
from sqlalchemy import DateTime, ForeignKey, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base


class IsmsAccessControlMatrixEntry(Base):
    __tablename__ = "isms_access_control_matrix_entries"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    task_action: Mapped[str] = mapped_column(Text, nullable=False, default="")
    service_asset_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("risk_assets.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    service_asset = relationship("RiskAsset", foreign_keys=[service_asset_id])
    created_by = relationship("User", foreign_keys=[created_by_user_id])
    role_links = relationship(
        "IsmsAccessControlMatrixRole",
        back_populates="entry",
        cascade="all, delete-orphan",
    )


class IsmsAccessControlMatrixRole(Base):
    __tablename__ = "isms_access_control_matrix_roles"

    entry_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_access_control_matrix_entries.id", ondelete="CASCADE"),
        primary_key=True,
    )
    org_node_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_org_nodes.id", ondelete="CASCADE"),
        primary_key=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )

    entry = relationship("IsmsAccessControlMatrixEntry", back_populates="role_links")
    org_node = relationship("IsmsOrgNode", foreign_keys=[org_node_id])
