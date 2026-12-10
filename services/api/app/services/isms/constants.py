"""ISMS constants domain operations."""

from __future__ import annotations

from app.services.record_types import BY_KEY

ISMS_MANAGE_PERMISSION = "isms.manage"


RISK_READ_PERMISSION = "risk.read"


RISK_MANAGE_PERMISSION = "risk.manage"


DOCUMENT_TYPES = {
    "policy",
    "process",
    "procedure",
    "standard",
    "guideline",
    "record",
    "other",
}


OBJECTIVE_STATUSES = {
    "defined",
    "planned",
    "under_review",
    "not_started",
    "in_progress",
    "completed",
    "deferred",
    "superseded",
}


APP_SOURCE_TYPES = {"document", "person", "asset", "org_node"}


MEETING_LINK_TYPES = {"isms_document", "external_url"}


EFFECTIVENESS_THRESHOLD_OPERATORS = {"", "lt", "lte", "eq", "gte", "gt"}


EFFECTIVENESS_METRIC_OTHER_SOURCE_TYPE = "other"


ISMS_SECTION_ALIASES = {
    "overview": "overview",
    "summary": "overview",
    "objective": "objectives",
    "objectives": "objectives",
    "document": "documents",
    "documents": "documents",
    "policies": "documents",
    "policy": "documents",
    "processes": "documents",
    "org": "org",
    "org_node": "org",
    "org_nodes": "org",
    "org-nodes": "org",
    "organisation": "org",
    "organization": "org",
    "assets": "assets",
    "asset": "assets",
    "access": "access",
    "accesscontrol": "access",
    "access_control": "access",
    "access-control": "access",
    "access_control_matrix": "access",
    "access-control-matrix": "access",
    "effectiveness": "effectiveness",
    "effectiveness_measure": "effectiveness",
    "effectiveness-measure": "effectiveness",
    "effectiveness_measures": "effectiveness",
    "effectiveness-measures": "effectiveness",
    "metrics": "effectiveness",
    "meetings": "meetings",
    "meeting": "meetings",
    "soa": "soa",
}


# The ISMS records framework controls and clauses link to, by the name the
# links store, with each one's model and the name its changelog stores.
ENTITY_TYPES = {
    key: (BY_KEY[key].model, BY_KEY[key].entity_type)
    for key in (
        "swot",
        "objective",
        "document",
        "org_node",
        "asset",
        "license",
        "access_control_matrix",
        "meeting",
        "legal_item",
        "effectiveness_measure",
        "effectiveness_metric",
    )
}
