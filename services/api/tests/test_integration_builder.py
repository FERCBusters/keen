"""Collector contract, network boundary and durable lifecycle regressions."""

import json
import re
import socket
import uuid
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import app.services.integrations as integrations_operations
import pytest
from app.api.routes import integrations as api
from app.db.models import Event
from app.db.models import IntegrationCollector as Collector
from app.db.models import IntegrationConnection as Connection
from app.db.models import IntegrationRevision as Revision
from app.db.models import IntegrationRun as Run
from app.db.models import IsmsEffectivenessMeasure as Measure
from app.db.models import IsmsEffectivenessMetricEntry as Metric
from app.integrations import runtime, transport
from app.integrations.engine import collect, external_id, normalize, skipped_summary
from app.integrations.errors import IntegrationError
from app.integrations.schema import Definition, pointer
from app.integrations.templates import templates
from cryptography.fernet import Fernet
from fastapi import HTTPException
from mosp.core import task_deadline
from mosp.core.datetime_utils import utc_now_naive
from mosp.services.errors import DomainError
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from tests.task_limits import checked_statements, stops_wherever_the_deadline_falls

NO_SKIPS = skipped_summary({})


def record(n=1):
    return {"id": n, "created_at": "2026-01-01T12:00:00Z", "title": f"Check {n}"}


def test_json_pointer_and_normalization():
    assert pointer({"a/b": {"x~y": [4]}}, "/a~1b/x~0y/0") == 4
    assert pointer({}, "/missing") is None
    d = Definition()
    assert normalize(record(), d)["timestamp"] == "2026-01-01T12:00:00+00:00"
    with pytest.raises(
        ValueError,
        match=r"^Timestamp must include a timezone \(or use Unix seconds\)$",
    ):
        normalize({**record(), "created_at": "2026-01-01"}, d)
    with pytest.raises(
        ValueError, match="^Required field timestamp is missing at /created_at$"
    ):
        normalize({"id": 1}, d)
    assert external_id("a", "1") != external_id("b", "1")


@pytest.mark.parametrize(
    "paging,payloads,expected",
    [
        ({"mode": "page", "size": 1}, [[record(1)], [record(2)], []], [1, 2, 3]),
        (
            {"mode": "offset", "size": 1, "start": 0},
            [[record(1)], [record(2)], []],
            [0, 1, 2],
        ),
        (
            {"mode": "cursor", "next_path": "/next"},
            [{"items": [record(1)], "next": "abc"}, {"items": [record(2)]}],
            [None, "abc"],
        ),
    ],
)
def test_pagination_modes(paging, payloads, expected):
    calls = []

    def fetch(url, **kw):
        calls.append(dict(kw["query"]))
        return payloads[len(calls) - 1], {}

    d = Definition(
        pagination=paging, records_path="/items" if paging["mode"] == "cursor" else ""
    )
    rows, _, _, _ = collect(d, "https://example.org", {}, fetch=fetch)
    assert len(rows) == 2
    assert [x.get("page") for x in calls] == expected


def test_repeated_cursor_and_page_cap_fail_without_cursor():
    d = Definition(records_path="/items", pagination={"mode": "cursor"})
    with pytest.raises(IntegrationError, match="repeated"):
        collect(
            d,
            "https://example.org",
            {},
            fetch=lambda *a, **k: ({"items": [record()], "next": "same"}, {}),
        )
    d = Definition(pagination={"mode": "page", "size": 1}, max_pages=1)
    with pytest.raises(IntegrationError, match="Page limit"):
        collect(d, "https://example.org", {}, fetch=lambda *a, **k: ([record()], {}))


def test_preview_first_page_ten_rows_and_no_pagination():
    fetch = Mock(return_value=([record(x) for x in range(20)], {}))
    rows, _, pages, _ = collect(
        Definition(pagination={"mode": "page"}),
        "https://example.org",
        {},
        preview=True,
        fetch=fetch,
    )
    assert len(rows) == 10 and pages == 1 and fetch.call_count == 1


@pytest.mark.parametrize("mode", ["next_url", "link"])
def test_next_url_cannot_exfiltrate_credentials(mode):
    payload = {"items": [record()], "next": "https://evil.example/steal"}
    d = Definition(records_path="/items", pagination={"mode": mode})
    with pytest.raises(IntegrationError, match="origin"):
        collect(
            d,
            "https://example.org",
            {"secret": "private"},
            fetch=lambda *a, **k: (
                payload,
                {"Link": '<https://evil.example/steal>; rel="next"'},
            ),
        )


