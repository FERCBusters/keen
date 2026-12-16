from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Iterable

from mosp.core.datetime_utils import iso_or_none, utc_now_naive
from mosp.services.context import ChangeContext
from sqlalchemy import desc, or_
from sqlalchemy.orm import Session, defer

from app.core.record_reference import reference
from app.core.references import control_upstream_url as _control_upstream_url
from app.core.references import ref_sort_key as _ref_sort_key
from app.db.models import (
    ControlClauseLink,
    ControlItem,
    ControlOwner,
    EntityChangelog,
    FrameworkClause,
    PestleClauseRelevance,
    PestleControlRelevance,
    PestleItem,
    Risk,
    RiskClauseLink,
    RiskControlLink,
    User,
)
from app.services import record_types
from app.services.affected import affected_labels
from app.services.control_refs import control_summary
from app.services.disclosure import Reader, changes_shown, plan

_CHANGE_FIELD_LABELS = {
    "agenda_minutes_notes": "Agenda/minutes/notes",
    "access_control_matrix": "Access control matrix",
    # The next three label history recorded before managed hosting accounts went.
    "account_id": "hosting account ID",
    "aws_accounts": "managed hosting accounts",
    "aws_account_ids": "managed hosting accounts",
    "approved_by": "Approved by",
    "approved_by_user_id": "Approved by",
    "asset": "Asset",
    "assignments": "Assigned to",
    "attachment": "File",
    "attachments": "Files",
    "attendees": "Attendees",
    "auto_renews": "Renews automatically",
    "apologies": "Apologies",
    "completion_method": "Completion method",
    "completion_target_date": "Completion target date",
    "controls": "Linked controls",
    "clauses": "Linked clauses",
    "code_viewed_by": "Code viewed by",
    "description": "Description",
    "dismissal": "Dismissed as",
    "document_type": "Document type",
    "documents": "Documents",
    "end_time": "End time",
    "ends_on": "Ends",
    "era": "Era",
    "evaluation_method": "Evaluation method",
    "external_url": "External URL",
    "filename": "Uploaded file",
    "goal": "Goal",
    "has_code": "Licence code recorded",
    "license": "License",
    "license_id": "License",
    "license_name": "License",
    "links": "Supporting links",
    "location": "Location",
    "location_id": "Location",
    "low_stock_threshold": "Low-stock threshold",
    "manufacturer": "Manufacturer",
    "metric": "Metric",
    "model": "Model",
    "node_type": "Node type",
    "org_node": "Organisation chart node",
    "owner_org_node": "Owner",
    "owner_org_node_id": "Owner",
    "people": "People",
    "phase": "Phase",
    "purchase_cost": "Purchase cost",
    "purchase_currency": "Purchase currency",
    "purchase_date": "Purchase date",
    "purchase_reference": "Purchase order or invoice",
    "purchased_from": "Purchased from",
    "quantity": "Quantity",
    "renewal_notice_days": "Renewal notice (days)",
    "requirement": "Requirement",
    "resource_requirements_text": "Resource requirements text",
    "resource_users": "Resource users",
    "resource_user_ids": "Resource users",
    "restored_from_version": "Restored from version",
    "review_due_on": "Review by",
    "review_notice_days": "Review reminder (days before)",
    "source": "Source",
    "source_type": "Source type",
    "affected": "Affected",
    "treatment_strategy": "Treatment decision",
    "treatment_status": "Treatment status",
    "treatment_plan": "Treatment plan",
    "treatment_due_at": "Treatment due",
    "service": "Service",
    "service_asset_id": "Service",
    "task_action": "Task/action",
    "role": "Role",
    "roles": "Roles",
    "role_org_node_ids": "Roles",
    "start_time": "Start time",
    "starts_on": "Starts",
    "status": "Status",
    "value": "Value",
    "latest_threshold_status": "Latest value against target",
    "threshold_status": "Value against target",
    "metric_entries": "Metric entries",
    "metric_key": "Metric key",
    "period_start": "Period start",
    "period_end": "Period end",
    "recorded_at": "Recorded at",
    "metric_value": "Metric value",
    "metric_unit": "Metric unit",
    "qualitative_value": "Qualitative value",
    "source_title": "Source title",
    "source_url": "Source URL",
    "source_reference": "Source reference",
    "source_event_id": "Source event",
    "target_value": "Target value",
    "target_unit": "Target unit",
    "threshold_operator": "Threshold operator",
    "frequency": "Frequency",
    "category": "Category",
    "evidence_mappings": "Evidence mappings",
    "framework": "Framework",
    "nature": "Nature of interest",
    "applicability": "Applicability",
    "assessment": "Assessment",
    "assessment_notice_days": "Assessment reminder (days before)",
    "authority": "Authority",
    "compliance_status": "Compliance status",
    "jurisdiction": "Jurisdiction",
    "last_assessed_date": "Last assessed",
    "next_assessment_date": "Next assessment",
    "relationship_type": "Related record type",
    "lens": "Lens",
    "item": "Item",
    "overall_relevance": "Overall relevance",
    "rationale": "Rationale",
    "communications": "Communications",
    "mitigator_context": "Keen Mitigator context",
    "in_scope": "Scope",
    "justification": "Justification",
    "exclusion_reason": "Reason for exclusion",
    "note": "Note",
    "owner": "Owner",
    "owners": "Owners",
    "owner_user_id": "Owner",
    "parent": "Parent clause",
    "ref": "Reference",
    "register_likelihood": "Inherent likelihood",
    "register_impact": "Inherent impact",
    "register_residual_likelihood": "Residual likelihood",
    "register_residual_impact": "Residual impact",
    "residual_risk_score": "Residual risk score",
    "risk_score": "Risk score",
    "risk_types": "Risk types",
    "subcategory": "Subcategory",
    "threat_summary": "Threat summary",
    "title": "Title",
    "type": "Type",
    "upstream_url": "Upstream guidance URL",
    "vendor": "Vendor",
    "vendor_id": "Vendor",
    "warranty_expires_on": "Warranty ends",
}

