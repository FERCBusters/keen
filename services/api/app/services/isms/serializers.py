"""ISMS serializers domain operations."""

from __future__ import annotations

import uuid
from typing import Any, overload

from mosp.core.datetime_utils import iso_or_none
from mosp.services.errors import DomainError
from sqlalchemy import event, func
from sqlalchemy.orm import Session, selectinload

from app.core.record_reference import reference
from app.core.references import ref_sort_key as _ref_sort_key
from app.db.models import (
    ControlItem,
    FrameworkClause,
    IsmsAccessControlMatrixEntry,
    IsmsAssetLocation,
    IsmsAssetUrl,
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
    IsmsObjectiveResourceUser,
    IsmsOrgNode,
    IsmsOrgNodeUser,
    IsmsPerson,
    IsmsPersonAsset,
    IsmsVendor,
    Quiz,
    Risk,
    RiskAsset,
    RiskAssetSubcategory,
    RiskCategory,
    User,
)
from app.services import record_types
from app.services.control_refs import control_reference
from app.services.disclosure import EVERYTHING, Reader, plan, shown
from app.services.list_loading import load_references
from app.services.outside_links import links_of
from app.services.schedules import today_for_schedule

from .asset_alerts import (
    assigned_units,
    attention,
    license_term,
    stock,
    warranty_term,
)
from .constants import EFFECTIVENESS_METRIC_OTHER_SOURCE_TYPE
from .metric_values import threshold_status
from .schemas import MAX_ASSET_URLS

ASSET_STATUS_LABELS = {
    "active": "Active",
    "maintenance": "In maintenance",
    "retired": "Retired",
    "disposed": "Disposed",
}


def _user_summary(u: User | None) -> dict[str, Any] | None:
    return reference(u, "username", "email")


def _clause_out(c: FrameworkClause | None) -> dict[str, Any]:
    return (
        reference(
            c, "ref", "title", framework="framework_slug", parent_id="parent_clause_id"
        )
        or {}
    )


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
        "parent": reference(getattr(row, "parent", None), "name"),
        "name": row.name,
        "node_type": row.node_type,
        "description": row.description or "",
        "sort_order": int(row.sort_order or 0),
        "people": people,
        "created_at": iso_or_none(row.created_at),
        "updated_at": iso_or_none(row.updated_at),
    }


def _controls_query(db: Session, entity_type: str, framework: str):
    return (
        db.query(IsmsEntityControlLink.entity_id, ControlItem)
        .join(
            IsmsEntityControlLink,
            IsmsEntityControlLink.control_item_id == ControlItem.id,
        )
        .filter(
            IsmsEntityControlLink.entity_type == entity_type,
            IsmsEntityControlLink.framework_slug == framework,
            ControlItem.framework_slug == framework,
        )
    )


def _clauses_query(db: Session, entity_type: str, framework: str):
    return (
        db.query(IsmsEntityClauseLink.entity_id, FrameworkClause)
        .join(
            IsmsEntityClauseLink, IsmsEntityClauseLink.clause_id == FrameworkClause.id
        )
        .filter(
            IsmsEntityClauseLink.entity_type == entity_type,
            IsmsEntityClauseLink.framework_slug == framework,
            FrameworkClause.framework_slug == framework,
        )
    )


def _control_list(rows) -> list[dict[str, Any]]:
    rows = sorted(rows, key=lambda c: (c.type, _ref_sort_key(c.ref)))
    return [control_reference(c) for c in rows]


def _clause_list(rows) -> list[dict[str, Any]]:
    rows = sorted(rows, key=lambda c: (int(c.sort_order or 0), _ref_sort_key(c.ref)))
    return [_clause_out(c) for c in rows]


def _linked_controls(
    db: Session, entity_type: str, entity_id: uuid.UUID, framework: str
) -> list[dict[str, Any]]:
    query = _controls_query(db, entity_type, framework)
    rows = query.filter(IsmsEntityControlLink.entity_id == entity_id).all()
    return _control_list(control for _, control in rows)


