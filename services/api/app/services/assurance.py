"""Assurance application operations."""

from __future__ import annotations

import uuid
from datetime import date

from mosp.security.permissions import permission_refused
from mosp.security.urls import checked_link
from mosp.services.errors import DomainError
from mosp.services.features import state as feature_state
from mosp.services.text import clean_email, clean_text
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session, selectinload

from app.db.models import (
    AuditAttendee,
    IsmsOrgNode,
    IsmsPerson,
    IsmsPersonAssurance,
    IsmsVendor,
    RiskAsset,
    User,
)
from app.services.audit_schedules import end_attendee_mail
from app.services.isms.access import can_read_isms
from app.services.isms.asset_stock import (
    release_person_assets,
    replace_person_assets,
)
from app.services.isms.organisation import require_quiz_authority_for_audience_roles
from app.services.people import ensure_person_for_user as ensure_person_for_user
from app.services.people import person_for_user as person_for_user
from app.services.people import require_link_authority


class PersonInput(BaseModel):
    name: str = Field(min_length=1, max_length=256)
    email: str = Field(default="", max_length=256)
    position: str = Field(default="", max_length=256)
    notes: str = Field(default="", max_length=12000)
    user_id: uuid.UUID | None = None
    org_node_id: uuid.UUID | None = None
    asset_ids: list[uuid.UUID] = Field(default_factory=list)


class VendorInput(BaseModel):
    name: str = Field(min_length=1, max_length=256)
    description: str = Field(default="", max_length=12000)
    website: str = Field(default="", max_length=2048)
    contact: str = Field(default="", max_length=256)
    asset_ids: list[uuid.UUID] = Field(default_factory=list)


class AssuranceInput(BaseModel):
    category: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=256)
    status: str = Field(default="pending")
    source_system: str = Field(default="", max_length=128)
    evidence_url: str = Field(default="", max_length=2048)
    completed_at: date | None = None
    expires_at: date | None = None
    notes: str = Field(default="", max_length=12000)


def _row(db, cls, identifier):
    row = db.get(cls, identifier)
    if row is None:
        raise DomainError(404, "Record not found")
    return row


def _asset_ids(db: Session, raw: list[uuid.UUID]) -> list[uuid.UUID]:
    ids = list(dict.fromkeys(raw))
    if len(ids) > 200:
        raise DomainError(400, "Too many linked assets")
    if ids and db.query(RiskAsset.id).filter(RiskAsset.id.in_(ids)).count() != len(ids):
        raise DomainError(400, "Unknown asset")
    return ids


def _person_out(row: IsmsPerson) -> dict:
    return {
        "id": str(row.id),
        "name": row.name,
        "email": row.email,
        "position": row.position,
        "notes": row.notes,
        "user_id": str(row.user_id) if row.user_id else None,
        "username": row.user.username if row.user else None,
        "org_node_id": str(row.org_node_id) if row.org_node_id else None,
        "org_node": row.org_node.name if row.org_node else None,
        "asset_ids": [str(link.asset_id) for link in row.assets],
        "assurances": [
            _assurance_out(a)
            for a in sorted(row.assurances, key=lambda x: (x.category, x.name))
        ],
    }


def _vendor_out(row: IsmsVendor) -> dict:
    return {
        "id": str(row.id),
        "name": row.name,
        "description": row.description,
        "website": row.website,
        "contact": row.contact,
        "asset_ids": [str(asset.id) for asset in row.assets],
    }


def _assurance_out(row: IsmsPersonAssurance) -> dict:
    return {
        key: str(getattr(row, key)) if getattr(row, key) is not None else None
        for key in ("id", "person_id", "completed_at", "expires_at")
    } | {
        key: getattr(row, key)
        for key in (
            "category",
            "name",
            "status",
            "source_system",
            "evidence_url",
            "notes",
        )
    }


def assurance_meta(*, user, db: Session):
    return {
        "users": [
            {"id": str(u.id), "name": u.username}
            for u in db.query(User)
            .filter(User.is_active.is_(True))
            .order_by(User.username)
        ],
        "org_nodes": [
            {"id": str(o.id), "name": o.name}
            for o in db.query(IsmsOrgNode).order_by(IsmsOrgNode.name)
        ],
        "assets": [
            {"id": str(a.id), "name": a.name}
            for a in db.query(RiskAsset).order_by(RiskAsset.name)
        ],
    }


def list_people(*, user, db: Session):
    rows = (
        db.query(IsmsPerson)
        .options(
            selectinload(IsmsPerson.user),
            selectinload(IsmsPerson.org_node),
            selectinload(IsmsPerson.assets),
            selectinload(IsmsPerson.assurances),
        )
        .order_by(func.lower(IsmsPerson.name))
        .all()
    )
    return {"items": [_person_out(row) for row in rows]}


