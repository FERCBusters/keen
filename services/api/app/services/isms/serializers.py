"""ISMS serializers domain operations."""

from __future__ import annotations

import uuid
from typing import Any, overload

from mosp.services.errors import DomainError
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.references import ref_sort_key as _ref_sort_key
from app.db.models import (
    ControlItem,
    FrameworkClause,
    IsmsAccessControlMatrixEntry,
    IsmsDocument,
    IsmsEffectivenessMeasure,
    IsmsEffectivenessMeasureSecret,
    IsmsEffectivenessMetricEntry,
    IsmsEntityClauseLink,
    IsmsEntityControlLink,
    IsmsLicense,
    IsmsMeeting,
    IsmsMeetingPerson,
    IsmsObjective,
    IsmsOrgNode,
    Quiz,
    RiskAsset,
    RiskAssetSubcategory,
    RiskCategory,
    User,
)
from app.services.control_refs import control_summary

from .constants import EFFECTIVENESS_METRIC_OTHER_SOURCE_TYPE
from .metric_values import threshold_status


def _user_summary(u: User | None) -> dict[str, Any] | None:
    if not u:
        return None
    return {"id": str(u.id), "username": u.username, "email": getattr(u, "email", None)}


def _clause_out(c: FrameworkClause | None) -> dict[str, Any]:
    if not c:
        return {}
    return {
        "id": str(c.id),
        "framework": c.framework_slug,
        "ref": c.ref,
        "title": c.title,
        "parent_id": str(c.parent_clause_id) if c.parent_clause_id else None,
    }