def _linked_clauses(
    db: Session, entity_type: str, entity_id: uuid.UUID, framework: str
) -> list[dict[str, Any]]:
    query = _clauses_query(db, entity_type, framework)
    rows = query.filter(IsmsEntityClauseLink.entity_id == entity_id).all()
    return _clause_list(clause for _, clause in rows)


# What objective and organisation lists show of each record's people, read
# with the list.
OBJECTIVE_LIST_LOADS = (
    selectinload(IsmsObjective.owner),
    selectinload(IsmsObjective.resource_users).selectinload(
        IsmsObjectiveResourceUser.user
    ),
)
ORG_NODE_LIST_LOADS = (
    selectinload(IsmsOrgNode.users).selectinload(IsmsOrgNodeUser.user),
)


# Framework links a list read for all its records at once, by (entity type,
# record id, framework). Each record takes its own entry once; a change to any
# link, a commit or a rollback drops what is left, so a record serialised
# later reads its links as they are.
_PREFETCHED_LINKS = "keen_prefetched_isms_links"


def prefetch_links(db: Session, entity_type: str, entity_ids, framework: str) -> None:
    """Read the framework links of many records in two queries."""
    ids = list(entity_ids)
    if not ids:
        return
    controls: dict[uuid.UUID, list] = {entity_id: [] for entity_id in ids}
    clauses: dict[uuid.UUID, list] = {entity_id: [] for entity_id in ids}
    query = _controls_query(db, entity_type, framework)
    for entity_id, control in query.filter(IsmsEntityControlLink.entity_id.in_(ids)):
        controls[entity_id].append(control)
    query = _clauses_query(db, entity_type, framework)
    for entity_id, clause in query.filter(IsmsEntityClauseLink.entity_id.in_(ids)):
        clauses[entity_id].append(clause)
    store = db.info.setdefault(_PREFETCHED_LINKS, {})
    for entity_id in ids:
        store[(entity_type, entity_id, framework)] = (
            controls[entity_id],
            clauses[entity_id],
        )


_LINK_MODELS = (IsmsEntityControlLink, IsmsEntityClauseLink)


def with_links(db: Session, entity_type: str, rows, framework: str) -> list:
    """``rows``, their framework links read for all of them at once."""
    rows = list(rows)
    prefetch_links(db, entity_type, [row.id for row in rows], framework)
    return rows


@event.listens_for(Session, "after_flush")
def _drop_prefetched_links_on_change(session, flush_context) -> None:
    changed = session.new | session.dirty | session.deleted
    if any(isinstance(row, _LINK_MODELS) for row in changed):
        session.info.pop(_PREFETCHED_LINKS, None)


@event.listens_for(Session, "do_orm_execute")
def _drop_prefetched_links_on_bulk_change(state) -> None:
    # Links are replaced with a bulk delete before the new ones are added.
    if (state.is_insert or state.is_update or state.is_delete) and any(
        mapper.class_ in _LINK_MODELS for mapper in state.all_mappers
    ):
        _drop_prefetched_links(state.session)


@event.listens_for(Session, "after_commit")
@event.listens_for(Session, "after_rollback")
def _drop_prefetched_links(session) -> None:
    session.info.pop(_PREFETCHED_LINKS, None)


def _attach_links(
    db: Session,
    out: dict[str, Any],
    entity_type: str,
    entity_id: uuid.UUID,
    framework: str,
    include_links: bool,
) -> dict[str, Any]:
    if include_links:
        store = db.info.get(_PREFETCHED_LINKS, {})
        found = store.pop((entity_type, entity_id, framework), None)
        if found is None:
            out["controls"] = _linked_controls(db, entity_type, entity_id, framework)
            out["clauses"] = _linked_clauses(db, entity_type, entity_id, framework)
        else:
            out["controls"] = _control_list(found[0])
            out["clauses"] = _clause_list(found[1])
        out["control_count"] = len(out["controls"])
        out["clause_count"] = len(out["clauses"])
    return out


