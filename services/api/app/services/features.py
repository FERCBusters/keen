"""Keen's installation features: each one, and the feature each kind of record
and each ISMS section belongs to. mosp keeps their state and settings
(``mosp.services.features``); permissions remain independently authoritative.
"""

from app.services import record_types

# Each child follows its parent, within the parent's block, as the admin
# page shows them. Keys are stable API identifiers.
DEFINITIONS = (
    ("controls", "Controls workspace", None),
    ("clauses", "Clauses workspace", None),
    ("evidence", "Evidence browsing and downloads", None),
    ("event_sampling", "Event sampling as PDF or audit evidence", "evidence"),
    ("sources", "Sources workspace", None),
    ("anomalies", "Anomaly detection", "sources"),
    ("visualisations", "Visualisations", None),
    ("map", "Map", None),
    ("explorer", "Home overview", None),
    ("risks", "Risk management", None),
    ("risk_cia", "Risk assessments", "risks"),
    ("risk_register", "Risk register", "risk_cia"),
    ("mitigator", "Mitigator", "risk_cia"),
    ("pestle", "PESTLE(E)", "risks"),
    ("isms", "ISMS", None),
    ("objectives", "Objectives", "isms"),
    ("swot", "SWOT analysis", "isms"),
    ("documents", "Policies and processes", "isms"),
    ("organisation", "Organisation", "isms"),
    ("assets", "Assets and licences", "isms"),
    ("access_control", "Access control matrix", "isms"),
    ("effectiveness", "Effectiveness measures", "isms"),
    ("quizzes", "Quizzes", "isms"),
    ("meetings", "Meetings", "isms"),
    ("people", "People and personnel assurance", "isms"),
    ("vendors", "Vendors / 3rd parties", "isms"),
    ("legal_register", "Legal register", "isms"),
    ("soa", "Statement of Applicability", "isms"),
    ("audits", "Audits", None),
    ("audit_scheduling", "Scheduled audits", "audits"),
    ("sampling", "Evidence and entity sampling into audits", "audits"),
    ("comments", "Comments", None),
    ("stories", "Stories", None),
    ("incidents", "Incidents", None),
)
KEYS = frozenset(key for key, _, _ in DEFINITIONS)
# Each name of each record type, with the feature that switches it on.
ENTITY_FEATURES = record_types.features()
SECTION_FEATURES = {
    "objectives": "objectives",
    "documents": "documents",
    "org": "organisation",
    "assets": "assets",
    "access": "access_control",
    "effectiveness": "effectiveness",
    "meetings": "meetings",
    "swot": "swot",
    "people": "people",
    "vendors": "vendors",
}
