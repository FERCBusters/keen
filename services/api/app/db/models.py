from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from datetime import time as dtime
from decimal import Decimal

from mosp.core.datetime_utils import to_utc_naive
from mosp.core.datetime_utils import utc_now_naive as utcnow
from mosp.db.accounts import (
    AuditLogMixin,
    GroupMixin,
    MfaChallengeMixin,
    MfaCredentialMixin,
    MfaRecoveryCodeMixin,
    OidcLoginStateMixin,
    PermissionMixin,
    SecurityNotificationMixin,
    SsoEmailChallengeMixin,
    UserIdentityMixin,
    UserLoginIPMixin,
    UserMixin,
    UserSsoEmailMixin,
    association_tables,
)
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Table,
    Text,
    Time,
    UniqueConstraint,
)
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.db.session import Base

SCHEDULE_RECURRENCE_VALUES = "'once','weekly','monthly','quarterly','yearly'"
SCHEDULE_DATE_RULE_VALUES = (
    "'exact','first_weekday_of_month','first_monday_of_month',"
    "'first_tuesday_of_month','first_wednesday_of_month',"
    "'first_thursday_of_month','first_friday_of_month'"
)


class ScheduleColumns:
    """The recurring schedule a record keeps; app.services.schedules reads it.

    The record's ``start_date`` is the first run; exact monthly, quarterly and
    yearly runs keep its day of the month.
    """

    schedule_recurrence: Mapped[str] = mapped_column(
        String(32), nullable=False, default="once"
    )
    schedule_interval: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    schedule_date_rule: Mapped[str] = mapped_column(
        String(32), nullable=False, default="exact"
    )
    schedule_anchor_month: Mapped[int | None] = mapped_column(Integer, nullable=True)
    schedule_next_run_date: Mapped[date | None] = mapped_column(
        Date, nullable=True, index=True
    )
    schedule_until_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    schedule_last_run_date: Mapped[date | None] = mapped_column(Date, nullable=True)


def schedule_constraints(table: str) -> tuple[CheckConstraint, ...]:
    """Check constraints for a table with the ScheduleColumns."""
    return (
        CheckConstraint(
            f"schedule_recurrence in ({SCHEDULE_RECURRENCE_VALUES})",
            name=f"ck_{table}_schedule_recurrence",
        ),
        CheckConstraint(
            f"schedule_date_rule in ({SCHEDULE_DATE_RULE_VALUES})",
            name=f"ck_{table}_schedule_date_rule",
        ),
        CheckConstraint(
            "schedule_anchor_month is null or (schedule_anchor_month >= 1 and schedule_anchor_month <= 12)",
            name=f"ck_{table}_schedule_anchor_month",
        ),
        CheckConstraint(
            "schedule_interval >= 1",
            name=f"ck_{table}_schedule_interval",
        ),
    )


class TextRevision(Base):
    """One numbered revision of the rich text a record keeps; every revision
    table has these columns, and app.services.text_revisions reads and writes
    them. Each table adds the column naming its record, unique with
    ``version``.

    ``restored_from_version`` is the earlier version whose text this one
    restored, when it was a restore.
    """

    __abstract__ = True

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    content_html: Mapped[str] = mapped_column(Text, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    restored_from_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )


class Framework(Base):
    __tablename__ = "frameworks"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    slug: Mapped[str] = mapped_column(
        String(64), unique=True, nullable=False
    )  # e.g. iso_27001_2022
    name: Mapped[str | None] = mapped_column(String(256), nullable=True)
    version: Mapped[str | None] = mapped_column(String(128), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    upstream_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )


class ManagedConfiguration(Base):
    """Versioned administrator override of a shipped YAML configuration."""

    __tablename__ = "managed_configurations"
    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    document: Mapped[dict] = mapped_column(JSONB, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )


class ManagedConfigurationRevision(Base):
    __tablename__ = "managed_configuration_revisions"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    name: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    document: Mapped[dict] = mapped_column(JSONB, nullable=False)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )


class RuleBackfillJob(Base):
    __tablename__ = "rule_backfill_jobs"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    rule_id: Mapped[str] = mapped_column(String(96), nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    rule_document: Mapped[dict] = mapped_column(JSONB, nullable=False)
    rules_version: Mapped[int] = mapped_column(Integer, nullable=False)
    total_estimate: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="queued")
    cutoff: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    cursor_timestamp: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    cursor_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    examined: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    matched: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_mappings: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow, onupdate=utcnow
    )


class RuleSuggestion(Base):
    """A mapping rule proposed from unmapped events, awaiting an administrator.

    ``keys`` lists the [source, activity] pairs the rule covers; once a
    suggestion is created or dismissed, those pairs are not suggested again in
    its framework. Samples keep event identifiers only, so event content stays
    with the events and their retention.
    """

    __tablename__ = "rule_suggestions"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    framework_slug: Mapped[str] = mapped_column(String(64), nullable=False)
    signature: Mapped[str] = mapped_column(String(64), nullable=False)
    keys: Mapped[list] = mapped_column(JSONB, nullable=False)
    rule: Mapped[dict] = mapped_column(JSONB, nullable=False)
    controls: Mapped[list] = mapped_column(JSONB, nullable=False)
    samples: Mapped[list] = mapped_column(JSONB, nullable=False)
    event_count: Mapped[int] = mapped_column(Integer, nullable=False)
    first_seen: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    last_seen: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="open")
    rule_id: Mapped[str | None] = mapped_column(String(96), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow, onupdate=utcnow
    )

    __table_args__ = (
        UniqueConstraint(
            "framework_slug", "signature", name="uq_rule_suggestions_signature"
        ),
        CheckConstraint(
            "status IN ('open','applied','dismissed')",
            name="ck_rule_suggestions_status",
        ),
        Index("ix_rule_suggestions_framework_status", "framework_slug", "status"),
    )


class RuleSuggestionRun(Base):
    """One finished pass of the rule-suggestion job, for its last-checked time."""

    __tablename__ = "rule_suggestion_runs"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    framework_slug: Mapped[str] = mapped_column(String(64), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    finished_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    examined: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unmapped: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    suggested: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        CheckConstraint(
            "status IN ('completed','failed')", name="ck_rule_suggestion_runs_status"
        ),
        Index("ix_rule_suggestion_runs_finished", "finished_at"),
    )


class ControlItem(Base):
    __tablename__ = "control_items"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    framework_slug: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    type: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # clause | annex_control | custom
    ref: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    title: Mapped[str | None] = mapped_column(
        String(256), nullable=True
    )  # org-provided (SoA import)
    in_scope: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    tags: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    meta: Mapped[dict] = mapped_column("metadata", JSONB, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )

    clause_links = relationship(
        "ControlClauseLink", back_populates="control", cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint("framework_slug", "type", "ref", name="uq_controlitem_ref"),
    )


class CrossFrameworkControlLink(Base):
    """One-way, one-hop evidence inheritance between framework controls."""

    __tablename__ = "cross_framework_control_links"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    source_control_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("control_items.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    target_control_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("control_items.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    rationale: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    source = relationship("ControlItem", foreign_keys=[source_control_id])
    target = relationship("ControlItem", foreign_keys=[target_control_id])
    __table_args__ = (
        UniqueConstraint(
            "source_control_id", "target_control_id", name="uq_cross_framework_link"
        ),
        CheckConstraint(
            "source_control_id <> target_control_id", name="ck_cross_framework_distinct"
        ),
    )


class OsaControlMapping(Base):
    """Frozen OSA clause-to-NIST memberships; administrator nodes remain ordinary controls."""

    __tablename__ = "osa_control_mappings"
    control_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("control_items.id", ondelete="CASCADE"),
        primary_key=True,
    )
    nist_ref: Mapped[str] = mapped_column(String(64), primary_key=True, index=True)


class FrameworkClause(Base):
    __tablename__ = "framework_clauses"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    framework_slug: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    ref: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    parent_clause_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("framework_clauses.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    meta: Mapped[dict] = mapped_column("metadata", JSONB, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    parent = relationship(
        "FrameworkClause", remote_side=[id], back_populates="children"
    )
    children = relationship(
        "FrameworkClause",
        back_populates="parent",
        cascade="all, delete-orphan",
        order_by="FrameworkClause.sort_order, FrameworkClause.ref",
    )
    control_links = relationship(
        "ControlClauseLink", back_populates="clause", cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint("framework_slug", "ref", name="uq_framework_clause_ref"),
    )


class ControlOwner(Base):
    """A person answerable for a control or a clause; each has any number."""

    __tablename__ = "control_owners"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    control_item_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("control_items.id", ondelete="CASCADE"),
        nullable=True,
    )
    clause_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("framework_clauses.id", ondelete="CASCADE"),
        nullable=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "(control_item_id IS NULL) <> (clause_id IS NULL)",
            name="ck_control_owners_target",
        ),
        UniqueConstraint(
            "control_item_id", "user_id", name="uq_control_owners_control"
        ),
        UniqueConstraint("clause_id", "user_id", name="uq_control_owners_clause"),
        Index("ix_control_owners_user", "user_id"),
    )


class ControlClauseLink(Base):
    __tablename__ = "control_clause_links"

    control_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("control_items.id", ondelete="CASCADE"),
        primary_key=True,
    )
    clause_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("framework_clauses.id", ondelete="CASCADE"),
        primary_key=True,
    )
    applicability: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    control = relationship("ControlItem", back_populates="clause_links")
    clause = relationship("FrameworkClause", back_populates="control_links")

    __table_args__ = (
        CheckConstraint(
            "applicability in ('applicable','partially_applicable')",
            name="ck_control_clause_links_applicability",
        ),
    )


