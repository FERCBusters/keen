"""Who reads anomalies, who settles them, and who is told when one opens.

- ``anomaly.read`` reads anomalies: the sources whose rhythm changed, when,
  and the events seen and usually seen. It reads no event: the links to a
  source's events open the Events page, which asks for ``events.read``.
- ``anomaly.manage`` reads them too, settles them (dismisses one, or makes a
  story or an incident from it, which also needs the permission that creates
  that record) and tunes each source's watch. Its holders and administrators
  are told when an anomaly opens.

An MCP connection reads no anomaly: no tool reaches the anomaly routes.
"""

from __future__ import annotations

import uuid

from mosp.security.auth import ROLE_ADMIN, ROLE_INHERIT
from mosp.security.permissions import has_permission
from mosp.services.errors import DomainError
from sqlalchemy import exists, or_, select
from sqlalchemy.orm import Session

from app.db.models import (
    Group,
    Permission,
    User,
    group_permissions,
    user_groups,
    user_permissions,
)

READ = "anomaly.read"
MANAGE = "anomaly.manage"


def can_manage(db: Session, user: User) -> bool:
    return not user.scope_limited and has_permission(db, user, MANAGE)


def can_read(db: Session, user: User) -> bool:
    return can_manage(db, user) or (
        not user.scope_limited and has_permission(db, user, READ)
    )


def require_read(db: Session, user: User) -> None:
    if not can_read(db, user):
        raise DomainError(403, "anomaly.read permission required")


def require_manage(db: Session, user: User) -> None:
    if not can_manage(db, user):
        raise DomainError(403, "anomaly.manage permission required")


def recipients(db: Session) -> list[uuid.UUID]:
    """The active accounts told when an anomaly opens: administrators, by
    their own role or a group's, and holders of anomaly.manage, directly or
    through a group."""
    manage = select(Permission.id).where(Permission.code == MANAGE)
    in_admin_group = exists(
        select(1)
        .select_from(user_groups.join(Group, Group.id == user_groups.c.group_id))
        .where(user_groups.c.user_id == User.id, Group.role == ROLE_ADMIN)
    )
    direct = exists(
        select(1).where(
            user_permissions.c.user_id == User.id,
            user_permissions.c.permission_id.in_(manage),
        )
    )
    via_group = exists(
        select(1)
        .select_from(
            user_groups.join(
                group_permissions,
                group_permissions.c.group_id == user_groups.c.group_id,
            )
        )
        .where(
            user_groups.c.user_id == User.id,
            group_permissions.c.permission_id.in_(manage),
        )
    )
    rows = db.execute(
        select(User.id)
        .where(
            User.is_active.is_(True),
            or_(
                User.role == ROLE_ADMIN,
                (User.role == ROLE_INHERIT) & in_admin_group,
                direct,
                via_group,
            ),
        )
        .order_by(User.id)
    )
    return [uid for (uid,) in rows]