def test_related_details_are_encoded_and_mapped():
    calls = []

    def fetch(url, **kw):
        calls.append(url)
        return (
            ([{**record(), "id": "a/b"}], {})
            if len(calls) == 1
            else ({"status": "PASS"}, {})
        )

    d = Definition(enrichments=[{"name": "job", "path": "/jobs/{/id}"}])
    d.fields["outcome"] = integrations_operations.Definition(
        fields={
            **d.model_dump()["fields"],
            "outcome": {"path": "/_related/job/status", "transform": "lower"},
        }
    ).fields["outcome"]
    rows, _, _, _ = collect(d, "https://example.org", {}, fetch=fetch)
    assert calls[-1] == "https://example.org/jobs/a%2Fb"
    assert rows[0]["fields"]["outcome"] == "pass"


@pytest.mark.parametrize(
    "url,address,message",
    [
        (
            "http://example.org",
            "8.8.8.8",
            "Use an HTTPS URL without embedded credentials or fragment",
        ),
        ("https://example.org", "127.0.0.1", "Destination address is prohibited"),
        ("https://example.org", "169.254.169.254", "Destination address is prohibited"),
        (
            "https://example.org",
            "::ffff:127.0.0.1",
            "Destination address is prohibited",
        ),
        (
            "https://example.org",
            "10.0.0.1",
            "Private destination requires an approved CIDR",
        ),
        (
            "https://user:pass@example.org",
            "8.8.8.8",
            "Use an HTTPS URL without embedded credentials or fragment",
        ),
        (
            "https://evil.org",
            "8.8.8.8",
            "Destination host and port are not in KEEN_INTEGRATION_ALLOWED_HOSTS",
        ),
    ],
)
def test_destination_boundary(monkeypatch, url, address, message):
    monkeypatch.setenv("KEEN_INTEGRATION_ALLOWED_HOSTS", "example.org")
    monkeypatch.setattr(
        socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", (address, 443))]
    )
    with pytest.raises(ValueError, match="^" + re.escape(message) + "$"):
        transport.destination(url)


def test_private_approved_and_dns_pinned(monkeypatch):
    monkeypatch.setenv("KEEN_INTEGRATION_ALLOWED_HOSTS", "example.org")
    monkeypatch.setenv("KEEN_INTEGRATION_PRIVATE_CIDRS", "10.2.0.0/16")
    monkeypatch.setattr(
        socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("10.2.3.4", 443))]
    )
    assert transport.destination("https://example.org")[1] == ["10.2.3.4"]
    c = transport.PinnedHTTPS("example.org", 443, "10.2.3.4", 20)
    sock = object()
    connect = Mock(return_value=sock)
    wrap = Mock(return_value="tls")
    monkeypatch.setattr(socket, "create_connection", connect)
    c._context = SimpleNamespace(wrap_socket=wrap)
    c.connect()
    connect.assert_called_once_with(("10.2.3.4", 443), 20)
    wrap.assert_called_once_with(sock, server_hostname="example.org")


def test_oauth_token_not_persisted(monkeypatch):
    monkeypatch.setenv("KEEN_INTEGRATION_SECRET_KEY", Fernet.generate_key().decode())
    c = SimpleNamespace(
        encrypted_secret=transport.encrypt({"secret": "client-secret"}),
        auth_kind="oauth_client_credentials",
        auth_name="",
        username="client",
        base_url="https://example.org",
        auth_options={"token_path": "/token", "scope": "read"},
    )
    fetch = Mock(
        return_value=({"access_token": "short-lived", "token_type": "Bearer"}, {})
    )
    monkeypatch.setattr(transport, "request", fetch)
    auth, credential = transport.connection_auth(c)
    assert (
        auth == {"kind": "bearer", "secret": "short-lived"}
        and credential == "client-secret"
    )
    assert fetch.call_args.kwargs["form"] == {
        "grant_type": "client_credentials",
        "scope": "read",
    }
    assert "short-lived" not in c.encrypted_secret


