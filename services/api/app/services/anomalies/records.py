"""Reading and settling anomalies.

An open anomaly is settled by dismissing it as a false positive or as
expected (planned work, a known migration), with an optional note, or by
making a story or an incident from it, which Keen creates only then, in the
same transaction. Open anomalies whose changes have all ended can be
dismissed together, all with one dismissal and note: each is one its author
read, at the version read, still open and still ended, or none is
dismissed. An anomaly is never settled because its change ended: a source
that recovers, or a burst that passes, is still for a person to review. A dismissed anomaly can be reopened and settled again; one
made into a story can still be escalated to an incident, which gathers the
story too. Each settlement records who made it and when, each change by a
person is kept in the anomaly's changelog, and every change takes the
anomaly's row lock and checks the version its author read.

An open or dismissed anomaly is removed once retention has deleted the
events it covered; one made into a story or an incident stays, and says when
its events are gone.

A story or incident made from an anomaly holds a note describing the change
and a sample of the events around it: the first events of each spike and the
last events before each drop. Events are added only for an author who may
read them; the record is made without them otherwise.
"""

from __future__ import annotations

import html
import uuid
from datetime import datetime
from typing import Any, Literal

from mosp.core.datetime_utils import iso_or_none, utc_now_naive
from mosp.core.identifiers import try_uuid
from mosp.services.concurrency import require_version
from mosp.services.context import ChangeContext
from mosp.services.errors import DomainError
from mosp.services.text import clean_text
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import ColumnElement, exists, func, or_, select
from sqlalchemy.orm import Query, Session, object_session

from app.core.source_meta import apply_user_source_overrides, get_source_meta
from app.db.models import (
    ANOMALY_STATUSES,
    Anomaly,
    AnomalyMember,
    Event,
    Incident,
    Story,
    User,
)
from app.services import incidents, stories
from app.services.anomalies.access import can_manage, require_manage, require_read
from app.services.disclosure import Reader
from app.services.entity_changelog import list_entity_changelogs, record_change

NOTE_MAX = 2000
# Events sampled into a story or incident, for each source and in all.
SAMPLE_PER_SOURCE = 10
SAMPLE_TOTAL = 30
LIST_LIMIT_MAX = 200
ENTITY = "anomaly"
STATUS_LABELS = {
    "open": "Open",
    "dismissed": "Dismissed",
    "promoted": "Made into a record",
}
DISMISSAL_LABELS = {"false_positive": "False positive", "expected": "Expected"}
# An anomaly's state as its reviewers see it: an open anomaly is ongoing while
# its change continues, and awaits review once its change has ended.
STATES = ("ongoing", "awaiting_review", "dismissed", "promoted")
KIND_LABELS = {
    "spike": "spike",
    "quiet": "went quiet",
    "collection_failing": "collection failing",
}


class DismissPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dismissal: Literal["false_positive", "expected"]
    note: str = Field("", max_length=NOTE_MAX)
    expected_version: int = Field(ge=1)


