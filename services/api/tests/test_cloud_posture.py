"""Cloud posture runs, the Vendor page and recorded risks, through the
assembled application against PostgreSQL."""

from __future__ import annotations

import contextlib
import dataclasses
import logging
import uuid
from datetime import datetime, timedelta

import pytest
from app.core.config import settings
from app.db.models import (
    CloudPostureScope,
    CloudProvider,
    Event,
    IngestionCursor,
    IsmsPerson,
    IsmsVendor,
    PostureRiskLink,
    Risk,
    RiskAsset,
    SourceIngestionState,
)
from app.ingest.cloud import KEYS, aws, providers, runner
from app.ingest.cloud.base import Activity, Check, Identity, ScopeResult, Unavailable
from mosp.core.datetime_utils import utc_now_naive
from mosp.services.errors import DomainError
from sqlalchemy.exc import IntegrityError

from tests.test_assembled_authority_regressions import keen as keen
from tests.test_assembled_authority_regressions import unsafe

ACCOUNT = "111122223333"
READER = ("isms.read", "events.read")


def scope(mfa="attention", detail="MFA off for 1 of 2 console users", key=ACCOUNT):
    return ScopeResult(
        key,
        "Production",
        [
            Check("identity.mfa", "MFA for console users", mfa, detail, ["bob"]),
            Check(
                "aws.root", "Root user", "met", "Root user has MFA and no access keys"
            ),
            Check(
                "findings",
                "Security Hub findings",
                "unknown",
                "",
                reason="not_configured",
            ),
            Check("made.up", "Not a check of this provider", "met", "ignored"),
        ],
        [
            Identity(
                "bob", "Bob@Example.org", mfa=False, last_used=datetime(2026, 9, 1)
            ),
            Identity("root", kind="root", admin=True, mfa=True),
        ],
    )


@pytest.fixture
def cloud(keen, monkeypatch):
    """AWS turned on with a provider that answers from ``state``."""
    state = {"results": [scope()], "activity": ([], True), "calls": 0}

    def collect():
        state["calls"] += 1
        if isinstance(state["results"], Exception):
            raise state["results"]
        return state["results"]

    def activity(since, until):
        state.setdefault("windows", []).append((since, until))
        if isinstance(state["activity"], Exception):
            raise state["activity"]
        if callable(state["activity"]):
            return state["activity"](since, until)
        entries, complete = state["activity"]
        # A provider answers for the window it is asked about.
        return [e for e in entries if since <= e.at < until], complete

    monkeypatch.setattr(
        aws,
        "PROVIDER",
        dataclasses.replace(aws.PROVIDER, collect=collect, activity=activity),
    )
    monkeypatch.setattr(settings, "aws_enabled", True)
    monkeypatch.setattr(settings, "demo_mode", False)
    return state


def posture_events(db):
    return (
        db.query(Event)
        .filter(Event.source == "aws", Event.action.like("posture.%"))
        .order_by(Event.timestamp, Event.action)
        .all()
    )


# --- refresh ----------------------------------------------------------------


def test_refresh_keeps_the_latest_result_and_records_changes(keen, cloud, monkeypatch):
    db = keen.db
    assert runner.refresh(db, "aws") == {
        "provider": "aws",
        "scopes": 1,
        "invalid_records": 0,
    }
    row = db.get(CloudProvider, "aws")
    vendor = db.get(IsmsVendor, row.vendor_id)
    assert vendor.name == "Amazon Web Services"
    assert vendor.website == "https://aws.amazon.com"
    assert row.vendor_id == runner.vendor_id_for(aws.PROVIDER)
    stored = db.query(CloudPostureScope).one()
    assert stored.label == "Production"
    checks = {c["key"]: c for c in stored.checks}
    # Checks the provider does not define are dropped.
    assert set(checks) == {"identity.mfa", "aws.root", "findings"}
    assert checks["findings"]["event_id"] is None
    assert checks["identity.mfa"]["subjects"] == ["bob"]
    assert stored.identities[0]["email"] == "Bob@Example.org"
    events = posture_events(db)
    assert [e.action for e in events] == ["posture.aws.root", "posture.identity.mfa"]
    mfa = events[1]
    assert (mfa.outcome, mfa.system, mfa.connection_id) == (
        "attention",
        f"aws:{ACCOUNT}",
        "env:aws",
    )
    assert mfa.summary == (
        "MFA for console users · Production: MFA off for 1 of 2 console users"
    )
    assert mfa.normalized_payload["subjects"] == ["bob"]
    assert str(mfa.id) == checks["identity.mfa"]["event_id"]

    # The same result on the same day is not recorded again.
    runner.refresh(db, "aws")
    assert len(posture_events(db)) == 2
    # A changed detail is.
    cloud["results"] = [scope(detail="MFA off for 2 of 2 console users")]
    runner.refresh(db, "aws")
    assert len(posture_events(db)) == 3
    # Each judged result is restated once a day.
    tomorrow = utc_now_naive() + timedelta(days=1)
    monkeypatch.setattr(runner, "utc_now_naive", lambda: tomorrow)
    runner.refresh(db, "aws")
    assert len(posture_events(db)) == 5


