"""The records that take comments, and who reads and answers them.

A comment thread names its record by type and id. Each type here says which
model holds the record, which feature it belongs to, how its page is reached,
who reads it and who answers comments on it. Readers are those the record's
own page admits. Responders are administrators, the people who manage the
record's area (``risk.manage`` for risks, ``isms.manage`` for ISMS records,
``anomaly.manage`` for anomalies and so on, with the shared rules
``isms/access.py`` and ``pestle.py`` apply) and
the people tied to the one record: a risk's owners, and the author of a story
who manages stories. Responders are notified of every thread on the record and
may reply to it.

Every rule is given twice, for one record and as an SQL condition on
``CommentThread``, so lists and counts never read a record the rule for one
record would refuse; ``tests/test_comment_targets.py`` holds the two in step.
The database removes a record's threads when the record is deleted: migration
0068 adds a trigger to each type's table, and the same test refuses a type
without one.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from mosp.security.roles import is_effective_admin
from sqlalchemy import ColumnElement, and_, false, or_, select, true
from sqlalchemy.orm import Session

from app.db.models import (
    Anomaly,
    CommentThread,
    Event,
    IsmsDocument,
    IsmsEffectivenessMeasure,
    IsmsEffectivenessMetricEntry,
    IsmsLegalItem,
    IsmsMeeting,
    IsmsObjective,
    IsmsOrgNodeUser,
    IsmsPerson,
    IsmsSwot,
    IsmsVendor,
    PestleItem,
    Risk,
    RiskAsset,
    Story,
    User,
)
from app.security.diary_visibility import diary_filter_condition, is_diary_event_visible
from app.security.permissions import can_read_events
from app.services.anomalies import access as anomaly_access
from app.services.anomalies import records as anomaly_records
from app.services.isms.access import (
    can_manage_isms,
    can_read_isms,
    can_read_meeting,
    meeting_ids_for,
)
from app.services.pestle import can_manage_pestle, can_read_pestle
from app.services.risks import _is_risk_owner, can_manage_risks, can_read_risks
from app.services.stories import (
    can_admin_stories,
    can_edit,
    can_manage_stories,
    can_read_stories,
)

Rule = Callable[[Session, User], bool]
# Given a type-level rule that refused, the records of the type the person is
# still admitted to, as a condition on the thread's target_id, or None for
# none.
RecordCondition = Callable[[Session, User], ColumnElement[bool] | None]
RecordRule = Callable[[Session, User, Any], bool]


def _admin(db: Session, user: User) -> bool:
    return is_effective_admin(db, user)


def _never(db: Session, user: User, row: Any) -> bool:
    return False


def _none(db: Session, user: User) -> ColumnElement[bool] | None:
    return None


@dataclass(frozen=True)
class Target:
    key: str
    model: type
    feature: str
    label: str
    # The record's page, opened at its Comments tab.
    page: str
    # The short reference and title a thread keeps to name its record.
    names: Callable[[Any], tuple[str, str]]
    # Who reads, and who responds to, every record of the type.
    reads: Rule
    manages: Rule
    # Who else reads, or responds to, one record of the type, and the same as
    # a condition on CommentThread.target_id.
    reads_record: RecordRule = _never
    reads_records: RecordCondition = _none
    manages_record: RecordRule = _never
    manages_records: RecordCondition = _none

    def url(self, record_id: uuid.UUID | str, thread_id: uuid.UUID | str | None) -> str:
        url = self.page.format(id=record_id)
        return f"{url}&thread={thread_id}" if thread_id else url


# --- Per-record rules -----------------------------------------------------------


def _event_visible(db: Session, user: User, row: Event) -> bool:
    return row.source != "diary" or is_diary_event_visible(db, user, row.id)


def _events_visible(db: Session, user: User) -> ColumnElement[bool]:
    visible = diary_filter_condition(db, user)
    if visible is True:
        return CommentThread.target_type == "event"
    return CommentThread.target_id.in_(select(Event.id).where(visible))


def _owned_risks(db: Session, user: User) -> ColumnElement[bool] | None:
    """The risks a person owns, themselves or through a role. A connection
    owns none (``risks._is_risk_owner``)."""
    if user.scope_limited:
        return None
    roles = select(IsmsOrgNodeUser.org_node_id).where(
        IsmsOrgNodeUser.user_id == user.id
    )
    return CommentThread.target_id.in_(
        select(Risk.id).where(
            or_(Risk.risk_owner_user_id == user.id, Risk.risk_owner_role_id.in_(roles))
        )
    )


def _risk_owner(db: Session, user: User, row: Risk) -> bool:
    return _is_risk_owner(user, row)


def _own_stories(db: Session, user: User) -> ColumnElement[bool] | None:
    """The stories a person may edit without stories.admin: their own."""
    if not can_manage_stories(db, user):
        return None
    return CommentThread.target_id.in_(
        select(Story.id).where(Story.created_by_user_id == user.id)
    )


def _story_editor(db: Session, user: User, row: Story) -> bool:
    return can_edit(db, user, row)


def _meeting_reader(db: Session, user: User, row: IsmsMeeting) -> bool:
    return can_read_meeting(db, user, row.id)


def _meetings_on(db: Session, user: User) -> ColumnElement[bool] | None:
    return CommentThread.target_id.in_(meeting_ids_for(user))


# --- Names ------------------------------------------------------------------------


def _event_names(row: Event) -> tuple[str, str]:
    return (row.source or "evidence", row.summary or "Evidence")


def _risk_names(row: Risk) -> tuple[str, str]:
    asset = row.asset.name if row.asset else "Risk"
    return (asset, (row.threat_summary or "").strip() or asset)


def _pestle_names(row: PestleItem) -> tuple[str, str]:
    ref = f"{row.type} / {row.lens}"
    return (ref, (row.item or "").strip() or ref)


def _measure_names(row: IsmsEffectivenessMeasure) -> tuple[str, str]:
    return (
        row.metric_key or "",
        (row.summary or "").strip() or row.metric_key or "Effectiveness measure",
    )


def _metric_names(row: IsmsEffectivenessMetricEntry) -> tuple[str, str]:
    measure = row.measure
    title = (measure.summary or "").strip() if measure else ""
    return (
        row.recorded_at.date().isoformat(),
        title or "Effectiveness metric",
    )


def _meeting_names(row: IsmsMeeting) -> tuple[str, str]:
    return (row.date.isoformat(), row.title or f"Meeting minutes {row.date}")


def _objective_names(row: IsmsObjective) -> tuple[str, str]:
    return ("", (row.goal or "").strip() or (row.requirement or "").strip())


def _isms(
    key: str, model: type, feature: str, label: str, page: str, names, **more
) -> Target:
    return Target(
        key=key,
        model=model,
        feature=feature,
        label=label,
        page=page,
        names=names,
        reads=can_read_isms,
        manages=can_manage_isms,
        **more,
    )


TARGETS: tuple[Target, ...] = (
    Target(
        key="event",
        model=Event,
        feature="evidence",
        label="Evidence",
        page="/event.html?id={id}&tab=comments",
        names=_event_names,
        # Diary events are each checked: reading events admits the others.
        reads=lambda db, user: False,
        reads_record=lambda db, user, row: (
            can_read_events(db, user) and _event_visible(db, user, row)
        ),
        reads_records=lambda db, user: (
            _events_visible(db, user) if can_read_events(db, user) else None
        ),
        manages=_admin,
    ),
    Target(
        key="risk",
        model=Risk,
        feature="risk_cia",
        label="Risk",
        page="/risk.html?id={id}&tab=comments",
        names=_risk_names,
        reads=can_read_risks,
        reads_record=_risk_owner,
        reads_records=_owned_risks,
        manages=can_manage_risks,
        manages_record=_risk_owner,
        manages_records=_owned_risks,
    ),
    Target(
        key="pestle_item",
        model=PestleItem,
        feature="pestle",
        label="PESTLE(E) item",
        page="/pestle_item.html?id={id}&tab=comments",
        names=_pestle_names,
        reads=can_read_pestle,
        manages=can_manage_pestle,
    ),
    Target(
        key="story",
        model=Story,
        feature="stories",
        label="Story",
        page="/story.html?id={id}&tab=comments",
        names=lambda row: (row.status, row.title),
        reads=can_read_stories,
        manages=can_admin_stories,
        manages_record=_story_editor,
        manages_records=_own_stories,
    ),
    Target(
        key="anomaly",
        model=Anomaly,
        feature="anomalies",
        label="Anomaly",
        page="/anomaly.html?id={id}&tab=comments",
        names=anomaly_records.names,
        reads=anomaly_access.can_read,
        manages=anomaly_access.can_manage,
    ),
    _isms(
        "isms_document",
        IsmsDocument,
        "documents",
        "Policy or process",
        "/isms-document.html?id={id}&tab=comments",
        lambda row: (row.document_type, row.title),
    ),
    _isms(
        "isms_objective",
        IsmsObjective,
        "objectives",
        "Objective",
        "/isms-objective.html?id={id}&tab=comments",
        _objective_names,
    ),
    _isms(
        "isms_asset",
        RiskAsset,
        "assets",
        "Asset",
        "/isms-asset.html?id={id}&tab=comments",
        lambda row: ("", row.name),
    ),
    _isms(
        "isms_person",
        IsmsPerson,
        "people",
        "Person",
        "/person.html?id={id}&tab=comments",
        lambda row: (row.position, row.name),
    ),
    _isms(
        "isms_vendor",
        IsmsVendor,
        "vendors",
        "Vendor",
        "/vendor.html?id={id}&tab=comments",
        lambda row: ("", row.name),
    ),
    _isms(
        "isms_swot",
        IsmsSwot,
        "swot",
        "SWOT item",
        "/swot.html?id={id}&tab=comments",
        lambda row: (row.kind, row.title),
    ),
    _isms(
        "isms_legal_item",
        IsmsLegalItem,
        "legal_register",
        "Legal register item",
        "/legal-register.html?id={id}&tab=comments",
        lambda row: (
            row.category.name if row.category else "Legal register",
            row.title,
        ),
    ),
    _isms(
        "isms_effectiveness_measure",
        IsmsEffectivenessMeasure,
        "effectiveness",
        "Effectiveness measure",
        "/isms-effectiveness-measure.html?id={id}&tab=comments",
        _measure_names,
    ),
    _isms(
        "isms_effectiveness_metric",
        IsmsEffectivenessMetricEntry,
        "effectiveness",
        "Effectiveness metric",
        "/isms-effectiveness-metric.html?id={id}&tab=comments",
        _metric_names,
    ),
    _isms(
        "isms_meeting",
        IsmsMeeting,
        "meetings",
        "Meeting",
        "/isms-meeting.html?id={id}&tab=comments",
        _meeting_names,
        reads_record=_meeting_reader,
        reads_records=_meetings_on,
    ),
)
BY_KEY: dict[str, Target] = {target.key: target for target in TARGETS}


def target(key: str) -> Target | None:
    return BY_KEY.get(key)


def can_read(db: Session, user: User, kind: Target, row: Any) -> bool:
    return kind.reads(db, user) or kind.reads_record(db, user, row)


def is_responder(db: Session, user: User, kind: Target, row: Any) -> bool:
    """Whether a person answers comments on the record: an administrator, a
    manager of its area or someone tied to the record."""
    return (
        _admin(db, user) or kind.manages(db, user) or kind.manages_record(db, user, row)
    )


def _condition(
    kind: Target, everything: bool, records: ColumnElement[bool] | None
) -> ColumnElement[bool] | None:
    of_type = CommentThread.target_type == kind.key
    if everything:
        return of_type
    if records is None:
        return None
    return and_(of_type, records)


def _any(conditions: list[ColumnElement[bool] | None]) -> ColumnElement[bool]:
    present = [c for c in conditions if c is not None]
    return or_(*present) if present else false()


def readable_condition(
    db: Session, user: User, kinds: tuple[Target, ...]
) -> ColumnElement[bool]:
    """The threads on records of ``kinds`` the person can read."""
    if _admin(db, user):
        return CommentThread.target_type.in_([kind.key for kind in kinds])
    return _any(
        [
            _condition(
                kind,
                kind.reads(db, user),
                kind.reads_records(db, user),
            )
            for kind in kinds
        ]
    )


def responder_condition(
    db: Session, user: User, kinds: tuple[Target, ...]
) -> ColumnElement[bool]:
    """The threads on records of ``kinds`` the person responds to."""
    if _admin(db, user):
        return true()
    return _any(
        [
            _condition(
                kind,
                kind.manages(db, user),
                kind.manages_records(db, user),
            )
            for kind in kinds
        ]
    )
