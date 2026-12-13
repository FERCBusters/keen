"""ISMS meetings domain operations."""

from __future__ import annotations

import uuid

from mosp.core.datetime_utils import utc_now_naive as _utcnow
from mosp.core.identifiers import try_uuid
from mosp.security.permissions import permission_refused
from mosp.security.rich_text import rich_text_has_text
from mosp.services.context import ChangeContext
from mosp.services.errors import DomainError
from mosp.services.text import clean_rich_text, clean_text
from sqlalchemy.orm import Session

from app.db.models import IsmsMeeting, User
from app.services import inbox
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
        agenda_minutes_notes=clean_rich_text(
            payload.agenda_minutes_notes, max_len=50000, label="agenda/minutes/notes"
        ),
        created_by_user_id=user.id,
        created_at=_utcnow(),
        updated_at=_utcnow(),
    )
    db.add(row)
    db.flush()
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
    # Notified last, just before the commit: notify holds the notification
    # lock until then.
    if rich_text_has_text(row.agenda_minutes_notes):
        inbox.meeting_minutes(db, row, inbox.meeting_attendees(db, row.id), user)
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
    row = _by_id_or_404(db, IsmsMeeting, meeting_id, "Meeting")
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
        row.agenda_minutes_notes = clean_rich_text(
            payload.agenda_minutes_notes, max_len=50000, label="agenda/minutes/notes"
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
    if rich_text_has_text(row.agenda_minutes_notes):
        # Attendees hear once that minutes are there: all of them when the
        # minutes first appear, and attendees added later when they join.
        # Notified last, just before the commit, as notify holds the
        # notification lock until then.
        attendees = inbox.meeting_attendees(db, row.id)
        inbox.meeting_minutes(
            db, row, attendees - attended if had_minutes else attendees, user
        )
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
