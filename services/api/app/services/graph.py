"""Graph application operations."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Optional

from mosp.core.datetime_utils import after_inclusive_date, iso_or_none
from mosp.security.permissions import has_permission, permission_refused
from mosp.services.context import ChangeContext
from mosp.services.errors import DomainError
from mosp.services.features import state as feature_state
from sqlalchemy import false, func
from sqlalchemy.orm import Session

from app.core.cache import cached_json, user_cache_scope
from app.core.config import settings
from app.core.references import control_upstream_url as _control_upstream_url
from app.core.source_meta import apply_user_source_overrides, get_source_meta
from app.db.models import (
    ControlClauseLink,
    ControlItem,
    Event,
    FrameworkClause,
    PestleControlRelevance,
    PestleItem,
    Risk,
    RiskAsset,
    RiskAssetSubcategory,
    RiskCategory,
    RiskControlLink,
    User,
)
from app.security.diary_visibility import diary_filter_condition
from app.security.permissions import can_read_events
from app.services.control_inheritance import evidence_pairs, framework_event_ids
from app.services.event_filters import (
    EventFilters,
    event_predicates,
    run_scan,
    scan_budget,
)
from app.services.pestle import can_read_pestle, rated_links, relevance_summary
from app.services.risks import risk_method


def _event_filters(start_date: Optional[date], end_date: Optional[date]):
    filters = []
    if start_date:
        filters.append(
            Event.timestamp >= datetime.combine(start_date, datetime.min.time())
        )
    if end_date:
        filters.append(Event.timestamp < after_inclusive_date(end_date))
    return filters


# A source node can be split into the sub-elements one of these event fields
# names: the connection that collected the evidence, or the system, actor,
# action or outcome it recorded (for RSS, each feed is a system). The chosen
# field is one of these names, never a client-supplied column.
BREAKDOWN_FIELDS: dict[str, Any] = {
    "connection": Event.connection_name,
    "system": Event.system,
    "actor": Event.actor,
    "action": Event.action,
    "outcome": Event.outcome,
}
BREAKDOWN_EMPTY_LABEL = "Not recorded"


def parse_breakdown(raw: str | None) -> str | None:
    value = str(raw or "").strip().lower()
    if not value:
        return None
    if value not in BREAKDOWN_FIELDS:
        raise DomainError(
            400,
            "A source breakdown is one of " + ", ".join(BREAKDOWN_FIELDS),
        )
    return value


def _source_group_columns(breakdown: str | None) -> list:
    columns = [Event.source]
    if breakdown:
        columns.append(BREAKDOWN_FIELDS[breakdown])
    return columns


def _source_key(row: tuple, breakdown: str | None) -> tuple[str, str | None]:
    """(source, sub-element value) for a grouped row; the value is None without a breakdown."""
    source = str(row[0])
    if not breakdown:
        return source, None
    return source, str(row[1] or "").strip()


def _grouped_node_id(row: tuple, breakdown: str | None) -> str:
    source, value = _source_key(row, breakdown)
    return _source_node_id(source, breakdown, value)


def _source_node_id(source: str, breakdown: str | None, value: str | None) -> str:
    if breakdown is None:
        return f"source:{source}"
    return f"source:{source}|{breakdown}:{value or ''}"


def _source_node(
    src: str,
    total: int,
    context: ChangeContext,
    *,
    breakdown: str | None = None,
    value: str | None = None,
) -> dict[str, Any]:
    default_meta = get_source_meta(src)
    user = context.actor
    overrides = (
        getattr(user, "pref_source_colors", None) if isinstance(user, User) else None
    )
    meta = apply_user_source_overrides(default_meta, overrides)
    node = {
        "id": _source_node_id(src, breakdown, value),
        "type": "source",
        "node_kind": "source",
        "label": meta.label,
        "source": src,
        "color": meta.color,
        "mapped_events": int(total or 0),
    }
    if breakdown is not None:
        node["label"] = f"{meta.label} · {value or BREAKDOWN_EMPTY_LABEL}"
        node["breakdown"] = {"field": breakdown, "value": value or ""}
        # The Events page text filter that selects this sub-element's events.
        node["events_filter"] = (
            f"{breakdown}:equals:{value}" if value else f"{breakdown}:not_regex:."
        )
    return node


def _clause_color(ref: str | None) -> str:
    """Deterministic but reasonably strong colour for clause nodes."""
    # Bright fixed palette so the clause/control bipartite graph has the same
    # visual energy as the source/control graph.
    palette = [
        "#2563eb",
        "#16a34a",
        "#ea580c",
        "#dc2626",
        "#9333ea",
        "#0891b2",
        "#ca8a04",
        "#db2777",
        "#4f46e5",
        "#059669",
        "#f97316",
        "#0ea5e9",
    ]
    s = str(ref or "")
    h = 0
    for ch in s:
        h = (h * 33 + ord(ch)) & 0xFFFFFFFF
    return palette[h % len(palette)]


def graph_control_source(
    *,
    context: ChangeContext,
    framework: str = settings.default_framework_slug,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    scope: EventFilters | None = None,
    breakdown: str | None = None,
    within_ms: int | None = None,
    max_links: int | None = None,
    only_control: Any = None,
    guidance: bool = True,
    db: Session,
):
    """Graph for visualisation: sources × controls.

    Counts are **distinct events**. One event can map to multiple controls, so a
    count of mappings would inflate totals. With a breakdown, each source node
    is split by that event field. ``within_ms`` is how long each statement of
    the count may run; without it only a regular expression search is timed.

    ``max_links`` has the database return no more than that many source and
    control pairs, those with the most events, and the answer then says
    whether it was ``truncated``. A control's total is of the pairs returned.
    ``only_control`` keeps the pairs of that one control, so the limit is
    applied to its evidence and not to that of the controls its events share.
    Without ``guidance`` the controls are not read again for their guidance
    links, for a caller that draws controls of its own.
    """

    user = context.actor
    if user is None or not can_read_events(db, user):
        raise permission_refused("events.read")
    scope = scope or EventFilters(framework=framework)
    breakdown = parse_breakdown(breakdown)
    cache_parts = {
        "framework": framework,
        "start_date": iso_or_none(start_date),
        "end_date": iso_or_none(end_date),
        "scope": scope.cache_parts(),
        "breakdown": breakdown,
        "user": user_cache_scope(user),
        "max_links": max_links,
        "only_control": str(only_control) if only_control else None,
        "guidance": guidance,
    }

    def _load():
        event_filters = _event_filters(start_date, end_date) + event_predicates(
            scope, db
        )
        pairs = evidence_pairs(framework, db)
        group = _source_group_columns(breakdown)
        width = len(group)
        scan_budget(db, scope, within_ms=within_ms)

        # The pairs hold each (control, event) once and the grouping reads
        # only the event's own columns, so each event is one row of a group:
        # a plain count is its distinct count, without sorting every pair.
        edge_count = func.count(Event.id)
        edges = (
            db.query(
                *group,
                ControlItem.id,
                ControlItem.ref,
                ControlItem.title,
                edge_count.label("n"),
            )
            .join(pairs, pairs.c.event_id == Event.id)
            .join(ControlItem, ControlItem.id == pairs.c.control_id)
            .filter(diary_filter_condition(db, user))
            .filter(*event_filters)
            .group_by(*group, ControlItem.id, ControlItem.ref, ControlItem.title)
        )
        if only_control:
            edges = edges.filter(ControlItem.id == only_control)
        if max_links is not None:
            edges = edges.order_by(edge_count.desc(), ControlItem.id).limit(
                max_links + 1
            )
        edge_rows = run_scan(db, scope, edges.all)
        cut = max_links is not None and len(edge_rows) > max_links
        if cut:
            edge_rows = edge_rows[:max_links]

        # A source's total asks only whether each event evidences the
        # framework, so the events are found by a semi-join on the mappings
        # rather than by expanding every (control, event) pair.
        evidenced = framework_event_ids(db, framework)
        src_totals_rows = run_scan(
            db,
            scope,
            db.query(*group, func.count(Event.id).label("n"))
            .filter(Event.id.in_(evidenced) if evidenced is not None else false())
            .filter(diary_filter_condition(db, user))
            .filter(*event_filters)
            .group_by(*group)
            .all,
        )
        src_totals = {
            _grouped_node_id(row, breakdown): int(row[-1] or 0)
            for row in src_totals_rows
        }

        # A single event has exactly one source, so summing the source/control
        # edge counts per control gives exact distinct-event control totals
        # without running the same aggregate join again.
        ctrl_totals: dict[str, int] = {}
        for row in edge_rows:
            cid, n = row[width], row[-1]
            key = f"control:{cid}"
            ctrl_totals[key] = ctrl_totals.get(key, 0) + int(n or 0)

        nodes: dict[str, dict[str, Any]] = {}
        links: list[dict[str, Any]] = []
        ctrl_ids: set = set()

        for row in edge_rows:
            src, value = _source_key(row, breakdown)
            cid, cref, ctitle, n = row[width], row[width + 1], row[width + 2], row[-1]
            src_id = _source_node_id(src, breakdown, value)
            ctrl_id = f"control:{cid}"
            ctrl_ids.add(cid)

            if src_id not in nodes:
                nodes[src_id] = _source_node(
                    src,
                    src_totals.get(src_id, 0),
                    context,
                    breakdown=breakdown,
                    value=value,
                )
            if ctrl_id not in nodes:
                nodes[ctrl_id] = {
                    "id": ctrl_id,
                    "type": "control",
                    "node_kind": "control",
                    "label": cref,
                    "control_id": str(cid),
                    "ref": cref,
                    "title": ctitle,
                    "mapped_events": ctrl_totals.get(ctrl_id, 0),
                    "upstream_url": None,
                }

            links.append(
                {
                    "source": src_id,
                    "target": ctrl_id,
                    "value": int(n or 0),
                    "link_kind": "events",
                }
            )

        if ctrl_ids and guidance:
            # Each control read here gave the edge rows above their control node.
            # Only what names its guidance link is read, within the same time.
            for control in run_scan(
                db,
                scope,
                db.query(
                    ControlItem.id,
                    ControlItem.ref,
                    ControlItem.framework_slug,
                    ControlItem.meta,
                )
                .filter(ControlItem.id.in_(list(ctrl_ids)))
                .all,
            ):
                nodes[f"control:{control.id}"]["upstream_url"] = _control_upstream_url(
                    control
                )

        answer: dict[str, Any] = {
            "nodes": list(nodes.values()),
            "links": links,
            "graph_kind": "source_control_events",
        }
        if max_links is not None:
            answer["truncated"] = cut
        return answer

    return cached_json("graph:control_source", cache_parts, _load)


def graph_clause_source(
    *,
    context: ChangeContext,
    framework: str = settings.default_framework_slug,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    scope: EventFilters | None = None,
    breakdown: str | None = None,
    db: Session,
):
    """Graph for visualisation: Sources -> Clauses by mapped-event evidence.

    This is materially more expensive than the source -> control graph because it
    has to fan mapped controls out through clause applicability links. Cache it
    with the same short-lived aggregate cache used by other UI count endpoints,
    while keeping the cache scoped to the current user visibility preferences.
    """

    user = context.actor
    if user is None or not can_read_events(db, user):
        raise permission_refused("events.read")
    scope = scope or EventFilters(framework=framework)
    breakdown = parse_breakdown(breakdown)
    cache_parts = {
        "framework": framework,
        "start_date": iso_or_none(start_date),
        "end_date": iso_or_none(end_date),
        "scope": scope.cache_parts(),
        "breakdown": breakdown,
        "user": user_cache_scope(user),
    }

    def _load():
        event_filters = _event_filters(start_date, end_date) + event_predicates(
            scope, db
        )
        pairs = evidence_pairs(framework, db)
        group = _source_group_columns(breakdown)
        width = len(group)
        scan_budget(db, scope)

        edge_rows = run_scan(
            db,
            scope,
            db.query(
                *group,
                FrameworkClause.id,
                FrameworkClause.ref,
                FrameworkClause.title,
                func.count(func.distinct(Event.id)).label("n"),
            )
            .join(pairs, pairs.c.event_id == Event.id)
            .join(ControlItem, ControlItem.id == pairs.c.control_id)
            .join(
                ControlClauseLink, ControlClauseLink.control_item_id == ControlItem.id
            )
            .join(FrameworkClause, FrameworkClause.id == ControlClauseLink.clause_id)
            .filter(FrameworkClause.framework_slug == framework)
            .filter(diary_filter_condition(db, user))
            .filter(*event_filters)
            .group_by(
                *group,
                FrameworkClause.id,
                FrameworkClause.ref,
                FrameworkClause.title,
            )
            .all,
        )

        src_totals_rows = run_scan(
            db,
            scope,
            db.query(*group, func.count(func.distinct(Event.id)).label("n"))
            .join(pairs, pairs.c.event_id == Event.id)
            .join(ControlItem, ControlItem.id == pairs.c.control_id)
            .join(
                ControlClauseLink, ControlClauseLink.control_item_id == ControlItem.id
            )
            .join(FrameworkClause, FrameworkClause.id == ControlClauseLink.clause_id)
            .filter(FrameworkClause.framework_slug == framework)
            .filter(diary_filter_condition(db, user))
            .filter(*event_filters)
            .group_by(*group)
            .all,
        )
        src_totals = {
            _grouped_node_id(row, breakdown): int(row[-1] or 0)
            for row in src_totals_rows
        }

        # A single event has exactly one source, so summing the source/clause
        # edge counts per clause gives the same distinct-event clause totals
        # without running the heavy Event -> Mapping -> Control -> Clause join
        # a third time.
        clause_totals: dict[str, int] = {}
        for row in edge_rows:
            clause_id, n = row[width], row[-1]
            key = f"clause:{clause_id}"
            clause_totals[key] = clause_totals.get(key, 0) + int(n or 0)

        nodes: dict[str, dict[str, Any]] = {}
        links: list[dict[str, Any]] = []

        for row in edge_rows:
            src, value = _source_key(row, breakdown)
            clause_id, cref, ctitle, n = (
                row[width],
                row[width + 1],
                row[width + 2],
                row[-1],
            )
            src_id = _source_node_id(src, breakdown, value)
            clause_node_id = f"clause:{clause_id}"
            if src_id not in nodes:
                nodes[src_id] = _source_node(
                    src,
                    src_totals.get(src_id, 0),
                    context,
                    breakdown=breakdown,
                    value=value,
                )
            if clause_node_id not in nodes:
                nodes[clause_node_id] = {
                    "id": clause_node_id,
                    "type": "control",
                    "node_kind": "clause",
                    "label": cref,
                    "clause_id": str(clause_id),
                    "control_id": str(clause_id),
                    "ref": cref,
                    "title": ctitle,
                    "color": _clause_color(cref),
                    "mapped_events": clause_totals.get(clause_node_id, 0),
                }
            links.append(
                {
                    "source": src_id,
                    "target": clause_node_id,
                    "value": int(n or 0),
                    "link_kind": "events",
                }
            )

        return {
            "nodes": list(nodes.values()),
            "links": links,
            "graph_kind": "source_clause_events",
        }

    return cached_json("graph:clause_source", cache_parts, _load)


def graph_clause_control(
    *, framework: str = settings.default_framework_slug, db: Session
):
    """Static relationship graph: Clauses -> Controls."""

    cache_parts = {"framework": framework}

    def _load():
        rows = (
            db.query(FrameworkClause, ControlItem, ControlClauseLink.applicability)
            .join(ControlClauseLink, ControlClauseLink.clause_id == FrameworkClause.id)
            .join(ControlItem, ControlItem.id == ControlClauseLink.control_item_id)
            .filter(FrameworkClause.framework_slug == framework)
            .filter(ControlItem.framework_slug == framework)
            .all()
        )

        nodes: dict[str, dict[str, Any]] = {}
        links: list[dict[str, Any]] = []
        clause_counts: dict[str, int] = {}
        control_counts: dict[str, int] = {}

        for clause, control, applicability in rows:
            clause_id = f"clause:{clause.id}"
            control_id = f"control:{control.id}"
            clause_counts[clause_id] = clause_counts.get(clause_id, 0) + 1
            control_counts[control_id] = control_counts.get(control_id, 0) + 1
            if clause_id not in nodes:
                nodes[clause_id] = {
                    "id": clause_id,
                    "type": "source",
                    "node_kind": "clause",
                    "label": clause.ref,
                    "source": f"clause:{clause.id}",
                    "clause_id": str(clause.id),
                    "ref": clause.ref,
                    "title": clause.title,
                    "color": _clause_color(clause.ref),
                }
            if control_id not in nodes:
                nodes[control_id] = {
                    "id": control_id,
                    "type": "control",
                    "node_kind": "control",
                    "label": control.ref,
                    "control_id": str(control.id),
                    "ref": control.ref,
                    "title": control.title,
                    "in_scope": control.in_scope,
                    "upstream_url": _control_upstream_url(control),
                }
            links.append(
                {
                    "source": clause_id,
                    "target": control_id,
                    "value": 1,
                    "applicability": applicability,
                    "link_kind": "relationship",
                }
            )

        for nid, n in nodes.items():
            if n.get("node_kind") == "clause":
                n["mapped_events"] = clause_counts.get(nid, 0)
                n["link_count"] = clause_counts.get(nid, 0)
            else:  # The graph's other nodes are its controls.
                n["mapped_events"] = control_counts.get(nid, 0)
                n["link_count"] = control_counts.get(nid, 0)

        return {
            "nodes": list(nodes.values()),
            "links": links,
            "graph_kind": "clause_control_relationship",
        }

    return cached_json("graph:clause_control", cache_parts, _load)


def graph_risk_control(
    *,
    context: ChangeContext,
    framework: str = settings.default_framework_slug,
    db: Session,
):
    """Static relationship graph: Risks -> Controls for the selected framework.

    Risks are global, but their mitigating-control assignments are scoped by
    framework_slug, because a DVSTF control set and an iso_27001_2022 control set
    are different catalogues even when the underlying risk is the same.

    Every kind of risk is on the left: simple and CIA register risks, each
    with its ``method``, and the framework's PESTLE(E) items for a reader who
    may see them. A register risk's links carry its scores; an item's carry
    the relevance it was given for the control.
    """

    user = context.actor
    if not (
        has_permission(db, user, "risk.manage") or has_permission(db, user, "risk.read")
    ):
        raise permission_refused("risk.read")

    with_pestle_items = feature_state(db).enabled("pestle") and can_read_pestle(
        db, user
    )
    cache_parts = {"framework": framework, "pestle_items": with_pestle_items}

    def _load():
        rows = (
            db.query(Risk, RiskAsset, RiskCategory, RiskAssetSubcategory, ControlItem)
            .join(RiskAsset, RiskAsset.id == Risk.asset_id)
            .join(RiskCategory, RiskCategory.id == RiskAsset.category_id)
            .join(
                RiskAssetSubcategory,
                RiskAssetSubcategory.id == RiskAsset.subcategory_id,
            )
            .join(RiskControlLink, RiskControlLink.risk_id == Risk.id)
            .join(ControlItem, ControlItem.id == RiskControlLink.control_item_id)
            .filter(RiskControlLink.framework_slug == framework)
            .filter(ControlItem.framework_slug == framework)
            .all()
        )

        nodes: dict[str, dict[str, Any]] = {}
        links: list[dict[str, Any]] = []
        risk_counts: dict[str, int] = {}
        control_counts: dict[str, int] = {}

        def risk_colour(risk_id: str) -> str:
            """Use a source-like categorical palette for risk nodes.

            Risk score is already represented by edge/cell weight and labels;
            using red/amber severity colours made the D3 risk visuals look
            brown/maroon and visually inconsistent with Sources × Controls.
            Keep risk colours deterministic per risk, but restrict the palette
            to the blue/purple/teal family used elsewhere in Keen visuals.
            """

            palette = [
                "#2563eb",  # blue
                "#7c3aed",  # purple
                "#0891b2",  # cyan
                "#0f766e",  # teal
                "#4f46e5",  # indigo
                "#0284c7",  # sky
                "#059669",  # emerald
                "#9333ea",  # violet
                "#0d9488",  # teal
                "#4338ca",  # indigo
            ]
            h = 0
            for ch in str(risk_id or ""):
                h = (h * 33 + ord(ch)) & 0xFFFFFFFF
            return palette[h % len(palette)]

        def add_control(control: ControlItem) -> None:
            nodes.setdefault(
                f"control:{control.id}",
                {
                    "id": f"control:{control.id}",
                    "type": "control",
                    "node_kind": "control",
                    "label": control.ref,
                    "control_id": str(control.id),
                    "ref": control.ref,
                    "title": control.title,
                    "in_scope": control.in_scope,
                    "upstream_url": _control_upstream_url(control),
                },
            )

        for risk, asset, category, subcategory, control in rows:
            risk_id = f"risk:{risk.id}"
            control_id = f"control:{control.id}"
            value = max(1, int(risk.risk_score or 0))
            risk_counts[risk_id] = risk_counts.get(risk_id, 0) + 1
            control_counts[control_id] = control_counts.get(control_id, 0) + 1
            if risk_id not in nodes:
                threat_label = (risk.threat_summary or "").strip()
                label = (
                    asset.name if not threat_label else f"{asset.name} - {threat_label}"
                )
                nodes[risk_id] = {
                    "id": risk_id,
                    "type": "source",
                    "node_kind": "risk",
                    "label": label,
                    "risk_id": str(risk.id),
                    "source": f"risk:{risk.id}",
                    "asset": asset.name,
                    "asset_id": str(asset.id),
                    "threat_summary": risk.threat_summary or "",
                    "category": category.name if category else None,
                    "subcategory": subcategory.name if subcategory else None,
                    "method": risk_method(risk),
                    "risk_types": list(risk.risk_types or []),
                    "risk_score": int(risk.risk_score or 0),
                    "residual_risk_score": int(risk.residual_risk_score or 0),
                    "mapped_events": value,
                    "link_count": 0,
                    "color": risk_colour(str(risk.id)),
                }
            add_control(control)
            links.append(
                {
                    "source": risk_id,
                    "target": control_id,
                    "value": value,
                    "risk_score": int(risk.risk_score or 0),
                    "residual_risk_score": int(risk.residual_risk_score or 0),
                    "link_kind": "relationship",
                }
            )

        pestle_links = (
            db.query(PestleControlRelevance)
            .join(PestleItem, PestleItem.id == PestleControlRelevance.pestle_item_id)
            .join(ControlItem, ControlItem.id == PestleControlRelevance.control_item_id)
            .filter(PestleItem.framework_slug == framework)
            .filter(ControlItem.framework_slug == framework)
            .all()
            if with_pestle_items
            else []
        )
        for link in rated_links(pestle_links):
            item = link.pestle_item
            pestle_id = f"pestle:{item.id}"
            control_id = f"control:{link.control_item_id}"
            risk_counts[pestle_id] = risk_counts.get(pestle_id, 0) + 1
            control_counts[control_id] = control_counts.get(control_id, 0) + 1
            if pestle_id not in nodes:
                nodes[pestle_id] = {
                    "id": pestle_id,
                    "type": "source",
                    "node_kind": "risk",
                    "method": "pestle",
                    "label": item.item or "",
                    "pestle_item_id": str(item.id),
                    "source": pestle_id,
                    "pestle_type": item.type,
                    "lens": item.lens,
                    "overall_relevance": relevance_summary(item.overall_relevance),
                    "risk_types": [],
                    "mapped_events": 0,
                    "link_count": 0,
                    "color": risk_colour(str(item.id)),
                }
            add_control(link.control)
            links.append(
                {
                    "source": pestle_id,
                    "target": control_id,
                    "value": 1,
                    "relevance": relevance_summary(link.relevance),
                    "link_kind": "relationship",
                }
            )

        for nid, node in nodes.items():
            if node.get("node_kind") == "risk":
                node["link_count"] = risk_counts.get(nid, 0)
                # For the UI distribution sidebar, this is a relationship count:
                # how many controls are mapped to the risk. Keep risk_score as its
                # own field for weighting graph edges/heatmap cells.
                node["mapped_events"] = risk_counts.get(nid, 0)
            else:  # The graph's other nodes are its controls.
                node["link_count"] = control_counts.get(nid, 0)
                node["mapped_events"] = control_counts.get(nid, 0)

        return {
            "nodes": list(nodes.values()),
            "links": links,
            "graph_kind": "risk_control_relationship",
            "includes_pestle_items": with_pestle_items,
        }

    return cached_json("graph:risk_control", cache_parts, _load)
