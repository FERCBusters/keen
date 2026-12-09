"""How unusual a stretch of activity is, judged against its own history.

Source insights, mapping-rule insights and anomaly detection all judge activity
with these functions, so a source the Sources page calls quiet is the source
detection calls quiet, and a day the page shows as a spike was judged as
detection judges an hour.

Activity is counted in UTC hours since the Unix epoch. Two judgements apply:

- A silence is long when it lasts longer than the usual longest gap between
  events (the 90th percentile) times the sensitivity's factor, at least an
  hour, and at least two collection intervals for a source Keen polls. A long
  silence is quiet unless the same hours of the week were also silent in most
  of the weeks around it: a source that sends nothing at night or at weekends
  is having its usual lull, not going quiet.
- A count is a spike when it is at least SPIKE_MIN_EVENTS, at least
  SPIKE_FACTOR times the usual count for the same part of the week, and far
  outside the spread of those comparable periods. The spread is the median
  absolute deviation, scaled to a standard deviation, and never less than the
  square root of the usual count, the spread of a steady random arrival rate.

These are statistics about the evidence Keen holds. They describe a change in
a source's rhythm and make no claim about the system behind it.
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import accumulate
from statistics import median

HOUR = 3600
DAY_HOURS = 24
WEEK_HOURS = 7 * DAY_HOURS
WEEK = WEEK_HOURS * HOUR
# Comparisons read the same part of the week in up to this many nearby weeks,
# and make none with fewer than MIN_BASELINE_WEEKS of them.
BASELINE_WEEKS = 8
MIN_BASELINE_WEEKS = 3
# A source's current silence is judged against the gaps and weeks of this
# period before the clock, wherever it is read from.
SILENCE_BASELINE_DAYS = 2 * 7 * BASELINE_WEEKS
# A source needs this many events in the baseline period to have a rhythm.
MIN_EVENTS_FOR_BASELINE = 3
QUIET_FLOOR_SECONDS = HOUR
# A long silence is a usual lull when the same hours were silent in more than
# this share of the nearby weeks compared.
USUALLY_SILENT_SHARE = 0.25
SPIKE_MIN_EVENTS = 5
SPIKE_FACTOR = 3
# Scales a median absolute deviation to the standard deviation of a normal
# distribution.
_MAD_SCALE = 1.4826
_EPOCH = datetime(1970, 1, 1)


@dataclass(frozen=True)
class Sensitivity:
    """How readily a silence or a count is reported."""

    # A silence is long past this many usual longest gaps.
    quiet_factor: float
    # A count is a spike at this many spreads above the usual count.
    spike_score: float


SENSITIVITIES = {
    "low": Sensitivity(quiet_factor=3.0, spike_score=6.0),
    "normal": Sensitivity(quiet_factor=2.0, spike_score=4.0),
    "high": Sensitivity(quiet_factor=1.5, spike_score=3.0),
}
DEFAULT_SENSITIVITY = "normal"


def epoch_seconds(moment: datetime) -> float:
    """Seconds since the Unix epoch of a naive UTC time."""
    return (moment - _EPOCH).total_seconds()


def epoch_hour(moment: datetime) -> int:
    """The hour, counted from the Unix epoch, a naive UTC time falls in."""
    return int(epoch_seconds(moment) // HOUR)


def hour_start(hour: int) -> datetime:
    return _EPOCH + timedelta(hours=hour)


def gap_percentile(hours: Mapping[int, int], share: float) -> float:
    """A percentile of the gaps between events, estimated from hourly counts.

    Events within an hour are taken as evenly spaced through it, and the gap
    between two busy hours as the distance between them. Each gap is counted
    by its weight, so an hour of sixty events adds fifty-nine short gaps.
    """
    ordered = sorted((hour, count) for hour, count in hours.items() if count > 0)
    gaps = [(HOUR / count, count - 1) for _, count in ordered if count > 1]
    gaps += [
        ((later - earlier) * HOUR, 1)
        for (earlier, _), (later, _) in zip(ordered, ordered[1:])
    ]
    if not gaps:
        return 0.0
    gaps.sort()
    counted = list(accumulate(weight for _, weight in gaps))
    return gaps[bisect_right(counted, round(share * (counted[-1] - 1)))][0]


class Totals:
    """Sums of hourly counts over ranges of hours. Build it once for a set of
    counts and compare as many spans as needed with ``nearby_weeks``."""

    def __init__(self, hours: Mapping[int, int]):
        self.keys = sorted(hour for hour, count in hours.items() if count > 0)
        self.sums = [0, *accumulate(hours[hour] for hour in self.keys)]

    def between(self, first: int, last: int) -> int:
        """Events in the hours from ``first`` up to, not including, ``last``."""
        return (
            self.sums[bisect_left(self.keys, last)]
            - self.sums[bisect_left(self.keys, first)]
        )

    def span(self, start: float, end: float) -> int:
        """Events in the whole hours after the one ``start`` falls in and
        before ``end``, or in the hours the span touches when it holds no such
        hour. A silence starts with its last event, so the hour of that event
        is never counted in a week compared with it."""
        first, last = math.floor(start / HOUR) + 1, math.floor(end / HOUR)
        if last > first:
            return self.between(first, last)
        return self.between(math.floor(start / HOUR), math.ceil(end / HOUR))


@dataclass(frozen=True)
class Weeks:
    """The same hours of nearby weeks, compared with a stretch of time."""

    compared: int
    silent: int
    usual_events: float

    @property
    def enough(self) -> bool:
        return self.compared >= MIN_BASELINE_WEEKS

    @property
    def usually_silent(self) -> bool:
        return self.enough and self.silent > USUALLY_SILENT_SHARE * self.compared


def nearby_weeks(
    totals: Totals,
    start: datetime,
    end: datetime,
    *,
    available_from: datetime,
    available_to: datetime,
) -> Weeks:
    """Compare the span from ``start`` to ``end`` with the same span shifted
    by whole weeks, nearest first, earlier before later.

    A shifted span is used only when it does not overlap the span itself and
    lies wholly within the time the counts cover, from ``available_from`` to
    ``available_to``; up to BASELINE_WEEKS of them are compared.
    """
    begin, finish = epoch_seconds(start), epoch_seconds(end)
    low, high = epoch_seconds(available_from), epoch_seconds(available_to)
    counts: list[int] = []
    reach = max(0, math.ceil((high - low) / WEEK)) + 1
    for weeks in range(1, reach + 1):
        for shift in (-weeks * WEEK, weeks * WEEK):
            first, last = begin + shift, finish + shift
            if last > begin and first < finish:
                continue
            if first < low or last > high:
                continue
            counts.append(totals.span(first, last))
        if len(counts) >= BASELINE_WEEKS:
            break
    counts = counts[:BASELINE_WEEKS]
    return Weeks(
        compared=len(counts),
        silent=sum(1 for count in counts if count == 0),
        usual_events=float(median(counts)) if counts else 0.0,
    )


@dataclass(frozen=True)
class Silence:
    """The current silence of a source or rule, against its own rhythm."""

    seconds: float
    typical_gap: float
    usual_longest_gap: float
    threshold: float
    weeks: Weeks

    @property
    def long(self) -> bool:
        return self.seconds > self.threshold

    @property
    def usual_lull(self) -> bool:
        return self.long and self.weeks.usually_silent

    @property
    def quiet(self) -> bool:
        return self.long and not self.weeks.usually_silent


def assess_silence(
    hours: Mapping[int, int],
    *,
    last_seen: datetime,
    clock: datetime,
    available_from: datetime,
    sensitivity: Sensitivity,
    poll_seconds: float = 0.0,
) -> Silence:
    """Judge the silence since ``last_seen`` by the gaps in ``hours`` and by
    the same hours of nearby weeks before it.

    ``hours`` holds the counts from ``available_from`` to the clock: the
    baseline the gaps and weeks are read from.
    """
    usual = gap_percentile(hours, 0.9)
    threshold = max(
        sensitivity.quiet_factor * usual, QUIET_FLOOR_SECONDS, 2 * poll_seconds
    )
    since = max(0.0, (clock - last_seen).total_seconds())
    weeks = nearby_weeks(
        Totals(hours),
        last_seen,
        clock,
        available_from=available_from,
        available_to=clock,
    )
    return Silence(
        seconds=since,
        typical_gap=gap_percentile(hours, 0.5),
        usual_longest_gap=usual,
        threshold=threshold,
        weeks=weeks,
    )


@dataclass(frozen=True)
class Spike:
    count: int
    expected: float
    score: float

    @property
    def ratio(self) -> float:
        return self.count / max(self.expected, 1.0)


def spike(
    count: int, comparables: list[int], *, sensitivity: Sensitivity
) -> Spike | None:
    """Whether ``count`` stands out against the counts of comparable periods."""
    if len(comparables) < MIN_BASELINE_WEEKS or count < SPIKE_MIN_EVENTS:
        return None
    expected = float(median(comparables))
    deviation = float(median(abs(value - expected) for value in comparables))
    spread = max(_MAD_SCALE * deviation, math.sqrt(max(expected, 1.0)))
    score = (count - expected) / spread
    if count < SPIKE_FACTOR * max(expected, 1.0) or score < sensitivity.spike_score:
        return None
    return Spike(count=count, expected=expected, score=score)


def daily_counts(hours: Mapping[int, int]) -> dict[int, int]:
    """Hourly counts gathered into UTC days, counted from the Unix epoch."""
    days: dict[int, int] = {}
    for hour, count in hours.items():
        day = hour // DAY_HOURS
        days[day] = days.get(day, 0) + count
    return days


def weekday_comparables(days: Mapping[int, int], day: int, *, first_day: int):
    """The same weekday in up to BASELINE_WEEKS earlier weeks since
    ``first_day``; for a younger source, up to fourteen days before."""
    same = [
        days.get(day - 7 * weeks, 0)
        for weeks in range(1, BASELINE_WEEKS + 1)
        if day - 7 * weeks >= first_day
    ]
    if len(same) >= MIN_BASELINE_WEEKS:
        return same
    return [days.get(earlier, 0) for earlier in range(max(first_day, day - 14), day)]


def hour_comparables(hours: Mapping[int, int], hour: int, *, first_hour: int):
    """The same hour of the week, and the hour either side of it, in up to
    BASELINE_WEEKS earlier weeks since ``first_hour``."""
    return [
        hours.get(earlier, 0)
        for weeks in range(1, BASELINE_WEEKS + 1)
        for earlier in (
            hour - weeks * WEEK_HOURS - 1,
            hour - weeks * WEEK_HOURS,
            hour - weeks * WEEK_HOURS + 1,
        )
        if earlier >= first_hour
    ]


def busy_hour(hours: Mapping[int, int], hour: int, *, first_hour: int) -> float:
    """How busy the busiest hours of the fortnight before ``hour`` were: the
    99th percentile of its hourly counts since ``first_hour``."""
    recent = sorted(
        hours.get(earlier, 0)
        for earlier in range(max(first_hour, hour - 14 * DAY_HOURS), hour)
    )
    if not recent:
        return 0.0
    return float(recent[min(len(recent) - 1, round(0.99 * (len(recent) - 1)))])


def correlation(
    first: Mapping[int, int], second: Mapping[int, int], hours: Iterable[int]
) -> float:
    """The Pearson correlation of two sources' hourly counts over ``hours``;
    0 when either is constant."""
    span = list(hours)
    a = [first.get(hour, 0) for hour in span]
    b = [second.get(hour, 0) for hour in span]
    if len(span) < 2:
        return 0.0
    mean_a, mean_b = sum(a) / len(a), sum(b) / len(b)
    da = [value - mean_a for value in a]
    db = [value - mean_b for value in b]
    var_a, var_b = sum(x * x for x in da), sum(y * y for y in db)
    if not var_a or not var_b:
        return 0.0
    return sum(x * y for x, y in zip(da, db)) / math.sqrt(var_a * var_b)
