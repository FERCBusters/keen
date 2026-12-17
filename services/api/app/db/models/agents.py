"""KEEN Agents: enrolment, the agents and their keys, and the evidence they
send in UEU batches."""

from __future__ import annotations

import uuid
from datetime import datetime

from mosp.core.datetime_utils import utc_now_naive as utcnow
from sqlalchemy import (
    BigInteger,
    Boolean,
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
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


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