def test_all_templates_validate_and_jenkins_milliseconds():
    for t in templates():
        Definition.model_validate(t["definition"])
    d = Definition.model_validate(
        next(t["definition"] for t in templates() if t["id"] == "jenkins")
    )
    f = normalize(
        {
            "id": "1",
            "timestamp": 1767268800000,
            "displayName": "Build",
            "result": "SUCCESS",
        },
        d,
    )
    assert f["timestamp"].startswith("2026-01-01") and f["outcome"] == "success"


@pytest.fixture
def database(postgres_engine, monkeypatch):
    factory = sessionmaker(bind=postgres_engine)
    monkeypatch.setattr(runtime, "SessionLocal", factory)
    db = factory()
    c = Connection(
        id="connection", name="Checks", base_url="https://example.org", auth_kind="none"
    )
    collector = Collector(
        id="collector",
        name="Checks",
        connection_id="connection",
        draft=Definition().model_dump(),
    )
    db.add(c)
    db.flush()
    db.add(collector)
    db.commit()
    yield db, factory
    db.close()


def test_draft_publish_rollback_and_conflict(database, monkeypatch):
    db, _ = database
    result = api.action_collector("collector", "publish", api.Action(version=1), db)
    assert result["live_revision"] == 1 and result["enabled"]
    api.save_collector(
        "collector",
        api.CollectorInput(
            name="Changed",
            connection_id="connection",
            definition=Definition(path="/v2"),
            version=1,
        ),
        db,
    )
    assert db.get(Revision, ("collector", 1)).definition["path"] == "/"
    with pytest.raises((HTTPException, DomainError)) as e:
        api.save_collector(
            "collector",
            api.CollectorInput(
                name="Stale",
                connection_id="connection",
                definition=Definition(),
                version=1,
            ),
            db,
        )
    assert e.value.status_code == 409
    db.rollback()
    api.action_collector("collector", "rollback", api.Action(version=2, revision=1), db)
    assert db.get(Collector, "collector").draft["path"] == "/"


def test_a_cursor_reaches_only_the_connection_whose_api_gave_it(database, monkeypatch):
    db, _ = database
    db.add(
        Connection(
            id="other", name="Other", base_url="https://other.example", auth_kind="none"
        )
    )
    db.commit()
    sent = []

    def collect(definition, base_url, auth, cursor, preview):
        sent.append((base_url, cursor))
        return [], "cursor-from-" + base_url, 1, NO_SKIPS

    monkeypatch.setattr(runtime, "collect", collect)

    def run(preview=False):
        r = runtime.queue_run(db, db.get(Collector, "collector"), preview)
        db.commit()
        runtime.run_job(r.id)
        db.expire_all()
        return sent[-1]

    def act(action, **values):
        version = db.get(Collector, "collector").version
        api.action_collector(
            "collector", action, api.Action(version=version, **values), db
        )
        db.expire_all()

    def draft(connection_id):
        c = db.get(Collector, "collector")
        api.save_collector(
            "collector",
            api.CollectorInput(
                name=c.name,
                connection_id=connection_id,
                definition=Definition(),
                version=c.version,
            ),
            db,
        )
        db.expire_all()

    act("publish")
    assert run() == ("https://example.org", None)
    assert run() == ("https://example.org", "cursor-from-https://example.org")
    # A draft naming another connection is previewed from that one's start.
    draft("other")
    assert run(preview=True) == ("https://other.example", None)
    # Publishing it leaves the first connection's place behind.
    act("publish")
    assert db.get(Collector, "collector").cursor is None
    assert run() == ("https://other.example", None)
    assert run() == ("https://other.example", "cursor-from-https://other.example")
    # A preview of a draft on the live connection reads from its place.
    assert run(preview=True)[1] == "cursor-from-https://other.example"
    # Republishing on the same connection keeps it; rolling back to the first
    # connection's revision does not.
    act("publish")
    assert db.get(Collector, "collector").cursor == "cursor-from-https://other.example"
    act("rollback", revision=1)
    assert db.get(Collector, "collector").cursor is None
    assert run() == ("https://example.org", None)
    # Rolling back to a revision on the live connection keeps its place.
    act("rollback", revision=1)
    assert db.get(Collector, "collector").cursor == "cursor-from-https://example.org"


