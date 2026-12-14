"""Soa application operations."""

from __future__ import annotations

from typing import Any

from mosp.services.features import state
from sqlalchemy import exists, or_
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.references import CONTROL_JUSTIFICATIONS
from app.core.references import ref_sort_key as _ref_sort_key
from app.db.models import (
    ControlClauseLink,
    ControlItem,
    FrameworkClause,
    IsmsDocument,
    IsmsEffectivenessMeasure,
    IsmsEntityClauseLink,
    IsmsEntityControlLink,
    IsmsMeeting,
    IsmsObjective,
    IsmsOrgNode,
    IsmsSwot,
    PestleItem,
    Risk,
    RiskAsset,
    RiskAssetSubcategory,
    RiskCategory,
)
from app.services.affected import affected_list
from app.services.clauses import clause_with_evidence
from app.services.control_refs import (
    clause_summary,
    control_reference,
    control_summary,
)
from app.services.disclosure import Reader, plan, shown
from app.services.isms.access import can_read_isms
from app.services.isms.legal_register import mapped_count as legal_mapped_count
from app.services.isms.legal_register import mapped_items as legal_mapped_items
from app.services.isms.serializers import (
    OBJECTIVE_LIST_LOADS,
    ORG_NODE_LIST_LOADS,
    _attach_links,
    _document_out,
    _effectiveness_measure_out,
    _entity_out,
    _meeting_out,
    _objective_out,
    asset_list_out,
    with_links,
)
from app.services.isms.swot import summary as swot_summary
from app.services.pestle import can_read_pestle, rated_links, relevance_summary
from app.services.risks import (
    can_read_risks,
    load_risk_references,
    risk_links,
    risk_method,
    risk_owner_out,
)

# A PESTLE(E) item as the Statement of Applicability lists it; who and what it
# affects are ISMS register records.
PESTLE_SUMMARY_PLAN = plan(
    "PESTLE(E) item in the Statement of Applicability",
    kind="pestle_item",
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
    ),
    carries={"affected": ("person", "vendor", "asset")},
)


def _pestle_summary(item: PestleItem, *, reader: Reader) -> dict[str, Any]:
    clause_links = sorted(
        rated_links(item.clause_links),
        key=lambda link: (
            int(link.clause.sort_order or 0),
            _ref_sort_key(link.clause.ref),
        ),
    )
    out = {
        "id": str(item.id),
        "framework": item.framework_slug,
        "type": item.type,
        "lens": item.lens,
        "item": item.item or "",
        "overall_relevance": relevance_summary(item.overall_relevance),
        "rationale": item.rationale or "",
        "clauses": [
            {
                "clause": clause_with_evidence(link.clause),
                "relevance": relevance_summary(link.relevance),
            }
            for link in clause_links
        ],
        "controls": [
            {
                "control": control_reference(link.control),
                "relevance": relevance_summary(link.relevance),
            }
            for link in sorted(
                rated_links(item.control_links),
                key=lambda link: (link.control.type, _ref_sort_key(link.control.ref)),
            )
        ],
        "affected": affected_list(list(item.affected_links), reader=reader),
    }
    return shown(PESTLE_SUMMARY_PLAN, out, reader)


def _risk_summary(risk: Risk, links: tuple[list, list]) -> dict[str, Any]:
    """A risk as the statement lists it, with its controls and clauses as
    ``risk_links`` read them for every risk at once."""
    asset = risk.asset
    category = asset.category if asset else None
    subcategory = asset.subcategory if asset else None
    return {
        "id": str(risk.id),
        "asset": asset.name if asset else "",
        "asset_id": str(asset.id) if asset else None,
        "category": {
            "id": str(category.id) if category else None,
            "name": category.name if category else None,
        },
        "subcategory": {
            "id": str(subcategory.id) if subcategory else None,
            "name": subcategory.name if subcategory else None,
        },
        "method": risk_method(risk),
        "risk_types": list(risk.risk_types or []),
        "risk_owner": risk_owner_out(risk),
        "threat_summary": risk.threat_summary or "",
        "risk_score": int(risk.risk_score or 0),
        "residual_risk_score": int(risk.residual_risk_score or 0),
        "controls": [control_reference(c) for c in links[0]],
        "clauses": [clause_summary(c) for c in links[1]],
    }


