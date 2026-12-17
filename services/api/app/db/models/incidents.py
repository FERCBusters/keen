"""Incidents: their notes and revisions, people, events, stories, records,
controls, clauses, links and files."""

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
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.models.common import sql_values
from app.db.models.history import TextRevision
from app.db.session import Base

INCIDENT_STATUSES = ("new", "in_progress", "pending_review", "waiting", "resolved")
# An incident's phase is a whole number from 0, as its team numbers them.
INCIDENT_MIN_PHASE = 0
INCIDENT_MAX_PHASE = 99
INCIDENT_ROLES = ("coordinator", "sme", "other")
INCIDENT_LINK_TYPES = ("document", "asset", "risk")


class Incident(Base):
    """An incident's working record: notes, people, status and what it touches."""

    __tablename__ = "incidents"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="new", index=True
    )
    phase: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # The version of the notes, raised by each save that changes them; each
    # version is kept in incident_revisions. ``version`` is the incident's.
    notes_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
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
        CheckConstraint(
            f"status in ({sql_values(INCIDENT_STATUSES)})", name="ck_incidents_status"
        ),
        CheckConstraint(
            f"phase BETWEEN {INCIDENT_MIN_PHASE} AND {INCIDENT_MAX_PHASE}",
            name="ck_incidents_phase",
        ),
    )


class IncidentRevision(TextRevision):
    """A revision of an incident's notes."""

    __tablename__ = "incident_revisions"
    incident_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("incidents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    __table_args__ = (
        UniqueConstraint("incident_id", "version", name="uq_incident_revision"),
    )


class IncidentPerson(Base):
    """A Keen account working on an incident, in one role there."""

    __tablename__ = "incident_people"
    incident_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("incidents.id", ondelete="CASCADE"),
        primary_key=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    user = relationship("User")
    __table_args__ = (
        CheckConstraint(
            f"role in ({sql_values(INCIDENT_ROLES)})", name="ck_incident_people_role"
        ),
        # An incident has one coordinator at most.
        Index(
            "uq_incident_people_coordinator",
            "incident_id",
            unique=True,
            postgresql_where=sql_text("role = 'coordinator'"),
        ),
    )


class IncidentEvent(Base):
    """An event linked to an incident; evidence retention keeps it."""

    __tablename__ = "incident_events"
    incident_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("incidents.id", ondelete="CASCADE"),
        primary_key=True,
    )
    event_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("events.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )


class IncidentStory(Base):
    """A story linked to an incident."""

    __tablename__ = "incident_stories"
    incident_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("incidents.id", ondelete="CASCADE"),
        primary_key=True,
    )
    story_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("stories.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )


class IncidentLink(Base):
    """A document, asset or risk an incident relates to."""

    __tablename__ = "incident_links"
    incident_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("incidents.id", ondelete="CASCADE"),
        primary_key=True,
    )
    target_type: Mapped[str] = mapped_column(String(24), primary_key=True)
    target_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    __table_args__ = (
        Index("ix_incident_link_target", "target_type", "target_id"),
        CheckConstraint(
            f"target_type in ({sql_values(INCIDENT_LINK_TYPES)})",
            name="ck_incident_link_type",
        ),
    )


class IncidentControlLink(Base):
    """A control an incident bears on, in one framework."""

    __tablename__ = "incident_control_links"
    incident_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("incidents.id", ondelete="CASCADE"),
        primary_key=True,
    )
    control_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("control_items.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    framework_slug: Mapped[str] = mapped_column(String(64), nullable=False)


class IncidentClauseLink(Base):
    """A clause an incident bears on, in one framework."""

    __tablename__ = "incident_clause_links"
    incident_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("incidents.id", ondelete="CASCADE"),
        primary_key=True,
    )
    clause_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("framework_clauses.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    framework_slug: Mapped[str] = mapped_column(String(64), nullable=False)


class IncidentUrl(Base):
    """An outside page relevant to an incident, such as a vendor's status page."""

    __tablename__ = "incident_urls"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    incident_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("incidents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    url: Mapped[str] = mapped_column(String(2048), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class IncidentAttachment(Base):
    """A file attached to an incident, such as a screenshot or a supplier's
    report; it is read and downloaded with the incident's own access."""

    __tablename__ = "incident_attachments"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    incident_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("incidents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(128), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    # Retention's cleanup asks whether a record still references an object.
    storage_uri: Mapped[str] = mapped_column(String(512), nullable=False, index=True)
    uploaded_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