class Event(Base):
    __tablename__ = "events"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )

    timestamp: Mapped[datetime] = mapped_column(DateTime, index=True, nullable=False)
    # Snapshots survive connection deletion and identify the origin of historical evidence.
    connection_id: Mapped[str | None] = mapped_column(
        String(96), nullable=True, index=True
    )
    connection_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    source: Mapped[str] = mapped_column(
        String(64), index=True, nullable=False
    )  # loki, webhook:something, etc.
    system: Mapped[str | None] = mapped_column(String(128), index=True, nullable=True)
    actor: Mapped[str | None] = mapped_column(String(128), index=True, nullable=True)
    action: Mapped[str | None] = mapped_column(String(128), index=True, nullable=True)
    outcome: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    severity: Mapped[int | None] = mapped_column(Integer, index=True, nullable=True)

    summary: Mapped[str] = mapped_column(Text, nullable=False)
    raw_pointer: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    normalized_payload: Mapped[dict] = mapped_column(
        JSONB, default=dict, nullable=False
    )

    external_id: Mapped[str] = mapped_column(
        String(128), nullable=False
    )  # stable dedupe key per source
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False, index=True
    )

    artifacts = relationship(
        "Artifact", back_populates="event", cascade="all, delete-orphan"
    )
    mappings = relationship(
        "Mapping", back_populates="event", cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint("source", "external_id", name="uq_event_source_external"),
        # Source pages, source-filtered event lists and per-source insights all
        # read one source over a time range.
        Index("ix_events_source_timestamp", "source", "timestamp"),
        # Retention ranks and ages an event by its own date, bounded by the
        # moment Keen collected it (services.evidence_retention._counted).
        Index(
            "ix_events_retention_time",
            sql_text('LEAST("timestamp", created_at)'),
            "id",
        ),
    )


class Artifact(Base):
    __tablename__ = "artifacts"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    event_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("events.id"), nullable=False, index=True
    )

    # Optional lineage (see migration 0002_artifact_lineage)
    parent_artifact_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("artifacts.id"), nullable=True, index=True
    )

    kind: Mapped[str] = mapped_column(
        String(64), nullable=False
    )  # log_line, webhook_payload, json_response, screenshot, ...
    storage_uri: Mapped[str] = mapped_column(
        String(512), nullable=False
    )  # s3://bucket/key
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    content_type: Mapped[str] = mapped_column(
        String(128), nullable=False, default="application/octet-stream"
    )
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    captured_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    captured_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    redaction_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="unknown"
    )

    # Free-form metadata (e.g. lineage notes, tool versions)
    meta: Mapped[dict] = mapped_column("metadata", JSONB, default=dict, nullable=False)

    event = relationship("Event", back_populates="artifacts")
    parent = relationship("Artifact", remote_side=[id], backref="children")


class ControlEvidenceStats(Base):
    __tablename__ = "control_evidence_stats"

    control_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("control_items.id", ondelete="CASCADE"),
        primary_key=True,
    )
    evidence_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_evidence: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    control = relationship("ControlItem")

    __table_args__ = (
        CheckConstraint(
            "evidence_count >= 0",
            name="ck_control_evidence_stats_count_nonnegative",
        ),
    )


class Mapping(Base):
    __tablename__ = "mappings"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    event_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("events.id"), nullable=False, index=True
    )
    control_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("control_items.id"), nullable=False, index=True
    )

    confidence: Mapped[float] = mapped_column(Float, default=0.5, nullable=False)
    method: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # rule | manual | import
    rationale: Mapped[str] = mapped_column(Text, nullable=False, default="")
    mapped_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    mapped_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )

    event = relationship("Event", back_populates="mappings")

    __table_args__ = (
        UniqueConstraint("event_id", "control_item_id", name="uq_mapping_unique"),
    )


class IngestionCursor(Base):
    __tablename__ = "ingestion_cursors"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    name: Mapped[str] = mapped_column(
        String(128), unique=True, nullable=False
    )  # e.g. loki:ubuntu_auth_failed_ssh
    last_ts: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    meta: Mapped[dict] = mapped_column("metadata", JSONB, default=dict, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )

    @validates("last_ts")
    def _not_after_the_present(self, _key: str, value: datetime | None):
        """Keep the cursor at or behind the present.

        A collector moves its cursor to the newest date it stored and then
        reads only what its source dates after that. The date is the source's
        own, so one record dated ahead of the present would carry the cursor
        past everything published until that date arrives, while runs go on
        reporting success. Such a record is stored like any other; the cursor
        stops at the present, whichever collector sets it.
        """
        if value is None:
            return None
        now = utcnow()
        if to_utc_naive(value) <= now:
            return value
        return now if value.tzinfo is None else now.replace(tzinfo=timezone.utc)


class AuditLog(Base, AuditLogMixin):
    pass


class EntityChangelog(Base):
    """Immutable semantic changelog for auditable Control, Clause and Risk changes."""

    __tablename__ = "entity_changelogs"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    entity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False, index=True
    )
    entity_ref: Mapped[str | None] = mapped_column(
        String(128), nullable=True, index=True
    )
    entity_title: Mapped[str | None] = mapped_column(String(512), nullable=True)
    action: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    before_state: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    after_state: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    changes: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)

    changed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    changed_by_username: Mapped[str | None] = mapped_column(
        String(128), nullable=True, index=True
    )
    changed_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False, index=True
    )
    request_method: Mapped[str | None] = mapped_column(String(16), nullable=True)
    request_path: Mapped[str | None] = mapped_column(
        String(256), nullable=True, index=True
    )


# -----------------------------------------------------------------------------
# RBAC: Groups + Permissions
# -----------------------------------------------------------------------------

# Many-to-many user <-> group
# The account tables' links (mosp.db.accounts).
user_groups, user_permissions, group_permissions = association_tables(Base.metadata)

# Many-to-many user <-> permission (explicit grants)

# Many-to-many group <-> permission


class Group(Base, GroupMixin):
    pass


class Permission(Base, PermissionMixin):
    pass


class User(Base, UserMixin):
    # Lets the request-scoped attributes mosp declares be annotated without
    # mapping them.
    __allow_unmapped__ = True

    # -------------------------------------------------------------------------
    # User preferences (UI display)
    # -------------------------------------------------------------------------
    # If true, the UI will display timestamps in the user's preferred timezone
    # rather than the server/default timezone.
    pref_use_local_timezone: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    # IANA timezone name (e.g. "Australia/Melbourne"). Optional.
    pref_timezone: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # UI theme id (e.g. "ink", "sand", ...)
    pref_theme: Mapped[str] = mapped_column(String(32), default="ink", nullable=False)

    # Visible date input format preference. "default" means use KEEN_UI_DATE_FORMAT.
    pref_date_format: Mapped[str] = mapped_column(
        String(16), default="default", nullable=False
    )

    # If true, filter UIs auto-apply as you change fields (skip Apply buttons).
    # Defaults to False to preserve the existing explicit-Apply workflow.
    pref_auto_apply_filters: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )

    # A thread without a comment_reads row for this person is read up to this
    # time; "Mark all as read" sets it and clears those rows. Unset, the
    # account's creation time stands in.
    comments_seen_before: Mapped[datetime | None] = mapped_column(
        DateTime, nullable=True
    )

    # Per-user overrides for source badge colors.
    # Keys are event sources (e.g. 'loki', 'webhook:github'), values are
    # normalized hex strings ('#RRGGBB').
    pref_source_colors: Mapped[dict] = mapped_column(
        JSONB, default=dict, nullable=False
    )

    # Default Visualisation page state (mode/date range/sunburst focus).
    # Optional; when unset the UI falls back to Graph + last 7 days.
    pref_default_visualisation: Mapped[dict | None] = mapped_column(
        JSONB, nullable=True
    )

    # Default landing page when opening the app authenticated (e.g. '/', '/events.html')
    # Can include query params (e.g. saved searches), so allow more room.
    pref_landing_page: Mapped[str] = mapped_column(
        String(2048), default="/", nullable=False
    )

    # Preferred default framework slug for this user (e.g. "iso_27001_2022").
    # When unset, the application-level default framework is used.
    pref_default_framework: Mapped[str | None] = mapped_column(
        String(64), nullable=True
    )

    # Where notifications go: "app" (the inbox), "email" or "both".
    pref_notification_delivery: Mapped[str] = mapped_column(
        String(8), default="app", nullable=False
    )

    # Saved searches (user shortcuts)
    saved_searches = relationship(
        "SavedSearch", back_populates="user", cascade="all, delete-orphan"
    )


class UserIdentity(Base, UserIdentityMixin):
    pass


class OidcLoginState(Base, OidcLoginStateMixin):
    pass


