"""Source activity insights: quiet detection, spikes, repeats and suggestions.

The service tests run against a source's own history; the assembled
application tests cover the permission boundary of the two new read routes.
"""

import uuid
from datetime import datetime, timedelta

import pytest
from app.core import cache, source_meta
from app.core.config import settings
from app.db.models import (
    AnomalyWatch,
    ControlItem,
    Event,
    Framework,
    Incident,
    IncidentEvent,
    Mapping,
    SourceIngestionState,
    User,
)
from app.services import source_insights as insights
from app.services.events import event_control_suggestions
from app.services.evidence_retention import oldest_deletable
from mosp.services.errors import DomainError
from sqlalchemy.orm import Session

# Imported fixture: the assembled application with an in-memory session store.
from tests.test_assembled_authority_regressions import keen  # noqa: F401

NOW = datetime(2026, 10, 10, 12, 0, 0)
FW = "fw-insights"


@pytest.fixture(autouse=True)
def uncached(monkeypatch):
    monkeypatch.setattr(cache.settings, "aggregate_cache_ttl_seconds", 0)
    # Source labels come from the shipped defaults, not a database.
    monkeypatch.setattr(source_meta, "_configured_source_meta", lambda _: {})


@pytest.fixture
def db(postgres_engine):
    engine = postgres_engine
    with Session(engine) as session:
        session.add(Framework(slug=FW))
        session.add(
            ControlItem(framework_slug=FW, type="control", ref="A.1", title="A.1")
        )
        session.commit()
        yield session
    engine.dispose()


@pytest.fixture
def user(db):
    row = User(username="reader", password_hash="x", role="normal", is_active=True)
    db.add(row)
    db.commit()
    return row


def add_events(db, timestamps, *, source="ci", summary="deploy {n} finished"):
    rows = []
    for n, ts in enumerate(timestamps):
        rows.append(
            Event(
                id=uuid.uuid4(),
                source=source,
                timestamp=ts,
                summary=summary.format(n=n),
                action="deploy",
                system="build",
                outcome="success",
                raw_pointer={},
                normalized_payload={},
                external_id=uuid.uuid4().hex,
            )
        )
    db.add_all(rows)
    db.commit()
    return rows


def hourly(count, *, end=NOW, step=timedelta(hours=1)):
    return [end - step * i for i in range(count)]


def run(db, user, **kwargs):
    return insights.source_insights(
        source_name="ci", framework=FW, db=db, user=user, now=NOW, **kwargs
    )


def test_summary_patterns_collapse_identifiers_and_numbers():
    pattern = insights.summary_pattern(
        "Job 1234 on host web-01 finished for 9f1c2a7e-0000-4000-8000-0123456789ab in 3.5s"
    )
    assert pattern == "job # on host web-# finished for {id} in #s"
    assert insights.summary_pattern("  Mixed   CASE  ") == "mixed case"
    assert insights.summary_pattern("") == ""


@pytest.mark.parametrize(
    "seconds,label",
    [
        (5, "under a minute"),
        (60, "1 minute"),
        (3600 * 26 + 120, "1 day 2 hours"),
        (86400 * 3, "3 days"),
    ],
)
def test_durations_read_naturally(seconds, label):
    assert insights.humanise_seconds(seconds) == label


def test_a_source_with_no_events_is_reported_as_such(db, user):
    result = run(db, user)
    assert result["status"] == "no_events"
    assert result["last_seen"] is None
    assert result["daily"][-1] == {"date": "2026-10-10", "count": 0}
    assert len(result["daily"]) == 91
    assert result["repeated_summaries"] == []


def test_too_few_events_give_no_baseline(db, user):
    add_events(db, [NOW - timedelta(days=2), NOW - timedelta(days=1)])
    result = run(db, user)
    assert result["status"] == "insufficient"
    assert result["since_last_seconds"] == 86400
    assert "no baseline" in result["message"]


def test_a_regular_source_is_active_when_its_last_event_is_recent(db, user):
    add_events(db, hourly(48, end=NOW - timedelta(minutes=30)))
    result = run(db, user)
    assert result["status"] == "active"
    assert result["typical_gap_seconds"] == 3600
    assert result["quiet_threshold_seconds"] == 7200
    assert result["quiet_periods"] == []
    assert "0.53 events per day over this 90-day window" in result["message"]