def statement_of_applicability(
    *, framework: str = settings.default_framework_slug, user, db: Session
):
    fw = (framework or settings.default_framework_slug or "").strip()

    controls = db.query(ControlItem).filter(ControlItem.framework_slug == fw).all()
    controls.sort(key=lambda c: (c.type, _ref_sort_key(c.ref)))

    clauses = (
        db.query(FrameworkClause).filter(FrameworkClause.framework_slug == fw).all()
    )
    clauses.sort(key=lambda c: (int(c.sort_order or 0), _ref_sort_key(c.ref)))

    clause_links = (
        db.query(ControlClauseLink)
        .join(ControlItem, ControlItem.id == ControlClauseLink.control_item_id)
        .join(FrameworkClause, FrameworkClause.id == ControlClauseLink.clause_id)
        .filter(ControlItem.framework_slug == fw, FrameworkClause.framework_slug == fw)
        .all()
    )

    control_clause_map: dict[str, dict[str, str]] = {}
    clause_control_map: dict[str, dict[str, str]] = {}
    for link in clause_links:
        control_id = str(link.control_item_id)
        clause_id = str(link.clause_id)
        control_clause_map.setdefault(control_id, {})[clause_id] = link.applicability
        clause_control_map.setdefault(clause_id, {})[control_id] = link.applicability

    control_rows = []
    for control in controls:
        row = control_summary(control)
        row["clauses"] = control_clause_map.get(str(control.id), {})
        control_rows.append(row)

    clause_rows = []
    for clause in clauses:
        row = clause_with_evidence(clause)
        row["controls"] = clause_control_map.get(str(clause.id), {})
        clause_rows.append(row)

    can_view_risks = can_read_risks(db, user)
    can_view_pestle = can_read_pestle(db, user)
    can_view_isms = can_read_isms(db, user)
    reader = Reader(db, user)
    risk_rows: list[dict[str, Any]] = []
    if can_view_risks:
        risks = (
            db.query(Risk)
            .join(RiskAsset, RiskAsset.id == Risk.asset_id)
            .join(RiskCategory, RiskCategory.id == RiskAsset.category_id)
            .join(
                RiskAssetSubcategory,
                RiskAssetSubcategory.id == RiskAsset.subcategory_id,
            )
            .order_by(
                Risk.risk_score.desc(),
                RiskAsset.name.asc(),
                Risk.threat_summary.asc(),
                Risk.updated_at.desc(),
            )
            .all()
        )
        # What each risk names, and its links, read for every risk at once.
        named = load_risk_references(db, risks)
        links = risk_links(db, [risk.id for risk in risks], fw)
        risk_rows = [_risk_summary(risk, links[risk.id]) for risk in risks]
        del named

    pestle_rows: list[dict[str, Any]] = []
    if can_view_pestle:
        pestle_items = (
            db.query(PestleItem)
            .filter(PestleItem.framework_slug == fw)
            .order_by(
                PestleItem.type.asc(),
                PestleItem.lens.asc(),
                PestleItem.updated_at.desc(),
            )
            .all()
        )
        pestle_rows = [_pestle_summary(item, reader=reader) for item in pestle_items]

    can_view_swot = can_view_isms and state(db).enabled("swot")
    swot_rows = []
    if can_view_swot:
        # Each item's links looked up by its key, never a scan of all links
        # for every item (an IN under OR does not become a join).
        mapped = [
            exists().where(
                model.entity_type == "swot",
                model.entity_id == IsmsSwot.id,
                model.framework_slug == fw,
            )
            for model in (IsmsEntityControlLink, IsmsEntityClauseLink)
        ]
        rows = (
            db.query(IsmsSwot)
            .filter(or_(*mapped))
            .order_by(IsmsSwot.significance.desc(), IsmsSwot.title, IsmsSwot.id)
            .limit(500)
            .all()
        )
        swot_rows = [
            _attach_links(db, swot_summary(row), "swot", row.id, fw, True)
            for row in with_links(db, "swot", rows, fw)
        ]

    can_view_legal = can_view_isms and state(db).enabled("legal_register")
    legal_items = legal_mapped_count(db, fw) if can_view_legal else 0
    legal_rows = legal_mapped_items(db, fw) if can_view_legal else []

    isms_objectives: list[dict[str, Any]] = []
    isms_documents: list[dict[str, Any]] = []
    isms_org_nodes: list[dict[str, Any]] = []
    isms_assets: list[dict[str, Any]] = []
    isms_effectiveness_measures: list[dict[str, Any]] = []
    isms_meetings: list[dict[str, Any]] = []
    if can_view_isms:
        objectives = (
            db.query(IsmsObjective)
            .options(*OBJECTIVE_LIST_LOADS)
            .order_by(IsmsObjective.updated_at.desc())
            .limit(500)
            .all()
        )
        isms_objectives = [
            _objective_out(db, row, fw)
            for row in with_links(db, "objective", objectives, fw)
        ]
        documents = (
            db.query(IsmsDocument).order_by(IsmsDocument.updated_at.desc()).limit(500)
        )
        isms_documents = [
            _document_out(db, row, fw)
            for row in with_links(db, "document", documents, fw)
        ]
        org_nodes = (
            db.query(IsmsOrgNode)
            .options(*ORG_NODE_LIST_LOADS)
            .order_by(IsmsOrgNode.sort_order.asc(), IsmsOrgNode.name.asc())
            .limit(1000)
        )
        isms_org_nodes = [
            _entity_out(db, "org_node", row, fw, reader=reader)
            for row in with_links(db, "org_node", org_nodes, fw)
        ]
        isms_assets = asset_list_out(
            db,
            db.query(RiskAsset).order_by(RiskAsset.name.asc()).limit(1000).all(),
            fw,
            reader=reader,
        )
        isms_effectiveness_measures = [
            _effectiveness_measure_out(db, row, fw, include_entries=False)
            for row in db.query(IsmsEffectivenessMeasure)
            .filter(IsmsEffectivenessMeasure.framework_slug == fw)
            .order_by(IsmsEffectivenessMeasure.updated_at.desc())
            .limit(1000)
            .all()
        ]
        meetings = (
            db.query(IsmsMeeting)
            .order_by(IsmsMeeting.date.desc(), IsmsMeeting.start_time.desc())
            .limit(500)
        )
        isms_meetings = [
            _meeting_out(db, row, fw, reader=reader)
            for row in with_links(db, "meeting", meetings, fw)
        ]

    return {
        "framework": fw,
        "justification_options": list(CONTROL_JUSTIFICATIONS),
        "can_view_risks": can_view_risks,
        "can_view_pestle": can_view_pestle,
        "can_view_isms": can_view_isms,
        "can_view_swot": can_view_swot,
        "can_view_legal_register": can_view_legal,
        "swot_items": swot_rows,
        "legal_items": legal_rows,
        "counts": {
            "swot": len(swot_rows),
            "legal_items": legal_items,
            "controls": len(control_rows),
            "clauses": len(clause_rows),
            "risks": len(risk_rows),
            "pestle": len(pestle_rows),
            "isms_objectives": len(isms_objectives),
            "isms_documents": len(isms_documents),
            "isms_org_nodes": len(isms_org_nodes),
            "isms_assets": len(isms_assets),
            "isms_effectiveness_measures": len(isms_effectiveness_measures),
            "isms_meetings": len(isms_meetings),
        },
        "controls": control_rows,
        "clauses": clause_rows,
        "risks": risk_rows,
        "pestle_items": pestle_rows,
        "isms_objectives": isms_objectives,
        "isms_documents": isms_documents,
        "isms_org_nodes": isms_org_nodes,
        "isms_assets": isms_assets,
        "isms_effectiveness_measures": isms_effectiveness_measures,
        "isms_meetings": isms_meetings,
    }
