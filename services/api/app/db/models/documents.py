"""Policies and processes: documents, their folders, revisions and
diagrams, and the BookStack sections captured as evidence."""

from __future__ import annotations

import uuid
from datetime import date, datetime

from mosp.core.datetime_utils import utc_now_naive as utcnow
from sqlalchemy import (
    Boolean,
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

from app.db.models.history import TextRevision
from app.db.session import Base


class IsmsDocument(Base):
    __tablename__ = "isms_documents"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    title: Mapped[str] = mapped_column(String(256), nullable=False, index=True)
    document_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="policy", index=True
    )
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    external_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    folder_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_document_folders.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    tags: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    content_html: Mapped[str] = mapped_column(Text, nullable=False, default="")
    content_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # The account that owns the document and reviews it by review_due_on,
    # told from review_notice_days before that date (services/review_dates.py).
    # review_notified_for is the date the owner was last told of.
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    review_due_on: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    review_notice_days: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    review_notified_for: Mapped[date | None] = mapped_column(Date, nullable=True)
    storage_uri: Mapped[str | None] = mapped_column(String(512), nullable=True)
    filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    content_type: Mapped[str | None] = mapped_column(String(128), nullable=True)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    size_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    uploaded_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    uploaded_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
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

    uploaded_by = relationship("User", foreign_keys=[uploaded_by_user_id])
    created_by = relationship("User", foreign_keys=[created_by_user_id])
    owner = relationship("User", foreign_keys=[owner_user_id])
    folder = relationship("IsmsDocumentFolder")
    content_revisions = relationship(
        "IsmsDocumentRevision", cascade="all, delete-orphan"
    )
    # Diagrams from MIDENA shown with the document, metadata only: each
    # drawing is loaded on its own (IsmsDocumentDiagram.svg is deferred).
    diagrams = relationship(
        "IsmsDocumentDiagram",
        cascade="all, delete-orphan",
        lazy="selectin",
        order_by="IsmsDocumentDiagram.captured_at",
    )
    __table_args__ = (
        CheckConstraint(
            "review_notice_days BETWEEN 0 AND 365",
            name="ck_isms_documents_review_notice_days",
        ),
    )


class IsmsDocumentDiagram(Base):
    """A MIDENA diagram shown with a policy or process document: the drawing
    of the MIDENA version captured, sanitised again by Keen, with its checksum.
    Refreshing captures MIDENA's current version in its place, and the
    document's change history records each version shown."""

    __tablename__ = "isms_document_diagrams"
    __table_args__ = (UniqueConstraint("document_id", "diagram_uuid"),)

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_documents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    diagram_uuid: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    diagram_type: Mapped[str] = mapped_column(String(32), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    version_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_updated_at: Mapped[str] = mapped_column(
        String(64), nullable=False, default=""
    )
    svg: Mapped[str] = mapped_column(Text, nullable=False, deferred=True)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    captured_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow
    )
    captured_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    captured_by = relationship("User")


class IsmsDocumentFolder(Base):
    __tablename__ = "isms_document_folders"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_document_folders.id", ondelete="SET NULL"),
        nullable=True,
    )
    parent = relationship("IsmsDocumentFolder", remote_side=[id])


class IsmsDocumentRevision(TextRevision):
    """A revision of the text a document keeps written in Keen."""

    __tablename__ = "isms_document_revisions"
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_documents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    __table_args__ = (
        UniqueConstraint("document_id", "version", name="uq_isms_document_revision"),
    )


class BookStackSectionEvidence(Base):
    """Immutable snapshot of a page version linked to a policy requirement."""

    __tablename__ = "bookstack_section_evidence"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_documents.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    target_control_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("control_items.id", ondelete="SET NULL"),
        nullable=True,
    )
    target_clause_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("framework_clauses.id", ondelete="SET NULL"),
        nullable=True,
    )
    page_id: Mapped[int] = mapped_column(Integer, nullable=False)
    anchor: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    permalink: Mapped[str] = mapped_column(String(2048), nullable=False)
    page_title: Mapped[str] = mapped_column(String(256), nullable=False)
    revision_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    page_updated_at: Mapped[str] = mapped_column(
        String(128), nullable=False, default=""
    )
    storage_uri: Mapped[str] = mapped_column(String(512), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    archived: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    captured_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow
    )
    captured_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    document = relationship("IsmsDocument")
    target_control = relationship("ControlItem")
    target_clause = relationship("FrameworkClause")

    __table_args__ = (
        CheckConstraint(
            "target_control_id IS NOT NULL OR target_clause_id IS NOT NULL",
            name="ck_bookstack_section_target",
        ),
    )