class ListedAnomaly(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: uuid.UUID
    expected_version: int = Field(ge=1)


class DismissEndedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dismissal: Literal["false_positive", "expected"]
    note: str = Field("", max_length=NOTE_MAX)
    anomalies: list[ListedAnomaly] = Field(min_length=1, max_length=LIST_LIMIT_MAX)


class ReopenPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: int = Field(ge=1)


class PromotePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target: Literal["story", "incident"]
    title: str | None = Field(None, min_length=1, max_length=256)
    expected_version: int = Field(ge=1)


def _label(source: str) -> str:
    return get_source_meta(source).label or source


def _names(members: list[AnomalyMember]) -> list[str]:
    seen: list[str] = []
    for member in members:
        name = _label(member.source)
        if name not in seen:
            seen.append(name)
    return seen


def _joined(names: list[str]) -> str:
    if len(names) == 1:
        return names[0]
    if len(names) <= 3:
        return ", ".join(names[:-1]) + " and " + names[-1]
    return f"{', '.join(names[:2])} and {len(names) - 2} more"


def evidence_held(anomaly_id: Any) -> ColumnElement[bool]:
    """Whether Keen still holds an anomaly's events, as SQL on the column
    naming the anomaly: a member's change continues, or its source holds an
    event at or before the change ended. Retention deletes the oldest events
    first, so once a source's oldest event is later than that, the events the
    change covered are gone."""
    held = or_(
        AnomalyMember.ended_at.is_(None),
        exists().where(
            Event.source == AnomalyMember.source,
            Event.timestamp <= AnomalyMember.ended_at,
        ),
    )
    return exists().where(AnomalyMember.anomaly_id == anomaly_id, held)


def title(row: Anomaly, members: list[AnomalyMember]) -> str:
    """How Keen names an anomaly: its direction and its sources."""
    names = _names(members)
    if not names:
        return "Spike" if row.direction == "spike" else "Drop"
    if row.direction == "spike":
        return (
            f"Spike in {_joined(names)}"
            if len(names) == 1
            else (f"Spikes in {_joined(names)}")
        )
    if all(member.kind == "collection_failing" for member in members):
        return f"Collection failing for {_joined(names)}"
    return f"{_joined(names)} went quiet"


def names(row: Anomaly) -> tuple[str, str]:
    """The start and title a comment thread keeps to name an anomaly."""
    db = object_session(row)
    members = members_of(db, [row.id])[row.id] if db is not None else []
    return (f"{row.started_at:%Y-%m-%d %H:%M} UTC", title(row, members))


def members_query(db: Session, anomaly_ids) -> Query[AnomalyMember]:
    """The members of the anomalies named, in the order ``title`` names them."""
    return (
        db.query(AnomalyMember)
        .filter(AnomalyMember.anomaly_id.in_(list(anomaly_ids)))
        .order_by(AnomalyMember.started_at, AnomalyMember.source, AnomalyMember.id)
    )


def members_of(db: Session, anomaly_ids) -> dict[uuid.UUID, list[AnomalyMember]]:
    found: dict[uuid.UUID, list[AnomalyMember]] = {aid: [] for aid in anomaly_ids}
    for member in members_query(db, found):
        found[member.anomaly_id].append(member)
    return found


def _member_out(member: AnomalyMember, colors: dict | None) -> dict[str, Any]:
    """A source's change, its source named and coloured as the Sources page
    shows it to the reader, or as configured when there is no reader."""
    meta = apply_user_source_overrides(get_source_meta(member.source), colors)
    return {
        "source": member.source,
        "label": _label(member.source),
        "color": meta.color,
        "kind": member.kind,
        "started_at": member.started_at.isoformat(),
        "ended_at": iso_or_none(member.ended_at),
        "observed_events": member.observed_events,
        "expected_events": round(member.expected_events, 1),
        "score": round(member.score, 1),
        "usually_together": member.usually_together,
    }


def _username(db: Session, user_id) -> str | None:
    if user_id is None:
        return None
    return db.query(User.username).filter(User.id == user_id).scalar()


def _linked(db: Session, user: User, row: Anomaly) -> dict[str, Any]:
    """The story and incident made from an anomaly, as far as the reader may
    open them; a withheld one is named as such without its title."""
    out: dict[str, Any] = {"story": None, "incident": None}
    if row.story_id is not None:
        story = db.get(Story, row.story_id)
        out["story"] = (
            {"id": str(story.id), "title": story.title}
            if story is not None and stories.can_read_stories(db, user)
            else {"withheld": True}
        )
    if row.incident_id is not None:
        incident = db.get(Incident, row.incident_id)
        out["incident"] = (
            {"id": str(incident.id), "title": incident.title}
            if incident is not None and incidents.can_read(db, user, incident)
            else {"withheld": True}
        )
    return out


def state(status: str, ended: bool) -> str:
    "The state of an anomaly of this status whose change has or has not ended."
    if status != "open":
        return status
    return "awaiting_review" if ended else "ongoing"


def summary(
    row: Anomaly, members: list[AnomalyMember], colors: dict | None = None
) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "title": title(row, members),
        "direction": row.direction,
        "status": row.status,
        "state": state(row.status, row.ended_at is not None),
        "started_at": row.started_at.isoformat(),
        "ended_at": iso_or_none(row.ended_at),
        "detected_at": row.detected_at.isoformat(),
        "updated_at": row.updated_at.isoformat(),
        "correlated": row.correlated,
        "broad": row.broad,
        "dismissal": row.dismissal,
        "version": row.version,
        "members": [_member_out(member, colors) for member in members],
    }


