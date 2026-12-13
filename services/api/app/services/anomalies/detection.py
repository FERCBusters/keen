"""Anomaly detection: the hourly pass over every watched source.

Each source is judged with Source insights' own judgement
(``app.services.source_insights.judge``) and the spike test of
``app.services.activity_baseline``, at its watch's sensitivity:

- A drop opens when the source's silence is quiet (and the source has the
  weeks of history a comparison needs) or its collection keeps failing, and
  ends once the source is active again, or its silence is a usual lull,
  paused or no longer judged.
- A spike opens for a settled hour that is a spike against the same hour of
  earlier weeks and busier than all but the busiest hours of the fortnight
  before it; later busy hours extend it, and it ends after
  END_AFTER_NORMAL_HOURS ordinary hours. An hour is judged once it has ended
  and a polled source has had a collection run since.

A source's change joins an open anomaly of the same direction that started
within CORRELATION_HOURS of it, so sources that change together are reviewed
together. An anomaly is correlated once it holds a source whose hourly counts
do not usually rise and fall with another member's, and broad when most of the
watched sources changed at once, which points at Keen's own collection or
network first.

One pass runs at a time, and each source's judgement is committed as it is
made. A source whose queries reach the statement timeout is left until the
next pass; every other source is judged.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from mosp.core.datetime_utils import utc_now_naive
from sqlalchemy import or_, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.db.models import Anomaly, AnomalyMember, AnomalyWatch, Event, InboxItem
from app.ingest.connections import advisory_lock
from app.security.diary_visibility import DIARY_SOURCE
from app.services import inbox
from app.services.activity_baseline import (
    DAY_HOURS,
    DEFAULT_SENSITIVITY,
    MIN_BASELINE_WEEKS,
    SENSITIVITIES,
    Sensitivity,
    busy_hour,
    correlation,
    epoch_hour,
    hour_comparables,
    hour_start,
    spike,
)
from app.services.anomalies.access import recipients
from app.services.anomalies.records import evidence_held
from app.services.anomalies.watches import muted
from app.services.event_filters import statement_cancelled
from app.services.rule_sources import distinct_sources
from app.services.source_insights import (
    Activity,
    judge,
    load_activity,
    lookback,
    poll_seconds,
)

log = logging.getLogger(__name__)

# Changes that start this close together share an anomaly.
CORRELATION_HOURS = 2
# A spike ends after this many ordinary hours in a row.
END_AFTER_NORMAL_HOURS = 2
# The most past hours one pass judges for a source, after a pause in detection.
CATCH_UP_HOURS = 24
# An hour is judged at least this long after it ends.
SETTLE_SECONDS = 1800
# Two sources whose hourly counts correlate this strongly over the fortnight
# before a change usually move together.
TOGETHER = 0.8
# Most of the watched sources: at least this many, and this share of them.
BROAD_MIN_SOURCES = 3
BROAD_SHARE = 0.75
# The most sources one pass watches, in name order.
MAX_WATCHED_SOURCES = 500
# Each statement of a pass stops after this long; its source waits for the
# next pass.
STATEMENT_TIMEOUT_MS = 60000
# One detection pass runs at a time.
_LOCK = 7_042_311
OPENED = inbox.ANOMALY_OPENED
CORRELATED = inbox.ANOMALY_CORRELATED


# Told the ids of the anomalies just announced, opened, correlated and ended,
# once the transaction that recorded the announcement has committed.
Announced = Callable[[list[str], list[str], list[str]], None]


@dataclass
class _Pass:
    clock: datetime
    announced: Announced
    activities: dict[str, Activity] = field(default_factory=dict)
    touched: set[uuid.UUID] = field(default_factory=set)
    opened: list[str] = field(default_factory=list)
    correlated: list[str] = field(default_factory=list)
    ended: list[str] = field(default_factory=list)


def _ignored(opened: list[str], correlated: list[str], ended: list[str]) -> None:
    return None


def detect(
    db: Session, *, now: datetime | None = None, announced: Announced = _ignored
) -> dict:
    """Judge every watched source, open, grow or end anomalies, tell the
    people concerned, and remove anomalies whose events are gone. Returns
    what was announced, as ``announced`` is told after each commit.

    The pass holds a session advisory lock on a connection of its own, so a
    second pass ends at once, and commits each source's judgement as it goes:
    a reviewer's change to a watch or an anomaly waits for one source at most.
    An anomaly is announced once, in a transaction of its own after the
    sources are judged; one a pass committed without announcing, as when its
    time ran out, is announced at the start of the next pass.
    """
    clock = now or utc_now_naive()
    with advisory_lock(db, _LOCK) as acquired:
        if not acquired:
            return {"skipped": True, "opened": [], "correlated": [], "ended": []}
        return _pass(db, _Pass(clock=clock, announced=announced))


def _limit(db: Session) -> None:
    """Bound each statement of the transaction that starts now."""
    db.execute(text(f"SET LOCAL statement_timeout = {STATEMENT_TIMEOUT_MS}"))


def _pass(db: Session, run: _Pass) -> dict:
    _limit(db)
    _announce(db, run)
    _limit(db)
    sources = _watched(db, run.clock)
    db.commit()
    timed_out = 0
    for source in sources:
        kept = set(run.touched)
        _limit(db)
        try:
            _judge_source(db, run, source)
        except OperationalError as exc:
            if not statement_cancelled(exc):
                raise
            db.rollback()
            run.touched = kept
            timed_out += 1
            log.warning("Anomaly detection skipped a source that took too long")
            continue
        db.commit()
    _limit(db)
    _settle_anomalies(db, run, len(sources))
    removed = _remove_expired(db)
    db.commit()
    _limit(db)
    _announce(db, run)
    return {
        "skipped": False,
        "sources": len(sources),
        "timed_out": timed_out,
        "opened": run.opened,
        "correlated": run.correlated,
        "ended": run.ended,
        "removed": removed,
    }


def _announce(db: Session, run: _Pass) -> None:
    """Tell administrators and anomaly.manage holders about each anomaly not
    yet announced, record that it was, commit, and then tell ``announced``.

    An open anomaly is announced once as it opens, and once more when it
    becomes correlated after that; one opened correlated is announced once.
    Its end is announced to ``announced`` only, for the outbound webhooks, and
    is told with its opening or correlation instead when they are announced
    together. One settled before it was announced is recorded without telling
    anyone, as is the end of one settled before it ended.
    """
    rows = (
        db.query(Anomaly)
        .filter(
            or_(
                Anomaly.opened_notified_at.is_(None),
                Anomaly.correlated & Anomaly.correlated_notified_at.is_(None),
                Anomaly.ended_at.is_not(None) & Anomaly.ended_notified_at.is_(None),
            )
        )
        .order_by(Anomaly.detected_at, Anomaly.id)
        .with_for_update()
        .all()
    )
    now = utc_now_naive()
    opened: list[Anomaly] = []
    correlated: list[Anomaly] = []
    ended: list[Anomaly] = []
    for row in rows:
        if row.status != "open":
            pass
        elif row.opened_notified_at is None:
            opened.append(row)
        elif row.correlated and row.correlated_notified_at is None:
            correlated.append(row)
        else:
            ended.append(row)
        row.opened_notified_at = row.opened_notified_at or now
        if row.correlated:
            row.correlated_notified_at = row.correlated_notified_at or now
        if row.ended_at is not None:
            row.ended_notified_at = row.ended_notified_at or now
    people = recipients(db) if opened or correlated else []
    for kind, group in ((OPENED, opened), (CORRELATED, correlated)):
        for row in group:
            inbox.notify(db, kind=kind, subject_id=row.id, user_ids=people, actor=None)
    db.commit()
    ids = tuple([str(row.id) for row in group] for group in (opened, correlated, ended))
    run.opened += ids[0]
    run.correlated += ids[1]
    run.ended += ids[2]
    if any(ids):
        run.announced(*ids)


def _watched(db: Session, clock: datetime) -> list[str]:
    """Sources with events in the silence baseline, or a continuing change;
    the diary, which people write, is not watched."""
    recent = distinct_sources(
        db,
        (Event.timestamp >= lookback(clock)) & (Event.timestamp <= clock),
        limit=MAX_WATCHED_SOURCES + 1,
    )
    continuing = [
        source
        for (source,) in db.query(AnomalyMember.source)
        .filter(AnomalyMember.ended_at.is_(None))
        .distinct()
    ]
    names = sorted({*recent, *continuing} - {DIARY_SOURCE})[:MAX_WATCHED_SOURCES]
    # The sources judged longest ago first, so a pass that runs out of time
    # leaves different sources each time rather than always the same ones.
    judged: dict[str, datetime | None] = {
        source: through
        for source, through in db.query(
            AnomalyWatch.source, AnomalyWatch.evaluated_through
        ).filter(AnomalyWatch.source.in_(names))
    }
    return sorted(names, key=lambda name: (judged.get(name) or datetime.min, name))


def _watch(db: Session, source: str, clock: datetime) -> AnomalyWatch:
    db.execute(
        insert(AnomalyWatch)
        .values(source=source, sensitivity=DEFAULT_SENSITIVITY, updated_at=clock)
        .on_conflict_do_nothing(index_elements=["source"])
    )
    return db.query(AnomalyWatch).filter_by(source=source).with_for_update().one()


def _activity(db: Session, run: _Pass, source: str) -> Activity:
    if source not in run.activities:
        run.activities[source] = load_activity(
            db, source, since=lookback(run.clock), clock=run.clock
        )
    return run.activities[source]


def _continuing(db: Session, source: str, *, spikes: bool) -> AnomalyMember | None:
    kind = AnomalyMember.kind == "spike"
    return (
        db.query(AnomalyMember)
        .filter(
            AnomalyMember.source == source,
            AnomalyMember.ended_at.is_(None),
            kind if spikes else ~kind,
        )
        .with_for_update()
        .one_or_none()
    )


def _judge_source(db: Session, run: _Pass, source: str) -> None:
    watch = _watch(db, source, run.clock)
    if muted(watch, run.clock):
        # A muted source's changes end; nothing opens until the mute ends.
        for spikes in (True, False):
            member = _continuing(db, source, spikes=spikes)
            if member is not None:
                _end(run, member, run.clock)
        watch.evaluated_through = hour_start(_last_settled(source, run.clock) + 1)
        return
    sensitivity = SENSITIVITIES[watch.sensitivity]
    activity = _activity(db, run, source)
    _judge_drop(db, run, activity, sensitivity)
    _judge_hours(db, run, watch, activity, sensitivity)


def _judge_drop(
    db: Session, run: _Pass, activity: Activity, sensitivity: Sensitivity
) -> None:
    judgement = judge(db, activity, run.clock, sensitivity=sensitivity)
    member = _continuing(db, activity.source, spikes=False)
    silence = judgement.silence
    dropped = silence is not None and (
        judgement.status == "failing"
        or (judgement.status == "quiet" and silence.weeks.enough)
    )
    if not dropped or silence is None or activity.last_seen is None:
        if member is not None:
            _end(run, member, run.clock)
        return
    kind = "quiet" if judgement.status == "quiet" else "collection_failing"
    score = silence.seconds / silence.threshold
    if member is not None:
        member.kind = kind
        member.expected_events = silence.weeks.usual_events
        member.score = score
        run.touched.add(member.anomaly_id)
        return
    _join(
        db,
        run,
        direction="drop",
        member=AnomalyMember(
            source=activity.source,
            kind=kind,
            started_at=activity.last_seen,
            observed_events=0,
            expected_events=silence.weeks.usual_events,
            score=score,
        ),
    )


def _last_settled(source: str, clock: datetime) -> int:
    """The last hour that has ended and been collected, as an epoch hour."""
    settle = max(SETTLE_SECONDS, poll_seconds(source))
    return epoch_hour(clock - timedelta(seconds=settle)) - 1


def _judge_hours(
    db: Session,
    run: _Pass,
    watch: AnomalyWatch,
    activity: Activity,
    sensitivity: Sensitivity,
) -> None:
    last = _last_settled(activity.source, run.clock)
    first = epoch_hour(watch.evaluated_through) if watch.evaluated_through else last
    first = max(first, last - CATCH_UP_HOURS + 1)
    watch.evaluated_through = hour_start(last + 1)
    if activity.history_from is None:
        return
    member = _continuing(db, activity.source, spikes=True)
    # Hours before the source's complete history are deleted evidence.
    origin = epoch_hour(activity.history_from)
    for hour in range(first, last + 1):
        count = activity.hours.get(hour, 0)
        comparables = hour_comparables(activity.hours, hour, first_hour=origin)
        judged = (
            spike(count, comparables, sensitivity=sensitivity)
            if len(comparables) >= 3 * MIN_BASELINE_WEEKS
            else None
        )
        if judged is not None and count <= busy_hour(
            activity.hours, hour, first_hour=origin
        ):
            judged = None
        if judged is None:
            if member is not None:
                member.normal_hours += 1
                if member.normal_hours >= END_AFTER_NORMAL_HOURS:
                    _end(run, member, hour_start(hour + 1 - member.normal_hours))
                    member = None
            continue
        if member is not None:
            member.observed_events += count
            member.expected_events += judged.expected
            member.score = max(member.score, judged.score)
            member.normal_hours = 0
            run.touched.add(member.anomaly_id)
            continue
        member = _join(
            db,
            run,
            direction="spike",
            member=AnomalyMember(
                source=activity.source,
                kind="spike",
                started_at=hour_start(hour),
                observed_events=count,
                expected_events=judged.expected,
                score=judged.score,
            ),
        )


def _end(run: _Pass, member: AnomalyMember, at: datetime) -> None:
    member.ended_at = at
    run.touched.add(member.anomaly_id)


def _join(db: Session, run: _Pass, *, direction: str, member: AnomalyMember):
    """Add a source's change to an open anomaly it coincides with, or open one."""
    window = timedelta(hours=CORRELATION_HOURS)
    anomaly = (
        db.query(Anomaly)
        .filter(
            Anomaly.direction == direction,
            Anomaly.status == "open",
            Anomaly.started_at >= member.started_at - window,
            Anomaly.started_at <= member.started_at + window,
            or_(
                Anomaly.ended_at.is_(None),
                Anomaly.ended_at >= member.started_at - window,
            ),
        )
        .order_by(Anomaly.started_at, Anomaly.id)
        .with_for_update()
        .first()
    )
    if anomaly is None:
        anomaly = Anomaly(
            id=uuid.uuid4(),
            direction=direction,
            status="open",
            started_at=member.started_at,
            detected_at=run.clock,
            updated_at=run.clock,
        )
        db.add(anomaly)
        db.flush()
    else:
        others = {
            source
            for (source,) in db.query(AnomalyMember.source).filter(
                AnomalyMember.anomaly_id == anomaly.id,
                AnomalyMember.source != member.source,
            )
        }
        member.usually_together = _usually_together(
            db, run, member.source, others, member.started_at
        )
        # A source rejoining an anomaly it already belongs to correlates
        # with nothing. Becoming correlated is announced after the pass.
        anomaly.correlated = anomaly.correlated or (
            bool(others) and not member.usually_together
        )
        anomaly.started_at = min(anomaly.started_at, member.started_at)
        # The joining change continues, so the anomaly is going again from
        # this source's commit, as the pass settles it later: a reviewer who
        # lists ended anomalies meanwhile does not see it as ended, and its
        # next end is announced.
        anomaly.ended_at = None
        anomaly.ended_notified_at = None
        # A reviewer who read the anomaly before this source joined reloads
        # before settling it.
        anomaly.version += 1
    member.anomaly_id = anomaly.id
    db.add(member)
    db.flush()
    run.touched.add(anomaly.id)
    return member