def test_each_scope_is_a_cloud_services_asset_of_the_providers_vendor(keen, cloud):
    db = keen.db
    owners = Check("identity.admins", "Owners", "info", "2 principals", ["a", "b"])
    cloud["results"] = [
        scope(),
        ScopeResult("444455556666", "444455556666", [owners], kind="organisation"),
    ]
    runner.refresh(db, "aws")
    vendor_id = vendor_of(keen)
    production = db.get(RiskAsset, runner.scope_asset_id("aws", ACCOUNT))
    shared = db.get(RiskAsset, runner.scope_asset_id("aws", "444455556666"))
    assert (production.name, shared.name) == (
        f"AWS account · Production ({ACCOUNT})",
        "AWS organisation · 444455556666",
    )
    assert {production.category.name, shared.category.name} == {"Cloud services"}
    assert (production.subcategory.name, shared.subcategory.name) == (
        "AWS accounts",
        "AWS organisations",
    )
    assert production.vendor_id == shared.vendor_id == vendor_id
    # The access control matrix offers them as services.
    reader = keen.client(keen.user("isms.read"))
    meta = reader.get("/v1/isms/meta", params={"section": "access-control"}).json()
    assert {a["name"] for a in meta["assets"]} >= {production.name, shared.name}

    # An administrator's changes are kept, and a scope that goes keeps its asset.
    production.name = "Production AWS"
    db.commit()
    cloud["results"] = [scope()]
    runner.refresh(db, "aws")
    assert db.get(RiskAsset, production.id).name == "Production AWS"
    assert db.get(RiskAsset, shared.id) is not None
    assert db.query(RiskAsset).count() == 2


def test_a_scope_asset_added_meanwhile_leaves_the_run_whole(keen, cloud, monkeypatch):
    db = keen.db
    runner.refresh(db, "aws")
    real = db.get
    # The run misses the asset a risk recorded meanwhile has just added.
    monkeypatch.setattr(
        db,
        "get",
        lambda model, key, **kw: None if model is RiskAsset else real(model, key, **kw),
    )
    cloud["results"] = [scope(detail="MFA off for 2 of 2 console users")]
    assert runner.refresh(db, "aws") == {
        "provider": "aws",
        "scopes": 1,
        "invalid_records": 0,
    }
    stored = db.query(CloudPostureScope).one()
    mfa = next(c for c in stored.checks if c["key"] == "identity.mfa")
    assert mfa["detail"] == "MFA off for 2 of 2 console users"
    assert db.query(RiskAsset).count() == 1


def test_scopes_no_longer_returned_are_removed_and_old_ones_expire(keen, cloud):
    db = keen.db
    cloud["results"] = [scope(), scope(key="444455556666")]
    runner.refresh(db, "aws")
    assert db.query(CloudPostureScope).count() == 2
    cloud["results"] = [scope()]
    runner.refresh(db, "aws")
    assert [s.scope_key for s in db.query(CloudPostureScope).all()] == [ACCOUNT]
    assert runner.purge_stale(db, utc_now_naive() + timedelta(days=29)) == 0
    assert runner.purge_stale(db, utc_now_naive() + timedelta(days=31)) == 1
    assert db.query(CloudPostureScope).count() == 0


def test_vendors_are_matched_by_name_and_kept_when_renamed(keen, cloud):
    db = keen.db
    existing = IsmsVendor(name="aws")
    db.add(existing)
    db.commit()
    runner.refresh(db, "aws")
    assert db.get(CloudProvider, "aws").vendor_id == existing.id
    existing.name = "Our cloud supplier"
    db.commit()
    runner.refresh(db, "aws")
    assert db.get(CloudProvider, "aws").vendor_id == existing.id
    # A deleted Vendor is replaced by one with the vendor's own name.
    db.delete(existing)
    db.commit()
    db.expire_all()
    assert db.get(CloudProvider, "aws").vendor_id is None
    runner.refresh(db, "aws")
    replacement = db.get(IsmsVendor, db.get(CloudProvider, "aws").vendor_id)
    assert replacement.name == "Amazon Web Services"


def test_refresh_skips_disabled_and_paused_providers(keen, cloud, monkeypatch):
    db = keen.db
    monkeypatch.setattr(settings, "aws_enabled", False)
    assert runner.refresh(db, "aws")["reason"] == "disabled"
    monkeypatch.setattr(settings, "aws_enabled", True)
    db.add(SourceIngestionState(source="aws", paused=True))
    db.commit()
    assert runner.refresh(db, "aws")["reason"] == "paused"
    assert runner.collect_activity(db, "aws")["reason"] == "paused"
    assert cloud["calls"] == 0


def test_failed_reads_record_a_reason_and_keep_the_last_result(keen, cloud, caplog):
    db = keen.db
    runner.refresh(db, "aws")
    cloud["results"] = Unavailable("permission_denied")
    assert runner.refresh(db, "aws") == {
        "provider": "aws",
        "error": "permission_denied",
    }
    row = db.get(CloudProvider, "aws")
    assert row.error == "permission_denied"
    assert db.query(CloudPostureScope).count() == 1
    cloud["results"] = RuntimeError("token=AKIASECRET response body")
    with caplog.at_level(logging.WARNING):
        assert runner.refresh(db, "aws")["error"] == "unavailable"
    assert "AKIASECRET" not in caplog.text and "RuntimeError" in caplog.text
    cloud["results"] = [scope()]
    runner.refresh(db, "aws")
    db.expire_all()
    assert db.get(CloudProvider, "aws").error == ""


def test_due_refreshes_follow_the_interval(keen, cloud):
    db = keen.db
    now = utc_now_naive()
    assert runner.due(db, "aws", now)
    runner.refresh_all(db)
    assert cloud["calls"] == 1
    assert not runner.due(db, "aws", now + timedelta(hours=1))
    runner.refresh_all(db)
    assert cloud["calls"] == 1
    assert runner.due(
        db, "aws", now + timedelta(seconds=settings.cloud_posture_poll_seconds + 5)
    )


