"""ISMS meetings domain operations.

A meeting's agenda, minutes and notes keep every version
(``app.services.text_revisions``): ISMS readers read them, as they read the
meeting's change history, and ISMS managers restore an earlier one.
"""

from __future__ import annotations

import uuid

from mosp.core.datetime_utils import utc_now_naive as _utcnow
from mosp.core.identifiers import try_uuid
from mosp.security.permissions import permission_refused
from mosp.security.rich_text import rich_text_has_text
from mosp.services.concurrency import require_version
from mosp.services.context import ChangeContext
from mosp.services.errors import DomainError
from mosp.services.text import clean_rich_text, clean_text
from sqlalchemy.orm import Session

from app.db.models import IsmsMeeting, IsmsMeetingRevision, User
from app.services import inbox, text_revisions
from app.services.disclosure import EVERYTHING, Reader
from app.services.entity_changelog import record_change
from app.services.frameworks import framework_parameter

from .access import can_read_isms, can_read_meeting
from .common import _by_id_or_404
from .mutations import (
    _apply_links,
    _delete_entity_links,
    _replace_meeting_links,
    _replace_meeting_people,
    _replace_meeting_person_links,
)
from .schemas import MeetingPayload
from .serializers import _meeting_out

MINUTES_MAX = 50000


def _clean_minutes(html: str) -> str:
    return clean_rich_text(html, max_len=MINUTES_MAX, label="agenda/minutes/notes")


# The agenda, minutes and notes keep every version (services/text_revisions.py).
MINUTES = text_revisions.Kept(
    revision=IsmsMeetingRevision,
    owner="meeting_id",
    text="agenda_minutes_notes",
    version="minutes_version",
    clean=_clean_minutes,
    noun="meeting",
)


def _tell_attendees(
    db: Session, row: IsmsMeeting, had_minutes: bool, attended: set, user: User
) -> None:
    """Attendees hear once that minutes are there: all of them when the
    minutes first appear, and attendees added later when they join.

    Called last, just before the commit: notify holds the notification lock
    until then.
    """
    if rich_text_has_text(row.agenda_minutes_notes):
        attendees = inbox.meeting_attendees(db, row.id)
        inbox.meeting_minutes(
            db, row, attendees - attended if had_minutes else attendees, user
        )


def create_meeting(
    *,
    payload: MeetingPayload,
    context: ChangeContext,
    framework: str,
    user: User,
    db: Session,
):
    fw = framework_parameter(framework)
    if not payload.date:
        raise DomainError(status_code=400, detail="date is required")
    minutes = _clean_minutes(payload.agenda_minutes_notes or "")
    row = IsmsMeeting(
        # One line: the title reaches notification emails.
        title=clean_text(
            payload.title or "ISMS meeting",
            max_len=256,
            required=True,
            label="title",
            single_line=True,
        ),
        date=payload.date,
        start_time=payload.start_time,
        end_time=payload.end_time,
        agenda_minutes_notes="",
        minutes_version=0,
        created_by_user_id=user.id,
        created_at=_utcnow(),
        updated_at=_utcnow(),
    )
    db.add(row)
    db.flush()
    text_revisions.write(db, MINUTES, row, minutes, user)
    _replace_meeting_people(
        db, row, payload.attendee_user_ids or [], payload.apology_user_ids or []
    )
    _replace_meeting_person_links(
        db, row, payload.attendee_person_ids or [], payload.apology_person_ids or []
    )
    _replace_meeting_links(db, row, payload.links or [])
    _apply_links(db, "meeting", row.id, fw, payload, user)
    after = _meeting_out(db, row, fw, reader=EVERYTHING)
    record_change(db, "meeting", row.id, "created", None, after, user, context)
    _tell_attendees(db, row, False, set(), user)
    db.commit()
    db.refresh(row)
    return _meeting_out(db, row, fw, reader=Reader(db, user))


def list_meetings(*, framework: str, user: User, db: Session):
    fw = framework_parameter(framework)
    rows = (
        db.query(IsmsMeeting)
        .order_by(IsmsMeeting.date.desc(), IsmsMeeting.start_time.desc())
        .all()
    )
    reader = Reader(db, user)
    return {
        "framework": fw,
        "items": [_meeting_out(db, r, fw, reader=reader) for r in rows],
    }


def get_meeting(*, meeting_id: str, framework: str, user: User, db: Session):
    fw = framework_parameter(framework)
    if can_read_isms(db, user):
        row = _by_id_or_404(db, IsmsMeeting, meeting_id, "Meeting")
        return _meeting_out(db, row, fw, reader=Reader(db, user))
    # Someone on a meeting reads it without ISMS access. Any other meeting,
    # or none at all, is refused alike.
    mid = try_uuid(meeting_id)
    if mid is None or not can_read_meeting(db, user, mid):
        raise permission_refused("isms.read")
    row = _by_id_or_404(db, IsmsMeeting, meeting_id, "Meeting")
    # The meeting's plan gives them what they may see of it (MEETING_PLAN).
    return _meeting_out(db, row, fw, reader=Reader(db, user))