def test_a_regular_source_that_stops_is_quiet_relative_to_its_own_rhythm(db, user):
    add_events(db, hourly(48, end=NOW - timedelta(days=3)))
    result = run(db, user)
    assert result["status"] == "quiet"
    assert result["since_last_seconds"] == 3 * 86400
    assert result["message"].startswith("No events for 3 days;")
    assert (
        "90% of the gaps between its events in the last 16 weeks are at most 1 hour"
        in result["message"]
    )
    # Two days of history give no earlier weeks to compare with yet.
    assert result["weeks_compared"] == 0
    assert "once it holds 3 weeks of the source's events" in result["message"]
    assert result["history_short"] is True
    assert result["history_from"] == (NOW - timedelta(days=3, hours=47)).isoformat()


def test_a_daily_report_three_days_late_is_quiet_but_one_day_late_is_fine(db, user):
    add_events(db, hourly(20, end=NOW - timedelta(hours=30), step=timedelta(days=1)))
    assert run(db, user)["status"] == "active"
    db.query(Event).delete()
    db.commit()
    add_events(db, hourly(20, end=NOW - timedelta(days=3), step=timedelta(days=1)))
    assert run(db, user)["status"] == "quiet"


def test_quiet_periods_inside_the_window_are_listed_longest_first(db, user):
    recent = hourly(24, end=NOW - timedelta(minutes=10))
    older = hourly(24, end=NOW - timedelta(days=2))
    oldest = hourly(24, end=NOW - timedelta(days=8))
    add_events(db, recent + older + oldest)
    result = run(db, user)
    assert result["status"] == "active"
    labels = [p["label"] for p in result["quiet_periods"]]
    assert labels == ["5 days 1 hour", "1 day 50 minutes"]
    assert result["quiet_periods"][0]["start"] < result["quiet_periods"][0]["end"]


def test_spikes_stand_out_against_the_median_active_day(db, user):
    quiet_days = [NOW - timedelta(days=d, hours=1) for d in range(1, 15)]
    busy_day = [NOW - timedelta(days=5, minutes=m) for m in range(1, 21)]
    add_events(db, quiet_days + busy_day)
    result = run(db, user)
    assert [s["date"] for s in result["spikes"]] == ["2026-10-05"]
    spike = result["spikes"][0]
    assert spike["count"] == 21 and spike["baseline"] == 1 and spike["ratio"] == 21


def test_trend_compares_the_last_seven_days_with_the_seven_before(db, user):
    recent = [NOW - timedelta(days=d, hours=1) for d in range(0, 7)]
    previous = [NOW - timedelta(days=d, hours=1) for d in range(7, 14) for _ in (0, 1)]
    add_events(db, recent + previous)
    trend = run(db, user)["trend"]
    assert trend == {"recent_7_days": 7, "previous_7_days": 14, "change_pct": -50}


def test_repeated_summaries_group_by_pattern_and_prefer_an_unmapped_example(db, user):
    rows = add_events(
        db,
        hourly(6, end=NOW - timedelta(hours=1)),
        summary="Backup job {n} completed on srv-{n}",
    )
    add_events(db, hourly(2, end=NOW - timedelta(hours=2)), summary="One-off {n}")
    control = db.query(ControlItem).filter_by(framework_slug=FW).one()
    # The two most recent repeats are mapped; the example must be an unmapped one.
    for row in rows[:2]:
        db.add(
            Mapping(
                event_id=row.id,
                control_item_id=control.id,
                confidence=1,
                method="manual",
            )
        )
    db.commit()
    result = run(db, user)
    assert len(result["repeated_summaries"]) == 1
    group = result["repeated_summaries"][0]
    assert group["pattern"] == "backup job # completed on srv-#"
    assert group["count"] == 6 and group["unmapped_count"] == 4
    assert group["share_pct"] == 75
    assert group["example_event_id"] == str(rows[2].id)
    assert group["example"] == "Backup job 2 completed on srv-2"


def test_events_outside_the_window_shape_last_seen_only(db, user):
    # Older than the window and the sixteen weeks a silence is judged by.
    add_events(db, hourly(10, end=NOW - timedelta(days=200)))
    result = run(db, user, days=30)
    assert result["lifetime_events"] == 10
    assert result["window_events"] == 0
    assert result["status"] == "insufficient"
    assert result["last_seen"] == (NOW - timedelta(days=200)).isoformat()