class SavedSearch(Base):
    __tablename__ = "saved_searches"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    name: Mapped[str] = mapped_column(String(128), nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    user = relationship("User", back_populates="saved_searches")

    __table_args__ = (
        UniqueConstraint("user_id", "name", name="uq_saved_search_user_name"),
    )


# -----------------------------------------------------------------------------
# Risks (asset/threat register with framework-specific control mappings)
# -----------------------------------------------------------------------------


def _sql_values(values: tuple[str, ...]) -> str:
    return ",".join(f"'{value}'" for value in values)


# An asset's lifecycle statuses, in the order they are offered.
ASSET_STATUSES = ("active", "maintenance", "retired", "disposed")


class RiskCategory(Base):
    __tablename__ = "risk_categories"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    # This is now the asset category used by the risk register, e.g. I.T or Data.
    name: Mapped[str] = mapped_column(
        String(128), unique=True, nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    asset_subcategories = relationship(
        "RiskAssetSubcategory",
        back_populates="category",
        cascade="all, delete-orphan",
        order_by="RiskAssetSubcategory.name",
    )
    assets = relationship("RiskAsset", back_populates="category")


class RiskAssetSubcategory(Base):
    __tablename__ = "risk_asset_subcategories"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    category_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("risk_categories.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    category = relationship("RiskCategory", back_populates="asset_subcategories")
    assets = relationship("RiskAsset", back_populates="subcategory")

    __table_args__ = (
        UniqueConstraint(
            "category_id",
            "name",
            name="uq_risk_asset_subcategories_category_name",
        ),
    )


class RiskAsset(Base):
    __tablename__ = "risk_assets"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    name: Mapped[str] = mapped_column(String(256), nullable=False, index=True)
    category_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("risk_categories.id"), nullable=False, index=True
    )
    subcategory_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("risk_asset_subcategories.id"),
        nullable=False,
        index=True,
    )
    license: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    license_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_licenses.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    vendor_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_vendors.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    owner_org_node_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_org_nodes.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # Where the asset is in its life: in use, away for maintenance, retired
    # from use, or disposed of. Only active assets raise stock and licence
    # notifications.
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    manufacturer: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    model: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    # The range or year the model belongs to, such as "2023" or "M3".
    era: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    location_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_asset_locations.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    purchased_from: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    purchase_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    purchase_reference: Mapped[str] = mapped_column(
        String(128), nullable=False, default=""
    )
    purchase_cost: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    purchase_currency: Mapped[str] = mapped_column(
        String(3), nullable=False, default=""
    )
    warranty_expires_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    # The units held, or None for an asset not counted in stock; the units
    # assigned to people are their IsmsPersonAsset quantities.
    quantity: Mapped[int | None] = mapped_column(Integer, nullable=True)
    low_stock_threshold: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # When the owners were told the stock fell to its threshold; cleared once
    # it recovers, so the next fall is told again.
    stock_alerted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    category = relationship("RiskCategory", back_populates="assets")
    subcategory = relationship("RiskAssetSubcategory", back_populates="assets")
    license_entity = relationship("IsmsLicense", back_populates="assets")
    vendor = relationship("IsmsVendor", back_populates="assets")
    location = relationship("IsmsAssetLocation", back_populates="assets")
    owner_org_node = relationship("IsmsOrgNode", foreign_keys=[owner_org_node_id])
    created_by = relationship("User", foreign_keys=[created_by_user_id])
    risks = relationship("Risk", back_populates="asset")

    __table_args__ = (
        UniqueConstraint(
            "name",
            "category_id",
            "subcategory_id",
            name="uq_risk_assets_name_category_subcategory",
        ),
        CheckConstraint(
            f"status IN ({_sql_values(ASSET_STATUSES)})", name="ck_risk_assets_status"
        ),
        CheckConstraint("purchase_cost >= 0", name="ck_risk_assets_purchase_cost"),
        CheckConstraint("quantity >= 0", name="ck_risk_assets_quantity"),
        CheckConstraint(
            "low_stock_threshold IS NULL"
            " OR (low_stock_threshold >= 0 AND quantity IS NOT NULL)",
            name="ck_risk_assets_low_stock_threshold",
        ),
    )


class IsmsAssetLocation(Base):
    """A place assets are held at, such as an office or a store room."""

    __tablename__ = "isms_asset_locations"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    name: Mapped[str] = mapped_column(String(256), nullable=False, unique=True)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )
    assets = relationship("RiskAsset", back_populates="location")


class IsmsAssetUrl(Base):
    """An outside page about an asset, such as a supplier's support ticket."""

    __tablename__ = "isms_asset_urls"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    asset_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("risk_assets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    url: Mapped[str] = mapped_column(String(2048), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class IsmsAssetAttachment(Base):
    """A file kept with an asset, such as a purchase order or a receipt; it
    is read and downloaded with ISMS read access."""

    __tablename__ = "isms_asset_attachments"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    asset_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("risk_assets.id", ondelete="CASCADE"),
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


class Risk(Base):
    __tablename__ = "risks"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    asset_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("risk_assets.id"), nullable=False, index=True
    )
    # A short name for the register; the threat summary carries the detail.
    title: Mapped[str] = mapped_column(
        String(256), nullable=False, default="", server_default=""
    )
    # CIA associations; a general register entry has none.
    risk_types: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    risk_owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    threat_summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    risk_score: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    residual_risk_score: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    # The conventional 5x5 register ratings, from which the risk scores and
    # the three-factor score columns follow.
    register_likelihood: Mapped[int | None] = mapped_column(Integer, nullable=True)
    register_impact: Mapped[int | None] = mapped_column(Integer, nullable=True)
    register_residual_likelihood: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )
    register_residual_impact: Mapped[int | None] = mapped_column(Integer, nullable=True)
    treatment_strategy: Mapped[str] = mapped_column(
        String(32), nullable=False, default=""
    )
    treatment_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="open"
    )
    treatment_plan: Mapped[str] = mapped_column(Text, nullable=False, default="")
    treatment_due_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    # When the treatment status last became closed; empty while it is not.
    # services.risks.set_treatment_status keeps the two together.
    closed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    mitigator_context: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    asset = relationship("RiskAsset", back_populates="risks")
    risk_owner_role_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_org_nodes.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    owner_role = relationship("IsmsOrgNode", foreign_keys=[risk_owner_role_id])
    owner = relationship("User", foreign_keys=[risk_owner_user_id])
    created_by = relationship("User", foreign_keys=[created_by_user_id])
    control_links = relationship(
        "RiskControlLink", back_populates="risk", cascade="all, delete-orphan"
    )
    clause_links = relationship(
        "RiskClauseLink", back_populates="risk", cascade="all, delete-orphan"
    )
    affected_links = relationship(
        "AffectedLink",
        back_populates="risk",
        cascade="all, delete-orphan",
        order_by="AffectedLink.created_at, AffectedLink.id",
    )

    __table_args__ = (
        CheckConstraint(
            "risk_owner_user_id IS NULL OR risk_owner_role_id IS NULL",
            name="ck_risks_one_owner",
        ),
        CheckConstraint(
            "register_likelihood between 1 and 5", name="ck_risks_register_likelihood"
        ),
        CheckConstraint(
            "register_impact between 1 and 5", name="ck_risks_register_impact"
        ),
        CheckConstraint(
            "register_residual_likelihood between 1 and 5",
            name="ck_risks_register_residual_likelihood",
        ),
        CheckConstraint(
            "register_residual_impact between 1 and 5",
            name="ck_risks_register_residual_impact",
        ),
    )


class RiskRegisterSettings(Base):
    __tablename__ = "risk_register_settings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    low_max: Mapped[int] = mapped_column(Integer, nullable=False, default=4)
    moderate_max: Mapped[int] = mapped_column(Integer, nullable=False, default=9)
    high_max: Mapped[int] = mapped_column(Integer, nullable=False, default=16)


class AffectedLink(Base):
    """Who or what a risk or a PESTLE(E) item affects.

    A link has exactly one owner (a risk or a PESTLE(E) item) and exactly one
    target (a person, a vendor or an asset); it disappears with either.
    """

    __tablename__ = "affected_links"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    risk_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("risks.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    pestle_item_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("pestle_items.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    person_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_people.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    vendor_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_vendors.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    asset_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("risk_assets.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )

    risk = relationship("Risk", back_populates="affected_links")
    pestle_item = relationship("PestleItem", back_populates="affected_links")
    person = relationship("IsmsPerson")
    vendor = relationship("IsmsVendor")
    asset = relationship("RiskAsset")

    __table_args__ = (
        CheckConstraint(
            "(CASE WHEN risk_id IS NULL THEN 0 ELSE 1 END)"
            " + (CASE WHEN pestle_item_id IS NULL THEN 0 ELSE 1 END) = 1",
            name="ck_affected_links_one_owner",
        ),
        CheckConstraint(
            "(CASE WHEN person_id IS NULL THEN 0 ELSE 1 END)"
            " + (CASE WHEN vendor_id IS NULL THEN 0 ELSE 1 END)"
            " + (CASE WHEN asset_id IS NULL THEN 0 ELSE 1 END) = 1",
            name="ck_affected_links_one_target",
        ),
    )


class RiskLibraryEntry(Base):
    __tablename__ = "risk_library_entries"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    name: Mapped[str] = mapped_column(String(256), nullable=False, unique=True)
    threat_summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # "risk" templates seed register entries (with or without CIA types);
    # "pestle" templates seed PESTLE(E) items.
    method: Mapped[str] = mapped_column(
        String(16), nullable=False, default="risk", server_default="risk"
    )
    pestle_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="", server_default=""
    )
    lens: Mapped[str] = mapped_column(
        String(16), nullable=False, default="", server_default=""
    )
    risk_types: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    treatment_guidance: Mapped[str] = mapped_column(Text, nullable=False, default="")
    suggested_assessment: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )


class RiskControlLink(Base):
    __tablename__ = "risk_control_links"

    risk_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("risks.id", ondelete="CASCADE"),
        primary_key=True,
    )
    framework_slug: Mapped[str] = mapped_column(
        String(64), primary_key=True, nullable=False, index=True
    )
    control_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("control_items.id", ondelete="CASCADE"),
        primary_key=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )

    risk = relationship("Risk", back_populates="control_links")
    control = relationship("ControlItem")


