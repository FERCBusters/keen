"""Scheduled and requested cloud posture runs.

A refresh asks a provider for every scope's checks and identities, keeps the
latest result for each scope, and records a check's result as an event when
it changes, or once a day while it holds, so mapping rules can attach it to
controls. An activity read records each new vendor activity entry as an
event. Collection happens before any database write, so no transaction waits
on a vendor's API.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
import uuid
from datetime import datetime, timedelta

from mosp.core import task_deadline
from mosp.core.datetime_utils import utc_now_naive
from mosp.services.errors import DomainError
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from app.db.models import (
    CloudPostureScope,
    CloudProvider,
    IngestionCursor,
    IsmsVendor,
    RiskAsset,
)
from app.ingest.cloud import KEYS, base, demo
from app.ingest.cloud import provider as cloud_provider
from app.ingest.common import RecordReader, store_event_with_artifact
from app.ingest.connections import (
    Connection,
    connection_scope,
    namespace,
    rotated,
    run_lock,
)
from app.services.ingestion_pause import is_paused
from app.services.posture_risks import category_asset

log = logging.getLogger(__name__)

VENDOR_NAMESPACE = uuid.UUID("8b6e1e0a-3f0e-4d5b-9b7c-1d2e3f405162")
# Every account, subscription, project or domain a provider reports is an asset
# in the Cloud services category, so risks, access reviews and the access
# control matrix can name it. Its ID follows from the scope, so collection and
# risk recording find the same asset.
ASSET_NAMESPACE = uuid.UUID("0f1c2d3e-4b5a-4c6d-8e7f-9a0b1c2d3e4f")
ASSET_CATEGORY = "Cloud services"
# Results not refreshed for this long are removed with their identities.
KEEP_DAYS = 30
# A first activity read, or one after a long gap, looks back at most this far,
# and one read covers at most this window.
FIRST_LOOKBACK = timedelta(days=1)
MAX_WINDOW = timedelta(hours=6)
# A window a provider cannot read in full is halved down to this; one read in
# a run catches up at most this many windows.
MIN_WINDOW = timedelta(minutes=1)
MAX_READS = 12
# A provider's activity run starts no read after this long, so a slow one
# leaves the task's time to the providers read after it.
READ_SECONDS = 180
ARTIFACT_LIMIT = 256 * 1024


def enabled(provider) -> bool:
    return bool(getattr(settings, provider.setting, False))


def connection(provider) -> Connection:
    """The deployment's own connection for the provider; its identity goes on
    every event, external ID and artifact the run stores."""
    return Connection(
        "env:" + provider.key,
        provider.key,
        "Environment default",
        {},
        {},
        None,
        True,
        "environment",
    )


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:32]


def _json(value) -> bytes:
    data = json.dumps(value, default=str, sort_keys=True).encode()
    return (
        data
        if len(data) <= ARTIFACT_LIMIT
        else json.dumps({"truncated": True}).encode()
    )


def provider_row(db, provider) -> CloudProvider:
    """The provider's row, locked so a refresh and an activity read of the
    same provider update it one after the other."""

    def locked():
        return (
            db.query(CloudProvider)
            .filter_by(provider=provider.key)
            .with_for_update()
            .populate_existing()
            .one_or_none()
        )

    row = locked()
    if row is None:
        try:
            with db.begin_nested():
                db.add(CloudProvider(provider=provider.key))
        except IntegrityError:
            pass  # Another run added it meanwhile.
        row = locked()
    return row


def vendor_id_for(provider) -> uuid.UUID:
    return uuid.uuid5(VENDOR_NAMESPACE, "cloud-vendor:" + provider.key)


def link_vendor(db, provider, row: CloudProvider) -> uuid.UUID:
    """The Vendor whose page shows the provider: the linked one, else one KEEN
    created before (even if renamed), else one named after the vendor, else a
    new one with the vendor's fixed name and website."""
    if row.vendor_id is not None and db.get(IsmsVendor, row.vendor_id) is not None:
        return row.vendor_id
    ident = vendor_id_for(provider)
    if db.get(IsmsVendor, ident) is None:
        names = [n.lower() for n in (provider.vendor, *provider.aliases)]
        match = (
            db.query(IsmsVendor.id)
            .filter(func.lower(IsmsVendor.name).in_(names))
            .order_by(IsmsVendor.created_at, IsmsVendor.id)
            .first()
        )
        if match is not None:
            ident = match[0]
        else:
            try:
                with db.begin_nested():
                    db.add(
                        IsmsVendor(
                            id=ident,
                            name=provider.vendor,
                            website=provider.website,
                            description=(
                                f"Supplier of the organisation's {provider.label} "
                                "services. KEEN created this vendor to show cloud "
                                "posture."
                            ),
                        )
                    )
            except IntegrityError:
                # An administrator saved a vendor of that name meanwhile.
                found = (
                    db.query(IsmsVendor.id)
                    .filter(func.lower(IsmsVendor.name).in_(names))
                    .first()
                )
                if found is None:
                    raise
                ident = found[0]
    row.vendor_id = ident
    return ident