def test_a_silence_is_judged_by_sixteen_weeks_whatever_the_window(db, user):
    add_events(db, hourly(10, end=NOW - timedelta(days=100)))
    result = run(db, user, days=30)
    assert result["window_events"] == 0
    assert result["baseline_events"] == 10
    assert result["status"] == "quiet"


def test_other_sources_and_window_sizes_are_validated(db, user):
    add_events(db, hourly(5), source="other")
    assert run(db, user)["status"] == "no_events"
    with pytest.raises(DomainError, match="^days must be between 7 and 365$"):
        run(db, user, days=3)
    with pytest.raises(DomainError, match="^days must be between 7 and 365$"):
        run(db, user, days=1000)
    with pytest.raises(
        DomainError, match="^source must be between 1 and 64 characters$"
    ):
        insights.source_insights(
            source_name="", framework=FW, db=db, user=user, now=NOW
        )


def test_event_control_suggestions_rank_the_catalogue_and_skip_mapped_refs(db, user):
    db.add_all(
        [
            ControlItem(
                framework_slug=FW,
                type="control",
                ref="BK-1",
                title="Information backup",
                meta={
                    "description": "Backup copies of information are taken and tested."
                },
            ),
            ControlItem(
                framework_slug=FW,
                type="control",
                ref="PH-1",
                title="Physical entry controls",
                meta={"description": "Secure areas are protected by entry controls."},
            ),
        ]
    )
    db.commit()
    (event,) = add_events(db, [NOW], summary="Nightly backup completed and tested")
    result = event_control_suggestions(
        event_id=str(event.id), framework=FW, db=db, user=user
    )
    assert result["unmapped"] is True
    assert [item["ref"] for item in result["items"]][:1] == ["BK-1"]
    assert "PH-1" not in [item["ref"] for item in result["items"]]
    assert result["items"][0]["reason"]
    backup = db.query(ControlItem).filter_by(ref="BK-1").one()
    db.add(
        Mapping(
            event_id=event.id, control_item_id=backup.id, confidence=1, method="manual"
        )
    )
    db.commit()
    result = event_control_suggestions(
        event_id=str(event.id), framework=FW, db=db, user=user
    )
    assert result["unmapped"] is False
    assert result["already_mapped"] == ["BK-1"]
    assert "BK-1" not in [item["ref"] for item in result["items"]]
    with pytest.raises(DomainError, match="^Event not found$"):
        event_control_suggestions(
            event_id=str(uuid.uuid4()), framework=FW, db=db, user=user
        )
    with pytest.raises(DomainError, match="^event_id must be a UUID$"):
        event_control_suggestions(event_id="nope", framework=FW, db=db, user=user)


def test_insight_routes_need_events_read(keen):  # noqa: F811 - fixture imported above
    keen.db.add(Framework(slug=FW))
    keen.db.add(
        Event(
            id=uuid.uuid4(),
            source="ci",
            timestamp=NOW,
            summary="deploy finished",
            raw_pointer={},
            normalized_payload={},
            external_id=uuid.uuid4().hex,
        )
    )
    keen.db.commit()
    event_id = str(keen.db.query(Event.id).filter(Event.source == "ci").scalar())
    paths = [
        f"/v1/sources/ci/insights?framework={FW}",
        f"/v1/events/{event_id}/control-suggestions?framework={FW}",
    ]
    for path in paths:
        refused = keen.client().get(path)
        assert (refused.status_code, refused.json()) == (
            401,
            {"detail": "Not authenticated"},
        )
        refused = keen.client(keen.user()).get(path)
        assert (refused.status_code, refused.json()) == (
            403,
            {"detail": "events.read permission required"},
        )
    reader = keen.client(keen.user("events.read"))
    insight = reader.get(paths[0])
    assert insight.status_code == 200, insight.text
    assert insight.json()["source"] == "ci"
    assert insight.json()["lifetime_events"] >= 1
    refused = reader.get(paths[0] + "&days=2")
    assert (refused.status_code, refused.json()) == (
        400,
        {"detail": "days must be between 7 and 365"},
    )
    refused = reader.get(paths[0] + "&days=abc")
    assert (refused.status_code, refused.json()) == (
        422,
        {
            "detail": [
                {
                    "type": "int_parsing",
                    "loc": ["query", "days"],
                    "msg": "Input should be a valid integer, unable to parse string as an integer",
                }
            ]
        },
    )
    suggestions = reader.get(paths[1])
    assert suggestions.status_code == 200, suggestions.text
    assert suggestions.json()["event_id"] == event_id


