"""Accounts and what they may do: users, groups and permissions (the
tables mosp.db.accounts declares), sign-in identities, second factors,
single sign-on email links, saved searches and the audit trail."""

from __future__ import annotations

import uuid
from datetime import datetime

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
from sqlalchemy import Boolean, DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base


class AuditLog(Base, AuditLogMixin):
    pass


# Many-to-many user <-> group
# The account tables' links (mosp.db.accounts).
user_groups, user_permissions, group_permissions = association_tables(Base.metadata)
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


class UserSsoEmail(Base, UserSsoEmailMixin):
    pass


class SsoEmailChallenge(Base, SsoEmailChallengeMixin):
    pass
