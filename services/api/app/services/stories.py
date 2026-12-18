"""Stories: a curated set of events, records and notes that explain what happened.

A story collects evidence that belongs together, such as the events of an
incident, the risk it realised, the policy that applied and the meeting that
reviewed it, with a note for each step. Items sit on a timeline and on a flow
chart whose boxes and links the author arranges. Each record's own page lists
the stories that include it. Stories are sampled into audits and take
comments like other records.

Permissions:

- ``stories.read`` views stories.
- ``stories.manage`` creates stories and edits or deletes the stories its
  holder created, including the controls and clauses assigned to them.
- ``stories.admin`` edits or deletes any story.

A story is a container, so a reader sees each item only when they can read
the referenced record themselves: events need ``events.read`` and diary
visibility, risks their own read rule, and ISMS records (documents, assets,
objectives, SWOT items, legal register items, people, vendors, effectiveness
measures and meeting minutes) ISMS read access.
Items a reader cannot see stay in the story as placeholders without the
record's identifier, label or note, so the shape of the story remains while
its restricted content does not. Adding an item needs the same read access.

An event range refers to the events of a window of time, under the Events
page filters it was chosen with, when there are more of them than a story
holds as items, such as a spike in the histogram. It shows how many of those
events its reader may see, and opens them on the Events page. Like an event,
it needs ``events.read`` to see or add.

A story's author also assigns it controls and clauses of a framework. These
are kept apart from the controls its events map to, which follow the mapping
rules. Controls and clauses are the framework's catalogue, which every
signed-in person reads, so they are shown to every reader of the story, and a
control's or clause's page lists the stories assigned to it for story readers.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal
from urllib.parse import urlencode

from mosp.core.datetime_utils import iso_or_none, iso_utc, to_utc_naive
from mosp.core.datetime_utils import utc_now_naive as _utcnow
from mosp.core.identifiers import try_uuid
from mosp.security.permissions import has_permission, permission_refused
from mosp.services.concurrency import require_version
from mosp.services.errors import DomainError
from mosp.services.features import require_entity, state
from mosp.services.text import clean_text
from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic_core import PydanticCustomError
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.db.models import (
    ControlItem,
    Event,
    FrameworkClause,
    Mapping,
    Story,
    StoryClauseLink,
    StoryControlLink,
    StoryItem,
    StoryLink,
    User,
)
from app.security.diary_visibility import is_diary_event_visible
from app.services import record_types
from app.services.disclosure import Reader
from app.services.entity_changelog import (
    list_entity_changelogs,
    record_change,
)
from app.services.event_filters import (
    MAX_CONDITIONS,
    EventFilters,
    parse_event_filters,
)
from app.services.events import count_events
from app.services.framework_assignments import (
    MAX_ASSIGNED,
    Assignments,
    assign,
    assigned,
    assigned_to,
)
from app.services.frameworks import framework_parameter
from app.services.isms.common import _by_id_or_404
from app.services.isms.related_records import (
    resolve_target,
    search_targets,
    target_summary,
)
from app.services.presentation import local_link

RECORD_KINDS = (
    "risk",
    "document",
    "asset",
    "objective",
    "swot",
    "person",
    "vendor",
    "effectiveness_measure",
    "meeting",
    "legal_item",
)
KINDS = ("event", *RECORD_KINDS, "note", "event_range")
# The kinds that refer to no record of their own.
UNLINKED_KINDS = ("note", "event_range")
# What a story is assigned to, as opposed to what it includes.
LINK_KINDS = {"control": "Control", "clause": "Clause"}
MAX_FRAMEWORK_LINKS = MAX_ASSIGNED
STATUSES = ("open", "closed")
MAX_ITEMS = 200
# Each event range is counted for its reader whenever the story is read.
MAX_RANGES = 20
MAX_LINKS = 400
MAX_COORDINATE = 20000
# Boxes a new item lands on before the author arranges the flow chart.
COLUMNS, COLUMN_WIDTH, ROW_HEIGHT, MARGIN = 4, 240, 130, 40
KIND_LABELS = {
    **record_types.labels(("event", *RECORD_KINDS)),
    "note": "Note",
    "event_range": "Event range",
}
# The Events page filters an event range keeps, as the page writes them in
# its address, with the attribute of EventFilters each one fills.
RANGE_LISTS = {
    "source": "sources",
    "control": "controls",
    "clause": "clauses",
    "rule": "rules",
}
# The stories that include one record are listed on its page, up to this many.
MAX_RELATED = 200

Kind = Literal[
    "event",
    "risk",
    "document",
    "asset",
    "objective",
    "swot",
    "person",
    "vendor",
    "effectiveness_measure",
    "meeting",
    "legal_item",
    "note",
    "event_range",
]
Status = Literal["open", "closed"]
# A control or clause, by its id or its reference in the framework.
Reference = Annotated[str, Field(min_length=1, max_length=128)]


class EventRange(BaseModel):
    """A window of events, from ``start_ts`` up to ``end_ts``, and the Events
    page filters it was chosen with, written as the page writes them."""

    model_config = ConfigDict(extra="forbid")
    start_ts: datetime
    end_ts: datetime
    source: str = Field("", max_length=32768)
    control: str = Field("", max_length=32768)
    clause: str = Field("", max_length=32768)
    rule: str = Field("", max_length=32768)
    f: list[Annotated[str, Field(max_length=1024)]] = Field(
        default_factory=list, max_length=MAX_CONDITIONS
    )
    unmapped: bool = False


class DraftItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Kind
    entity_id: uuid.UUID | None = None
    label: str = Field("", max_length=256)
    note: str = Field("", max_length=4000)
    occurred_at: datetime | None = None
    # An event range's window and filters; no other kind has one.
    range: EventRange | None = None


def _within_story(items: Any) -> Any:
    """Refuse more items than a story holds, saying what to do about it."""
    if isinstance(items, list) and len(items) > MAX_ITEMS:
        raise PydanticCustomError(
            "too_many_items",
            "Too many items for one story: it holds up to {limit}, and this "
            "request has {count}. Choose fewer events or a shorter range.",
            {"limit": MAX_ITEMS, "count": len(items)},
        )
    return items


class StoryPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(None, min_length=1, max_length=256)
    summary: str | None = Field(None, max_length=20000)
    status: Status | None = None
    items: list[DraftItem] | None = Field(None, max_length=MAX_ITEMS)
    # The controls and clauses assigned in the request's framework; a list
    # replaces the ones assigned there, and leaving it out keeps them.
    controls: list[Reference] | None = Field(None, max_length=MAX_FRAMEWORK_LINKS)
    clauses: list[Reference] | None = Field(None, max_length=MAX_FRAMEWORK_LINKS)
    expected_version: int | None = Field(None, ge=1)

    _items_fit = field_validator("items", mode="before")(_within_story)


class ItemsPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[DraftItem] = Field(min_length=1, max_length=MAX_ITEMS)
    expected_version: int = Field(ge=1)

    _items_fit = field_validator("items", mode="before")(_within_story)


class ItemPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str | None = Field(None, max_length=256)
    note: str | None = Field(None, max_length=4000)
    occurred_at: datetime | None = None
    clear_occurred_at: bool = False
    expected_version: int = Field(ge=1)


class Position(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item_id: uuid.UUID
    x: int = Field(ge=0, le=MAX_COORDINATE, strict=True)
    y: int = Field(ge=0, le=MAX_COORDINATE, strict=True)


class DraftLink(BaseModel):
    model_config = ConfigDict(extra="forbid")
    from_item_id: uuid.UUID
    to_item_id: uuid.UUID
    label: str = Field("", max_length=128)


class LayoutPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    positions: list[Position] = Field(default_factory=list, max_length=MAX_ITEMS)
    links: list[DraftLink] = Field(default_factory=list, max_length=MAX_LINKS)
    expected_version: int = Field(ge=1)


# --- Access -------------------------------------------------------------------


def can_read_stories(db: Session, user: User) -> bool:
    return any(
        has_permission(db, user, code)
        for code in ("stories.read", "stories.manage", "stories.admin")
    )


def can_manage_stories(db: Session, user: User) -> bool:
    return has_permission(db, user, "stories.manage") or has_permission(
        db, user, "stories.admin"
    )


def can_admin_stories(db: Session, user: User) -> bool:
    return has_permission(db, user, "stories.admin")


def require_read(db: Session, user: User) -> None:
    if not can_read_stories(db, user):
        raise permission_refused("stories.read")


def require_manage(db: Session, user: User) -> None:
    if not can_manage_stories(db, user):
        raise permission_refused("stories.manage")


def can_edit(db: Session, user: User, story: Story) -> bool:
    return can_admin_stories(db, user) or (
        can_manage_stories(db, user) and story.created_by_user_id == user.id
    )


def _story_or_404(db: Session, story_id, *, lock=False) -> Story:
    return _by_id_or_404(db, Story, story_id, "Story", lock=lock)


def _editable_story(db: Session, user: User, story_id) -> Story:
    """The story, row-locked, when the caller may change it.

    Every change holds the story's row lock until it commits, so overlapping
    edits run in turn and each checks the version the previous one left.
    """
    require_manage(db, user)
    row = _story_or_404(db, story_id, lock=True)
    if not can_edit(db, user, row):
        raise DomainError(
            403,
            "You can edit the stories you created; stories.admin covers every story",
        )
    return row


def _naive(value: datetime | None) -> datetime | None:
    return None if value is None else to_utc_naive(value)


# --- Item resolution ----------------------------------------------------------


def _reads_events(db: Session, user: User) -> bool:
    return state(db).enabled("evidence") and has_permission(db, user, "events.read")


def _visible_event(db: Session, user: User, row: Event) -> bool:
    return (row.source or "") != "diary" or is_diary_event_visible(db, user, row.id)


def readable_event(db: Session, user: User, entity_id) -> Event | None:
    """The event, when evidence is enabled and ``user`` may read it."""
    if not _reads_events(db, user):
        return None
    row = db.get(Event, entity_id)
    if row is None or not _visible_event(db, user, row):
        return None
    return row


def readable_events(db: Session, user: User, ids) -> list[Event]:
    """The events among ``ids`` that ``user`` may read, by the rule
    ``readable_event`` applies to one, read together."""
    if not _reads_events(db, user):
        return []
    rows = db.query(Event).filter(Event.id.in_(ids)).all()
    return [row for row in rows if _visible_event(db, user, row)]


def _resolve(db: Session, user: User, kind: str, entity_id):
    """The readable record behind an item, or ``None`` when withheld."""
    if kind == "event":
        return readable_event(db, user, entity_id)
    return resolve_target(db, user, kind, entity_id, required=False)


def _range_filters(span: EventRange, framework: str) -> dict:
    """An event range's filters as kept: checked as the Events list checks
    them, in the framework they were chosen in."""
    if to_utc_naive(span.end_ts) <= to_utc_naive(span.start_ts):
        raise DomainError(400, "An event range ends after it starts")
    filters = parse_event_filters(
        framework=framework,
        source=span.source,
        control=span.control,
        clause=span.clause,
        rule=span.rule,
        conditions=span.f,
        unmapped=span.unmapped,
    )
    kept: dict[str, Any] = {"framework": framework}
    for name, attribute in RANGE_LISTS.items():
        if getattr(filters, attribute):
            kept[name] = ",".join(getattr(filters, attribute))
    if filters.conditions:
        kept["f"] = [f"{c.field}:{c.op}:{c.value}" for c in filters.conditions]
    if filters.unmapped:
        kept["unmapped"] = True
    return kept


def _stored_filters(item: StoryItem) -> EventFilters:
    """The filters an event range keeps, over its window."""
    kept = item.range_filters or {}
    return parse_event_filters(
        framework=kept["framework"],
        **{name: kept.get(name) for name in RANGE_LISTS},
        conditions=kept.get("f", []),
        unmapped=bool(kept.get("unmapped")),
        start_ts=item.range_start,
        end_ts=item.range_end,
    )


def _require_record(db: Session, user: User, draft: DraftItem) -> None:
    """Adding an item needs the record, readable by the author."""
    if draft.range is not None and draft.kind != "event_range":
        raise DomainError(400, "Only an event range has a range")
    if draft.kind == "event_range":
        if draft.entity_id is not None:
            raise DomainError(400, "An event range has no record")
        if draft.range is None:
            raise DomainError(400, "An event range needs its start and end")
        require_entity(db, "event")
        if not has_permission(db, user, "events.read"):
            raise permission_refused("events.read")
        return
    if draft.kind == "note":
        if draft.entity_id is not None:
            raise DomainError(400, "A note has no record")
        if not draft.label.strip() and not draft.note.strip():
            raise DomainError(400, "A note needs a label or text")
        return
    if draft.entity_id is None:
        raise DomainError(400, f"{KIND_LABELS[draft.kind]} items need a record")
    if draft.kind == "event":
        require_entity(db, "event")
        if not has_permission(db, user, "events.read"):
            raise permission_refused("events.read")
        if readable_event(db, user, draft.entity_id) is None:
            raise DomainError(404, "Event not found")
        return
    resolve_target(db, user, draft.kind, draft.entity_id)


def _event_controls(db: Session, event_ids: list, framework: str) -> dict:
    """Controls mapped to each event in ``framework``, keyed by event id."""
    if not event_ids:
        return {}
    rows = (
        db.query(Mapping.event_id, ControlItem.id, ControlItem.ref, ControlItem.title)
        .join(ControlItem, ControlItem.id == Mapping.control_item_id)
        .filter(
            Mapping.event_id.in_(event_ids), ControlItem.framework_slug == framework
        )
        .order_by(ControlItem.ref)
        .limit(MAX_ITEMS * 50)
        .all()
    )
    out: dict = {}
    for event_id, control_id, ref, title in rows:
        out.setdefault(event_id, []).append(
            {"id": str(control_id), "ref": ref, "title": title}
        )
    return out


ASSIGNMENTS = Assignments(StoryControlLink, StoryClauseLink, "story_id")


def _assigned(db: Session, story_id, framework: str) -> tuple[list[dict], list[dict]]:
    """The controls and clauses assigned to the story in ``framework``."""
    return assigned(db, ASSIGNMENTS, story_id, framework)


def _assign(db: Session, row: Story, framework: str, payload: StoryPayload) -> None:
    """Replace the controls and clauses a save names, in ``framework`` only."""
    assign(
        db,
        ASSIGNMENTS,
        row.id,
        framework,
        controls=payload.controls,
        clauses=payload.clauses,
    )


def _history(db: Session, row: Story, framework: str, **extra) -> dict:
    """What the changelog keeps of a story: its fields and assignments."""
    controls, clauses = _assigned(db, row.id, framework)
    return {
        **summary(row, **extra),
        "framework": framework,
        "controls": [control["ref"] for control in controls],
        "clauses": [clause["ref"] for clause in clauses],
    }


def story_controls(db: Session, story_id, framework: str) -> list[dict]:
    """Every control of ``framework`` the story bears on: those assigned to
    it and those its events map to."""
    event_ids = [
        row[0]
        for row in db.query(StoryItem.entity_id)
        .filter(StoryItem.story_id == story_id, StoryItem.kind == "event")
        .limit(MAX_ITEMS)
        .all()
    ]
    seen: dict = {
        control["id"]: control for control in _assigned(db, story_id, framework)[0]
    }
    for controls in _event_controls(db, event_ids, framework).values():
        for control in controls:
            seen.setdefault(control["id"], control)
    return sorted(seen.values(), key=lambda c: (c["ref"], c["id"]))


def _item_out(db, user, item: StoryItem, framework: str, controls_by_event: dict):
    base = {
        "id": str(item.id),
        "kind": item.kind,
        "kind_label": KIND_LABELS[item.kind],
        "position": item.position,
        "x": item.x,
        "y": item.y,
    }
    if item.kind == "event_range" and _reads_events(db, user):
        return {
            **base,
            "entity_id": None,
            "label": item.label,
            "note": item.note,
            "occurred_at": iso_or_none(item.occurred_at or item.range_start),
            "title": item.label or _range_title(item),
            "url": _range_page(item),
            "range": _range_out(db, user, item),
            "withheld": False,
        }
    if item.kind == "note":
        return {
            **base,
            "entity_id": None,
            "label": item.label,
            "note": item.note,
            "occurred_at": iso_or_none(item.occurred_at),
            "title": item.label or "Note",
            "url": None,
            "withheld": False,
        }
    record = (
        None
        if item.kind == "event_range"
        else _resolve(db, user, item.kind, item.entity_id)
    )
    if record is None:
        return {
            **base,
            "entity_id": None,
            "label": "",
            "note": "",
            "occurred_at": None,
            "title": f"{KIND_LABELS[item.kind]} you cannot view",
            "url": None,
            "withheld": True,
        }
    occurred = item.occurred_at
    if item.kind == "event":
        occurred = occurred or record.timestamp
        detail = {
            "title": record.summary,
            "url": record_types.page("event", record.id),
            "source": record.source,
            "system": record.system,
            "controls": controls_by_event.get(record.id, []),
        }
    else:
        summary = target_summary(item.kind, record)
        detail = {"title": summary["title"], "url": summary["url"]}
    return {
        **base,
        "entity_id": str(item.entity_id),
        "label": item.label,
        "note": item.note,
        "occurred_at": iso_or_none(occurred),
        "withheld": False,
        **detail,
    }


def _range_title(item: StoryItem) -> str:
    start, end = item.range_start, item.range_end
    assert start is not None and end is not None  # ck_story_item_range
    return f"Events from {start:%Y-%m-%d %H:%M} to {end:%Y-%m-%d %H:%M} UTC"


def _range_page(item: StoryItem) -> str | None:
    """The Events page showing an event range, or None when its address
    would be longer than a link Keen keeps."""
    kept = item.range_filters or {}
    params = [
        ("framework", kept.get("framework")),
        ("start_ts", iso_utc(item.range_start)),
        ("end_ts", iso_utc(item.range_end)),
        *((name, kept.get(name)) for name in RANGE_LISTS),
        *(("f", condition) for condition in kept.get("f", [])),
        ("unmapped", "true" if kept.get("unmapped") else None),
    ]
    query = urlencode([(name, value) for name, value in params if value])
    try:
        return local_link("/events.html", query, label="Event range link")
    except DomainError:
        return None


def _range_out(db: Session, user: User, item: StoryItem) -> dict:
    """An event range's window and filters, and how many of its events the
    reader may see. A range with a regular expression is left uncounted, so
    reading its story never runs a pattern scan."""
    filters = _stored_filters(item)
    kept = item.range_filters or {}
    return {
        "start_ts": iso_utc(item.range_start),
        "end_ts": iso_utc(item.range_end),
        "framework": kept.get("framework"),
        "filters": {name: value for name, value in kept.items() if name != "framework"},
        "event_count": None if filters.uses_regex else count_events(db, user, filters),
    }


def summary(row: Story, *, created_by: str | None = None, item_count=None) -> dict:
    return {
        "id": str(row.id),
        "title": row.title,
        "summary": row.summary,
        "status": row.status,
        "version": row.version,
        "created_by_user_id": str(row.created_by_user_id)
        if row.created_by_user_id
        else None,
        "created_by": created_by,
        "created_at": row.created_at.isoformat(),
        "updated_at": row.updated_at.isoformat(),
        "item_count": item_count,
    }


def _username(db: Session, user_id) -> str | None:
    if not user_id:
        return None
    return db.query(User.username).filter(User.id == user_id).scalar()


def output(db: Session, user: User, row: Story, framework: str) -> dict:
    items = (
        db.query(StoryItem)
        .filter(StoryItem.story_id == row.id)
        .order_by(StoryItem.position, StoryItem.id)
        .limit(MAX_ITEMS)
        .all()
    )
    event_ids = [item.entity_id for item in items if item.kind == "event"]
    controls_by_event = _event_controls(db, event_ids, framework)
    order = {item.id: index for index, item in enumerate(items)}
    links = sorted(
        db.query(StoryLink).filter(StoryLink.story_id == row.id).limit(MAX_LINKS).all(),
        key=lambda link: (
            order.get(link.from_item_id, MAX_ITEMS),
            order.get(link.to_item_id, MAX_ITEMS),
        ),
    )
    out = summary(
        row, created_by=_username(db, row.created_by_user_id), item_count=len(items)
    )
    out["framework"] = framework
    out["can_edit"] = can_edit(db, user, row)
    out["items"] = [
        _item_out(db, user, item, framework, controls_by_event) for item in items
    ]
    out["links"] = [
        {
            "id": str(link.id),
            "from_item_id": str(link.from_item_id),
            "to_item_id": str(link.to_item_id),
            "label": link.label,
        }
        for link in links
    ]
    controls: dict = {}
    for item in out["items"]:
        for control in item.get("controls") or []:
            controls.setdefault(control["id"], control)
    out["controls"] = sorted(controls.values(), key=lambda c: (c["ref"], c["id"]))
    out["linked_controls"], out["linked_clauses"] = _assigned(db, row.id, framework)
    return out


def _note(db, row, action, detail, user, context):
    """A changelog entry for a change inside the story, named by its title."""
    record_change(
        db,
        "story",
        row.id,
        action,
        {"title": row.title},
        {"title": row.title, **detail},
        user,
        context,
    )


# --- Reads --------------------------------------------------------------------


def _listing(db: Session, user: User, rows: list[Story]) -> list[dict]:
    """Stories as list entries, with their item counts and authors."""
    ids = [row.id for row in rows]
    counts: dict[uuid.UUID, int] = dict(
        db.query(StoryItem.story_id, func.count(StoryItem.id))
        .filter(StoryItem.story_id.in_(ids))
        .group_by(StoryItem.story_id)
        .tuples()
        .all()
        if ids
        else []
    )
    names: dict[uuid.UUID, str] = dict(
        db.query(User.id, User.username)
        .filter(
            User.id.in_(
                {row.created_by_user_id for row in rows if row.created_by_user_id}
            )
        )
        .tuples()
        .all()
        if rows
        else []
    )
    return [
        {
            **summary(
                row,
                created_by=names.get(row.created_by_user_id)
                if row.created_by_user_id
                else None,
                item_count=int(counts.get(row.id, 0)),
            ),
            "can_edit": can_edit(db, user, row),
        }
        for row in rows
    ]


def get_story(*, story_id, framework, user, db):
    require_read(db, user)
    return output(db, user, _story_or_404(db, story_id), framework_parameter(framework))


def list_stories(*, user, db, q="", status="", limit=50, offset=0):
    require_read(db, user)
    qry = db.query(Story)
    if status:
        if status not in STATUSES:
            raise DomainError(400, "Unknown status")
        qry = qry.filter(Story.status == status)
    if q:
        needle = f"%{q[:256]}%"
        qry = qry.filter(or_(Story.title.ilike(needle), Story.summary.ilike(needle)))
    total = qry.count()
    limit, offset = min(max(limit, 1), 200), max(offset, 0)
    rows = (
        qry.order_by(Story.updated_at.desc(), Story.id)
        .offset(offset)
        .limit(limit)
        .all()
    )
    return {
        "items": _listing(db, user, rows),
        "total": total,
        "limit": limit,
        "offset": offset,
    }


def related_stories(*, kind, entity_id, user, db):
    """The stories that include one record, or are assigned to one control or
    clause, for that record's own page.

    The caller must be able to read the record itself, as they can on its
    page, so the list never confirms that a record they cannot see belongs to
    a story.
    """
    require_read(db, user)
    if kind in LINK_KINDS:
        return _assigned_stories(db, user, kind, entity_id)
    if kind not in KINDS or kind in UNLINKED_KINDS:
        raise DomainError(400, "Unknown story item kind")
    record_id = try_uuid(entity_id)
    record = _resolve(db, user, kind, record_id) if record_id else None
    if record is None:
        raise DomainError(404, f"{KIND_LABELS[kind]} not found")
    rows = (
        db.query(Story)
        .join(StoryItem, StoryItem.story_id == Story.id)
        .filter(StoryItem.kind == kind, StoryItem.entity_id == record.id)
        .order_by(Story.updated_at.desc(), Story.id)
        .limit(MAX_RELATED)
        .all()
    )
    return {
        "kind": kind,
        "entity_id": str(record.id),
        "items": _listing(db, user, rows),
    }


def _assigned_stories(db: Session, user: User, kind: str, entity_id) -> dict:
    """The stories assigned to one control or clause, for its own page."""
    model = ControlItem if kind == "control" else FrameworkClause
    link, column = assigned_to(ASSIGNMENTS, kind)
    record_id = try_uuid(entity_id)
    if record_id is None or db.get(model, record_id) is None:
        raise DomainError(404, f"{LINK_KINDS[kind]} not found")
    rows = (
        db.query(Story)
        .join(link, link.story_id == Story.id)
        .filter(column == record_id)
        .order_by(Story.updated_at.desc(), Story.id)
        .limit(MAX_RELATED)
        .all()
    )
    return {
        "kind": kind,
        "entity_id": str(record_id),
        "items": _listing(db, user, rows),
    }


def choices(*, kind, q, user, db):
    """Readable ISMS records and risks to add to a story."""
    require_manage(db, user)
    if kind not in RECORD_KINDS:
        raise DomainError(400, "Unknown story item kind")
    return {"items": search_targets(db, user, kind, q, limit=50)}


def changelog(*, story_id, limit, offset, user, db):
    require_read(db, user)
    row = _story_or_404(db, story_id)
    return list_entity_changelogs(
        db,
        reader=Reader(db, user),
        entity_type="story",
        entity_id=row.id,
        limit=limit,
        offset=offset,
    )


# --- Writes -------------------------------------------------------------------


def _next_position(db: Session, story_id) -> int:
    current = (
        db.query(func.max(StoryItem.position))
        .filter(StoryItem.story_id == story_id)
        .scalar()
    )
    return int(current) + 1 if current is not None else 0


def _add_items(
    db: Session, user: User, row: Story, drafts: list[DraftItem], framework: str
) -> int:
    """Add the drafts the story lacks; returns how many were added."""
    for draft in drafts:
        _require_record(db, user, draft)
    ranges = {
        index: _range_filters(draft.range, framework)
        for index, draft in enumerate(drafts)
        if draft.range is not None
    }
    existing = {
        (kind, entity_id)
        for kind, entity_id in db.query(StoryItem.kind, StoryItem.entity_id)
        .filter(StoryItem.story_id == row.id, StoryItem.entity_id.is_not(None))
        .all()
    }
    count = (
        db.query(func.count(StoryItem.id)).filter(StoryItem.story_id == row.id).scalar()
    )
    held_ranges = (
        db.query(func.count(StoryItem.id))
        .filter(StoryItem.story_id == row.id, StoryItem.kind == "event_range")
        .scalar()
    )
    if held_ranges + len(ranges) > MAX_RANGES:
        raise DomainError(400, f"A story holds up to {MAX_RANGES} event ranges")
    position = _next_position(db, row.id)
    added = 0
    for index, draft in enumerate(drafts):
        key = (draft.kind, draft.entity_id)
        if draft.entity_id is not None:
            if key in existing:
                continue
            existing.add(key)
        if count + added >= MAX_ITEMS:
            raise DomainError(
                400,
                f"Too many items for this story: it holds up to {MAX_ITEMS}, "
                f"and has room for {MAX_ITEMS - count} more. Choose fewer "
                "events or a shorter range.",
            )
        span = draft.range
        db.add(
            StoryItem(
                story_id=row.id,
                kind=draft.kind,
                entity_id=draft.entity_id,
                label=clean_text(draft.label, max_len=256, label="label"),
                note=clean_text(draft.note, max_len=4000, label="note"),
                occurred_at=_naive(draft.occurred_at)
                or (_naive(span.start_ts) if span else None),
                range_start=_naive(span.start_ts) if span else None,
                range_end=_naive(span.end_ts) if span else None,
                range_filters=ranges.get(index),
                position=position,
                x=MARGIN + (position % COLUMNS) * COLUMN_WIDTH,
                y=MARGIN + (position // COLUMNS) * ROW_HEIGHT,
            )
        )
        position += 1
        added += 1
    return added


def create_story(*, payload: StoryPayload, framework, user, db, context):
    row = build_story(
        payload=payload, framework=framework, user=user, db=db, context=context
    )
    db.commit()
    return output(db, user, row, framework_parameter(framework))


def build_story(*, payload: StoryPayload, framework, user, db, context) -> Story:
    """Create a story in the caller's transaction, which commits it; a domain
    operation that makes a story alongside its own change uses this."""
    require_manage(db, user)
    now = _utcnow()
    row = Story(
        title=clean_text(
            payload.title, max_len=256, label="title", required=True, single_line=True
        ),
        summary=clean_text(payload.summary, max_len=20000, label="summary"),
        status=payload.status or "open",
        version=1,
        created_by_user_id=user.id,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    db.flush()
    fw = framework_parameter(framework)
    added = _add_items(db, user, row, payload.items or [], fw)
    _assign(db, row, fw, payload)
    after = _history(db, row, fw, item_count=added)
    record_change(db, "story", row.id, "created", None, after, user, context)
    return row


def update_story(*, story_id, payload: StoryPayload, framework, user, db, context):
    row = _editable_story(db, user, story_id)
    require_version(row.version, payload.expected_version, "story")
    if payload.items is not None:
        raise DomainError(400, "Use the items action to add items to a story")
    fw = framework_parameter(framework)
    before = _history(db, row, fw)
    if payload.title is not None:
        row.title = clean_text(
            payload.title, max_len=256, label="title", required=True, single_line=True
        )
    if payload.summary is not None:
        row.summary = clean_text(payload.summary, max_len=20000, label="summary")
    if payload.status is not None:
        row.status = payload.status
    _assign(db, row, fw, payload)
    row.version += 1
    row.updated_at = _utcnow()
    record_change(
        db, "story", row.id, "updated", before, _history(db, row, fw), user, context
    )
    db.commit()
    return output(db, user, row, fw)


def delete_story(*, story_id, expected_version, user, db, context):
    row = _editable_story(db, user, story_id)
    require_version(row.version, expected_version, "story")
    record_change(db, "story", row.id, "deleted", summary(row), None, user, context)
    # Items and links cascade with the story; its comment threads go with it
    # through the database's trigger.
    db.delete(row)
    db.commit()
    return {"ok": True}


def add_items(*, story_id, payload: ItemsPayload, framework, user, db, context):
    row = _editable_story(db, user, story_id)
    require_version(row.version, payload.expected_version, "story")
    added = _add_items(db, user, row, payload.items, framework_parameter(framework))
    row.version += 1
    row.updated_at = _utcnow()
    _note(
        db,
        row,
        "items_added",
        {"items_added": added, "kinds": sorted({d.kind for d in payload.items})},
        user,
        context,
    )
    db.commit()
    return output(db, user, row, framework_parameter(framework))


def _item_or_404(db: Session, row: Story, item_id) -> StoryItem:
    iid = try_uuid(item_id)
    item = (
        db.query(StoryItem)
        .filter(StoryItem.story_id == row.id, StoryItem.id == iid)
        .one_or_none()
        if iid
        else None
    )
    if item is None:
        raise DomainError(404, "Story item not found")
    return item


def update_item(
    *, story_id, item_id, payload: ItemPayload, framework, user, db, context
):
    row = _editable_story(db, user, story_id)
    require_version(row.version, payload.expected_version, "story")
    item = _item_or_404(db, row, item_id)
    if payload.label is not None:
        item.label = clean_text(payload.label, max_len=256, label="label")
    if payload.note is not None:
        item.note = clean_text(payload.note, max_len=4000, label="note")
    if payload.clear_occurred_at:
        item.occurred_at = None
    elif payload.occurred_at is not None:
        item.occurred_at = _naive(payload.occurred_at)
    if item.kind == "note" and not item.label and not item.note:
        raise DomainError(400, "A note needs a label or text")
    row.version += 1
    row.updated_at = _utcnow()
    _note(
        db,
        row,
        "item_updated",
        {"item_id": str(item.id), "kind": item.kind},
        user,
        context,
    )
    db.commit()
    return output(db, user, row, framework_parameter(framework))


def remove_item(*, story_id, item_id, expected_version, framework, user, db, context):
    row = _editable_story(db, user, story_id)
    require_version(row.version, expected_version, "story")
    item = _item_or_404(db, row, item_id)
    db.query(StoryLink).filter(
        StoryLink.story_id == row.id,
        or_(StoryLink.from_item_id == item.id, StoryLink.to_item_id == item.id),
    ).delete(synchronize_session=False)
    kind = item.kind
    db.delete(item)
    row.version += 1
    row.updated_at = _utcnow()
    _note(db, row, "item_removed", {"item_id": item_id, "kind": kind}, user, context)
    db.commit()
    return output(db, user, row, framework_parameter(framework))


def save_layout(*, story_id, payload: LayoutPayload, framework, user, db, context):
    """Replace box positions and links; every id must belong to this story."""
    row = _editable_story(db, user, story_id)
    require_version(row.version, payload.expected_version, "story")
    items = {
        item.id: item
        for item in db.query(StoryItem).filter(StoryItem.story_id == row.id).all()
    }
    for position in payload.positions:
        item = items.get(position.item_id)
        if item is None:
            raise DomainError(400, "Position refers to an item outside this story")
        item.x, item.y = position.x, position.y
    seen = set()
    for link in payload.links:
        if link.from_item_id == link.to_item_id:
            raise DomainError(400, "A link joins two different items")
        if link.from_item_id not in items or link.to_item_id not in items:
            raise DomainError(400, "Link refers to an item outside this story")
        key = (link.from_item_id, link.to_item_id)
        if key in seen:
            raise DomainError(400, "Links between the same items are listed once")
        seen.add(key)
    db.query(StoryLink).filter(StoryLink.story_id == row.id).delete(
        synchronize_session=False
    )
    for link in payload.links:
        db.add(
            StoryLink(
                story_id=row.id,
                from_item_id=link.from_item_id,
                to_item_id=link.to_item_id,
                label=clean_text(link.label, max_len=128, label="link label"),
            )
        )
    row.version += 1
    row.updated_at = _utcnow()
    _note(
        db,
        row,
        "layout_saved",
        {"positions": len(payload.positions), "links": len(payload.links)},
        user,
        context,
    )
    db.commit()
    return output(db, user, row, framework_parameter(framework))
