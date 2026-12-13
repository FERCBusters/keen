"""Anomaly detection: spikes, drops and the sources that change together.

Detection judges each source with Source insights' own judgement and the
shared spike test, opens one anomaly for sources whose changes coincide,
tells administrators and holders of anomaly.manage, and ends changes once a
source is back to its rhythm. Every scenario runs on PostgreSQL against a
source's own synthetic history.
"""

import uuid
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from app.core.config import settings
from app.db.models import (
    Anomaly,
    AnomalyMember,
    AnomalyWatch,
    Event,
    InboxItem,
    Incident,
    IncidentEvent,
    Story,
)
from app.services import activity_baseline as baseline
from app.services import inbox
from app.services.anomalies import detection, records
from mosp.services.errors import DomainError
from sqlalchemy import insert, text
from sqlalchemy.exc import OperationalError

# Imported fixture: the assembled application with an in-memory session store.
from tests.test_assembled_authority_regressions import keen  # noqa: F401

# Detection runs twenty minutes past the hour; the 10:00 hour is the latest
# it judges at 12:20 (an hour is judged half an hour after it ends).
NOW = datetime(2026, 10, 10, 12, 20)
HOUR = timedelta(hours=1)


def add(db, source, moments, *, summary="event"):
    db.execute(
        insert(Event),
        [
            {
                "id": uuid.uuid4(),
                "source": source,
                "timestamp": moment,
                "summary": summary,
                "raw_pointer": {},
                "normalized_payload": {},
                "external_id": uuid.uuid4().hex,
                "created_at": moment,
            }
            for moment in moments
        ],
    )
    db.commit()


def hourly(*, days=60, end=NOW, per_hour=1, skip=lambda moment: False):
    """Events through every hour of ``days`` days before ``end``."""
    top = end.replace(minute=0, second=0, microsecond=0)
    return [
        top - HOUR * n + timedelta(minutes=5 + 10 * k)
        for n in range(1, days * 24 + 1)
        for k in range(per_hour)
        if not skip(top - HOUR * n)
    ]


def burst(at, count):
    return [at + timedelta(seconds=30 * k) for k in range(count)]


def run(db, at=NOW):
    return detection.detect(db, now=at)


def anomalies(db):
    return db.query(Anomaly).order_by(Anomaly.detected_at, Anomaly.started_at).all()


def members(db, anomaly):
    return (
        db.query(AnomalyMember)
        .filter_by(anomaly_id=anomaly.id)
        .order_by(AnomalyMember.source)
        .all()
    )


@pytest.fixture
def world(keen):  # noqa: F811 - fixture imported above
    admin = keen.user(role="admin")
    manager = keen.user("anomaly.manage")
    reader = keen.user("anomaly.read")
    return SimpleNamespace(
        db=keen.db, keen=keen, admin=admin, manager=manager, reader=reader
    )


def test_a_spike_opens_an_anomaly_tells_its_people_and_ends_after_ordinary_hours(
    world,
):
    db = world.db
    add(db, "ci", hourly())
    spike_hour = datetime(2026, 10, 10, 10, 0)
    add(db, "ci", burst(spike_hour + timedelta(minutes=20), 40))
    result = run(db)
    assert result["skipped"] is False and result["sources"] == 1
    [anomaly] = anomalies(db)
    assert result["opened"] == [str(anomaly.id)] and result["correlated"] == []
    assert (anomaly.direction, anomaly.status, anomaly.started_at) == (
        "spike",
        "open",
        spike_hour,
    )
    assert anomaly.ended_at is None and not anomaly.correlated and not anomaly.broad
    [member] = members(db, anomaly)
    assert (member.source, member.kind, member.observed_events) == ("ci", "spike", 41)
    assert member.expected_events == 1 and member.score >= 4
    # Administrators and holders of anomaly.manage are told; readers are not.
    told = {
        row.user_id
        for row in db.query(InboxItem).filter_by(
            kind=inbox.ANOMALY_OPENED, subject_id=anomaly.id
        )
    }
    assert told == {world.admin.id, world.manager.id}
    watch = db.get(AnomalyWatch, "ci")
    assert watch.evaluated_through == datetime(2026, 10, 10, 11, 0)
    # The same pass again judges no hour twice and opens nothing.
    assert run(db)["opened"] == []
    # Ordinary hours: the first keeps the spike open, the second ends it.
    add(db, "ci", [datetime(2026, 10, 10, 11, 5), datetime(2026, 10, 10, 12, 5)])
    run(db, NOW + HOUR)
    db.refresh(member)
    assert member.ended_at is None and member.normal_hours == 1
    run(db, NOW + 2 * HOUR)
    db.refresh(member)
    db.refresh(anomaly)
    assert member.ended_at == spike_hour + HOUR
    assert anomaly.ended_at == spike_hour + HOUR