def test_preview_no_evidence_or_cursor_writes(database, monkeypatch):
    db, factory = database
    monkeypatch.setattr(
        runtime,
        "collect",
        lambda *a: (
            [{"fields": normalize(record(), Definition()), "record": record()}],
            "2026-01-01T12:00:00+00:00",
            1,
            NO_SKIPS,
        ),
    )
    monkeypatch.setattr(runtime, "load_rules", lambda *a, **k: [])
    monkeypatch.setattr(
        runtime, "evaluate_by_framework", lambda *a, **k: {"ISO": ["A.1"]}
    )
    r = runtime.queue_run(db, db.get(Collector, "collector"), True)
    db.commit()
    runtime.run_job(r.id)
    db.expire_all()
    assert (
        db.query(Event).count() == 0 and db.get(Collector, "collector").cursor is None
    )
    assert db.get(Run, r.id).status == "succeeded"
    assert db.get(Run, r.id).result["samples"][0]["matches"] == {"ISO": ["A.1"]}


def test_failure_budget_and_exclusive_runs(database, monkeypatch):
    db, _ = database
    api.action_collector("collector", "publish", api.Action(version=1), db)

    def broken(*a):
        raise IntegrationError("HTTP 401: check credentials")

    monkeypatch.setattr(runtime, "collect", broken)
    for n in range(3):
        db.expire_all()
        r = runtime.queue_run(db, db.get(Collector, "collector"))
        db.commit()
        with pytest.raises(ValueError, match="already"):
            runtime.queue_run(db, db.get(Collector, "collector"))
        runtime.run_job(r.id)
    db.expire_all()
    c = db.get(Collector, "collector")
    assert c.failures == 3 and not c.enabled and c.cursor is None
    with pytest.raises((HTTPException, DomainError)) as refused:
        api.action_collector("collector", "run", api.Action(version=1), db)
    assert (refused.value.status_code, refused.value.detail) == (
        409,
        "Review the failure and explicitly resume before collecting again",
    )
    api.action_collector("collector", "resume", api.Action(version=1), db)
    assert c.enabled and c.failures == 0


def test_measurement_source_idempotency(database, monkeypatch):
    db, _ = database
    m = Measure(framework_slug="test", summary="Uptime", target_unit="%")
    db.add(m)
    db.commit()
    d = Definition(
        output="measurement",
        measure_id=str(m.id),
        unit="%",
        fields={
            **Definition().model_dump()["fields"],
            "value": {"value": 99.95, "transform": "number"},
            "period_start": {"value": "2026-01-01"},
            "period_end": {"value": "2026-01-31"},
        },
    )
    c = db.get(Collector, "collector")
    c.draft = d.model_dump()
    db.commit()
    api.action_collector("collector", "publish", api.Action(version=1), db)
    rows = [{"fields": normalize(record(), d), "record": record()}]
    monkeypatch.setattr(
        runtime, "collect", lambda *a: (rows, "2026-01-01T12:00:00+00:00", 1, NO_SKIPS)
    )
    import app.ingest.common as common

    monkeypatch.setattr(
        common,
        "put_bytes",
        lambda **k: SimpleNamespace(
            uri="test://artifact", sha256="0" * 64, size_bytes=50
        ),
    )
    monkeypatch.setattr(common, "apply_rules", lambda *a: 0)
    for _ in range(2):
        db.expire_all()
        r = runtime.queue_run(db, db.get(Collector, "collector"))
        db.commit()
        runtime.run_job(r.id)
    db.expire_all()
    assert db.query(Event).count() == 1 and db.query(Metric).count() == 1
    assert db.query(Metric).one().source_event_id == db.query(Event).one().id
    assert db.query(Metric).one().metric_value == 99.95
    assert db.get(Run, r.id).duplicates == 1 and db.get(Collector, "collector").cursor


def test_connection_secrets_never_returned(database, monkeypatch):
    db, _ = database
    monkeypatch.setenv("KEEN_INTEGRATION_SECRET_KEY", Fernet.generate_key().decode())
    v = api.create_connection(
        api.ConnectionInput(
            name="Secret",
            base_url="https://example.org",
            auth_kind="bearer",
            secret="very-private",
        ),
        db,
    )
    assert v["has_secret"] and "very-private" not in json.dumps(v)
    assert "very-private" not in db.get(Connection, v["id"]).encrypted_secret
    assert transport.decrypt(db.get(Connection, v["id"]).encrypted_secret) == {
        "secret": "very-private"
    }


