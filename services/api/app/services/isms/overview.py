"""ISMS overview domain operations."""

from __future__ import annotations

from typing import Any

from mosp.services.features import state
from sqlalchemy import func
from sqlalchemy.orm import Session, selectinload

from app.core.references import ref_sort_key as _ref_sort_key
from app.db.models import (
    ControlItem,
    FrameworkClause,
    IsmsAccessControlMatrixEntry,
    IsmsDocument,
    IsmsEffectivenessMeasure,
    IsmsEffectivenessMetricEntry,
    IsmsLicense,
    IsmsMeeting,
    IsmsObjective,
    IsmsOrgNode,
    IsmsVendor,
    RiskAsset,
    User,
)
from app.services.control_refs import control_reference
from app.services.disclosure import Reader
from app.services.features import SECTION_FEATURES
from app.services.frameworks import framework_parameter
from app.services.schedules import today_for_schedule

from .access import can_manage_isms, can_read_isms
from .asset_alerts import needing_attention
from .assets import locations_out
from .common import _clean_isms_section
from .constants import APP_SOURCE_TYPES, DOCUMENT_TYPES, OBJECTIVE_STATUSES
from .licenses import licenses_out
from .metric_values import _effectiveness_metric_sources_out
from .serializers import (
    OBJECTIVE_LIST_LOADS,
    ORG_NODE_LIST_LOADS,
    _access_control_matrix_out,
    _asset_categories_out,
    _clause_out,
    _document_out,
    _effectiveness_measure_out,
    _entity_out,
    _meeting_out,
    _objective_out,
    _org_node_out,
    _user_summary,
    asset_list_out,
    with_links,
)


def _section_scope(db: Session, framework: str, section: str | None):
    """The framework, the section asked for, and a test of which sections to fill.

    One section is refused when its feature is switched off; with none named,
    every section whose feature is on is wanted.
    """
    fw = framework_parameter(framework)
    section_key = _clean_isms_section(section)
    features = state(db)
    if section_key in SECTION_FEATURES:
        features.require(SECTION_FEATURES[section_key])

    def wants(*keys: str) -> bool:
        return any(
            (section_key is None or section_key == key)
            and features.enabled(SECTION_FEATURES[key])
            for key in keys
        )

    return fw, section_key, wants, features


def isms_meta(*, framework: str, section: str | None, user: User, db: Session):
    fw, section_key, wants, features = _section_scope(db, framework, section)

    payload: dict[str, Any] = {
        "framework": fw,
        "section": section_key or "all",
        "can_view": can_read_isms(db, user),
        "can_manage": can_manage_isms(db, user),
        "document_types": sorted(DOCUMENT_TYPES),
        "objective_statuses": sorted(OBJECTIVE_STATUSES),
        "application_values": ["Low", "Medium", "High"],
        "application_source_types": sorted(APP_SOURCE_TYPES),
        "effectiveness_threshold_operators": ["", "lt", "lte", "eq", "gte", "gt"],
    }

    # The accounts a record may name as its owner, attendee or member.
    if wants(
        "objectives",
        "documents",
        "org",
        "assets",
        "access",
        "effectiveness",
        "app",
        "meetings",
    ):
        users = (
            db.query(User)
            .filter(User.is_active.is_(True))
            .order_by(User.username.asc())
            .all()
        )
        payload["users"] = [_user_summary(u) for u in users]

    if wants("org", "assets", "access"):
        org_nodes = (
            db.query(IsmsOrgNode)
            .order_by(IsmsOrgNode.sort_order.asc(), IsmsOrgNode.name.asc())
            .all()
        )
        payload["org_nodes"] = [
            _org_node_out(n, include_people=False) for n in org_nodes
        ]

    if wants("meetings"):
        docs = (
            db.query(IsmsDocument)
            .options(
                selectinload(IsmsDocument.owner),
                selectinload(IsmsDocument.uploaded_by),
            )
            .order_by(IsmsDocument.title.asc())
            .all()
        )
        payload["documents"] = [
            _document_out(db, d, fw, include_links=False) for d in docs
        ]

    if wants("access"):
        assets = db.query(RiskAsset).order_by(func.lower(RiskAsset.name).asc()).all()
        reader = Reader(db, user)
        payload["assets"] = asset_list_out(
            db, assets, fw, reader=reader, include_links=False
        )

    if wants("assets"):
        licenses = (
            db.query(IsmsLicense).order_by(func.lower(IsmsLicense.name).asc()).all()
        )
        payload["asset_categories"] = _asset_categories_out(db)
        payload["licenses"] = licenses_out(db, licenses)
        payload["asset_locations"] = locations_out(db)
        # The asset wizard and an asset's page name the supplying vendor while
        # the register is on.
        if features.enabled("vendors"):
            payload["vendors"] = [
                {"id": str(row.id), "name": row.name}
                for row in db.query(IsmsVendor).order_by(func.lower(IsmsVendor.name))
            ]

    if wants("objectives", "documents", "org", "assets", "effectiveness", "meetings"):
        controls = (
            db.query(ControlItem)
            .filter(ControlItem.framework_slug == fw)
            .order_by(ControlItem.type.asc(), ControlItem.ref.asc())
            .all()
        )
        controls.sort(key=lambda c: (c.type, _ref_sort_key(c.ref)))
        payload["controls"] = [control_reference(c) for c in controls]

    if wants("objectives", "documents", "org", "assets", "meetings"):
        clauses = (
            db.query(FrameworkClause)
            .filter(FrameworkClause.framework_slug == fw)
            .order_by(FrameworkClause.sort_order.asc(), FrameworkClause.ref.asc())
            .all()
        )
        clauses.sort(key=lambda c: (int(c.sort_order or 0), _ref_sort_key(c.ref)))
        payload["clauses"] = [_clause_out(c) for c in clauses]

    if wants("effectiveness"):
        effectiveness_metric_sources = _effectiveness_metric_sources_out(db, user)
        payload["effectiveness_metric_sources"] = effectiveness_metric_sources
        payload["effectiveness_metric_source_types"] = [
            item["id"] for item in effectiveness_metric_sources
        ]

    hidden = {
        "objectives": "objectives",
        "documents": "documents",
        "org_nodes": "organisation",
        "assets": "assets",
        "asset_categories": "assets",
        "licenses": "assets",
        "asset_locations": "assets",
        "access_control_matrix": "access_control",
        "effectiveness_measures": "effectiveness",
        "effectiveness_metric_entries": "effectiveness",
        "meetings": "meetings",
    }
    for key, feature in hidden.items():
        if not features.enabled(feature):
            payload.pop(key, None)
    return payload


