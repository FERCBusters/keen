"""Risks application operations."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

from mosp.core.datetime_utils import iso_or_none
from mosp.core.datetime_utils import utc_now_naive as _utcnow
from mosp.core.identifiers import try_uuid as _try_uuid
from mosp.security.permissions import has_any_permission, has_permission
from mosp.security.roles import is_active_user
from mosp.services.context import ChangeContext
from mosp.services.errors import DomainError
from mosp.services.text import clean_text, split_filter_values, uuid_filter_values
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session, selectinload

from app.core.config import settings
from app.core.record_reference import reference
from app.core.references import ref_sort_key as _ref_sort_key
from app.db.models import (
    ControlItem,
    FrameworkClause,
    IsmsLicense,
    IsmsOrgNode,
    IsmsOrgNodeUser,
    Risk,
    RiskAsset,
    RiskAssetSubcategory,
    RiskCategory,
    RiskClauseLink,
    RiskControlLink,
    RiskLibraryEntry,
    User,
)
from app.services.affected import (
    MAX_AFFECTED,
    AffectedRef,
    affected_list,
    affected_loads,
)
from app.services.affected_links import replace_affected_links
from app.services.control_refs import (
    CLAUSE_ROW_TYPE,
    clause_by_id_or_ref,
    clause_summary,
    control_by_id_or_ref,
    control_reference,
    control_summary,
)
from app.services.disclosure import Reader, plan, reads_kinds, shown
from app.services.entity_changelog import (
    list_entity_changelogs,
    record_change,
    risk_changelog_state,
)
from app.services.frameworks import framework_parameter, list_frameworks
from app.services.isms.link_diary import (
    remove_entity_link_diary,
    sync_entity_link_diary,
)
from app.services.isms.mutations import (
    asset_category_by_id,
    asset_or_404,
)
from app.services.list_loading import load_references
from app.services.record_imports import IMPORT_ROWS, import_rows, row_payload
from app.services.risk_mitigator import (
    RISK_TYPES,
    analyse_risk_mitigation,
    kept_mitigator_context,
)

RISK_READ_PERMISSION = "risk.read"
RISK_MANAGE_PERMISSION = "risk.manage"
_RISK_TYPE_CANON = {x.lower(): x for x in RISK_TYPES}
TREATMENT_STRATEGIES = {"", "mitigate", "accept", "avoid", "transfer"}
TREATMENT_STATUSES = {"open", "in_progress", "awaiting_review", "closed"}
# The conventional 5x5 register ratings a risk's two scores are derived from.
REGISTER_RATINGS = (
    "register_likelihood",
    "register_impact",
    "register_residual_likelihood",
    "register_residual_impact",
)


def set_treatment_status(risk: Risk, status: str) -> None:
    """Set a risk's treatment status, and when it closed.

    The closing time stays fixed while the risk stays closed and clears when
    it reopens. Posture results compare it with when their failure began.
    """
    if status == "closed":
        if risk.treatment_status != "closed":
            risk.closed_at = _utcnow()
    else:
        risk.closed_at = None
    risk.treatment_status = status


class RiskMitigatorAnalysePayload(BaseModel):
    issue: str = Field(..., min_length=1, max_length=12000)
    asset_name: str | None = Field(default=None, max_length=256)
    category_id: uuid.UUID | None = None
    category_name: str | None = Field(default=None, max_length=128)
    subcategory_id: uuid.UUID | None = None
    subcategory_name: str | None = Field(default=None, max_length=128)
    risk_types: list[str] | None = None
    risk_weights: dict[str, int] | None = None
    impact_flags: dict[str, bool] | None = None
    framework: str | None = Field(default=None, max_length=64)
    limit: int | None = Field(default=10, ge=1, le=25)


# The longest threat summary Keen stores, whichever writer saves it.
THREAT_SUMMARY_MAX = 12000


class RiskUpsertPayload(BaseModel):
    asset_id: uuid.UUID | None = None
    asset_name: str | None = Field(default=None, max_length=256)
    category_id: uuid.UUID | None = None
    category_name: str | None = Field(default=None, max_length=128)
    subcategory_id: uuid.UUID | None = None
    subcategory_name: str | None = Field(default=None, max_length=128)
    title: str | None = Field(default=None, max_length=256)
    risk_types: list[str] | None = None
    affected: list[AffectedRef] | None = Field(default=None, max_length=MAX_AFFECTED)
    treatment_strategy: str | None = Field(default=None, max_length=32)
    treatment_status: str | None = Field(default=None, max_length=32)
    treatment_plan: str | None = Field(default=None, max_length=20000)
    treatment_due_at: date | None = None
    risk_owner_role_id: uuid.UUID | None = None
    risk_owner_user_id: uuid.UUID | None = None
    risk_owner_username: str | None = Field(default=None, max_length=128)
    threat_summary: str | None = Field(default=None, max_length=THREAT_SUMMARY_MAX)
    register_likelihood: int | None = Field(default=None, ge=1, le=5)
    register_impact: int | None = Field(default=None, ge=1, le=5)
    register_residual_likelihood: int | None = Field(default=None, ge=1, le=5)
    register_residual_impact: int | None = Field(default=None, ge=1, le=5)
    note: str | None = Field(default=None, max_length=20000)
    mitigator_context: dict[str, Any] | None = None
    framework: str | None = Field(default=None, max_length=64)
    controls: list[str] | None = None
    # Clause references or ids in the framework; omit to keep the risk's clauses.
    clauses: list[str] | None = None
    library_template_id: uuid.UUID | None = None


def can_read_risks(db: Session, user: User | None) -> bool:
    return has_any_permission(db, user, RISK_MANAGE_PERMISSION, RISK_READ_PERMISSION)


# A risk's owners read that risk without this; the rule is the register's.
reads_kinds(can_read_risks, "risk")


def can_manage_risks(db: Session, user: User | None) -> bool:
    return has_permission(db, user, RISK_MANAGE_PERMISSION)


def risk_owner_out(risk):
    if risk.owner_role:
        return {
            "id": str(risk.owner_role.id),
            "type": "role",
            "name": risk.owner_role.name,
            "username": risk.owner_role.name + " (role)",
        }
    return {
        "id": str(risk.owner.id) if risk.owner else None,
        "type": "user",
        "name": risk.owner.username if risk.owner else None,
        "username": risk.owner.username if risk.owner else None,
    }


def _is_risk_owner(user: User | None, risk: Risk | None) -> bool:
    """Whether a person reads a risk because it is theirs.

    That is for a person acting as their account. An MCP connection acts with
    the scopes its person approved and no more (see has_shared_permission):
    it reads a risk with the risk.read scope, never by its person's ownership,
    whether it asks for the risk or meets it related to another record.
    """
    if not is_active_user(user):
        return False
    if risk is None or getattr(user, "scope_limited", False):
        return False
    return risk.risk_owner_user_id == user.id or bool(
        risk.owner_role
        and any(link.user_id == user.id for link in risk.owner_role.users)
    )


def _can_read_specific_risk(db: Session, user: User | None, risk: Risk | None) -> bool:
    return can_read_risks(db, user) or _is_risk_owner(user, risk)


def _require_risk_read_or_owner(db: Session, user: User, risk: Risk) -> None:
    if not _can_read_specific_risk(db, user, risk):
        raise DomainError(
            status_code=403,
            detail="risk.read permission or risk ownership required",
        )


def risk_method(risk: Risk) -> str:
    """How a register risk is described: "cia" when it names security properties.

    The register holds simple and CIA risks as one record type. A PESTLE(E)
    item is a separate record, and callers that list both give it "pestle".
    """

    return "cia" if risk.risk_types else "general"


def _clean_risk_types(raw: list[str] | None) -> list[str]:
    """CIA associations in canonical order; a general risk has none."""

    out: list[str] = []
    seen: set[str] = set()
    for item in raw or []:
        key = str(item or "").strip().lower()
        if not key:
            continue
        value = _RISK_TYPE_CANON.get(key)
        if not value:
            raise DomainError(
                status_code=400,
                detail="risk_types must contain only Confidentiality, Integrity or Availability",
            )
        if value not in seen:
            seen.add(value)
            out.append(value)
    return out


def _risk_or_404(db: Session, risk_id: str) -> Risk:
    rid = _try_uuid(risk_id)
    if not rid:
        raise DomainError(status_code=400, detail="risk_id must be a UUID")
    row = db.query(Risk).filter(Risk.id == rid).one_or_none()
    if not row:
        raise DomainError(status_code=404, detail="Risk not found")
    return row


def _category_or_create(
    db: Session,
    *,
    category_id: uuid.UUID | None,
    category_name: str | None,
    existing: RiskCategory | None = None,
) -> RiskCategory:
    if category_id:
        return asset_category_by_id(db, category_id)

    name = clean_text(category_name, max_len=128, required=False, label="category")
    if name:
        row = (
            db.query(RiskCategory)
            .filter(func.lower(RiskCategory.name) == func.lower(name))
            .first()
        )
        if not row:
            row = RiskCategory(name=name, created_at=_utcnow(), updated_at=_utcnow())
            db.add(row)
            db.flush()
        return row

    if existing is not None:
        return existing
    raise DomainError(status_code=400, detail="asset category is required")


def _subcategory_by_id(
    db: Session, subcategory_id: uuid.UUID, *, category: RiskCategory | None = None
) -> RiskAssetSubcategory:
    q = db.query(RiskAssetSubcategory).filter(RiskAssetSubcategory.id == subcategory_id)
    if category is not None:
        q = q.filter(RiskAssetSubcategory.category_id == category.id)
    row = q.one_or_none()
    if not row:
        raise DomainError(status_code=400, detail="Unknown asset subcategory")
    return row


def _subcategory_or_create(
    db: Session,
    *,
    category: RiskCategory,
    subcategory_id: uuid.UUID | None,
    subcategory_name: str | None,
    existing: RiskAssetSubcategory | None = None,
) -> RiskAssetSubcategory:
    if subcategory_id:
        return _subcategory_by_id(db, subcategory_id, category=category)

    name = clean_text(
        subcategory_name, max_len=128, required=False, label="subcategory"
    )
    if name:
        row = (
            db.query(RiskAssetSubcategory)
            .filter(
                RiskAssetSubcategory.category_id == category.id,
                func.lower(RiskAssetSubcategory.name) == func.lower(name),
            )
            .first()
        )
        if not row:
            row = RiskAssetSubcategory(
                category_id=category.id,
                name=name,
                created_at=_utcnow(),
                updated_at=_utcnow(),
            )
            db.add(row)
            db.flush()
        return row

    if existing is not None and existing.category_id == category.id:
        return existing
    raise DomainError(status_code=400, detail="asset subcategory is required")


def _asset_or_create(
    db: Session,
    payload: RiskUpsertPayload,
    *,
    existing: RiskAsset | None = None,
) -> RiskAsset:
    """The asset a risk names: one picked by id, or found or added by name."""
    described = payload.model_fields_set & {
        "asset_name",
        "category_id",
        "category_name",
        "subcategory_id",
        "subcategory_name",
    }
    if payload.asset_id and not described:
        return asset_or_404(db, payload.asset_id)

    base_asset = asset_or_404(db, payload.asset_id) if payload.asset_id else existing
    name = clean_text(
        payload.asset_name or (base_asset.name if base_asset else None),
        max_len=256,
        required=True,
        label="asset",
    )

    category = _category_or_create(
        db,
        category_id=payload.category_id,
        category_name=payload.category_name,
        existing=base_asset.category if base_asset else None,
    )
    subcategory = _subcategory_or_create(
        db,
        category=category,
        subcategory_id=payload.subcategory_id,
        subcategory_name=payload.subcategory_name,
        existing=base_asset.subcategory if base_asset else None,
    )

    row = (
        db.query(RiskAsset)
        .filter(
            func.lower(RiskAsset.name) == func.lower(name),
            RiskAsset.category_id == category.id,
            RiskAsset.subcategory_id == subcategory.id,
        )
        .first()
    )
    if row:
        return row

    row = RiskAsset(
        name=name,
        category_id=category.id,
        subcategory_id=subcategory.id,
        license="",
        created_at=_utcnow(),
        updated_at=_utcnow(),
    )
    db.add(row)
    db.flush()
    return row


def _owner_or_none(db: Session, payload: RiskUpsertPayload) -> User | None:
    if (
        payload.risk_owner_user_id is None
        and not (payload.risk_owner_username or "").strip()
    ):
        return None
    if payload.risk_owner_user_id is not None:
        owner = (
            db.query(User)
            .filter(User.id == payload.risk_owner_user_id, User.is_active.is_(True))
            .one_or_none()
        )
    else:
        owner = (
            db.query(User)
            .filter(User.username == (payload.risk_owner_username or "").strip())
            .filter(User.is_active.is_(True))
            .one_or_none()
        )
    if not owner:
        raise DomainError(status_code=400, detail="Unknown or inactive risk owner")
    named = (payload.risk_owner_username or "").strip()
    if named and owner.username != named:
        # An id and a username that name different accounts: neither is
        # taken over the other, so what was read is what is made.
        raise DomainError(
            status_code=400,
            detail="risk_owner_user_id and risk_owner_username name different accounts",
        )
    return owner


def _control_or_404(db: Session, framework: str, value: str) -> ControlItem:
    val = (value or "").strip()
    row = control_by_id_or_ref(db, framework, val)
    if not row:
        raise DomainError(
            status_code=400, detail=f"Unknown control for {framework}: {val}"
        )
    return row


def _dedupe_controls(values: list[str] | None, label: str = "controls") -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in values or []:
        v = (raw or "").strip()
        if not v or v in seen:
            continue
        seen.add(v)
        out.append(v)
    if len(out) > 1000:
        raise DomainError(status_code=400, detail=f"Too many {label}")
    return out


def _replace_control_links(
    db: Session,
    risk: Risk,
    *,
    framework: str,
    control_values: list[str] | None,
    user=None,
) -> list[ControlItem]:
    vals = _dedupe_controls(control_values)
    controls = [_control_or_404(db, framework, v) for v in vals]
    db.query(RiskControlLink).filter(
        RiskControlLink.risk_id == risk.id,
        RiskControlLink.framework_slug == framework,
    ).delete()
    now = _utcnow()
    for control in controls:
        db.add(
            RiskControlLink(
                risk_id=risk.id,
                framework_slug=framework,
                control_item_id=control.id,
                created_at=now,
            )
        )
    if user is not None:
        db.flush()
        sync_entity_link_diary(db, "risk", risk.id, user)
    return controls


def _replace_clause_links(
    db: Session, risk: Risk, *, framework: str, clause_values: list[str] | None
) -> None:
    """Replace the risk's clauses in one framework; other frameworks' stay."""
    clauses = []
    for value in _dedupe_controls(clause_values, "clauses"):
        clause = clause_by_id_or_ref(db, framework, value)
        if not clause:
            raise DomainError(
                status_code=400, detail=f"Unknown clause for {framework}: {value}"
            )
        clauses.append(clause)
    db.query(RiskClauseLink).filter(
        RiskClauseLink.risk_id == risk.id,
        RiskClauseLink.framework_slug == framework,
    ).delete()
    now = _utcnow()
    for clause_id in dict.fromkeys(clause.id for clause in clauses):
        db.add(
            RiskClauseLink(
                risk_id=risk.id,
                framework_slug=framework,
                clause_id=clause_id,
                created_at=now,
            )
        )
    db.flush()


def _risk_clauses(
    db: Session, risk_id: uuid.UUID, framework: str
) -> list[FrameworkClause]:
    rows = (
        db.query(FrameworkClause)
        .join(RiskClauseLink, RiskClauseLink.clause_id == FrameworkClause.id)
        .filter(
            RiskClauseLink.risk_id == risk_id,
            RiskClauseLink.framework_slug == framework,
        )
        .all()
    )
    rows.sort(key=lambda c: (int(c.sort_order or 0), _ref_sort_key(c.ref)))
    return rows


def _score_class(score: int | None) -> str:
    n = int(score or 0)
    if n < 5:
        return "low"
    if n <= 12:
        return "medium"
    return "high"


def _category_out(category: RiskCategory | None) -> dict[str, Any]:
    return reference(category, "name") or {"id": None, "name": None}


def _subcategory_out(subcategory: RiskAssetSubcategory | None) -> dict[str, Any]:
    return reference(subcategory, "name", "category_id") or {
        "id": None,
        "name": None,
        "category_id": None,
    }


def _org_node_summary(node: IsmsOrgNode | None) -> dict[str, Any] | None:
    return reference(node, "name", "node_type")


def _asset_out(asset: RiskAsset | None) -> dict[str, Any]:
    """An asset as the asset picker lists it."""
    out = {
        "id": str(asset.id) if asset else None,
        "name": asset.name if asset else None,
        "asset": asset.name if asset else None,
        "category": _category_out(asset.category if asset else None),
        "subcategory": _subcategory_out(asset.subcategory if asset else None),
        "license": (
            asset.license_entity.name
            if asset and asset.license_entity
            else (asset.license if asset else "")
        ),
        "license_id": str(asset.license_id) if asset and asset.license_id else None,
        "license_name": (
            asset.license_entity.name
            if asset and asset.license_entity
            else (asset.license if asset else "")
        ),
        "license_entity": reference(asset.license_entity, "name") if asset else None,
        "owner_org_node_id": (
            str(asset.owner_org_node_id) if asset and asset.owner_org_node_id else None
        ),
        "owner_org_node": _org_node_summary(asset.owner_org_node if asset else None),
        "description": asset.description if asset else "",
        "created_at": iso_or_none(asset.created_at) if asset else None,
        "updated_at": iso_or_none(asset.updated_at) if asset else None,
    }
    return out


def _risk_controls(
    db: Session, risk_id: uuid.UUID, framework: str
) -> list[ControlItem]:
    rows = (
        db.query(ControlItem)
        .join(RiskControlLink, RiskControlLink.control_item_id == ControlItem.id)
        .filter(
            RiskControlLink.risk_id == risk_id,
            RiskControlLink.framework_slug == framework,
            ControlItem.framework_slug == framework,
        )
        .all()
    )
    rows.sort(key=lambda c: (c.type, _ref_sort_key(c.ref)))
    return rows


def risk_display(risk: Risk) -> str:
    """The name a risk is known by: its title, else its asset and threat."""

    title = (risk.title or "").strip()
    if title:
        return title
    asset_name = risk.asset.name if risk.asset else ""
    threat = (risk.threat_summary or "").strip()
    if asset_name and threat:
        return f"{asset_name} - {threat[:120]}"
    return asset_name or threat[:120] or "Risk"


def _replace_affected(
    db: Session, risk: Risk, refs: list[AffectedRef], *, user: User
) -> None:
    """Replace the people, vendors and assets the risk affects."""

    risk.affected_links = replace_affected_links(
        db, list(risk.affected_links), refs, owner={"risk_id": risk.id}, user=user
    )
    db.flush()


# Every field of a risk's answer. The people, vendors and assets it affects
# are ISMS register records; the asset a risk is recorded against, with its
# category, is part of the risk (SECURITY.md), and so are its owners.
RISK_PLAN = plan(
    "risk",
    kind="risk",
    own=(
        "id",
        "asset",
        "asset_id",
        "asset_entity",
        "category",
        "subcategory",
        "title",
        "display",
        "method",
        "risk_types",
        "risk_owner",
        "threat_summary",
        "treatment_strategy",
        "treatment_status",
        "treatment_plan",
        "treatment_due_at",
        "register_likelihood",
        "register_impact",
        "register_residual_likelihood",
        "register_residual_impact",
        "risk_score",
        "risk_score_class",
        "residual_risk_score",
        "residual_risk_score_class",
        "note",
        "mitigator_context",
        "created_by",
        "created_at",
        "updated_at",
        "framework",
        "control_count",
        "controls",
        "clause_count",
        "clauses",
    ),
    carries={"affected": ("person", "vendor", "asset")},
)


def _link_counts(db: Session, risk_ids, fw: str) -> tuple[dict, dict]:
    """Each risk's control and clause links in ``fw``, for many risks at once."""
    ids = list(risk_ids)
    if not ids:
        return {}, {}
    counts: list[dict[Any, int]] = []
    for link, target in (
        (RiskControlLink, RiskControlLink.control_item_id),
        (RiskClauseLink, RiskClauseLink.clause_id),
    ):
        counts.append(
            {
                risk_id: count
                for risk_id, count in db.query(link.risk_id, func.count(target))
                .filter(link.risk_id.in_(ids), link.framework_slug == fw)
                .group_by(link.risk_id)
            }
        )
    return counts[0], counts[1]


