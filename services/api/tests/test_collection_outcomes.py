"""A source's last collection outcome and its schedule, as anomaly detection
and Source insights read them.

A run of every connection notes whether any connection or input collected; a
source whose last run failed everywhere is failing rather than quiet. A run of
one connection says nothing about the others, and without Valkey nothing is
noted and nothing reads as failing.
"""

import fakeredis
import pytest
from app.ingest import connections as sc
from app.ingest import registry


@pytest.fixture
def store(monkeypatch):
    fake = fakeredis.FakeRedis()
    monkeypatch.setattr(sc, "get_valkey", lambda: fake)
    return fake


def named(key):
    return sc.Connection(key, "loki", "Named " + key, {}, {}, {})


def test_a_run_of_every_connection_notes_whether_any_collected(
    contract_db, monkeypatch, store
):
    monkeypatch.setattr(sc.deployment_settings, "loki_enabled", True)
    monkeypatch.setattr(sc, "connections", lambda *a: [named("db:a"), named("db:b")])
    outcomes = iter(
        [
            [{"error": "Upstream refused"}],
            [{"error": "Upstream refused"}],
            [{"created_events": 2}],
            [{"error": "Upstream refused"}],
        ]
    )

    @sc.connection_runs("loki")
    def run(db):
        return next(outcomes)

    assert sc.last_run_failed("loki") is False
    run(contract_db)
    assert sc.last_run_failed("loki") is True
    assert store.ttl("keen:ingest:outcome:loki") == sc.OUTCOME_SECONDS
    run(contract_db)
    assert sc.last_run_failed("loki") is False
    # A run of one connection leaves the source's outcome alone.
    run(contract_db, connection_id="db:a")
    assert sc.last_run_failed("loki") is False


def test_a_run_that_tried_nothing_notes_nothing(store):
    sc.note_outcome("loki", [])
    sc.note_outcome("loki", [{"skipped": True, "reason": "Connection is busy"}])
    assert store.get("keen:ingest:outcome:loki") is None


def test_without_valkey_nothing_is_noted_or_read(monkeypatch):
    def offline():
        raise ConnectionError("no valkey")

    monkeypatch.setattr(sc, "get_valkey", offline)
    sc.note_outcome("loki", [{"error": "Upstream refused"}])
    assert sc.last_run_failed("loki") is False


@pytest.mark.parametrize(
    "schedule,seconds",
    [(None, 0.0), (900.0, 900.0), ("*/30", 1800.0), ("7", 3600.0), ("*/x", 3600.0)],
)
def test_a_schedule_reads_as_an_interval(schedule, seconds):
    source = registry.Source(name="probe", module=__name__, schedule=schedule)
    assert source.interval_seconds == seconds