def scope_asset_id(provider_key: str, scope_key: str) -> uuid.UUID:
    return uuid.uuid5(ASSET_NAMESPACE, f"{provider_key}:{scope_key}")


def scope_asset(db, provider, scope: CloudPostureScope, vendor_id) -> RiskAsset:
    """The scope's asset, created on first use under the provider's Vendor.

    KEEN never overwrites an existing asset, so administrators can rename it or
    move it to another category.
    """
    kind = scope.kind or provider.scope_noun
    label = scope.label if scope.label != scope.scope_key else ""
    name = f"{provider.label} {kind} · " + (
        f"{label} ({scope.scope_key})" if label else scope.scope_key
    )
    return category_asset(
        db,
        asset_id=scope_asset_id(provider.key, scope.scope_key),
        name=name[:256],
        category=ASSET_CATEGORY,
        subcategory=f"{provider.label} {kind}s",
        description=(
            f"{provider.label} {kind} {scope.scope_key}. KEEN created this asset "
            "from the provider's cloud posture."
        ),
        vendor_id=vendor_id,
    )


def _add_scope_asset(db, provider, scope: CloudPostureScope, vendor_id) -> None:
    if db.get(RiskAsset, scope_asset_id(provider.key, scope.scope_key)) is not None:
        return
    try:
        with db.begin_nested():
            scope_asset(db, provider, scope, vendor_id)
    except IntegrityError:
        # A risk recorded meanwhile added the asset or its category; the scope's
        # results are stored either way.
        log.info("Cloud scope asset for %s added elsewhere", provider.key)


def _check_event(provider, scope, check: dict, now: datetime) -> dict:
    """What is stored for one check's changed result."""
    payload = {
        "provider": provider.key,
        "scope": scope.key,
        "scope_label": scope.label,
        **{k: check[k] for k in ("key", "label", "status", "detail")},
        "subjects": check["subjects"],
        "subjects_total": check["subjects_total"],
    }
    stamp = now.isoformat()
    return dict(
        timestamp=now,
        source=provider.key,
        system=f"{provider.key}:{scope.key}",
        actor=None,
        action="posture." + check["key"],
        outcome=check["status"],
        severity=None,
        summary=f"{check['label']} · {scope.label}: {check['detail']}",
        raw_pointer={
            "provider": provider.key,
            "scope": scope.key,
            "check": check["key"],
        },
        normalized_payload=payload,
        external_id=f"posture:{provider.key}:{scope.key}:{check['key']}:{stamp}",
        artifact_kind="cloud_posture",
        artifact_bytes=_json(payload),
        artifact_content_type="application/json",
        artifact_key=(
            f"cloud/{provider.key}/posture/{_digest(scope.key)}/"
            f"{_digest(check['key'] + stamp)}.json"
        ),
        captured_by="keen-cloud-posture",
        commit=False,
    )


