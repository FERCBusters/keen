"""Incidents: the working record of an incident, from detection to resolution.

An incident has a title, a status, rich-text notes kept as it unfolds, the
Keen accounts working on it (one incident coordinator, subject-matter experts
and others), the events and stories it gathers, the documents, assets and
risks it relates to, the controls and clauses of each framework it bears on,
and links to outside pages such as a supplier's status page or a ticket.

Permissions:

- ``incident.read`` views every incident.
- ``incident.manage`` views, creates and edits every incident.
- ``incident.delete`` deletes the incidents its holder can read.

The people named on an incident read that incident, from the Incidents page,
whatever their permissions; only ``incident.manage`` names them, and it
reads every incident already. That access stays with the signed-in account:
an MCP connection reads incidents with the ``incident.read`` scope alone.

Files attached to an incident are checked by the shared attachment rules
(``app.services.attachments``), read and downloaded by the incident's readers,
and added or removed with ``incident.manage``. Removing one, or the incident,
queues its stored object for the retention worker.

An incident is a container, so a reader sees each event, story and related
record only when they can read it themselves: events need ``events.read`` and
diary visibility, stories ``stories.read``, risks their own read rule and
documents and assets ISMS read access. Events and stories a reader cannot see
stay as placeholders without their identifier or title, and related records
they cannot see are left out. Linking a record needs the same read access, and
a save keeps the links its author cannot see. Controls and clauses are the
framework's catalogue, which every signed-in person reads, so every reader of
the incident sees them.
"""

from __future__ import annotations

import os
import uuid
from typing import Annotated, Any, Literal

from mosp.core.datetime_utils import iso_or_none
from mosp.core.datetime_utils import utc_now_naive as _utcnow
from mosp.core.identifiers import try_uuid
from mosp.security.permissions import has_permission
from mosp.services.context import ChangeContext
from mosp.services.errors import DomainError
from mosp.services.text import clean_text
from mosp.services.uploads import Upload
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import ColumnElement, exists, false, func, true
from sqlalchemy.orm import QueryableAttribute, Session, contains_eager

from app.core.record_reference import reference
from app.db.models import (
    INCIDENT_LINK_TYPES,
    INCIDENT_ROLES,
    INCIDENT_STATUSES,
    ControlItem,
    FrameworkClause,
    Incident,
    IncidentAttachment,
    IncidentClauseLink,
    IncidentControlLink,
    IncidentEvent,
    IncidentLink,
    IncidentPerson,
    IncidentStory,
    IncidentUrl,
    Story,
    User,
)
from app.db.session import track_unpublished_object
from app.security.links import external_url as validate_external_url
from app.services import record_types
from app.services.attachments import checked_attachments
from app.services.audits.validation import clean_rich_text
from app.services.entity_changelog import (
    list_entity_changelogs,
    record_entity_changelog,
)
from app.services.exports import Export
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
    TITLE_CHARS,
    replace_links,
    resolve_target,
    search_targets,
    target_summary,
)
from app.services.stories import can_read_stories, readable_event
from app.storage.filenames import (
    content_disposition_attachment,
    kept_filename,
    safe_download_ext,
)
from app.storage.s3 import (
    StoredObject,
    get_object_stream,
    iter_stream,
    parse_s3_uri,
    put_file,
)

ENTITY = "incident"
STATUSES = INCIDENT_STATUSES
STATUS_LABELS = {
    "new": "New",
    "in_progress": "In progress",
    "pending_review": "Pending review",
    "waiting": "Waiting",
    "resolved": "Resolved",
}
ROLES = INCIDENT_ROLES
ROLE_LABELS = {
    "coordinator": "Incident coordinator",
    "sme": "Subject-matter expert",
    "other": "Other",
}
LINK_TYPES = INCIDENT_LINK_TYPES
# Records an incident gathers, as opposed to the records it relates to.
RECORD_KINDS = ("event", "story")
# The kinds of record whose own page lists the incidents that include it.
RELATED_KINDS = (*RECORD_KINDS, *LINK_TYPES, "control", "clause")
KIND_LABELS = {
    "event": "Event",
    "story": "Story",
    "document": "Document",
    "asset": "Asset",
    "risk": "Risk",
    "control": "Control",
    "clause": "Clause",
}
MAX_EVENTS = 500
MAX_STORIES = 100
MAX_LINKS = 200
MAX_URLS = 50
MAX_PEOPLE = 100
NOTES_MAX = 100000
# The incidents listed on one record's page.
MAX_RELATED = 200
# The files one incident keeps; each request adds at most MAX_ATTACHMENTS.
MAX_INCIDENT_ATTACHMENTS = 100
ASSIGNMENTS = Assignments(IncidentControlLink, IncidentClauseLink, "incident_id")