class RiskClauseLink(Base):
    """A framework clause a risk bears on, as RiskControlLink is for a control."""

    __tablename__ = "risk_clause_links"

    risk_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("risks.id", ondelete="CASCADE"),
        primary_key=True,
    )
    framework_slug: Mapped[str] = mapped_column(
        String(64), primary_key=True, nullable=False, index=True
    )
    clause_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("framework_clauses.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )

    risk = relationship("Risk", back_populates="clause_links")
    clause = relationship("FrameworkClause")


# -----------------------------------------------------------------------------
# PESTLE(E) impact assessment
# -----------------------------------------------------------------------------


class PestleRelevanceLevel(Base):
    __tablename__ = "pestle_relevance_levels"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    code: Mapped[str] = mapped_column(
        String(16), unique=True, nullable=False, index=True
    )
    label: Mapped[str] = mapped_column(String(32), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )


class PestleItem(Base):
    __tablename__ = "pestle_items"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    framework_slug: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    lens: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    item: Mapped[str] = mapped_column(Text, nullable=False, default="")
    overall_relevance_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("pestle_relevance_levels.id"),
        nullable=False,
        index=True,
    )
    rationale: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    overall_relevance = relationship("PestleRelevanceLevel")
    created_by = relationship("User", foreign_keys=[created_by_user_id])
    clause_links = relationship(
        "PestleClauseRelevance",
        back_populates="pestle_item",
        cascade="all, delete-orphan",
    )
    control_links = relationship(
        "PestleControlRelevance",
        back_populates="pestle_item",
        cascade="all, delete-orphan",
    )
    affected_links = relationship(
        "AffectedLink",
        back_populates="pestle_item",
        cascade="all, delete-orphan",
        order_by="AffectedLink.created_at, AffectedLink.id",
    )


class PestleClauseRelevance(Base):
    __tablename__ = "pestle_clause_relevance"

    pestle_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("pestle_items.id", ondelete="CASCADE"),
        primary_key=True,
    )
    clause_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("framework_clauses.id", ondelete="CASCADE"),
        primary_key=True,
    )
    relevance_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("pestle_relevance_levels.id"),
        nullable=False,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    pestle_item = relationship("PestleItem", back_populates="clause_links")
    clause = relationship("FrameworkClause")
    relevance = relationship("PestleRelevanceLevel")


class PestleControlRelevance(Base):
    """How relevant an item is to one control, as PestleClauseRelevance is for a clause."""

    __tablename__ = "pestle_control_relevance"

    pestle_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("pestle_items.id", ondelete="CASCADE"),
        primary_key=True,
    )
    control_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("control_items.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    relevance_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("pestle_relevance_levels.id"),
        nullable=False,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    pestle_item = relationship("PestleItem", back_populates="control_links")
    control = relationship("ControlItem")
    relevance = relationship("PestleRelevanceLevel")


# -----------------------------------------------------------------------------
# ISMS module (objectives, documents, org chart, assets, app configuration,
# meetings and shared control/clause relationships)
# -----------------------------------------------------------------------------


class IsmsLicense(Base):
    __tablename__ = "isms_licenses"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    name: Mapped[str] = mapped_column(
        String(256), nullable=False, unique=True, index=True
    )
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # The licence code or key, encrypted with KEEN_INTEGRATION_SECRET_KEY; ""
    # when none is recorded. Only ISMS managers read it, one request at a time.
    code_encrypted: Mapped[str] = mapped_column(Text, nullable=False, default="")
    starts_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    ends_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    auto_renews: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # How many days before ends_on its assets' owners are told.
    renewal_notice_days: Mapped[int] = mapped_column(
        Integer, nullable=False, default=30
    )
    # The end date the owners were told about; a new end date is told again.
    expiry_notified_for: Mapped[date | None] = mapped_column(Date, nullable=True)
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
    assets = relationship("RiskAsset", back_populates="license_entity")

    __table_args__ = (
        CheckConstraint("ends_on >= starts_on", name="ck_isms_licenses_term"),
        CheckConstraint(
            "renewal_notice_days BETWEEN 0 AND 365",
            name="ck_isms_licenses_renewal_notice_days",
        ),
    )


class IsmsLicenseUrl(Base):
    """An outside page about a licence, such as the supplier's portal."""

    __tablename__ = "isms_license_urls"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    license_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_licenses.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    url: Mapped[str] = mapped_column(String(2048), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class IsmsLicenseAttachment(Base):
    """A file kept with a licence, such as its contract or certificate; it is
    read and downloaded with ISMS read access."""

    __tablename__ = "isms_license_attachments"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    license_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_licenses.id", ondelete="CASCADE"),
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


class IsmsSwot(Base):
    __tablename__ = "isms_swot"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    response: Mapped[str] = mapped_column(Text, nullable=False, default="")
    kind: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    significance: Mapped[int] = mapped_column(
        Integer, nullable=False, default=3, index=True
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="defined", index=True
    )
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("isms_swot.id", ondelete="RESTRICT"), index=True
    )
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    start_date: Mapped[date | None] = mapped_column(Date)
    target_date: Mapped[date | None] = mapped_column(Date, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    __table_args__ = (
        CheckConstraint(
            "kind in ('strength','weakness','opportunity','threat')",
            name="ck_swot_kind",
        ),
        CheckConstraint("significance between 1 and 5", name="ck_swot_significance"),
        CheckConstraint(
            "status in ('defined','planned','in_progress','under_review','completed','deferred','superseded')",
            name="ck_swot_status",
        ),
        CheckConstraint("parent_id <> id", name="ck_swot_parent"),
        CheckConstraint("target_date >= start_date", name="ck_swot_dates"),
    )


class IsmsSwotLink(Base):
    __tablename__ = "isms_swot_links"
    swot_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_swot.id", ondelete="CASCADE"),
        primary_key=True,
    )
    target_type: Mapped[str] = mapped_column(String(24), primary_key=True)
    target_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    __table_args__ = (
        Index("ix_swot_link_target", "target_type", "target_id"),
        CheckConstraint(
            "target_type in ('objective','document','asset','person','vendor','risk')",
            name="ck_swot_link_type",
        ),
    )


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


class IsmsLegalCategory(Base):
    """A category of law in the legal register, such as data protection."""

    __tablename__ = "isms_legal_categories"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    __table_args__ = (
        Index("uq_isms_legal_categories_name", sql_text("lower(name)"), unique=True),
    )


class IsmsLegalItem(Base):
    """A law, regulation or contractual requirement in the legal register."""

    __tablename__ = "isms_legal_items"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    url: Mapped[str | None] = mapped_column(String(2048))
    category_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_legal_categories.id", ondelete="RESTRICT"),
        index=True,
    )
    jurisdiction: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    authority: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    requirement: Mapped[str] = mapped_column(Text, nullable=False, default="")
    applicability: Mapped[str] = mapped_column(Text, nullable=False, default="")
    in_scope: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, index=True
    )
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    # The outcome and date of the newest assessment, kept on the item so the
    # register lists and filters by them.
    compliance_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="not_assessed", index=True
    )
    last_assessed_date: Mapped[date | None] = mapped_column(Date)
    next_assessment_date: Mapped[date | None] = mapped_column(Date, index=True)
    # How many days before next_assessment_date the owner is told, and the
    # date they were last told of (services/review_dates.py).
    assessment_notice_days: Mapped[int] = mapped_column(
        Integer, nullable=False, default=30
    )
    assessment_notified_for: Mapped[date | None] = mapped_column(Date)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )

    category = relationship("IsmsLegalCategory")
    owner = relationship("User", foreign_keys=[owner_user_id])
    __table_args__ = (
        CheckConstraint(
            "compliance_status in ('not_assessed','compliant',"
            "'partially_compliant','non_compliant')",
            name="ck_legal_item_status",
        ),
        CheckConstraint(
            "assessment_notice_days BETWEEN 0 AND 365",
            name="ck_legal_item_notice_days",
        ),
    )


class IsmsLegalAssessment(Base):
    """One assessment of a legal register item: when, by whom and its outcome."""

    __tablename__ = "isms_legal_assessments"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_legal_items.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    assessed_on: Mapped[date] = mapped_column(Date, nullable=False)
    assessed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    outcome: Mapped[str] = mapped_column(String(24), nullable=False)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )

    assessed_by = relationship("User", foreign_keys=[assessed_by_user_id])
    __table_args__ = (
        CheckConstraint(
            "outcome in ('compliant','partially_compliant','non_compliant')",
            name="ck_legal_assessment_outcome",
        ),
    )


class IsmsLegalItemLink(Base):
    """A document, asset, risk or SWOT item a legal register item relates to."""

    __tablename__ = "isms_legal_item_links"
    item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_legal_items.id", ondelete="CASCADE"),
        primary_key=True,
    )
    target_type: Mapped[str] = mapped_column(String(24), primary_key=True)
    target_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    __table_args__ = (
        Index("ix_legal_item_link_target", "target_type", "target_id"),
        CheckConstraint(
            "target_type in ('document','asset','risk','swot')",
            name="ck_legal_item_link_type",
        ),
    )


