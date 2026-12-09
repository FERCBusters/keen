"""Activity insights for one evidence source.

The insights describe the rhythm of a source from the events it has already
delivered: how often it usually sends something, whether it has gone quiet,
which days stood out, and which summaries keep repeating. Every figure is
derived from the source's own history, so a daily report and a busy log stream
are each judged against their own baseline. The result supports a human
reading of the source; it makes no claim about the system behind it.

Whether a source is quiet is judged by ``judge``, which anomaly detection
calls too, with the judgements of ``app.services.activity_baseline`` and the
source's watch sensitivity: the page and the alerts agree. The judgement reads
the hourly counts of the SILENCE_BASELINE_DAYS before the clock, whatever
window the page shows, and allows for a source's collection schedule, a pause
or a disabled source type, and a collector whose last run failed.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from mosp.core.datetime_utils import iso_or_none, utc_now_naive
from mosp.security.regex import scan_pattern
from mosp.services.errors import DomainError
from sqlalchemy import BigInteger, and_, cast, extract, func, true
from sqlalchemy.orm import Session

from app.core.cache import cached_json, user_cache_scope
from app.db.models import Event, Mapping
from app.ingest import registry
from app.ingest.connections import last_run_failed
from app.security.diary_visibility import DIARY_SOURCE, diary_filter_condition
from app.services.activity_baseline import (
    BASELINE_WEEKS,
    DAY_HOURS,
    MIN_BASELINE_WEEKS,
    MIN_EVENTS_FOR_BASELINE,
    SENSITIVITIES,
    SILENCE_BASELINE_DAYS,
    Sensitivity,
    Silence,
    Totals,
    assess_silence,
    daily_counts,
    epoch_hour,
    nearby_weeks,
    spike,
    weekday_comparables,
)
from app.services.anomalies import access as anomaly_access
from app.services.anomalies import watches
from app.services.control_inheritance import effective_framework_ids
from app.services.evidence_retention import oldest_deletable
from app.services.ingestion_pause import is_paused, purge_pause_status

DEFAULT_DAYS = 90
MIN_DAYS = 7
MAX_DAYS = 365
# Repeated summaries come from the most recent events in the window; counts
# are aggregated in the database and cover the whole window.
SAMPLE_SIZE = 5000
REPEAT_MIN_COUNT = 3
REPEAT_LIMIT = 8
PERIOD_LIMIT = 5
# The most long silences a page compares with nearby weeks.
QUIET_PERIOD_CHECKS = 50

_UUID = scan_pattern(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I
)
_HEX = scan_pattern(r"\b[0-9a-f]{7,}\b", re.I)
_NUMBER = scan_pattern(r"\d+(?:[.,:]\d+)*+")
_SPACE = scan_pattern(r"\s+")


def summary_pattern(summary: str) -> str:
    """Collapse identifiers and numbers so repeated summaries group together."""
    text = str(summary or "").strip()
    text = _UUID.sub("{id}", text)
    text = _HEX.sub("{hex}", text)
    text = _NUMBER.sub("#", text)
    return _SPACE.sub(" ", text).casefold()[:300]


def humanise_seconds(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds < 60:
        return "under a minute"
    units = (("day", 86400), ("hour", 3600), ("minute", 60))
    parts = []
    for name, size in units:
        value, seconds = divmod(seconds, size)
        if value:
            parts.append(f"{value} {name}{'' if value == 1 else 's'}")
        if len(parts) == 2:
            break
    return " ".join(parts)


def clean_days(days) -> int:
    """The window length a request asks for, checked against the allowed range."""
    try:
        value = int(days)
    except (TypeError, ValueError):
        raise DomainError(400, "days must be a whole number") from None
    if value < MIN_DAYS or value > MAX_DAYS:
        raise DomainError(400, f"days must be between {MIN_DAYS} and {MAX_DAYS}")
    return value


def source_insights(
    *,
    source_name: str,
    framework: str,
    days: int = DEFAULT_DAYS,
    db: Session,
    user,
    now: datetime | None = None,
) -> dict:
    """Describe a source's recent activity relative to its own history."""
    src = str(source_name or "").strip()
    if not src or len(src) > 64:
        raise DomainError(400, "source must be between 1 and 64 characters")
    window_days = clean_days(days)
    clock = now or utc_now_naive()
    watch = watches.describe(db, src, clock)
    # The watch judges the source for everyone, and is shown only to those who
    # read anomalies: a mute says where alerting is off.
    shown = anomaly_access.can_read(db, user)
    cache_parts = {
        "user": user_cache_scope(user),
        "source": src,
        "framework": framework,
        "days": window_days,
        # A changed sensitivity or mute shows at once.
        "watch": watch,
        "watch_shown": shown,
        # Fresh enough for a page load, shared across reloads within the bucket.
        "bucket": clock.strftime("%Y%m%d%H%M")[:-1],
    }
    return cached_json(
        "sources:insights",
        cache_parts,
        lambda: _compute(
            src, framework, window_days, db, user, clock, watch, shown=shown
        ),
    )