# The records a risk names by a single reference, and those its asset names.
_RISK_REFERENCES = (
    (User, "risk_owner_user_id"),
    (IsmsOrgNode, "risk_owner_role_id"),
    (User, "created_by_user_id"),
)
_RISK_ASSET_REFERENCES = (
    (RiskCategory, "category_id"),
    (RiskAssetSubcategory, "subcategory_id"),
)


def load_risk_references(db: Session, rows) -> list:
    """Read what a list of risks names, for all of them at once; keep the
    result while the risks are written out."""
    rows = list(rows)
    assets = [
        found
        for kind in load_references(db, rows, ((RiskAsset, "asset_id"),))
        for found in kind
    ]
    return [
        assets,
        *load_references(db, rows, _RISK_REFERENCES),
        *load_references(db, assets, _RISK_ASSET_REFERENCES),
    ]


def risk_links(
    db: Session, risk_ids, framework: str
) -> dict[uuid.UUID, tuple[list[ControlItem], list[FrameworkClause]]]:
    """Each risk's controls and clauses in ``framework``, for many risks at once,
    in the order ``_risk_controls`` and ``_risk_clauses`` give them."""
    ids = list(risk_ids)
    found: dict[uuid.UUID, tuple[list, list]] = {rid: ([], []) for rid in ids}
    if not ids:
        return found
    for risk_id, control in (
        db.query(RiskControlLink.risk_id, ControlItem)
        .join(ControlItem, ControlItem.id == RiskControlLink.control_item_id)
        .filter(
            RiskControlLink.risk_id.in_(ids),
            RiskControlLink.framework_slug == framework,
            ControlItem.framework_slug == framework,
        )
    ):
        found[risk_id][0].append(control)
    for risk_id, clause in (
        db.query(RiskClauseLink.risk_id, FrameworkClause)
        .join(FrameworkClause, FrameworkClause.id == RiskClauseLink.clause_id)
        .filter(
            RiskClauseLink.risk_id.in_(ids),
            RiskClauseLink.framework_slug == framework,
        )
    ):
        found[risk_id][1].append(clause)
    for controls, clauses in found.values():
        controls.sort(key=lambda c: (c.type, _ref_sort_key(c.ref)))
        clauses.sort(key=lambda c: (int(c.sort_order or 0), _ref_sort_key(c.ref)))
    return found