def test_a_spike_lasting_several_hours_grows_one_member(world):
    db = world.db
    add(db, "ci", hourly())
    first = datetime(2026, 10, 10, 9, 0)
    add(db, "ci", burst(first + timedelta(minutes=20), 40))
    run(db, NOW - HOUR)
    add(db, "ci", burst(first + timedelta(hours=1, minutes=20), 60))
    run(db)
    [anomaly] = anomalies(db)
    [member] = members(db, anomaly)
    assert member.observed_events == 41 + 61
    assert member.expected_events == 2 and member.ended_at is None


def test_hours_are_judged_once_settled_and_catch_up_is_bounded(world, monkeypatch):
    db = world.db
    add(db, "ci", hourly())
    db.add(
        AnomalyWatch(
            source="ci",
            sensitivity="normal",
            evaluated_through=NOW - timedelta(days=5),
            updated_at=NOW,
        )
    )
    db.commit()
    judged = []
    real = baseline.hour_comparables

    def counted(hours, hour, *, first_hour):
        judged.append(hour)
        return real(hours, hour, first_hour=first_hour)

    monkeypatch.setattr(detection, "hour_comparables", counted)
    run(db)
    assert len(judged) == detection.CATCH_UP_HOURS
    assert baseline.hour_start(judged[-1]) == datetime(2026, 10, 10, 10, 0)
    # A polled source's hours wait for its collection run.
    monkeypatch.setattr(detection, "poll_seconds", lambda source: 7200.0)
    assert detection._last_settled("ci", NOW) == baseline.epoch_hour(NOW) - 3


def test_a_young_or_bursty_source_opens_no_spike(world):
    db = world.db
    # Two weeks of history: too few weeks to compare an hour with.
    add(db, "young", hourly(days=14))
    add(db, "young", burst(datetime(2026, 10, 10, 10, 20), 40))
    # A busy hour no busier than the fortnight's busiest few is not a spike.
    add(db, "bursty", hourly())
    for day in (2, 4, 6, 8, 10):
        add(
            db,
            "bursty",
            burst(datetime(2026, 10, 10, 15, 20) - timedelta(days=day), 60),
        )
    add(db, "bursty", burst(datetime(2026, 10, 10, 10, 20), 40))
    assert run(db)["opened"] == []


def test_sources_changing_together_share_one_correlated_anomaly(world):
    db = world.db
    add(db, "ci", hourly())
    # Every other hour: its counts do not move with the steady source's.
    add(db, "deploys", hourly(skip=lambda moment: moment.hour % 2 == 1))
    at = datetime(2026, 10, 10, 10, 20)
    add(db, "ci", burst(at, 40))
    add(db, "deploys", burst(at, 40))
    result = run(db)
    [anomaly] = anomalies(db)
    assert result["opened"] == [str(anomaly.id)]
    # Opened and correlated in one pass: one notification says so.
    assert result["correlated"] == []
    assert anomaly.correlated
    assert [(m.source, m.usually_together) for m in members(db, anomaly)] == [
        ("ci", False),
        ("deploys", False),
    ]


def test_a_source_joining_later_makes_an_open_anomaly_correlated(world):
    db = world.db
    add(db, "ci", hourly())
    add(db, "deploys", hourly(skip=lambda moment: moment.hour % 2 == 1))
    add(db, "ci", burst(datetime(2026, 10, 10, 9, 20), 40))
    run(db, NOW - HOUR)
    add(db, "deploys", burst(datetime(2026, 10, 10, 10, 20), 40))
    result = run(db)
    [anomaly] = anomalies(db)
    assert result["opened"] == [] and result["correlated"] == [str(anomaly.id)]
    assert anomaly.started_at == datetime(2026, 10, 10, 9, 0)
    told = {
        row.user_id
        for row in db.query(InboxItem).filter_by(kind=inbox.ANOMALY_CORRELATED)
    }
    assert told == {world.admin.id, world.manager.id}