# --- The judgement Source insights and anomaly detection share -------------------


@dataclass(frozen=True)
class Activity:
    """A source's hourly event counts since ``since``, and its whole span."""

    source: str
    since: datetime
    hours: dict[int, int]
    # The first and last event of each counted hour.
    first_in_hour: dict[int, datetime] = field(repr=False)
    last_in_hour: dict[int, datetime] = field(repr=False)
    # Where the source's complete history starts: its oldest event that
    # retention may delete. Events retention keeps (audit samples, an
    # incident's events, lineage and comment attachments) can outlive the
    # events around them, and the hours between are not silence. None when
    # the source holds no such event. The diary, which retention never
    # deletes, is complete from its first entry.
    history_from: datetime | None
    last_seen: datetime | None
    lifetime_events: int


def load_activity(
    db: Session,
    source: str,
    *,
    since: datetime,
    clock: datetime,
    visibility: Any = True,
) -> Activity:
    """Read a source's hourly counts from ``since`` to the clock, with the
    events a reader may see (``visibility``, a condition or True, as
    ``diary_filter_condition`` gives it); detection reads them all."""
    condition = and_(true(), visibility)
    hour = cast(extract("epoch", Event.timestamp), BigInteger) // 3600
    rows = (
        db.query(
            hour,
            func.count(Event.id),
            func.min(Event.timestamp),
            func.max(Event.timestamp),
        )
        .filter(
            Event.source == source,
            Event.timestamp >= since,
            Event.timestamp <= clock,
            condition,
        )
        .group_by(hour)
        .all()
    )
    first_seen, last_seen, lifetime = (
        db.query(
            func.min(Event.timestamp), func.max(Event.timestamp), func.count(Event.id)
        )
        .filter(Event.source == source, Event.timestamp <= clock, condition)
        .one()
    )
    return Activity(
        source=source,
        since=since,
        hours={int(h): int(n) for h, n, _, _ in rows},
        first_in_hour={int(h): first for h, _, first, _ in rows},
        last_in_hour={int(h): last for h, _, _, last in rows},
        history_from=(
            first_seen
            if source == DIARY_SOURCE
            else oldest_deletable(db, source, clock)
        ),
        last_seen=last_seen,
        lifetime_events=int(lifetime or 0),
    )


def lookback(clock: datetime) -> datetime:
    """The start of the counts a judgement of the source's silence reads."""
    return clock - timedelta(days=SILENCE_BASELINE_DAYS)


def collection_state(db: Session, source: str) -> str | None:
    """Why a source's silence says nothing of its system: "disabled" for a
    source type this installation does not collect, "paused" while collection
    is paused, "failing" when every connection of its last run failed, or None."""
    declared = registry.find(source)
    if declared is not None and declared.collected and not declared.enabled:
        return "disabled"
    if purge_pause_status(db)["paused"] or is_paused(db, source):
        return "paused"
    if declared is not None and declared.collected and last_run_failed(source):
        return "failing"
    return None


def poll_seconds(source: str) -> float:
    """How long a source's newest events can wait to be collected: its
    schedule interval and the time one run may take; 0 for a source that
    sends its events to Keen."""
    declared = registry.find(source)
    if declared is None or not declared.polled:
        return 0.0
    return declared.interval_seconds + declared.run_seconds


@dataclass(frozen=True)
class Judgement:
    """How a source stands now: a status, and the silence it was judged by."""

    status: str
    silence: Silence | None
    baseline_events: int
    baseline_from: datetime