def _risk_list(db: Session, rows, *, reader: Reader, framework: str) -> list[dict]:
    """Risks as a list shows them, what each names read for the whole list."""
    rows = list(rows)
    named = load_risk_references(db, rows)
    controls, clauses = _link_counts(db, (r.id for r in rows), framework)
    items = [
        _risk_out(
            db,
            r,
            reader=reader,
            framework=framework,
            link_counts=(controls.get(r.id, 0), clauses.get(r.id, 0)),
        )
        for r in rows
    ]
    del named
    return items


def _risk_out(
    db: Session,
    risk: Risk,
    *,
    framework: str | None = None,
    include_controls: bool = False,
    link_counts: tuple[int, int] | None = None,
    reader: Reader,
) -> dict[str, Any]:
    fw = (
        framework_parameter(framework)
        if framework is not None
        else settings.default_framework_slug
    )
    controls = _risk_controls(db, risk.id, fw) if include_controls else []
    clauses = _risk_clauses(db, risk.id, fw) if include_controls else []
    if include_controls:
        control_count, clause_count = len(controls), len(clauses)
    elif link_counts is not None:
        control_count, clause_count = link_counts
    else:
        found = _link_counts(db, [risk.id], fw)
        control_count, clause_count = (part.get(risk.id, 0) for part in found)
    asset = risk.asset
    category = asset.category if asset else None
    subcategory = asset.subcategory if asset else None
    out = {
        "id": str(risk.id),
        # Risk lists show the asset by name.
        "asset": asset.name if asset else "",
        "asset_id": str(asset.id) if asset else None,
        "asset_entity": reference(asset, "name"),
        "category": _category_out(category),
        "subcategory": _subcategory_out(subcategory),
        "title": risk.title or "",
        "display": risk_display(risk),
        "method": risk_method(risk),
        "risk_types": list(risk.risk_types or []),
        "affected": affected_list(list(risk.affected_links), reader=reader),
        "risk_owner": risk_owner_out(risk),
        "threat_summary": risk.threat_summary or "",
        "treatment_strategy": risk.treatment_strategy or "",
        "treatment_status": risk.treatment_status or "open",
        "treatment_plan": risk.treatment_plan or "",
        "treatment_due_at": (iso_or_none(risk.treatment_due_at)),
        "register_likelihood": risk.register_likelihood,
        "register_impact": risk.register_impact,
        "register_residual_likelihood": risk.register_residual_likelihood,
        "register_residual_impact": risk.register_residual_impact,
        "risk_score": int(risk.risk_score or 0),
        "risk_score_class": _score_class(risk.risk_score),
        "residual_risk_score": int(risk.residual_risk_score or 0),
        "residual_risk_score_class": _score_class(risk.residual_risk_score),
        "note": risk.note or "",
        "mitigator_context": kept_mitigator_context(risk.mitigator_context),
        "created_by": getattr(risk.created_by, "username", None),
        "created_at": iso_or_none(risk.created_at),
        "updated_at": iso_or_none(risk.updated_at),
        "framework": fw,
        "control_count": control_count,
        "controls": [control_reference(c) for c in controls]
        if include_controls
        else None,
        "clause_count": clause_count,
        "clauses": [clause_summary(c) for c in clauses] if include_controls else None,
    }
    return shown(RISK_PLAN, out, reader)


