"""Each person's inbox: records that concern them, changed by someone else.

Keen tells a person when an audit they attend starts, when they are asked to
sit a quiz round, when minutes appear for a meeting they attended, when a
measure they own falls outside its threshold, when a licence of an asset they
own nears or passes its end, when an asset they own runs low on stock, when a
policy or process they own nears or passes its review date, when a legal
register item they own nears or passes its next assessment date, and, for
administrators and holders of anomaly.manage, when an anomaly opens or
sources that do not usually move together join one. The person who made the
change is not told, and nobody is told about the same record twice: a licence
given a new end date, or an asset whose stock recovered, has its
notifications removed, so the next end or fall is told again, and so is a
document or legal register item given a new date or owner. An item names its record only: the
title and link are read when the inbox is shown, and an item is shown only
while its record exists, its feature is on and its reader can open it. Opening
a record marks the person's notifications about it as read, however they
reached it: from the inbox, an email, the home page or a list.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import timedelta
from typing import Any

from mosp.core.datetime_utils import iso_or_none, utc_now_naive
from mosp.core.identifiers import try_uuid
from mosp.services import outbox
from mosp.services.errors import DomainError
from mosp.services.features import state
from mosp.services.mailer import send_email, smtp_configured, user_email
from sqlalchemy import and_, exists, false, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.models import (
    Anomaly,
    Audit,
    AuditAttendee,
    InboxItem,
    IsmsDocument,
    IsmsEffectivenessMeasure,
    IsmsEffectivenessMetricEntry,
    IsmsLegalItem,
    IsmsLicense,
    IsmsMeeting,
    IsmsMeetingAttendee,
    IsmsMeetingPerson,
    IsmsPerson,
    NotificationEmail,
    Quiz,
    QuizParticipant,
    QuizRound,
    RiskAsset,
    User,
)
from app.db.session import SessionLocal
from app.services import record_types
from app.services.anomalies import access as anomaly_access
from app.services.anomalies import records as anomaly_records
from app.services.audits.access import attends, can_read_audits
from app.services.audits.validation import MUTABLE_AUDIT_STATUSES
from app.services.isms.access import can_read_isms, meeting_ids_for
from app.services.isms.asset_alerts import Stock, assigned_units, license_term
from app.services.isms.metric_values import threshold_status
from app.services.mailer import one_line
from app.services.schedules import today_for_schedule

AUDIT_STARTED = "audit_started"
QUIZ_ROUND = "quiz_round"
MEETING_MINUTES = "meeting_minutes"
MEASURE_OUTSIDE = "measure_outside"
ANOMALY_OPENED = "anomaly_opened"
ANOMALY_CORRELATED = "anomaly_correlated"
LICENSE_EXPIRING = "license_expiring"
ASSET_STOCK_LOW = "asset_stock_low"
DOCUMENT_REVIEW = "document_review"
LEGAL_ASSESSMENT = "legal_assessment"
# The inbox lists this many of a person's latest items it can show.
LIST_LIMIT = 100
# The most notification emails that may wait for one account before a new
# notification is kept in Keen only. A measure's submission secret, for one,
# can make notifications faster than mail is sent.
PENDING_EMAILS = 10
# The advisory lock space in which an account's waiting mail is counted.
_MAIL_LOCK = 7_042_201


def pending_for(db: Session, user_id: uuid.UUID) -> int:
    """How many notification emails are waiting to be sent to an account."""
    return (
        db.query(NotificationEmail).filter_by(user_id=user_id, status="pending").count()
    )


def queue_email(
    db: Session, *, user_id: uuid.UUID, recipient: str, subject: str, body: str
) -> None:
    """Queue a notification's email in Keen's notification outbox, apart from
    account security mail, which therefore never waits behind it."""
    db.add(
        NotificationEmail(
            user_id=user_id, recipient=recipient, subject=subject, body=body
        )
    )


def withhold(model: Any) -> None:
    """Fail waiting mail for an account deactivated or deleted since it was
    queued, keeping none of its text, so neither outbox sends it. Notification
    mail is also failed once the account's address has changed: it was meant
    for the address the account then had."""
    with SessionLocal() as db:
        db.query(model).filter(
            model.status == "pending",
            or_(
                model.user_id.is_(None),
                model.user_id.in_(select(User.id).where(User.is_active.is_(False))),
            ),
        ).update(
            {
                "status": "failed",
                "last_error": "Account inactive",
                "subject": "",
                "body": "",
            },
            synchronize_session=False,
        )
        if model is NotificationEmail:
            moved = [
                row.id
                for row, account in db.query(NotificationEmail, User)
                .join(User, User.id == NotificationEmail.user_id)
                .filter(NotificationEmail.status == "pending")
                if user_email(account) != row.recipient
            ]
            if moved:
                db.query(NotificationEmail).filter(
                    NotificationEmail.id.in_(moved)
                ).update(
                    {
                        "status": "failed",
                        "last_error": "Address changed",
                        "subject": "",
                        "body": "",
                    },
                    synchronize_session=False,
                )
        db.commit()


def deliver_pending(limit: int = 10) -> int:
    """Send waiting notification emails (mosp.services.outbox), bar those
    :func:`withhold` fails."""
    withhold(NotificationEmail)
    sent = 0
    if smtp_configured():
        sent = outbox.deliver(
            NotificationEmail,
            limit=limit,
            sessions=SessionLocal,
            send=send_email,
            label="Notification email",
        )
    tidy(NotificationEmail)
    return sent


def tidy(model: Any) -> None:
    """Keep no text of a sent or failed message, its subject included (it can
    carry a record's title), and delete every message RETENTION after it was
    queued, whether or not mail is still configured. Used for both outboxes."""
    with SessionLocal() as db:
        db.query(model).filter(
            model.status.in_(["sent", "failed"]),
            or_(model.subject != "", model.body != ""),
        ).update({"subject": "", "body": ""}, synchronize_session=False)
        db.query(model).filter(
            model.created_at < utc_now_naive() - outbox.RETENTION
        ).delete(synchronize_session=False)
        db.commit()


# Read items are removed after this long, and unread ones after a year.
KEEP_READ_DAYS = 90
KEEP_UNREAD_DAYS = 365


def notify(
    db: Session,
    *,
    kind: str,
    subject_id: uuid.UUID,
    user_ids: Iterable[uuid.UUID | None],
    actor: User | None,
) -> int:
    """Tell each active account about a record, except the one who acted.

    Someone already told about the record is not told again, so a caller can
    pass everyone concerned. Each account's notification setting decides
    whether it is also emailed; an emailed notification is listed as read
    for someone who chose email only. Without mail set up, or an address to
    send to, the notification stays in Keen. Returns how many were told.

    Emailing takes the installation-wide notification lock until the commit,
    so callers take their own row locks first and notify last before they
    commit: waiting on another transaction while holding it could deadlock.
    """
    wanted = {uid for uid in user_ids if uid is not None}
    if actor is not None:
        wanted.discard(actor.id)
    if not wanted:
        return 0
    accounts = (
        db.query(User)
        .filter(User.id.in_(wanted), User.is_active.is_(True))
        .order_by(User.id)
        .all()
    )
    mail = smtp_configured()
    if mail:
        # An email shows the record as its reader can open it, so the caller's
        # pending changes, such as new attendees, must be visible first.
        db.flush()
    told = 0
    locked = False
    now = utc_now_naive()
    for account in accounts:
        delivery = account.pref_notification_delivery
        address = user_email(account) if mail and delivery != "app" else None
        if address and not locked:
            # Requests that may email count waiting mail one after another, so
            # together they cannot pass an account's limit. One lock for every
            # account, held to the end of the transaction, so a request that
            # notifies several times can never wait on another in a cycle.
            db.execute(
                text("SELECT pg_advisory_xact_lock(:space)"), {"space": _MAIL_LOCK}
            )
            locked = True
        if address and pending_for(db, account.id) >= PENDING_EMAILS:
            # The mail already waiting for this account is not added to: the
            # notification stays in Keen, unread, and the outbox stays short
            # whatever makes notifications for one account.
            address = None
        item = {
            "id": uuid.uuid4(),
            "user_id": account.id,
            "kind": kind,
            "subject_id": subject_id,
            "actor_user_id": actor.id if actor is not None else None,
            "created_at": now,
            "read_at": None,
        }
        # An email shows the record as its reader can open it. Until they can,
        # nothing is emailed and the notification waits unread in Keen.
        shown = _shown(db, account, [InboxItem(**item)]) if address else []
        if shown and delivery == "email":
            item["read_at"] = now
        created = db.execute(
            insert(InboxItem)
            .values(**item)
            .on_conflict_do_nothing(index_elements=["user_id", "kind", "subject_id"])
            .returning(InboxItem.id)
        ).scalar_one_or_none()
        if created is None:
            continue
        told += 1
        if address and shown:
            _email(db, account, address, shown[0])
    return told


def _email(db: Session, account: User, address: str, view: dict[str, Any]) -> None:
    """Queue a notification's email, showing the record as its reader opens it."""
    # Record text keeps to one line, so the lines saying who acted and where
    # to open it are always Keen's.
    line = f"{view['summary']}: {one_line(view['title'])}"
    when = f"{view['date_label']} {view['date']} · " if view["date"] else ""
    by = f"by {one_line(view['actor'])}" if view["actor"] else "by Keen"
    queue_email(
        db,
        user_id=account.id,
        recipient=address,
        subject=f"Keen: {line}",
        body=(
            f"{line}\n{when}{by}\n\n"
            f"Open it in Keen: {settings.public_base_url.rstrip('/')}{view['href']}\n\n"
            "You receive these emails because your Keen notification setting "
            "includes email. Change it under Account, Preferences.\n"
        ),
    )


def _person_accounts(db: Session, person_ids: Iterable[uuid.UUID | None]) -> set:
    ids = {pid for pid in person_ids if pid is not None}
    if not ids:
        return set()
    return {
        uid
        for (uid,) in db.query(IsmsPerson.user_id).filter(
            IsmsPerson.id.in_(ids), IsmsPerson.user_id.isnot(None)
        )
    }


def audit_started(
    db: Session, audit: Audit, attendees: Iterable[AuditAttendee], actor: User | None
) -> int:
    """Tell attendees, by their account or their People record's account,
    that an audit under way includes them."""
    if audit.status not in MUTABLE_AUDIT_STATUSES:
        return 0
    rows = list(attendees)
    accounts = {row.user_id for row in rows} | _person_accounts(
        db, (row.person_id for row in rows)
    )
    return notify(
        db, kind=AUDIT_STARTED, subject_id=audit.id, user_ids=accounts, actor=actor
    )


def quiz_participants_added(
    db: Session,
    round_: QuizRound,
    person_ids: Iterable[uuid.UUID],
    actor: User | None,
) -> int:
    """Tell the accounts of people who joined a round that they can sit it."""
    return notify(
        db,
        kind=QUIZ_ROUND,
        subject_id=round_.id,
        user_ids=_person_accounts(db, person_ids),
        actor=actor,
    )


def meeting_attendees(db: Session, meeting_id: uuid.UUID) -> set:
    """Accounts that attended a meeting, directly or through a People record."""
    direct = {
        uid
        for (uid,) in db.query(IsmsMeetingAttendee.user_id).filter(
            IsmsMeetingAttendee.meeting_id == meeting_id,
            IsmsMeetingAttendee.attendance_type == "attendee",
        )
    }
    people = [
        pid
        for (pid,) in db.query(IsmsMeetingPerson.person_id).filter(
            IsmsMeetingPerson.meeting_id == meeting_id,
            IsmsMeetingPerson.attendance_type == "attendee",
        )
    ]
    return direct | _person_accounts(db, people)


def meeting_minutes(
    db: Session,
    meeting: IsmsMeeting,
    attendees: Iterable[uuid.UUID],
    actor: User | None,
) -> int:
    """Tell attendees that a meeting's minutes are there to read."""
    return notify(
        db,
        kind=MEETING_MINUTES,
        subject_id=meeting.id,
        user_ids=attendees,
        actor=actor,
    )


def measure_result(
    db: Session, measure: IsmsEffectivenessMeasure, actor: User | None
) -> int:
    """Tell a measure's owner when its latest result falls outside the
    threshold after one that did not.

    Call after recording or revising a result. Each result that crosses the
    threshold is its own notification, so a measure that recovers and falls
    outside again is reported again.
    """
    if measure.owner_user_id is None:
        return 0
    latest = (
        db.query(IsmsEffectivenessMetricEntry)
        .filter(IsmsEffectivenessMetricEntry.measure_id == measure.id)
        .order_by(
            IsmsEffectivenessMetricEntry.recorded_at.desc(),
            IsmsEffectivenessMetricEntry.created_at.desc(),
            IsmsEffectivenessMetricEntry.id.desc(),
        )
        .limit(2)
        .all()
    )

    def outside(entry: IsmsEffectivenessMetricEntry) -> bool:
        status = threshold_status(
            entry.metric_value,
            measure.target_value,
            measure.threshold_operator,
            entry.metric_unit or "",
            measure.target_unit or "",
        )
        return status == "outside"

    if not latest or not outside(latest[0]) or len(latest) > 1 and outside(latest[1]):
        return 0
    return notify(
        db,
        kind=MEASURE_OUTSIDE,
        subject_id=latest[0].id,
        user_ids=[measure.owner_user_id],
        actor=actor,
    )


def asset_stock_low(
    db: Session, asset: RiskAsset, owners: Iterable[uuid.UUID], actor: User | None
) -> int:
    """Tell an asset's owners that its stock fell to its threshold."""
    return notify(
        db, kind=ASSET_STOCK_LOW, subject_id=asset.id, user_ids=owners, actor=actor
    )


def forget(db: Session, kind: str, subject_id: uuid.UUID) -> None:
    """Remove everyone's notifications of a kind about a record that no longer
    warrants them, so that the next occasion is told afresh."""
    db.query(InboxItem).filter(
        InboxItem.kind == kind, InboxItem.subject_id == subject_id
    ).delete(synchronize_session=False)


# --- Reading -------------------------------------------------------------------


# Which records of each kind a person can open now, as SQL, so that a
# notification they cannot open never takes a place in a list, a count or an
# update: None when the kind's feature is off.
def _audit_subjects(db: Session, user: User, features) -> Any:
    if not features.enabled("audits"):
        return None
    audits = select(Audit.id).where(Audit.status != "template")
    if not can_read_audits(db, user):
        audits = audits.where(
            Audit.id.in_(select(AuditAttendee.audit_id).where(attends(user)))
        )
    return audits


def _quiz_subjects(db: Session, user: User, features) -> Any:
    if not features.enabled("quizzes"):
        return None
    today = today_for_schedule()
    mine = select(IsmsPerson.id).where(IsmsPerson.user_id == user.id)
    return (
        select(QuizRound.id)
        .join(Quiz, Quiz.id == QuizRound.quiz_id)
        .join(QuizParticipant, QuizParticipant.round_id == QuizRound.id)
        .where(
            QuizRound.status == "open",
            QuizRound.opens_on <= today,
            QuizRound.due_on >= today,
            Quiz.status == "active",
            QuizParticipant.person_id.in_(mine),
        )
    )


def _meeting_subjects(db: Session, user: User, features) -> Any:
    if not features.enabled("meetings"):
        return None
    meetings = select(IsmsMeeting.id)
    if not can_read_isms(db, user):
        meetings = meetings.where(IsmsMeeting.id.in_(meeting_ids_for(user)))
    return meetings


def _measure_subjects(db: Session, user: User, features) -> Any:
    if not features.enabled("effectiveness") or not can_read_isms(db, user):
        return None
    return select(IsmsEffectivenessMetricEntry.id)


def _license_subjects(db: Session, user: User, features) -> Any:
    if not features.enabled("assets") or not can_read_isms(db, user):
        return None
    return select(IsmsLicense.id).where(IsmsLicense.ends_on.isnot(None))


def _stock_subjects(db: Session, user: User, features) -> Any:
    if not features.enabled("assets") or not can_read_isms(db, user):
        return None
    return select(RiskAsset.id).where(RiskAsset.quantity.isnot(None))


def _document_review_subjects(db: Session, user: User, features) -> Any:
    if not features.enabled("documents") or not can_read_isms(db, user):
        return None
    return select(IsmsDocument.id).where(IsmsDocument.review_due_on.isnot(None))


def _legal_assessment_subjects(db: Session, user: User, features) -> Any:
    if not features.enabled("legal_register") or not can_read_isms(db, user):
        return None
    return select(IsmsLegalItem.id).where(
        IsmsLegalItem.next_assessment_date.isnot(None),
        IsmsLegalItem.in_scope.is_(True),
    )


def _anomaly_subjects(db: Session, user: User, features) -> Any:
    if not features.enabled("anomalies") or not anomaly_access.can_read(db, user):
        return None
    return select(Anomaly.id)


SUBJECTS = {
    AUDIT_STARTED: _audit_subjects,
    QUIZ_ROUND: _quiz_subjects,
    MEETING_MINUTES: _meeting_subjects,
    MEASURE_OUTSIDE: _measure_subjects,
    ANOMALY_OPENED: _anomaly_subjects,
    ANOMALY_CORRELATED: _anomaly_subjects,
    LICENSE_EXPIRING: _license_subjects,
    ASSET_STOCK_LOW: _stock_subjects,
    DOCUMENT_REVIEW: _document_review_subjects,
    LEGAL_ASSESSMENT: _legal_assessment_subjects,
}


def _audit_views(db: Session, ids: set, subjects: Any) -> dict:
    rows = db.query(Audit).filter(Audit.id.in_(ids), Audit.id.in_(subjects))
    return {
        row.id: {
            "summary": "New audit",
            "title": row.title,
            "href": record_types.page("audit", row.id),
            "date_label": "Starts",
            "date": iso_or_none(row.start_date),
        }
        for row in rows
    }


def _quiz_views(db: Session, ids: set, subjects: Any) -> dict:
    rows = (
        db.query(QuizRound, Quiz)
        .join(Quiz, Quiz.id == QuizRound.quiz_id)
        .filter(QuizRound.id.in_(ids), QuizRound.id.in_(subjects))
    )
    return {
        round_.id: {
            "summary": "Quiz to take",
            "title": quiz.title,
            "href": record_types.page("quiz_round", round_.id),
            "date_label": "Due",
            "date": round_.due_on.isoformat(),
        }
        for round_, quiz in rows
    }


def _meeting_views(db: Session, ids: set, subjects: Any) -> dict:
    rows = db.query(IsmsMeeting).filter(
        IsmsMeeting.id.in_(ids), IsmsMeeting.id.in_(subjects)
    )
    return {
        row.id: {
            "summary": "Minutes added",
            "title": row.title,
            "href": record_types.page("meeting", row.id),
            "date_label": "Meeting on",
            "date": iso_or_none(row.date),
        }
        for row in rows
    }


def _measure_views(db: Session, ids: set, subjects: Any) -> dict:
    rows = (
        db.query(IsmsEffectivenessMetricEntry, IsmsEffectivenessMeasure)
        .join(
            IsmsEffectivenessMeasure,
            IsmsEffectivenessMeasure.id == IsmsEffectivenessMetricEntry.measure_id,
        )
        .filter(
            IsmsEffectivenessMetricEntry.id.in_(ids),
            IsmsEffectivenessMetricEntry.id.in_(subjects),
        )
    )
    return {
        entry.id: {
            "summary": "Measure outside its threshold",
            "title": measure.summary or "Effectiveness measure",
            "href": record_types.page("effectiveness_measure", measure.id),
            "date_label": "Recorded",
            "date": entry.recorded_at.date().isoformat(),
        }
        for entry, measure in rows
    }


def _license_views(db: Session, ids: set, subjects: Any) -> dict:
    today = today_for_schedule()
    rows = db.query(IsmsLicense).filter(
        IsmsLicense.id.in_(ids), IsmsLicense.id.in_(subjects)
    )
    views = {}
    for row in rows:
        term = license_term(row, today)
        expired = term is not None and term["status"] == "expired"
        if row.auto_renews:
            summary = (
                "Licence renewal date passed" if expired else "Licence renews soon"
            )
        else:
            summary = "Licence expired" if expired else "Licence expires soon"
        views[row.id] = {
            "summary": summary,
            "title": row.name,
            "href": record_types.page("license", row.id),
            "date_label": "Renews" if row.auto_renews else "Ends",
            "date": iso_or_none(row.ends_on),
        }
    return views


def _stock_views(db: Session, ids: set, subjects: Any) -> dict:
    rows = (
        db.query(RiskAsset)
        .filter(RiskAsset.id.in_(ids), RiskAsset.id.in_(subjects))
        .all()
    )
    assigned = assigned_units(db, [row.id for row in rows])
    views = {}
    for row in rows:
        # Subjects are counted in stock; their quantity is never null here.
        level = Stock(
            row.quantity or 0, assigned.get(row.id, 0), row.low_stock_threshold
        )
        views[row.id] = {
            "summary": f"Low stock, {level.available} of {level.quantity} left",
            "title": row.name,
            "href": record_types.page("asset", row.id),
            "date_label": "",
            "date": None,
        }
    return views


def _due_views(model: Any, due: Any, record_type: str, noun: str, label: str):
    """The views of records told of a date they are due by: a document's
    review, a legal register item's assessment."""

    def views(db: Session, ids: set, subjects: Any) -> dict:
        today = today_for_schedule()
        rows = db.query(model).filter(model.id.in_(ids), model.id.in_(subjects))
        out = {}
        for row in rows:
            # Subjects have the date; it is never null here.
            on = getattr(row, due.key) or today
            out[row.id] = {
                "summary": (
                    f"{noun} overdue"
                    if on < today
                    else f"{noun} due today"
                    if on == today
                    else f"{noun} due soon"
                ),
                "title": row.title,
                "href": record_types.page(record_type, row.id),
                "date_label": label,
                "date": on.isoformat(),
            }
        return out

    return views


def _anomaly_views(summary: str):
    def views(db: Session, ids: set, subjects: Any) -> dict:
        rows = (
            db.query(Anomaly)
            .filter(Anomaly.id.in_(ids), Anomaly.id.in_(subjects))
            .all()
        )
        members = anomaly_records.members_of(db, [row.id for row in rows])
        return {
            row.id: {
                "summary": summary,
                "title": anomaly_records.title(row, members[row.id]),
                "href": record_types.page("anomaly", row.id),
                "date_label": "Started",
                "date": row.started_at.date().isoformat(),
            }
            for row in rows
        }

    return views


VIEWS = {
    AUDIT_STARTED: _audit_views,
    QUIZ_ROUND: _quiz_views,
    MEETING_MINUTES: _meeting_views,
    MEASURE_OUTSIDE: _measure_views,
    ANOMALY_OPENED: _anomaly_views("Anomaly detected"),
    ANOMALY_CORRELATED: _anomaly_views("Sources changed together"),
    LICENSE_EXPIRING: _license_views,
    ASSET_STOCK_LOW: _stock_views,
    DOCUMENT_REVIEW: _due_views(
        IsmsDocument, IsmsDocument.review_due_on, "document", "Review", "Review by"
    ),
    LEGAL_ASSESSMENT: _due_views(
        IsmsLegalItem,
        IsmsLegalItem.next_assessment_date,
        "legal_item",
        "Assessment",
        "Assess by",
    ),
}


def _subjects(db: Session, user: User) -> dict[str, Any]:
    features = state(db)
    return {kind: find(db, user, features) for kind, find in SUBJECTS.items()}


def _shown(db: Session, user: User, items: list[InboxItem]) -> list[dict[str, Any]]:
    """The items a person can open, with their records' current titles."""
    if not items:
        return []
    subjects = _subjects(db, user)
    views: dict = {}
    for kind, view in VIEWS.items():
        ids = {item.subject_id for item in items if item.kind == kind}
        views[kind] = (
            view(db, ids, subjects[kind]) if ids and subjects[kind] is not None else {}
        )
    actors = {
        uid: name
        for uid, name in db.query(User.id, User.username).filter(
            User.id.in_({item.actor_user_id for item in items if item.actor_user_id})
        )
    }
    shown = []
    for item in items:
        view = views[item.kind].get(item.subject_id)
        if view is None:
            continue
        shown.append(
            {
                "id": str(item.id),
                "kind": item.kind,
                **view,
                "actor": actors.get(item.actor_user_id),
                "created_at": item.created_at.isoformat(),
                "read_at": iso_or_none(item.read_at),
            }
        )
    return shown


def _opens(subjects: Any) -> Any:
    """Whether an item's subject is among ``subjects``, as a correlated EXISTS
    on the subject's id. PostgreSQL cannot turn an IN list under OR into a
    join, so an uncorrelated IN would hash, or past its memory rescan, the
    whole subject table for every item; this looks up each item's subject by
    its key, so the cost follows the person's own notifications."""
    return exists(subjects.where(subjects.selected_columns[0] == InboxItem.subject_id))


def _mine(db: Session, user: User, *, unread: bool) -> Any:
    """A person's notifications they can open now, and no others: every list,
    count and mark covers exactly these, so one they cannot open neither
    counts nor takes the place of one they can."""
    openable = [
        and_(InboxItem.kind == kind, _opens(subjects))
        for kind, subjects in _subjects(db, user).items()
        if subjects is not None
    ]
    query = db.query(InboxItem).filter(
        InboxItem.user_id == user.id, or_(*openable) if openable else false()
    )
    return query.filter(InboxItem.read_at.is_(None)) if unread else query


def unread_count(db: Session, user: User) -> int:
    return _mine(db, user, unread=True).count()


def inbox_summary(*, db: Session, user: User) -> dict[str, int]:
    return {"unread_count": unread_count(db, user)}


def list_inbox(*, unread: bool = False, db: Session, user: User) -> dict[str, Any]:
    rows = (
        _mine(db, user, unread=unread)
        .order_by(InboxItem.created_at.desc(), InboxItem.id)
        .limit(LIST_LIMIT)
        .all()
    )
    return {"items": _shown(db, user, rows), "unread_count": unread_count(db, user)}


def mark_read(*, item_id: str, db: Session, user: User) -> dict[str, int]:
    key = try_uuid(item_id)
    row = (
        _mine(db, user, unread=False).filter(InboxItem.id == key).one_or_none()
        if key is not None
        else None
    )
    if row is None:
        raise DomainError(status_code=404, detail="Notification not found")
    if row.read_at is None:
        row.read_at = utc_now_naive()
        db.commit()
    return {"unread_count": unread_count(db, user)}


def _subject_in(record_ids: list[uuid.UUID]) -> Any:
    return InboxItem.subject_id.in_(record_ids)


def _entry_of_measures(record_ids: list[uuid.UUID]) -> Any:
    return InboxItem.subject_id.in_(
        select(IsmsEffectivenessMetricEntry.id).where(
            IsmsEffectivenessMetricEntry.measure_id.in_(record_ids)
        )
    )


# For each record a page opens, the notification kinds about it and how an
# item's subject belongs to it: a measure's notifications name its entries.
OPENED_BY = {
    "audit": ((AUDIT_STARTED,), _subject_in),
    "quiz_round": ((QUIZ_ROUND,), _subject_in),
    "meeting": ((MEETING_MINUTES,), _subject_in),
    "effectiveness_measure": ((MEASURE_OUTSIDE,), _entry_of_measures),
    "anomaly": ((ANOMALY_OPENED, ANOMALY_CORRELATED), _subject_in),
    "license": ((LICENSE_EXPIRING,), _subject_in),
    "asset": ((ASSET_STOCK_LOW,), _subject_in),
    "document": ((DOCUMENT_REVIEW,), _subject_in),
    "legal_item": ((LEGAL_ASSESSMENT,), _subject_in),
}


def mark_records_read(
    db: Session, user: User, record_type: str, record_ids: list[uuid.UUID]
) -> int:
    """Mark as read the person's notifications about these records, as
    opening each would, and say how many. The caller commits, so a change that
    settles the records and the marks are kept or lost together."""
    kinds, belongs = OPENED_BY[record_type]
    return (
        _mine(db, user, unread=True)
        .filter(InboxItem.kind.in_(kinds), belongs(record_ids))
        .update({InboxItem.read_at: utc_now_naive()}, synchronize_session=False)
    )


def mark_record_read(
    *, record_type: str, record_id: str, db: Session, user: User
) -> dict[str, int]:
    """Mark as read the person's notifications about a record they opened.

    Like every inbox figure, this covers only notifications the person can
    open, so the count says nothing about records they may not read.
    """
    if record_type not in OPENED_BY:
        raise DomainError(status_code=404, detail="Unknown record type")
    key = try_uuid(record_id)
    if key is None:
        return {"marked": 0}
    marked = mark_records_read(db, user, record_type, [key])
    db.commit()
    return {"marked": marked}


def mark_all_read(*, db: Session, user: User) -> dict[str, int]:
    """Mark as read every notification the person can open.

    Like every other inbox figure, the count covers only those. One whose
    record the person cannot open yet stays unread and unreported until they
    can, so the answer says nothing about records they may not read.
    """
    marked = _mine(db, user, unread=True).update(
        {InboxItem.read_at: utc_now_naive()}, synchronize_session=False
    )
    db.commit()
    return {"marked": marked, "unread_count": unread_count(db, user)}


def remove_old_items(db: Session, *, now=None) -> int:
    """Remove read items after a while, and unread ones after a year."""
    now = now or utc_now_naive()
    removed = (
        db.query(InboxItem)
        .filter(
            or_(
                InboxItem.read_at < now - timedelta(days=KEEP_READ_DAYS),
                InboxItem.created_at < now - timedelta(days=KEEP_UNREAD_DAYS),
            )
        )
        .delete(synchronize_session=False)
    )
    db.commit()
    return removed
