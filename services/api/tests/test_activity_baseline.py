"""The judgements Source insights, rule insights and anomaly detection share.

A silence is long against the source's own gaps and quiet unless the same
hours of nearby weeks were mostly silent too; a count is a spike against the
same part of earlier weeks, robustly, and never on a handful of events.
"""

from datetime import datetime, timedelta

import pytest
from app.services import activity_baseline as baseline

NORMAL = baseline.SENSITIVITIES["normal"]
CLOCK = datetime(2026, 10, 10, 12, 0)


def test_epoch_hours_round_trip():
    hour = baseline.epoch_hour(CLOCK + timedelta(minutes=59))
    assert baseline.hour_start(hour) == CLOCK
    assert baseline.epoch_seconds(datetime(1970, 1, 1, 1)) == 3600


def test_gap_percentiles_weigh_each_gap_and_need_two_events():
    assert baseline.gap_percentile({}, 0.9) == 0.0
    assert baseline.gap_percentile({5: 1}, 0.9) == 0.0
    # Five events in one hour, then one a day later.
    hours = {0: 5, 24: 1}
    assert baseline.gap_percentile(hours, 0.5) == 720
    assert baseline.gap_percentile(hours, 0.9) == 86400
    # Zero counts are ignored.
    assert baseline.gap_percentile({0: 1, 1: 0, 2: 1}, 0.9) == 7200


def weekly(days_back: int, hour_of_day: int, *, skip=()):
    """One event a day at ``hour_of_day`` for ``days_back`` days before CLOCK."""
    start = baseline.epoch_hour(CLOCK) // 24 * 24
    return {
        start - 24 * day + hour_of_day: 1
        for day in range(1, days_back + 1)
        if day not in skip
    }


def test_nearby_weeks_compare_the_same_span_without_overlapping_it():
    hours = weekly(70, 9)
    # The span from 08:00 to 10:00 four days ago: every nearby week had the
    # 09:00 event.
    start = CLOCK - timedelta(days=4, hours=4)
    weeks = baseline.nearby_weeks(
        baseline.Totals(hours),
        start,
        start + timedelta(hours=2),
        available_from=CLOCK - timedelta(days=70),
        available_to=CLOCK,
    )
    assert (weeks.compared, weeks.silent, weeks.usual_events) == (8, 0, 1.0)
    assert weeks.enough and not weeks.usually_silent
    # A night span is silent in every week compared.
    night = CLOCK - timedelta(days=4, hours=12)
    weeks = baseline.nearby_weeks(
        baseline.Totals(hours),
        night,
        night + timedelta(hours=6),
        available_from=CLOCK - timedelta(days=70),
        available_to=CLOCK,
    )
    assert (weeks.compared, weeks.silent) == (8, 8)
    assert weeks.usually_silent
    # Spans outside the counts, or overlapping the span itself, are not used.
    weeks = baseline.nearby_weeks(
        baseline.Totals(hours),
        CLOCK - timedelta(days=10),
        CLOCK,
        available_from=CLOCK - timedelta(days=20),
        available_to=CLOCK,
    )
    assert (weeks.compared, weeks.enough, weeks.usual_events) == (0, False, 0.0)
    assert not weeks.usually_silent


def test_a_span_shorter_than_an_hour_reads_the_hours_it_touches():
    hours = {baseline.epoch_hour(CLOCK) - 168: 2}
    weeks = baseline.nearby_weeks(
        baseline.Totals(hours),
        CLOCK + timedelta(minutes=10),
        CLOCK + timedelta(minutes=40),
        available_from=CLOCK - timedelta(days=30),
        available_to=CLOCK + timedelta(hours=1),
    )
    assert weeks.compared == 4 and weeks.silent == 3


def test_a_silence_is_long_against_the_gaps_and_quiet_unless_usual():
    hours = weekly(60, 9)
    last = CLOCK - timedelta(days=2, hours=3)
    silence = baseline.assess_silence(
        hours,
        last_seen=last,
        clock=CLOCK,
        available_from=CLOCK - timedelta(days=60),
        sensitivity=NORMAL,
    )
    assert silence.usual_longest_gap == 86400
    assert silence.threshold == 2 * 86400
    assert silence.long and silence.quiet and not silence.usual_lull
    # A collection schedule raises the threshold.
    slow = baseline.assess_silence(
        hours,
        last_seen=last,
        clock=CLOCK,
        available_from=CLOCK - timedelta(days=60),
        sensitivity=NORMAL,
        poll_seconds=200000,
    )
    assert slow.threshold == 400000 and not slow.long