_ENTITY_LABELS = {
    **{kind.entity_type: kind.label for kind in record_types.TYPES},
    # Managed hosting accounts were removed; their history is still shown.
    "isms_aws_account": "Managed hosting account",
}


def _clean_scalar(value: Any) -> Any:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {
            str(k): _clean_scalar(v)
            for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))
        }
    if isinstance(value, (list, tuple, set)):
        return [_clean_scalar(v) for v in value]
    return value


def _norm(value: Any) -> Any:
    value = _clean_scalar(value)
    if isinstance(value, list):
        # Keep intentionally ordered lists readable, but normalize list-of-dicts
        # by their stable display key so diff comparisons do not oscillate.
        if all(isinstance(x, dict) for x in value):
            return sorted(
                value,
                key=lambda x: (
                    str(
                        x.get("ref")
                        or x.get("name")
                        or x.get("title")
                        or x.get("id")
                        or ""
                    ),
                    str(x.get("applicability") or x.get("url") or ""),
                ),
            )
        return value
    if value == "":
        return None
    return value


def _field_label(field: str) -> str:
    return _CHANGE_FIELD_LABELS.get(field, field.replace("_", " ").title())


def _truncate_db_text(value: Any, max_len: int) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if len(text) <= max_len:
        return text
    return text[: max_len - 1].rstrip() + "…"


def diff_states(
    before: dict[str, Any] | None, after: dict[str, Any] | None
) -> list[dict[str, Any]]:
    before = before or {}
    after = after or {}
    skip = {"id", "display", "created_at", "updated_at"}
    fields = sorted((set(before.keys()) | set(after.keys())) - skip)
    changes: list[dict[str, Any]] = []
    for field in fields:
        old = _norm(before.get(field))
        new = _norm(after.get(field))
        if old == new:
            continue
        changes.append(
            {
                "field": field,
                "label": _field_label(field),
                "before": old,
                "after": new,
            }
        )
    return changes


def _entity_display(
    entity_type: str, state: dict[str, Any] | None
) -> tuple[str | None, str | None]:
    state = state or {}
    ref = (
        state.get("ref")
        or state.get("metric_key")
        or state.get("asset")
        or state.get("task_action")
        or state.get("type")
        or state.get("name")
        or state.get("display")
    )
    title = (
        state.get("title")
        or state.get("summary")
        or state.get("threat_summary")
        or state.get("task_action")
        or state.get("item")
        or state.get("name")
        or state.get("display")
    )
    return (_truncate_db_text(ref, 128), _truncate_db_text(title, 512))