def test_a_read_that_ends_the_run_waits_its_interval(keen, cloud, monkeypatch):
    # A worker stopped while reading a provider, at its memory or time limit,
    # leaves the attempt recorded, so the next run starts with the providers
    # after it rather than reading it first again.
    class Stopped(BaseException):
        pass

    def stopped(provider):
        raise Stopped

    db = keen.db
    monkeypatch.setattr(runner, "_results", stopped)
    with pytest.raises(Stopped):
        runner.refresh_all(db)
    db.rollback()
    assert not runner.due(db, "aws", utc_now_naive())
    assert db.get(CloudProvider, "aws").checked_at is None


def test_demo_mode_answers_with_fictional_data(keen, cloud, monkeypatch):
    monkeypatch.setattr(settings, "demo_mode", True)
    assert runner.refresh(keen.db, "aws")["scopes"] == 2
    assert cloud["calls"] == 0
    labels = sorted(s.label for s in keen.db.query(CloudPostureScope).all())
    assert labels == ["Production", "Staging"]
    since = datetime(2026, 10, 1)
    entries, complete = runner._activity(
        aws.PROVIDER, since, since + timedelta(hours=3)
    )
    assert complete and len(entries) == 3
    assert (
        entries == runner._activity(aws.PROVIDER, since, since + timedelta(hours=3))[0]
    )


# --- activity -------------------------------------------------------------------


def entry(ident, at, outcome="success"):
    return Activity(
        id=ident,
        at=at,
        scope=ACCOUNT,
        action="ConsoleLogin",
        actor=f"arn:aws:iam::{ACCOUNT}:user/alice",
        outcome=outcome,
        summary="ConsoleLogin by alice (success)",
        detail={"mfa_used": True, "source_ip": "192.0.2.10"},
        raw={"eventName": "ConsoleLogin"},
    )


def _activity_cursor(db):
    return (
        db.query(IngestionCursor).filter(IngestionCursor.name.like("env:aws:%")).one()
    )


def test_activity_is_read_from_the_cursor_and_recorded_once(keen, cloud, monkeypatch):
    db = keen.db
    now = utc_now_naive()
    cloud["activity"] = ([entry("a", now - timedelta(hours=2))], True)
    assert runner.collect_activity(db, "aws") == {
        "provider": "aws",
        "records": 1,
        "invalid_records": 0,
        "complete": True,
    }
    # A first read looks back a day, in windows of at most MAX_WINDOW.
    windows = cloud["windows"]
    assert all(until - since <= runner.MAX_WINDOW for since, until in windows)
    assert all(a[1] == b[0] for a, b in zip(windows, windows[1:]))
    stored = db.query(Event).filter_by(source="aws", action="ConsoleLogin").one()
    assert stored.actor.endswith("user/alice") and stored.connection_id == "env:aws"
    assert stored.normalized_payload["mfa_used"] is True
    until = windows[-1][1]
    assert _activity_cursor(db).last_ts == until
    row = db.get(CloudProvider, "aws")
    assert row.vendor_id is not None and row.activity_truncated is False

    # The next read starts where the last ended; repeated entries are deduped.
    later = now + timedelta(minutes=5)
    monkeypatch.setattr(runner, "utc_now_naive", lambda: later)
    cloud["windows"].clear()
    cloud["activity"] = ([entry("a", until - timedelta(seconds=1))], True)
    runner.collect_activity(db, "aws")
    assert cloud["windows"][0][0] == until
    assert db.query(Event).filter_by(source="aws", action="ConsoleLogin").count() == 1

    cloud["activity"] = Unavailable("permission_denied")
    monkeypatch.setattr(runner, "utc_now_naive", lambda: later + timedelta(minutes=5))
    assert runner.collect_activity(db, "aws")["error"] == "permission_denied"
    db.expire_all()
    assert db.get(CloudProvider, "aws").activity_error == "permission_denied"


def test_an_incomplete_window_is_read_again_narrower_not_passed(keen, cloud):
    db = keen.db
    now = utc_now_naive()
    written = entry("iam-write", now - timedelta(hours=23, minutes=30))
    # Read-only noise fills any window wider than ten minutes, so a provider
    # cannot read such a window in full.
    cloud["activity"] = lambda since, until: (
        [written] if since <= written.at < until else [],
        until - since <= timedelta(minutes=10),
    )
    result = runner.collect_activity(db, "aws")
    windows = cloud["windows"]
    assert result["complete"] is True
    assert min(u - s for s, u in windows) < timedelta(minutes=10)
    # The cursor moved only past windows read in full, and never past the
    # write while it was unread.
    cursor = _activity_cursor(db)
    stored = db.query(Event).filter_by(source="aws", action="ConsoleLogin").all()
    if cursor.last_ts > written.at:
        assert [e.timestamp for e in stored] == [written.at]
    assert db.query(Event).filter_by(action="activity_gap").count() == 0
    for _ in range(10):
        if cursor.last_ts > written.at:
            break
        runner.collect_activity(db, "aws", force=True)
        db.expire_all()
        cursor = _activity_cursor(db)
    (stored,) = db.query(Event).filter_by(source="aws", action="ConsoleLogin").all()
    assert stored.timestamp == written.at


def test_a_minute_that_cannot_be_read_in_full_is_recorded_as_a_gap(keen, cloud):
    db = keen.db
    cloud["activity"] = ([], False)
    runner.collect_activity(db, "aws")
    gaps = db.query(Event).filter_by(source="aws", action="activity_gap").all()
    assert gaps and all("more entries than one read holds" in g.summary for g in gaps)
    # Only minutes are recorded as gaps; wider windows were read again.
    gap_starts = {g.timestamp for g in gaps}
    assert all(
        until - since == runner.MIN_WINDOW
        for since, until in cloud["windows"]
        if since in gap_starts and until - since <= runner.MIN_WINDOW
    )
    assert len(gaps) == sum(
        1 for since, until in cloud["windows"] if until - since == runner.MIN_WINDOW
    )
    db.expire_all()
    row = db.get(CloudProvider, "aws")
    assert row.activity_truncated is True
    # The cursor moves past the gap, so a busy provider does not stall.
    assert _activity_cursor(db).last_ts == max(g.timestamp for g in gaps) + (
        runner.MIN_WINDOW
    )
    assert len(cloud["windows"]) == runner.MAX_READS


