"""The kinds of record Keen keeps, named once.

Each record type has two names. ``key`` is the name record links, stories,
the Map, relationships and the inbox use (``effectiveness_measure``).
``entity_type`` is the name changelogs, comment threads and audit samples
store (``isms_effectiveness_measure``); for most records the two are the same.
Both are stored in the database, so each record type keeps both, and
``record_type`` finds a record type by either.

A record type also names its model, the feature that switches it on, how Keen
names one record and a list of them, and the page that shows one. Every map
of record types to features, labels or pages is read from here:
``tests/test_record_types.py`` refuses a record page written anywhere else.
Text Keen stores in evidence keeps its own wording, since a stored entry is
compared with what Keen would write now (``isms/link_diary.py``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.core.config import settings
from app.db.models import (
    Anomaly,
    Audit,
    BookStackSectionEvidence,
    ControlItem,
    Event,
    FrameworkClause,
    Incident,
    IsmsAccessControlMatrixEntry,
    IsmsDocument,
    IsmsEffectivenessMeasure,
    IsmsEffectivenessMetricEntry,
    IsmsLegalItem,
    IsmsLicense,
    IsmsMeeting,
    IsmsObjective,
    IsmsOrgNode,
    IsmsPerson,
    IsmsSwot,
    IsmsVendor,
    PestleItem,
    Quiz,
    QuizRound,
    Risk,
    RiskAsset,
    Story,
)


@dataclass(frozen=True)
class RecordType:
    key: str
    entity_type: str
    model: type[Any]
    feature: str
    label: str
    plural: str
    # The page that shows one record, with {id} for its identifier; None for
    # a record shown only within another page or download.
    page: str | None

    def page_for(self, record_id: Any) -> str:
        """The record's page. Organisation chart nodes open the chart."""
        if self.page is None:
            raise ValueError(f"{self.key} records have no page")
        return self.page.format(id=record_id)


def _isms(key: str, *rest: Any) -> RecordType:
    return RecordType(key, f"isms_{key}", *rest)


def _same(key: str, *rest: Any) -> RecordType:
    return RecordType(key, key, *rest)


TYPES: tuple[RecordType, ...] = (
    _same(
        "control",
        ControlItem,
        "controls",
        "Control",
        "Controls",
        "/control.html?id={id}",
    ),
    _same(
        "clause",
        FrameworkClause,
        "clauses",
        "Clause",
        "Clauses",
        "/clause.html?id={id}",
    ),
    _same("event", Event, "evidence", "Event", "Events", "/event.html?id={id}"),
    _same("risk", Risk, "risk_cia", "Risk", "Risks", "/risk.html?id={id}"),
    _same(
        "pestle_item",
        PestleItem,
        "pestle",
        "PESTLE(E) item",
        "PESTLE(E) items",
        "/pestle_item.html?id={id}",
    ),
    _isms(
        "document",
        IsmsDocument,
        "documents",
        "Policy or process",
        "Policies and processes",
        "/isms-document.html?id={id}",
    ),
    _same(
        "bookstack_section",
        BookStackSectionEvidence,
        "documents",
        "BookStack policy snapshot",
        "BookStack policy snapshots",
        None,
    ),
    _isms(
        "objective",
        IsmsObjective,
        "objectives",
        "Objective",
        "Objectives",
        "/isms-objective.html?id={id}",
    ),
    _isms("asset", RiskAsset, "assets", "Asset", "Assets", "/isms-asset.html?id={id}"),
    # A licence opens in the asset matrix's list of licences.
    _isms(
        "license",
        IsmsLicense,
        "assets",
        "Licence",
        "Licences",
        "/isms.html?tab=assets&license={id}",
    ),
    _isms(
        "access_control_matrix",
        IsmsAccessControlMatrixEntry,
        "access_control",
        "Access control matrix row",
        "Access control matrix",
        "/isms-access.html?id={id}",
    ),
    _isms("person", IsmsPerson, "people", "Person", "People", "/person.html?id={id}"),
    _isms(
        "vendor",
        IsmsVendor,
        "vendors",
        "Vendor / 3rd party",
        "Vendors / 3rd parties",
        "/vendor.html?id={id}",
    ),
    _isms("swot", IsmsSwot, "swot", "SWOT item", "SWOT items", "/swot.html?id={id}"),
    _isms(
        "legal_item",
        IsmsLegalItem,
        "legal_register",
        "Legal register item",
        "Legal register",
        "/legal-register.html?id={id}",
    ),
    _isms(
        "effectiveness_measure",
        IsmsEffectivenessMeasure,
        "effectiveness",
        "Effectiveness measure",
        "Effectiveness measures",
        "/isms-effectiveness-measure.html?id={id}",
    ),
    _isms(
        "effectiveness_metric",
        IsmsEffectivenessMetricEntry,
        "effectiveness",
        "Effectiveness metric",
        "Effectiveness metrics",
        "/isms-effectiveness-metric.html?id={id}",
    ),
    _isms(
        "meeting",
        IsmsMeeting,
        "meetings",
        "Meeting minutes",
        "Meetings",
        "/isms-meeting.html?id={id}",
    ),
    _isms(
        "org_node",
        IsmsOrgNode,
        "organisation",
        "Organisation chart node",
        "Organisation",
        "/isms.html?tab=org",
    ),
    _same("story", Story, "stories", "Story", "Stories", "/story.html?id={id}"),
    _same(
        "incident",
        Incident,
        "incidents",
        "Incident",
        "Incidents",
        "/incident.html?id={id}",
    ),
    _same("audit", Audit, "audits", "Audit", "Audits", "/audit.html?id={id}"),
    _same(
        "anomaly",
        Anomaly,
        "anomalies",
        "Anomaly",
        "Anomalies",
        "/anomaly.html?id={id}",
    ),
    _same("quiz", Quiz, "quizzes", "Quiz", "Quizzes", "/quiz.html?id={id}"),
    _same(
        "quiz_round",
        QuizRound,
        "quizzes",
        "Quiz round",
        "Quiz rounds",
        "/quiz-take.html?round={id}",
    ),
)

BY_KEY = {kind.key: kind for kind in TYPES}
BY_ENTITY_TYPE = {kind.entity_type: kind for kind in TYPES}


def record_type(name: str) -> RecordType:
    """The record type a name stands for, in either spelling."""
    found = BY_KEY.get(name) or BY_ENTITY_TYPE.get(name)
    if found is None:
        raise KeyError(name)
    return found


def page(name: str, record_id: Any) -> str:
    """The page that shows a record, by either name of its type."""
    return record_type(name).page_for(record_id)


def link(name: str, record_id: Any) -> str:
    """The record's page as an absolute address, for mail and webhooks."""
    return settings.public_base_url + page(name, record_id)


def features() -> dict[str, str]:
    """Each name of each record type, with the feature that switches it on."""
    return {
        name: kind.feature
        for kind in TYPES
        for name in dict.fromkeys((kind.key, kind.entity_type))
    }


def labels(names: tuple[str, ...]) -> dict[str, str]:
    """How Keen names one record of each type ``names`` lists, keyed as listed."""
    return {name: record_type(name).label for name in names}
