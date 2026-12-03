"""ISMS mutations domain operations."""

from __future__ import annotations

import uuid

from mosp.core.datetime_utils import utc_now_naive as _utcnow
from mosp.core.identifiers import try_uuid as _try_uuid
from mosp.services.errors import DomainError
from mosp.services.text import clean_text
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.db.models import (
    IsmsAccessControlMatrixEntry,
    IsmsAccessControlMatrixRole,
    IsmsDocument,
    IsmsEntityClauseLink,
    IsmsEntityControlLink,
    IsmsLicense,
    IsmsMeeting,
    IsmsMeetingAttendee,
    IsmsMeetingLink,
    IsmsMeetingPerson,
    IsmsObjective,
    IsmsObjectiveResourceUser,
    IsmsOrgNode,
    IsmsOrgNodeUser,
    IsmsPerson,
    RiskAsset,
    RiskAssetSubcategory,
    RiskCategory,
    User,
)

from .common import _clause_by_ref_or_id, _control_by_ref_or_id
from .constants import MEETING_LINK_TYPES
from .link_diary import remove_entity_link_diary, sync_entity_link_diary
from .schemas import AssetPayload, IsmsLinksPayload, LicensePayload, MeetingLinkPayload


def _asset_name_from_payload(payload: AssetPayload) -> str:
    return clean_text(
        payload.asset,
        max_len=256,
        required=True,
        label="asset",
    )


def asset_category_by_id(db: Session, category_id: uuid.UUID) -> RiskCategory:
    row = db.query(RiskCategory).filter(RiskCategory.id == category_id).one_or_none()
    if not row:
        raise DomainError(status_code=400, detail="Unknown asset category")
    return row


def _asset_category_or_create(
    db: Session, *, category_id: uuid.UUID | None, category_name: str | None
) -> RiskCategory:
    if category_id:
        return asset_category_by_id(db, category_id)
    name = clean_text(category_name, max_len=128, required=True, label="category")
    row = (
        db.query(RiskCategory)
        .filter(func.lower(RiskCategory.name) == func.lower(name))
        .first()
    )
    if row:
        return row
    row = RiskCategory(name=name, created_at=_utcnow(), updated_at=_utcnow())
    db.add(row)
    db.flush()
    return row


def _asset_subcategory_by_id(
    db: Session, subcategory_id: uuid.UUID, *, category: RiskCategory
) -> RiskAssetSubcategory:
    row = (
        db.query(RiskAssetSubcategory)
        .filter(
            RiskAssetSubcategory.id == subcategory_id,
            RiskAssetSubcategory.category_id == category.id,
        )
        .one_or_none()
    )
    if not row:
        raise DomainError(status_code=400, detail="Unknown asset subcategory")
    return row


def _asset_subcategory_or_create(
    db: Session,
    *,
    category: RiskCategory,
    subcategory_id: uuid.UUID | None,
    subcategory_name: str | None,
) -> RiskAssetSubcategory:
    if subcategory_id:
        return _asset_subcategory_by_id(db, subcategory_id, category=category)
    name = clean_text(subcategory_name, max_len=128, required=True, label="subcategory")
    row = (
        db.query(RiskAssetSubcategory)
        .filter(
            RiskAssetSubcategory.category_id == category.id,
            func.lower(RiskAssetSubcategory.name) == func.lower(name),
        )
        .first()
    )
    if row:
        return row
    row = RiskAssetSubcategory(
        category_id=category.id,
        name=name,
        created_at=_utcnow(),
        updated_at=_utcnow(),
    )
    db.add(row)
    db.flush()
    return row


def license_or_404(db: Session, license_id: str | uuid.UUID) -> IsmsLicense:
    lid = (
        license_id if isinstance(license_id, uuid.UUID) else _try_uuid(str(license_id))
    )
    if not lid:
        raise DomainError(status_code=400, detail="license_id must be a UUID")
    row = db.query(IsmsLicense).filter(IsmsLicense.id == lid).one_or_none()
    if not row:
        raise DomainError(status_code=404, detail="License not found")
    return row


def license_by_name(db: Session, name: str) -> IsmsLicense | None:
    cleaned = clean_text(name, max_len=256)
    if not cleaned:
        return None
    return (
        db.query(IsmsLicense)
        .filter(func.lower(IsmsLicense.name) == func.lower(cleaned))
        .first()
    )