def test_sources_that_usually_move_together_are_not_called_correlated(world):
    db = world.db
    # Both rise and fall with the working day.
    busy = lambda moment: 9 <= moment.hour <= 17  # noqa: E731
    for source in ("syslog", "tetragon"):
        add(db, source, hourly())
        add(db, source, hourly(skip=lambda moment: not busy(moment), per_hour=3))
    at = datetime(2026, 10, 10, 10, 20)
    add(db, "syslog", burst(at, 80))
    add(db, "tetragon", burst(at, 80))
    run(db)
    [anomaly] = anomalies(db)
    assert not anomaly.correlated
    assert [m.usually_together for m in members(db, anomaly)] == [False, True]


def test_a_source_that_stops_opens_a_drop_that_ends_when_it_resumes(world):
    db = world.db
    add(db, "ci", hourly(skip=lambda moment: moment >= NOW - timedelta(days=3)))
    result = run(db)
    [anomaly] = anomalies(db)
    assert result["opened"] == [str(anomaly.id)]
    [member] = members(db, anomaly)
    assert (anomaly.direction, member.kind) == ("drop", "quiet")
    last = datetime(2026, 10, 7, 12, 5)
    assert member.started_at == last == anomaly.started_at
    # The same 71 whole hours of each nearby week held an event each.
    assert member.expected_events == 71 and member.observed_events == 0
    # Still quiet an hour later: the same member, refreshed.
    run(db, NOW + HOUR)
    assert db.query(AnomalyMember).count() == 1
    add(db, "ci", [NOW + timedelta(hours=1, minutes=30)])
    run(db, NOW + 2 * HOUR)
    db.refresh(member)
    db.refresh(anomaly)
    assert member.ended_at == NOW + 2 * HOUR == anomaly.ended_at


def test_a_quiet_source_needs_weeks_to_compare_and_a_usual_lull_opens_nothing(world):
    db = world.db
    # Ten days of history: quiet on its page, but too young for an alert.
    add(
        db,
        "young",
        hourly(days=10, skip=lambda moment: moment >= NOW - timedelta(days=2)),
    )
    # Working hours only: a weekend silence is its usual lull.
    add(
        db,
        "office",
        hourly(skip=lambda moment: moment.weekday() >= 5 or not 9 <= moment.hour < 17),
    )
    assert run(db, datetime(2026, 10, 11, 12, 20))["opened"] == []


def test_failing_collection_is_its_own_kind_of_drop(world, monkeypatch):
    db = world.db
    monkeypatch.setattr(settings, "rss_enabled", True)
    monkeypatch.setattr(
        "app.services.source_insights.last_run_failed", lambda source: True
    )
    add(db, "rss", hourly(skip=lambda moment: moment >= NOW - timedelta(days=1)))
    run(db)
    [anomaly] = anomalies(db)
    assert [m.kind for m in members(db, anomaly)] == ["collection_failing"]
    # When collection recovers but the source stays quiet, the drop is quiet.
    monkeypatch.setattr(
        "app.services.source_insights.last_run_failed", lambda source: False
    )
    run(db, NOW + HOUR)
    assert [m.kind for m in members(db, anomaly)] == ["quiet"]


def test_most_sources_going_quiet_together_is_broad(world):
    db = world.db
    stopped = lambda moment: moment >= NOW - timedelta(days=2)  # noqa: E731
    for source in ("a", "b", "c"):
        add(db, source, hourly(skip=stopped))
    run(db)
    [anomaly] = anomalies(db)
    assert anomaly.broad and len(members(db, anomaly)) == 3


