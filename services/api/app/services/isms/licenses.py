"""The licences assets name: open-source licences, subscriptions, keys.

A licence has a name and a description, and may carry a licence code, a term
(start and end dates), whether it renews itself, and how many days before its
end the owners of its assets are told. ISMS readers list licences and see
whether a code is recorded; the code itself is kept encrypted with
``KEEN_INTEGRATION_SECRET_KEY`` and only an ISMS manager reads it, one
request at a time, each read recorded in the licence's history. Model Context
Protocol connections never receive a code.

From ``renewal_notice_days`` before its end, a licence named by an active
asset tells that asset's owners, once for each end date: a save that brings
the licence into its notice tells them then, and the daily reminder run tells
them otherwise. A new end date withdraws the earlier notifications.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from cryptography.fernet import InvalidToken
from mosp.core import task_deadline
from mosp.core.datetime_utils import utc_now_naive as _utcnow
from mosp.services.context import ChangeContext
from mosp.services.errors import DomainError
from mosp.services.features import state
from mosp.services.text import clean_text
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.db.models import IsmsLicense, RiskAsset, User
from app.integrations.errors import IntegrationError
from app.integrations.transport import decrypt, encrypt
from app.services import inbox
from app.services.entity_changelog import record_change
from app.services.frameworks import framework_parameter
from app.services.schedules import today_for_schedule

from .asset_alerts import owner_accounts
from .common import _list_response
from .mutations import license_by_name, license_or_404
from .schemas import LicensePayload
from .serializers import _license_out


def _history(row: IsmsLicense) -> dict[str, Any]:
    """A licence as its history records it: without where its term stands,
    which changes with the date alone."""
    out = _license_out(row)
    del out["term"]
    return out


ENTITY = "license"
NO_KEY = "Set KEEN_INTEGRATION_SECRET_KEY on the API before recording licence codes"


def list_licenses(
    *, q: str, framework: str, limit: int, offset: int, user: User, db: Session
):
    fw = framework_parameter(framework)
    limit = max(1, min(int(limit or 500), 1000))
    offset = max(0, int(offset or 0))
    qry = db.query(IsmsLicense)
    if q.strip():
        needle = f"%{q.strip()}%"
        qry = qry.filter(
            or_(
                IsmsLicense.name.ilike(needle),
                IsmsLicense.description.ilike(needle),
            )
        )
    total = int(qry.count() or 0)
    rows = (
        qry.order_by(func.lower(IsmsLicense.name).asc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return _list_response(
        [_license_out(row) for row in rows],
        total,
        limit,
        offset,
        fw,
    )


def _sealed(code: str) -> str:
    try:
        return encrypt(code)
    except IntegrationError:
        raise DomainError(503, NO_KEY) from None


def _apply(row: IsmsLicense, payload: LicensePayload) -> None:
    """Set the fields the payload names; an update leaves the others as they
    are, as PATCH does elsewhere."""
    fields = payload.model_fields_set
    if row.name is None or "name" in fields:
        row.name = clean_text(payload.name, max_len=256, required=True, label="license")
    if row.description is None or "description" in fields:
        row.description = clean_text(payload.description, max_len=12000)
    if "code" in fields:
        code = (payload.code or "").strip()
        row.code_encrypted = _sealed(code) if code else ""
    if "starts_on" in fields:
        row.starts_on = payload.starts_on
    if "ends_on" in fields:
        row.ends_on = payload.ends_on
    if payload.auto_renews is not None:
        row.auto_renews = payload.auto_renews
    if payload.renewal_notice_days is not None:
        row.renewal_notice_days = payload.renewal_notice_days
    if row.starts_on and row.ends_on and row.ends_on < row.starts_on:
        raise DomainError(400, "A licence cannot end before it starts")
    row.updated_at = _utcnow()


def _assets(db: Session, row: IsmsLicense) -> list[RiskAsset]:
    return db.query(RiskAsset).filter(RiskAsset.license_id == row.id).all()


def review(db: Session, row: IsmsLicense, *, actor: User | None, today: date) -> int:
    """Tell the owners of the licence's active assets, once for its end date,
    when it is within its notice or past its end. Returns how many were told.

    A licence whose assets have no owners yet is told about once one does.
    """
    if row.ends_on is None or row.expiry_notified_for == row.ends_on:
        return 0
    if (row.ends_on - today).days > row.renewal_notice_days:
        return 0
    owners = owner_accounts(db, _assets(db, row))
    if not owners:
        return 0
    row.expiry_notified_for = row.ends_on
    return inbox.license_expiring(db, row, owners, actor)


def create_license(
    *,
    payload: LicensePayload,
    context: ChangeContext,
    framework: str,
    user: User,
    db: Session,
):
    framework_parameter(framework)
    name = clean_text(payload.name, max_len=256, required=True, label="license")
    existing = license_by_name(db, name)
    if existing:
        raise DomainError(status_code=400, detail="License already exists")
    row = IsmsLicense(
        name=name,
        description="",
        created_by_user_id=user.id,
        created_at=_utcnow(),
    )
    _apply(row, payload)
    db.add(row)
    db.flush()
    record_change(db, ENTITY, row.id, "created", None, _history(row), user, context)
    db.commit()
    db.refresh(row)
    return _license_out(row)


def update_license(
    *,
    license_id: str,
    payload: LicensePayload,
    context: ChangeContext,
    framework: str,
    user: User,
    db: Session,
):
    framework_parameter(framework)
    row = license_or_404(db, license_id)
    before = _history(row)
    ends_on = row.ends_on
    # An update that names no new name keeps the licence's own.
    if "name" in payload.model_fields_set:
        new_name = clean_text(payload.name, max_len=256, required=True, label="license")
        conflict = (
            db.query(IsmsLicense)
            .filter(
                func.lower(IsmsLicense.name) == func.lower(new_name),
                IsmsLicense.id != row.id,
            )
            .first()
        )
        if conflict:
            raise DomainError(status_code=400, detail="License already exists")
    _apply(row, payload)
    # Register searches match each asset's stored licence name.
    db.query(RiskAsset).filter(RiskAsset.license_id == row.id).update(
        {RiskAsset.license: row.name, RiskAsset.updated_at: _utcnow()},
        synchronize_session=False,
    )
    if row.ends_on != ends_on:
        # Owners were told about the old end date; the new one is told afresh.
        row.expiry_notified_for = None
        inbox.forget(db, inbox.LICENSE_EXPIRING, row.id)
    db.add(row)
    db.flush()
    record_change(db, ENTITY, row.id, "updated", before, _history(row), user, context)
    review(db, row, actor=user, today=today_for_schedule())
    db.commit()
    db.refresh(row)
    return _license_out(row)


def delete_license(
    *, license_id: str, context: ChangeContext, framework: str, user: User, db: Session
):
    framework_parameter(framework)
    row = license_or_404(db, license_id)
    in_use = db.query(RiskAsset.id).filter(RiskAsset.license_id == row.id).first()
    if in_use:
        raise DomainError(
            status_code=400,
            detail="Cannot delete a license that is related to one or more assets",
        )
    record_change(db, ENTITY, row.id, "deleted", _history(row), None, user, context)
    inbox.forget(db, inbox.LICENSE_EXPIRING, row.id)
    db.delete(row)
    db.commit()
    return {"ok": True}


def reveal_code(
    *, license_id: str, context: ChangeContext, user: User, db: Session
) -> dict[str, Any]:
    """The licence's code, for an ISMS manager; the licence's history records
    who read it."""
    row = license_or_404(db, license_id)
    if not row.code_encrypted:
        raise DomainError(404, "No licence code is recorded")
    try:
        code = decrypt(row.code_encrypted)
    except IntegrationError:
        raise DomainError(503, NO_KEY) from None
    except InvalidToken:
        # Another key sealed it; the code is unreadable until it is entered again.
        raise DomainError(
            409, "The licence code cannot be read with the current key; enter it again"
        ) from None
    record_change(
        db,
        ENTITY,
        row.id,
        "code_viewed",
        {"name": row.name},
        {"name": row.name, "code_viewed_by": user.username},
        user,
        context,
    )
    db.commit()
    return {"code": code}


def review_licences(db: Session, *, today: date | None = None) -> dict[str, Any]:
    """Tell the owners of each licence within its notice that has not told
    them about its end date yet; the daily reminder run calls this."""
    if not state(db, refresh=True).enabled("assets"):
        return {"enabled": False, "told": 0}
    today = today or today_for_schedule()
    ids = [
        license_id
        for (license_id,) in db.query(IsmsLicense.id)
        .filter(
            IsmsLicense.ends_on.isnot(None),
            or_(
                IsmsLicense.expiry_notified_for.is_(None),
                IsmsLicense.expiry_notified_for != IsmsLicense.ends_on,
            ),
            IsmsLicense.ends_on - IsmsLicense.renewal_notice_days <= today,
        )
        .order_by(IsmsLicense.ends_on, IsmsLicense.id)
    ]
    told = 0
    for license_id in ids:
        # A run past its deadline tells no further licence; the next run does.
        task_deadline.check()
        row = db.get(IsmsLicense, license_id)
        if row is None:
            # Deleted since it was listed.
            continue
        # Two runs, or a run and a save, telling at once tell each owner
        # once: an owner holds one notification of each licence.
        told += review(db, row, actor=None, today=today)
        db.commit()
    return {"enabled": True, "told": told}