def test_daily_batches_describe_rate_without_claiming_continuous_arrivals(db, user):
    # Five articles collected together each day are taken as spread through
    # their hour, twelve minutes apart.
    add_events(
        db, [NOW - timedelta(days=day, hours=1) for day in range(7) for _ in range(5)]
    )
    result = run(db, user, days=7)
    assert result["window_events"] == 35
    assert result["average_events_per_day"] == 5
    assert result["typical_gap_seconds"] == 720
    assert result["usual_longest_gap_seconds"] == 86400
    assert "5 events per day over this 7-day window" in result["message"]
    assert "several a minute" not in result["message"]
    assert "one every" not in result["message"]


def test_activity_rate_includes_empty_days_and_excludes_future_events(db, user):
    add_events(db, [NOW - timedelta(days=2)] * 7 + [NOW + timedelta(days=1)] * 100)
    result = run(db, user, days=7)
    assert result["window_events"] == 7
    assert result["average_events_per_day"] == 1
    assert result["last_seen"] == (NOW - timedelta(days=2)).isoformat()


def test_a_silence_the_same_hours_of_nearby_weeks_share_is_a_usual_lull(db, user):
    # Working hours on weekdays for eight weeks; the clock is Monday 08:00.
    monday = datetime(2026, 10, 12, 8, 0)
    add_events(
        db,
        [
            moment
            for day in range(1, 60)
            for hour in range(9, 18)
            if (moment := (monday - timedelta(days=day)).replace(hour=hour)).weekday()
            < 5
        ],
    )

    def judged():
        return insights.source_insights(
            source_name="ci", framework=FW, db=db, user=user, now=monday
        )

    result = judged()
    assert result["status"] == "usual_lull"
    assert result["weeks_compared"] == 8 and result["weeks_silent"] == 8
    assert result["message"].startswith(
        "No events for 2 days 15 hours, as usual for this time of the week: the "
        "same hours were silent in 8 of the 8 nearby weeks compared;"
    )
    # Weekends inside the window are not listed as quiet periods.
    assert result["quiet_periods"] == []
    # A missing working day stands out.
    db.query(Event).filter(
        Event.timestamp >= datetime(2026, 9, 30),
        Event.timestamp < datetime(2026, 10, 1),
    ).delete()
    db.commit()
    periods = judged()["quiet_periods"]
    assert [(p["start"], p["end"]) for p in periods] == [
        ("2026-09-29T17:00:00", "2026-10-01T09:00:00")
    ]


def test_a_quiet_source_says_how_often_the_same_hours_had_events(db, user):
    add_events(db, hourly(24 * 40, end=NOW - timedelta(days=2)))
    result = run(db, user)
    assert result["status"] == "quiet"
    assert result["message"].endswith(
        "The same hours had events in 5 of the 5 nearby weeks compared."
    )
    # An evidence reader is not shown the source's anomaly watch.
    assert result["watch"] is None


def test_sensitivity_moves_the_quiet_threshold_and_the_spikes(db, user):
    add_events(db, hourly(24 * 20, end=NOW - timedelta(hours=3)))
    assert run(db, user)["status"] == "quiet"
    db.add(AnomalyWatch(source="ci", sensitivity="low", updated_at=NOW))
    db.commit()
    low = run(db, user)
    assert (low["status"], low["quiet_threshold_seconds"]) == ("active", 3 * 3600)
    # The watch judges the source for every reader, and is shown to those who
    # read anomalies.
    assert low["watch"] is None
    admin = User(username="admin", password_hash="x", role="admin", is_active=True)
    db.add(admin)
    db.commit()
    assert run(db, admin)["watch"] == {
        "source": "ci",
        "sensitivity": "low",
        "muted_until": None,
        "muted_forever": False,
        "evaluated_through": None,
    }