def test_a_long_silence_the_same_hours_share_is_a_usual_lull():
    # Business hours: an event each hour from 09:00 to 17:00 on weekdays.
    hours = {}
    for day in range(1, 60):
        moment = CLOCK - timedelta(days=day)
        if moment.weekday() < 5:
            for hour in range(9, 18):
                hours[baseline.epoch_hour(moment.replace(hour=hour))] = 1
    # From Friday evening to the next Monday morning.
    friday = datetime(2026, 10, 9, 17, 30)
    silence = baseline.assess_silence(
        hours,
        last_seen=friday,
        clock=datetime(2026, 10, 12, 8, 0),
        available_from=friday - timedelta(days=59),
        sensitivity=NORMAL,
    )
    assert silence.long and silence.usual_lull and not silence.quiet


def test_spikes_need_history_enough_events_and_a_robust_margin():
    assert baseline.spike(50, [1, 1], sensitivity=NORMAL) is None
    assert baseline.spike(4, [0, 0, 0], sensitivity=NORMAL) is None
    found = baseline.spike(30, [2, 3, 2, 4], sensitivity=NORMAL)
    assert found is not None
    assert found.expected == 2.5 and found.count == 30
    assert found.ratio == 12
    # Three times the usual but within the spread of a noisy source.
    assert baseline.spike(30, [2, 40, 3, 35, 10], sensitivity=NORMAL) is None
    # Far outside the spread but not three times the usual.
    assert baseline.spike(25, [10, 10, 10], sensitivity=NORMAL) is None
    # Sensitivity moves the margin.
    assert baseline.spike(16, [4, 6, 5], sensitivity=NORMAL) is not None
    low = baseline.SENSITIVITIES["low"]
    assert baseline.spike(16, [4, 6, 5], sensitivity=low) is None
    assert baseline.Spike(count=6, expected=0.0, score=6).ratio == 6


def test_daily_and_weekday_comparisons():
    assert baseline.daily_counts({0: 2, 23: 1, 24: 4}) == {0: 3, 1: 4}
    days = {day: day for day in range(0, 70)}
    assert baseline.weekday_comparables(days, 63, first_day=0) == [
        56,
        49,
        42,
        35,
        28,
        21,
        14,
        7,
    ]
    # A younger source compares with the fortnight before.
    assert baseline.weekday_comparables(days, 20, first_day=5) == list(range(6, 20))
    assert baseline.weekday_comparables(days, 3, first_day=0) == [0, 1, 2]


def test_hourly_comparisons_and_busy_hours():
    hours = {100 - 168: 3, 101 - 168: 4, 99 - 168 * 2: 5}
    assert baseline.hour_comparables(hours, 100, first_hour=99 - 168 * 2) == [
        0,
        3,
        4,
        5,
        0,
        0,
    ]
    assert baseline.hour_comparables(hours, 100, first_hour=100) == []
    recent = {hour: 1 for hour in range(0, 336)} | {50: 9}
    assert baseline.busy_hour(recent, 336, first_hour=0) == 1
    assert baseline.busy_hour(recent, 51, first_hour=0) == 9
    assert baseline.busy_hour(recent, 10, first_hour=10) == 0.0


@pytest.mark.parametrize(
    "first,second,expected",
    [
        ({0: 1, 1: 2, 2: 3}, {0: 2, 1: 4, 2: 6}, 1.0),
        ({0: 1, 1: 2, 2: 3}, {0: 3, 1: 2, 2: 1}, -1.0),
        ({0: 1, 1: 1, 2: 1}, {0: 3, 1: 2, 2: 1}, 0.0),
    ],
)
def test_correlation(first, second, expected):
    assert baseline.correlation(first, second, range(3)) == pytest.approx(expected)
    assert baseline.correlation(first, second, range(1)) == 0.0