def output(db: Session, user: User, row: Anomaly) -> dict[str, Any]:
    members = members_of(db, [row.id])[row.id]
    manage = can_manage(db, user)
    return {
        **summary(row, members, user.pref_source_colors),
        "note": row.note,
        "decided_by": _username(db, row.decided_by_user_id),
        "decided_at": iso_or_none(row.decided_at),
        "evidence_held": bool(db.scalar(select(evidence_held(row.id)))),
        **_linked(db, user, row),
        "can_manage": manage,
        "can_make_story": manage
        and row.status == "open"
        and stories.can_manage_stories(db, user),
        "can_make_incident": manage
        and row.incident_id is None
        and row.status in ("open", "promoted")
        and incidents.can_manage(db, user),
        "can_reopen": manage and row.status == "dismissed",
    }


def list_anomalies(
    *,
    user: User,
    db: Session,
    status: str = "",
    ended: bool | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    """Anomalies newest first, of one status, and those whose changes have
    all ended or those still going; ``counts`` counts every anomaly in each
    state, whichever are listed."""
    require_read(db, user)
    query = db.query(Anomaly)
    if status:
        if status not in ANOMALY_STATUSES:
            raise DomainError(400, "Unknown status")
        query = query.filter(Anomaly.status == status)
    if ended is not None:
        query = query.filter(
            Anomaly.ended_at.is_not(None) if ended else Anomaly.ended_at.is_(None)
        )
    total = query.count()
    limit, offset = min(max(limit, 1), LIST_LIMIT_MAX), max(offset, 0)
    rows = (
        query.order_by(Anomaly.detected_at.desc(), Anomaly.id)
        .offset(offset)
        .limit(limit)
        .all()
    )
    members = members_of(db, [row.id for row in rows])
    change_ended = Anomaly.ended_at.is_not(None)
    counts = dict.fromkeys(STATES, 0)
    for status_, has_ended, count in db.query(
        Anomaly.status, change_ended, func.count()
    ).group_by(Anomaly.status, change_ended):
        counts[state(status_, has_ended)] += count
    return {
        "items": [
            summary(row, members[row.id], user.pref_source_colors) for row in rows
        ],
        "total": total,
        "counts": counts,
        "limit": limit,
        "offset": offset,
        "can_manage": can_manage(db, user),
    }


def _anomaly(db: Session, anomaly_id, *, lock: bool = False) -> Anomaly:
    key = try_uuid(str(anomaly_id))
    query = db.query(Anomaly).filter(Anomaly.id == key)
    row = (query.with_for_update() if lock else query).one_or_none() if key else None
    if row is None:
        raise DomainError(404, "Anomaly not found")
    return row


def get_anomaly(*, anomaly_id, user: User, db: Session) -> dict[str, Any]:
    require_read(db, user)
    return output(db, user, _anomaly(db, anomaly_id))


def changelog(
    *, anomaly_id, limit: int, offset: int, user: User, db: Session
) -> dict[str, Any]:
    """The changes people made to an anomaly, newest first."""
    require_read(db, user)
    row = _anomaly(db, anomaly_id)
    return list_entity_changelogs(
        db,
        reader=Reader(db, user),
        entity_type=ENTITY,
        entity_id=row.id,
        limit=limit,
        offset=offset,
    )


def _history(
    db: Session, row: Anomaly, members: list[AnomalyMember] | None = None
) -> dict[str, Any]:
    """What the changelog keeps of an anomaly. The story and incident made
    from it are noted, never named: their titles are read with each reader's
    own access."""
    if members is None:
        members = members_of(db, [row.id])[row.id]
    return {
        "title": title(row, members),
        "status": STATUS_LABELS[row.status],
        "dismissal": DISMISSAL_LABELS.get(row.dismissal or ""),
        "note": row.note or None,
        "story": "Made" if row.story_id else None,
        "incident": "Opened" if row.incident_id else None,
    }


def _editable(db: Session, user: User, anomaly_id, expected: int) -> Anomaly:
    """The anomaly, row-locked and at the version its author read."""
    require_manage(db, user)
    row = _anomaly(db, anomaly_id, lock=True)
    require_version(row.version, expected, "anomaly")
    return row


def dismiss(
    *,
    anomaly_id,
    payload: DismissPayload,
    user: User,
    db: Session,
    context: ChangeContext | None = None,
) -> dict[str, Any]:
    row = _editable(db, user, anomaly_id, payload.expected_version)
    if row.status != "open":
        raise DomainError(409, "This anomaly has already been settled")
    note = clean_text(payload.note, max_len=NOTE_MAX, label="note")
    _dismissed(db, row, payload.dismissal, note, user, context)
    _notifications_read(db, user, [row.id])
    db.commit()
    return output(db, user, row)


def dismiss_ended(
    *,
    payload: DismissEndedPayload,
    user: User,
    db: Session,
    context: ChangeContext | None = None,
) -> dict[str, Any]:
    """Dismiss the ended anomalies a reviewer listed, all with one dismissal
    and note. Each must be open, ended and at the version the reviewer read,
    or none is dismissed: a source that rejoined one, or a person who settled
    it, changed what the reviewer saw."""
    require_manage(db, user)
    versions = {item.id: item.expected_version for item in payload.anomalies}
    if len(versions) != len(payload.anomalies):
        raise DomainError(400, "An anomaly is listed more than once")
    note = clean_text(payload.note, max_len=NOTE_MAX, label="note")
    rows = (
        db.query(Anomaly)
        .filter(Anomaly.id.in_(versions))
        .order_by(Anomaly.id)
        .with_for_update()
        .all()
    )
    if len(rows) != len(versions):
        raise DomainError(404, "Anomaly not found")
    for row in rows:
        require_version(row.version, versions[row.id], "anomaly")
        if row.status != "open":
            raise DomainError(409, "This anomaly has already been settled")
        if row.ended_at is None:
            raise DomainError(409, "This anomaly is still going")
    members = members_of(db, list(versions))
    for row in rows:
        _dismissed(db, row, payload.dismissal, note, user, context, members[row.id])
    _notifications_read(db, user, list(versions))
    db.commit()
    return {"dismissed": len(rows)}


def _dismissed(
    db: Session,
    row: Anomaly,
    dismissal: str,
    note: str,
    user: User,
    context: ChangeContext | None,
    members: list[AnomalyMember] | None = None,
) -> None:
    """Dismiss an open anomaly as its author decided, and keep the change in
    its changelog."""
    before = _history(db, row, members)
    row.status = "dismissed"
    row.dismissal = dismissal
    row.note = note
    _decided(row, user)
    record_change(
        db, ENTITY, row.id, "updated", before, _history(db, row, members), user, context
    )


def reopen(
    *,
    anomaly_id,
    payload: ReopenPayload,
    user: User,
    db: Session,
    context: ChangeContext | None = None,
) -> dict[str, Any]:
    """Open a dismissed anomaly again, to be dismissed or made into a record
    afresh. Its dismissal and note stay in its changelog."""
    row = _editable(db, user, anomaly_id, payload.expected_version)
    if row.status != "dismissed":
        raise DomainError(409, "Only a dismissed anomaly can be reopened")
    before = _history(db, row)
    row.status = "open"
    row.dismissal = None
    row.note = ""
    row.decided_by_user_id = None
    row.decided_at = None
    row.updated_at = utc_now_naive()
    row.version += 1
    record_change(
        db, ENTITY, row.id, "updated", before, _history(db, row), user, context
    )
    db.commit()
    return output(db, user, row)


def _notifications_read(db: Session, user: User, anomaly_ids: list[uuid.UUID]) -> None:
    """Whoever settles anomalies has dealt with what they asked: that
    person's notifications about them are read, as opening each would have
    made them, however they were settled. Other people's stay as they were."""
    # The inbox reads anomaly titles from this module, so it is imported here.
    from app.services import inbox

    inbox.mark_records_read(db, user, "anomaly", anomaly_ids)


def _decided(row: Anomaly, user: User) -> None:
    now = utc_now_naive()
    row.decided_by_user_id = user.id
    row.decided_at = now
    row.updated_at = now
    row.version += 1


def _sample(
    db: Session, user: User, members: list[AnomalyMember], clock: datetime
) -> list[Event]:
    """The first events of each spike and the last before each drop, among
    those ``user`` may read."""
    ids: list[uuid.UUID] = []
    for member in members:
        query = db.query(Event.id).filter(Event.source == member.source)
        if member.kind == "spike":
            query = query.filter(
                Event.timestamp >= member.started_at,
                Event.timestamp <= (member.ended_at or clock),
            ).order_by(Event.timestamp, Event.id)
        else:
            query = query.filter(Event.timestamp <= member.started_at).order_by(
                Event.timestamp.desc(), Event.id.desc()
            )
        ids += [event_id for (event_id,) in query.limit(SAMPLE_PER_SOURCE)]
    readable = stories.readable_events(db, user, ids[:SAMPLE_TOTAL]) if ids else []
    return sorted(readable, key=lambda event: (event.timestamp, str(event.id)))


def _lines(row: Anomaly, members: list[AnomalyMember]) -> list[str]:
    """The anomaly in plain sentences, for a story's or incident's notes."""
    lines = [
        f"Keen detected this {'spike' if row.direction == 'spike' else 'drop'} "
        f"on {row.detected_at.isoformat(timespec='minutes')} UTC; it started "
        f"at {row.started_at.isoformat(timespec='minutes')} UTC."
    ]
    for member in members:
        name = _label(member.source)
        ended = (
            f" until {member.ended_at.isoformat(timespec='minutes')} UTC"
            if member.ended_at
            else ", and continues"
        )
        if member.kind == "spike":
            lines.append(
                f"{name}: {member.observed_events} events from "
                f"{member.started_at.isoformat(timespec='minutes')} UTC{ended}, "
                f"where about {round(member.expected_events)} are usual."
            )
        else:
            label = KIND_LABELS[member.kind]
            lines.append(
                f"{name}: {label}; its last event was at "
                f"{member.started_at.isoformat(timespec='minutes')} UTC, where "
                f"about {round(member.expected_events)} events are usual over "
                f"the same hours{ended}."
            )
    if row.broad:
        lines.append(
            "Most watched sources changed together, which points at Keen's own "
            "collection or network first."
        )
    elif row.correlated:
        lines.append(
            "These sources do not usually rise and fall together, so a common "
            "cause is worth checking."
        )
    return lines


def promote(
    *,
    anomaly_id,
    payload: PromotePayload,
    framework: str,
    user: User,
    db: Session,
    context: ChangeContext | None,
) -> dict[str, Any]:
    """Make a story or an incident from an anomaly, which is then settled.

    A story needs ``stories.manage``, an incident ``incident.manage``. An
    anomaly already made into a story can still become an incident, which
    gathers the story when its author may read it.
    """
    row = _editable(db, user, anomaly_id, payload.expected_version)
    if payload.target == "story" and row.status != "open":
        raise DomainError(409, "This anomaly has already been settled")
    if payload.target == "incident" and (
        row.status == "dismissed" or row.incident_id is not None
    ):
        raise DomainError(409, "This anomaly has already been settled")
    members = members_of(db, [row.id])[row.id]
    before = _history(db, row)
    name = clean_text(
        payload.title or title(row, members),
        max_len=256,
        required=True,
        single_line=True,
        label="title",
    )
    lines = _lines(row, members)
    events = _sample(db, user, members, utc_now_naive())
    if payload.target == "story":
        story = stories.build_story(
            payload=stories.StoryPayload(
                title=name,
                summary="\n\n".join(lines),
                items=[
                    stories.DraftItem(
                        kind="note",
                        label="Anomaly",
                        note="\n".join(lines)[:4000],
                        occurred_at=row.started_at,
                    ),
                    *(
                        stories.DraftItem(kind="event", entity_id=event.id)
                        for event in events
                    ),
                ],
            ),
            framework=framework,
            user=user,
            db=db,
            context=context,
        )
        row.story_id = story.id
    else:
        story_ids = (
            [row.story_id]
            if row.story_id is not None and stories.can_read_stories(db, user)
            else []
        )
        incident = incidents.build_incident(
            payload=incidents.IncidentPayload(
                title=name,
                notes="".join(f"<p>{html.escape(line)}</p>" for line in lines),
                event_ids=[event.id for event in events],
                story_ids=story_ids,
            ),
            framework=framework,
            user=user,
            db=db,
            context=context,
        )
        row.incident_id = incident.id
    row.status = "promoted"
    _decided(row, user)
    record_change(
        db, ENTITY, row.id, "updated", before, _history(db, row), user, context
    )
    _notifications_read(db, user, [row.id])
    db.commit()
    return output(db, user, row)
