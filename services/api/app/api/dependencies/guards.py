"""Route guards: the signed-in callers each of Keen's access checks admits,
made with mosp's guard factories (``mosp.api.guards``)."""

from __future__ import annotations

from mosp.api.guards import guard_with, permission_guard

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