def test_the_longest_unusual_silences_are_listed_and_the_work_is_bounded(
    db, user, monkeypatch
):
    # A steady hourly source with seven silences of 4 to 10 hours.
    skipped = {
        NOW - timedelta(days=day, hours=hour)
        for day in range(1, 8)
        for hour in range(1, day + 3)
    }
    add_events(
        db,
        [
            moment
            for moment in hourly(24 * 9, end=NOW - timedelta(minutes=30))
            if moment.replace(minute=0) not in skipped
        ],
    )
    periods = run(db, user)["quiet_periods"]
    assert [p["seconds"] // 3600 for p in periods] == [10, 9, 8, 7, 6]
    monkeypatch.setattr(insights, "QUIET_PERIOD_CHECKS", 2)
    assert [p["seconds"] // 3600 for p in run(db, user)["quiet_periods"]] == [10, 9]


def test_a_paused_or_uncollected_source_is_not_judged_quiet(db, user, monkeypatch):
    add_events(db, hourly(48, end=NOW - timedelta(days=3)), source="rss")
    result = insights.source_insights(
        source_name="rss", framework=FW, db=db, user=user, now=NOW
    )
    assert result["status"] == "disabled"
    assert "does not collect from this source type" in result["message"]
    assert result["quiet_threshold_seconds"] is None
    monkeypatch.setattr(settings, "rss_enabled", True)
    db.add(SourceIngestionState(source="rss", paused=True, updated_at=NOW))
    db.commit()
    result = insights.source_insights(
        source_name="rss", framework=FW, db=db, user=user, now=NOW
    )
    assert result["status"] == "paused"
    assert "Collection from this source is paused" in result["message"]


def test_a_source_whose_collection_fails_says_so(db, user, monkeypatch):
    monkeypatch.setattr(settings, "rss_enabled", True)
    monkeypatch.setattr(insights, "last_run_failed", lambda source: True)
    add_events(db, hourly(48, end=NOW - timedelta(days=3)), source="rss")
    result = insights.source_insights(
        source_name="rss", framework=FW, db=db, user=user, now=NOW
    )
    assert result["status"] == "failing"
    assert (
        "every connection of the source's last collection run failed"
        in (result["message"])
    )
    # A recent event is active, whatever the last run.
    add_events(db, [NOW - timedelta(minutes=5)], source="rss")
    result = insights.source_insights(
        source_name="rss", framework=FW, db=db, user=user, now=NOW
    )
    assert result["status"] == "active"


def _kept_for_an_incident(db, event):
    incident = Incident(title="Kept", created_at=NOW, updated_at=NOW)
    db.add(incident)
    db.flush()
    db.add(IncidentEvent(incident_id=incident.id, event_id=event.id))
    db.commit()


def test_history_starts_at_the_oldest_event_retention_may_delete(db, user):
    # A week of hourly events, and one from two months ago an incident keeps.
    [kept] = add_events(db, [NOW - timedelta(days=60)])
    _kept_for_an_incident(db, kept)
    add_events(db, hourly(24 * 7, end=NOW - timedelta(minutes=30)))
    assert oldest_deletable(db, "ci", NOW) == NOW - timedelta(days=7, minutes=-30)
    result = run(db, user)
    assert result["history_from"] == (NOW - timedelta(days=7, minutes=-30)).isoformat()
    assert result["history_short"] is True
    # The deleted weeks are neither a quiet period nor the baseline of a spike.
    assert result["quiet_periods"] == []
    assert result["spikes"] == []
    assert result["status"] == "active"
    assert result["lifetime_events"] == 24 * 7 + 1


def test_a_source_holding_only_kept_events_has_no_baseline(db, user):
    rows = add_events(db, hourly(5, end=NOW - timedelta(days=1)))
    for row in rows:
        _kept_for_an_incident(db, row)
    assert oldest_deletable(db, "ci", NOW) is None
    result = run(db, user)
    assert (result["status"], result["history_from"]) == ("insufficient", None)
    assert result["history_short"] is True and result["spikes"] == []


def test_the_diary_is_complete_from_its_first_entry(db, user):
    add_events(db, hourly(24 * 30, end=NOW - timedelta(hours=1)), source="diary")
    assert oldest_deletable(db, "diary", NOW) is None
    result = insights.source_insights(
        source_name="diary", framework=FW, db=db, user=user, now=NOW
    )
    assert result["history_short"] is False
    assert result["history_from"] == (NOW - timedelta(days=30)).isoformat()