def store(db, provider, results: list[base.ScopeResult], now: datetime) -> int:
    """Keep each scope's latest result and record changed results as events;
    scopes the provider no longer returns are removed, and so are checks that
    found nothing to examine, such as Kubernetes checks in an account with no
    clusters. Each scope has its asset; one that a provider stops returning
    keeps it. Returns how many checks could not be read."""
    reader = RecordReader()
    row = provider_row(db, provider)
    vendor_id = link_vendor(db, provider, row)
    today = now.date().isoformat()
    seen = set()
    for scope in results[: base.MAX_SCOPES]:
        key = base.clip(scope.key, 128)
        if not key or key in seen:
            continue
        seen.add(key)
        current = (
            db.query(CloudPostureScope)
            .filter_by(provider=provider.key, scope_key=key)
            .one_or_none()
        )
        before = {c.get("key"): c for c in (current.checks if current else [])}
        read_at = current.checked_at if current else None
        checks = []

        def read(check, before=before, read_at=read_at, scope=scope):
            if check.key not in provider.checks or check.examined == 0:
                return None
            item = check.as_dict()
            old = before.get(item["key"]) or {}
            item["attention"] = base.attention_record(
                base.held_record(old, read_at),
                item["status"],
                item["subjects"],
                item["subjects_total"],
                now,
            )
            if item["status"] == "unknown":
                item["event_id"], item["observed_at"] = None, None
            elif (
                old.get("event_id")
                and old.get("status") == item["status"]
                and old.get("detail") == item["detail"]
                and str(old.get("observed_at") or "")[:10] == today
            ):
                item["event_id"], item["observed_at"] = (
                    old["event_id"],
                    old["observed_at"],
                )
            else:
                return item, _check_event(provider, scope, item, now)
            return item, None

        for item, event in reader.each(scope.checks, read):
            if event is not None:
                item["event_id"] = store_event_with_artifact(db, **event)["event_id"]
                item["observed_at"] = now.isoformat()
            checks.append(item)
        identities = [i.as_dict() for i in scope.identities[: base.MAX_IDENTITIES]]
        if current is None:
            current = CloudPostureScope(provider=provider.key, scope_key=key)
            db.add(current)
        current.label = base.clip(scope.label or key)
        current.kind = base.clip(scope.kind, 32)
        current.checked_at = now
        current.checks = checks
        current.identities = identities
        _add_scope_asset(db, provider, current, vendor_id)
    stale = db.query(CloudPostureScope).filter(
        CloudPostureScope.provider == provider.key
    )
    if seen:
        stale = stale.filter(CloudPostureScope.scope_key.notin_(seen))
    stale.delete(synchronize_session=False)
    row.attempted_at = row.checked_at = now
    row.error = ""
    return reader.invalid


def _ready(db, provider, *, force: bool) -> str:
    """Why the run should not go ahead, or an empty string."""
    if not force and not enabled(provider):
        return "disabled"
    if is_paused(db, provider.key):
        return "paused"
    return ""


def _results(provider) -> list[base.ScopeResult]:
    if settings.demo_mode:
        # Demo environments never call a vendor; they answer with fictional data.

        return demo.results(provider.key)
    return provider.collect()


def refresh(db, key: str, *, force: bool = False) -> dict:
    """Read and store one provider's posture. ``force`` runs a provider that
    is not enabled, which only the demo seed does."""
    provider = cloud_provider(key)
    reason = _ready(db, provider, force=force)
    db.rollback()
    if reason:
        return {"provider": key, "skipped": True, "reason": reason}
    with connection_scope(connection(provider)):
        with run_lock(db, "cloud-posture:" + key) as acquired:
            if not acquired:
                return {"provider": key, "skipped": True, "reason": "running"}
            # The attempt is recorded before the provider is read: a read that
            # ends the run (a worker stopped at its memory or time limit) waits
            # a full interval like any other, so the providers after it in the
            # schedule still take their turn.
            provider_row(db, provider).attempted_at = utc_now_naive()
            db.commit()
            try:
                results, failure = _results(provider), ""
            except base.Unavailable as exc:
                failure = exc.reason
            except Exception as exc:
                # Exception text can carry vendor responses or credentials.
                log.warning(
                    "Cloud posture read failed for %s: %s", key, type(exc).__name__
                )
                failure = "unavailable"
            if failure:
                row = provider_row(db, provider)
                # Linked even when the first read fails, so the Vendor page
                # can show why.
                link_vendor(db, provider, row)
                row.attempted_at = utc_now_naive()
                row.error = failure
                db.commit()
                return {"provider": key, "error": failure}
            try:
                invalid = store(db, provider, results, utc_now_naive())
                db.commit()
            except DomainError:
                # Ingestion paused for an evidence purge; the next run stores.
                db.rollback()
                return {"provider": key, "skipped": True, "reason": "paused"}
    return {"provider": key, "scopes": len(results), "invalid_records": invalid}


def _activity(provider, since, until):
    if settings.demo_mode:
        return demo.activity(provider.key, since, until)
    return provider.activity(since, until)


def activity_event(provider, entry: base.Activity) -> dict:
    """What is stored for one activity entry."""
    when = entry.at.replace(tzinfo=None)
    detail = {k: v for k, v in (entry.detail or {}).items() if isinstance(k, str)}
    return dict(
        timestamp=when,
        source=provider.key,
        system=f"{provider.key}:{base.clip(entry.scope, 128)}",
        actor=base.clip(entry.actor, 512) or None,
        action=base.clip(entry.action, 128),
        outcome=entry.outcome,
        severity=None,
        summary=base.clip(entry.summary, 512),
        raw_pointer={"provider": provider.key, "scope": entry.scope, "id": entry.id},
        normalized_payload={"provider": provider.key, "scope": entry.scope, **detail},
        external_id=f"activity:{provider.key}:{entry.id}",
        artifact_kind="cloud_activity",
        artifact_bytes=_json(entry.raw or detail),
        artifact_content_type="application/json",
        artifact_key=f"cloud/{provider.key}/activity/{_digest(entry.id)}.json",
        captured_by="keen-cloud-activity",
        commit=False,
    )


