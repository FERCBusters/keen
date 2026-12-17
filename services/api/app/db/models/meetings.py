"""Minutes of meetings: meetings, their revisions, attendees, people and
relationships."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from datetime import time as dtime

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
    Time,
    UniqueConstraint,
)
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.models.history import TextRevision
from app.db.session import Base


class IsmsMeeting(Base):
    __tablename__ = "isms_meetings"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    title: Mapped[str] = mapped_column(
        String(256), nullable=False, default="ISMS meeting", index=True
    )
    date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    start_time: Mapped[dtime | None] = mapped_column(Time, nullable=True)
    end_time: Mapped[dtime | None] = mapped_column(Time, nullable=True)
    agenda_minutes_notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # The version of agenda_minutes_notes, raised by each save that changes
    # it; each version is kept in isms_meeting_revisions.
    minutes_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    created_by = relationship("User", foreign_keys=[created_by_user_id])
    attendees = relationship(
        "IsmsMeetingAttendee", back_populates="meeting", cascade="all, delete-orphan"
    )
    links = relationship(
        "IsmsMeetingLink", back_populates="meeting", cascade="all, delete-orphan"
    )


class IsmsMeetingRevision(TextRevision):
    """A revision of a meeting's agenda, minutes and notes."""

    __tablename__ = "isms_meeting_revisions"
    meeting_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_meetings.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    __table_args__ = (
        UniqueConstraint("meeting_id", "version", name="uq_isms_meeting_revision"),
    )


class IsmsMeetingAttendee(Base):
    __tablename__ = "isms_meeting_attendees"

    meeting_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_meetings.id", ondelete="CASCADE"),
        primary_key=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    attendance_type: Mapped[str] = mapped_column(
        String(16), nullable=False, primary_key=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )

    meeting = relationship("IsmsMeeting", back_populates="attendees")
    user = relationship("User")

    __table_args__ = (
        CheckConstraint(
            "attendance_type in ('attendee','apology')",
            name="ck_isms_meeting_attendees_type",
        ),
    )


class IsmsMeetingPerson(Base):
    __tablename__ = "isms_meeting_people"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    meeting_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_meetings.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    person_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_people.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    attendance_type: Mapped[str] = mapped_column(String(16), nullable=False)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    email: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow
    )
    person = relationship("IsmsPerson")


class IsmsMeetingLink(Base):
    __tablename__ = "isms_meeting_links"
    __table_args__ = (
        Index(
            "uq_isms_meeting_links_document",
            "meeting_id",
            "document_id",
            unique=True,
            postgresql_where=sql_text("document_id IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    meeting_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_meetings.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    link_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="external_url", index=True
    )
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_documents.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )

    meeting = relationship("IsmsMeeting", back_populates="links")
    document = relationship("IsmsDocument")