def license_or_create_by_name(
    db: Session, name: str | None, user: User | None = None
) -> IsmsLicense | None:
    cleaned = clean_text(name, max_len=256)
    if not cleaned:
        return None
    row = license_by_name(db, cleaned)
    if row:
        return row
    row = IsmsLicense(
        name=cleaned,
        description="",
        created_by_user_id=getattr(user, "id", None),
        created_at=_utcnow(),
        updated_at=_utcnow(),
    )
    db.add(row)
    db.flush()
    return row


def _license_from_payload(
    db: Session, payload: AssetPayload, user: User | None = None
) -> IsmsLicense | None:
    if payload.license_id:
        return license_or_404(db, payload.license_id)
    # ``license_name`` is useful for imports/API callers; the UI sends license_id.
    if payload.license_name:
        return license_or_create_by_name(db, payload.license_name, user)
    return None


def _apply_license_payload(row: IsmsLicense, payload: LicensePayload) -> None:
    """Set the fields the payload names; an update leaves the others as they
    are, as PATCH does elsewhere."""
    fields = payload.model_fields_set
    if row.name is None or "name" in fields:
        row.name = clean_text(payload.name, max_len=256, required=True, label="license")
    if row.description is None or "description" in fields:
        row.description = clean_text(payload.description, max_len=12000)
    row.updated_at = _utcnow()


def org_node_or_400(db: Session, node_id: uuid.UUID | None) -> uuid.UUID | None:
    """Return the id of a stored organisation chart node, refusing any other."""
    if node_id is not None and db.get(IsmsOrgNode, node_id) is None:
        raise DomainError(status_code=400, detail="Unknown organisation chart node")
    return node_id


def asset_or_404(db: Session, asset_id: str | uuid.UUID) -> RiskAsset:
    aid = asset_id if isinstance(asset_id, uuid.UUID) else _try_uuid(str(asset_id))
    if not aid:
        raise DomainError(status_code=400, detail="asset_id must be a UUID")
    row = db.query(RiskAsset).filter(RiskAsset.id == aid).one_or_none()
    if not row:
        raise DomainError(status_code=404, detail="Asset not found")
    return row


def _replace_control_links(
    db: Session,
    entity_type: str,
    entity_id: uuid.UUID,
    framework: str,
    values: list[str] | None,
    user: User,
) -> None:
    if values is None:
        return
    db.query(IsmsEntityControlLink).filter(
        IsmsEntityControlLink.entity_type == entity_type,
        IsmsEntityControlLink.entity_id == entity_id,
        IsmsEntityControlLink.framework_slug == framework,
    ).delete(synchronize_session=False)
    seen = set()
    now = _utcnow()
    for raw in values or []:
        control = _control_by_ref_or_id(db, str(raw), framework)
        if control.id in seen:
            continue
        seen.add(control.id)
        db.add(
            IsmsEntityControlLink(
                entity_type=entity_type,
                entity_id=entity_id,
                framework_slug=framework,
                control_item_id=control.id,
                created_by_user_id=user.id,
                created_at=now,
            )
        )
    db.flush()


def _replace_clause_links(
    db: Session,
    entity_type: str,
    entity_id: uuid.UUID,
    framework: str,
    values: list[str] | None,
    user: User,
) -> None:
    if values is None:
        return
    db.query(IsmsEntityClauseLink).filter(
        IsmsEntityClauseLink.entity_type == entity_type,
        IsmsEntityClauseLink.entity_id == entity_id,
        IsmsEntityClauseLink.framework_slug == framework,
    ).delete(synchronize_session=False)
    seen = set()
    now = _utcnow()
    for raw in values or []:
        clause = _clause_by_ref_or_id(db, str(raw), framework)
        if clause.id in seen:
            continue
        seen.add(clause.id)
        db.add(
            IsmsEntityClauseLink(
                entity_type=entity_type,
                entity_id=entity_id,
                framework_slug=framework,
                clause_id=clause.id,
                created_by_user_id=user.id,
                created_at=now,
            )
        )
    db.flush()