def judge(
    db: Session, activity: Activity, clock: datetime, *, sensitivity: Sensitivity
) -> Judgement:
    """The status of a source now: no_events, disabled, paused, insufficient,
    active, usual_lull, quiet or failing."""
    # Without a complete history there is nothing to compare with.
    baseline_from = max(lookback(clock), activity.since, activity.history_from or clock)
    first = epoch_hour(baseline_from)
    baseline = {h: n for h, n in activity.hours.items() if h >= first}
    events = sum(baseline.values())

    def judged(status: str, silence: Silence | None = None) -> Judgement:
        return Judgement(status, silence, events, baseline_from)

    if activity.last_seen is None:
        return judged("no_events")
    state = collection_state(db, activity.source)
    if state in ("disabled", "paused"):
        return judged(state)
    if events < MIN_EVENTS_FOR_BASELINE:
        return judged("insufficient")
    silence = assess_silence(
        baseline,
        last_seen=activity.last_seen,
        clock=clock,
        available_from=baseline_from,
        sensitivity=sensitivity,
        poll_seconds=poll_seconds(activity.source),
    )
    if silence.long and state == "failing":
        return judged("failing", silence)
    if silence.quiet:
        return judged("quiet", silence)
    if silence.usual_lull:
        return judged("usual_lull", silence)
    return judged("active", silence)


def _weeks_text(silence: Silence) -> str:
    weeks = silence.weeks
    if not weeks.enough:
        return (
            " Keen also compares a silence with the same hours of earlier weeks "
            f"once it holds {MIN_BASELINE_WEEKS} weeks of the source's events."
        )
    active = weeks.compared - weeks.silent
    return (
        f" The same hours had events in {active} of the {weeks.compared} nearby "
        f"week{'' if weeks.compared == 1 else 's'} compared."
    )


def _message(judgement: Judgement, since_last: float, rhythm: str) -> str:
    ago = humanise_seconds(since_last)
    period = f"the last {SILENCE_BASELINE_DAYS // 7} weeks"
    silence = judgement.silence
    if silence is None:
        return {
            "no_events": "This source has no events yet.",
            "disabled": f"Last event {ago} ago. This installation does not collect "
            "from this source type, so its silence is not judged.",
            "paused": f"Last event {ago} ago. Collection from this source is "
            "paused, so its silence is not judged.",
            "insufficient": f"Last event {ago} ago. Fewer than "
            f"{MIN_EVENTS_FOR_BASELINE} events in {period}, so there is no "
            "baseline to compare against yet.",
        }[judgement.status]
    if judgement.status == "failing":
        return (
            f"No events for {ago}, and every connection of the source's last "
            f"collection run failed; {rhythm}. Check the source's connections."
        )
    if judgement.status == "quiet":
        return (
            f"No events for {ago}; {rhythm}. 90% of the gaps between its events in "
            f"{period} are at most {humanise_seconds(silence.usual_longest_gap)}."
            + _weeks_text(silence)
        )
    if judgement.status == "usual_lull":
        weeks = silence.weeks
        return (
            f"No events for {ago}, as usual for this time of the week: the same "
            f"hours were silent in {weeks.silent} of the {weeks.compared} nearby "
            f"weeks compared; {rhythm}."
        )
    return f"Last event {ago} ago; {rhythm}."