def test_failure_transition_consumes_budget_once(database):
    db, _ = database
    api.action_collector("collector", "publish", api.Action(version=1), db)
    r = runtime.queue_run(db, db.get(Collector, "collector"))
    db.commit()
    runtime.fail(db, r, "Failure")
    runtime.fail(db, r, "Duplicate failure")
    db.expire_all()
    assert db.get(Collector, "collector").failures == 1


def test_recently_started_job_is_not_stale(database, monkeypatch):
    db, _ = database
    api.action_collector("collector", "publish", api.Action(version=1), db)
    r = runtime.queue_run(db, db.get(Collector, "collector"))
    r.created_at = utc_now_naive() - timedelta(minutes=20)
    r.started_at = utc_now_naive()
    r.status = "running"
    db.commit()
    monkeypatch.setattr(runtime, "dispatch", lambda *a: None)
    runtime.tick()
    db.expire_all()
    assert db.get(Run, r.id).status == "running"
    r.started_at = utc_now_naive() - timedelta(minutes=11)
    db.commit()
    runtime.tick()
    db.expire_all()
    assert (
        db.get(Run, r.id).status == "failed"
        and db.get(Collector, "collector").failures == 1
    )


def test_a_run_that_only_waited_for_the_worker_is_not_a_collector_failure(
    database, monkeypatch
):
    # Custom API runs share one collection worker with the built-in sources.
    # A run whose job was dropped unstarted, as while the worker is stopped,
    # says nothing about the collector: three such runs in a row leave it
    # enabled, with its failure budget untouched.
    db, _ = database
    api.action_collector("collector", "publish", api.Action(version=1), db)
    monkeypatch.setattr(runtime, "dispatch", lambda *a: None)
    collector = db.get(Collector, "collector")
    collector.next_run = utc_now_naive() + timedelta(days=1)
    db.commit()
    waited = []
    for _ in range(3):
        db.expire_all()
        run = runtime.queue_run(db, db.get(Collector, "collector"))
        run.created_at = utc_now_naive() - timedelta(hours=25)
        db.commit()
        runtime.tick()
        waited.append(run.id)
    db.expire_all()
    for run_id in waited:
        run = db.get(Run, run_id)
        assert (run.status, run.message) == ("cancelled", runtime.WAITED_TOO_LONG)
        assert run.finished_at is not None
    collector = db.get(Collector, "collector")
    assert collector.failures == 0 and collector.enabled

    # A run behind a long collection keeps its place, however long it waits
    # short of that.
    recent = runtime.queue_run(db, collector)
    recent.created_at = utc_now_naive() - timedelta(hours=2)
    db.commit()
    runtime.tick()
    db.expire_all()
    assert db.get(Run, recent.id).status == "queued"
    # A late delivery of a run that was ended collects nothing.
    monkeypatch.setattr(runtime, "collect", lambda *a, **k: pytest.fail("collected"))
    runtime.run_job(waited[0])
    db.expire_all()
    assert db.get(Run, waited[0]).status == "cancelled"


def test_scrub_handles_json_escape_characters():
    assert runtime.scrub({"text": "unicode \u2026 abc", "nested": ["u"]}, ["u"]) == {
        "text": "[REDACTED]nicode \u2026 abc",
        "nested": ["[REDACTED]"],
    }


def test_sample_preview_never_calls_network_or_stores(database, monkeypatch):
    db, _ = database
    monkeypatch.setattr(
        transport, "request", lambda *a, **k: pytest.fail("network request")
    )
    result = api.preview_sample(
        api.SampleInput(
            definition=Definition(), response=[record()], collector_id="collector"
        ),
        db,
    )
    assert result["status"] == "succeeded" and len(result["result"]["samples"]) == 1
    assert db.query(Event).count() == 0 and db.query(Run).count() == 0


def test_measurement_validation_rejects_nonfinite_and_reversed_periods():
    fields = {
        **Definition().model_dump()["fields"],
        "value": {"value": "nan"},
        "period_start": {"value": "2026-02-01"},
        "period_end": {"value": "2026-01-01"},
    }
    d = Definition(
        output="measurement", measure_id=str(uuid.uuid4()), unit="%", fields=fields
    )
    with pytest.raises(ValueError, match="^Measurement must be finite$"):
        normalize(record(), d)
    d.fields["value"].value = 1
    with pytest.raises(ValueError, match="period"):
        normalize(record(), d)