def test_a_long_gap_reads_at_most_a_day_back_and_records_what_it_skips(keen, cloud):
    db = keen.db
    with runner.connection_scope(runner.connection(aws.PROVIDER)):
        name = runner.namespace("cloud-activity:aws")
    db.add(IngestionCursor(name=name, last_ts=datetime(2020, 1, 1), meta={}))
    db.commit()
    runner.collect_activity(db, "aws")
    since, until = cloud["windows"][0]
    assert since >= utc_now_naive() - timedelta(days=1, minutes=30)
    assert until - since <= runner.MAX_WINDOW
    (gap,) = db.query(Event).filter_by(source="aws", action="activity_gap").all()
    assert gap.timestamp == datetime(2020, 1, 1)
    assert "no read ran for over a day, so it was not read" in gap.summary


def test_a_narrowed_window_is_kept_for_the_next_run(keen, cloud):
    db = keen.db
    cloud["activity"] = lambda since, until: (
        [],
        until - since <= timedelta(minutes=10),
    )
    runner.collect_activity(db, "aws")
    kept = _activity_cursor(db).meta["window_seconds"]
    assert 60 <= kept < runner.MAX_WINDOW.total_seconds()
    # The next run starts at the kept width, not at MAX_WINDOW, and grows it
    # only after a read of that width in full.
    cloud["windows"].clear()
    runner.collect_activity(db, "aws", force=True)
    first = cloud["windows"][0]
    assert first[1] - first[0] <= timedelta(seconds=kept)


def test_a_read_narrowing_cannot_help_records_the_window_whole(keen, cloud):
    db = keen.db
    cloud["activity"] = ([], "subscriptions not read: x (permission_denied)")
    result = runner.collect_activity(db, "aws")
    assert result["complete"] is False
    windows = cloud["windows"]
    gaps = db.query(Event).filter_by(source="aws", action="activity_gap").all()
    # Each window was read once, at full width, and recorded as a gap.
    assert len(gaps) == len(windows)
    assert all(u - s == runner.MAX_WINDOW for s, u in windows[:-1])
    assert all("subscriptions not read: x" in g.summary for g in gaps)
    assert _activity_cursor(db).meta["window_seconds"] == (
        runner.MAX_WINDOW.total_seconds()
    )


def test_a_run_that_stops_while_narrowing_keeps_the_width(keen, cloud, monkeypatch):
    monkeypatch.setattr(runner, "MAX_READS", 2)
    cloud["activity"] = lambda since, until: (
        [],
        until - since <= timedelta(minutes=10),
    )
    runner.collect_activity(keen.db, "aws")
    # Nothing was read in full, and the next run starts at the width reached.
    cursor = _activity_cursor(keen.db)
    assert cursor.last_ts is None
    assert cursor.meta["window_seconds"] == runner.MAX_WINDOW.total_seconds() / 4


def test_a_window_grows_back_after_a_reason_narrowing_cannot_help(keen, cloud):
    def read(since, until):
        if until - since > timedelta(minutes=30):
            return [], False
        return [], "subscriptions not read: x (permission_denied)"

    cloud["activity"] = read
    runner.collect_activity(keen.db, "aws")
    widths = [u - s for s, u in cloud["windows"]]
    narrowest = min(widths)
    assert narrowest <= timedelta(minutes=30)
    # Once narrow enough, a reason says nothing of volume, so the width grows
    # back instead of staying at the narrowest.
    after = widths[widths.index(narrowest) + 1 :]
    assert after and max(after) > narrowest


def test_a_slow_provider_leaves_time_for_the_others(keen, cloud, monkeypatch):
    clock = iter([0.0, 0.0, runner.READ_SECONDS + 1.0])
    monkeypatch.setattr(runner.time, "monotonic", lambda: next(clock))
    runner.collect_activity(keen.db, "aws")
    # One read, then no other once the provider's time has passed.
    assert len(cloud["windows"]) == 1
    assert _activity_cursor(keen.db).last_ts == cloud["windows"][0][1]


def test_a_failed_read_keeps_the_windows_already_read(keen, cloud):
    db = keen.db
    reads = []

    def flaky(since, until):
        reads.append(until)
        if len(reads) == 2:
            raise RuntimeError("upstream reset")
        return [], True

    cloud["activity"] = flaky
    result = runner.collect_activity(db, "aws")
    assert result == {"provider": "aws", "error": "unavailable", "records": 0}
    assert _activity_cursor(db).last_ts == reads[0]


# --- the Vendor page --------------------------------------------------------------


def vendor_of(keen):
    return keen.db.get(CloudProvider, "aws").vendor_id