def test_a_muted_source_opens_nothing_and_its_changes_end(world):
    db = world.db
    add(db, "ci", hourly(skip=lambda moment: moment >= NOW - timedelta(days=3)))
    add(db, "ci", burst(datetime(2026, 10, 1, 10, 20), 1))
    run(db)
    [member] = db.query(AnomalyMember).all()
    watch = db.get(AnomalyWatch, "ci")
    watch.muted_until = NOW + timedelta(days=1)
    db.commit()
    run(db, NOW + HOUR)
    db.refresh(member)
    assert member.ended_at == NOW + HOUR
    assert watch.evaluated_through == datetime(2026, 10, 10, 12, 0)
    # A spike while muted opens nothing either.
    add(db, "ci", burst(datetime(2026, 10, 10, 13, 20), 40))
    assert run(db, NOW + 3 * HOUR)["opened"] == []
    # Muted forever, a source is still passed over long after any timed mute
    # would have ended.
    watch.muted_until, watch.muted_forever = None, True
    db.commit()
    later = NOW + timedelta(days=400)
    add(db, "ci", burst(later - 3 * HOUR, 40))
    assert run(db, later)["opened"] == []
    db.refresh(watch)
    assert watch.evaluated_through == later.replace(minute=0) - HOUR


def test_the_diary_is_not_watched_and_only_one_pass_runs(world):
    db = world.db
    add(db, "diary", hourly(days=2))
    assert detection._watched(db, NOW) == []
    engine = db.get_bind().engine
    with engine.connect() as other:
        other.execute(text("SELECT pg_advisory_lock(:key)"), {"key": detection._LOCK})
        try:
            assert run(db) == {
                "skipped": True,
                "opened": [],
                "correlated": [],
                "ended": [],
            }
        finally:
            other.execute(
                text("SELECT pg_advisory_unlock(:key)"), {"key": detection._LOCK}
            )


class _Cancelled(Exception):
    pgcode = "57014"


def test_a_source_that_takes_too_long_waits_while_the_others_are_judged(
    world, monkeypatch
):
    db = world.db
    for source in ("fast", "slow"):
        add(db, source, hourly())
        add(db, source, burst(datetime(2026, 10, 10, 10, 20), 40))
    real = detection._judge_source

    def judged(session, run_, source):
        real(session, run_, source)
        if source == "slow":
            # Its statement ran out after it opened an anomaly: that goes too.
            raise OperationalError("SELECT", {}, _Cancelled())

    monkeypatch.setattr(detection, "_judge_source", judged)
    result = run(db)
    assert result["timed_out"] == 1 and result["sources"] == 2
    [anomaly] = anomalies(db)
    assert result["opened"] == [str(anomaly.id)]
    assert [m.source for m in members(db, anomaly)] == ["fast"]
    assert db.get(AnomalyWatch, "fast") is not None
    assert db.get(AnomalyWatch, "slow") is None

    # Any other database failure is a failure.
    def broken(session, run_, source):
        raise OperationalError("SELECT", {}, Exception("connection lost"))

    monkeypatch.setattr(detection, "_judge_source", broken)
    with pytest.raises(OperationalError):
        run(db, NOW + HOUR)


def _settled(db, status, *, source, ended, story=None):
    anomaly = Anomaly(
        direction="spike",
        status=status,
        started_at=ended - HOUR,
        ended_at=ended,
        detected_at=ended,
        updated_at=ended,
        story_id=story,
        opened_notified_at=ended,
    )
    db.add(anomaly)
    db.flush()
    db.add(
        AnomalyMember(
            anomaly_id=anomaly.id,
            source=source,
            kind="spike",
            started_at=ended - HOUR,
            ended_at=ended,
        )
    )
    return anomaly


def test_anomalies_go_with_their_events_unless_made_into_a_record(world):
    db = world.db
    # Retention has kept "ci" from four days ago.
    add(db, "ci", hourly(days=4))
    story = Story(
        title="Release storm",
        summary="",
        status="open",
        version=1,
        created_at=NOW,
        updated_at=NOW,
    )
    db.add(story)
    db.flush()
    gone = _settled(db, "dismissed", source="ci", ended=NOW - timedelta(days=10))
    unread = _settled(db, "open", source="ci", ended=NOW - timedelta(days=9))
    held = _settled(db, "open", source="ci", ended=NOW - timedelta(days=3))
    promoted = _settled(
        db, "promoted", source="ci", ended=NOW - timedelta(days=10), story=story.id
    )
    for row in (gone, unread, held):
        db.add(
            InboxItem(
                user_id=world.admin.id, kind=inbox.ANOMALY_OPENED, subject_id=row.id
            )
        )
    db.commit()
    assert run(db)["removed"] == 2
    assert {row.id for row in anomalies(db)} == {held.id, promoted.id}
    assert [row.subject_id for row in db.query(InboxItem)] == [held.id]


