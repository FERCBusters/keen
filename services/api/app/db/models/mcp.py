"""AI agent access (MCP) and Keen chat: registered clients, grants, consent,
authorization codes and tokens (see app.security.mcp_tokens and
app.services.mcp_oauth), and chat settings, conversations, messages and
uploads."""

from __future__ import annotations

import uuid
from datetime import datetime

from mosp.core.datetime_utils import utc_now_naive as utcnow
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base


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