def test_vendor_page_shows_posture_to_evidence_readers_only(keen, cloud):
    runner.refresh(keen.db, "aws")
    now = utc_now_naive()
    cloud["activity"] = ([entry("a", now - timedelta(hours=1), "failure")], True)
    runner.collect_activity(keen.db, "aws")
    person = IsmsPerson(name="Bob Example", email="bob@example.org")
    keen.db.add(person)
    keen.db.commit()
    vendor_id = vendor_of(keen)
    path = f"/v1/isms/vendors/{vendor_id}/cloud-posture"

    for codes in ((), ("isms.read",), ("events.read",)):
        client = keen.client(keen.user(*codes))
        assert client.get(path).status_code == 403, codes
    client = keen.client(keen.user(*READER))
    response = client.get(path)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["can_refresh"] is False and data["can_create_risk"] is False
    (provider,) = data["providers"]
    assert (provider["provider"], provider["label"], provider["enabled"]) == (
        "aws",
        "AWS",
        True,
    )
    (found,) = provider["scopes"]
    assert (found["met"], found["judged"]) == (1, 2)
    checks = {c["key"]: c for c in found["checks"]}
    assert checks["identity.mfa"]["subjects"] == [
        {"name": "bob", "risks": [], "treated": False}
    ]
    assert checks["findings"]["status"] == "unknown"
    assert "not set up" in checks["findings"]["reason"]
    bob = next(i for i in found["identities"] if i["name"] == "bob")
    assert bob["person"] == {"id": str(person.id), "name": "Bob Example"}
    assert [a["action"] for a in provider["activity"]] == ["ConsoleLogin"]
    assert provider["activity"][0]["outcome"] == "failure"

    detail = client.get(f"/v1/isms/vendors/{vendor_id}")
    assert detail.status_code == 200 and detail.json()["has_cloud_posture"] is True
    other = IsmsVendor(name="Unrelated supplier")
    keen.db.add(other)
    keen.db.commit()
    assert (
        client.get(f"/v1/isms/vendors/{other.id}").json()["has_cloud_posture"] is False
    )
    assert (
        client.get(f"/v1/isms/vendors/{other.id}/cloud-posture").json()["providers"]
        == []
    )
    assert (
        client.get(f"/v1/isms/vendors/{uuid.uuid4()}/cloud-posture").status_code == 404
    )


def capture_tasks(monkeypatch) -> list:
    """Queued cloud tasks, as (task, keyword arguments)."""
    from app.worker import tasks

    queued = []
    for name in ("cloud_posture_refresh_task", "cloud_activity_task"):
        monkeypatch.setattr(
            getattr(tasks, name),
            "apply_async",
            lambda name=name, **kwargs: queued.append((name, kwargs)),
        )
    return queued


def test_refresh_requests_are_for_administrators_and_spaced(keen, cloud, monkeypatch):
    queued = capture_tasks(monkeypatch)
    runner.refresh(keen.db, "aws")
    path = f"/v1/isms/vendors/{vendor_of(keen)}/cloud-posture/refresh"
    reader = keen.client(keen.user(*READER))
    assert reader.post(path, headers=unsafe(reader)).status_code == 403
    admin = keen.client(keen.user(role="admin"))
    assert admin.post(path).status_code == 403  # CSRF and Origin are required.
    response = admin.post(path, headers=unsafe(admin))
    assert response.status_code == 202, response.text
    assert response.json() == {"queued": ["aws"]}
    assert queued == [
        ("cloud_posture_refresh_task", {"args": ["aws"], "expires": 300}),
        ("cloud_activity_task", {"args": ["aws"], "expires": 300}),
    ]
    again = admin.post(path, headers=unsafe(admin))
    assert again.status_code == 409
    monkeypatch.setattr(settings, "aws_enabled", False)
    keen.db.get(CloudProvider, "aws").refresh_requested_at = None
    keen.db.commit()
    assert admin.post(path, headers=unsafe(admin)).status_code == 409
    assert len(queued) == 2
    data = admin.get(f"/v1/isms/vendors/{vendor_of(keen)}/cloud-posture").json()
    assert data["can_refresh"] is True and data["providers"][0]["enabled"] is False


def test_admin_runners_queue_a_provider_before_any_vendor_shows_it(
    keen, cloud, monkeypatch
):
    queued = capture_tasks(monkeypatch)
    path = "/v1/admin/ingest/cloud/aws/run"
    reader = keen.client(keen.user(*READER, "risk.manage"))
    assert reader.post(path, headers=unsafe(reader)).status_code == 403
    admin = keen.client(keen.user(role="admin"))
    assert admin.post(path).status_code == 403  # CSRF and Origin are required.
    for bad, status, detail in (
        ("telepathy", 404, "Cloud provider not found"),
        ("AWS", 404, "Cloud provider not found"),
        # An encoded slash is refused as a request target before routing.
        ("aws%2Frun", 400, "Invalid request target"),
        (
            "x" * 40,
            422,
            [
                {
                    "type": "string_too_long",
                    "loc": ["path", "provider"],
                    "msg": "String should have at most 32 characters",
                }
            ],
        ),
    ):
        response = admin.post(
            f"/v1/admin/ingest/cloud/{bad}/run", headers=unsafe(admin)
        )
        assert (response.status_code, response.json()) == (status, {"detail": detail})
    monkeypatch.setattr(settings, "linode_enabled", False)
    response = admin.post("/v1/admin/ingest/cloud/linode/run", headers=unsafe(admin))
    assert response.status_code == 409
    assert keen.db.get(CloudProvider, "linode") is None
    # Requests share the test's connection; end this read before they write.
    keen.db.rollback()
    assert queued == []

    response = admin.post(path, headers=unsafe(admin))
    assert response.status_code == 202, response.text
    assert response.json()["providers"] == ["aws"]
    assert "AWS" in response.json()["note"]
    assert [name for name, _ in queued] == [
        "cloud_posture_refresh_task",
        "cloud_activity_task",
    ]
    # One request window per provider, shared with the Vendor page.
    assert admin.post(path, headers=unsafe(admin)).status_code == 409
    runner.refresh(keen.db, "aws")
    refresh = f"/v1/isms/vendors/{vendor_of(keen)}/cloud-posture/refresh"
    assert admin.post(refresh, headers=unsafe(admin)).status_code == 409
    keen.db.get(CloudProvider, "aws").refresh_requested_at = None
    keen.db.add(SourceIngestionState(source="aws", paused=True))
    keen.db.commit()
    assert admin.post(path, headers=unsafe(admin)).status_code == 409
    assert len(queued) == 2

    status = admin.get("/v1/admin/ingest/status").json()
    assert status["cloud"]["aws"] is True and status["cloud"]["linode"] is False
    assert set(status["cloud"]) == set(KEYS)


