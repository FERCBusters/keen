"""Comments: discussion threads on records, their posts and attachments,
and what each account has read."""

from __future__ import annotations

import uuid
from datetime import datetime

from mosp.core.datetime_utils import utc_now_naive as utcnow
from sqlalchemy import DateTime, ForeignKey, Index, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base


class CommentThread(Base):
    """A discussion about one record, named by its type and id.

    ``target_type`` is one of the types in ``services/comments/targets.py``.
    The record has no foreign key here; deleting it removes its threads
    through the trigger migration 0068 adds to each commentable table.
    ``updated_at`` is the time of the latest post.
    """

    __tablename__ = "comment_threads"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    target_type: Mapped[str] = mapped_column(String(32), nullable=False)
    target_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    target_ref: Mapped[str | None] = mapped_column(String(128), nullable=True)
    target_title: Mapped[str | None] = mapped_column(String(512), nullable=True)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False, index=True
    )

    created_by = relationship("User")
    posts = relationship(
        "CommentPost",
        back_populates="thread",
        cascade="all, delete-orphan",
        order_by="CommentPost.created_at",
    )

    __table_args__ = (Index("ix_comment_threads_target", "target_type", "target_id"),)


class CommentPost(Base):
    __tablename__ = "comment_posts"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    thread_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("comment_threads.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    author_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )

    thread = relationship("CommentThread", back_populates="posts")
    author = relationship("User")
    attachments = relationship(
        "CommentPostAttachment",
        back_populates="post",
        cascade="all, delete-orphan",
        order_by="CommentPostAttachment.created_at",
    )


class CommentPostAttachment(Base):
    """A file attached to a post on an evidence event's thread; the file is
    an artifact of that event."""

    __tablename__ = "comment_post_attachments"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    post_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("comment_posts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    artifact_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("artifacts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )

    post = relationship("CommentPost", back_populates="attachments")
    artifact = relationship("Artifact")


class CommentRead(Base):
    """When a person last read a thread; posts after it are unread for them."""

    __tablename__ = "comment_reads"

    thread_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("comment_threads.id", ondelete="CASCADE"),
        primary_key=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    seen_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
