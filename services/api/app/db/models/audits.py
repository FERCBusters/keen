"""Audit engagements (auditor-facing audits, distinct from the internal
AuditLog): their scope, sampled evidence, attendees and findings."""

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
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.models.common import ScheduleColumns, schedule_constraints
from app.db.session import Base


class AuditSwotScope(Base):
    __tablename__ = "audit_swot_scope"
    audit_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("audits.id", ondelete="CASCADE"),
        primary_key=True,
    )
    swot_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_swot.id", ondelete="RESTRICT"),
        primary_key=True,
        index=True,
    )


class Audit(ScheduleColumns, Base):
    __tablename__ = "audits"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    framework_slug: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="open")
    audit_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="internal"
    )

    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)

    # Scheduled audit templates use status='template'. Their schedule (the
    # ScheduleColumns) lives on the template row; due runs create ordinary open
    # audits and copy the template scope and attendee rows.
    schedule_last_created_audit_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("audits.id", ondelete="SET NULL"),
        nullable=True,
    )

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
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    final_report_storage_uri: Mapped[str | None] = mapped_column(
        String(512), nullable=True
    )
    final_report_filename: Mapped[str | None] = mapped_column(
        String(255), nullable=True
    )
    final_report_content_type: Mapped[str | None] = mapped_column(
        String(128), nullable=True
    )
    final_report_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    final_report_size_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    final_report_uploaded_at: Mapped[datetime | None] = mapped_column(
        DateTime, nullable=True
    )
    final_report_uploaded_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    executive_summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    meta: Mapped[dict] = mapped_column("metadata", JSONB, default=dict, nullable=False)

    created_by = relationship("User", foreign_keys=[created_by_user_id])
    evidence = relationship(
        "AuditEvidence", back_populates="audit", cascade="all, delete-orphan"
    )
    scoped_controls = relationship(
        "AuditScopedControl", back_populates="audit", cascade="all, delete-orphan"
    )
    scoped_clauses = relationship(
        "AuditScopedClause", back_populates="audit", cascade="all, delete-orphan"
    )
    scoped_documents = relationship(
        "AuditScopedIsmsDocument", back_populates="audit", cascade="all, delete-orphan"
    )
    attendees = relationship(
        "AuditAttendee", back_populates="audit", cascade="all, delete-orphan"
    )
    findings = relationship(
        "AuditFinding", back_populates="audit", cascade="all, delete-orphan"
    )

    __table_args__ = (
        CheckConstraint(
            "status in ('open','in_progress','completed','archived','template')",
            name="ck_audits_status",
        ),
        CheckConstraint(
            "audit_type in ('internal','external')",
            name="ck_audits_audit_type",
        ),
        *schedule_constraints("audits"),
    )


class AuditScopedControl(Base):
    __tablename__ = "audit_scoped_controls"

    audit_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("audits.id", ondelete="CASCADE"),
        primary_key=True,
    )
    control_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("control_items.id", ondelete="CASCADE"),
        primary_key=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )

    audit = relationship("Audit", back_populates="scoped_controls")
    control = relationship("ControlItem")


class AuditScopedClause(Base):
    __tablename__ = "audit_scoped_clauses"

    audit_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("audits.id", ondelete="CASCADE"),
        primary_key=True,
    )
    clause_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("framework_clauses.id", ondelete="CASCADE"),
        primary_key=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )

    audit = relationship("Audit", back_populates="scoped_clauses")
    clause = relationship("FrameworkClause")


class AuditScopedIsmsDocument(Base):
    __tablename__ = "audit_scoped_isms_documents"

    audit_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("audits.id", ondelete="CASCADE"),
        primary_key=True,
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_documents.id", ondelete="CASCADE"),
        primary_key=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )

    audit = relationship("Audit", back_populates="scoped_documents")
    document = relationship("IsmsDocument")


class AuditEvidence(Base):
    __tablename__ = "audit_evidence"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    audit_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("audits.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    event_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("events.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    entity_type: Mapped[str | None] = mapped_column(
        String(64), nullable=True, index=True
    )
    entity_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True, index=True
    )
    evidence_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    title: Mapped[str | None] = mapped_column(String(512), nullable=True)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    added_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    added_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    meta: Mapped[dict] = mapped_column("metadata", JSONB, default=dict, nullable=False)

    audit = relationship("Audit", back_populates="evidence")
    event = relationship("Event")
    added_by = relationship("User")

    __table_args__ = (
        UniqueConstraint("audit_id", "event_id", name="uq_audit_evidence_event"),
        UniqueConstraint(
            "audit_id", "entity_type", "entity_id", name="uq_audit_evidence_entity"
        ),
    )


class AuditAttendee(Base):
    __tablename__ = "audit_attendees"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    audit_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("audits.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    person_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_people.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    # For custom attendees this is the free-text name. For Keen users it is a
    # display snapshot, so exports keep a readable name even if the account is
    # later renamed/deactivated/deleted.
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    email: Mapped[str | None] = mapped_column(String(256), nullable=True)
    role: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    # Set when the attendee is reminded that the audit starts soon.
    reminded_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    audit = relationship("Audit", back_populates="attendees")
    user = relationship("User")
    person = relationship("IsmsPerson")


class AuditFinding(Base):
    __tablename__ = "audit_findings"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    audit_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("audits.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    control_item_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("control_items.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="open")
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
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    audit = relationship("Audit", back_populates="findings")
    control = relationship("ControlItem")
    created_by = relationship("User")