def test_a_failed_first_read_still_shows_its_reason_on_a_vendor(keen, cloud):
    cloud["results"] = Unavailable("not_configured")
    cloud["activity"] = Unavailable("permission_denied")
    assert runner.refresh(keen.db, "aws")["error"] == "not_configured"
    assert runner.collect_activity(keen.db, "aws")["error"] == "permission_denied"
    client = keen.client(keen.user(*READER))
    data = client.get(f"/v1/isms/vendors/{vendor_of(keen)}/cloud-posture").json()
    (provider,) = data["providers"]
    assert provider["scopes"] == []
    assert "credentials were not accepted" in provider["error"]
    assert "not allowed" in provider["activity_error"]


def test_risks_are_recorded_against_checks_and_subjects(keen, cloud):
    runner.refresh(keen.db, "aws")
    vendor_id = vendor_of(keen)
    path = f"/v1/isms/vendors/{vendor_id}/cloud-posture/risks"
    body = {
        "provider": "aws",
        "scope_key": ACCOUNT,
        "check": "identity.mfa",
        "title": "Console users without MFA",
        "framework": "A",
    }
    reader = keen.client(keen.user(*READER))
    assert reader.post(path, json=body, headers=unsafe(reader)).status_code == 403
    owner = keen.user(*READER, "risk.manage")
    client = keen.client(owner)
    for bad, status in (
        ({**body, "check": "telepathy"}, 400),
        ({**body, "scope_key": "999999999999"}, 404),
        ({**body, "subject_key": "mallory"}, 404),
        ({**body, "provider": "linode"}, 404),
        ({**body, "unexpected": 1}, 422),
    ):
        response = client.post(path, json=bad, headers=unsafe(client))
        assert response.status_code == status, (bad, response.text)
    other = IsmsVendor(name="Somebody else")
    keen.db.add(other)
    keen.db.commit()
    elsewhere = f"/v1/isms/vendors/{other.id}/cloud-posture/risks"
    assert client.post(elsewhere, json=body, headers=unsafe(client)).status_code == 404
    assert keen.db.query(Risk).count() == 0

    today = utc_now_naive().date()
    accept = {
        **body,
        "subject_key": "bob",
        "treatment_strategy": "accept",
        "risk_owner_user_id": str(owner.id),
        "treatment_due_at": (today + timedelta(days=30)).isoformat(),
    }
    response = client.post(path, json=accept, headers=unsafe(client))
    assert response.status_code == 201, response.text
    created = response.json()
    asset = keen.db.get(RiskAsset, uuid.UUID(created["asset_id"]))
    assert asset.vendor_id == vendor_id
    assert asset.name == f"AWS account · Production ({ACCOUNT})"
    link = keen.db.query(PostureRiskLink).one()
    assert (
        link.origin,
        link.origin_key,
        link.scope_key,
        link.check_key,
        link.subject_key,
    ) == (
        "cloud",
        "aws",
        ACCOUNT,
        "identity.mfa",
        "bob",
    )
    data = client.get(f"/v1/isms/vendors/{vendor_id}/cloud-posture").json()
    assert data["can_create_risk"] is True
    mfa = next(
        c
        for c in data["providers"][0]["scopes"][0]["checks"]
        if c["key"] == "identity.mfa"
    )
    # Every listed subject is accepted, so the check reads as accepted.
    assert mfa["status"] == "accepted"
    assert mfa["subjects"][0]["risks"][0]["title"] == "Console users without MFA"
    # A second risk in the same account reuses its asset.
    again = client.post(path, json=body, headers=unsafe(client))
    assert again.status_code == 201 and again.json()["asset_id"] == created["asset_id"]


# --- administration ---------------------------------------------------------------


def test_source_catalogue_lists_the_provider_and_it_can_be_paused(
    keen, cloud, monkeypatch, tmp_path
):
    from tests.source_types import CONNECTORS

    for name, (setting, _, _) in CONNECTORS.items():
        (tmp_path / f"{name}.yml").write_text("{}")
        monkeypatch.setattr(settings, setting, str(tmp_path / f"{name}.yml"))
    (tmp_path / "rules.yml").write_text("rules: []")
    monkeypatch.setattr(settings, "rules_path", str(tmp_path / "rules.yml"))
    runner.refresh(keen.db, "aws")
    admin = keen.client(keen.user(role="admin"))
    items = admin.get("/v1/admin/source-catalogue").json()["items"]
    item = next(i for i in items if i["adapter"] == "aws")
    assert item["enabled"] is True and item["collection_items"] == 1
    assert item["can_pause"] is True and item["observed_events"] == 2
    response = admin.put(
        "/v1/admin/sources/aws/ingestion-state",
        json={"paused": True},
        headers=unsafe(admin),
    )
    assert response.status_code == 200, response.text
    assert runner.refresh(keen.db, "aws")["reason"] == "paused"


def test_cloud_tasks_are_scheduled_on_the_http_ingestion_queue():
    from app.worker.celery_app import celery_app

    schedule = celery_app.conf.beat_schedule
    assert schedule["cloud-posture-refresh"]["schedule"] == 900.0
    assert schedule["cloud-activity"]["schedule"] == float(
        settings.cloud_activity_poll_seconds
    )
    routes = celery_app.conf.task_routes
    for name in ("cloud_posture_refresh_task", "cloud_activity_task"):
        assert routes[f"app.worker.tasks.{name}"] == {"queue": "ingest-http"}


