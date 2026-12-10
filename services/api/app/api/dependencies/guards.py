"""Route guards: the signed-in callers a permission check admits."""

from __future__ import annotations

from collections.abc import Callable

from fastapi import Depends, Request
from mosp.security.auth import require_authenticated
from sqlalchemy.orm import Session

from app.db.models import User
from app.db.session import get_db
from app.security.permissions import permission_refused
from app.services import stories
from app.services.audits.access import (
    can_admin_audits,
    can_manage_audits,
    can_read_audits,
)
from app.services.isms.access import can_manage_isms, can_read_isms
from app.services.pestle import can_manage_pestle, can_read_pestle
from app.services.quizzes import access as quizzes
from app.services.risks import can_manage_risks, can_read_risks


def guard_with(require: Callable[[Session, User], None]) -> Callable[..., User]:
    """A route dependency admitting a signed-in caller whom ``require``, a
    domain's own access check, does not refuse."""

    def guard(request: Request, db: Session = Depends(get_db)) -> User:
        user = require_authenticated(request)
        require(db, user)
        return user

    return guard


def permission_guard(
    check: Callable[[Session, User], bool], *codes: str
) -> Callable[..., User]:
    """A route dependency admitting a signed-in caller ``check`` admits, and
    refusing anyone else as lacking ``codes``."""

    def require(db: Session, user: User) -> None:
        if not check(db, user):
            raise permission_refused(*codes)

    return guard_with(require)


require_isms_read = permission_guard(can_read_isms, "isms.read")
require_isms_manage = permission_guard(can_manage_isms, "isms.manage")
require_audit_read = permission_guard(can_read_audits, "audits.read")
require_audit_manage = permission_guard(can_manage_audits, "audits.manage")
require_audit_admin = permission_guard(can_admin_audits, "audits.admin")
require_pestle_read = permission_guard(can_read_pestle, "pestle.read")
require_pestle_manage = permission_guard(can_manage_pestle, "pestle.manage")
require_risk_read = permission_guard(can_read_risks, "risk.read")
require_risk_manage = permission_guard(can_manage_risks, "risk.manage")
require_quiz_read = guard_with(quizzes.require_read)
require_quiz_manage = guard_with(quizzes.require_manage)
require_stories_read = guard_with(stories.require_read)
require_stories_manage = guard_with(stories.require_manage)