class IsmsObjective(Base):
    __tablename__ = "isms_objectives"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    requirement: Mapped[str] = mapped_column(Text, nullable=False, default="")
    goal: Mapped[str] = mapped_column(Text, nullable=False, default="")
    metric: Mapped[str] = mapped_column(Text, nullable=False, default="")
    completion_method: Mapped[str] = mapped_column(Text, nullable=False, default="")
    resource_requirements_text: Mapped[str] = mapped_column(
        Text, nullable=False, default=""
    )
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    start_date: Mapped[date | None] = mapped_column(Date)
    completion_target_date: Mapped[str | None] = mapped_column(
        String(64), nullable=True, index=True
    )
    evaluation_method: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="not_started", index=True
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

    owner = relationship("User", foreign_keys=[owner_user_id])
    created_by = relationship("User", foreign_keys=[created_by_user_id])
    resource_users = relationship(
        "IsmsObjectiveResourceUser",
        back_populates="objective",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        CheckConstraint(
            "status in ('not_started','defined','planned','in_progress','under_review','completed','deferred','superseded')",
            name="ck_isms_objectives_status",
        ),
    )


class IsmsObjectiveResourceUser(Base):
    __tablename__ = "isms_objective_resource_users"

    objective_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_objectives.id", ondelete="CASCADE"),
        primary_key=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )

    objective = relationship("IsmsObjective", back_populates="resource_users")
    user = relationship("User")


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


class IsmsOrgNode(Base):
    __tablename__ = "isms_org_nodes"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_org_nodes.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(256), nullable=False, index=True)
    node_type: Mapped[str] = mapped_column(
        String(64), nullable=False, default="role", index=True
    )
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    parent = relationship("IsmsOrgNode", remote_side=[id], back_populates="children")
    children = relationship(
        "IsmsOrgNode",
        back_populates="parent",
        order_by="IsmsOrgNode.sort_order, IsmsOrgNode.name",
    )
    users = relationship(
        "IsmsOrgNodeUser", back_populates="org_node", cascade="all, delete-orphan"
    )
    created_by = relationship("User", foreign_keys=[created_by_user_id])


class IsmsOrgNodeUser(Base):
    __tablename__ = "isms_org_node_users"

    org_node_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_org_nodes.id", ondelete="CASCADE"),
        primary_key=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    relationship_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="member", primary_key=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )

    org_node = relationship("IsmsOrgNode", back_populates="users")
    user = relationship("User")


class IsmsPerson(Base):
    """A person in the assurance register, regardless of Keen login access."""

    __tablename__ = "isms_people"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    name: Mapped[str] = mapped_column(String(256), nullable=False, index=True)
    email: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    position: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        unique=True,
        nullable=True,
    )
    org_node_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_org_nodes.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )
    user = relationship("User")
    org_node = relationship("IsmsOrgNode")
    assurances = relationship(
        "IsmsPersonAssurance", back_populates="person", cascade="all, delete-orphan"
    )
    assets = relationship(
        "IsmsPersonAsset", back_populates="person", cascade="all, delete-orphan"
    )


class IsmsVendor(Base):
    __tablename__ = "isms_vendors"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    name: Mapped[str] = mapped_column(String(256), nullable=False, unique=True)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    website: Mapped[str] = mapped_column(String(2048), nullable=False, default="")
    contact: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )
    assets = relationship("RiskAsset", back_populates="vendor")


class IsmsPersonAsset(Base):
    __tablename__ = "isms_person_assets"
    person_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_people.id", ondelete="CASCADE"),
        primary_key=True,
    )
    asset_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("risk_assets.id", ondelete="CASCADE"),
        primary_key=True,
    )
    relationship_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="uses"
    )
    # The units of the asset the person holds, since when, and a note such
    # as their serial numbers.
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    assigned_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    notes: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    person = relationship("IsmsPerson", back_populates="assets")
    asset = relationship("RiskAsset")

    __table_args__ = (
        CheckConstraint("quantity >= 1", name="ck_isms_person_assets_quantity"),
    )


class IsmsPersonAssurance(Base):
    __tablename__ = "isms_person_assurances"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    person_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_people.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    source_system: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    evidence_url: Mapped[str] = mapped_column(String(2048), nullable=False, default="")
    completed_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    expires_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )
    person = relationship("IsmsPerson", back_populates="assurances")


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


class IsmsEffectivenessMeasure(Base):
    __tablename__ = "isms_effectiveness_measures"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    framework_slug: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    metric_key: Mapped[str | None] = mapped_column(
        String(128), nullable=True, unique=True, index=True
    )
    # The Keen evidence source expected to supply this measure's values, or
    # "other"; new metric entries default to it.
    source_type: Mapped[str] = mapped_column(
        String(64), nullable=False, default="other", server_default="other"
    )
    target_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    target_unit: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    threshold_operator: Mapped[str] = mapped_column(
        String(16), nullable=False, default=""
    )
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    frequency: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False, index=True
    )

    owner = relationship("User", foreign_keys=[owner_user_id])
    created_by = relationship("User", foreign_keys=[created_by_user_id])
    metric_entries = relationship(
        "IsmsEffectivenessMetricEntry",
        back_populates="measure",
        cascade="all, delete-orphan",
        order_by="IsmsEffectivenessMetricEntry.recorded_at",
    )

    __table_args__ = (
        CheckConstraint(
            "threshold_operator in ('','lt','lte','eq','gte','gt')",
            name="ck_isms_effectiveness_threshold_operator",
        ),
    )


class IsmsEffectivenessMeasureSecret(Base):
    """A measure's submission secret, encrypted with KEEN_INTEGRATION_SECRET_KEY.

    Reporting jobs sign submissions with it. It lives apart from the measure so
    that the measure's serialisers, exports and changelog never carry it.
    """

    __tablename__ = "isms_effectiveness_measure_secrets"

    measure_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_effectiveness_measures.id", ondelete="CASCADE"),
        primary_key=True,
    )
    secret_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )


class IsmsEffectivenessMetricEntry(Base):
    __tablename__ = "isms_effectiveness_metric_entries"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    measure_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_effectiveness_measures.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False, index=True
    )
    period_start: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    period_end: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    metric_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    metric_unit: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    qualitative_value: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source_type: Mapped[str] = mapped_column(
        String(64), nullable=False, default="other", index=True
    )
    source_title: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    source_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    source_reference: Mapped[str] = mapped_column(
        String(256), nullable=False, default=""
    )
    source_event_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("events.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    raw_payload: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    measure = relationship("IsmsEffectivenessMeasure", back_populates="metric_entries")
    created_by = relationship("User", foreign_keys=[created_by_user_id])

    __table_args__ = (
        CheckConstraint(
            "metric_value is not null or qualitative_value <> ''",
            name="ck_isms_effectiveness_metric_entry_has_value",
        ),
    )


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


class IsmsEntityControlLink(Base):
    __tablename__ = "isms_entity_control_links"

    entity_type: Mapped[str] = mapped_column(String(64), primary_key=True)
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    framework_slug: Mapped[str] = mapped_column(
        String(64), primary_key=True, index=True
    )
    control_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("control_items.id", ondelete="CASCADE"),
        primary_key=True,
    )
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )

    control = relationship("ControlItem")
    created_by = relationship("User")


class IsmsEntityClauseLink(Base):
    __tablename__ = "isms_entity_clause_links"

    entity_type: Mapped[str] = mapped_column(String(64), primary_key=True)
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    framework_slug: Mapped[str] = mapped_column(
        String(64), primary_key=True, index=True
    )
    clause_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("framework_clauses.id", ondelete="CASCADE"),
        primary_key=True,
    )
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )

    clause = relationship("FrameworkClause")
    created_by = relationship("User")


# -----------------------------------------------------------------------------
# Audit engagements (auditor-facing audits, distinct from internal AuditLog)
# -----------------------------------------------------------------------------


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


# -----------------------------------------------------------------------------
# Comments: discussion threads on records
# -----------------------------------------------------------------------------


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


class IntegrationConnection(Base):
    __tablename__ = "integration_connections"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    base_url: Mapped[str] = mapped_column(String(2048), nullable=False)
    auth_kind: Mapped[str] = mapped_column(String(32), nullable=False, default="none")
    auth_name: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    username: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    auth_options: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    encrypted_secret: Mapped[str] = mapped_column(Text, nullable=False, default="")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class IntegrationCollector(Base):
    __tablename__ = "integration_collectors"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    connection_id: Mapped[str] = mapped_column(
        ForeignKey("integration_connections.id"), nullable=False
    )
    draft: Mapped[dict] = mapped_column(JSONB, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    live_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cursor: Mapped[str | None] = mapped_column(String(64), nullable=True)
    next_run: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_success: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class IntegrationRevision(Base):
    __tablename__ = "integration_revisions"
    collector_id: Mapped[str] = mapped_column(
        ForeignKey("integration_collectors.id"), primary_key=True
    )
    revision: Mapped[int] = mapped_column(Integer, primary_key=True)
    definition: Mapped[dict] = mapped_column(JSONB, nullable=False)
    connection_id: Mapped[str] = mapped_column(
        ForeignKey("integration_connections.id"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow
    )


class IntegrationRun(Base):
    __tablename__ = "integration_runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    collector_id: Mapped[str] = mapped_column(
        ForeignKey("integration_collectors.id"), nullable=False, index=True
    )
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="queued")
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    new_records: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duplicates: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    message: Mapped[str] = mapped_column(Text, nullable=False, default="")
    preview: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    definition: Mapped[dict] = mapped_column(JSONB, nullable=False)
    connection_id: Mapped[str] = mapped_column(
        ForeignKey("integration_connections.id"), nullable=False
    )
    result: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)


