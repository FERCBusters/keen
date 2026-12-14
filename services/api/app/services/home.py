"""Home application operations."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from mosp.security.permissions import has_permission
from mosp.security.roles import attach_effective_role
from mosp.services.context import ChangeContext
from mosp.services.features import state
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.models import (
    Anomaly,
    Audit,
    ControlItem,
    FrameworkClause,
    IntegrationCollector,
    IsmsEffectivenessMeasure,
    IsmsEffectivenessMetricEntry,
)
from app.services import record_types
from app.services.anomalies import access as anomaly_access
from app.services.anomalies import records as anomaly_records
from app.services.control_evidence_stats import get_control_evidence_stats_by_id
from app.services.control_inheritance import (
    evidenced_control_ids,
    has_inherited_evidence,
)
from app.services.isms.metric_values import threshold_status
from app.services.rule_suggestions import suggestion_summary
from app.services.stats import stats_event_counts


def outside_threshold(value, target, comparison, unit, target_unit):
    return threshold_status(value, target, comparison, unit, target_unit) == "outside"


def _anomaly_detail(row: Anomaly) -> str:
    """An open anomaly's line under Needs attention: ongoing, with when it was
    detected, or awaiting review, with when its change ended."""
    direction = "spike" if row.direction == "spike" else "drop"
    if anomaly_records.state(row.status, row.ended_at is not None) == "ongoing":
        return f"Ongoing anomaly · {direction} detected {row.detected_at:%Y-%m-%d %H:%M} UTC"
    return (
        f"Anomaly awaiting review · {direction} ended {row.ended_at:%Y-%m-%d %H:%M} UTC"
    )


def home_overview(
    *,
    context: ChangeContext,
    framework: str = settings.default_framework_slug,
    db: Session,
    user,
):
    admin = attach_effective_role(db, user) == "admin"

    def permitted(code):
        return admin or has_permission(db, user, code)

    risk = permitted("risk.read") or permitted("risk.manage")
    isms = risk or permitted("isms.read") or permitted("isms.manage")
    audit = (
        permitted("audits.read")
        or permitted("audits.manage")
        or permitted("audits.admin")
    )
    events = permitted("events.read")

    features = state(db)
    risk = risk and features.enabled("risk_cia")
    isms = isms and features.enabled("effectiveness")
    audit = audit and features.enabled("audits")
    events = events and features.enabled("evidence")
    controls = (
        db.query(ControlItem)
        .filter(ControlItem.framework_slug == framework, ControlItem.type != "clause")
        .all()
    )
    clauses = (
        db.query(func.count(FrameworkClause.id))
        .filter(FrameworkClause.framework_slug == framework)
        .scalar()
    )
    result: dict[str, Any] = {
        "framework": framework,
        "control_count": len(controls),
        "clause_count": int(clauses or 0),
        "coverage": None,
        "events": None,
        "attention": [],
        "checked_at": datetime.now(timezone.utc).isoformat(),
    }
    if events:
        inherited = has_inherited_evidence(db, framework)
        if inherited:
            supported = evidenced_control_ids(db, framework)
        else:
            evidence_stats = get_control_evidence_stats_by_id(db, framework)
            supported = {
                key
                for key, value in evidence_stats.items()
                if value.get("evidence_count", 0) > 0
            }
        scoped = [c for c in controls if c.in_scope]
        covered = sum(c.id in supported for c in scoped)
        result["coverage"] = {
            "in_scope": len(scoped),
            "with_evidence": covered,
            "without_evidence": len(scoped) - covered,
        }
        # Only the event counters are shown; the control coverage above is
        # this overview's own, so the full summary is not computed.
        result["events"] = stats_event_counts(
            context=context, framework=framework, db=db, inherited=inherited
        )
        for c in sorted(
            (c for c in scoped if c.id not in supported), key=lambda c: c.ref
        )[:5]:
            result["attention"].append(
                {
                    "kind": "gap",
                    "label": f"{c.ref} {c.title}",
                    "detail": "In-scope control without evidence",
                    "href": record_types.page("control", c.id),
                }
            )
    if audit:
        overdue = db.query(Audit).filter(
            Audit.framework_slug == framework,
            Audit.status.in_(["open", "in_progress"]),
            Audit.end_date < datetime.now(timezone.utc).date(),
        )
        result["overdue_audits"] = overdue.count()
        for row in overdue.order_by(Audit.end_date, Audit.id).limit(5):
            result["attention"].append(
                {
                    "kind": "audit",
                    "label": row.title,
                    "detail": f"Audit end date passed · {row.end_date}",
                    "href": record_types.page("audit", row.id),
                }
            )
    if isms:
        # One latest entry per measure; avoid loading complete metric histories.
        ranked = (
            db.query(
                IsmsEffectivenessMetricEntry.measure_id.label("measure_id"),
                IsmsEffectivenessMetricEntry.metric_value.label("value"),
                IsmsEffectivenessMetricEntry.metric_unit.label("unit"),
                func.row_number()
                .over(
                    partition_by=IsmsEffectivenessMetricEntry.measure_id,
                    order_by=(
                        IsmsEffectivenessMetricEntry.recorded_at.desc(),
                        IsmsEffectivenessMetricEntry.created_at.desc(),
                        IsmsEffectivenessMetricEntry.id.desc(),
                    ),
                )
                .label("rank"),
            )
            .join(
                IsmsEffectivenessMeasure,
                IsmsEffectivenessMeasure.id == IsmsEffectivenessMetricEntry.measure_id,
            )
            .filter(IsmsEffectivenessMeasure.framework_slug == framework)
            .subquery()
        )
        rows = (
            db.query(IsmsEffectivenessMeasure, ranked.c.value, ranked.c.unit)
            .join(ranked, ranked.c.measure_id == IsmsEffectivenessMeasure.id)
            .filter(ranked.c.rank == 1)
            .order_by(IsmsEffectivenessMeasure.summary)
            .all()
        )
        failures = [
            (m, v, u)
            for m, v, u in rows
            if outside_threshold(
                v, m.target_value, m.threshold_operator, u or "", m.target_unit or ""
            )
        ]
        result["measures_outside_threshold"] = len(failures)
        for m, v, u in failures[:5]:
            result["attention"].append(
                {
                    "kind": "measure",
                    "label": m.summary or "Effectiveness measure",
                    "detail": f"Latest value {v:g} {u} is outside its threshold",
                    "href": record_types.page("effectiveness_measure", m.id),
                }
            )
    if features.enabled("anomalies") and anomaly_access.can_read(db, user):
        opened = db.query(Anomaly).filter(Anomaly.status == "open")
        result["open_anomalies"] = opened.count()
        rows = opened.order_by(Anomaly.detected_at.desc(), Anomaly.id).limit(5).all()
        members = anomaly_records.members_of(db, [row.id for row in rows])
        # Before the other checks: each is a change still waiting for a decision.
        result["attention"][0:0] = [
            {
                "kind": "anomaly",
                "label": anomaly_records.title(row, members[row.id]),
                "detail": _anomaly_detail(row),
                "href": record_types.page("anomaly", row.id),
            }
            for row in rows
        ]
    if admin:
        failed = db.query(IntegrationCollector).filter(
            IntegrationCollector.enabled.is_(True), IntegrationCollector.failures > 0
        )
        result["collectors_with_failures"] = failed.count()
        for collector in failed.order_by(IntegrationCollector.name).limit(5):
            result["attention"].append(
                {
                    "kind": "collection",
                    "label": collector.name,
                    "detail": f"API collector · {collector.failures} consecutive failures · installation-wide",
                    "href": "/admin.html#integrations",
                }
            )
        suggested = suggestion_summary(db=db)
        count = suggested["open_count"]
        result["suggested_rules"] = count
        if count:
            # First, so it follows the unmapped events the page lists above it.
            result["attention"].insert(
                0,
                {
                    "kind": "rule_suggestion",
                    "label": f"{count} suggested mapping rule{'' if count == 1 else 's'}",
                    "detail": (
                        "Proposed from unmapped events for "
                        f"{suggested['framework_name']} · review before mapping"
                    ),
                    "href": "/admin.html#rule-suggestions",
                },
            )
    return result