# Every field of an objective's answer. Its owner and the accounts resourcing
# it read it on their own account page without ISMS read access; it names
# accounts and catalogue references, and no other register's records.
OBJECTIVE_PLAN = plan(
    "objective",
    kind="objective",
    own=(
        "id",
        "requirement",
        "goal",
        "metric",
        "completion_method",
        "resource_requirements_text",
        "resource_users",
        "resource_user_ids",
        "owner",
        "owner_user_id",
        "start_date",
        "completion_target_date",
        "evaluation_method",
        "status",
        "created_at",
        "updated_at",
        "display",
        "controls",
        "clauses",
        "control_count",
        "clause_count",
    ),
    carries={},
)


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
        "start_date": iso_or_none(row.start_date),
        "completion_target_date": row.completion_target_date or None,
        "evaluation_method": row.evaluation_method or "",
        "status": row.status or "not_started",
        "created_at": iso_or_none(row.created_at),
        "updated_at": iso_or_none(row.updated_at),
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
        "owner_user_id": str(row.owner_user_id) if row.owner_user_id else None,
        "owner": _user_summary(row.owner),
        "review_due_on": iso_or_none(row.review_due_on),
        "review_notice_days": row.review_notice_days,
        "has_file": bool(row.storage_uri),
        "filename": row.filename,
        "content_type": row.content_type,
        "size_bytes": row.size_bytes,
        "uploaded_at": iso_or_none(row.uploaded_at),
        "uploaded_by": _user_summary(row.uploaded_by),
        "created_at": iso_or_none(row.created_at),
        "updated_at": iso_or_none(row.updated_at),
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
    return reference(row, "name")


def _asset_subcategory_out(row: RiskAssetSubcategory | None) -> dict[str, Any] | None:
    return reference(row, "name", "category_id")


def _asset_categories_out(db: Session) -> list[dict[str, Any]]:
    rows = (
        db.query(RiskCategory)
        .options(selectinload(RiskCategory.asset_subcategories))
        .order_by(func.lower(RiskCategory.name).asc())
        .all()
    )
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
            "created_at": iso_or_none(row.created_at),
            "updated_at": iso_or_none(row.updated_at),
        }
        for row in rows
    ]


def _license_out(row: IsmsLicense, asset_count: int | None = None) -> dict[str, Any]:
    """A licence as readers list it: whether a code is recorded, never the code.
    ``asset_count``, the assets naming it, is counted here unless a list
    counted it for all its licences at once."""
    out: dict[str, Any] = {
        "id": str(row.id),
        "name": row.name,
        "description": row.description or "",
        "has_code": bool(row.code_encrypted),
        "starts_on": iso_or_none(row.starts_on),
        "ends_on": iso_or_none(row.ends_on),
        "auto_renews": row.auto_renews,
        "renewal_notice_days": row.renewal_notice_days,
        "term": license_term(row, today_for_schedule()),
        "created_at": iso_or_none(row.created_at),
        "updated_at": iso_or_none(row.updated_at),
        "display": row.name,
        "asset_count": (len(row.assets or []) if asset_count is None else asset_count),
    }
    return out


def _location_out(row: IsmsAssetLocation, asset_count: int) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "name": row.name,
        "description": row.description,
        "asset_count": asset_count,
        "created_at": iso_or_none(row.created_at),
        "updated_at": iso_or_none(row.updated_at),
    }


def _without_licence_reasons(reasons: list[dict[str, str]]) -> list[dict[str, str]]:
    """An asset's reasons for attention without its licence's term."""
    return [reason for reason in reasons if reason["kind"] != "license"]


