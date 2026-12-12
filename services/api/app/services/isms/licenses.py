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

A licence has a page of its own, as an asset does: the assets naming it and
their owners, its files (such as its contract or certificate, stored under
the shared rules of ``record_files``), its links to outside pages, its
comments and its history. ISMS readers read and download; ISMS managers
change them.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

from cryptography.fernet import InvalidToken
from mosp.core import task_deadline
from mosp.core.datetime_utils import utc_now_naive as _utcnow
from mosp.services.context import ChangeContext
from mosp.services.errors import DomainError
from mosp.services.features import state
from mosp.services.text import clean_text
from mosp.services.uploads import Upload
from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session, joinedload

from app.core.record_reference import reference
from app.db.models import (
    IsmsLicense,
    IsmsLicenseAttachment,
    IsmsLicenseUrl,
    RiskAsset,
    User,
)
from app.integrations.errors import IntegrationError
from app.integrations.transport import decrypt, encrypt
from app.services import inbox, outside_links, record_files
from app.services.entity_changelog import record_change
from app.services.frameworks import framework_parameter
from app.services.schedules import today_for_schedule

from .asset_alerts import owner_accounts
from .common import _list_response
from .mutations import license_by_name, license_or_404
from .schemas import MAX_LICENSE_URLS, LicensePayload
from .serializers import ASSET_STATUS_LABELS, _license_out

ENTITY = "license"
NO_KEY = "Set KEEN_INTEGRATION_SECRET_KEY on the API before recording licence codes"
# The files one licence keeps; each request adds at most MAX_ATTACHMENTS.
MAX_LICENSE_ATTACHMENTS = 100
FILES = record_files.Shelf(
    model=IsmsLicenseAttachment,
    owner="license_id",
    folder="licenses",
    prefix="keen_license_",
    noun="Licence attachment",
    holder="A licence",
    limit=MAX_LICENSE_ATTACHMENTS,
    download=lambda license_id, file_id: (
        f"/api/v1/isms/licenses/{license_id}/attachments/{file_id}/download"
    ),
)
# Where a licence's term stands, as the register filters it: due within its
# notice, expired past its end, or either ("attention").
TERMS = ("attention", "due", "expired")


def _history(db: Session, row: IsmsLicense) -> dict[str, Any]:
    """A licence as its history records it: without where its term stands,
    which changes with the date alone, and with its links' addresses."""
    out = _license_out(row)
    del out["term"]
    out["links"] = [
        link.url
        for link in outside_links.links_of(
            db, IsmsLicenseUrl, "license_id", row.id, limit=MAX_LICENSE_URLS
        )
    ]
    return out


