"""Where evidence comes from: each source's connections and collection
state, and the custom API ingesters."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from mosp.core.datetime_utils import to_utc_naive
from mosp.core.datetime_utils import utc_now_naive as utcnow
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, validates

from app.db.session import Base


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


class SourceIngestionState(Base):
    __tablename__ = "source_ingestion_states"
    source: Mapped[str] = mapped_column(String(64), primary_key=True)
    paused: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow
    )
    updated_by: Mapped[str | None] = mapped_column(String(256), nullable=True)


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