def test_a_continuing_change_ends_and_goes_once_its_source_holds_no_events(world):
    db = world.db
    anomaly = Anomaly(
        direction="drop",
        status="open",
        started_at=NOW - timedelta(days=200),
        detected_at=NOW - timedelta(days=199),
        updated_at=NOW - timedelta(days=199),
    )
    db.add(anomaly)
    db.flush()
    db.add(
        AnomalyMember(
            anomaly_id=anomaly.id,
            source="retired",
            kind="quiet",
            started_at=anomaly.started_at,
        )
    )
    db.commit()
    assert detection._watched(db, NOW) == ["retired"]
    # Its change ends, and with no events left, the anomaly goes too.
    assert run(db)["removed"] == 1
    assert anomalies(db) == []
    assert db.get(AnomalyWatch, "retired").evaluated_through is not None


def test_events_kept_for_an_incident_never_make_deleted_weeks_look_quiet(world):
    db = world.db
    # Retention keeps "ci" for a week; one event from two months ago is kept
    # because an incident gathers it.
    add(db, "ci", hourly(days=7))
    add(db, "ci", [NOW - timedelta(days=60)])
    old = db.query(Event).filter(Event.timestamp == NOW - timedelta(days=60)).one()
    incident = Incident(title="Old outage", created_at=NOW, updated_at=NOW)
    db.add(incident)
    db.flush()
    db.add(IncidentEvent(incident_id=incident.id, event_id=old.id))
    db.commit()
    # An ordinary busy hour against weeks that were deleted, not silent.
    add(db, "ci", burst(datetime(2026, 10, 10, 10, 20), 6))
    assert run(db)["opened"] == []
    assert anomalies(db) == []


def test_an_anomaly_a_pass_could_not_announce_is_announced_by_the_next(
    world, monkeypatch
):
    db = world.db
    add(db, "ci", hourly())
    add(db, "ci", burst(datetime(2026, 10, 10, 10, 20), 40))

    def out_of_time(*args):
        raise TimeoutError("soft time limit")

    real = detection._settle_anomalies
    monkeypatch.setattr(detection, "_settle_anomalies", out_of_time)
    with pytest.raises(TimeoutError):
        run(db)
    # The source's judgement was committed; nobody has been told.
    [anomaly] = anomalies(db)
    assert anomaly.opened_notified_at is None
    assert db.query(InboxItem).count() == 0
    monkeypatch.setattr(detection, "_settle_anomalies", real)
    add(db, "ci", [datetime(2026, 10, 10, 12, 5), datetime(2026, 10, 10, 13, 5)])
    told = []
    result = detection.detect(
        db, now=NOW + HOUR, announced=lambda *ids: told.append(ids)
    )
    assert result["opened"] == [str(anomaly.id)]
    assert told == [([str(anomaly.id)], [], [])]
    assert db.query(InboxItem).filter_by(subject_id=anomaly.id).count() == 2
    db.refresh(anomaly)
    assert anomaly.opened_notified_at is not None
    # Announced once.
    assert detection.detect(db, now=NOW + 2 * HOUR)["opened"] == []


def test_an_anomaly_settled_before_it_was_announced_tells_nobody(world):
    db = world.db
    db.add(
        Anomaly(
            direction="spike",
            status="dismissed",
            started_at=NOW,
            detected_at=NOW,
            updated_at=NOW,
            correlated=True,
        )
    )
    db.commit()
    assert run(db)["opened"] == []
    [anomaly] = anomalies(db)
    assert anomaly.opened_notified_at and anomaly.correlated_notified_at
    assert db.query(InboxItem).count() == 0