def _summarize(entity_type: str, action: str, changes: list[dict[str, Any]]) -> str:
    label = _ENTITY_LABELS.get(entity_type, entity_type.title())
    if action == "created":
        return f"{label} created"
    if action == "deleted":
        return f"{label} deleted"
    if action == "code_viewed":
        return f"{label} code viewed"
    if action == "restored":
        return f"{label} text restored"
    # An update with no changes is never recorded, so there is always a change.
    names = [str(c.get("label") or c.get("field")) for c in changes[:4]]
    suffix = "" if len(changes) <= 4 else f" and {len(changes) - 4} more"
    return f"Updated {', '.join(names)}{suffix}"


def record_change(
    db: Session,
    entity_type: str,
    entity_id: uuid.UUID | str,
    action: str,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
    user: User | None,
    context: ChangeContext | None,
    *,
    changed_at: datetime | None = None,
) -> EntityChangelog | None:
    """Record an immutable semantic change to a record.

    The regular AuditLog captures request metadata; this captures the before/after
    values users need for ISO-style evidence of what actually changed. The record
    type may be named either way (``services/record_types.py``); the entry
    stores the name changelogs use. ``context`` names the request that made the
    change, or the task that did, and is None only where neither is known. Pass
    ``changed_at`` when one operation records several entries at a single time.
    """
    try:
        entity_type = record_types.record_type(entity_type).entity_type
    except KeyError:
        raise ValueError(f"Unsupported changelog entity_type: {entity_type}") from None
    eid = entity_id if isinstance(entity_id, uuid.UUID) else uuid.UUID(str(entity_id))

    clean_before = _clean_scalar(before) if before is not None else None
    clean_after = _clean_scalar(after) if after is not None else None
    if action == "updated":
        changes = diff_states(clean_before, clean_after)
        if not changes:
            return None
    elif action == "created":
        changes = diff_states(None, clean_after)
    elif action == "deleted":
        changes = diff_states(clean_before, None)
    else:
        changes = diff_states(clean_before, clean_after)
        if not changes:
            return None

    display_state = clean_after or clean_before or {}
    entity_ref, entity_title = _entity_display(entity_type, display_state)
    entry = EntityChangelog(
        entity_type=entity_type,
        entity_id=eid,
        entity_ref=entity_ref,
        entity_title=entity_title,
        action=action,
        summary=_summarize(entity_type, action, changes),
        before_state=clean_before,
        after_state=clean_after,
        changes=changes,
        changed_by_user_id=getattr(user, "id", None),
        changed_by_username=getattr(user, "username", None),
        request_method=context.method if context else None,
        request_path=context.path if context else None,
        changed_at=changed_at or utc_now_naive(),
    )
    db.add(entry)
    db.flush()
    return entry


