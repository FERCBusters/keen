"""Each source's anomaly watch: its sensitivity and an optional mute.

Source insights read a source's sensitivity from here and detection from the
same row, so the page and the alerts judge a source alike. A source without a watch is
watched at normal sensitivity. A muted source is judged on its page as usual,
but detection opens no anomaly for it until the mute ends: at a time up to a
year away, or, for a source muted forever, when someone unmutes it.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Literal

from mosp.core.datetime_utils import iso_or_none, utc_now_naive
from mosp.services.errors import DomainError
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import exists
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.source_meta import apply_user_source_overrides, get_source_meta
from app.db.models import AnomalyWatch, Event, User
from app.services.activity_baseline import DEFAULT_SENSITIVITY
from app.services.anomalies.access import require_manage, require_read

# The longest a timed mute lasts, in hours: a year. A source can also be
# muted until someone unmutes it.
MAX_MUTE_HOURS = 24 * 365
SOURCE_MAX = 64


class WatchPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str = Field(min_length=1, max_length=SOURCE_MAX)
    sensitivity: Literal["low", "normal", "high"] | None = None
    # Hours from now to mute the source for; 0 ends a mute, timed or not.
    mute_hours: int | None = Field(None, ge=0, le=MAX_MUTE_HOURS)
    # True mutes the source until someone unmutes it; false changes nothing.
    mute_forever: bool = False

    @model_validator(mode="after")
    def one_mute(self):
        if self.mute_forever and self.mute_hours is not None:
            raise ValueError("Give mute_hours or mute_forever, not both")
        return self


def clean_source(source: str) -> str:
    src = str(source or "").strip()
    if not src or len(src) > SOURCE_MAX:
        raise DomainError(400, "source must be between 1 and 64 characters")
    return src


def muted(row: AnomalyWatch, clock: datetime) -> bool:
    if row.muted_forever:
        return True
    return row.muted_until is not None and row.muted_until > clock


def _out(source: str, row: AnomalyWatch | None, clock: datetime) -> dict:
    if row is None:
        return {
            "source": source,
            "sensitivity": DEFAULT_SENSITIVITY,
            "muted_until": None,
            "muted_forever": False,
            "evaluated_through": None,
        }
    return {
        "source": source,
        "sensitivity": row.sensitivity,
        "muted_until": iso_or_none(row.muted_until) if muted(row, clock) else None,
        "muted_forever": row.muted_forever,
        "evaluated_through": iso_or_none(row.evaluated_through),
    }


def describe(db: Session, source: str, clock: datetime) -> dict:
    """A source's watch as its page shows it."""
    return _out(source, db.get(AnomalyWatch, source), clock)


def list_watches(*, user: User, db: Session) -> dict:
    """The watches that differ from the default, or that detection has used,
    each with its source's label and colour as the Sources page shows them."""
    require_read(db, user)
    clock = utc_now_naive()
    rows = db.query(AnomalyWatch).order_by(AnomalyWatch.source).all()
    items = []
    for row in rows:
        meta = apply_user_source_overrides(
            get_source_meta(row.source), user.pref_source_colors
        )
        items.append(
            {**_out(row.source, row, clock), "label": meta.label, "color": meta.color}
        )
    return {"items": items}


def update_watch(
    *,
    payload: WatchPayload,
    user: User,
    db: Session,
) -> dict:
    """Change a source's sensitivity or mute; the watch records who changed
    it last, and the audit trail each request."""
    require_manage(db, user)
    src = clean_source(payload.source)
    clock = utc_now_naive()
    # Only a source Keen holds events from, or already watches, has a watch.
    known = (
        db.get(AnomalyWatch, src) is not None
        or db.query(exists().where(Event.source == src)).scalar()
    )
    if not known:
        raise DomainError(404, "Source not found")
    # Insert the default first, so two saves of a new watch take turns on
    # one locked row.
    db.execute(
        insert(AnomalyWatch)
        .values(source=src, sensitivity=DEFAULT_SENSITIVITY, updated_at=clock)
        .on_conflict_do_nothing(index_elements=["source"])
    )
    row = db.query(AnomalyWatch).filter_by(source=src).with_for_update().one()
    if payload.sensitivity is not None:
        row.sensitivity = payload.sensitivity
    if payload.mute_forever:
        row.muted_until, row.muted_forever = None, True
    elif payload.mute_hours is not None:
        row.muted_until = (
            clock + timedelta(hours=payload.mute_hours) if payload.mute_hours else None
        )
        row.muted_forever = False
    row.updated_at = clock
    row.updated_by_user_id = user.id
    db.commit()
    return _out(src, row, clock)