class AgentEnrollmentProfile(Base):
    __tablename__ = "agent_enrollment_profiles"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    token_days: Mapped[int] = mapped_column(Integer, nullable=False, default=90)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime)
    max_enrollments: Mapped[int | None] = mapped_column(Integer)
    enrollment_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    allowed_cidrs: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    labels: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    subject_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pairwise", server_default="pairwise"
    )
    evidence_mode_ceiling: Mapped[str] = mapped_column(
        String(32), nullable=False, default="events", server_default="events"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime)
    __table_args__ = (
        CheckConstraint(
            "subject_type IN ('pairwise','public')", name="ck_profile_subject_type"
        ),
        CheckConstraint(
            "evidence_mode_ceiling IN ('events','events_with_lines','all_lines')",
            name="ck_profile_evidence_mode",
        ),
    )


class KeenAgent(Base):
    __tablename__ = "keen_agents"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    enrollment_profile_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("agent_enrollment_profiles.id"), index=True
    )
    posture_assigned_at: Mapped[datetime | None] = mapped_column(DateTime)
    agent_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="server", server_default="server"
    )
    person_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_people.id", ondelete="SET NULL"),
        index=True,
    )
    enrollment_nonce_hash: Mapped[str | None] = mapped_column(String(64))
    enrollment_ip: Mapped[str | None] = mapped_column(String(64))
    enrollment_labels: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    previous_token_hash: Mapped[str | None] = mapped_column(String(64))
    renewal_nonce_hash: Mapped[str | None] = mapped_column(String(64))
    renewal_retry_until: Mapped[datetime | None] = mapped_column(DateTime)
    # keen-agent identities hold an Ed25519 key ("key"); OTLP collectors that
    # cannot sign hold a bearer token ("token").
    credential_type: Mapped[str] = mapped_column(
        String(8), nullable=False, default="key", server_default="token"
    )
    enrollment_code_hash: Mapped[str | None] = mapped_column(String(64))
    enrollment_code_expires_at: Mapped[datetime | None] = mapped_column(DateTime)
    validity_days: Mapped[int] = mapped_column(
        Integer, nullable=False, default=90, server_default="90"
    )
    subject_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pairwise", server_default="pairwise"
    )
    evidence_mode_ceiling: Mapped[str] = mapped_column(
        String(32), nullable=False, default="events", server_default="events"
    )
    ueu_last_sequence: Mapped[int | None] = mapped_column(BigInteger)
    ueu_last_hash: Mapped[str | None] = mapped_column(String(80))
    __table_args__ = (
        UniqueConstraint(
            "enrollment_profile_id",
            "enrollment_nonce_hash",
            name="uq_agent_enrollment_attempt",
        ),
        CheckConstraint(
            "credential_type IN ('key','token')", name="ck_agent_credential_type"
        ),
        CheckConstraint(
            "subject_type IN ('pairwise','public')", name="ck_agent_subject_type"
        ),
        CheckConstraint(
            "evidence_mode_ceiling IN ('events','events_with_lines','all_lines')",
            name="ck_agent_evidence_mode",
        ),
        CheckConstraint(
            "agent_type IN ('server', 'workstation')", name="ck_agent_type"
        ),
        CheckConstraint(
            "agent_type = 'workstation' OR person_id IS NULL", name="ck_agent_person"
        ),
    )

    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    last_seen: Mapped[datetime | None] = mapped_column(DateTime)
    health: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)


class AgentKey(Base):
    """An agent's Ed25519 public key. KEEN never holds agent private keys."""

    __tablename__ = "agent_keys"
    key_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    agent_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("keen_agents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    public_key: Mapped[str] = mapped_column(String(64), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow
    )
    retired_at: Mapped[datetime | None] = mapped_column(DateTime)
    previous_key_id: Mapped[str | None] = mapped_column(String(64))
    # How the key was bound, and a digest of the single-use credential that
    # bound it (enrolment code, profile enrolment nonce or renewal nonce), so
    # a retried request after a lost response returns the same binding.
    origin: Mapped[str] = mapped_column(String(16), nullable=False)
    credential_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    __table_args__ = (
        CheckConstraint(
            "state IN ('active','retired','revoked')", name="ck_agent_key_state"
        ),
        CheckConstraint(
            "origin IN ('code','profile','renewal')", name="ck_agent_key_origin"
        ),
        UniqueConstraint("agent_id", "credential_hash", name="uq_agent_key_credential"),
        Index(
            "uq_agent_keys_one_active",
            "agent_id",
            unique=True,
            postgresql_where=sql_text("state = 'active'"),
        ),
    )


class UeuBatch(Base):
    """A received batch manifest and its signature, kept for re-verification."""

    __tablename__ = "ueu_batches"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    agent_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("keen_agents.id", ondelete="SET NULL"), index=True
    )
    key_id: Mapped[str | None] = mapped_column(String(64))
    manifest: Mapped[str | None] = mapped_column(Text)
    signature: Mapped[str | None] = mapped_column(String(128))
    verification: Mapped[str] = mapped_column(String(16), nullable=False)
    record_count: Mapped[int] = mapped_column(Integer, nullable=False)
    received_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow, index=True
    )


class UeuEvidence(Base):
    """Provenance of one stored UEU envelope; deleted with its event."""

    __tablename__ = "ueu_evidence"
    event_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("events.id", ondelete="CASCADE"),
        primary_key=True,
    )
    agent_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("keen_agents.id", ondelete="SET NULL"), index=True
    )
    evidence_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    batch_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("ueu_batches.id", ondelete="SET NULL"),
        index=True,
    )
    event_type: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    key_id: Mapped[str | None] = mapped_column(String(64))
    evidence_hash: Mapped[str] = mapped_column(String(80), nullable=False)
    sequence: Mapped[int | None] = mapped_column(BigInteger)
    verification: Mapped[str] = mapped_column(String(16), nullable=False)
    chain_status: Mapped[str] = mapped_column(String(16), nullable=False)
    schema_validation: Mapped[str] = mapped_column(String(32), nullable=False)
    catalogue: Mapped[str] = mapped_column(String(65), nullable=False)
    custody: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)


class UeuSettings(Base):
    """Singleton; the public subject key is encrypted with the integration key."""

    __tablename__ = "ueu_settings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    public_subject_key: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (CheckConstraint("id = 1", name="ck_ueu_settings_singleton"),)


class AgentServerKey(Base):
    """KEEN's own keys for agent traffic (app/agents/server_keys.py).

    The identity key's fingerprint ends every enrolment code and bootstrap
    key; it signs each encryption key. Agents encrypt every request to the
    current encryption key. Private halves are encrypted with the integration
    secret key, and an encryption key's private half is erased once agents may
    no longer use it.
    """

    __tablename__ = "agent_server_keys"
    key_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    purpose: Mapped[str] = mapped_column(String(16), nullable=False)
    public_key: Mapped[str] = mapped_column(Text, nullable=False)
    private_key: Mapped[str | None] = mapped_column(Text)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow
    )
    # Encryption keys: the signed statement agents verify, and the time after
    # which they may no longer encrypt to the key.
    statement: Mapped[dict | None] = mapped_column(JSONB)
    signature: Mapped[str | None] = mapped_column(String(128))
    not_after: Mapped[datetime | None] = mapped_column(DateTime)
    retired_at: Mapped[datetime | None] = mapped_column(DateTime)
    destroyed_at: Mapped[datetime | None] = mapped_column(DateTime)
    __table_args__ = (
        CheckConstraint(
            "purpose IN ('identity','encryption')", name="ck_agent_server_key_purpose"
        ),
        CheckConstraint(
            "state IN ('active','retired','destroyed')",
            name="ck_agent_server_key_state",
        ),
        CheckConstraint(
            "(state = 'destroyed') = (private_key IS NULL)",
            name="ck_agent_server_key_private",
        ),
        Index(
            "uq_agent_server_keys_one_active",
            "purpose",
            unique=True,
            postgresql_where=sql_text("state = 'active'"),
        ),
    )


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


# Retention is managed with explicit SQL so database row locks, the storage
# outbox and deletion are one transaction. Register its tables for metadata and
# migration tooling as well (there are deliberately no ORM cascade relationships).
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
Index(
    "ix_bookstack_section_storage_uri",
    Base.metadata.tables["bookstack_section_evidence"].c.storage_uri,
)
Index("ix_audits_report_storage_uri", Audit.final_report_storage_uri)


class MfaCredential(Base, MfaCredentialMixin):
    pass


class MfaRecoveryCode(Base, MfaRecoveryCodeMixin):
    pass


class MfaChallenge(Base, MfaChallengeMixin):
    pass


class UserLoginIP(Base, UserLoginIPMixin):
    pass


class SecurityNotification(Base, SecurityNotificationMixin):
    pass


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


class SourceIngestionState(Base):
    __tablename__ = "source_ingestion_states"
    source: Mapped[str] = mapped_column(String(64), primary_key=True)
    paused: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow
    )
    updated_by: Mapped[str | None] = mapped_column(String(256), nullable=True)


class UserSsoEmail(Base, UserSsoEmailMixin):
    pass


class SsoEmailChallenge(Base, SsoEmailChallengeMixin):
    pass