def test_the_end_of_an_open_anomaly_is_announced_to_the_webhooks_once(world):
    db = world.db
    add(db, "ci", hourly(skip=lambda moment: moment >= NOW - timedelta(days=3)))
    told = []

    def detect(at):
        return detection.detect(db, now=at, announced=lambda *ids: told.append(ids))

    detect(NOW)
    [anomaly] = anomalies(db)
    assert told == [([str(anomaly.id)], [], [])]
    add(db, "ci", [NOW + timedelta(hours=1, minutes=30)])
    result = detect(NOW + 2 * HOUR)
    assert result["ended"] == [str(anomaly.id)]
    assert told[1:] == [([], [], [str(anomaly.id)])]
    db.refresh(anomaly)
    assert anomaly.ended_notified_at is not None
    # Only the webhooks are told: nobody's inbox gains an item for the end.
    assert db.query(InboxItem).filter_by(subject_id=anomaly.id).count() == 2
    assert detect(NOW + 3 * HOUR)["ended"] == []
    # Continuing again, as when a source rejoins it, it is told of its next
    # end too.
    [member] = members(db, anomaly)
    member.ended_at = None
    again = detection._Pass(clock=NOW, announced=told.append, touched={anomaly.id})
    detection._settle_anomalies(db, again, 1)
    assert (anomaly.ended_at, anomaly.ended_notified_at) == (None, None)


def test_a_change_joining_an_ended_anomaly_makes_it_going_again_as_it_commits(world):
    db = world.db
    add(db, "ci", hourly(skip=lambda moment: moment >= NOW - timedelta(days=3)))
    run(db)
    add(db, "ci", [NOW + timedelta(hours=1, minutes=30)])
    run(db, NOW + 2 * HOUR)
    [anomaly] = anomalies(db)
    assert anomaly.ended_at and anomaly.ended_notified_at
    # Each source's judgement commits before the pass settles its anomalies.
    # A reviewer listing ended anomalies between the two reads the version
    # the join gave the anomaly, and must not dismiss it as ended.
    rejoin = detection._Pass(clock=NOW + 3 * HOUR, announced=detection._ignored)
    detection._join(
        db,
        rejoin,
        direction="drop",
        member=AnomalyMember(
            source="deploys",
            kind="quiet",
            started_at=anomaly.started_at,
            observed_events=0,
            expected_events=1,
            score=2.0,
        ),
    )
    db.commit()
    db.refresh(anomaly)
    assert (anomaly.ended_at, anomaly.ended_notified_at) == (None, None)
    listed = records.DismissEndedPayload(
        dismissal="expected",
        anomalies=[{"id": anomaly.id, "expected_version": anomaly.version}],
    )
    with pytest.raises(DomainError, match="^This anomaly is still going$"):
        records.dismiss_ended(payload=listed, user=world.manager, db=db)
    db.rollback()
    assert db.get(Anomaly, anomaly.id).status == "open"


def test_an_end_announced_with_its_opening_or_after_settling_tells_no_more(world):
    db = world.db
    ended = NOW - HOUR
    # Opened and ended before a pass announced it: told once, as it opened.
    first = Anomaly(
        direction="spike",
        status="open",
        started_at=NOW - 3 * HOUR,
        ended_at=ended,
        detected_at=NOW,
        updated_at=NOW,
    )
    # Dismissed, then ended: its end is for nobody.
    second = Anomaly(
        direction="drop",
        status="dismissed",
        started_at=NOW - 3 * HOUR,
        ended_at=ended,
        detected_at=NOW,
        updated_at=NOW,
        opened_notified_at=NOW,
    )
    db.add_all([first, second])
    db.flush()
    # Their events are still held, so neither is removed with them.
    add(db, "ci", [NOW - 4 * HOUR])
    db.add_all(
        AnomalyMember(
            anomaly_id=row.id,
            source="ci",
            kind=kind,
            started_at=row.started_at,
            ended_at=ended,
        )
        for row, kind in ((first, "spike"), (second, "quiet"))
    )
    db.commit()
    result = run(db)
    assert (result["opened"], result["ended"]) == ([str(first.id)], [])
    db.refresh(first)
    db.refresh(second)
    assert first.ended_notified_at and second.ended_notified_at


def test_the_sources_judged_longest_ago_are_judged_first(world):
    db = world.db
    for source in ("a", "b", "c"):
        add(db, source, hourly(days=2))
    db.add_all(
        [
            AnomalyWatch(
                source="a", evaluated_through=NOW, sensitivity="normal", updated_at=NOW
            ),
            AnomalyWatch(
                source="c",
                evaluated_through=NOW - HOUR,
                sensitivity="normal",
                updated_at=NOW,
            ),
        ]
    )
    db.commit()
    assert detection._watched(db, NOW) == ["b", "c", "a"]
