"""ISMS permission predicates shared by entry points."""

import uuid

from mosp.security.permissions import (
    has_any_permission,
    has_permission,
    permission_refused,
)
from mosp.security.roles import is_active_user
from sqlalchemy import CompoundSelect, select
from sqlalchemy.orm import Session

from app.db.models import IsmsMeetingAttendee, IsmsMeetingPerson, IsmsPerson, User
from app.security.permissions import ISMS_READ_PERMISSION, has_shared_permission
from app.services.disclosure import reads_kinds

from .constants import (
    ISMS_MANAGE_PERMISSION,
    RISK_MANAGE_PERMISSION,
    RISK_READ_PERMISSION,
)


def can_read_isms(db: Session, user: User | None) -> bool:
    # Risk readers and managers also read the ISMS registers.
    return has_any_permission(
        db, user, ISMS_READ_PERMISSION, ISMS_MANAGE_PERMISSION
    ) or has_shared_permission(db, user, RISK_READ_PERMISSION, RISK_MANAGE_PERMISSION)


# The ISMS registers. The people named on one of their records (a meeting's
# attendees, an asset's owning role, an objective's or legal item's owner)
# read that record without this; the rule is the register's.
reads_kinds(
    can_read_isms,
    "person",
    "vendor",
    "asset",
    "license",
    "document",
    "objective",
    "meeting",
    "org_node",
    "swot",
    "legal_item",
    "effectiveness_measure",
    "effectiveness_metric",
    "access_control_matrix",
)


def can_manage_isms(db: Session, user: User | None) -> bool:
    # Risk managers also manage the ISMS registers.
    return has_permission(db, user, ISMS_MANAGE_PERMISSION) or has_shared_permission(
        db, user, RISK_MANAGE_PERMISSION
    )


def require_isms(db: Session, user: User | None, *, write: bool = False) -> None:
    """Refuse a caller who cannot read the ISMS registers, or, for a
    ``write``, manage them."""
    if not (can_manage_isms(db, user) if write else can_read_isms(db, user)):
        raise permission_refused("isms.manage" if write else "isms.read")


def require_posture_read(db: Session, user: User | None) -> None:
    """Refuse a caller who cannot read a workstation's or a cloud vendor's
    posture. Posture is derived evidence, so access to the People or Vendor
    register alone never discloses it: it needs ISMS read access and
    events.read."""
    if not can_read_isms(db, user):
        raise permission_refused("isms.read")
    if not has_permission(db, user, "events.read"):
        raise permission_refused("events.read")


def meeting_ids_for(user: User) -> CompoundSelect:
    """Meetings a person is recorded on, as an attendee or with apologies,
    through their account or a People record linked to it."""
    people = select(IsmsPerson.id).where(IsmsPerson.user_id == user.id)
    return (
        select(IsmsMeetingAttendee.meeting_id)
        .where(IsmsMeetingAttendee.user_id == user.id)
        .union(
            select(IsmsMeetingPerson.meeting_id).where(
                IsmsMeetingPerson.person_id.in_(people)
            )
        )
    )


def can_read_meeting(db: Session, user: User | None, meeting_id: uuid.UUID) -> bool:
    """ISMS readers read every meeting; others read the meetings they are on."""
    if not is_active_user(user):
        return False
    if can_read_isms(db, user):
        return True
    on = meeting_ids_for(user).subquery()
    found = db.scalar(
        select(on.c.meeting_id).where(on.c.meeting_id == meeting_id).limit(1)
    )
    return found is not None