def _asset_counts(db: Session, ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    if not ids:
        return {}
    return {
        license_id: int(count)
        for license_id, count in db.query(RiskAsset.license_id, func.count())
        .filter(RiskAsset.license_id.in_(ids))
        .group_by(RiskAsset.license_id)
    }


def licenses_out(db: Session, rows: list[IsmsLicense]) -> list[dict[str, Any]]:
    """The licences as lists show them, their assets counted at once."""
    counts = _asset_counts(db, [row.id for row in rows])
    return [_license_out(row, counts.get(row.id, 0)) for row in rows]


def license_detail(db: Session, row: IsmsLicense) -> dict[str, Any]:
    """A licence as its own page shows it: with the assets naming it and
    their owners, its outside links and its files."""
    assets = (
        db.query(RiskAsset)
        .options(joinedload(RiskAsset.owner_org_node))
        .filter(RiskAsset.license_id == row.id)
        .order_by(func.lower(RiskAsset.name), RiskAsset.id)
        .all()
    )
    out = _license_out(row, len(assets))
    out["assets"] = [
        {
            **reference(asset, "name", "status"),
            "status_label": ASSET_STATUS_LABELS[asset.status],
            "owner_org_node": reference(asset.owner_org_node, "name"),
        }
        for asset in assets
    ]
    out["links"] = outside_links.described(
        db, IsmsLicenseUrl, "license_id", row.id, limit=MAX_LICENSE_URLS
    )
    out["attachments"] = record_files.described(db, FILES, row.id)
    return out


def _term_condition(term: str, today: date):
    """The licences whose term stands as ``term`` names."""
    if term not in TERMS:
        raise DomainError(400, "Unknown licence term")
    in_notice = IsmsLicense.ends_on - IsmsLicense.renewal_notice_days <= today
    if term == "expired":
        return IsmsLicense.ends_on < today
    if term == "due":
        return and_(IsmsLicense.ends_on >= today, in_notice)
    return and_(IsmsLicense.ends_on.isnot(None), in_notice)


def list_licenses(
    *,
    q: str,
    framework: str,
    limit: int,
    offset: int,
    user: User,
    db: Session,
    term: str = "",
):
    """The licences matching ``q``, by name; ``term`` keeps those due within
    their notice, expired, or either (``attention``)."""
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
    if term:
        qry = qry.filter(_term_condition(term, today_for_schedule()))
    total = int(qry.count() or 0)
    rows = (
        qry.order_by(func.lower(IsmsLicense.name).asc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return _list_response(licenses_out(db, rows), total, limit, offset, fw)


def get_license(*, license_id: str, user: User, db: Session):
    return license_detail(db, license_or_404(db, license_id))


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
    if payload.links is not None:
        outside_links.replace_links(
            db, IsmsLicenseUrl, "license_id", row.id, payload.links
        )
    record_change(db, ENTITY, row.id, "created", None, _history(db, row), user, context)
    db.commit()
    db.refresh(row)
    return license_detail(db, row)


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
    before = _history(db, row)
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
    if payload.links is not None:
        outside_links.replace_links(
            db, IsmsLicenseUrl, "license_id", row.id, payload.links
        )
    db.add(row)
    db.flush()
    record_change(
        db, ENTITY, row.id, "updated", before, _history(db, row), user, context
    )
    review(db, row, actor=user, today=today_for_schedule())
    db.commit()
    db.refresh(row)
    return license_detail(db, row)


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
    record_change(db, ENTITY, row.id, "deleted", _history(db, row), None, user, context)
    inbox.forget(db, inbox.LICENSE_EXPIRING, row.id)
    # Links and files cascade with the licence; the files' stored objects are
    # queued for deletion.
    record_files.remove_all(db, FILES, row.id)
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


# --- Files --------------------------------------------------------------------


def add_attachments(
    *,
    license_id: str,
    files: list[Upload],
    user: User,
    db: Session,
    context: ChangeContext,
):
    """Keep files with a licence, all or none, under the shared rules.

    The files are checked and stored before the licence's row is locked, so
    no edit of the licence waits on storage; the lock keeps its count of
    files within the limit when files arrive together.
    """
    target = license_or_404(db, license_id).id
    # No transaction waits on the storage writes below.
    db.rollback()
    now = _utcnow()
    stored = record_files.store(db, FILES, target, files)
    # The licence may have gone while the files were stored.
    row = license_or_404(db, target, lock=True)
    names = record_files.keep(db, FILES, row.id, stored, user=user, now=now)
    row.updated_at = now
    record_change(
        db,
        ENTITY,
        row.id,
        "attachments_added",
        {"name": row.name},
        {"name": row.name, "attachments": names},
        user,
        context,
    )
    db.commit()
    return license_detail(db, row)


def download_attachment(
    *, license_id: str, attachment_id: str, user: User, db: Session
):
    """One of the licence's files, for ISMS readers, as a download."""
    row = license_or_404(db, license_id)
    return record_files.download(record_files.one(db, FILES, row.id, attachment_id))


def remove_attachment(
    *,
    license_id: str,
    attachment_id: str,
    user: User,
    db: Session,
    context: ChangeContext,
):
    """Remove a file from a licence; its stored object goes with it."""
    row = license_or_404(db, license_id, lock=True)
    file = record_files.one(db, FILES, row.id, attachment_id)
    record_files.remove(db, file)
    row.updated_at = _utcnow()
    record_change(
        db,
        ENTITY,
        row.id,
        "attachment_removed",
        {"name": row.name, "attachment": file.filename},
        {"name": row.name},
        user,
        context,
    )
    db.commit()
    return license_detail(db, row)
