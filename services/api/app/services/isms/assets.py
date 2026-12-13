"""The asset register: assets, their categories and locations, the people
they are assigned to, and the files and links kept with them.

An asset sits in a category and subcategory, may name a licence
(``licenses``), an owning organisation chart role, the vendor that supplies
it and the location it is held at, and records its lifecycle status, model,
procurement and warranty. An asset counted in stock is assigned to people
within its quantity (``asset_stock``). ISMS readers read the register, its
files included; ISMS managers change it.
"""

from __future__ import annotations

import uuid
from typing import Any

from mosp.core.datetime_utils import utc_now_naive as _utcnow
from mosp.core.identifiers import try_uuid as _try_uuid
from mosp.services.context import ChangeContext
from mosp.services.errors import DomainError
from mosp.services.text import clean_text
from mosp.services.uploads import Upload
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.db.models import (
    ASSET_STATUSES,
    IsmsAssetAttachment,
    IsmsAssetLocation,
    IsmsAssetUrl,
    IsmsLicense,
    IsmsPerson,
    IsmsPersonAsset,
    IsmsVendor,
    Risk,
    RiskAsset,
    RiskAssetSubcategory,
    RiskCategory,
    User,
)
from app.services import inbox, outside_links, record_files
from app.services.disclosure import EVERYTHING, Reader, shown
from app.services.entity_changelog import record_change
from app.services.frameworks import framework_parameter
from app.services.schedules import today_for_schedule

from . import licenses
from .asset_alerts import assigned_units
from .asset_stock import require_quantity, require_units, review
from .common import _list_response
from .mutations import (
    _apply_links,
    _asset_category_or_create,
    _asset_name_from_payload,
    _asset_subcategory_or_create,
    _delete_entity_links,
    _license_from_payload,
    asset_or_404,
    org_node_or_400,
)
from .schemas import (
    MAX_ASSET_URLS,
    AssetAssignmentPayload,
    AssetCategoryPayload,
    AssetLocationPayload,
    AssetPayload,
    AssetSubcategoryPayload,
)
from .serializers import (
    ASSET_PLAN,
    _asset_categories_out,
    _asset_history,
    _asset_out,
    _location_out,
    asset_assignments,
)

# The files one asset keeps; each request adds at most MAX_ATTACHMENTS.
MAX_ASSET_ATTACHMENTS = 100
FILES = record_files.Shelf(
    model=IsmsAssetAttachment,
    owner="asset_id",
    folder="assets",
    prefix="keen_asset_",
    noun="Asset attachment",
    holder="An asset",
    limit=MAX_ASSET_ATTACHMENTS,
    download=lambda asset_id, file_id: (
        f"/api/v1/isms/assets/{asset_id}/attachments/{file_id}/download"
    ),
)
# Single-line text fields an asset records, with their longest values.
_TEXT_FIELDS = {
    "manufacturer": 256,
    "model": 256,
    "era": 64,
    "purchased_from": 256,
    "purchase_reference": 128,
}


def list_asset_categories(*, user: User, db: Session):
    return {"items": _asset_categories_out(db)}


def create_asset_category(*, payload: AssetCategoryPayload, user: User, db: Session):
    name = clean_text(payload.name, max_len=128, required=True, label="name")
    existing = (
        db.query(RiskCategory)
        .filter(func.lower(RiskCategory.name) == func.lower(name))
        .first()
    )
    if existing:
        raise DomainError(status_code=400, detail="Asset category already exists")
    row = RiskCategory(name=name, created_at=_utcnow(), updated_at=_utcnow())
    db.add(row)
    db.flush()
    db.add(
        RiskAssetSubcategory(
            category_id=row.id,
            name="General",
            created_at=_utcnow(),
            updated_at=_utcnow(),
        )
    )
    db.commit()
    db.refresh(row)
    return {"id": str(row.id), "name": row.name}