_ASSET_OWN = (
    "id",
    "asset",
    "name",
    "category",
    "category_id",
    "category_name",
    "subcategory",
    "subcategory_id",
    "subcategory_name",
    "owner_org_node",
    "owner_org_node_id",
    "description",
    "status",
    "status_label",
    "manufacturer",
    "model",
    "era",
    "location",
    "location_id",
    "purchased_from",
    "purchase_date",
    "purchase_reference",
    "purchase_cost",
    "purchase_currency",
    "warranty_expires_on",
    "warranty",
    "quantity",
    "low_stock_threshold",
    "stock",
    "created_at",
    "updated_at",
    "display",
    "controls",
    "clauses",
    "control_count",
    "clause_count",
    # An asset's own page: its outside links and its files.
    "links",
    "attachments",
    # My assets: whether the account's role owns it.
    "is_owner",
)
_ASSET_CARRIES = {
    "vendor": ("vendor",),
    "vendor_id": ("vendor",),
    "license": ("license",),
    "license_id": ("license",),
    "license_name": ("license",),
    "license_entity": ("license",),
    "risk_count": ("risk",),
    "assignments": ("person",),
}
# Every field of an asset's answer. Its owning role reads it on My assets
# without ISMS read access, so its vendor, licence and the people it is
# assigned to (ISMS register records) and how many risks name it are kept for
# their readers; that role is told of its stock all the same.
ASSET_PLAN = plan(
    "asset",
    kind="asset",
    own=_ASSET_OWN,
    carries={
        **_ASSET_CARRIES,
        "license_term": ("license",),
        "attention": ("license",),
    },
    reduced={"attention": _without_licence_reasons},
)
# The entries that record a file added to or removed from an asset, by name.
ASSET_FILE_CHANGES = ("attachments", "attachment")
# An asset's history names its licence, vendor and people as they were, and
# its risk count, which ISMS readers who read no risks are not given.
ASSET_HISTORY = plan(
    "asset history",
    kind="asset",
    history_of="asset",
    own=(
        *(
            key
            for key in _ASSET_OWN
            if key not in ("status_label", "warranty", "stock", "is_owner")
        ),
        "attachment",
    ),
    carries={
        **_ASSET_CARRIES,
        # The role that held an asset's register entry before owning roles.
        "register_held_by_org_node": ("org_node",),
        "register_held_by_org_node_id": ("org_node",),
    },
)


def _asset_out(
    db: Session,
    row: RiskAsset,
    framework: str,
    *,
    reader: Reader,
    include_links: bool = True,
    assigned: int | None = None,
    risk_count: int | None = None,
) -> dict[str, Any]:
    """An asset as lists and pages show it. ``assigned``, the units assigned
    to people, is read for an asset counted in stock, and ``risk_count`` from
    its risks, unless a list read them for all its assets at once."""
    category = row.category
    subcategory = row.subcategory
    today = today_for_schedule()
    if assigned is None and row.quantity is not None:
        assigned = assigned_units(db, [row.id]).get(row.id, 0)
    level = stock(row, assigned or 0)
    warranty = warranty_term(row, today)
    licence = license_term(row.license_entity, today) if row.license_entity else None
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
        "license_entity": reference(row.license_entity, "name"),
        "owner_org_node": reference(row.owner_org_node, "name", "node_type"),
        "owner_org_node_id": (
            str(row.owner_org_node_id) if row.owner_org_node_id else None
        ),
        "description": row.description or "",
        "status": row.status,
        "status_label": ASSET_STATUS_LABELS[row.status],
        "manufacturer": row.manufacturer,
        "model": row.model,
        "era": row.era,
        "location": reference(row.location, "name"),
        "location_id": str(row.location_id) if row.location_id else None,
        "vendor": reference(row.vendor, "name"),
        "vendor_id": str(row.vendor_id) if row.vendor_id else None,
        "purchased_from": row.purchased_from,
        "purchase_date": iso_or_none(row.purchase_date),
        "purchase_reference": row.purchase_reference,
        "purchase_cost": (
            str(row.purchase_cost) if row.purchase_cost is not None else None
        ),
        "purchase_currency": row.purchase_currency,
        "warranty_expires_on": iso_or_none(row.warranty_expires_on),
        "warranty": warranty,
        "quantity": row.quantity,
        "low_stock_threshold": row.low_stock_threshold,
        "stock": level.out() if level else None,
        "license_term": licence,
        "attention": attention(row.status, level, licence, warranty),
        "risk_count": len(row.risks or []) if risk_count is None else risk_count,
        "created_at": iso_or_none(row.created_at),
        "updated_at": iso_or_none(row.updated_at),
        "display": row.name,
    }
    return shown(
        ASSET_PLAN,
        _attach_links(db, out, "asset", row.id, framework, include_links),
        reader,
    )