def _apply_links(
    db: Session,
    entity_type: str,
    entity_id: uuid.UUID,
    framework: str,
    payload: IsmsLinksPayload,
    user: User,
) -> None:
    _replace_control_links(
        db, entity_type, entity_id, framework, payload.controls, user
    )
    _replace_clause_links(db, entity_type, entity_id, framework, payload.clauses, user)
    if payload.controls is not None or payload.clauses is not None:
        # The automatic diary entry mirrors the live link state, so revising an
        # entity removes withdrawn controls from its recorded evidence.
        sync_entity_link_diary(db, entity_type, entity_id, user)


def _apply_effectiveness_links(
    db: Session,
    entity_id: uuid.UUID,
    framework: str,
    payload: IsmsLinksPayload,
    user: User,
) -> None:
    # Effectiveness measures are control-scoped ISMS records. They link to no
    # clauses: the applicable clauses follow from the linked controls.
    _replace_control_links(
        db, "effectiveness_measure", entity_id, framework, payload.controls, user
    )
    if payload.controls is not None:
        sync_entity_link_diary(db, "effectiveness_measure", entity_id, user)


def _delete_entity_links(
    db: Session, entity_type: str, entity_id: uuid.UUID, framework: str
) -> None:
    # Deleting the entity removes its links in every framework, not just the
    # framework view the delete was made from.
    db.query(IsmsEntityControlLink).filter(
        IsmsEntityControlLink.entity_type == entity_type,
        IsmsEntityControlLink.entity_id == entity_id,
    ).delete(synchronize_session=False)
    db.query(IsmsEntityClauseLink).filter(
        IsmsEntityClauseLink.entity_type == entity_type,
        IsmsEntityClauseLink.entity_id == entity_id,
    ).delete(synchronize_session=False)
    remove_entity_link_diary(db, entity_type, entity_id)


def _replace_objective_resources(
    db: Session, objective: IsmsObjective, user_ids: list[uuid.UUID] | None
) -> None:
    if user_ids is None:
        return
    # Synchronising removes the deleted links from the session, so a link
    # saved again under the same key replaces them cleanly.
    db.query(IsmsObjectiveResourceUser).filter(
        IsmsObjectiveResourceUser.objective_id == objective.id
    ).delete(synchronize_session="fetch")
    seen = set()
    now = _utcnow()
    for uid in user_ids or []:
        if uid in seen:
            continue
        if (
            not db.query(User.id)
            .filter(User.id == uid, User.is_active.is_(True))
            .first()
        ):
            raise DomainError(status_code=400, detail=f"Unknown user: {uid}")
        seen.add(uid)
        db.add(
            IsmsObjectiveResourceUser(
                objective_id=objective.id, user_id=uid, created_at=now
            )
        )
    db.flush()
    db.expire(objective, ["resource_users"])


def _replace_access_control_roles(
    db: Session,
    row: IsmsAccessControlMatrixEntry,
    role_org_node_ids: list[uuid.UUID],
) -> None:
    db.query(IsmsAccessControlMatrixRole).filter(
        IsmsAccessControlMatrixRole.entry_id == row.id
    ).delete(synchronize_session="fetch")
    seen = set()
    now = _utcnow()
    # Callers have already checked that every role exists.
    for org_node_id in role_org_node_ids:
        if org_node_id in seen:
            continue
        seen.add(org_node_id)
        db.add(
            IsmsAccessControlMatrixRole(
                entry_id=row.id,
                org_node_id=org_node_id,
                created_at=now,
            )
        )
    db.flush()
    db.expire(row, ["role_links"])


def _replace_org_node_users(
    db: Session,
    node: IsmsOrgNode,
    user_ids: list[uuid.UUID],
    relationship_type: str | None,
) -> None:
    rel = clean_text(
        relationship_type or "member",
        max_len=32,
        required=True,
        label="relationship_type",
    )
    db.query(IsmsOrgNodeUser).filter(IsmsOrgNodeUser.org_node_id == node.id).delete(
        synchronize_session="fetch"
    )
    seen = set()
    now = _utcnow()
    for uid in user_ids:
        if uid in seen:
            continue
        if (
            not db.query(User.id)
            .filter(User.id == uid, User.is_active.is_(True))
            .first()
        ):
            raise DomainError(status_code=400, detail=f"Unknown user: {uid}")
        seen.add(uid)
        db.add(
            IsmsOrgNodeUser(
                org_node_id=node.id, user_id=uid, relationship_type=rel, created_at=now
            )
        )
    db.flush()
    db.expire(node, ["users"])