def create_asset_subcategory(
    *, payload: AssetSubcategoryPayload, user: User, db: Session
):
    category = _asset_category_or_create(
        db, category_id=payload.category_id, category_name=payload.category_name
    )
    name = clean_text(payload.name, max_len=128, required=True, label="name")
    existing = (
        db.query(RiskAssetSubcategory)
        .filter(
            RiskAssetSubcategory.category_id == category.id,
            func.lower(RiskAssetSubcategory.name) == func.lower(name),
        )
        .first()
    )
    if existing:
        raise DomainError(status_code=400, detail="Asset subcategory already exists")
    row = RiskAssetSubcategory(
        category_id=category.id,
        name=name,
        created_at=_utcnow(),
        updated_at=_utcnow(),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return {"id": str(row.id), "name": row.name, "category_id": str(row.category_id)}


# --- Locations ----------------------------------------------------------------


def _location_or_404(db: Session, location_id: str) -> IsmsAssetLocation:
    lid = _try_uuid(location_id)
    row = db.get(IsmsAssetLocation, lid) if lid else None
    if row is None:
        raise DomainError(404, "Location not found")
    return row


def _location_named(db: Session, name: str, *, besides=None) -> None:
    query = db.query(IsmsAssetLocation.id).filter(
        func.lower(IsmsAssetLocation.name) == func.lower(name)
    )
    if besides is not None:
        query = query.filter(IsmsAssetLocation.id != besides)
    if query.first():
        raise DomainError(400, "Location already exists")


def _location_counts(db: Session) -> dict[uuid.UUID, int]:
    return {
        location_id: int(count)
        for location_id, count in db.query(RiskAsset.location_id, func.count())
        .filter(RiskAsset.location_id.isnot(None))
        .group_by(RiskAsset.location_id)
    }


def locations_out(db: Session) -> list[dict[str, Any]]:
    """Every location, by name, with how many assets it holds."""
    counts = _location_counts(db)
    rows = db.query(IsmsAssetLocation).order_by(func.lower(IsmsAssetLocation.name))
    return [_location_out(row, counts.get(row.id, 0)) for row in rows]


def list_asset_locations(*, user: User, db: Session):
    return {"items": locations_out(db)}


def create_asset_location(*, payload: AssetLocationPayload, user: User, db: Session):
    name = clean_text(
        payload.name, max_len=256, required=True, single_line=True, label="name"
    )
    _location_named(db, name)
    now = _utcnow()
    row = IsmsAssetLocation(
        name=name,
        description=clean_text(payload.description, max_len=12000),
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    db.commit()
    return _location_out(row, 0)


def update_asset_location(
    *, location_id: str, payload: AssetLocationPayload, user: User, db: Session
):
    row = _location_or_404(db, location_id)
    fields = payload.model_fields_set
    if "name" in fields:
        name = clean_text(
            payload.name, max_len=256, required=True, single_line=True, label="name"
        )
        _location_named(db, name, besides=row.id)
        row.name = name
    if "description" in fields:
        row.description = clean_text(payload.description, max_len=12000)
    row.updated_at = _utcnow()
    db.commit()
    return _location_out(row, _location_counts(db).get(row.id, 0))


def delete_asset_location(*, location_id: str, user: User, db: Session):
    row = _location_or_404(db, location_id)
    if db.query(RiskAsset.id).filter(RiskAsset.location_id == row.id).first():
        raise DomainError(400, "Cannot delete a location that holds assets")
    db.delete(row)
    db.commit()
    return {"ok": True}


# --- Assets -------------------------------------------------------------------


def _vendor_or_400(db: Session, vendor_id: uuid.UUID | None) -> uuid.UUID | None:
    if vendor_id is not None and db.get(IsmsVendor, vendor_id) is None:
        raise DomainError(400, "Unknown vendor")
    return vendor_id


def _location_or_400(db: Session, location_id: uuid.UUID | None) -> uuid.UUID | None:
    if location_id is not None and db.get(IsmsAssetLocation, location_id) is None:
        raise DomainError(400, "Unknown location")
    return location_id


def _currency(raw: str | None) -> str:
    code = (raw or "").strip().upper()
    if code and not (len(code) == 3 and code.isascii() and code.isalpha()):
        raise DomainError(400, "Currency must be a three-letter code, such as AUD")
    return code


def _apply_details(
    db: Session, row: RiskAsset, payload: AssetPayload, fields: set[str]
) -> None:
    """Set the lifecycle, model, location, procurement, warranty and stock
    fields the payload names; the others stay as they are."""
    for name, limit in _TEXT_FIELDS.items():
        if name in fields:
            value = clean_text(
                getattr(payload, name),
                max_len=limit,
                single_line=True,
                label=name.replace("_", " "),
            )
            setattr(row, name, value)
    if payload.status is not None:
        row.status = payload.status
    if "location_id" in fields:
        row.location_id = _location_or_400(db, payload.location_id)
    if "vendor_id" in fields:
        row.vendor_id = _vendor_or_400(db, payload.vendor_id)
    for name in ("purchase_date", "purchase_cost", "warranty_expires_on"):
        if name in fields:
            setattr(row, name, getattr(payload, name))
    if "purchase_currency" in fields:
        row.purchase_currency = _currency(payload.purchase_currency)
    if "quantity" in fields:
        require_quantity(db, row, payload.quantity)
        row.quantity = payload.quantity
        if payload.quantity is None:
            # An asset no longer counted has no threshold to fall to.
            row.low_stock_threshold = None
    if "low_stock_threshold" in fields:
        row.low_stock_threshold = payload.low_stock_threshold
    if row.low_stock_threshold is not None and row.quantity is None:
        raise DomainError(400, "A low-stock threshold needs a quantity")


def _after_change(db: Session, row: RiskAsset, user: User) -> None:
    """Tell owners what the saved asset now warrants: low stock, and its
    licence's end when the licence is within its notice."""
    review(db, [row], actor=user)
    if row.license_entity is not None:
        licenses.review(db, row.license_entity, actor=user, today=today_for_schedule())


def asset_detail(
    db: Session, row: RiskAsset, framework: str, *, reader: Reader
) -> dict[str, Any]:
    """An asset as its own page shows it: with the people it is assigned to,
    its outside links and its files."""
    out = _asset_out(db, row, framework, reader=EVERYTHING)
    out["assignments"] = asset_assignments(db, row.id)
    out["links"] = outside_links.described(
        db, IsmsAssetUrl, "asset_id", row.id, limit=MAX_ASSET_URLS
    )
    out["attachments"] = record_files.described(db, FILES, row.id)
    return shown(ASSET_PLAN, out, reader)


def create_asset(
    *,
    payload: AssetPayload,
    context: ChangeContext,
    framework: str,
    user: User,
    db: Session,
):
    fw = framework_parameter(framework)
    category = _asset_category_or_create(
        db, category_id=payload.category_id, category_name=payload.category_name
    )
    subcategory = _asset_subcategory_or_create(
        db,
        category=category,
        subcategory_id=payload.subcategory_id,
        subcategory_name=payload.subcategory_name,
    )
    row = RiskAsset(
        name=_asset_name_from_payload(payload),
        category_id=category.id,
        subcategory_id=subcategory.id,
        owner_org_node_id=org_node_or_400(db, payload.owner_org_node_id),
        description=clean_text(payload.description, max_len=20000),
        status=ASSET_STATUSES[0],
        created_by_user_id=user.id,
        created_at=_utcnow(),
        updated_at=_utcnow(),
    )
    conflict = (
        db.query(RiskAsset)
        .filter(
            func.lower(RiskAsset.name) == func.lower(row.name),
            RiskAsset.category_id == category.id,
            RiskAsset.subcategory_id == subcategory.id,
        )
        .first()
    )
    if conflict:
        raise DomainError(status_code=400, detail="Asset already exists")
    _apply_details(db, row, payload, set(payload.model_fields_set))
    license_row = _license_from_payload(db, payload, user)
    row.license_id = license_row.id if license_row else None
    row.license = license_row.name if license_row else ""
    db.add(row)
    db.flush()
    _apply_links(db, "asset", row.id, fw, payload, user)
    if payload.links is not None:
        outside_links.replace_links(db, IsmsAssetUrl, "asset_id", row.id, payload.links)
    after = _asset_history(db, row, fw)
    record_change(db, "asset", row.id, "created", None, after, user, context)
    _after_change(db, row, user)
    db.commit()
    db.refresh(row)
    return asset_detail(db, row, fw, reader=Reader(db, user))


def list_assets(
    *,
    q: str,
    framework: str,
    category_id: str,
    subcategory_id: str,
    status: str,
    location_id: str,
    limit: int,
    offset: int,
    user: User,
    db: Session,
):
    fw = framework_parameter(framework)
    limit = max(1, min(int(limit or 500), 1000))
    offset = max(0, int(offset or 0))
    # Each join names its condition: a subcategory also joins to the category,
    # so an inferred condition would pair every asset with all its siblings.
    qry = (
        db.query(RiskAsset)
        .outerjoin(RiskCategory, RiskCategory.id == RiskAsset.category_id)
        .outerjoin(
            RiskAssetSubcategory, RiskAssetSubcategory.id == RiskAsset.subcategory_id
        )
        .outerjoin(IsmsLicense, IsmsLicense.id == RiskAsset.license_id)
    )
    if q.strip():
        needle = f"%{q.strip()}%"
        qry = qry.filter(
            or_(
                RiskAsset.name.ilike(needle),
                RiskAsset.license.ilike(needle),
                IsmsLicense.name.ilike(needle),
                RiskAsset.description.ilike(needle),
                RiskAsset.manufacturer.ilike(needle),
                RiskAsset.model.ilike(needle),
                RiskCategory.name.ilike(needle),
                RiskAssetSubcategory.name.ilike(needle),
            )
        )
    cid = _try_uuid(category_id) if category_id else None
    if category_id and not cid:
        raise DomainError(status_code=400, detail="category_id must be a UUID")
    if cid:
        qry = qry.filter(RiskAsset.category_id == cid)
    sid = _try_uuid(subcategory_id) if subcategory_id else None
    if subcategory_id and not sid:
        raise DomainError(status_code=400, detail="subcategory_id must be a UUID")
    if sid:
        qry = qry.filter(RiskAsset.subcategory_id == sid)
    if status:
        if status not in ASSET_STATUSES:
            raise DomainError(400, "Unknown asset status")
        qry = qry.filter(RiskAsset.status == status)
    lid = _try_uuid(location_id) if location_id else None
    if location_id and not lid:
        raise DomainError(status_code=400, detail="location_id must be a UUID")
    if lid:
        qry = qry.filter(RiskAsset.location_id == lid)
    total = int(qry.count() or 0)
    rows = (
        qry.order_by(func.lower(RiskAsset.name).asc()).offset(offset).limit(limit).all()
    )
    assigned = assigned_units(db, [r.id for r in rows])
    reader = Reader(db, user)
    return _list_response(
        [
            _asset_out(db, r, fw, reader=reader, assigned=assigned.get(r.id, 0))
            for r in rows
        ],
        total,
        limit,
        offset,
        fw,
    )


def get_asset(*, asset_id: str, framework: str, user: User, db: Session):
    return asset_detail(
        db,
        asset_or_404(db, asset_id),
        framework_parameter(framework),
        reader=Reader(db, user),
    )


def update_asset(
    *,
    asset_id: str,
    payload: AssetPayload,
    context: ChangeContext,
    framework: str,
    user: User,
    db: Session,
):
    fw = framework_parameter(framework)
    # Locked: its quantity is checked against the units assigned.
    row = asset_or_404(db, asset_id, lock=True)
    before = _asset_history(db, row, fw)
    fields = set(payload.model_fields_set or set())
    category = row.category
    if {"category_id", "category_name"} & fields:
        category = _asset_category_or_create(
            db, category_id=payload.category_id, category_name=payload.category_name
        )
    subcategory = row.subcategory
    if {"subcategory_id", "subcategory_name", "category_id", "category_name"} & fields:
        subcategory = _asset_subcategory_or_create(
            db,
            category=category,
            subcategory_id=payload.subcategory_id,
            subcategory_name=(
                payload.subcategory_name
                if "subcategory_name" in fields
                else (
                    row.subcategory.name
                    if row.subcategory and row.subcategory.category_id == category.id
                    else None
                )
            ),
        )
    if "asset" in fields:
        row.name = _asset_name_from_payload(payload)
    row.category_id = category.id
    row.subcategory_id = subcategory.id
    conflict = (
        db.query(RiskAsset)
        .filter(
            func.lower(RiskAsset.name) == func.lower(row.name),
            RiskAsset.category_id == row.category_id,
            RiskAsset.subcategory_id == row.subcategory_id,
            RiskAsset.id != row.id,
        )
        .first()
    )
    if conflict:
        raise DomainError(status_code=400, detail="Asset already exists")
    if {"license_id", "license_name"} & fields:
        license_row = _license_from_payload(db, payload, user)
        row.license_id = license_row.id if license_row else None
        row.license = license_row.name if license_row else ""
    if "owner_org_node_id" in fields:
        row.owner_org_node_id = org_node_or_400(db, payload.owner_org_node_id)
    if "description" in fields:
        row.description = clean_text(payload.description, max_len=20000)
    _apply_details(db, row, payload, fields)
    row.updated_at = _utcnow()
    db.add(row)
    db.flush()
    _apply_links(db, "asset", row.id, fw, payload, user)
    if payload.links is not None:
        outside_links.replace_links(db, IsmsAssetUrl, "asset_id", row.id, payload.links)
    # The relationships read the saved licence and owner.
    db.expire(row, ["license_entity", "owner_org_node", "location", "vendor"])
    after = _asset_history(db, row, fw)
    record_change(db, "asset", row.id, "updated", before, after, user, context)
    _after_change(db, row, user)
    db.commit()
    db.refresh(row)
    return asset_detail(db, row, fw, reader=Reader(db, user))


def delete_asset(
    *, asset_id: str, context: ChangeContext, framework: str, user: User, db: Session
):
    fw = framework_parameter(framework)
    row = asset_or_404(db, asset_id)
    in_use = db.query(Risk.id).filter(Risk.asset_id == row.id).first()
    if in_use:
        raise DomainError(
            status_code=400,
            detail="Cannot delete an asset referenced by risks",
        )
    before = _asset_history(db, row, fw)
    record_change(db, "asset", row.id, "deleted", before, None, user, context)
    _delete_entity_links(db, "asset", row.id, fw)
    # Assignments, links and files cascade with the asset; the files' stored
    # objects are queued for deletion.
    record_files.remove_all(db, FILES, row.id)
    inbox.forget(db, inbox.ASSET_STOCK_LOW, row.id)
    db.delete(row)
    db.commit()
    return {"ok": True}


# --- People holding the asset -------------------------------------------------


def _person(db: Session, person_id: uuid.UUID) -> IsmsPerson:
    row = db.get(IsmsPerson, person_id)
    if row is None:
        raise DomainError(404, "Person not found")
    return row


def assign(
    *,
    asset_id: str,
    person_id: uuid.UUID,
    payload: AssetAssignmentPayload,
    context: ChangeContext,
    framework: str,
    user: User,
    db: Session,
):
    """Assign units of an asset to a person, or change the units, date and
    note of their assignment."""
    fw = framework_parameter(framework)
    row = asset_or_404(db, asset_id, lock=True)
    person = _person(db, person_id)
    before = _asset_history(db, row, fw)
    require_units(db, row, payload.quantity, besides=person.id)
    link = db.get(IsmsPersonAsset, (person.id, row.id))
    if link is None:
        link = IsmsPersonAsset(person_id=person.id, asset_id=row.id)
        db.add(link)
    link.quantity = payload.quantity
    link.assigned_on = payload.assigned_on
    link.notes = clean_text(payload.notes, max_len=512, label="notes")
    row.updated_at = _utcnow()
    db.flush()
    after = _asset_history(db, row, fw)
    record_change(db, "asset", row.id, "updated", before, after, user, context)
    review(db, [row], actor=user)
    db.commit()
    return asset_detail(db, row, fw, reader=Reader(db, user))


def unassign(
    *,
    asset_id: str,
    person_id: uuid.UUID,
    context: ChangeContext,
    framework: str,
    user: User,
    db: Session,
):
    """Take an asset back from a person: their units return to stock."""
    fw = framework_parameter(framework)
    row = asset_or_404(db, asset_id, lock=True)
    link = db.get(IsmsPersonAsset, (person_id, row.id))
    if link is None:
        raise DomainError(404, "This person holds none of this asset")
    before = _asset_history(db, row, fw)
    db.delete(link)
    row.updated_at = _utcnow()
    db.flush()
    after = _asset_history(db, row, fw)
    record_change(db, "asset", row.id, "updated", before, after, user, context)
    review(db, [row], actor=user)
    db.commit()
    return asset_detail(db, row, fw, reader=Reader(db, user))


# --- Files --------------------------------------------------------------------


def add_attachments(
    *,
    asset_id: str,
    files: list[Upload],
    framework: str,
    user: User,
    db: Session,
    context: ChangeContext,
):
    """Keep files with an asset, all or none, under the shared rules.

    The files are checked and stored before the asset's row is locked, so no
    edit of the asset waits on storage; the lock keeps its count of files
    within the limit when files arrive together.
    """
    target = asset_or_404(db, asset_id).id
    fw = framework_parameter(framework)
    # No transaction waits on the storage writes below.
    db.rollback()
    now = _utcnow()
    stored = record_files.store(db, FILES, target, files)
    # The asset may have gone while the files were stored.
    row = asset_or_404(db, target, lock=True)
    names = record_files.keep(db, FILES, row.id, stored, user=user, now=now)
    row.updated_at = now
    record_change(
        db,
        "asset",
        row.id,
        "attachments_added",
        {"name": row.name},
        {"name": row.name, "attachments": names},
        user,
        context,
    )
    db.commit()
    return asset_detail(db, row, fw, reader=Reader(db, user))


def download_attachment(*, asset_id: str, attachment_id: str, user: User, db: Session):
    """One of the asset's files, for ISMS readers, as a download."""
    asset = asset_or_404(db, asset_id)
    return record_files.download(record_files.one(db, FILES, asset.id, attachment_id))


def remove_attachment(
    *,
    asset_id: str,
    attachment_id: str,
    framework: str,
    user: User,
    db: Session,
    context: ChangeContext,
):
    """Remove a file from an asset; its stored object goes with it."""
    asset = asset_or_404(db, asset_id, lock=True)
    row = record_files.one(db, FILES, asset.id, attachment_id)
    record_files.remove(db, row)
    asset.updated_at = _utcnow()
    record_change(
        db,
        "asset",
        asset.id,
        "attachment_removed",
        {"name": asset.name, "attachment": row.filename},
        {"name": asset.name},
        user,
        context,
    )
    db.commit()
    return asset_detail(
        db, asset, framework_parameter(framework), reader=Reader(db, user)
    )