def gap_event(provider, since: datetime, until: datetime, reason: str) -> dict:
    """The record of activity Keen could not read in full, so the gap is part
    of the evidence instead of passing unseen."""
    span = f"{since.isoformat()}Z to {until.isoformat()}Z"
    summary = f"{provider.label} activity from {span} was not read in full: {reason}"
    detail = {"since": since.isoformat(), "until": until.isoformat(), "reason": reason}
    gap_id = f"gap:{since.isoformat()}:{until.isoformat()}"
    return dict(
        timestamp=since,
        source=provider.key,
        system=f"{provider.key}:activity",
        actor=None,
        action="activity_gap",
        outcome="unknown",
        severity=None,
        summary=base.clip(summary, 512),
        raw_pointer={"provider": provider.key, "gap": detail},
        normalized_payload={"provider": provider.key, "gap": detail},
        external_id=f"activity:{provider.key}:{gap_id}",
        artifact_kind="cloud_activity",
        artifact_bytes=_json(detail),
        artifact_content_type="application/json",
        artifact_key=f"cloud/{provider.key}/activity/{_digest(gap_id)}.json",
        captured_by="keen-cloud-activity",
        commit=False,
    )


def activity_read_to(db, provider) -> datetime | None:
    """How far the provider's activity has been read."""
    with connection_scope(connection(provider)):
        name = namespace("cloud-activity:" + provider.key)
    cursor = db.query(IngestionCursor).filter_by(name=name).one_or_none()
    return cursor.last_ts if cursor else None