Status = Literal["new", "in_progress", "pending_review", "waiting", "resolved"]
LinkType = Literal["document", "asset", "risk"]
RecordKind = Literal["event", "story", "document", "asset", "risk"]
# A control or clause, by its id or its reference in the framework.
Reference = Annotated[str, Field(min_length=1, max_length=128)]


class UrlPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field("", max_length=256)
    url: str = Field(min_length=1, max_length=2048)

    @field_validator("url")
    @classmethod
    def _checked(cls, value: str) -> str:
        # The shared check answers None for a blank address.
        checked = validate_external_url(value)
        if not checked:
            raise ValueError("A link needs an address")
        return checked


class DraftLink(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target_type: LinkType
    target_id: uuid.UUID


class IncidentPayload(BaseModel):
    """A new incident, or the fields a save changes; a field left out stays."""

    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(None, min_length=1, max_length=256)
    status: Status | None = None
    notes: str | None = Field(None, max_length=NOTES_MAX)
    coordinator_user_id: uuid.UUID | None = None
    sme_user_ids: list[uuid.UUID] | None = Field(None, max_length=MAX_PEOPLE)
    other_user_ids: list[uuid.UUID] | None = Field(None, max_length=MAX_PEOPLE)
    event_ids: list[uuid.UUID] | None = Field(None, max_length=MAX_EVENTS)
    story_ids: list[uuid.UUID] | None = Field(None, max_length=MAX_STORIES)
    relationships: list[DraftLink] | None = Field(None, max_length=MAX_LINKS)
    # The controls and clauses in the request's framework; a list replaces
    # the ones assigned there, and leaving it out keeps them.
    controls: list[Reference] | None = Field(None, max_length=MAX_ASSIGNED)
    clauses: list[Reference] | None = Field(None, max_length=MAX_ASSIGNED)
    links: list[UrlPayload] | None = Field(None, max_length=MAX_URLS)
    expected_version: int | None = Field(None, ge=1)


class DraftRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: RecordKind
    entity_id: uuid.UUID


class RecordsPayload(BaseModel):
    """Records to add to an incident from their own pages or the Events list."""

    model_config = ConfigDict(extra="forbid")
    records: list[DraftRecord] = Field(min_length=1, max_length=MAX_EVENTS)
    expected_version: int = Field(ge=1)


# --- Access -------------------------------------------------------------------


def can_read_all(db: Session, user: User) -> bool:
    return has_permission(db, user, "incident.read") or can_manage(db, user)


def can_manage(db: Session, user: User) -> bool:
    return has_permission(db, user, "incident.manage")


def _participant(db: Session, user: User, incident_id) -> bool:
    """Whether ``user`` is named on the incident, and reads it for that.

    A connection acts with its scopes alone, never by being named.
    """
    if user.scope_limited:
        return False
    return (
        db.query(IncidentPerson.incident_id)
        .filter_by(incident_id=incident_id, user_id=user.id)
        .first()
        is not None
    )


def is_on_any(db: Session, user: User) -> bool:
    """Whether ``user`` is named on an incident, which they then read."""
    return db.query(exists().where(IncidentPerson.user_id == user.id)).scalar()


def can_read(db: Session, user: User, row: Incident) -> bool:
    return can_read_all(db, user) or _participant(db, user, row.id)


def readable_condition(
    db: Session, user: User, incident_id: QueryableAttribute[uuid.UUID] = Incident.id
) -> ColumnElement[bool]:
    """The incidents ``user`` reads, as SQL, by the rule ``can_read`` applies
    to one: every incident for its readers; for anyone else, those naming
    them, and for a connection none by being named (``_participant``). Lists,
    record pages and the Map all select incidents by it.

    ``incident_id`` is the column naming the incident in the rows filtered:
    an incident's own id, or a table's that refers to one. The condition is
    tied to that column, so it never admits a row by another incident's people.
    """
    if can_read_all(db, user):
        return true()
    if user.scope_limited:
        return false()
    return exists().where(
        IncidentPerson.incident_id == incident_id,
        IncidentPerson.user_id == user.id,
    )


def can_delete(db: Session, user: User, row: Incident) -> bool:
    return has_permission(db, user, "incident.delete") and can_read(db, user, row)


def require_manage(db: Session, user: User) -> None:
    if not can_manage(db, user):
        raise DomainError(403, "incident.manage permission required")


def _incident(db: Session, incident_id, *, lock: bool = False) -> Incident:
    return _by_id_or_404(db, Incident, str(incident_id), "Incident", lock=lock)


def _readable(db: Session, user: User, incident_id) -> Incident:
    """The incident, or the same refusal whether it is missing or withheld."""
    rid = try_uuid(str(incident_id))
    row = db.get(Incident, rid) if rid else None
    if row is None or not can_read(db, user, row):
        raise DomainError(404, "Incident not found")
    return row


def _editable(db: Session, user: User, incident_id, expected: int | None) -> Incident:
    """The incident, row-locked and at the version the caller last read.

    Every change holds the row lock until it commits, so overlapping edits run
    in turn and each checks the version the previous one left.
    """
    require_manage(db, user)
    row = _incident(db, incident_id, lock=True)
    if expected is None or row.version != expected:
        raise DomainError(409, "This incident changed. Reload before saving.")
    return row


# --- Records an incident gathers ------------------------------------------------


def _reads_stories(db: Session, user: User) -> bool:
    from app.services.features import state

    return state(db).enabled("stories") and can_read_stories(db, user)


def _readable_story(db: Session, user: User, story_id) -> Story | None:
    return db.get(Story, story_id) if _reads_stories(db, user) else None


def _require_record(db: Session, user: User, kind: str, entity_id) -> None:
    """Linking an event or story needs it, readable by the person linking it."""
    if _withheld(db, user, kind, entity_id):
        raise DomainError(404, f"{KIND_LABELS[kind]} not available")


RECORD_TABLES: dict[str, tuple[Any, str, int]] = {
    "event": (IncidentEvent, "event_id", MAX_EVENTS),
    "story": (IncidentStory, "story_id", MAX_STORIES),
}


def _record_ids(db: Session, kind: str, incident_id) -> list[uuid.UUID]:
    model, column, limit = RECORD_TABLES[kind]
    return [
        record_id
        for (record_id,) in db.query(getattr(model, column))
        .filter(model.incident_id == incident_id)
        .order_by(getattr(model, column))
        .limit(limit)
    ]


def _withheld(db: Session, user: User, kind: str, record_id) -> bool:
    if kind == "event":
        return readable_event(db, user, record_id) is None
    return _readable_story(db, user, record_id) is None


def _replace_records(
    db: Session, user: User, row: Incident, kind: str, wanted: list[uuid.UUID]
) -> bool:
    """Make the incident's events or stories ``wanted``; whether they changed.

    The ones the caller cannot read are not theirs to see or remove, so they
    stay whatever the save names.
    """
    model, column, limit = RECORD_TABLES[kind]
    current = set(_record_ids(db, kind, row.id))
    kept = {rid for rid in current if _withheld(db, user, kind, rid)}
    target = set(wanted) | kept
    for record_id in target - current:
        _require_record(db, user, kind, record_id)
    if len(target) > limit:
        raise DomainError(400, f"An incident holds up to {limit} {kind}s")
    removed, added = current - target, target - current
    if removed:
        db.query(model).filter(
            model.incident_id == row.id, getattr(model, column).in_(removed)
        ).delete(synchronize_session=False)
    for record_id in sorted(added, key=str):
        db.add(model(incident_id=row.id, **{column: record_id}))
    db.flush()
    return bool(removed or added)


def _event_out(db: Session, user: User, event_id) -> dict[str, Any]:
    event = readable_event(db, user, event_id)
    if event is None:
        return {"id": None, "title": "Event you cannot view", "withheld": True}
    return {
        **reference(event, "source", "system", "timestamp"),
        "title": event.summary[:TITLE_CHARS],
        "url": record_types.page("event", event.id),
        "withheld": False,
    }


def _story_out(db: Session, user: User, story_id) -> dict[str, Any]:
    story = _readable_story(db, user, story_id)
    if story is None:
        return {"id": None, "title": "Story you cannot view", "withheld": True}
    return {
        **reference(story, "title", "status"),
        "url": record_types.page("story", story.id),
        "withheld": False,
    }


# --- People ---------------------------------------------------------------------


def _people(db: Session, incident_id) -> dict[str, list[User]]:
    rows = (
        db.query(IncidentPerson)
        .filter(IncidentPerson.incident_id == incident_id)
        .join(IncidentPerson.user)
        .options(contains_eager(IncidentPerson.user))
        .order_by(User.username, User.id)
        .all()
    )
    out: dict[str, list[User]] = {role: [] for role in ROLES}
    for person in rows:
        out[person.role].append(person.user)
    return out


def _wanted_people(payload: IncidentPayload, current) -> dict:
    """Each role's accounts after the save: a role the save names is replaced,
    the others stay."""
    fields = payload.model_fields_set
    out = {role: [user.id for user in current[role]] for role in ROLES}
    if "coordinator_user_id" in fields:
        coordinator = payload.coordinator_user_id
        out["coordinator"] = [coordinator] if coordinator else []
    if "sme_user_ids" in fields:
        out["sme"] = list(dict.fromkeys(payload.sme_user_ids or []))
    if "other_user_ids" in fields:
        out["other"] = list(dict.fromkeys(payload.other_user_ids or []))
    return out


def _replace_people(db: Session, row: Incident, wanted: dict) -> bool:
    """Name the incident's people; whether anyone was added, removed or moved."""
    roles: dict[uuid.UUID, str] = {}
    for role in ROLES:
        for user_id in wanted[role]:
            if user_id in roles:
                raise DomainError(400, "A person has one role on an incident")
            roles[user_id] = role
    current = {
        person.user_id: person.role
        for person in db.query(IncidentPerson).filter_by(incident_id=row.id)
    }
    if roles == current:
        return False
    added = set(roles) - set(current)
    if added:
        active = {
            user_id
            for (user_id,) in db.query(User.id).filter(
                User.id.in_(added), User.is_active.is_(True)
            )
        }
        if active != added:
            raise DomainError(400, "Choose active Keen accounts for the incident")
    db.query(IncidentPerson).filter_by(incident_id=row.id).delete(
        synchronize_session=False
    )
    db.flush()
    for user_id, role in roles.items():
        db.add(IncidentPerson(incident_id=row.id, user_id=user_id, role=role))
    db.flush()
    return True


# --- Outside links --------------------------------------------------------------


def _urls(db: Session, incident_id) -> list[IncidentUrl]:
    return (
        db.query(IncidentUrl)
        .filter(IncidentUrl.incident_id == incident_id)
        .order_by(IncidentUrl.position, IncidentUrl.id)
        .limit(MAX_URLS)
        .all()
    )


def _replace_urls(db: Session, row: Incident, links: list[UrlPayload]) -> None:
    db.query(IncidentUrl).filter_by(incident_id=row.id).delete(
        synchronize_session=False
    )
    for position, link in enumerate(links):
        db.add(
            IncidentUrl(
                incident_id=row.id,
                title=clean_text(
                    link.title, max_len=256, single_line=True, label="link title"
                ),
                url=link.url,
                position=position,
            )
        )
    db.flush()


# --- Attachments ----------------------------------------------------------------


def _attachments(db: Session, incident_id) -> list[IncidentAttachment]:
    return (
        db.query(IncidentAttachment)
        .filter(IncidentAttachment.incident_id == incident_id)
        # Files attached together are listed by name.
        .order_by(
            IncidentAttachment.uploaded_at,
            IncidentAttachment.filename,
            IncidentAttachment.id,
        )
        .limit(MAX_INCIDENT_ATTACHMENTS)
        .all()
    )


def _attachments_out(db: Session, incident_id) -> list[dict[str, Any]]:
    rows = _attachments(db, incident_id)
    if not rows:
        return []
    authors = {row.uploaded_by_user_id for row in rows}
    names: dict[uuid.UUID | None, str] = dict(
        db.query(User.id, User.username).filter(User.id.in_(authors)).tuples().all()
    )
    return [
        {
            **reference(row, "filename", "content_type", "size_bytes", "sha256"),
            "uploaded_by": names.get(row.uploaded_by_user_id),
            "uploaded_at": iso_or_none(row.uploaded_at),
            "download_url": (
                f"/api/v1/incidents/{incident_id}/attachments/{row.id}/download"
            ),
        }
        for row in rows
    ]


def _attachment(db: Session, incident: Incident, attachment_id) -> IncidentAttachment:
    """One of the incident's files, refused alike when it is missing or another
    incident's."""
    aid = try_uuid(str(attachment_id))
    row = db.get(IncidentAttachment, aid) if aid else None
    if row is None or row.incident_id != incident.id:
        raise DomainError(404, "Attachment not found")
    return row


def add_attachments(
    *,
    incident_id,
    files: list[Upload],
    framework: str,
    user: User,
    db: Session,
    context,
):
    """Attach files to an incident, all or none, under the shared rules.

    The files are checked and stored before the incident's row is locked, so
    no edit of the incident waits on storage; the lock then keeps its count of
    files within the limit when files arrive together. An object stored for a
    request that is refused there, or fails, is queued for deletion when its
    transaction ends. Attaching changes no field a save names, so it needs no
    version and leaves the version as it was.
    """
    require_manage(db, user)
    target = _incident(db, incident_id).id
    fw = framework_parameter(framework)
    # No transaction waits on the storage writes below.
    db.rollback()
    now = _utcnow()
    stored: list[tuple[str, str, StoredObject]] = []
    with checked_attachments(
        files, prefix="keen_incident_", noun="Incident attachment"
    ) as staged:
        if not staged:
            raise DomainError(400, "Choose a file to attach")
        for file in staged:
            filename = kept_filename(file.filename, "attachment")
            ext = safe_download_ext(os.path.splitext(filename)[1])
            key = f"incidents/{target}/{uuid.uuid4()}{ext}"
            with file.path.open("rb") as content:
                written = put_file(key, content, file.content_type)
            track_unpublished_object(db, written.uri)
            stored.append((filename, file.content_type, written))
    # The incident may have gone while the files were stored.
    row = _incident(db, target, lock=True)
    held = (
        db.query(func.count(IncidentAttachment.id))
        .filter(IncidentAttachment.incident_id == row.id)
        .scalar()
    )
    if held + len(stored) > MAX_INCIDENT_ATTACHMENTS:
        raise DomainError(
            400, f"An incident holds up to {MAX_INCIDENT_ATTACHMENTS} files"
        )
    for filename, content_type, written in stored:
        db.add(
            IncidentAttachment(
                incident_id=row.id,
                filename=filename,
                content_type=content_type,
                size_bytes=written.size_bytes,
                sha256=written.sha256,
                storage_uri=written.uri,
                uploaded_by_user_id=user.id,
                uploaded_at=now,
            )
        )
    row.updated_at = now
    _record(
        db,
        row,
        "attachments_added",
        {"title": row.title},
        {"title": row.title, "attachments": [name for name, _, _ in stored]},
        user,
        context,
    )
    db.commit()
    return output(db, user, row, fw)


def download_attachment(*, incident_id, attachment_id, user: User, db: Session):
    """One of the incident's files, for its readers, as a download."""
    incident = _readable(db, user, incident_id)
    row = _attachment(db, incident, attachment_id)
    try:
        bucket, key = parse_s3_uri(row.storage_uri)
        body = get_object_stream(bucket, key)["Body"]
    except Exception:
        # The storage error names locations and credentials the reader
        # should not see.
        raise DomainError(502, "Failed to fetch the attachment from storage")
    return Export(
        iter_stream(body),
        content_type=row.content_type,
        attributes={
            "Content-Disposition": content_disposition_attachment(row.filename),
            "X-Attachment-SHA256": row.sha256,
        },
    )


def remove_attachment(
    *, incident_id, attachment_id, framework: str, user: User, db: Session, context
):
    """Remove a file from an incident; its stored object goes with it."""
    from app.services.evidence_retention import queue_object

    require_manage(db, user)
    incident = _incident(db, incident_id, lock=True)
    row = _attachment(db, incident, attachment_id)
    queue_object(db, row.storage_uri)
    db.delete(row)
    incident.updated_at = _utcnow()
    _record(
        db,
        incident,
        "attachment_removed",
        {"title": incident.title, "attachment": row.filename},
        {"title": incident.title},
        user,
        context,
    )
    db.commit()
    return output(db, user, incident, framework_parameter(framework))


# --- Output ---------------------------------------------------------------------


def _user_ref(user: User) -> dict[str, Any]:
    return reference(user, "username")


def summary(row: Incident, people: dict[str, list[User]]) -> dict[str, Any]:
    coordinator = people["coordinator"]
    return {
        "id": str(row.id),
        "title": row.title,
        "status": row.status,
        "status_label": STATUS_LABELS[row.status],
        "version": row.version,
        "coordinator": _user_ref(coordinator[0]) if coordinator else None,
        "smes": [_user_ref(user) for user in people["sme"]],
        "others": [_user_ref(user) for user in people["other"]],
        "created_by_user_id": str(row.created_by_user_id)
        if row.created_by_user_id
        else None,
        "created_at": iso_or_none(row.created_at),
        "updated_at": iso_or_none(row.updated_at),
    }


def _username(db: Session, user_id) -> str | None:
    if not user_id:
        return None
    return db.query(User.username).filter(User.id == user_id).scalar()


def output(db: Session, user: User, row: Incident, framework: str) -> dict[str, Any]:
    out = summary(row, _people(db, row.id))
    out["notes"] = row.notes
    out["created_by"] = _username(db, row.created_by_user_id)
    out["framework"] = framework
    out["can_edit"] = can_manage(db, user)
    out["can_delete"] = can_delete(db, user, row)
    out["events"] = [
        _event_out(db, user, event_id) for event_id in _record_ids(db, "event", row.id)
    ]
    out["stories"] = [
        _story_out(db, user, story_id) for story_id in _record_ids(db, "story", row.id)
    ]
    out["relationships"] = []
    for link in (
        db.query(IncidentLink)
        .filter_by(incident_id=row.id)
        .order_by(IncidentLink.target_type, IncidentLink.target_id)
        .limit(MAX_LINKS)
    ):
        target = resolve_target(
            db, user, link.target_type, link.target_id, required=False
        )
        if target is not None:
            out["relationships"].append(target_summary(link.target_type, target))
    out["links"] = [reference(link, "title", "url") for link in _urls(db, row.id)]
    out["attachments"] = _attachments_out(db, row.id)
    out["controls"], out["clauses"] = assigned(db, ASSIGNMENTS, row.id, framework)
    return out


def _history(db: Session, row: Incident, framework: str) -> dict[str, Any]:
    """What the changelog keeps of an incident.

    Events, stories and related records are counted, never named: their
    titles are read with each reader's own access.
    """
    people = _people(db, row.id)
    controls, clauses = assigned(db, ASSIGNMENTS, row.id, framework)
    return {
        "title": row.title,
        "status": row.status,
        "version": row.version,
        "notes_characters": len(row.notes),
        "coordinator": [user.username for user in people["coordinator"]],
        "smes": [user.username for user in people["sme"]],
        "others": [user.username for user in people["other"]],
        "events": len(_record_ids(db, "event", row.id)),
        "stories": len(_record_ids(db, "story", row.id)),
        "relationships": db.query(IncidentLink).filter_by(incident_id=row.id).count(),
        "links": [link.url for link in _urls(db, row.id)],
        "framework": framework,
        "controls": [control["ref"] for control in controls],
        "clauses": [clause["ref"] for clause in clauses],
    }


def _record(db, row, action, before, after, user, context: ChangeContext | None):
    record_entity_changelog(
        db,
        entity_type=ENTITY,
        entity_id=row.id,
        action=action,
        before=before,
        after=after,
        user=user,
        request_method=context.method if context else None,
        request_path=context.path if context else None,
    )


# --- Reads ----------------------------------------------------------------------


def meta(*, user: User, db: Session):
    """What the incident form offers: statuses, roles and active accounts."""
    require_manage(db, user)
    users = (
        db.query(User)
        .filter(User.is_active.is_(True))
        .order_by(User.username, User.id)
        .all()
    )
    return {
        "statuses": [{"code": s, "label": STATUS_LABELS[s]} for s in STATUSES],
        "roles": [{"code": r, "label": ROLE_LABELS[r]} for r in ROLES],
        "link_types": list(LINK_TYPES),
        "users": [_user_ref(u) for u in users],
    }


def _listing(db: Session, rows: list[Incident]) -> list[dict[str, Any]]:
    ids = [row.id for row in rows]
    people: dict[uuid.UUID, dict[str, list[User]]] = {
        row.id: {role: [] for role in ROLES} for row in rows
    }
    for person in (
        db.query(IncidentPerson)
        .filter(IncidentPerson.incident_id.in_(ids))
        .join(IncidentPerson.user)
        .options(contains_eager(IncidentPerson.user))
        .order_by(User.username, User.id)
    ):
        people[person.incident_id][person.role].append(person.user)
    counts: dict[str, dict[uuid.UUID, int]] = {}
    for kind, (model, _, _) in RECORD_TABLES.items():
        counts[kind] = dict(
            db.query(model.incident_id, func.count())
            .filter(model.incident_id.in_(ids))
            .group_by(model.incident_id)
            .tuples()
            .all()
        )
    return [
        {
            **summary(row, people[row.id]),
            "event_count": counts["event"].get(row.id, 0),
            "story_count": counts["story"].get(row.id, 0),
        }
        for row in rows
    ]


def list_incidents(
    *,
    user: User,
    db: Session,
    q: str = "",
    status: str = "",
    mine: bool = False,
    limit: int = 50,
    offset: int = 0,
):
    # Without incident.read, a person lists the incidents that name them.
    qry = db.query(Incident).filter(readable_condition(db, user))
    if status:
        if status not in STATUSES:
            raise DomainError(400, "Unknown status")
        qry = qry.filter(Incident.status == status)
    if q:
        needle = f"%{q[:256]}%"
        qry = qry.filter(Incident.title.ilike(needle))
    if mine:
        qry = qry.filter(
            exists().where(
                IncidentPerson.incident_id == Incident.id,
                IncidentPerson.user_id == user.id,
            )
        )
    total = qry.count()
    limit, offset = min(max(limit, 1), 200), max(offset, 0)
    rows = (
        qry.order_by(Incident.updated_at.desc(), Incident.id)
        .offset(offset)
        .limit(limit)
        .all()
    )
    return {
        "items": _listing(db, rows),
        "total": total,
        "limit": limit,
        "offset": offset,
        "can_manage": can_manage(db, user),
    }


def get_incident(*, incident_id, framework: str, user: User, db: Session):
    row = _readable(db, user, incident_id)
    return output(db, user, row, framework_parameter(framework))


def changelog(*, incident_id, limit: int, offset: int, user: User, db: Session):
    row = _readable(db, user, incident_id)
    return list_entity_changelogs(
        db, entity_type=ENTITY, entity_id=row.id, limit=limit, offset=offset
    )


def _record_exists(db: Session, user: User, kind: str, entity_id) -> uuid.UUID:
    """The id of a record the caller can read, refused alike when it is
    missing or withheld, so the list never confirms a record they cannot see."""
    record_id = try_uuid(str(entity_id))
    found = False
    if record_id is not None:
        if kind == "control":
            found = db.get(ControlItem, record_id) is not None
        elif kind == "clause":
            found = db.get(FrameworkClause, record_id) is not None
        elif kind in RECORD_KINDS:
            found = not _withheld(db, user, kind, record_id)
        else:
            found = (
                resolve_target(db, user, kind, record_id, required=False) is not None
            )
    if not found or record_id is None:
        raise DomainError(404, f"{KIND_LABELS[kind]} not found")
    return record_id


def related_incidents(*, kind: str, entity_id: str, user: User, db: Session):
    """The incidents that include one record, relate to it or bear on one
    control or clause, for that record's own page."""
    if kind not in RELATED_KINDS:
        raise DomainError(400, "Unknown record kind")
    record_id = _record_exists(db, user, kind, entity_id)
    qry = db.query(Incident).filter(readable_condition(db, user))
    if kind in RECORD_KINDS:
        model, column, _ = RECORD_TABLES[kind]
        qry = qry.join(model, model.incident_id == Incident.id).filter(
            getattr(model, column) == record_id
        )
    elif kind in LINK_TYPES:
        qry = qry.join(IncidentLink, IncidentLink.incident_id == Incident.id).filter(
            IncidentLink.target_type == kind, IncidentLink.target_id == record_id
        )
    else:
        link, column = assigned_to(ASSIGNMENTS, kind)
        qry = qry.join(link, link.incident_id == Incident.id).filter(
            column == record_id
        )
    rows = (
        qry.order_by(Incident.updated_at.desc(), Incident.id).limit(MAX_RELATED).all()
    )
    return {
        "kind": kind,
        "entity_id": str(record_id),
        "items": _listing(db, rows),
        "can_manage": can_manage(db, user),
    }


def choices(*, kind: str, q: str, user: User, db: Session):
    """Stories, documents, assets and risks the caller can read, to link."""
    require_manage(db, user)
    if kind == "story":
        if not _reads_stories(db, user):
            raise DomainError(403, "stories.read permission required")
        qry = db.query(Story)
        if q:
            qry = qry.filter(Story.title.ilike(f"%{q[:256]}%"))
        rows = qry.order_by(Story.updated_at.desc(), Story.id).limit(50).all()
        return {"items": [_story_out(db, user, row.id) for row in rows]}
    if kind not in LINK_TYPES:
        raise DomainError(400, "Unknown record kind")
    return {"items": search_targets(db, user, kind, q, limit=50)}


# --- Writes ---------------------------------------------------------------------


def _apply(
    db: Session,
    user: User,
    row: Incident,
    payload: IncidentPayload,
    framework: str,
    *,
    new: bool,
) -> list[str]:
    """Save the fields and lists a payload names; the kinds of link it changed."""
    fields = payload.model_fields_set
    if "title" in fields or new:
        row.title = clean_text(
            payload.title, max_len=256, required=True, single_line=True, label="title"
        )
    if payload.status is not None:
        row.status = payload.status
    if "notes" in fields:
        row.notes = clean_rich_text(payload.notes, max_len=NOTES_MAX, label="notes")
    db.add(row)
    db.flush()
    changed = []
    if _replace_people(db, row, _wanted_people(payload, _people(db, row.id))):
        changed.append("people")
    for kind, ids in (("event", payload.event_ids), ("story", payload.story_ids)):
        if ids is not None and _replace_records(db, user, row, kind, ids):
            changed.append(f"{kind}s")
    if payload.relationships is not None:
        wanted = {(link.target_type, link.target_id) for link in payload.relationships}
        for kind, target_id in wanted:
            resolve_target(db, user, kind, target_id)
        if replace_links(
            db,
            user,
            IncidentLink,
            {"incident_id": row.id},
            wanted,
            limit=MAX_LINKS,
            noun="incident",
        ):
            changed.append("relationships")
    if payload.links is not None:
        _replace_urls(db, row, payload.links)
    assign(
        db,
        ASSIGNMENTS,
        row.id,
        framework,
        controls=payload.controls,
        clauses=payload.clauses,
    )
    return changed


def create_incident(
    *, payload: IncidentPayload, framework: str, user: User, db: Session, context
):
    row = build_incident(
        payload=payload, framework=framework, user=user, db=db, context=context
    )
    db.commit()
    return output(db, user, row, framework_parameter(framework))


def build_incident(
    *, payload: IncidentPayload, framework: str, user: User, db: Session, context
) -> Incident:
    """Create an incident in the caller's transaction, which commits it; a
    domain operation that opens an incident alongside its own change uses this."""
    require_manage(db, user)
    fw = framework_parameter(framework)
    now = _utcnow()
    row = Incident(
        title="",
        status=payload.status or "new",
        notes="",
        version=1,
        created_by_user_id=user.id,
        created_at=now,
        updated_at=now,
    )
    _apply(db, user, row, payload, fw, new=True)
    _record(db, row, "created", None, _history(db, row, fw), user, context)
    return row


def update_incident(
    *,
    incident_id,
    payload: IncidentPayload,
    framework: str,
    user: User,
    db: Session,
    context,
):
    row = _editable(db, user, incident_id, payload.expected_version)
    fw = framework_parameter(framework)
    before = _history(db, row, fw)
    changed = _apply(db, user, row, payload, fw, new=False)
    row.version += 1
    row.updated_at = _utcnow()
    db.flush()
    after = _history(db, row, fw)
    if changed:
        after["changed"] = changed
    _record(db, row, "updated", before, after, user, context)
    db.commit()
    return output(db, user, row, fw)


def add_records(
    *,
    incident_id,
    payload: RecordsPayload,
    framework: str,
    user: User,
    db: Session,
    context,
):
    """Link records to an incident, keeping those it already has."""
    row = _editable(db, user, incident_id, payload.expected_version)
    fw = framework_parameter(framework)
    added: dict[str, int] = {}
    for kind in RECORD_KINDS:
        drafts = [d.entity_id for d in payload.records if d.kind == kind]
        if drafts:
            current = _record_ids(db, kind, row.id)
            before = len(current)
            _replace_records(db, user, row, kind, [*current, *drafts])
            added[kind] = len(_record_ids(db, kind, row.id)) - before
    links = {(d.kind, d.entity_id) for d in payload.records if d.kind in LINK_TYPES}
    if links:
        current_links = {
            (link.target_type, link.target_id)
            for link in db.query(IncidentLink).filter_by(incident_id=row.id)
        }
        for kind, target_id in links - current_links:
            resolve_target(db, user, kind, target_id)
        before = len(current_links)
        replace_links(
            db,
            user,
            IncidentLink,
            {"incident_id": row.id},
            current_links | links,
            limit=MAX_LINKS,
            noun="incident",
        )
        added["relationship"] = len(current_links | links) - before
    row.version += 1
    row.updated_at = _utcnow()
    _record(
        db,
        row,
        "records_added",
        {"title": row.title},
        {"title": row.title, "added": added},
        user,
        context,
    )
    db.commit()
    return output(db, user, row, fw)


def delete_incident(
    *, incident_id, expected_version: int, user: User, db: Session, context
):
    row = _readable(db, user, incident_id)
    if not has_permission(db, user, "incident.delete"):
        raise DomainError(403, "incident.delete permission required")
    row = _incident(db, row.id, lock=True)
    if row.version != expected_version:
        raise DomainError(409, "This incident changed. Reload before saving.")
    _record(
        db,
        row,
        "deleted",
        {"title": row.title, "status": row.status},
        None,
        user,
        context,
    )
    from app.services.evidence_retention import queue_object

    # People, records, links, controls, clauses and attachments cascade with
    # the incident; the attachments' stored objects are queued for deletion.
    for attachment in db.query(IncidentAttachment).filter_by(incident_id=row.id):
        queue_object(db, attachment.storage_uri)
    db.delete(row)
    db.commit()
    return {"ok": True}