def _org_node_out(row: IsmsOrgNode, *, include_people: bool = True) -> dict[str, Any]:
    people = []
    if include_people:
        people = [
            {
                "relationship_type": link.relationship_type,
                "user": _user_summary(link.user),
            }
            for link in list(row.users or [])
        ]
    return {
        "id": str(row.id),
        "parent_id": str(row.parent_id) if row.parent_id else None,
        "parent": (
            {"id": str(row.parent.id), "name": row.parent.name}
            if getattr(row, "parent", None)
            else None
        ),
        "name": row.name,
        "node_type": row.node_type,
        "description": row.description or "",
        "sort_order": int(row.sort_order or 0),
        "people": people,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def _linked_controls(
    db: Session, entity_type: str, entity_id: uuid.UUID, framework: str
) -> list[dict[str, Any]]:
    rows = (
        db.query(ControlItem)
        .join(
            IsmsEntityControlLink,
            IsmsEntityControlLink.control_item_id == ControlItem.id,
        )
        .filter(
            IsmsEntityControlLink.entity_type == entity_type,
            IsmsEntityControlLink.entity_id == entity_id,
            IsmsEntityControlLink.framework_slug == framework,
            ControlItem.framework_slug == framework,
        )
        .all()
    )
    rows.sort(key=lambda c: (c.type, _ref_sort_key(c.ref)))
    return [control_summary(c) for c in rows]


def _linked_clauses(
    db: Session, entity_type: str, entity_id: uuid.UUID, framework: str
) -> list[dict[str, Any]]:
    rows = (
        db.query(FrameworkClause)
        .join(
            IsmsEntityClauseLink, IsmsEntityClauseLink.clause_id == FrameworkClause.id
        )
        .filter(
            IsmsEntityClauseLink.entity_type == entity_type,
            IsmsEntityClauseLink.entity_id == entity_id,
            IsmsEntityClauseLink.framework_slug == framework,
            FrameworkClause.framework_slug == framework,
        )
        .all()
    )
    rows.sort(key=lambda c: (int(c.sort_order or 0), _ref_sort_key(c.ref)))
    return [_clause_out(c) for c in rows]


def _attach_links(
    db: Session,
    out: dict[str, Any],
    entity_type: str,
    entity_id: uuid.UUID,
    framework: str,
    include_links: bool,
) -> dict[str, Any]:
    if include_links:
        out["controls"] = _linked_controls(db, entity_type, entity_id, framework)
        out["clauses"] = _linked_clauses(db, entity_type, entity_id, framework)
        out["control_count"] = len(out["controls"])
        out["clause_count"] = len(out["clauses"])
    return out


def _objective_out(
    db: Session, row: IsmsObjective, framework: str, *, include_links: bool = True
) -> dict[str, Any]:
    resource_users = [
        _user_summary(link.user) for link in list(row.resource_users or []) if link.user
    ]
    out = {
        "id": str(row.id),
        "requirement": row.requirement or "",
        "goal": row.goal or "",
        "metric": row.metric or "",
        "completion_method": row.completion_method or "",
        "resource_requirements_text": row.resource_requirements_text or "",
        "resource_users": resource_users,
        "resource_user_ids": [u["id"] for u in resource_users if u],
        "owner": _user_summary(row.owner),
        "owner_user_id": str(row.owner_user_id) if row.owner_user_id else None,
        "start_date": row.start_date.isoformat() if row.start_date else None,
        "completion_target_date": row.completion_target_date or None,
        "evaluation_method": row.evaluation_method or "",
        "status": row.status or "not_started",
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "display": row.goal or row.requirement or "ISMS objective",
    }
    return _attach_links(db, out, "objective", row.id, framework, include_links)


def _document_out(
    db: Session, row: IsmsDocument, framework: str, *, include_links: bool = True
) -> dict[str, Any]:
    out = {
        "id": str(row.id),
        "title": row.title,
        "document_type": row.document_type,
        "description": row.description or "",
        "external_url": row.external_url,
        "folder_id": str(row.folder_id) if row.folder_id else None,
        "tags": row.tags or [],
        "content_html": row.content_html or "",
        "content_version": row.content_version or 0,
        "has_file": bool(row.storage_uri),
        "filename": row.filename,
        "content_type": row.content_type,
        "size_bytes": row.size_bytes,
        "uploaded_at": row.uploaded_at.isoformat() if row.uploaded_at else None,
        "uploaded_by": _user_summary(row.uploaded_by),
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "display": row.title,
        # The MIDENA diagram versions the document shows (app.services.isms.
        # diagrams), so its history records each version shown.
        "diagrams": [
            {
                "id": str(diagram.id),
                "diagram_uuid": str(diagram.diagram_uuid),
                "name": diagram.name,
                "version_number": diagram.version_number,
                "sha256": diagram.sha256,
            }
            for diagram in row.diagrams
        ],
    }
    return _attach_links(db, out, "document", row.id, framework, include_links)


def _asset_category_out(row: RiskCategory | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {"id": str(row.id), "name": row.name}


def _asset_subcategory_out(row: RiskAssetSubcategory | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "id": str(row.id),
        "name": row.name,
        "category_id": str(row.category_id),
    }


def _asset_categories_out(db: Session) -> list[dict[str, Any]]:
    rows = db.query(RiskCategory).order_by(func.lower(RiskCategory.name).asc()).all()
    return [
        {
            "id": str(row.id),
            "name": row.name,
            "subcategories": [
                _asset_subcategory_out(sc)
                for sc in sorted(
                    row.asset_subcategories or [], key=lambda x: x.name.lower()
                )
            ],
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        }
        for row in rows
    ]


def _license_out(row: IsmsLicense) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": str(row.id),
        "name": row.name,
        "description": row.description or "",
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "display": row.name,
        "asset_count": len(row.assets or []),
    }
    return out


def _reference(row: Any, *extra: str) -> dict[str, Any] | None:
    """A record another record names, as its answers show it: by id and name
    (and the fields given), never its description, so a list repeats no other
    record's text on every row."""
    if row is None:
        return None
    out = {"id": str(row.id), "name": row.name}
    out.update({key: getattr(row, key) for key in extra})
    return out


def _asset_out(
    db: Session, row: RiskAsset, framework: str, *, include_links: bool = True
) -> dict[str, Any]:
    category = row.category
    subcategory = row.subcategory
    out = {
        "id": str(row.id),
        # ISMS pages read `asset` and the risk pages `name`; both are the
        # asset's name.
        "asset": row.name,
        "name": row.name,
        "category": _asset_category_out(category),
        "category_id": str(row.category_id) if row.category_id else None,
        "category_name": category.name if category else "",
        "subcategory": _asset_subcategory_out(subcategory),
        "subcategory_id": str(row.subcategory_id) if row.subcategory_id else None,
        "subcategory_name": subcategory.name if subcategory else "",
        "license": (
            row.license_entity.name if row.license_entity else (row.license or "")
        ),
        "license_id": str(row.license_id) if row.license_id else None,
        "license_name": (
            row.license_entity.name if row.license_entity else (row.license or "")
        ),
        "license_entity": _reference(row.license_entity),
        "owner_org_node": _reference(row.owner_org_node, "node_type"),
        "owner_org_node_id": (
            str(row.owner_org_node_id) if row.owner_org_node_id else None
        ),
        "description": row.description or "",
        "risk_count": len(row.risks or []),
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "display": row.name,
    }
    return _attach_links(db, out, "asset", row.id, framework, include_links)


def _access_control_matrix_out(
    db: Session,
    row: IsmsAccessControlMatrixEntry,
    framework: str,
    *,
    include_links: bool = True,
) -> dict[str, Any]:
    asset = row.service_asset
    service = (
        {"id": str(asset.id), "name": asset.name, "asset": asset.name}
        if asset is not None
        else None
    )
    roles = [
        _reference(link.org_node, "node_type")
        for link in sorted(
            list(row.role_links or []),
            key=lambda link: (
                (link.org_node.name or "").lower() if link.org_node else "",
                str(link.org_node_id),
            ),
        )
        if link.org_node
    ]
    out = {
        "id": str(row.id),
        "task_action": row.task_action or "",
        "service_asset_id": str(row.service_asset_id) if row.service_asset_id else None,
        "service": service,
        "roles": roles,
        "role_org_node_ids": [role["id"] for role in roles if role],
        "notes": row.notes or "",
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "display": f"{row.task_action or 'Access control'} × {service.get('asset') if service else 'Service'}",
    }
    return out


def _named(ref: dict[str, Any] | None, *extra: str) -> dict[str, Any] | None:
    """A referenced record as a history names it: by id and name, never its
    description, so changing a reference records the reference alone."""
    if ref is None:
        return None
    return {key: ref.get(key) for key in ("id", "name", *extra)}


def _asset_history(db: Session, row: RiskAsset, framework: str) -> dict[str, Any]:
    """An asset as its changelog records it: its own fields, and its licence
    and owner by name."""
    out = _asset_out(db, row, framework)
    out["license_entity"] = _named(out["license_entity"])
    out["owner_org_node"] = _named(out["owner_org_node"], "node_type")
    return out


def _access_control_matrix_history(
    db: Session, row: IsmsAccessControlMatrixEntry, framework: str
) -> dict[str, Any]:
    """An access-matrix row as its changelog records it: its own fields, and
    its service and roles by name."""
    out = _access_control_matrix_out(db, row, framework)
    out["service"] = _named(out["service"])
    out["roles"] = [_named(role, "node_type") for role in out["roles"]]
    return out


def _target_display(row: IsmsEffectivenessMeasure | None) -> str:
    if row is None or row.target_value is None:
        return ""
    op = {
        "lt": "<",
        "lte": "≤",
        "eq": "=",
        "gte": "≥",
        "gt": ">",
    }.get(row.threshold_operator or "", "")
    value = f"{row.target_value:g}"
    unit = (row.target_unit or "").strip()
    return " ".join(x for x in [op, value, unit] if x).strip()


def _metric_entry_value_display(row: IsmsEffectivenessMetricEntry | None) -> str:
    if row is None:
        return ""
    parts: list[str] = []
    if row.metric_value is not None:
        parts.append(f"{row.metric_value:g}")
        if row.metric_unit:
            parts.append(row.metric_unit)
    if row.qualitative_value:
        parts.append(row.qualitative_value)
    return " ".join(parts).strip()


def _entry_threshold_status(
    row: IsmsEffectivenessMetricEntry | None,
    measure: IsmsEffectivenessMeasure | None,
) -> str | None:
    if row is None or measure is None:
        return None
    return threshold_status(
        row.metric_value,
        measure.target_value,
        measure.threshold_operator,
        row.metric_unit or "",
        measure.target_unit or "",
    )


@overload
def _metric_entry_out(
    row: IsmsEffectivenessMetricEntry,
    measure: IsmsEffectivenessMeasure | None = None,
    *,
    with_payload: bool = True,
) -> dict[str, Any]: ...
@overload
def _metric_entry_out(
    row: None,
    measure: IsmsEffectivenessMeasure | None = None,
    *,
    with_payload: bool = True,
) -> None: ...
def _metric_entry_out(
    row: IsmsEffectivenessMetricEntry | None,
    measure: IsmsEffectivenessMeasure | None = None,
    *,
    with_payload: bool = True,
) -> dict[str, Any] | None:
    """An entry; lists leave out its stored payload, which only the entry's
    own page shows, so a list never re-encodes many submitted payloads."""
    if row is None:
        return None
    measure = measure if measure is not None else row.measure
    period = ""
    if row.period_start and row.period_end:
        period = f"{row.period_start.isoformat()} → {row.period_end.isoformat()}"
    elif row.period_start:
        period = f"from {row.period_start.isoformat()}"
    elif row.period_end:
        period = f"to {row.period_end.isoformat()}"
    out: dict[str, Any] = {
        "id": str(row.id),
        "measure_id": str(row.measure_id),
        "recorded_at": row.recorded_at.isoformat() if row.recorded_at else None,
        "period_start": row.period_start.isoformat() if row.period_start else None,
        "period_end": row.period_end.isoformat() if row.period_end else None,
        "period": period,
        "metric_value": row.metric_value,
        "metric_unit": row.metric_unit or "",
        "qualitative_value": row.qualitative_value or "",
        "value_display": _metric_entry_value_display(row),
        "source_type": row.source_type or EFFECTIVENESS_METRIC_OTHER_SOURCE_TYPE,
        "source_title": row.source_title or "",
        "source_url": row.source_url,
        "source_reference": row.source_reference or "",
        "source_event_id": str(row.source_event_id) if row.source_event_id else None,
        "source_event_url": (
            f"/event.html?id={row.source_event_id}" if row.source_event_id else None
        ),
        "notes": row.notes or "",
        "threshold_status": _entry_threshold_status(row, measure),
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "display": _metric_entry_value_display(row)
        or row.source_title
        or "Metric entry",
    }
    if with_payload:
        out["raw_payload"] = row.raw_payload or {}
    return out


def _effectiveness_measure_out(
    db: Session,
    row: IsmsEffectivenessMeasure,
    framework: str,
    *,
    include_links: bool = True,
    include_entries: bool = True,
) -> dict[str, Any]:
    entries = sorted(
        list(row.metric_entries or []),
        key=lambda entry: (entry.recorded_at or entry.created_at, entry.created_at),
        reverse=True,
    )
    latest = entries[0] if entries else None
    out: dict[str, Any] = {
        "id": str(row.id),
        "framework": row.framework_slug,
        "summary": row.summary or "",
        "description": row.description or "",
        "metric_key": row.metric_key,
        "source_type": row.source_type or "other",
        "target_value": row.target_value,
        "target_unit": row.target_unit or "",
        "threshold_operator": row.threshold_operator or "",
        "target_display": _target_display(row),
        "owner": _user_summary(row.owner),
        "owner_user_id": str(row.owner_user_id) if row.owner_user_id else None,
        "frequency": row.frequency or "",
        "notes": row.notes or "",
        "metric_entry_count": len(entries),
        "latest_entry": _metric_entry_out(latest, row, with_payload=False),
        "latest_threshold_status": _entry_threshold_status(latest, row),
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "display": row.summary or "Effectiveness measure",
    }
    # A quiz's measure records the quiz's round averages and changes with it.
    quiz = db.query(Quiz.id, Quiz.title).filter(Quiz.measure_id == row.id).first()
    out["quiz"] = {"id": str(quiz.id), "title": quiz.title} if quiz else None
    # Whether reporting jobs can sign submissions, never the secret itself.
    issued = (
        db.query(IsmsEffectivenessMeasureSecret.created_at)
        .filter(IsmsEffectivenessMeasureSecret.measure_id == row.id)
        .scalar()
    )
    out["submission_secret_issued_at"] = issued.isoformat() if issued else None
    if include_entries:
        out["metric_entries"] = [
            _metric_entry_out(entry, row, with_payload=False)
            for entry in entries[:25]
            if entry is not None
        ]
    if include_links:
        out["controls"] = _linked_controls(
            db, "effectiveness_measure", row.id, framework
        )
        out["control_count"] = len(out["controls"])
    return out


def _meeting_out(
    db: Session, row: IsmsMeeting, framework: str, *, include_links: bool = True
) -> dict[str, Any]:
    attendees: list[dict[str, Any] | None] = []
    apologies: list[dict[str, Any] | None] = []
    for link in list(row.attendees or []):
        target = attendees if link.attendance_type == "attendee" else apologies
        target.append(_user_summary(link.user))
    attendee_person_ids: list[str] = []
    apology_person_ids: list[str] = []
    for link in (
        db.query(IsmsMeetingPerson).filter(IsmsMeetingPerson.meeting_id == row.id).all()
    ):
        item = {
            "id": str(link.person_id) if link.person_id else None,
            "person_id": str(link.person_id) if link.person_id else None,
            "name": link.person.name if link.person else link.name,
            "email": link.person.email if link.person else link.email,
        }
        (attendees if link.attendance_type == "attendee" else apologies).append(item)
        if link.person_id:
            (
                attendee_person_ids
                if link.attendance_type == "attendee"
                else apology_person_ids
            ).append(str(link.person_id))
    support_links = []
    for link in list(row.links or []):
        support_links.append(
            {
                "id": str(link.id),
                "link_type": link.link_type,
                "document_id": str(link.document_id) if link.document_id else None,
                "document": (
                    _document_summary(link.document) if link.document else None
                ),
                "title": link.title or (link.document.title if link.document else ""),
                "url": link.url,
            }
        )
    out = {
        "id": str(row.id),
        "title": row.title,
        "date": row.date.isoformat() if row.date else None,
        "start_time": row.start_time.isoformat() if row.start_time else None,
        "end_time": row.end_time.isoformat() if row.end_time else None,
        "attendees": attendees,
        "apologies": apologies,
        "attendee_user_ids": [
            str(x.user_id) for x in row.attendees if x.attendance_type == "attendee"
        ],
        "apology_user_ids": [
            str(x.user_id) for x in row.attendees if x.attendance_type == "apology"
        ],
        "attendee_person_ids": attendee_person_ids,
        "apology_person_ids": apology_person_ids,
        "links": support_links,
        "agenda_minutes_notes": row.agenda_minutes_notes or "",
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "display": row.title,
    }
    return _attach_links(db, out, "meeting", row.id, framework, include_links)


def _document_summary(row: IsmsDocument) -> dict[str, Any]:
    """A document a meeting links to, by name: a meeting shows its own
    fields, not a copy of each linked document's content."""
    return {
        "id": str(row.id),
        "title": row.title,
        "document_type": row.document_type,
        "display": row.title,
    }


def meeting_for_attendee(out: dict[str, Any]) -> dict[str, Any]:
    """A meeting as someone on it reads it without ISMS access: linked
    documents by title, without their content."""
    for link in out.get("links") or []:
        document = link.get("document")
        if document:
            link["document"] = {
                "id": document["id"],
                "title": document["title"],
                "display": document["display"],
            }
    return out


def _entity_out(
    db: Session,
    entity_type: str,
    row: Any,
    framework: str,
    *,
    include_links: bool = True,
) -> dict[str, Any]:
    if entity_type == "swot":
        from .swot import summary

        return _attach_links(db, summary(row), "swot", row.id, framework, include_links)
    if entity_type == "legal_item":
        from .legal_register import summary as legal_summary

        return _attach_links(
            db, legal_summary(row), "legal_item", row.id, framework, include_links
        )
    if entity_type == "objective":
        return _objective_out(db, row, framework, include_links=include_links)
    if entity_type == "document":
        return _document_out(db, row, framework, include_links=include_links)
    if entity_type == "org_node":
        out = _org_node_out(row)
        out["display"] = row.name
        return _attach_links(db, out, "org_node", row.id, framework, include_links)
    if entity_type == "asset":
        return _asset_out(db, row, framework, include_links=include_links)
    if entity_type == "effectiveness_measure":
        return _effectiveness_measure_out(
            db, row, framework, include_links=include_links
        )
    if entity_type == "meeting":
        return _meeting_out(db, row, framework, include_links=include_links)
    raise DomainError(status_code=400, detail="Unknown ISMS entity type")