def _control_clause_links(db: Session, control_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = (
        db.query(ControlClauseLink)
        .join(FrameworkClause, FrameworkClause.id == ControlClauseLink.clause_id)
        .filter(ControlClauseLink.control_item_id == control_id)
        .all()
    )
    out: list[dict[str, Any]] = []
    for link in rows:
        clause = link.clause
        out.append(
            {
                "id": str(clause.id),
                "ref": clause.ref,
                "title": clause.title,
                "applicability": link.applicability,
            }
        )
    out.sort(key=lambda x: (_ref_sort_key(x.get("ref") or ""), x.get("title") or ""))
    return out


def control_changelog_state(
    db: Session, control_or_id: ControlItem | uuid.UUID | str
) -> dict[str, Any] | None:
    control = control_or_id if isinstance(control_or_id, ControlItem) else None
    if control is None:
        cid = (
            control_or_id
            if isinstance(control_or_id, uuid.UUID)
            else uuid.UUID(str(control_or_id))
        )
        control = db.query(ControlItem).filter(ControlItem.id == cid).one_or_none()
    if control is None:
        return None
    return {
        **control_summary(control),
        "clauses": _control_clause_links(db, control.id),
        "owners": _owner_names(db, ControlOwner.control_item_id, control.id),
        "created_at": iso_or_none(control.created_at),
    }


def _owner_names(db: Session, column, target_id: uuid.UUID) -> list[str]:
    return [
        name
        for (name,) in db.query(User.username)
        .join(ControlOwner, ControlOwner.user_id == User.id)
        .filter(column == target_id)
        .order_by(User.username)
    ]


def _clause_controls(db: Session, clause_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = (
        db.query(ControlClauseLink)
        .join(ControlItem, ControlItem.id == ControlClauseLink.control_item_id)
        .filter(ControlClauseLink.clause_id == clause_id)
        .all()
    )
    out: list[dict[str, Any]] = []
    for link in rows:
        control = link.control
        out.append(
            {
                "id": str(control.id),
                "ref": control.ref,
                "title": control.title,
                "applicability": link.applicability,
            }
        )
    out.sort(key=lambda x: (_ref_sort_key(x.get("ref") or ""), x.get("title") or ""))
    return out


def _clause_evidence_mappings(clause: FrameworkClause) -> list[dict[str, str]]:
    raw = (getattr(clause, "meta", None) or {}).get("evidence_mappings")
    out: list[dict[str, str]] = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        title = str(item.get("title") or "").strip()
        if url:
            out.append({"title": title or url, "url": url})
    out.sort(key=lambda x: (x.get("title") or "", x.get("url") or ""))
    return out


def clause_changelog_state(
    db: Session, clause_or_id: FrameworkClause | uuid.UUID | str
) -> dict[str, Any] | None:
    clause = clause_or_id if isinstance(clause_or_id, FrameworkClause) else None
    if clause is None:
        cid = (
            clause_or_id
            if isinstance(clause_or_id, uuid.UUID)
            else uuid.UUID(str(clause_or_id))
        )
        clause = (
            db.query(FrameworkClause).filter(FrameworkClause.id == cid).one_or_none()
        )
    if clause is None:
        return None
    parent = clause.parent
    return {
        "id": str(clause.id),
        "framework": clause.framework_slug,
        "ref": clause.ref,
        "title": clause.title,
        "parent": f"{parent.ref} {parent.title}".strip() if parent else None,
        "upstream_url": _control_upstream_url(clause),
        "evidence_mappings": _clause_evidence_mappings(clause),
        "controls": _clause_controls(db, clause.id),
        "owners": _owner_names(db, ControlOwner.clause_id, clause.id),
        "created_at": iso_or_none(clause.created_at),
        "updated_at": iso_or_none(clause.updated_at),
    }


def _risk_controls(
    db: Session, risk_id: uuid.UUID, framework: str | None = None
) -> list[dict[str, Any]]:
    qry = (
        db.query(RiskControlLink)
        .join(ControlItem, ControlItem.id == RiskControlLink.control_item_id)
        .filter(RiskControlLink.risk_id == risk_id)
    )
    if framework:
        qry = qry.filter(RiskControlLink.framework_slug == framework)
    rows = qry.all()
    out: list[dict[str, Any]] = []
    for link in rows:
        out.append(
            {
                **reference(link.control, "ref", "title"),
                "framework": link.framework_slug,
            }
        )
    out.sort(
        key=lambda x: (x.get("framework") or "", _ref_sort_key(x.get("ref") or ""))
    )
    return out


def _risk_clauses(
    db: Session, risk_id: uuid.UUID, framework: str | None = None
) -> list[dict[str, Any]]:
    qry = db.query(RiskClauseLink).filter(RiskClauseLink.risk_id == risk_id)
    if framework:
        qry = qry.filter(RiskClauseLink.framework_slug == framework)
    out = [
        {**reference(link.clause, "ref", "title"), "framework": link.framework_slug}
        for link in qry.all()
    ]
    out.sort(key=lambda x: (x["framework"], _ref_sort_key(x["ref"] or "")))
    return out


# The people, vendors and assets a risk or PESTLE(E) item affects are ISMS
# register records, as were the Keen Mitigator's suggestions of them, which
# risk history recorded before the Mitigator stopped storing them.
_AFFECTED_KINDS = ("person", "vendor", "asset")
RISK_HISTORY = plan(
    "risk history",
    kind="risk",
    history_of="risk",
    own=(
        "id",
        "framework",
        "display",
        "title",
        # The asset a risk is recorded against is part of the risk (SECURITY.md).
        "asset",
        "category",
        "subcategory",
        "risk_types",
        "treatment_strategy",
        "treatment_status",
        "treatment_plan",
        "treatment_due_at",
        "owner",
        "owner_role",
        "owner_role_id",
        "threat_summary",
        "register_likelihood",
        "register_impact",
        "register_residual_likelihood",
        "register_residual_impact",
        "risk_score",
        "residual_risk_score",
        "note",
        "controls",
        "clauses",
        "created_at",
        "updated_at",
        # Register edits recorded the risk's answer before they recorded this
        # state; these are its fields that the state does not hold.
        "asset_id",
        "asset_entity",
        "method",
        "risk_owner",
        "risk_score_class",
        "residual_risk_score_class",
        "created_by",
        "control_count",
        "clause_count",
        # Scores the risk recorded before the register ratings replaced them.
        "threat_score",
        "vulnerability_score",
        "impact_score",
        "residual_vulnerability_score",
        "residual_impact_score",
    ),
    carries={
        "affected": _AFFECTED_KINDS,
        "mitigator_context": _AFFECTED_KINDS,
        # The parties risks named before their affected links.
        "interested_parties": ("person", "vendor"),
    },
)


def risk_changelog_state(
    db: Session, risk_or_id: Risk | uuid.UUID | str, *, framework: str | None = None
) -> dict[str, Any] | None:
    risk = risk_or_id if isinstance(risk_or_id, Risk) else None
    if risk is None:
        rid = (
            risk_or_id
            if isinstance(risk_or_id, uuid.UUID)
            else uuid.UUID(str(risk_or_id))
        )
        risk = db.query(Risk).filter(Risk.id == rid).one_or_none()
    if risk is None:
        return None
    asset = risk.asset
    category = asset.category if asset else None
    subcategory = asset.subcategory if asset else None
    owner = risk.owner
    asset_name = asset.name if asset else None
    threat = (risk.threat_summary or "").strip()
    title = (risk.title or "").strip()
    return {
        "id": str(risk.id),
        "framework": framework,
        "display": title
        or (f"{asset_name or 'Risk'} - {threat}" if threat else (asset_name or "Risk")),
        "title": title,
        "asset": asset_name,
        "category": category.name if category else None,
        "subcategory": subcategory.name if subcategory else None,
        "risk_types": list(risk.risk_types or []),
        "affected": affected_labels(list(risk.affected_links)),
        "treatment_strategy": risk.treatment_strategy or "",
        "treatment_status": risk.treatment_status or "open",
        "treatment_plan": risk.treatment_plan or "",
        "treatment_due_at": (iso_or_none(risk.treatment_due_at)),
        "owner": owner.username if owner else None,
        "owner_role": risk.owner_role.name if risk.owner_role else None,
        "owner_role_id": str(risk.risk_owner_role_id)
        if risk.risk_owner_role_id
        else None,
        "threat_summary": risk.threat_summary,
        "register_likelihood": risk.register_likelihood,
        "register_impact": risk.register_impact,
        "register_residual_likelihood": risk.register_residual_likelihood,
        "register_residual_impact": risk.register_residual_impact,
        "risk_score": risk.risk_score,
        "residual_risk_score": risk.residual_risk_score,
        "note": risk.note,
        "mitigator_context": risk.mitigator_context or {},
        "controls": _risk_controls(db, risk.id, framework=framework),
        "clauses": _risk_clauses(db, risk.id, framework=framework),
        "created_at": iso_or_none(risk.created_at),
        "updated_at": iso_or_none(risk.updated_at),
    }


def _pestle_relevance_label(link: Any) -> str | None:
    rel = getattr(link, "relevance", None)
    return str(getattr(rel, "label", None) or getattr(rel, "code", None) or "") or None


def _pestle_clause_links(db: Session, item_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = (
        db.query(PestleClauseRelevance)
        .filter(PestleClauseRelevance.pestle_item_id == item_id)
        .all()
    )
    out: list[dict[str, Any]] = []
    for link in rows:
        clause = link.clause
        out.append(
            {
                "id": str(clause.id),
                "ref": clause.ref,
                "title": clause.title,
                "relevance": _pestle_relevance_label(link),
            }
        )
    out.sort(key=lambda x: (_ref_sort_key(x.get("ref") or ""), x.get("title") or ""))
    return out


def _pestle_control_links(db: Session, item_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = (
        db.query(PestleControlRelevance)
        .filter(PestleControlRelevance.pestle_item_id == item_id)
        .all()
    )
    out = [
        {
            **reference(link.control, "ref", "title"),
            "relevance": _pestle_relevance_label(link),
        }
        for link in rows
    ]
    out.sort(key=lambda x: (_ref_sort_key(x["ref"] or ""), x["title"] or ""))
    return out


PESTLE_HISTORY = plan(
    "PESTLE(E) item history",
    kind="pestle_item",
    history_of="pestle_item",
    own=(
        "id",
        "framework",
        "type",
        "lens",
        "item",
        "overall_relevance",
        "rationale",
        "clauses",
        "controls",
        "created_at",
        "updated_at",
    ),
    carries={
        "affected": _AFFECTED_KINDS,
        # Business processes, an ISMS register Keen no longer keeps, that
        # items once named; ISMS readers read processes as documents now.
        "business_processes": ("document",),
    },
)


def pestle_item_changelog_state(
    db: Session, item_or_id: PestleItem | uuid.UUID | str
) -> dict[str, Any] | None:
    item = item_or_id if isinstance(item_or_id, PestleItem) else None
    if item is None:
        iid = (
            item_or_id
            if isinstance(item_or_id, uuid.UUID)
            else uuid.UUID(str(item_or_id))
        )
        item = db.query(PestleItem).filter(PestleItem.id == iid).one_or_none()
    if item is None:
        return None
    rel = item.overall_relevance
    return {
        "id": str(item.id),
        "framework": item.framework_slug,
        "type": item.type,
        "lens": item.lens,
        "item": item.item,
        "overall_relevance": getattr(rel, "label", None) or getattr(rel, "code", None),
        "rationale": item.rationale,
        "clauses": _pestle_clause_links(db, item.id),
        "controls": _pestle_control_links(db, item.id),
        "affected": affected_labels(list(item.affected_links)),
        "created_at": iso_or_none(item.created_at),
        "updated_at": iso_or_none(item.updated_at),
    }


def changelog_item_out(row: EntityChangelog) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "entity_type": row.entity_type,
        "entity_id": str(row.entity_id),
        "entity_ref": row.entity_ref,
        "entity_title": row.entity_title,
        "action": row.action,
        "summary": row.summary,
        "changes": row.changes or [],
        "changed_at": iso_or_none(row.changed_at),
        "changed_by_user_id": (
            str(row.changed_by_user_id) if row.changed_by_user_id else None
        ),
        "changed_by_username": row.changed_by_username,
        "request_method": row.request_method,
        "request_path": row.request_path,
    }


def list_entity_changelogs(
    db: Session,
    *,
    reader: Reader,
    entity_type: str | None = None,
    entity_id: uuid.UUID | str | None = None,
    username: str | None = None,
    q: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    limit = max(1, min(int(limit or 50), 200))
    offset = max(0, int(offset or 0))
    # Only each change and its summary are returned: the whole states stay in
    # the database rather than being read for every row of the page.
    qry = db.query(EntityChangelog).options(
        defer(EntityChangelog.before_state), defer(EntityChangelog.after_state)
    )
    if entity_type:
        qry = qry.filter(EntityChangelog.entity_type == entity_type.strip().lower())
    if entity_id:
        eid = (
            entity_id if isinstance(entity_id, uuid.UUID) else uuid.UUID(str(entity_id))
        )
        qry = qry.filter(EntityChangelog.entity_id == eid)
    if username:
        qry = qry.filter(
            EntityChangelog.changed_by_username.ilike(f"%{username.strip()}%")
        )
    if q:
        needle = f"%{q.strip()}%"
        qry = qry.filter(
            or_(
                EntityChangelog.entity_ref.ilike(needle),
                EntityChangelog.entity_title.ilike(needle),
                EntityChangelog.summary.ilike(needle),
            )
        )
    total = int(qry.order_by(None).count() or 0)
    rows = (
        qry.order_by(desc(EntityChangelog.changed_at)).limit(limit).offset(offset).all()
    )
    items = [changelog_item_out(r) for r in rows]
    # Each change reaches only a reader of the records it names; the summary
    # names fields by label only.
    for item in items:
        item["changes"] = changes_shown(item["entity_type"], item["changes"], reader)
    return {"total": total, "limit": limit, "offset": offset, "items": items}


def affected_clause_ids_for_control(
    db: Session, control_id: uuid.UUID, selected_clause_ids: Iterable[uuid.UUID]
) -> set[uuid.UUID]:
    current = {
        cid
        for (cid,) in db.query(ControlClauseLink.clause_id)
        .filter(ControlClauseLink.control_item_id == control_id)
        .all()
    }
    return current | set(selected_clause_ids or [])


def affected_control_ids_for_clause(
    db: Session, clause_id: uuid.UUID, selected_control_ids: Iterable[uuid.UUID]
) -> set[uuid.UUID]:
    current = {
        cid
        for (cid,) in db.query(ControlClauseLink.control_item_id)
        .filter(ControlClauseLink.clause_id == clause_id)
        .all()
    }
    return current | set(selected_control_ids or [])