class SourceConnection(Base):
    """A named endpoint and encrypted credentials for a built-in source adapter."""

    __tablename__ = "source_connections"
    id: Mapped[str] = mapped_column(String(96), primary_key=True)
    source: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    configuration: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    encrypted_credentials: Mapped[str | None] = mapped_column(Text, nullable=True)
    inputs: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )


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
    x: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    y: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    __table_args__ = (
        CheckConstraint(
            "kind in ('event','risk','document','asset','objective','swot','person',"
            "'vendor','effectiveness_measure','meeting','legal_item','note')",
            name="ck_story_item_kind",
        ),
        CheckConstraint(
            "(kind = 'note') = (entity_id IS NULL)", name="ck_story_item_entity"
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


# --- Incidents ---------------------------------------------------------------------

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
            f"status in ({_sql_values(INCIDENT_STATUSES)})", name="ck_incidents_status"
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
            f"role in ({_sql_values(INCIDENT_ROLES)})", name="ck_incident_people_role"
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
            f"target_type in ({_sql_values(INCIDENT_LINK_TYPES)})",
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


# --- Quizzes -----------------------------------------------------------------------
#
# A quiz is a set of multiple-choice and free-text questions linked to controls
# through the effectiveness measure it owns. Each round is a dated sitting for
# the quiz's audience; a person sits one attempt per round. An attempt keeps a
# snapshot of the questions as shown, in its own shuffled order, so later edits
# to the quiz leave its answers readable.

QUIZ_STATUSES = ("draft", "active", "archived")
QUIZ_QUESTION_KINDS = ("choice", "text")
QUIZ_REVEAL_ANSWERS = ("never", "after_close", "after_submit")
QUIZ_ROUND_STATUSES = ("open", "closed")
QUIZ_ATTEMPT_STATUSES = ("in_progress", "submitted", "complete")


def _quoted(values: tuple[str, ...]) -> str:
    return ",".join(f"'{value}'" for value in values)


class Quiz(ScheduleColumns, Base):
    __tablename__ = "quizzes"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    framework_slug: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="draft", index=True
    )
    # Percentage needed to pass, also the effectiveness measure's target.
    pass_mark: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Questions drawn for each sitting; None asks every question.
    questions_per_attempt: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Questions per page; progress is saved as the student turns each page.
    page_size: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    show_scores: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    reveal_answers: Mapped[str] = mapped_column(
        String(16), nullable=False, default="after_close"
    )
    # Days a scheduled round stays open before it falls due.
    due_days: Mapped[int] = mapped_column(Integer, nullable=False, default=14)
    # The first scheduled round; exact recurrences keep its day of the month.
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # The measure the quiz's round averages are recorded on; it goes with the
    # quiz and cannot be deleted while the quiz exists.
    measure_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_effectiveness_measures.id", ondelete="RESTRICT"),
        nullable=False,
        unique=True,
    )
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    measure = relationship("IsmsEffectivenessMeasure")
    questions = relationship(
        "QuizQuestion",
        back_populates="quiz",
        cascade="all, delete-orphan",
        order_by="QuizQuestion.position",
    )
    audience = relationship(
        "QuizAudience", back_populates="quiz", cascade="all, delete-orphan"
    )
    rounds = relationship(
        "QuizRound",
        back_populates="quiz",
        cascade="all, delete-orphan",
        order_by="QuizRound.opens_on.desc()",
    )

    __table_args__ = (
        CheckConstraint(
            f"status in ({_quoted(QUIZ_STATUSES)})", name="ck_quizzes_status"
        ),
        CheckConstraint(
            f"reveal_answers in ({_quoted(QUIZ_REVEAL_ANSWERS)})",
            name="ck_quizzes_reveal_answers",
        ),
        CheckConstraint(
            "pass_mark is null or (pass_mark >= 0 and pass_mark <= 100)",
            name="ck_quizzes_pass_mark",
        ),
        CheckConstraint(
            "questions_per_attempt is null or questions_per_attempt >= 1",
            name="ck_quizzes_questions_per_attempt",
        ),
        CheckConstraint(
            "page_size >= 1 and page_size <= 50", name="ck_quizzes_page_size"
        ),
        CheckConstraint(
            "due_days >= 1 and due_days <= 365", name="ck_quizzes_due_days"
        ),
        *schedule_constraints("quizzes"),
    )