def _replace_meeting_people(
    db: Session,
    meeting: IsmsMeeting,
    attendee_ids: list[uuid.UUID] | None,
    apology_ids: list[uuid.UUID] | None,
) -> None:
    """Replace the meeting's attendee and apology accounts; a list that is
    None is kept as it is, so a change naming one list leaves the other, and
    the meeting access it gives, alone."""
    replaced = {
        kind: ids
        for kind, ids in (("attendee", attendee_ids), ("apology", apology_ids))
        if ids is not None
    }
    db.query(IsmsMeetingAttendee).filter(
        IsmsMeetingAttendee.meeting_id == meeting.id,
        IsmsMeetingAttendee.attendance_type.in_(list(replaced)),
    ).delete(synchronize_session="fetch")
    now = _utcnow()
    seen = set()
    for kind, ids in replaced.items():
        for uid in ids:
            key = (uid, kind)
            if key in seen:
                continue
            if (
                not db.query(User.id)
                .filter(User.id == uid, User.is_active.is_(True))
                .first()
            ):
                raise DomainError(status_code=400, detail=f"Unknown user: {uid}")
            seen.add(key)
            db.add(
                IsmsMeetingAttendee(
                    meeting_id=meeting.id,
                    user_id=uid,
                    attendance_type=kind,
                    created_at=now,
                )
            )
    db.flush()
    db.expire(meeting, ["attendees"])


def _replace_meeting_person_links(
    db: Session,
    meeting: IsmsMeeting,
    attendees: list[uuid.UUID] | None,
    apologies: list[uuid.UUID] | None,
) -> None:
    """Replace the meeting's attendee and apology People; a list that is None
    is kept as it is."""
    replaced = {
        kind: selected
        for kind, selected in (("attendee", attendees), ("apology", apologies))
        if selected is not None
    }
    ids = {pid for selected in replaced.values() for pid in selected}
    people = (
        {p.id: p for p in db.query(IsmsPerson).filter(IsmsPerson.id.in_(ids)).all()}
        if ids
        else {}
    )
    if len(people) != len(ids):
        raise DomainError(400, "Unknown Person selected for meeting")
    db.query(IsmsMeetingPerson).filter(
        IsmsMeetingPerson.meeting_id == meeting.id,
        IsmsMeetingPerson.attendance_type.in_(list(replaced)),
    ).delete(synchronize_session=False)
    for kind, selected in replaced.items():
        for pid in dict.fromkeys(selected):
            person = people[pid]
            db.add(
                IsmsMeetingPerson(
                    meeting_id=meeting.id,
                    person_id=pid,
                    attendance_type=kind,
                    name=person.name,
                    email=person.email or "",
                    created_at=_utcnow(),
                )
            )
    db.flush()


def _replace_meeting_links(
    db: Session, meeting: IsmsMeeting, links: list[MeetingLinkPayload]
) -> None:
    db.query(IsmsMeetingLink).filter(IsmsMeetingLink.meeting_id == meeting.id).delete(
        synchronize_session=False
    )
    now = _utcnow()
    seen: set[tuple[str, object]] = set()
    for payload in links:
        link_type = clean_text(
            payload.link_type or "external_url",
            max_len=32,
            required=True,
            label="link_type",
        )
        if link_type not in MEETING_LINK_TYPES:
            raise DomainError(status_code=400, detail="Invalid meeting link_type")
        document_id = payload.document_id
        url = clean_text(payload.url, max_len=2048, required=False, label="url") or None
        title = clean_text(payload.title, max_len=256, required=False, label="title")
        if link_type == "isms_document":
            if (
                not document_id
                or not db.query(IsmsDocument.id)
                .filter(IsmsDocument.id == document_id)
                .first()
            ):
                raise DomainError(status_code=400, detail="Unknown ISMS document")
            url = None
        elif not url:
            raise DomainError(
                status_code=400, detail="url is required for external links"
            )
        # A document or address is linked once, however often it is named.
        key = (link_type, document_id if link_type == "isms_document" else url)
        if key in seen:
            continue
        seen.add(key)
        db.add(
            IsmsMeetingLink(
                meeting_id=meeting.id,
                link_type=link_type,
                document_id=document_id if link_type == "isms_document" else None,
                title=title,
                url=url,
                created_at=now,
            )
        )
    db.flush()
    db.expire(meeting, ["links"])