def _compute(src, framework, window_days, db, user, clock, watch, *, shown) -> dict:
    visibility = diary_filter_condition(db, user)
    window_start = clock - timedelta(days=window_days)
    in_window = [
        Event.source == src,
        Event.timestamp >= window_start,
        Event.timestamp <= clock,
        visibility,
    ]
    # Weekday comparisons read up to BASELINE_WEEKS before the window.
    since = min(window_start - timedelta(weeks=BASELINE_WEEKS), lookback(clock))
    activity = load_activity(db, src, since=since, clock=clock, visibility=visibility)
    sensitivity = SENSITIVITIES[watch["sensitivity"]]
    judgement = judge(db, activity, clock, sensitivity=sensitivity)

    daily_rows = (
        db.query(func.date(Event.timestamp), func.count(Event.id))
        .filter(*in_window)
        .group_by(func.date(Event.timestamp))
        .all()
    )
    counts_by_day = {day.isoformat()[:10]: int(n) for day, n in daily_rows}
    total_in_window = sum(counts_by_day.values())

    sample = (
        db.query(Event.id, Event.timestamp, Event.summary)
        .filter(*in_window)
        .order_by(Event.timestamp.desc(), Event.id.desc())
        .limit(SAMPLE_SIZE)
        .all()
    )
    # Look up mappings for the sampled events only, so the cost follows the
    # sample size rather than the installation's whole mapping table.
    mapped_ids: set = set()
    sample_ids = [row.id for row in sample]
    framework_control_ids = effective_framework_ids(framework, db)
    for start in range(0, len(sample_ids), 1000):
        chunk = sample_ids[start : start + 1000]
        mapped_ids.update(
            event_id
            for (event_id,) in db.query(Mapping.event_id)
            .filter(
                Mapping.event_id.in_(chunk),
                Mapping.control_item_id.in_(framework_control_ids),
            )
            .distinct()
            .all()
        )
    sample = [
        (row.id, row.timestamp, row.summary, row.id in mapped_ids) for row in sample
    ]

    silence = judgement.silence
    last_seen = activity.last_seen
    since_last = (
        max(0.0, (clock - last_seen).total_seconds()) if last_seen is not None else 0.0
    )
    average = round(total_in_window / window_days, 2)
    rhythm = (
        f"the average is {average:g} events per day over this {window_days}-day window"
    )
    result: dict[str, Any] = {
        "source": src,
        "framework": framework,
        "days": window_days,
        "window_start": window_start.isoformat(),
        "as_of": clock.isoformat(),
        "lifetime_events": activity.lifetime_events,
        "window_events": total_in_window,
        "average_events_per_day": average,
        "sample_size": len(sample),
        "sampled": total_in_window > len(sample),
        "last_seen": last_seen.isoformat() if last_seen else None,
        "since_last_seconds": round(since_last) if last_seen else None,
        "status": judgement.status,
        "baseline_weeks": SILENCE_BASELINE_DAYS // 7,
        "baseline_events": judgement.baseline_events,
        "typical_gap_seconds": round(silence.typical_gap) if silence else None,
        "usual_longest_gap_seconds": (
            round(silence.usual_longest_gap) if silence else None
        ),
        "quiet_threshold_seconds": round(silence.threshold) if silence else None,
        # Too little complete history to compare with earlier weeks, as
        # short evidence retention leaves a source.
        "history_from": iso_or_none(activity.history_from),
        "history_short": activity.history_from is None
        or clock - activity.history_from < timedelta(weeks=MIN_BASELINE_WEEKS),
        "weeks_compared": silence.weeks.compared if silence else 0,
        "weeks_silent": silence.weeks.silent if silence else 0,
        "watch": watch if shown else None,
        "message": _message(judgement, since_last, rhythm),
        "quiet_periods": (
            _quiet_periods(activity, window_start, clock, silence.threshold)
            if silence
            else []
        ),
        "daily": _daily_series(counts_by_day, window_start, window_days),
        "spikes": _spikes(activity, window_start, clock, sensitivity),
        "trend": _trend(counts_by_day, clock),
        "repeated_summaries": _repeated(sample),
    }
    return result


def _daily_series(counts_by_day, window_start, window_days) -> list[dict]:
    # The window starts window_days before the clock, so it ends on the clock's day.
    first = window_start.date()
    series = []
    for offset in range(window_days + 1):
        day = first + timedelta(days=offset)
        key = day.isoformat()
        series.append({"date": key, "count": counts_by_day.get(key, 0)})
    return series


def _epoch_day(day: int) -> date:
    return date(1970, 1, 1) + timedelta(days=day)