def _apply_payload(
    db: Session, risk: Risk, payload: RiskUpsertPayload, *, is_create: bool
) -> None:
    fields = set(payload.model_fields_set or set())

    asset_fields = {
        "asset_id",
        "asset_name",
        "category_id",
        "category_name",
        "subcategory_id",
        "subcategory_name",
    }
    if is_create or (fields & asset_fields):
        risk.asset = _asset_or_create(
            db,
            payload,
            existing=None if is_create else risk.asset,
        )

    if is_create or "title" in fields:
        risk.title = clean_text(
            payload.title, max_len=256, required=False, label="title"
        )

    if is_create or "risk_types" in fields:
        risk.risk_types = _clean_risk_types(payload.risk_types)

    if is_create or "treatment_strategy" in fields:
        strategy = (payload.treatment_strategy or "").strip().lower()
        if strategy not in TREATMENT_STRATEGIES:
            raise DomainError(400, "Invalid treatment strategy")
        risk.treatment_strategy = strategy
    if is_create or "treatment_status" in fields:
        status = (payload.treatment_status or "open").strip().lower()
        if status not in TREATMENT_STATUSES:
            raise DomainError(400, "Invalid treatment status")
        set_treatment_status(risk, status)
    if is_create or "treatment_plan" in fields:
        risk.treatment_plan = clean_text(
            payload.treatment_plan,
            max_len=20000,
            required=False,
            label="treatment_plan",
        )
    if is_create or "treatment_due_at" in fields:
        risk.treatment_due_at = payload.treatment_due_at

    if is_create or fields & {
        "risk_owner_user_id",
        "risk_owner_username",
        "risk_owner_role_id",
    }:
        if payload.risk_owner_role_id:
            if (
                payload.risk_owner_user_id
                or (payload.risk_owner_username or "").strip()
            ):
                raise DomainError(
                    400, "Choose one owner: a user or an organisational role"
                )
            role = (
                db.query(IsmsOrgNode)
                .filter_by(id=payload.risk_owner_role_id, node_type="role")
                .one_or_none()
            )
            if role is None:
                raise DomainError(400, "Unknown organisational role")
            risk.owner = None
            risk.owner_role = role
        else:
            risk.owner_role = None
            risk.owner = _owner_or_none(db, payload)

    if is_create or "threat_summary" in fields:
        risk.threat_summary = clean_text(
            payload.threat_summary,
            max_len=THREAT_SUMMARY_MAX,
            required=False,
            label="threat_summary",
        )

    if is_create or "note" in fields:
        risk.note = clean_text(
            payload.note, max_len=20000, required=False, label="note"
        )

    if is_create or "mitigator_context" in fields:
        # Keep this bounded because it is surfaced in changelogs/admin review and should
        # remain questionnaire metadata, not a generic document store.
        if len(str(payload.mitigator_context or {})) > 50000:
            raise DomainError(status_code=400, detail="mitigator_context is too large")
        # Only the questionnaire's own fields are kept: the context is shown to
        # every reader of the risk, so it never holds another record's copy.
        risk.mitigator_context = kept_mitigator_context(payload.mitigator_context)

    # A rating the request leaves out keeps its value; a new risk starts at 1.
    for name in REGISTER_RATINGS:
        if name in fields:
            setattr(risk, name, getattr(payload, name))
        elif is_create:
            setattr(risk, name, 1)
    risk.risk_score = (risk.register_likelihood or 0) * (risk.register_impact or 0)
    risk.residual_risk_score = (risk.register_residual_likelihood or 0) * (
        risk.register_residual_impact or 0
    )
    risk.updated_at = _utcnow()