def collect_activity(db, key: str, *, force: bool = False) -> dict:
    """Read one provider's activity since the last read and record it.

    The cursor passes only windows that were read in full. A provider that
    reports a window holding more than one read keeps has it halved and read
    again, down to MIN_WINDOW, and the narrower window is kept, across runs
    too, until one reads in full. A minute that still cannot be read in full,
    or a window the provider could not read in full for a reason a narrower
    window does not change, is stored as far as it was read and recorded as a
    gap event; so is a span older than FIRST_LOOKBACK that a long outage left
    unread, which is recorded without being read.
    """
    provider = cloud_provider(key)
    if provider.activity is None:
        return {"provider": key, "skipped": True, "reason": "no activity"}
    reason = _ready(db, provider, force=force)
    db.rollback()
    if reason:
        return {"provider": key, "skipped": True, "reason": reason}
    with connection_scope(connection(provider)):
        name = namespace("cloud-activity:" + key)
        with run_lock(db, "cloud-activity:" + key) as acquired:
            if not acquired:
                return {"provider": key, "skipped": True, "reason": "running"}
            cursor = db.query(IngestionCursor).filter_by(name=name).one_or_none()
            now = utc_now_naive()
            # Whole seconds, as providers send their bounds: a fraction they
            # dropped would leave an entry out of both windows around it.
            end = (now - provider.activity_lag).replace(microsecond=0)
            # A run a little late after a day's poll interval is no outage.
            lookback = max(
                FIRST_LOOKBACK,
                timedelta(seconds=settings.cloud_activity_poll_seconds, hours=1),
            )
            since = (
                cursor.last_ts.replace(microsecond=0)
                if cursor and cursor.last_ts
                else end - lookback
            )
            unread = None
            if since < end - lookback:
                unread = (since, end - lookback)
                since = end - lookback
            db.rollback()
            if end <= since:
                return {"provider": key, "records": 0}
            reader = RecordReader()
            records, complete, gaps, window = 0, True, [], MAX_WINDOW
            kept = (cursor.meta or {}).get("window_seconds") if cursor else None
            if type(kept) is int and MIN_WINDOW <= timedelta(seconds=kept) <= window:
                window = timedelta(seconds=kept)
            narrowed = False
            started = time.monotonic()
            for _ in range(MAX_READS):
                if since >= end or time.monotonic() - started > READ_SECONDS:
                    break
                until = min(end, since + window)
                try:
                    (entries, read_all), failure = (
                        _activity(provider, since, until),
                        "",
                    )
                except base.Unavailable as exc:
                    failure = exc.reason
                except Exception as exc:
                    log.warning(
                        "Cloud activity read failed for %s: %s",
                        key,
                        type(exc).__name__,
                    )
                    failure = "unavailable"
                if failure:
                    # Windows already read keep their progress.
                    row = provider_row(db, provider)
                    link_vendor(db, provider, row)
                    row.activity_error = failure
                    db.commit()
                    return {"provider": key, "error": failure, "records": records}
                if read_all is False and until - since > MIN_WINDOW:
                    window = max(
                        MIN_WINDOW,
                        timedelta(seconds=int((until - since).total_seconds()) // 2),
                    )
                    narrowed = True
                    continue
                # A window grows back only once one of its size reads in full
                # without having been narrowed.
                # A reason that narrowing cannot help says nothing of volume.
                if read_all is not False and not narrowed:
                    window = min(MAX_WINDOW, window * 2)
                try:
                    gaps_here = []
                    if unread:
                        gaps_here.append(
                            (*unread, "no read ran for over a day, so it was not read")
                        )
                    if read_all is not True:
                        gaps.append((since, until))
                        complete = False
                        gaps_here.append(
                            (
                                since,
                                until,
                                "more entries than one read holds"
                                if read_all is False
                                else base.clip(str(read_all), 200),
                            )
                        )
                    for event in reader.each(
                        [*gaps_here, *entries[: base.MAX_ACTIVITY]],
                        lambda record: (
                            gap_event(provider, *record)
                            if isinstance(record, tuple)
                            else activity_event(provider, record)
                        ),
                    ):
                        store_event_with_artifact(db, **event)
                    cursor = (
                        db.query(IngestionCursor).filter_by(name=name).one_or_none()
                    )
                    if cursor is None:
                        cursor = IngestionCursor(name=name, meta={})
                        db.add(cursor)
                    cursor.last_ts = until
                    cursor.meta = {
                        **(cursor.meta or {}),
                        "window_seconds": int(window.total_seconds()),
                    }
                    cursor.updated_at = now
                    row = provider_row(db, provider)
                    link_vendor(db, provider, row)
                    row.activity_at = now
                    row.activity_error = ""
                    row.activity_truncated = bool(gaps or unread)
                    db.commit()
                except DomainError:
                    db.rollback()
                    return {"provider": key, "skipped": True, "reason": "paused"}
                unread = None
                records += len(entries)
                since = until
                narrowed = False
            if narrowed:
                # A run that stopped while narrowing keeps the width it
                # reached, so the next continues from there.
                cursor = db.query(IngestionCursor).filter_by(name=name).one_or_none()
                if cursor is None:
                    cursor = IngestionCursor(name=name, meta={})
                    db.add(cursor)
                cursor.meta = {
                    **(cursor.meta or {}),
                    "window_seconds": int(window.total_seconds()),
                }
                db.commit()
    return {
        "provider": key,
        "records": records,
        "invalid_records": reader.invalid,
        "complete": complete,
    }


def purge_stale(db, now: datetime | None = None) -> int:
    """Remove scope results not refreshed within KEEP_DAYS, so identities from
    a provider that is no longer read do not linger."""
    cutoff = (now or utc_now_naive()) - timedelta(days=KEEP_DAYS)
    removed = (
        db.query(CloudPostureScope)
        .filter(CloudPostureScope.checked_at < cutoff)
        .delete(synchronize_session=False)
    )
    db.commit()
    return int(removed or 0)


def due(db, key: str, now: datetime) -> bool:
    """Whether a provider's last refresh attempt is a full interval old."""
    row = db.get(CloudProvider, key)
    interval = timedelta(seconds=settings.cloud_posture_poll_seconds)
    return row is None or row.attempted_at is None or now - row.attempted_at >= interval


def refresh_all(db) -> list[dict]:
    """Refresh each provider whose interval has passed. The schedule checks
    often, so a newly enabled provider is read soon after start-up."""
    out = []
    now = utc_now_naive()
    for key in KEYS:
        # A run past its task's deadline reads no further provider.
        task_deadline.check()
        try:
            if not due(db, key, now):
                continue
            out.append(refresh(db, key))
        except Exception:
            db.rollback()
            # Exception text can carry vendor responses or credentials.
            log.warning("Cloud posture refresh failed for %s", key)
            out.append({"provider": key, "error": "failed"})
    purge_stale(db)
    return out


def activity_all(db) -> list[dict]:
    """Read each provider's activity. Every run reads every provider, so each
    run starts one provider further along than the last: a provider whose
    read ends the run, at the worker's memory or time limit, is not always
    read before the others."""
    out = []
    for key in rotated("cloud-activity", list(KEYS), key=KEYS.index):
        # A run past its task's deadline reads no further provider.
        task_deadline.check()
        try:
            out.append(collect_activity(db, key))
        except Exception:
            db.rollback()
            log.warning("Cloud activity read failed for %s", key)
            out.append({"provider": key, "error": "failed"})
    return out