def isms_summary(*, framework: str, section: str | None, user: User, db: Session):
    fw, section_key, wants, features = _section_scope(db, framework, section)
    reader = Reader(db, user)

    counts = {
        "objectives": int(db.query(IsmsObjective.id).count() or 0),
        "documents": int(db.query(IsmsDocument.id).count() or 0),
        "org_nodes": int(db.query(IsmsOrgNode.id).count() or 0),
        "assets": int(db.query(RiskAsset.id).count() or 0),
        "licenses": int(db.query(IsmsLicense.id).count() or 0),
        "access_control_matrix": int(
            db.query(IsmsAccessControlMatrixEntry.id).count() or 0
        ),
        "effectiveness_measures": int(
            db.query(IsmsEffectivenessMeasure.id)
            .filter(IsmsEffectivenessMeasure.framework_slug == fw)
            .count()
            or 0
        ),
        "effectiveness_metric_entries": int(
            db.query(IsmsEffectivenessMetricEntry.id)
            .join(
                IsmsEffectivenessMeasure,
                IsmsEffectivenessMeasure.id == IsmsEffectivenessMetricEntry.measure_id,
            )
            .filter(IsmsEffectivenessMeasure.framework_slug == fw)
            .count()
            or 0
        ),
        "meetings": int(db.query(IsmsMeeting.id).count() or 0),
    }
    payload: dict[str, Any] = {
        "framework": fw,
        "section": section_key or "all",
        "can_manage": can_manage_isms(db, user),
        "counts": counts,
    }

    # The overview names the assets that need attention.
    if section_key in (None, "overview") and features.enabled("assets"):
        payload["asset_attention"] = needing_attention(db, today_for_schedule())

    if wants("objectives"):
        objectives = (
            db.query(IsmsObjective)
            .options(*OBJECTIVE_LIST_LOADS)
            .order_by(IsmsObjective.updated_at.desc())
            .limit(500)
            .all()
        )
        payload["objectives"] = [
            _objective_out(db, row, fw)
            for row in with_links(db, "objective", objectives, fw)
        ]

    if wants("documents"):
        documents = (
            db.query(IsmsDocument)
            .order_by(IsmsDocument.updated_at.desc())
            .limit(500)
            .all()
        )
        payload["documents"] = [
            _document_out(db, row, fw)
            for row in with_links(db, "document", documents, fw)
        ]

    if wants("org"):
        org_nodes = (
            db.query(IsmsOrgNode)
            .options(*ORG_NODE_LIST_LOADS)
            .order_by(IsmsOrgNode.sort_order.asc(), IsmsOrgNode.name.asc())
            .limit(1000)
            .all()
        )
        payload["org_nodes"] = [
            _entity_out(db, "org_node", row, fw, reader=reader)
            for row in with_links(db, "org_node", org_nodes, fw)
        ]

    if wants("assets"):
        assets = (
            db.query(RiskAsset)
            .order_by(func.lower(RiskAsset.name).asc())
            .limit(1000)
            .all()
        )
        payload["assets"] = asset_list_out(db, assets, fw, reader=reader)

    if wants("access"):
        access_control_matrix = (
            db.query(IsmsAccessControlMatrixEntry)
            .order_by(IsmsAccessControlMatrixEntry.updated_at.desc())
            .limit(2000)
            .all()
        )
        payload["access_control_matrix"] = [
            _access_control_matrix_out(db, row, fw) for row in access_control_matrix
        ]

    if wants("effectiveness"):
        effectiveness_measures = (
            db.query(IsmsEffectivenessMeasure)
            .filter(IsmsEffectivenessMeasure.framework_slug == fw)
            .order_by(IsmsEffectivenessMeasure.updated_at.desc())
            .limit(1000)
            .all()
        )
        payload["effectiveness_measures"] = [
            _effectiveness_measure_out(db, row, fw) for row in effectiveness_measures
        ]

    if wants("meetings"):
        meetings = (
            db.query(IsmsMeeting)
            .order_by(IsmsMeeting.date.desc(), IsmsMeeting.start_time.desc())
            .limit(500)
            .all()
        )
        payload["meetings"] = [
            _meeting_out(db, row, fw, reader=reader)
            for row in with_links(db, "meeting", meetings, fw)
        ]

    hidden = {
        "objectives": "objectives",
        "documents": "documents",
        "org_nodes": "organisation",
        "assets": "assets",
        "asset_categories": "assets",
        "licenses": "assets",
        "access_control_matrix": "access_control",
        "effectiveness_measures": "effectiveness",
        "effectiveness_metric_entries": "effectiveness",
        "meetings": "meetings",
    }
    for key, feature in hidden.items():
        if not features.enabled(feature):
            payload.pop(key, None)
            payload["counts"].pop(key, None)
    return payload
