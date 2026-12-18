"""Stories: narratives assembled from events and records."""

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
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base


class Story(Base):
    """A curated set of events, records and notes that explain what happened."""

    __tablename__ = "stories"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="open", index=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False, index=True
    )
    __table_args__ = (
        CheckConstraint("status in ('open','closed')", name="ck_stories_status"),
    )


class StoryItem(Base):
    __tablename__ = "story_items"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    story_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("stories.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    entity_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    label: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    occurred_at: Mapped[datetime | None] = mapped_column(DateTime)
    # An event range: the events from its start up to its end, under the
    # Events page filters it keeps, with the framework they were chosen in.
    range_start: Mapped[datetime | None] = mapped_column(DateTime)
    range_end: Mapped[datetime | None] = mapped_column(DateTime)
    range_filters: Mapped[dict | None] = mapped_column(JSONB)
    x: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    y: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    __table_args__ = (
        CheckConstraint(
            "kind in ('event','risk','document','asset','objective','swot','person',"
            "'vendor','effectiveness_measure','meeting','legal_item','note',"
            "'event_range')",
            name="ck_story_item_kind",
        ),
        CheckConstraint(
            "(kind in ('note','event_range')) = (entity_id IS NULL)",
            name="ck_story_item_entity",
        ),
        CheckConstraint(
            "(kind = 'event_range') = (range_start IS NOT NULL"
            " AND range_end IS NOT NULL AND range_filters IS NOT NULL)",
            name="ck_story_item_range",
        ),
        CheckConstraint(
            "range_start IS NULL OR range_end > range_start",
            name="ck_story_item_range_order",
        ),
        UniqueConstraint("story_id", "kind", "entity_id", name="uq_story_item_entity"),
        Index("ix_story_items_entity", "kind", "entity_id"),
    )


class StoryLink(Base):
    __tablename__ = "story_links"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    story_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("stories.id", ondelete="CASCADE"), nullable=False
    )
    from_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("story_items.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    to_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("story_items.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    label: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    __table_args__ = (
        CheckConstraint("from_item_id <> to_item_id", name="ck_story_link_ends"),
        UniqueConstraint(
            "story_id", "from_item_id", "to_item_id", name="uq_story_link"
        ),
    )


class StoryControlLink(Base):
    """A control the story's author assigned to it, in one framework."""

    __tablename__ = "story_control_links"
    story_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("stories.id", ondelete="CASCADE"),
        primary_key=True,
    )
    control_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("control_items.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    framework_slug: Mapped[str] = mapped_column(String(64), nullable=False)

    control = relationship("ControlItem")


class StoryClauseLink(Base):
    """A clause the story's author assigned to it, in one framework."""

    __tablename__ = "story_clause_links"
    story_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("stories.id", ondelete="CASCADE"),
        primary_key=True,
    )
    clause_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("framework_clauses.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    framework_slug: Mapped[str] = mapped_column(String(64), nullable=False)

    clause = relationship("FrameworkClause")