def _usually_together(
    db: Session, run: _Pass, source: str, others: set[str], at: datetime
) -> bool:
    """Whether a source's hourly counts usually rise and fall with one of
    ``others`` over the fortnight before ``at``."""
    end = epoch_hour(at)
    span = range(end - 14 * DAY_HOURS, end)
    mine = _activity(db, run, source).hours
    return any(
        correlation(mine, _activity(db, run, other).hours, span) >= TOGETHER
        for other in sorted(others)
    )


def _settle_anomalies(db: Session, run: _Pass, watched: int) -> None:
    """Mark the anomalies this pass changed: ended once every member has,
    broad when they hold most watched sources, and correlated once a member
    does not usually move with another. One that continues again after its end
    was announced has its next end announced too."""
    for anomaly_id in sorted(run.touched):
        anomaly = db.query(Anomaly).filter(Anomaly.id == anomaly_id).one()
        members = (
            db.query(AnomalyMember).filter(AnomalyMember.anomaly_id == anomaly_id).all()
        )
        ends = [member.ended_at for member in members]
        anomaly.ended_at = (
            None if any(end is None for end in ends) else max(e for e in ends if e)
        )
        if anomaly.ended_at is None:
            anomaly.ended_notified_at = None
        sources = {member.source for member in members}
        anomaly.broad = (
            len(sources) >= BROAD_MIN_SOURCES and len(sources) >= BROAD_SHARE * watched
        )
        anomaly.updated_at = run.clock


def _remove_expired(db: Session) -> int:
    """Remove the open and dismissed anomalies whose events retention has
    deleted, with their notifications. An anomaly made into a story or an
    incident stays: that record is the account of what happened."""
    expired = (
        db.query(Anomaly)
        .filter(
            Anomaly.status.in_(("open", "dismissed")),
            Anomaly.ended_at.is_not(None),
            ~evidence_held(Anomaly.id),
        )
        .delete(synchronize_session=False)
    )
    if expired:
        # Notifications about them go with them.
        db.query(InboxItem).filter(
            InboxItem.kind.in_((OPENED, CORRELATED)),
            ~InboxItem.subject_id.in_(db.query(Anomaly.id)),
        ).delete(synchronize_session=False)
    return int(expired)
