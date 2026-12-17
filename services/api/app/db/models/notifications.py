"""Notifications: the emails Keen queues and each account's inbox."""

from __future__ import annotations

import uuid
from datetime import datetime

from mosp.core.datetime_utils import utc_now_naive as utcnow
from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class NotificationEmail(Base):
    """A notification's email, waiting to be sent or recently sent.

    Notification mail has an outbox of its own, delivered by a task of its
    own, so however many people one change notifies, account security mail
    (verification links, sign-in and connection alerts) never waits behind
    it. The columns are those mosp.services.outbox delivers.
    """

    __tablename__ = "notification_emails"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    recipient: Mapped[str] = mapped_column(Text, nullable=False)
    subject: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(100), nullable=True)

    __table_args__ = (
        Index("ix_notification_emails_pending", "status", "next_attempt_at"),
        Index("ix_notification_emails_user_status", "user_id", "status"),
    )


class InboxItem(Base):
    """Something a person is told about in their inbox.

    An audit they attend starts, they are asked to sit a quiz round, or minutes
    appear for a meeting they attended. The item names its record by kind and
    identifier only; its title and link are read when the inbox is shown.
    Each person is told about each record once.
    """

    __tablename__ = "inbox_items"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    subject_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    read_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    __table_args__ = (
        UniqueConstraint(
            "user_id", "kind", "subject_id", name="uq_inbox_items_subject"
        ),
        CheckConstraint(
            "kind IN ('audit_started','quiz_round','meeting_minutes',"
            "'measure_outside','anomaly_opened','anomaly_correlated',"
            "'license_expiring','asset_stock_low','document_review',"
            "'legal_assessment')",
            name="ck_inbox_items_kind",
        ),
        Index("ix_inbox_items_user_created", "user_id", "created_at"),
        Index("ix_inbox_items_subject", "kind", "subject_id"),
    )