# The records an asset names by a single reference. Reading each kind for a
# whole list at once lets every asset find its own in the session.
_ASSET_REFERENCES = (
    (RiskCategory, "category_id"),
    (RiskAssetSubcategory, "subcategory_id"),
    (IsmsLicense, "license_id"),
    (IsmsVendor, "vendor_id"),
    (IsmsAssetLocation, "location_id"),
    (IsmsOrgNode, "owner_org_node_id"),
)


def asset_list_out(
    db: Session,
    rows,
    framework: str,
    *,
    reader: Reader,
    include_links: bool = True,
) -> list[dict[str, Any]]:
    """Assets as a list shows them, what each names read for the whole list.

    The same answer ``_asset_out`` gives each asset, from a fixed number of
    queries however long the list.
    """
    rows = list(rows)
    ids = [row.id for row in rows]
    # Held until the list is written out.
    named = load_references(db, rows, _ASSET_REFERENCES)
    if include_links:
        prefetch_links(db, "asset", ids, framework)
    assigned = assigned_units(db, ids)
    risks: dict[Any, int] = (
        {
            asset_id: count
            for asset_id, count in db.query(Risk.asset_id, func.count(Risk.id))
            .filter(Risk.asset_id.in_(ids))
            .group_by(Risk.asset_id)
        }
        if ids
        else {}
    )
    items = [
        _asset_out(
            db,
            row,
            framework,
            reader=reader,
            include_links=include_links,
            assigned=assigned.get(row.id, 0),
            risk_count=risks.get(row.id, 0),
        )
        for row in rows
    ]
    del named
    return items


def asset_assignments(db: Session, asset_id: uuid.UUID) -> list[dict[str, Any]]:
    """The people an asset is assigned to, by name, with their units."""
    rows = (
        db.query(IsmsPersonAsset, IsmsPerson)
        .join(IsmsPerson, IsmsPerson.id == IsmsPersonAsset.person_id)
        .filter(IsmsPersonAsset.asset_id == asset_id)
        .order_by(func.lower(IsmsPerson.name), IsmsPerson.id)
        .all()
    )
    return [
        {
            "person": reference(person, "name", "position"),
            "quantity": link.quantity,
            "assigned_on": iso_or_none(link.assigned_on),
            "notes": link.notes,
        }
        for link, person in rows
    ]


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
        reference(link.org_node, "name", "node_type")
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
        "created_at": iso_or_none(row.created_at),
        "updated_at": iso_or_none(row.updated_at),
        "display": f"{row.task_action or 'Access control'} × {service.get('asset') if service else 'Service'}",
    }
    return out


def _named(ref: dict[str, Any] | None, *extra: str) -> dict[str, Any] | None:
    """A referenced record as a history names it: by id and name, never its
    description, so changing a reference records the reference alone."""
    if ref is None:
        return None
    return {key: ref.get(key) for key in ("id", "name", *extra)}


# What an asset's answer derives from its fields and today's date, which its
# history leaves out: they change without anyone changing the asset.
_ASSET_DERIVED = ("status_label", "warranty", "stock", "license_term", "attention")