def _save_person(db: Session, row: IsmsPerson, payload: PersonInput, user: User):
    name = payload.name.strip()
    if not name:
        raise DomainError(400, "Name is required")
    if row.id is not None and payload.user_id != row.user_id:
        # The linked account receives what the record carries.
        require_link_authority(db, user, row.id, "Changing the Keen account of")
    # People placed in a role sit the quizzes assigned to it, through the
    # account linked to them.
    if payload.org_node_id != row.org_node_id:
        require_quiz_authority_for_audience_roles(
            db,
            user,
            [row.org_node_id, payload.org_node_id],
            "move someone into or out of",
        )
    elif row.id is not None and payload.user_id != row.user_id:
        require_quiz_authority_for_audience_roles(
            db, user, [row.org_node_id], "change the Keen account of someone in"
        )
    if payload.user_id:
        _row(db, User, payload.user_id)
        other = (
            db.query(IsmsPerson)
            .filter(IsmsPerson.user_id == payload.user_id, IsmsPerson.id != row.id)
            .first()
        )
        if other:
            raise DomainError(409, "This Keen user is already linked to another person")
    if payload.org_node_id:
        _row(db, IsmsOrgNode, payload.org_node_id)
    ids = _asset_ids(db, payload.asset_ids)
    row.name, row.email, row.position, row.notes = (
        name,
        clean_email(payload.email) or "",
        payload.position.strip(),
        payload.notes.strip(),
    )
    row.user_id, row.org_node_id = payload.user_id, payload.org_node_id
    db.add(row)
    db.flush()
    # Assets newly listed take one unit each from their stock.
    replace_person_assets(db, row, ids, actor=user)
    db.commit()
    return (
        db.query(IsmsPerson)
        .options(
            selectinload(IsmsPerson.user),
            selectinload(IsmsPerson.org_node),
            selectinload(IsmsPerson.assets),
            selectinload(IsmsPerson.assurances),
        )
        .filter(IsmsPerson.id == row.id)
        .one()
    )


def create_person(*, payload: PersonInput, user, db: Session):
    return _person_out(_save_person(db, IsmsPerson(), payload, user))


def update_person(*, person_id: uuid.UUID, payload: PersonInput, user, db: Session):
    return _person_out(_save_person(db, _row(db, IsmsPerson, person_id), payload, user))


def delete_person(*, person_id: uuid.UUID, user, db: Session):
    row = _row(db, IsmsPerson, person_id)
    # Deleting a person takes them out of their quizzes, rounds, attempts and
    # audit attendance.
    require_link_authority(db, user, row.id, "Deleting")
    require_quiz_authority_for_audience_roles(
        db, user, [row.org_node_id], "delete someone in"
    )
    end_attendee_mail(db, AuditAttendee.person_id == row.id)
    # The units they held return to their assets' stock.
    release_person_assets(db, row, actor=user)
    db.commit()


def list_vendors(*, user, db: Session):
    rows = (
        db.query(IsmsVendor)
        .options(selectinload(IsmsVendor.assets))
        .order_by(func.lower(IsmsVendor.name))
        .all()
    )
    return {"items": [_vendor_out(row) for row in rows]}


def vendor_by_name(db: Session, name: str) -> IsmsVendor | None:
    """The vendor with this name, compared without regard to case."""
    return (
        db.query(IsmsVendor)
        .filter(func.lower(IsmsVendor.name) == func.lower(name.strip()))
        .first()
    )


def person_by_name(db: Session, name: str) -> IsmsPerson | None:
    """The earliest person with this name, compared without regard to case."""
    return (
        db.query(IsmsPerson)
        .filter(func.lower(IsmsPerson.name) == func.lower(name.strip()))
        .order_by(IsmsPerson.created_at, IsmsPerson.id)
        .first()
    )


def vendor_named(db: Session, name: str) -> IsmsVendor:
    """The vendor with this name, added with the name alone when there is none.

    The caller commits; a vendor's other details are completed on its page.
    """
    name = clean_text(name, max_len=256, required=True, label="Vendor name")
    row = vendor_by_name(db, name)
    if row is None:
        row = IsmsVendor(name=name)
        db.add(row)
        db.flush()
    return row


def person_named(db: Session, name: str) -> IsmsPerson:
    """The person with this name, added with the name alone when there is none.

    A person added here has no Keen account and no role, so they carry no
    authority. The caller commits.
    """
    name = clean_text(name, max_len=256, required=True, label="Person name")
    row = person_by_name(db, name)
    if row is None:
        row = IsmsPerson(name=name)
        db.add(row)
        db.flush()
    return row