def test_help_documents_the_shared_settings_and_actions():
    from tests.help_pages import help_words

    text = help_words(
        "administrator-cloud-posture.html",
        "administrator-cloud-posture-results.html",
        "administrator-cloud-posture-schedule.html",
        "administrator-cloud-posture-evidence.html",
        "administrator-cloud-posture-risks.html",
    )
    for name in (
        "KEEN_CLOUD_POSTURE_POLL_SECONDS",
        "KEEN_CLOUD_ACTIVITY_POLL_SECONDS",
        "KEEN_CLOUD_INACTIVE_DAYS",
        "KEEN_CLOUD_KEY_AGE_DAYS",
    ):
        assert f"<code>{name}</code>" in text, name
    # Checks named after a provider are that provider's own.
    shared = {k for p in providers() for k in p.checks if k.split(".")[0] not in KEYS}
    for key in shared:
        assert f"<code>posture.{key}</code>" in text, key
    assert f"{runner.KEEP_DAYS} days" in text


def test_demo_seed_stores_every_provider_and_teardown_removes_it(keen, monkeypatch):
    from teardown_demo_data import DemoTeardown, TeardownConfig

    db = keen.db
    monkeypatch.setattr(settings, "demo_mode", True)
    assert runner.refresh(db, "aws", force=False)["reason"] == "disabled"
    from app.ingest.cloud import demo

    assert demo.seed(db) == len(KEYS)
    assert db.query(CloudProvider).count() == len(KEYS)
    assert db.query(CloudPostureScope).count() >= len(KEYS)
    scope_assets = [
        runner.scope_asset_id(provider, key)
        for provider, key in db.query(
            CloudPostureScope.provider, CloudPostureScope.scope_key
        )
    ]
    assets = db.query(RiskAsset).filter(RiskAsset.id.in_(scope_assets))
    assert assets.count() == len(scope_assets)
    activity = db.query(Event).filter(
        ~Event.action.like("posture.%"), Event.source == "aws"
    )
    assert activity.count() == 72
    # Seeding again adds nothing new.
    demo.seed(db)
    assert activity.count() == 72
    unrelated = Event(
        source="aws",
        external_id="someone-else",
        timestamp=utc_now_naive(),
        summary="Not from the demo seed",
    )
    db.add(unrelated)
    db.commit()
    DemoTeardown(db, TeardownConfig("iso_27001_2022", "Demo", False, True)).run()
    db.commit()
    assert db.query(CloudProvider).count() == 0
    assert db.query(CloudPostureScope).count() == 0
    assert assets.count() == 0
    assert db.query(Event).filter(Event.source.in_(KEYS)).all() == [unrelated]
    assert (
        db.query(IsmsVendor).filter(IsmsVendor.name == "Amazon Web Services").count()
        == 0
    )
    assert (
        db.query(IngestionCursor).filter(IngestionCursor.name.like("env:aws:%")).count()
        == 0
    )
    # Outside demo mode nothing is seeded.
    monkeypatch.setattr(settings, "demo_mode", False)
    assert demo.seed(db) == 0


def test_scopes_keep_their_kind_and_checks_their_own_label(keen, cloud):
    owners = Check("identity.admins", "Owners", "info", "2 principals", ["a", "b"])
    cloud["results"] = [
        scope(),
        ScopeResult("444455556666", "Shared services", [owners], kind="organisation"),
    ]
    runner.refresh(keen.db, "aws")
    client = keen.client(keen.user(*READER))
    data = client.get(f"/v1/isms/vendors/{vendor_of(keen)}/cloud-posture").json()
    found = {s["key"]: s for s in data["providers"][0]["scopes"]}
    assert found[ACCOUNT]["kind"] == "account"
    assert found["444455556666"]["kind"] == "organisation"
    assert found["444455556666"]["checks"][0]["label"] == "Owners"


# --- concurrency and failure paths ---------------------------------------------------


@contextlib.contextmanager
def held_elsewhere(db, name):
    yield False


def test_runs_held_elsewhere_or_paused_meanwhile_are_skipped(keen, cloud, monkeypatch):
    db = keen.db
    monkeypatch.setattr(runner, "run_lock", held_elsewhere)
    assert runner.refresh(db, "aws")["reason"] == "running"
    assert runner.collect_activity(db, "aws")["reason"] == "running"
    assert cloud["calls"] == 0
    monkeypatch.undo()
    monkeypatch.setattr(settings, "aws_enabled", True)
    monkeypatch.setattr(settings, "demo_mode", False)

    def purging(*args, **kwargs):
        raise DomainError(409, "Ingestion is paused")

    monkeypatch.setattr(runner, "store", purging)
    monkeypatch.setattr(runner, "store_event_with_artifact", purging)
    monkeypatch.setattr(
        aws,
        "PROVIDER",
        dataclasses.replace(
            aws.PROVIDER,
            collect=lambda: [scope()],
            activity=lambda since, until: ([entry("a", until)], True),
        ),
    )
    assert runner.refresh(db, "aws")["reason"] == "paused"
    assert runner.collect_activity(db, "aws")["reason"] == "paused"
    assert db.query(CloudPostureScope).count() == 0