def _asset_history(db: Session, row: RiskAsset, framework: str) -> dict[str, Any]:
    """An asset as its changelog records it: its own fields, its licence,
    owner, location and vendor by name, its people with their units, and its
    links' addresses."""
    out = _asset_out(db, row, framework, reader=EVERYTHING)
    for derived in _ASSET_DERIVED:
        del out[derived]
    out["license_entity"] = _named(out["license_entity"])
    out["owner_org_node"] = _named(out["owner_org_node"], "node_type")
    out["location"] = _named(out["location"])
    out["vendor"] = _named(out["vendor"])
    out["assignments"] = [
        f"{entry['person']['name']} ({entry['quantity']})"
        for entry in asset_assignments(db, row.id)
    ]
    out["links"] = [
        link.url
        for link in links_of(db, IsmsAssetUrl, "asset_id", row.id, limit=MAX_ASSET_URLS)
    ]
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
        "recorded_at": iso_or_none(row.recorded_at),
        "period_start": iso_or_none(row.period_start),
        "period_end": iso_or_none(row.period_end),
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
            record_types.page("event", row.source_event_id)
            if row.source_event_id
            else None
        ),
        "notes": row.notes or "",
        "threshold_status": _entry_threshold_status(row, measure),
        "created_at": iso_or_none(row.created_at),
        "updated_at": iso_or_none(row.updated_at),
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
        "created_at": iso_or_none(row.created_at),
        "updated_at": iso_or_none(row.updated_at),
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
    out["submission_secret_issued_at"] = iso_or_none(issued)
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


def _register_emails_left_out(people: list[dict[str, Any] | None]) -> list[Any]:
    """A meeting's attendees, or apologies, without the email addresses their
    People records hold. Every address a People entry shows came from its
    record, including the copy a meeting keeps of a record since deleted;
    entries for accounts are not People records and keep theirs."""
    return [
        {**person, "email": None} if person and "person_id" in person else person
        for person in people
    ]


def _documents_by_title(links: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A meeting's links with each linked document by title, without its
    content."""
    return [
        {
            **link,
            "document": link["document"]
            and {
                "id": link["document"]["id"],
                "title": link["document"]["title"],
                "display": link["document"]["display"],
            },
        }
        for link in links
    ]


# Every field of a meeting's answer. Someone recorded on a meeting reads it
# without ISMS read access: the documents it links by title, and its People
# records by name, without the addresses ISMS managers keep for them.
MEETING_PLAN = plan(
    "meeting",
    kind="meeting",
    own=(
        "id",
        "title",
        "date",
        "start_time",
        "end_time",
        "attendee_user_ids",
        "apology_user_ids",
        "agenda_minutes_notes",
        "minutes_version",
        "created_at",
        "updated_at",
        "display",
        "controls",
        "clauses",
        "control_count",
        "clause_count",
        # My meetings: how the account is recorded on it.
        "my_attendance_types",
        "my_attendance_label",
    ),
    carries={
        "attendees": ("person",),
        "apologies": ("person",),
        "attendee_person_ids": ("person",),
        "apology_person_ids": ("person",),
        "links": ("document",),
    },
    reduced={
        "attendees": _register_emails_left_out,
        "apologies": _register_emails_left_out,
        "links": _documents_by_title,
    },
)


def _meeting_out(
    db: Session,
    row: IsmsMeeting,
    framework: str,
    *,
    reader: Reader,
    include_links: bool = True,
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
        "date": iso_or_none(row.date),
        # Times of day: mosp's iso_or_none takes dates and date-times only.
        "start_time": iso_or_none(row.start_time),
        "end_time": iso_or_none(row.end_time),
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
        "minutes_version": row.minutes_version,
        "created_at": iso_or_none(row.created_at),
        "updated_at": iso_or_none(row.updated_at),
        "display": row.title,
    }
    return shown(
        MEETING_PLAN,
        _attach_links(db, out, "meeting", row.id, framework, include_links),
        reader,
    )


def _document_summary(row: IsmsDocument) -> dict[str, Any] | None:
    """A document a meeting links to, by name: a meeting shows its own
    fields, not a copy of each linked document's content."""
    return reference(row, "title", "document_type", display="title")


def _entity_out(
    db: Session,
    entity_type: str,
    row: Any,
    framework: str,
    *,
    reader: Reader,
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
        return _asset_out(
            db, row, framework, reader=reader, include_links=include_links
        )
    if entity_type == "effectiveness_measure":
        return _effectiveness_measure_out(
            db, row, framework, include_links=include_links
        )
    if entity_type == "meeting":
        return _meeting_out(
            db, row, framework, reader=reader, include_links=include_links
        )
    raise DomainError(status_code=400, detail="Unknown ISMS entity type")