def test_http_redirects_are_not_followed(monkeypatch):
    monkeypatch.setattr(
        transport,
        "destination",
        lambda u: (
            __import__("urllib.parse", fromlist=["urlsplit"]).urlsplit(u),
            ["8.8.8.8"],
        ),
    )
    response = SimpleNamespace(status=302, getheader=lambda *a: "identity")
    conn = Mock()
    conn.getresponse.return_value = response
    monkeypatch.setattr(transport, "PinnedHTTPS", lambda *a: conn)
    with pytest.raises(IntegrationError, match="HTTP 302"):
        transport.request(
            "https://example.org", auth={"kind": "bearer", "secret": "sensitive"}
        )
    assert conn.request.call_count == 1 and conn.close.call_count == 1


def test_response_size_limit(monkeypatch):
    monkeypatch.setattr(
        transport,
        "destination",
        lambda u: (
            __import__("urllib.parse", fromlist=["urlsplit"]).urlsplit(u),
            ["8.8.8.8"],
        ),
    )
    response = Mock(status=200)
    response.getheader.return_value = "identity"
    response.read1.side_effect = [b"x" * 65536] * (transport.MAX_BYTES // 65536) + [
        b"x"
    ]
    conn = Mock()
    conn.getresponse.return_value = response
    monkeypatch.setattr(transport, "PinnedHTTPS", lambda *a: conn)
    with pytest.raises(IntegrationError, match="4 MiB"):
        transport.request("https://example.org")
    conn.close.assert_called_once_with()


def test_failed_partial_run_preserves_cursor_and_retry_deduplicates(
    database, monkeypatch
):
    db, _ = database
    api.action_collector("collector", "publish", api.Action(version=1), db)
    d = Definition()
    rows = [{"fields": normalize(record(n), d), "record": record(n)} for n in (1, 2)]
    monkeypatch.setattr(
        runtime, "collect", lambda *a: (rows, "2026-01-01T12:00:00+00:00", 1, NO_SKIPS)
    )
    import app.ingest.common as common

    monkeypatch.setattr(
        common,
        "put_bytes",
        lambda **k: SimpleNamespace(
            uri="test://artifact", sha256="0" * 64, size_bytes=50
        ),
    )
    monkeypatch.setattr(common, "apply_rules", lambda *a: 0)
    original = runtime.store_event_with_artifact
    calls = 0

    def fail_second(*a, **kw):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("interrupted")
        return original(*a, **kw)

    monkeypatch.setattr(runtime, "store_event_with_artifact", fail_second)
    r = runtime.queue_run(db, db.get(Collector, "collector"))
    db.commit()
    runtime.run_job(r.id)
    db.expire_all()
    assert (
        db.query(Event).count() == 1 and db.get(Collector, "collector").cursor is None
    )
    assert db.get(Run, r.id).status == "failed"
    monkeypatch.setattr(runtime, "store_event_with_artifact", original)
    r = runtime.queue_run(db, db.get(Collector, "collector"))
    db.commit()
    runtime.run_job(r.id)
    db.expire_all()
    assert db.query(Event).count() == 2 and db.get(Collector, "collector").cursor
    assert db.get(Run, r.id).duplicates == 1 and db.get(Run, r.id).new_records == 1


