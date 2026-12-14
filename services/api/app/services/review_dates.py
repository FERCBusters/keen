"""Dates by which a record's owners act on it, and telling them as each nears.

A policy is reviewed by a date, a legal register item assessed by its next
assessment date, and a licence renewed or retired by its end.
Each kind of dated record is described once by a ``Dated``: the inbox kind
that tells its owners, the feature that switches the records on, its model,
the column holding the date, the column holding how many days before it the
owners are told, the column recording which date they were told of, and who
the owners of one record are.

Owners are told through the inbox (``services/inbox.py``), so each account's
notification setting decides whether they are also emailed, and each is told
once for each date. A record is due from its notice before its date and
stays due after it, so a date set in the past, or one that passed while the
worker was stopped, still tells its owners.

A save that makes a record due tells its owners at once, except the account
that saved it, who knows. When that account is the record's only owner, the
record stays due and the daily run tells it, from Keen. Moving the date, or
changing who owns the record or whether it applies, withdraws what owners
were told (``moved``), so the new date or owner is told afresh.

Dates are read in Keen's configured timezone (``today_for_schedule``).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

from mosp.core import task_deadline
from mosp.services.features import state
from sqlalchemy import or_
from sqlalchemy.orm import QueryableAttribute, Session

from app.db.models import User
from app.services import inbox
from app.services.schedules import today_for_schedule


@dataclass(frozen=True)
class Dated:
    """One kind of record whose owners are told as its date nears."""

    # The inbox kind that tells the owners, such as ``document_review``.
    kind: str
    # The installation feature that switches these records on.
    feature: str
    model: type[Any]
    # The record's date, the days before it that its owners are told, and
    # the date they were last told of.
    date: QueryableAttribute[Any]
    notice: QueryableAttribute[Any]
    told_for: QueryableAttribute[Any]
    # The accounts that own a record.
    owners: Callable[[Session, Any], set[uuid.UUID]]
    # A boolean column a record must hold true to be due, such as a legal
    # register item's scope; every record is due-able without one.
    applies: QueryableAttribute[Any] | None = None


def owned_by(
    column: QueryableAttribute[Any],
) -> Callable[[Session, Any], set[uuid.UUID]]:
    """Owners read from one account column of the record, such as a
    document's owner."""

    def owners(db: Session, row: Any) -> set[uuid.UUID]:
        owner = getattr(row, column.key)
        return {owner} if owner is not None else set()

    return owners


def standing(
    due_on: date | None, notice_days: int, today: date
) -> dict[str, Any] | None:
    """Where a date stands: ``current`` before its notice, ``due`` within it
    and ``overdue`` after the date, with the days to the date (negative after
    it). None for a record without a date."""
    if due_on is None:
        return None
    days = (due_on - today).days
    status = "overdue" if days < 0 else "due" if days <= notice_days else "current"
    return {"status": status, "days": days}


def is_due(dated: Dated, row: Any, today: date) -> bool:
    """Whether a record's owners are due to hear of its date."""
    due_on = getattr(row, dated.date.key)
    return (
        due_on is not None
        and (dated.applies is None or getattr(row, dated.applies.key))
        and getattr(row, dated.told_for.key) != due_on
        and (due_on - today).days <= getattr(row, dated.notice.key)
    )


def tell(
    db: Session, dated: Dated, row: Any, *, actor: User | None, today: date
) -> int:
    """Tell a due record's owners, bar ``actor``, of its date; return how
    many were told.

    A record whose owners are all ``actor``, or that has none yet, stays due,
    so the daily run tells its owners once there are some. Call last before
    the commit, as ``inbox.notify`` asks.
    """
    if not is_due(dated, row, today):
        return 0
    owners = dated.owners(db, row)
    if not owners - {actor.id if actor is not None else None}:
        return 0
    setattr(row, dated.told_for.key, getattr(row, dated.date.key))
    return inbox.notify(
        db, kind=dated.kind, subject_id=row.id, user_ids=owners, actor=actor
    )


def moved(db: Session, dated: Dated, row: Any) -> None:
    """Withdraw what a record's owners were told: its date or its owners have
    changed, so the next owners or date are told afresh."""
    setattr(row, dated.told_for.key, None)
    inbox.forget(db, dated.kind, row.id)


def tell_due(db: Session, dated: Dated, *, today: date | None = None) -> dict[str, Any]:
    """Tell the owners of every record due to hear of its date; the daily
    reminder run calls this for each kind."""
    if not state(db, refresh=True).enabled(dated.feature):
        return {"enabled": False, "told": 0}
    today = today or today_for_schedule()
    model = dated.model
    conditions = [
        dated.date.isnot(None),
        or_(dated.told_for.is_(None), dated.told_for != dated.date),
        dated.date - dated.notice <= today,
    ]
    if dated.applies is not None:
        conditions.append(dated.applies.is_(True))
    ids = [
        row_id
        for (row_id,) in db.query(model.id)
        .filter(*conditions)
        .order_by(dated.date, model.id)
    ]
    told = 0
    for row_id in ids:
        # A run past its deadline tells no further record; the next run does.
        task_deadline.check()
        row = db.get(model, row_id)
        if row is None:
            # Deleted since it was listed.
            continue
        # Two runs, or a run and a save, telling at once tell each owner
        # once: an owner holds one notification of each record and kind.
        told += tell(db, dated, row, actor=None, today=today)
        db.commit()
    return {"enabled": True, "told": told}