def update_meeting(
    *,
    meeting_id: str,
    payload: MeetingPayload,
    context: ChangeContext,
    framework: str,
    user: User,
    db: Session,
):
    fw = framework_parameter(framework)
    # Saves of one meeting queue on its row, so each numbers the version of
    # the minutes after the one the previous save committed.
    row = _by_id_or_404(db, IsmsMeeting, meeting_id, "Meeting", lock=True)
    before = _meeting_out(db, row, fw, reader=EVERYTHING)
    had_minutes = rich_text_has_text(row.agenda_minutes_notes)
    attended = inbox.meeting_attendees(db, row.id)
    fields = set(payload.model_fields_set or set())
    if "title" in fields:
        row.title = clean_text(
            payload.title, max_len=256, required=True, label="title", single_line=True
        )
    if "date" in fields and payload.date:
        row.date = payload.date
    if "start_time" in fields:
        row.start_time = payload.start_time
    if "end_time" in fields:
        row.end_time = payload.end_time
    if "agenda_minutes_notes" in fields:
        if payload.expected_minutes_version is not None:
            require_version(
                row.minutes_version, payload.expected_minutes_version, "meeting"
            )
        text_revisions.write(
            db, MINUTES, row, _clean_minutes(payload.agenda_minutes_notes or ""), user
        )
    row.updated_at = _utcnow()
    db.add(row)
    db.flush()

    # Each list is replaced only when it is named: an update naming the
    # attendees keeps the apologies, and the access they give, as they are.
    def named(field: str, value: list[uuid.UUID] | None) -> list[uuid.UUID] | None:
        return (value or []) if field in fields else None

    if "attendee_user_ids" in fields or "apology_user_ids" in fields:
        _replace_meeting_people(
            db,
            row,
            named("attendee_user_ids", payload.attendee_user_ids),
            named("apology_user_ids", payload.apology_user_ids),
        )
    if "attendee_person_ids" in fields or "apology_person_ids" in fields:
        _replace_meeting_person_links(
            db,
            row,
            named("attendee_person_ids", payload.attendee_person_ids),
            named("apology_person_ids", payload.apology_person_ids),
        )
    if "links" in fields:
        _replace_meeting_links(db, row, payload.links or [])
    _apply_links(db, "meeting", row.id, fw, payload, user)
    after = _meeting_out(db, row, fw, reader=EVERYTHING)
    record_change(db, "meeting", row.id, "updated", before, after, user, context)
    _tell_attendees(db, row, had_minutes, attended, user)
    db.commit()
    db.refresh(row)
    return _meeting_out(db, row, fw, reader=Reader(db, user))


def list_meeting_revisions(*, meeting_id: str, user: User, db: Session):
    row = _by_id_or_404(db, IsmsMeeting, meeting_id, "Meeting")
    return text_revisions.listing(db, MINUTES, row.id)


def get_meeting_revision(*, meeting_id: str, version: int, user: User, db: Session):
    row = _by_id_or_404(db, IsmsMeeting, meeting_id, "Meeting")
    return text_revisions.one(db, MINUTES, row.id, version)


def restore_meeting_revision(
    *,
    meeting_id: str,
    version: int,
    payload: text_revisions.RestorePayload,
    context: ChangeContext,
    framework: str,
    user: User,
    db: Session,
):
    """Make an earlier version of the agenda, minutes and notes the meeting's
    again, as a new version, so the text it replaces stays in the history.
    Attendees are told as a save tells them."""
    fw = framework_parameter(framework)
    # Locked as a save is, so the version checked is the one replaced.
    row = _by_id_or_404(db, IsmsMeeting, meeting_id, "Meeting", lock=True)
    html = text_revisions.restorable(
        db, MINUTES, row, version, payload.expected_content_version
    )
    before = _meeting_out(db, row, fw, reader=EVERYTHING)
    had_minutes = rich_text_has_text(row.agenda_minutes_notes)
    text_revisions.write(db, MINUTES, row, html, user, restored_from=version)
    row.updated_at = _utcnow()
    db.flush()
    after = {
        **_meeting_out(db, row, fw, reader=EVERYTHING),
        "restored_from_version": version,
    }
    record_change(db, "meeting", row.id, "restored", before, after, user, context)
    _tell_attendees(db, row, had_minutes, inbox.meeting_attendees(db, row.id), user)
    db.commit()
    db.refresh(row)
    return _meeting_out(db, row, fw, reader=Reader(db, user))


def delete_meeting(
    *, meeting_id: str, context: ChangeContext, framework: str, user: User, db: Session
):
    fw = framework_parameter(framework)
    row = _by_id_or_404(db, IsmsMeeting, meeting_id, "Meeting")
    before = _meeting_out(db, row, fw, reader=EVERYTHING)
    record_change(db, "meeting", row.id, "deleted", before, None, user, context)
    _delete_entity_links(db, "meeting", row.id, fw)
    db.delete(row)
    db.commit()
    return {"ok": True}
