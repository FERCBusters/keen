"""Evidence retention, managed with explicit SQL so that database row locks,
the storage outbox and deletion are one transaction. Its tables are
registered for metadata and migration tooling (there are deliberately no
ORM cascade relationships), and every column naming a stored object is
indexed so retention can tell whether the object is still referenced."""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Table,
    Text,
)
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import JSONB, UUID

from app.db.models.audits import Audit
from app.db.models.documents import BookStackSectionEvidence, IsmsDocument
from app.db.models.evidence import Artifact
from app.db.session import Base

_evidence_retention_policy = Table(
    "evidence_retention_policy",
    Base.metadata,
    Column("id", Integer, primary_key=True),
    Column("mode", Text, nullable=False, server_default="disabled"),
    Column("value", BigInteger),
    Column(
        "updated_at",
        DateTime,
        nullable=False,
        server_default=sql_text("now() AT TIME ZONE 'UTC'"),
    ),
    Column("updated_by", Text),
    CheckConstraint("id = 1"),
    CheckConstraint("mode IN ('disabled','age','count')"),
    CheckConstraint("value > 0"),
    CheckConstraint(
        "(mode = 'disabled' AND value IS NULL) OR (mode <> 'disabled' AND value IS NOT NULL)"
    ),
)
_evidence_purge_jobs = Table(
    "evidence_purge_jobs",
    Base.metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("mode", Text, nullable=False),
    Column("value", BigInteger),
    Column("automatic", Boolean, nullable=False),
    Column("cutoff", DateTime, nullable=False),
    Column("status", Text, nullable=False, server_default="queued"),
    Column("deleted", BigInteger, nullable=False, server_default="0"),
    Column("requested_by", Text),
    Column(
        "created_at",
        DateTime,
        nullable=False,
        server_default=sql_text("now() AT TIME ZONE 'UTC'"),
    ),
    Column(
        "updated_at",
        DateTime,
        nullable=False,
        server_default=sql_text("now() AT TIME ZONE 'UTC'"),
    ),
    Column("last_error", Text),
    Column("policy_overrides", JSONB),
    CheckConstraint("mode IN ('disabled','age','count','all')"),
)
Index(
    "evidence_purge_one_active",
    sql_text("(true)"),
    unique=True,
    postgresql_where=sql_text("status IN ('queued','running')"),
    _table=_evidence_purge_jobs,
)
# Evidence writers check for manual purge jobs; automatic history stays out.
Index(
    "ix_evidence_purge_jobs_manual_status",
    _evidence_purge_jobs.c.status,
    _evidence_purge_jobs.c.updated_at,
    postgresql_where=sql_text("NOT automatic"),
)
# Automatic retention reads its latest completed job and prunes its history.
Index(
    "ix_evidence_purge_jobs_automatic_status",
    _evidence_purge_jobs.c.status,
    _evidence_purge_jobs.c.updated_at,
    postgresql_where=sql_text("automatic"),
)
_evidence_object_cleanup = Table(
    "evidence_object_cleanup",
    Base.metadata,
    Column("id", BigInteger, primary_key=True),
    Column("storage_uri", Text, nullable=False, unique=True),
    Column("attempts", Integer, nullable=False, server_default="0"),
    Column(
        "next_attempt_at",
        DateTime,
        nullable=False,
        server_default=sql_text("now() AT TIME ZONE 'UTC'"),
    ),
    Column("last_error", Text),
    Column(
        "created_at",
        DateTime,
        nullable=False,
        server_default=sql_text("now() AT TIME ZONE 'UTC'"),
    ),
    Index("evidence_object_cleanup_due", "next_attempt_at", "id"),
)
_audit_event_retention_holds = Table(
    "audit_event_retention_holds",
    Base.metadata,
    Column(
        "audit_id",
        UUID(as_uuid=True),
        ForeignKey("audits.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "event_id",
        UUID(as_uuid=True),
        ForeignKey("events.id", ondelete="RESTRICT"),
        primary_key=True,
    ),
    Index("audit_event_retention_holds_event", "event_id"),
)

Index("ix_artifacts_storage_uri", Artifact.storage_uri)
Index("ix_isms_documents_storage_uri", IsmsDocument.storage_uri)
Index("ix_bookstack_section_storage_uri", BookStackSectionEvidence.storage_uri)
Index("ix_audits_report_storage_uri", Audit.final_report_storage_uri)


_evidence_retention_overrides = Table(
    "evidence_retention_overrides",
    Base.metadata,
    Column("scope", Text, primary_key=True),
    Column("key", Text, primary_key=True),
    Column("mode", Text, nullable=False),
    Column("value", BigInteger),
    CheckConstraint("scope IN ('source','rule')"),
    CheckConstraint("length(key) BETWEEN 1 AND 128"),
    CheckConstraint(
        "(mode='disabled' AND value IS NULL) OR (mode='age' AND value IS NOT NULL AND value BETWEEN 1 AND 36500) OR (mode='count' AND value IS NOT NULL AND value BETWEEN 1 AND 1000000000)"
    ),
)