def _save_vendor(db: Session, row: IsmsVendor, payload: VendorInput):
    name = payload.name.strip()
    if not name:
        raise DomainError(400, "Name is required")
    other = vendor_by_name(db, name)
    if other and other.id != row.id:
        raise DomainError(409, "Vendor already exists")
    # Checked as every other stored link is: credentials, backslashes and
    # control characters would make a link read as another site's.
    website = (
        checked_link(payload.website, refusal="Website must use http or https") or ""
    )
    ids = _asset_ids(db, payload.asset_ids)
    row.name, row.description, row.website, row.contact = (
        name,
        payload.description.strip(),
        website,
        payload.contact.strip(),
    )
    db.add(row)
    db.flush()
    # Only change the links explicitly selected for this vendor. Other vendors
    # retain their assets, while changing ownership of an asset is intentional.
    for asset in db.query(RiskAsset).filter(
        RiskAsset.vendor_id == row.id, RiskAsset.id.notin_(ids)
    ):
        asset.vendor_id = None
    for asset in db.query(RiskAsset).filter(RiskAsset.id.in_(ids)).all():
        asset.vendor_id = row.id
    db.commit()
    return (
        db.query(IsmsVendor)
        .options(selectinload(IsmsVendor.assets))
        .filter(IsmsVendor.id == row.id)
        .one()
    )


def create_vendor(*, payload: VendorInput, user, db: Session):
    return _vendor_out(_save_vendor(db, IsmsVendor(), payload))


def update_vendor(*, vendor_id: uuid.UUID, payload: VendorInput, user, db: Session):
    return _vendor_out(_save_vendor(db, _row(db, IsmsVendor, vendor_id), payload))


def delete_vendor(*, vendor_id: uuid.UUID, user, db: Session):
    db.delete(_row(db, IsmsVendor, vendor_id))
    db.commit()


def add_assurance(*, person_id: uuid.UUID, payload: AssuranceInput, user, db: Session):
    _row(db, IsmsPerson, person_id)
    row = IsmsPersonAssurance(person_id=person_id)
    return _save_assurance(db, row, payload)


def _save_assurance(db: Session, row: IsmsPersonAssurance, payload: AssuranceInput):
    if payload.status not in {"pending", "met", "failed", "expired", "not_applicable"}:
        raise DomainError(400, "Invalid assurance status")
    if not payload.name.strip() or not payload.category.strip():
        raise DomainError(400, "Category and name are required")
    url = payload.evidence_url.strip()
    checked_link(
        url,
        refusal="Evidence link must be an http(s) URL or an artifact path",
        allow_relative=url.startswith("/api/v1/artifacts/"),
    )
    if (
        payload.completed_at
        and payload.expires_at
        and payload.expires_at < payload.completed_at
    ):
        raise DomainError(400, "Expiry precedes completion")
    for field in ("category", "name", "source_system", "notes"):
        setattr(row, field, getattr(payload, field).strip())
    row.status, row.evidence_url = payload.status, url
    row.completed_at, row.expires_at = payload.completed_at, payload.expires_at
    db.add(row)
    db.commit()
    db.refresh(row)
    return _assurance_out(row)


def update_assurance(
    *,
    person_id: uuid.UUID,
    assurance_id: uuid.UUID,
    payload: AssuranceInput,
    user,
    db: Session,
):
    row = _row(db, IsmsPersonAssurance, assurance_id)
    if row.person_id != person_id:
        raise DomainError(404, "Assurance record not found")
    return _save_assurance(db, row, payload)


def delete_assurance(
    *, person_id: uuid.UUID, assurance_id: uuid.UUID, user, db: Session
):
    row = _row(db, IsmsPersonAssurance, assurance_id)
    if row.person_id != person_id:
        raise DomainError(404, "Assurance record not found")
    db.delete(row)
    db.commit()


def record_detail(*, db, user, record_id, kind):
    if not can_read_isms(db, user):
        raise permission_refused("isms.read")
    feature_state(db).require("people" if kind == "person" else "vendors")
    row = _row(db, IsmsPerson if kind == "person" else IsmsVendor, record_id)
    result = _person_out(row) if kind == "person" else _vendor_out(row)
    if kind == "person":
        # The units of each asset the person holds.
        result["assets"] = [
            {
                "id": str(link.asset.id),
                "name": link.asset.name,
                "quantity": link.quantity,
            }
            for link in row.assets
        ]
    else:
        result["assets"] = [
            {"id": str(asset.id), "name": asset.name} for asset in row.assets
        ]
    if kind == "vendor":
        from app.services.cloud_posture import has_posture

        result["has_cloud_posture"] = has_posture(db, row.id)
    return result