class QuizQuestion(Base):
    __tablename__ = "quiz_questions"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    quiz_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("quizzes.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="choice")
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    # Shown with the correct answer once the quiz reveals answers.
    explanation: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    quiz = relationship("Quiz", back_populates="questions")
    options = relationship(
        "QuizOption",
        back_populates="question",
        cascade="all, delete-orphan",
        order_by="QuizOption.position",
    )

    __table_args__ = (
        CheckConstraint(
            f"kind in ({_quoted(QUIZ_QUESTION_KINDS)})", name="ck_quiz_questions_kind"
        ),
    )


class QuizOption(Base):
    __tablename__ = "quiz_options"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    question_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("quiz_questions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    is_correct: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    question = relationship("QuizQuestion", back_populates="options")


class QuizAudience(Base):
    """A person or an organisation role a quiz is assigned to."""

    __tablename__ = "quiz_audience"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    quiz_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("quizzes.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    person_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_people.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    org_node_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_org_nodes.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )

    quiz = relationship("Quiz", back_populates="audience")
    person = relationship("IsmsPerson")
    org_node = relationship("IsmsOrgNode")

    __table_args__ = (
        CheckConstraint(
            "(person_id is null) <> (org_node_id is null)",
            name="ck_quiz_audience_member",
        ),
        UniqueConstraint("quiz_id", "person_id", name="uq_quiz_audience_person"),
        UniqueConstraint("quiz_id", "org_node_id", name="uq_quiz_audience_org_node"),
    )


class QuizRound(Base):
    """One dated sitting of a quiz for its audience."""

    __tablename__ = "quiz_rounds"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    quiz_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("quizzes.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    opens_on: Mapped[date] = mapped_column(Date, nullable=False)
    due_on: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="open")
    # True when the quiz's schedule created the round.
    scheduled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    quiz = relationship("Quiz", back_populates="rounds")
    participants = relationship(
        "QuizParticipant", back_populates="round", cascade="all, delete-orphan"
    )
    attempts = relationship(
        "QuizAttempt", back_populates="round", cascade="all, delete-orphan"
    )

    __table_args__ = (
        CheckConstraint(
            f"status in ({_quoted(QUIZ_ROUND_STATUSES)})",
            name="ck_quiz_rounds_status",
        ),
        CheckConstraint("due_on >= opens_on", name="ck_quiz_rounds_dates"),
        Index("ix_quiz_rounds_status_due_on", "status", "due_on"),
    )


class QuizParticipant(Base):
    """A person a round is assigned to, with the emails sent to them."""

    __tablename__ = "quiz_participants"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    round_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("quiz_rounds.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    person_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_people.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    # Set when the person is told the round is open, and when reminded it is due.
    invited_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    reminded_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    round = relationship("QuizRound", back_populates="participants")
    person = relationship("IsmsPerson")

    __table_args__ = (
        UniqueConstraint("round_id", "person_id", name="uq_quiz_participant"),
    )


class QuizAttempt(Base):
    """One person's sitting of a round, with the questions as shown to them."""

    __tablename__ = "quiz_attempts"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    quiz_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("quizzes.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    round_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("quiz_rounds.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    person_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("isms_people.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="in_progress"
    )
    # The questions in the order shown, each with its options in shown order:
    # [{"question_id", "kind", "prompt", "explanation",
    #   "options": [{"id", "text", "correct"}]}]. Never sent to the student as is.
    layout: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    page_size: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    # Pages whose answers are saved; the student resumes on the next one.
    pages_saved: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    started_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, nullable=False
    )
    saved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Percentage, once every answer is marked.
    score: Mapped[float | None] = mapped_column(Float, nullable=True)

    round = relationship("QuizRound", back_populates="attempts")
    person = relationship("IsmsPerson")
    answers = relationship(
        "QuizAnswer",
        back_populates="attempt",
        cascade="all, delete-orphan",
        order_by="QuizAnswer.position",
    )

    __table_args__ = (
        CheckConstraint(
            f"status in ({_quoted(QUIZ_ATTEMPT_STATUSES)})",
            name="ck_quiz_attempts_status",
        ),
        CheckConstraint(
            "score is null or (score >= 0 and score <= 100)",
            name="ck_quiz_attempts_score",
        ),
        UniqueConstraint("round_id", "person_id", name="uq_quiz_attempt_person"),
    )


class QuizAnswer(Base):
    __tablename__ = "quiz_answers"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    attempt_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("quiz_attempts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # The question's place in the attempt's layout.
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    question_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("quiz_questions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="choice")
    # A chosen option from the layout; options can change after an attempt.
    option_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    text_answer: Mapped[str] = mapped_column(Text, nullable=False, default="")
    is_correct: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    # A free-text grade from 1 to 5 in half points.
    grade: Mapped[float | None] = mapped_column(Float, nullable=True)
    feedback: Mapped[str] = mapped_column(Text, nullable=False, default="")
    graded_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    graded_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # The answer's share of one question's mark, from 0 to 1, once marked.
    points: Mapped[float | None] = mapped_column(Float, nullable=True)

    attempt = relationship("QuizAttempt", back_populates="answers")

    __table_args__ = (
        CheckConstraint(
            f"kind in ({_quoted(QUIZ_QUESTION_KINDS)})", name="ck_quiz_answers_kind"
        ),
        CheckConstraint(
            "grade is null or (grade >= 1 and grade <= 5 and grade * 2 = round(grade * 2))",
            name="ck_quiz_answers_grade",
        ),
        CheckConstraint(
            "points is null or (points >= 0 and points <= 1)",
            name="ck_quiz_answers_points",
        ),
        UniqueConstraint("attempt_id", "position", name="uq_quiz_answer_position"),
    )


# -----------------------------------------------------------------------------
# AI agent access (MCP). See app.security.mcp_tokens and app.services.mcp_oauth.
# -----------------------------------------------------------------------------


class McpClient(Base):
    """An MCP client application that registered itself (RFC 7591).

    Every client is public: it proves possession with PKCE, never a secret.
    """

    __tablename__ = "mcp_clients"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    client_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    client_name: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    # The registered metadata as returned to the client, without credentials.
    info: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow
    )


class McpGrant(Base):
    """One person's consent for one client, and the scopes it granted."""

    __tablename__ = "mcp_grants"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    client_pk: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("mcp_clients.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    scopes: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    # The account's session and second-factor versions at consent. Deactivating
    # the account advances the first; changing or resetting its password or
    # second factors advances the second. Either ends the grant permanently.
    session_version: Mapped[int] = mapped_column(Integer, nullable=False)
    mfa_version: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    client = relationship("McpClient")


class McpConsentRequest(Base):
    """A client's authorisation request, waiting for a person to answer it."""

    __tablename__ = "mcp_consent_requests"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    client_pk: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("mcp_clients.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # None when the client named no scopes; the person then chooses from all.
    scopes: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    state: Mapped[str | None] = mapped_column(Text, nullable=True)
    code_challenge: Mapped[str] = mapped_column(String(128), nullable=False)
    redirect_uri: Mapped[str] = mapped_column(Text, nullable=False)
    redirect_uri_provided_explicitly: Mapped[bool] = mapped_column(
        Boolean, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)

    client = relationship("McpClient")


class McpAuthorizationCode(Base):
    __tablename__ = "mcp_authorization_codes"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    grant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("mcp_grants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    code_challenge: Mapped[str] = mapped_column(String(128), nullable=False)
    redirect_uri: Mapped[str] = mapped_column(Text, nullable=False)
    redirect_uri_provided_explicitly: Mapped[bool] = mapped_column(
        Boolean, nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    grant = relationship("McpGrant")


class McpToken(Base):
    """An access or refresh token, kept only as its digest."""

    __tablename__ = "mcp_tokens"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    grant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("mcp_grants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    scopes: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    # A refresh token is used once; presenting it again revokes its grant.
    used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Kept for the grace period after a refresh token is used: with the token
    # itself it yields the pair that use issued (app.security.mcp_tokens).
    rotation_salt: Mapped[str | None] = mapped_column(String(64), nullable=True)

    grant = relationship("McpGrant")

    __table_args__ = (
        CheckConstraint("kind in ('access','refresh')", name="ck_mcp_tokens_kind"),
        # Cleanup (mcp_oauth.remove_expired) runs on public OAuth requests and
        # reads only these rows, however many used refresh tokens a grant has.
        Index(
            "ix_mcp_tokens_salted_used_at",
            "used_at",
            postgresql_where=sql_text("rotation_salt IS NOT NULL"),
        ),
        Index(
            "ix_mcp_tokens_unused_expires_at",
            "expires_at",
            postgresql_where=sql_text("used_at IS NULL"),
        ),
    )


class ChatSettings(Base):
    """Singleton: how long Keen chat keeps conversations after their last
    message; None keeps them until their owner deletes them."""

    __tablename__ = "chat_settings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    retention_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    __table_args__ = (
        CheckConstraint("id = 1", name="ck_chat_settings_singleton"),
        CheckConstraint(
            "retention_days IS NULL OR (retention_days >= 1 AND retention_days <= 3650)",
            name="ck_chat_settings_retention_days",
        ),
    )


class ChatConversation(Base):
    """One person's conversation with Keen chat; only its owner opens it."""

    __tablename__ = "chat_conversations"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow
    )
    # While a turn runs: the time after which another may start, should the
    # one running never finish.
    busy_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    __table_args__ = (
        Index("ix_chat_conversations_user_updated", "user_id", "updated_at"),
        Index("ix_chat_conversations_updated", "updated_at"),
    )


class ChatMessage(Base):
    """A message of a conversation, in the order the model reads them.

    The person's messages, the model's (with the tool calls it made) and each
    tool call's result. A change waits as ``pending`` until the person declines
    it or approves it; an approved change is ``made`` or ``failed`` once Keen
    has its result, and stays ``approved`` if the turn ended before then.
    """

    __tablename__ = "chat_messages"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("chat_conversations.id", ondelete="CASCADE"),
        nullable=False,
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False, default="")
    tool_calls: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    tool_call_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    tool_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    tool_arguments: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # A tool result's read scopes when it was read; once its owner no longer
    # holds one of them, the result is withheld (app.services.chat.store).
    read_with: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow
    )
    __table_args__ = (
        UniqueConstraint(
            "conversation_id", "position", name="uq_chat_messages_position"
        ),
        CheckConstraint(
            "role IN ('user','assistant','tool')", name="ck_chat_messages_role"
        ),
        CheckConstraint(
            "status IS NULL OR status IN "
            "('done','failed','pending','approved','made','declined')",
            name="ck_chat_messages_status",
        ),
    )


class ChatUpload(Base):
    """A file uploaded to a conversation for the model to read or store in
    Keen. Kept a day at most, and never served back."""

    __tablename__ = "chat_uploads"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("chat_conversations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    size: Mapped[int] = mapped_column(Integer, nullable=False)
    data: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    # The file's text, for a UTF-8 text file; None for any other file.
    text: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    __table_args__ = (Index("ix_chat_uploads_user", "user_id"),)


ANOMALY_DIRECTIONS = ("spike", "drop")
ANOMALY_STATUSES = ("open", "dismissed", "promoted")
ANOMALY_DISMISSALS = ("false_positive", "expected")
# A spike is a burst of events; a drop is a source that went quiet or whose
# collection is failing.
ANOMALY_KINDS = ("spike", "quiet", "collection_failing")
ANOMALY_SENSITIVITIES = ("low", "normal", "high")


class AnomalyWatch(Base):
    """How Keen watches one source for anomalies, and how far it has looked.

    An administrator or a holder of anomaly.manage sets the sensitivity and
    may mute a source until a time or until someone unmutes it; detection
    records the last hour it judged. A source without a row is watched at
    normal sensitivity.
    """

    __tablename__ = "anomaly_watches"
    source: Mapped[str] = mapped_column(String(64), primary_key=True)
    sensitivity: Mapped[str] = mapped_column(
        String(8), nullable=False, default="normal"
    )
    muted_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    muted_forever: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    evaluated_through: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    __table_args__ = (
        CheckConstraint(
            f"sensitivity IN ({_sql_values(ANOMALY_SENSITIVITIES)})",
            name="ck_anomaly_watches_sensitivity",
        ),
        CheckConstraint(
            "NOT (muted_forever AND muted_until IS NOT NULL)",
            name="ck_anomaly_watches_one_mute",
        ),
    )


class Anomaly(Base):
    """A change in one or more sources' rhythm, for a person to review.

    Detection opens one when a source spikes or goes quiet, and adds other
    sources whose change starts at about the same time. A reviewer dismisses
    it, or turns it into a story or an incident, which Keen creates only then.
    """

    __tablename__ = "anomalies"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    direction: Mapped[str] = mapped_column(String(8), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="open", index=True
    )
    started_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    # When every source's change ended; None while one continues.
    ended_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    detected_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow
    )
    # Two or more sources changed together that do not usually move together.
    correlated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Most of the sources Keen watches changed at once.
    broad: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    dismissal: Mapped[str | None] = mapped_column(String(16), nullable=True)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    decided_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    story_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("stories.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    incident_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("incidents.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    # When the anomaly's opening, and its becoming correlated, were announced;
    # None until then, so a pass that ends early leaves them to the next.
    opened_notified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    correlated_notified_at: Mapped[datetime | None] = mapped_column(
        DateTime, nullable=True
    )
    # When its end was announced; None while it continues, so it is told
    # again if it ends after a source rejoins it.
    ended_notified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    __table_args__ = (
        CheckConstraint(
            f"direction IN ({_sql_values(ANOMALY_DIRECTIONS)})",
            name="ck_anomalies_direction",
        ),
        CheckConstraint(
            f"status IN ({_sql_values(ANOMALY_STATUSES)})",
            name="ck_anomalies_status",
        ),
        CheckConstraint(
            f"dismissal IS NULL OR dismissal IN ({_sql_values(ANOMALY_DISMISSALS)})",
            name="ck_anomalies_dismissal",
        ),
    )


class AnomalyMember(Base):
    """One source's part in an anomaly: what changed, when, and by how much."""

    __tablename__ = "anomaly_members"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    anomaly_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("anomalies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source: Mapped[str] = mapped_column(String(64), nullable=False)
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Events seen and usually seen over the member's hours: for a spike, in
    # its busy hours; for a drop, in the same span of nearby weeks.
    observed_events: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    expected_events: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    score: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    # Hours in a row back to normal; a spike ends after a few.
    normal_hours: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # The source's hourly counts usually rise and fall with another member's.
    usually_together: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    __table_args__ = (
        CheckConstraint(
            f"kind IN ({_sql_values(ANOMALY_KINDS)})", name="ck_anomaly_members_kind"
        ),
        # A source has one continuing spike and one continuing drop at most.
        Index(
            "uq_anomaly_members_continuing",
            "source",
            sql_text("(kind = 'spike')"),
            unique=True,
            postgresql_where=sql_text("ended_at IS NULL"),
        ),
        Index("ix_anomaly_members_source", "source", "started_at"),
    )