def list_risk_categories(*, user, db: Session):
    rows = (
        db.query(RiskCategory)
        .options(selectinload(RiskCategory.asset_subcategories))
        .order_by(func.lower(RiskCategory.name).asc())
        .all()
    )
    return {
        "items": [
            {
                "id": str(c.id),
                "name": c.name,
                "subcategories": [
                    _subcategory_out(sc)
                    for sc in sorted(
                        c.asset_subcategories, key=lambda x: x.name.lower()
                    )
                ],
                "created_at": iso_or_none(c.created_at),
                "updated_at": iso_or_none(c.updated_at),
            }
            for c in rows
        ]
    }


def list_risk_assets(
    *, q: str = "", category_id: str = "", subcategory_id: str = "", user, db: Session
):
    # The picker lists the asset register with each asset's licence and
    # owning role: a risk reader who does not read them, such as a
    # connection whose scope stands in for no other register, is refused.
    if not Reader(db, user).reads("asset", "license", "org_node"):
        raise DomainError(status_code=403, detail="Not enough permissions")
    qry = (
        db.query(RiskAsset)
        .join(RiskCategory, RiskCategory.id == RiskAsset.category_id)
        .join(RiskAssetSubcategory, RiskAssetSubcategory.id == RiskAsset.subcategory_id)
        .outerjoin(IsmsLicense, IsmsLicense.id == RiskAsset.license_id)
    )
    sq = (q or "").strip()
    if sq:
        like = f"%{sq.lower()}%"
        qry = qry.filter(
            or_(
                func.lower(RiskAsset.name).like(like),
                func.lower(RiskAsset.license).like(like),
                func.lower(IsmsLicense.name).like(like),
                func.lower(RiskCategory.name).like(like),
                func.lower(RiskAssetSubcategory.name).like(like),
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
    rows = qry.order_by(func.lower(RiskAsset.name)).all()
    return {"items": [_asset_out(a) for a in rows]}


def list_risk_owner_users(*, user, db: Session):
    rows = (
        db.query(User)
        .filter(User.is_active.is_(True))
        .order_by(User.username.asc())
        .all()
    )
    roles = (
        db.query(IsmsOrgNode)
        .filter_by(node_type="role")
        .order_by(IsmsOrgNode.name, IsmsOrgNode.id)
        .all()
    )
    return {
        "items": [{"id": str(u.id), "username": u.username} for u in rows],
        "roles": [{"id": str(r.id), "name": r.name} for r in roles],
    }


def list_my_owned_risks(
    *,
    framework: str = settings.default_framework_slug,
    limit: int = 100,
    offset: int = 0,
    user: User,
    db: Session,
):
    """List risks where the current user is explicitly set as the owner."""

    fw = framework_parameter(framework)
    limit = max(1, min(int(limit or 100), 500))
    offset = max(0, int(offset or 0))

    qry = (
        db.query(Risk)
        .join(RiskAsset, RiskAsset.id == Risk.asset_id)
        .filter(
            or_(
                Risk.risk_owner_user_id == user.id,
                Risk.risk_owner_role_id.in_(
                    db.query(IsmsOrgNodeUser.org_node_id).filter(
                        IsmsOrgNodeUser.user_id == user.id
                    )
                ),
            )
        )
    )

    total = int(qry.count() or 0)
    rows = (
        qry.options(affected_loads(Risk.affected_links))
        .order_by(
            Risk.risk_score.desc(),
            Risk.updated_at.desc(),
            RiskAsset.name.asc(),
            Risk.threat_summary.asc(),
        )
        .offset(offset)
        .limit(limit)
        .all()
    )

    reader = Reader(db, user)
    return {
        "framework": fw,
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": _risk_list(db, rows, reader=reader, framework=fw),
    }


def list_risks(
    *,
    framework: str = settings.default_framework_slug,
    q: str = "",
    category_id: str = "",
    subcategory_id: str = "",
    risk_type: str = "",
    owner_user_id: str = "",
    owner_role_id: str = "",
    asset_id: str = "",
    limit: int = 200,
    offset: int = 0,
    user,
    db: Session,
):
    fw = framework_parameter(framework)
    limit = max(1, min(int(limit or 200), 1000))
    offset = max(0, int(offset or 0))

    qry = (
        db.query(Risk)
        .join(RiskAsset, RiskAsset.id == Risk.asset_id)
        .join(RiskCategory, RiskCategory.id == RiskAsset.category_id)
        .join(RiskAssetSubcategory, RiskAssetSubcategory.id == RiskAsset.subcategory_id)
    )
    sq = (q or "").strip()
    if sq:
        like = f"%{sq.lower()}%"
        qry = qry.filter(
            or_(
                func.lower(Risk.title).like(like),
                func.lower(RiskAsset.name).like(like),
                func.lower(Risk.threat_summary).like(like),
                func.lower(Risk.note).like(like),
                func.lower(RiskCategory.name).like(like),
                func.lower(RiskAssetSubcategory.name).like(like),
            )
        )
    cids = uuid_filter_values(category_id, label="category_id")
    if cids:
        qry = qry.filter(RiskAsset.category_id.in_(cids))
    sids = uuid_filter_values(subcategory_id, label="subcategory_id")
    if sids:
        qry = qry.filter(RiskAsset.subcategory_id.in_(sids))
    risk_types = []
    for rt in split_filter_values(risk_type):
        canon = _RISK_TYPE_CANON.get(rt.lower())
        if not canon:
            raise DomainError(status_code=400, detail="Invalid risk_type")
        risk_types.append(canon)
    if risk_types:
        qry = qry.filter(
            or_(*(Risk.risk_types.contains([canon]) for canon in set(risk_types)))
        )
    if owner_role_id:
        role_id = _try_uuid(owner_role_id)
        if role_id is None:
            raise DomainError(400, "owner_role_id must be a UUID")
        qry = qry.filter(Risk.risk_owner_role_id == role_id)
    oid = _try_uuid(owner_user_id) if owner_user_id else None
    if owner_user_id and not oid:
        raise DomainError(status_code=400, detail="owner_user_id must be a UUID")
    if oid:
        qry = qry.filter(Risk.risk_owner_user_id == oid)
    if asset_id:
        aid = _try_uuid(asset_id)
        if aid is None:
            raise DomainError(400, "asset_id must be a UUID")
        qry = qry.filter(Risk.asset_id == aid)

    total = int(qry.count() or 0)
    rows = (
        qry.options(affected_loads(Risk.affected_links))
        .order_by(
            Risk.risk_score.desc(),
            RiskAsset.name.asc(),
            Risk.threat_summary.asc(),
            Risk.updated_at.desc(),
        )
        .offset(offset)
        .limit(limit)
        .all()
    )
    reader = Reader(db, user)
    return {
        "framework": fw,
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": _risk_list(db, rows, reader=reader, framework=fw),
    }


def list_controls_without_risks(
    *,
    framework: str = settings.default_framework_slug,
    q: str = "",
    limit: int = 500,
    offset: int = 0,
    user,
    db: Session,
):
    """List framework controls that are not associated with any risk scenario."""

    fw = framework_parameter(framework)
    limit = max(1, min(int(limit or 500), 5000))
    offset = max(0, int(offset or 0))

    qry = (
        db.query(ControlItem)
        .outerjoin(
            RiskControlLink,
            and_(
                RiskControlLink.control_item_id == ControlItem.id,
                RiskControlLink.framework_slug == fw,
            ),
        )
        .filter(
            ControlItem.framework_slug == fw,
            ControlItem.type != "clause",
            RiskControlLink.control_item_id.is_(None),
        )
    )

    sq = (q or "").strip()
    if sq:
        like = f"%{sq.lower()}%"
        qry = qry.filter(
            or_(
                func.lower(ControlItem.ref).like(like),
                func.lower(ControlItem.title).like(like),
                func.lower(ControlItem.type).like(like),
            )
        )

    items = [control_reference(c) for c in qry.all()]
    items.sort(
        key=lambda it: (
            it.get("type") or "",
            _ref_sort_key(it.get("ref") or ""),
        )
    )
    total = len(items)

    return {
        "framework": fw,
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": items[offset : offset + limit],
    }


def _without_pestle_matches(matches: dict[str, Any]) -> dict[str, Any]:
    return {**matches, "pestle_items": []}


# The Keen Mitigator's answer to the risk reader who runs it: catalogue
# controls, rule-derived signals, the risks it matched and a drafted risk are
# the reader's own to see; the people, vendors and assets it suggests, and the
# PESTLE(E) items it matched or quotes in a drafted item, only to their readers.
MITIGATOR_ANALYSIS_PLAN = plan(
    "Mitigator analysis",
    kind="risk",
    own=(
        "framework",
        "risk_types",
        "risk_weights",
        "asset_category",
        "signals",
        "query_terms",
        "suggestions",
        "control_suggestions",
        "library_suggestions",
        "pestle_hits",
        "draft_risk",
    ),
    carries={
        "affected_suggestions": ("person", "vendor", "asset"),
        "pestle_suggestions": ("pestle_item",),
        "draft_pestle_item": ("pestle_item",),
        "existing_matches": ("pestle_item",),
    },
    reduced={"existing_matches": _without_pestle_matches},
)


def analyse_mitigator_risk(*, payload: RiskMitigatorAnalysePayload, user, db: Session):
    fw = framework_parameter(payload.framework)
    # Reuse existing validation helpers for framework/category/subcategory shape where
    # possible, but do not create assets/categories merely to run an analysis.
    category = None
    if payload.category_id:
        category = asset_category_by_id(db, payload.category_id)
    if payload.subcategory_id:
        _subcategory_by_id(db, payload.subcategory_id, category=category)
    risk_types = None
    if payload.risk_types:
        risk_types = _clean_risk_types(payload.risk_types)
    analysis = analyse_risk_mitigation(
        db,
        framework=fw,
        issue=clean_text(payload.issue, max_len=12000, required=True, label="issue"),
        asset_name=clean_text(
            payload.asset_name, max_len=256, required=False, label="asset_name"
        ),
        category_id=payload.category_id,
        category_name=clean_text(
            payload.category_name, max_len=128, required=False, label="category_name"
        ),
        subcategory_id=payload.subcategory_id,
        subcategory_name=clean_text(
            payload.subcategory_name,
            max_len=128,
            required=False,
            label="subcategory_name",
        ),
        risk_types=risk_types,
        risk_weights=payload.risk_weights or {},
        impact_flags=payload.impact_flags or {},
        limit=payload.limit or 10,
    )
    return shown(MITIGATOR_ANALYSIS_PLAN, analysis, Reader(db, user))


def create_risk(
    *, payload: RiskUpsertPayload, context: ChangeContext, user, db: Session
):
    fw = framework_parameter(payload.framework)
    risk = insert_risk(payload=payload, user=user, db=db, context=context)
    db.commit()
    db.refresh(risk)
    return _risk_out(
        db, risk, reader=Reader(db, user), framework=fw, include_controls=True
    )


def insert_risk(
    *, payload: RiskUpsertPayload, user, db: Session, context: ChangeContext | None
) -> Risk:
    """Add a risk with its links, diary entry and change record; no commit.

    The caller owns the transaction, so a risk can be created together with
    records that refer to it.
    """
    template_refs: list[str] = []
    if payload.library_template_id:
        template = db.get(RiskLibraryEntry, payload.library_template_id)
        if template is None:
            raise DomainError(status_code=400, detail="Unknown risk library template")
        refs = (template.suggested_assessment or {}).get("keen_af_control_refs", [])

        enabled = {item["slug"] for item in list_frameworks(db=db)["items"]}
        if "KEEN-AF:1.0" in enabled and isinstance(refs, list):
            template_refs = _dedupe_controls(
                [ref for ref in refs if isinstance(ref, str)]
            )
            # Administrators can remove framework controls later. An old
            # template should still create a risk using its remaining links.
            available = {
                ref
                for (ref,) in db.query(ControlItem.ref)
                .filter(
                    ControlItem.framework_slug == "KEEN-AF:1.0",
                    ControlItem.type != CLAUSE_ROW_TYPE,
                    ControlItem.ref.in_(template_refs),
                )
                .all()
            }
            template_refs = [ref for ref in template_refs if ref in available]
    now = _utcnow()
    risk = Risk(created_at=now, updated_at=now, created_by_user_id=user.id)
    # Related assets may already be persistent; finish initializing the new
    # risk before relationship lookups can trigger an autoflush.
    with db.no_autoflush:
        _apply_payload(db, risk, payload, is_create=True)
    db.add(risk)
    db.flush()
    fw = framework_parameter(payload.framework)
    if payload.affected is not None:
        _replace_affected(db, risk, payload.affected, user=user)
    if payload.controls is not None:
        controls = (
            payload.controls + template_refs
            if fw == "KEEN-AF:1.0"
            else payload.controls
        )
        _replace_control_links(db, risk, framework=fw, control_values=controls)
    elif fw == "KEEN-AF:1.0" and template_refs:
        _replace_control_links(db, risk, framework=fw, control_values=template_refs)
    if template_refs and fw != "KEEN-AF:1.0":
        _replace_control_links(
            db, risk, framework="KEEN-AF:1.0", control_values=template_refs
        )
    if payload.clauses is not None:
        _replace_clause_links(db, risk, framework=fw, clause_values=payload.clauses)
    db.flush()
    # One entry records every framework's links, including template links.
    sync_entity_link_diary(db, "risk", risk.id, user)
    record_change(
        db,
        "risk",
        risk.id,
        "created",
        None,
        risk_changelog_state(db, risk.id, framework=fw),
        user,
        context,
    )
    return risk


class RiskImportPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rows: list[dict[str, Any]] = Field(min_length=1, max_length=IMPORT_ROWS)
    # Check every row and keep nothing, unless the caller asks to save.
    dry_run: bool = True


# What a row of an import may set: the fields a person fills in for a risk.
RISK_IMPORT_FIELDS = (
    "asset_id",
    "asset_name",
    "category_id",
    "category_name",
    "subcategory_id",
    "subcategory_name",
    "title",
    "threat_summary",
    "risk_types",
    "affected",
    "register_likelihood",
    "register_impact",
    "register_residual_likelihood",
    "register_residual_impact",
    "treatment_strategy",
    "treatment_status",
    "treatment_plan",
    "treatment_due_at",
    "risk_owner_role_id",
    "risk_owner_user_id",
    "risk_owner_username",
    "note",
    "controls",
    "clauses",
    "library_template_id",
)


def import_risks(
    *,
    payload: RiskImportPayload,
    framework: str,
    user,
    db: Session,
    context: ChangeContext | None,
):
    """Add many risks at once, all or none; a dry run checks them and keeps none."""
    fw = framework_parameter(framework)

    reader = Reader(db, user)

    def add(row: dict[str, Any]) -> dict[str, Any]:
        risk = insert_risk(
            payload=row_payload(
                RiskUpsertPayload, row, RISK_IMPORT_FIELDS, {"framework": fw}
            ),
            user=user,
            db=db,
            context=context,
        )
        out = _risk_out(
            db,
            risk,
            reader=reader,
            framework=fw,
            include_controls=True,
        )
        return {
            key: out[key]
            for key in (
                "display",
                "asset",
                "risk_types",
                "risk_score",
                "residual_risk_score",
                "treatment_strategy",
                "treatment_status",
            )
        } | {
            "category": (out["category"] or {}).get("name"),
            "subcategory": (out["subcategory"] or {}).get("name"),
            "owner": out["risk_owner"]["name"],
            "controls": [control["ref"] for control in out["controls"] or []],
            "clauses": [clause["ref"] for clause in out["clauses"] or []],
            "affected": [item["label"] for item in out["affected"]],
        }

    return import_rows(db, payload.rows, add, dry_run=payload.dry_run)


def get_risk(
    *,
    risk_id: str,
    framework: str = settings.default_framework_slug,
    user: User,
    db: Session,
):
    fw = framework_parameter(framework)
    risk = _risk_or_404(db, risk_id)
    _require_risk_read_or_owner(db, user, risk)
    return _risk_out(
        db, risk, reader=Reader(db, user), framework=fw, include_controls=True
    )


def risk_changelog(
    *,
    risk_id: str,
    framework: str = settings.default_framework_slug,
    limit: int = 50,
    offset: int = 0,
    user: User,
    db: Session,
):
    framework_parameter(framework)  # validates the parameter
    risk = _risk_or_404(db, risk_id)
    _require_risk_read_or_owner(db, user, risk)
    # Who and what a risk affects are ISMS register records, so their past
    # values reach only readers of those registers (RISK_HISTORY).
    return list_entity_changelogs(
        db,
        reader=Reader(db, user),
        entity_type="risk",
        entity_id=risk.id,
        limit=limit,
        offset=offset,
    )


def update_risk(
    *,
    risk_id: str,
    payload: RiskUpsertPayload,
    user,
    db: Session,
    context: ChangeContext | None,
):
    risk = _risk_or_404(db, risk_id)
    fw = framework_parameter(payload.framework)
    before_risk = risk_changelog_state(db, risk.id, framework=fw)
    _apply_payload(db, risk, payload, is_create=False)
    if payload.affected is not None:
        _replace_affected(db, risk, payload.affected, user=user)
    # Clauses are stored first, so the one diary entry the links share
    # records both kinds.
    if payload.clauses is not None:
        _replace_clause_links(db, risk, framework=fw, clause_values=payload.clauses)
    if payload.controls is not None:
        _replace_control_links(
            db, risk, framework=fw, control_values=payload.controls, user=user
        )
    elif payload.clauses is not None:
        sync_entity_link_diary(db, "risk", risk.id, user)
    db.add(risk)
    db.flush()
    record_change(
        db,
        "risk",
        risk.id,
        "updated",
        before_risk,
        risk_changelog_state(db, risk.id, framework=fw),
        user,
        context,
    )
    db.commit()
    db.refresh(risk)
    return _risk_out(
        db, risk, reader=Reader(db, user), framework=fw, include_controls=True
    )


def delete_risk(*, risk_id: str, user, db: Session, context: ChangeContext | None):
    risk = _risk_or_404(db, risk_id)
    before_risk = risk_changelog_state(db, risk.id, framework=None)
    record_change(db, "risk", risk.id, "deleted", before_risk, None, user, context)
    db.delete(risk)
    db.flush()
    # Risk control links cascade with the row; withdraw the automatic diary
    # entry that recorded them.
    remove_entity_link_diary(db, "risk", risk.id)
    db.commit()
    return {"ok": True}


def get_risk_controls(
    *,
    risk_id: str,
    framework: str = settings.default_framework_slug,
    user: User,
    db: Session,
):
    fw = framework_parameter(framework)
    risk = _risk_or_404(db, risk_id)
    _require_risk_read_or_owner(db, user, risk)
    controls = _risk_controls(db, risk.id, fw)
    return {
        "risk_id": str(risk.id),
        "framework": fw,
        "items": [control_reference(c) for c in controls],
    }


def control_risks(
    *,
    control_id: str,
    framework: str = settings.default_framework_slug,
    user,
    db: Session,
):
    fw = framework_parameter(framework)
    cid = _try_uuid(control_id)
    if not cid:
        raise DomainError(status_code=400, detail="control_id must be a UUID")
    control = (
        db.query(ControlItem)
        .filter(ControlItem.id == cid, ControlItem.framework_slug == fw)
        .one_or_none()
    )
    if not control:
        raise DomainError(status_code=404, detail="Control not found")
    rows = (
        db.query(Risk)
        .join(RiskControlLink, RiskControlLink.risk_id == Risk.id)
        .join(RiskAsset, RiskAsset.id == Risk.asset_id)
        .filter(
            RiskControlLink.control_item_id == control.id,
            RiskControlLink.framework_slug == fw,
        )
        .options(affected_loads(Risk.affected_links))
        .order_by(
            Risk.risk_score.desc(), RiskAsset.name.asc(), Risk.threat_summary.asc()
        )
        .all()
    )
    reader = Reader(db, user)
    return {
        "control": control_summary(control),
        "framework": fw,
        "items": _risk_list(db, rows, reader=reader, framework=fw),
    }


def clause_risks(*, clause_id: str, user, db: Session):
    """The risks linked to a clause, in the clause's own framework."""
    cid = _try_uuid(clause_id)
    if not cid:
        raise DomainError(status_code=400, detail="clause_id must be a UUID")
    clause = db.get(FrameworkClause, cid)
    if not clause:
        raise DomainError(status_code=404, detail="Clause not found")
    fw = clause.framework_slug
    rows = (
        db.query(Risk)
        .join(RiskClauseLink, RiskClauseLink.risk_id == Risk.id)
        .join(RiskAsset, RiskAsset.id == Risk.asset_id)
        .filter(
            RiskClauseLink.clause_id == clause.id,
            RiskClauseLink.framework_slug == fw,
        )
        .options(affected_loads(Risk.affected_links))
        .order_by(
            Risk.risk_score.desc(), RiskAsset.name.asc(), Risk.threat_summary.asc()
        )
        .all()
    )
    reader = Reader(db, user)
    return {
        "clause": clause_summary(clause),
        "framework": fw,
        "items": _risk_list(db, rows, reader=reader, framework=fw),
    }