def test_the_worker_time_limit_is_no_collector_failure(
    database, postgres_engine, monkeypatch
):
    # The deadline is placed at each statement and request of a custom API run
    # in turn. Wherever it falls the run stops there: it is cancelled, or left
    # queued if it had not started, and the collector keeps its failure budget
    # and its cursor, so the next run collects the same records again.
    db, _ = database
    api.action_collector("collector", "publish", api.Action(version=1), db)
    d = Definition()
    rows = [{"fields": normalize(record(n), d), "record": record(n)} for n in (1, 2)]

    def collect(*a):
        task_deadline.check()  # the request to the API
        return rows, "2026-01-01T12:00:00+00:00", 1, NO_SKIPS

    monkeypatch.setattr(runtime, "collect", collect)
    import app.ingest.common as common

    monkeypatch.setattr(
        common,
        "put_bytes",
        lambda **k: SimpleNamespace(
            uri="test://artifact", sha256="0" * 64, size_bytes=50
        ),
    )
    monkeypatch.setattr(common, "apply_rules", lambda *a: 0)
    queued = []

    def prepare():
        db.rollback()
        db.execute(text("TRUNCATE events CASCADE"))
        db.query(Run).delete()
        c = db.get(Collector, "collector")
        c.failures, c.cursor, c.enabled = 0, None, True
        queued[:] = [runtime.queue_run(db, c).id]
        db.commit()

    def after_limit():
        db.rollback()
        db.expire_all()
        c = db.get(Collector, "collector")
        assert (c.failures, c.enabled, c.cursor) == (0, True, None)
        run = db.get(Run, queued[0])
        assert run.status in ("queued", "cancelled")
        if run.status == "cancelled":
            assert run.message == runtime.STOPPED_AT_TIME_LIMIT

    with checked_statements(postgres_engine):
        checks = stops_wherever_the_deadline_falls(
            lambda: runtime.run_job(queued[0]), prepare, after_limit
        )
    db.expire_all()
    assert db.get(Run, queued[0]).status == "succeeded"
    assert db.query(Event).count() == 2 and checks > 10


def test_an_upstream_error_the_deadline_overtakes_is_still_recorded(
    database, postgres_engine, monkeypatch
):
    # The upstream answers with an error. Wherever the deadline falls, the run
    # is never left "running" for tick's stale sweep to fail with a message
    # that hides that error: before the request it is cancelled; once the
    # request has failed, the failure is recorded even past the deadline.
    db, _ = database
    api.action_collector("collector", "publish", api.Action(version=1), db)

    def collect(*a):
        task_deadline.check()  # the request to the API
        raise IntegrationError("The upstream API answered 503.")

    monkeypatch.setattr(runtime, "collect", collect)
    queued = []

    def prepare():
        db.rollback()
        db.query(Run).delete()
        c = db.get(Collector, "collector")
        c.failures, c.cursor, c.enabled = 0, None, True
        queued[:] = [runtime.queue_run(db, c).id]
        db.commit()

    def after_limit():
        db.rollback()
        db.expire_all()
        assert db.get(Collector, "collector").failures == 0
        run = db.get(Run, queued[0])
        assert run.status in ("queued", "cancelled")
        if run.status == "cancelled":
            assert run.message == runtime.STOPPED_AT_TIME_LIMIT

    with checked_statements(postgres_engine):
        stops_wherever_the_deadline_falls(
            lambda: runtime.run_job(queued[0]), prepare, after_limit
        )
    db.expire_all()
    run = db.get(Run, queued[0])
    assert (run.status, run.message) == ("failed", "The upstream API answered 503.")
    assert db.get(Collector, "collector").failures == 1


def test_pasted_sample_does_not_execute_framework_regex_rules(database, monkeypatch):
    db, _ = database
    import app.mapping.rules as rules

    def forbidden(*a, **k):
        pytest.fail(
            "Synchronous sample preview must not evaluate potentially unbounded regex"
        )

    monkeypatch.setattr(rules, "load_rules", forbidden)
    monkeypatch.setattr(rules, "evaluate_by_framework", forbidden)
    result = api.preview_sample(
        api.SampleInput(definition=Definition(), response=[record()]), db
    )
    assert result["status"] == "succeeded"
    assert result["result"]["samples"][0]["matches"] is None
    assert "background" in result["result"]["samples"][0]["mapping_note"]


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE"])
def test_demo_blocks_integration_mutations(monkeypatch, method):
    monkeypatch.setattr(api.settings, "demo_mode", True)
    with pytest.raises((HTTPException, DomainError)) as exc:
        api.integration_demo_guard(SimpleNamespace(method=method))
    assert exc.value.status_code == 403


def test_demo_allows_integration_inspection(monkeypatch):
    monkeypatch.setattr(api.settings, "demo_mode", True)
    api.integration_demo_guard(SimpleNamespace(method="GET"))


# Definition validation: every rejected shape names the rule it breaks, so a
# collector that could escape the connection or mis-map evidence never saves.