def test_activity_needs_a_reader_and_an_open_window(keen, cloud, monkeypatch, caplog):
    db = keen.db
    cloud["activity"] = RuntimeError("secret=abc")
    with caplog.at_level(logging.WARNING):
        assert runner.collect_activity(db, "aws")["error"] == "unavailable"
    assert "secret=abc" not in caplog.text
    with runner.connection_scope(runner.connection(aws.PROVIDER)):
        name = runner.namespace("cloud-activity:aws")
    db.add(
        IngestionCursor(
            name=name, last_ts=utc_now_naive() + timedelta(hours=1), meta={}
        )
    )
    db.commit()
    assert runner.collect_activity(db, "aws") == {"provider": "aws", "records": 0}
    monkeypatch.setattr(
        aws, "PROVIDER", dataclasses.replace(aws.PROVIDER, activity=None)
    )
    assert runner.collect_activity(db, "aws")["reason"] == "no activity"


def test_blank_and_repeated_scopes_are_stored_once_and_none_clears_all(keen, cloud):
    db = keen.db
    cloud["results"] = [scope(), scope(key=""), scope()]
    assert runner.refresh(db, "aws")["scopes"] == 3
    assert db.query(CloudPostureScope).count() == 1
    cloud["results"] = []
    runner.refresh(db, "aws")
    assert db.query(CloudPostureScope).count() == 0


def test_schedules_report_a_provider_that_fails_and_carry_on(keen, monkeypatch, caplog):
    db = keen.db

    def failing(db, key, **kwargs):
        if key == "aws":
            raise RuntimeError("token=secret")
        return {"provider": key, "records": 0}

    monkeypatch.setattr(runner, "refresh", failing)
    monkeypatch.setattr(runner, "collect_activity", failing)
    with caplog.at_level(logging.WARNING):
        refreshed = runner.refresh_all(db)
        read = runner.activity_all(db)
    assert {"provider": "aws", "error": "failed"} in refreshed
    assert {"provider": "aws", "error": "failed"} in read
    assert len(read) == len(KEYS) and "token=secret" not in caplog.text


def test_each_activity_run_starts_one_provider_further_along(keen, monkeypatch):
    # Every run reads every provider's activity. A provider whose read ends
    # the run (the worker stopped at its memory limit) would otherwise come
    # first in every run, and the providers after it would never be read.
    class Stopped(BaseException):
        pass

    read = []

    def collect(db, key, **kwargs):
        read.append(key)
        if key == KEYS[1]:
            raise Stopped
        return {"provider": key, "records": 0}

    monkeypatch.setattr(runner, "collect_activity", collect)
    runs = []
    for _ in KEYS:
        read.clear()
        with pytest.raises(Stopped):
            runner.activity_all(keen.db)
        runs.append(list(read))
    assert {run[0] for run in runs} == set(KEYS)
    assert set().union(*runs) == set(KEYS)


class Missing:
    """A query that finds nothing, as one made before another run's insert."""

    def __getattr__(self, name):
        return lambda *args, **kwargs: self if name != "first" else None

    def one_or_none(self):
        return None


def test_rows_and_vendors_added_by_a_concurrent_run_are_used(keen, cloud, monkeypatch):
    db = keen.db
    db.add(CloudProvider(provider="aws"))
    vendor = IsmsVendor(name="Amazon Web Services")
    db.add(vendor)
    db.commit()
    real = db.query
    answers = [Missing()]

    def racing(*entities):
        return answers.pop(0) if answers else real(*entities)

    # The first lookups miss rows another run commits before the inserts.
    monkeypatch.setattr(db, "query", racing)
    row = runner.provider_row(db, aws.PROVIDER)
    assert row.provider == "aws"
    answers.append(Missing())
    assert runner.link_vendor(db, aws.PROVIDER, row) == vendor.id


def test_a_vendor_id_conflict_without_a_name_match_is_raised(keen, monkeypatch):
    db = keen.db
    ident = runner.vendor_id_for(aws.PROVIDER)
    db.add(IsmsVendor(id=ident, name="Renamed supplier"))
    row = CloudProvider(provider="aws")
    db.add(row)
    db.commit()
    # KEEN's own vendor, renamed, is kept.
    assert runner.link_vendor(db, aws.PROVIDER, row) == ident
    row.vendor_id = None
    real = db.get
    monkeypatch.setattr(
        db,
        "get",
        lambda model, key, **kw: (
            None if model is IsmsVendor else real(model, key, **kw)
        ),
    )
    with pytest.raises(
        IntegrityError,
        match='duplicate key value violates unique constraint "isms_vendors_pkey"',
    ):
        runner.link_vendor(db, aws.PROVIDER, row)


def test_checks_with_nothing_to_examine_are_left_out(keen, cloud):
    # An account with no databases has no database result: no row, no "met" and
    # no event that a mapping rule could count as evidence.
    db = keen.db

    def databases(examined):
        result = scope()
        result.checks.append(
            Check(
                "network.databases",
                "Databases open to the internet",
                "met",
                f"0 of {examined} RDS instances accept connections from anywhere",
                examined=examined,
            )
        )
        return [result]

    cloud["results"] = databases(0)
    runner.refresh(db, "aws")
    stored = db.query(CloudPostureScope).one()
    assert "network.databases" not in {c["key"] for c in stored.checks}
    assert "posture.network.databases" not in {e.action for e in posture_events(db)}

    cloud["results"] = databases(2)
    runner.refresh(db, "aws")
    db.expire_all()
    assert "network.databases" in {
        c["key"] for c in db.query(CloudPostureScope).one().checks
    }
    assert "posture.network.databases" in {e.action for e in posture_events(db)}

    # Once the databases are gone, so is their result.
    cloud["results"] = databases(0)
    runner.refresh(db, "aws")
    db.expire_all()
    stored = db.query(CloudPostureScope).one()
    assert "network.databases" not in {c["key"] for c in stored.checks}