def _spikes(
    activity: Activity,
    window_start: datetime,
    clock: datetime,
    sensitivity: Sensitivity,
) -> list[dict]:
    """The window's days that stand out against the same weekday of earlier
    weeks (or, for a younger source, the fortnight before)."""
    if activity.history_from is None:
        return []
    days = daily_counts(activity.hours)
    first_day = epoch_hour(activity.history_from) // DAY_HOURS
    found: list[dict[str, Any]] = []
    for day in range(
        max(epoch_hour(window_start) // DAY_HOURS, first_day),
        epoch_hour(clock) // DAY_HOURS + 1,
    ):
        count = days.get(day, 0)
        judged = spike(
            count,
            weekday_comparables(days, day, first_day=first_day),
            sensitivity=sensitivity,
        )
        if judged is None:
            continue
        found.append(
            {
                "date": _epoch_day(day).isoformat(),
                "count": count,
                "baseline": round(judged.expected, 1),
                "ratio": round(judged.ratio, 1),
            }
        )
    found.sort(key=lambda s: (-s["count"], s["date"]))
    return found[:PERIOD_LIMIT]


def _trend(counts_by_day, clock) -> dict:
    today = clock.date()

    def total(start_offset, end_offset):
        return sum(
            counts_by_day.get((today - timedelta(days=d)).isoformat(), 0)
            for d in range(start_offset, end_offset)
        )

    recent, previous = total(0, 7), total(7, 14)
    change = None
    if previous:
        change = round((recent - previous) * 100 / previous)
    return {"recent_7_days": recent, "previous_7_days": previous, "change_pct": change}


def _quiet_periods(
    activity: Activity, window_start: datetime, clock: datetime, threshold: float
) -> list[dict]:
    """The longest silences inside the window that exceed the source's quiet
    threshold, leaving out those the same hours of nearby weeks share: a
    source silent every night has no quiet period each night.

    Silences are compared longest first, at most QUIET_PERIOD_CHECKS of them,
    until PERIOD_LIMIT stand out, so the work stays bounded however a source
    spaces its events.
    """
    available_from = max(activity.since, activity.history_from or clock)
    active = sorted(
        hour
        for hour, last in activity.last_in_hour.items()
        if last >= max(window_start, available_from)
    )
    gaps = sorted(
        (
            (activity.first_in_hour[later] - activity.last_in_hour[earlier]),
            activity.last_in_hour[earlier],
            activity.first_in_hour[later],
        )
        for earlier, later in zip(active, active[1:])
    )
    long = [gap for gap in reversed(gaps) if gap[0].total_seconds() > threshold]
    totals = Totals(activity.hours)
    periods: list[dict[str, Any]] = []
    for length, start, end in long[:QUIET_PERIOD_CHECKS]:
        weeks = nearby_weeks(
            totals, start, end, available_from=available_from, available_to=clock
        )
        if weeks.usually_silent:
            continue
        seconds = length.total_seconds()
        periods.append(
            {
                "start": start.isoformat(),
                "end": end.isoformat(),
                "seconds": round(seconds),
                "label": humanise_seconds(seconds),
            }
        )
        if len(periods) == PERIOD_LIMIT:
            break
    periods.sort(key=lambda p: (-p["seconds"], p["start"]))
    return periods


def _repeated(sample) -> list[dict]:
    if not sample:
        return []
    groups: dict[str, dict] = {}
    for event_id, timestamp, summary, mapped in sample:
        key = summary_pattern(summary)
        if not key:
            continue
        group = groups.setdefault(
            key,
            {
                "pattern": key,
                "example": str(summary or "").strip()[:300],
                "example_event_id": str(event_id),
                "count": 0,
                "unmapped_count": 0,
                "first_seen": timestamp,
                "last_seen": timestamp,
            },
        )
        group["count"] += 1
        if not mapped:
            group["unmapped_count"] += 1
            # Prefer an unmapped example so a reviewer lands on something to map.
            if group["unmapped_count"] == 1:
                group["example"] = str(summary or "").strip()[:300]
                group["example_event_id"] = str(event_id)
        group["first_seen"] = min(group["first_seen"], timestamp)
        group["last_seen"] = max(group["last_seen"], timestamp)
    counted = Counter({key: g["count"] for key, g in groups.items()})
    items = []
    for key, count in counted.most_common(REPEAT_LIMIT):
        if count < REPEAT_MIN_COUNT:
            break
        group = groups[key]
        items.append(
            {
                **group,
                "share_pct": round(count * 100 / len(sample)),
                "first_seen": group["first_seen"].isoformat(),
                "last_seen": group["last_seen"].isoformat(),
            }
        )
    return items