@pytest.mark.parametrize(
    "path",
    ["/detail/1?x=1", "/detail/1#frag", "detail/1", "//other.example/detail"],
)
def test_enrichment_paths_stay_relative_without_query_or_fragment(path):
    with pytest.raises(ValueError, match="relative path without query or fragment"):
        Definition(enrichments=[{"name": "detail", "path": path}])
    assert Definition(enrichments=[{"name": "detail", "path": "/detail/1"}])


@pytest.mark.parametrize(
    "path", ["issues", "//attacker.example/issues", "https://attacker.example/"]
)
def test_request_paths_stay_relative_to_the_connection(path):
    with pytest.raises(ValueError, match="relative to the connection"):
        Definition(path=path)


DOT_SEGMENT_PATHS = [
    "/../tenant-b/collect",
    "/tenant-a/./collect",
    "/tenant-a/..",
    "/%2e%2e/tenant-b",
    "/%2E%2E/tenant-b",
    "/.%2e/tenant-b",
    "/%2e/collect",
    "/tenant-a%2f..%2ftenant-b",
    "/tenant-a%2F..%2Ftenant-b",
    "/tenant-a%5c..%5ctenant-b",
    "/tenant-a\\..\\tenant-b",
    "/..;/tenant-b",
    "/%252e%252e/tenant-b",
]


@pytest.mark.parametrize("path", DOT_SEGMENT_PATHS)
def test_request_and_detail_paths_cannot_climb_out_of_the_base_path(path):
    with pytest.raises(ValueError, match=r"cannot contain \. or \.\. segments"):
        Definition(path=path)
    with pytest.raises(ValueError, match=r"cannot contain \. or \.\. segments"):
        Definition(enrichments=[{"name": "detail", "path": path}])


@pytest.mark.parametrize(
    "path", ["/v1.2/items", "/a..b/c", "/.well-known/x", "/repos/group%2Fproject"]
)
def test_dots_and_encoded_slashes_within_a_name_are_ordinary_paths(path):
    assert Definition(path=path, enrichments=[{"name": "detail", "path": path}])


@pytest.mark.parametrize("path", ["/issues?state=open", "/issues#open"])
def test_query_and_fragment_belong_in_the_query_mapping(path):
    with pytest.raises(ValueError, match="Move query parameters to Query"):
        Definition(path=path)


@pytest.mark.parametrize(
    "header",
    ["Authorization", "cookie", "HOST", "Proxy-Authorization", "Content-Length"],
)
def test_reserved_headers_cannot_be_set_by_a_definition(header):
    with pytest.raises(ValueError, match="reserved headers are not editable"):
        Definition(headers={header: "value"})
    assert Definition(headers={"Accept": "application/json"}).headers


def test_evidence_mappings_need_the_core_fields_and_only_known_ones():
    with pytest.raises(ValueError, match="id, timestamp and summary mappings"):
        Definition(fields={"id": {"path": "/id"}, "summary": {"path": "/t"}})
    with pytest.raises(ValueError, match="Unknown evidence field"):
        Definition(
            fields={
                "id": {"path": "/id"},
                "timestamp": {"path": "/t"},
                "summary": {"path": "/s"},
                "secret": {"path": "/token"},
            }
        )


def test_measurements_need_a_measure_and_value_period_mappings():
    core = {
        "id": {"path": "/id"},
        "timestamp": {"path": "/t"},
        "summary": {"path": "/s"},
    }
    with pytest.raises(ValueError, match="Measurements require a measure"):
        Definition(output="measurement", fields=core)
    with pytest.raises(ValueError, match="Measurements require a measure"):
        Definition(output="measurement", measure_id="m-1", fields=core)
    complete = Definition(
        output="measurement",
        measure_id="m-1",
        fields={
            **core,
            "value": {"path": "/v"},
            "period_start": {"path": "/from"},
            "period_end": {"path": "/to"},
        },
    )
    assert complete.output == "measurement"


@pytest.mark.parametrize(
    "change",
    [
        {"records_path": "results"},
        {"pagination": {"mode": "cursor", "next_path": "next"}},
        {
            "fields": {
                "id": {"path": "id"},
                "timestamp": {"path": "/t"},
                "summary": {"path": "/s"},
            }
        },
    ],
)
def test_field_paths_are_json_pointers(change):
    with pytest.raises(ValueError, match="JSON pointers"):
        Definition(**change)
