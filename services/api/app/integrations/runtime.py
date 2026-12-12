"""Background runs, progress, failure budgets and evidence provenance."""

import json
import socket
import ssl
import uuid
from datetime import date, timedelta
from typing import Any, cast

from app.core.config import settings
from app.db.models import IntegrationCollector as Collector
from app.db.models import IntegrationConnection as Connection
from app.db.models import IntegrationRevision as Revision
from app.db.models import IntegrationRun as Run
from app.db.models import IsmsEffectivenessMeasure as Measure
from app.db.models import IsmsEffectivenessMetricEntry as Metric
from app.db.session import SessionLocal
from app.ingest.common import (
    RecordReader,
    kept_payload,
    masked_link,
    store_event_with_artifact,
)
from app.ingest.connections import Connection as SourceOrigin
from app.ingest.connections import connection_scope
from app.mapping.rules import evaluate_by_framework, load_rules
from app.security.request_policy import MAX_JSON_VALUES
from app.services.ingestion_pause import is_paused
from cryptography.fernet import InvalidToken
from mosp.core import task_deadline
from mosp.core.datetime_utils import utc_now_naive
from mosp.core.task_deadline import TIME_LIMITS
from mosp.security.json_shape import MAX_DEPTH, NESTED_TOO_DEEPLY
from mosp.security.redaction import (
    mask_event_data_obj,
    redact_obj,
    redact_url,
    storable,
)
from sqlalchemy import CursorResult, select, update

from .engine import MAX_LINK_CHARS, collect, external_id, timestamp
from .errors import IntegrationError
from .schema import Definition
from .transport import connection_auth

STOPPED_AT_TIME_LIMIT = (
    "The run reached the collection worker's time limit and stopped. The next"
    " scheduled run collects from the same point."
)
WAITED_TOO_LONG = (
    "The collection worker did not reach this run within a day, so it did not"
    " start. The next scheduled run collects from the same point."
)


def scrub(value, secrets):
    """Remove the connection's secrets from a record, wherever they appear.

    Containers nested more than MAX_DEPTH deep become NESTED_TOO_DEEPLY, as in
    the shared redaction, so one record cannot exhaust the recursion limit.
    """

    def walk(item, depth):
        if isinstance(item, (dict, list)) and depth > MAX_DEPTH:
            return NESTED_TOO_DEEPLY
        if isinstance(item, dict):
            return {walk(k, depth + 1): walk(v, depth + 1) for k, v in item.items()}
        if isinstance(item, list):
            return [walk(v, depth + 1) for v in item]
        if isinstance(item, str):
            for secret in secrets:
                if secret:
                    item = item.replace(secret, "[REDACTED]")
        return item

    return walk(value, 1)


def masked(value):
    """``value`` with email and IP addresses masked when event-data masking is
    on, as the shared ingestion path masks a stored event."""
    if (settings.event_data_masking or "false") == "true":
        return mask_event_data_obj(value)
    return value


def skipped_message(skipped):
    """The run message's account of records left out, or nothing."""
    count = skipped["count"]
    if not count:
        return ""
    reasons = "; ".join(
        f"{item['reason']} ({item['count']})" for item in skipped["reasons"][:3]
    )
    noun = "record" if count == 1 else "records"
    text = f" {count} {noun} skipped: {reasons}"
    return text if text.endswith(".") else text + "."


def queue_run(db, collector, preview=False):
    if is_paused(db, "api-ingesters"):
        raise ValueError(
            "API ingester collection is paused in Sources & evidence mapping"
        )
    if (
        db.query(Run)
        .filter(Run.collector_id == collector.id, Run.status.in_(["queued", "running"]))
        .first()
    ):
        raise ValueError("This integration already has a queued or running job")
    rev = (
        db.get(Revision, (collector.id, collector.live_revision))
        if collector.live_revision
        else None
    )
    if preview:
        revision, definition, connection_id = (
            collector.version,
            collector.draft,
            collector.connection_id,
        )
    elif rev:
        revision, definition, connection_id = (
            rev.revision,
            rev.definition,
            rev.connection_id,
        )
    else:
        raise ValueError("Publish a revision before collecting evidence")
    run = Run(
        id=str(uuid.uuid4()),
        collector_id=collector.id,
        revision=revision,
        preview=preview,
        definition=definition,
        connection_id=connection_id,
    )
    db.add(run)
    db.flush()
    return run


def fail(db, run, message):
    # Only the first failure transition consumes budget, including overlapping ticks.
    changed = db.execute(
        update(Run)
        .where(Run.id == run.id, Run.status.in_(["queued", "running"]))
        .values(status="failed", message=message, finished_at=utc_now_naive())
    )
    if not changed.rowcount:
        db.rollback()
        return
    if not run.preview:
        c = db.scalar(
            select(Collector).where(Collector.id == run.collector_id).with_for_update()
        )
        c.failures += 1
        if c.failures >= 3:
            c.enabled = False
            run.message = (
                message
                + " Collection paused after three failed runs. Review and explicitly resume."
            )
    db.commit()


def saved_cursor(db, collector, run) -> str | None:
    """The collector's saved cursor, for a run against the connection whose
    API gave it: the live revision's. A preview of a draft that names another
    connection starts from that connection's beginning."""
    live = (
        db.get(Revision, (collector.id, collector.live_revision))
        if collector.live_revision
        else None
    )
    if live is None or live.connection_id != run.connection_id:
        return None
    return collector.cursor


def run_job(run_id):
    db = SessionLocal()
    try:
        # Session.execute is typed as Result; an UPDATE returns a CursorResult.
        claimed = cast(
            CursorResult[Any],
            db.execute(
                update(Run)
                .where(Run.id == run_id, Run.status == "queued")
                .values(status="running", started_at=utc_now_naive())
            ),
        )
        db.commit()
        if not claimed.rowcount:
            return
        run = db.get(Run, run_id)
        # This job has just marked the run as running, and connection removal
        # refuses to delete a running run.
        assert run is not None
        if is_paused(db, "api-ingesters"):
            run.status = "cancelled"
            run.message = "Source ingestion paused before collection began"
            run.finished_at = utc_now_naive()
            db.commit()
            return
        c = db.get(Collector, run.collector_id)
        conn = db.get(Connection, run.connection_id)
        # The run's foreign keys keep its collector and connection while it exists.
        assert c is not None and conn is not None
        d = Definition.model_validate(run.definition)
        auth, credential = connection_auth(conn)
        run.message = "Fetching records and checking field mappings"
        db.commit()
        records, cursor, pages, skipped = collect(
            d, conn.base_url, auth, saved_cursor(db, c, run), run.preview
        )
        measure = (
            db.get(Measure, uuid.UUID(d.measure_id))
            if d.output == "measurement"
            else None
        )
        if d.output == "measurement" and (not measure or measure.target_unit != d.unit):
            raise IntegrationError(
                "Measurement destination no longer exists or its unit differs"
            )
        source = "integration:" + c.id
        rules = load_rules(settings.rules_path, db=db) if run.preview else []
        samples = []
        # Values read once, so reading a record touches no database row.
        collector_id, connection_key, connection_name = (
            c.id,
            "api:" + str(conn.id),
            conn.name,
        )
        preview, revision = run.preview, run.revision
        secrets = (credential, auth.get("secret"))

        def read(numbered):
            index, item = numbered
            # Remove the actual credential even if a service echoes it under an unexpected key.
            item = scrub(item, secrets)
            f = item["fields"]
            pointer = {
                source: {
                    "collector_id": collector_id,
                    "revision": revision,
                    "run_id": run_id,
                    "record_id": f["id"],
                    "url": f.get("url"),
                }
            }
            event = {
                k: f.get(k)
                for k in ("system", "actor", "action", "outcome", "severity", "summary")
            }
            event.update(
                source=source,
                raw_pointer=pointer,
                # Made storable here as well as when the event is stored:
                # the preview keeps samples and a measurement keeps the record
                # without passing through event storage.
                # Masked before redaction re-encodes its links' query strings.
                normalized_payload=kept_payload(
                    storable(redact_obj(masked(item["record"])))
                ),
            )
            if preview:
                sample = {
                    "evidence": masked(
                        storable(
                            redact_obj(
                                {
                                    **event,
                                    "timestamp": f["timestamp"],
                                    "connection_id": connection_key,
                                    "connection_name": connection_name,
                                }
                            )
                        )
                    ),
                    "matches": evaluate_by_framework(
                        {**event, "connection_id": connection_key},
                        rules,
                        details=True,
                    ),
                    "measurement": {
                        k: f.get(k) for k in ("value", "period_start", "period_end")
                    }
                    if measure
                    else None,
                }
                return index, sample, None, None
            eid = external_id(collector_id, f["id"])
            recorded_at = timestamp(f["timestamp"]).replace(tzinfo=None)
            stored = dict(
                timestamp=recorded_at,
                **event,
                external_id=eid,
                artifact_kind="integration_json",
                artifact_bytes=json.dumps(item["record"]).encode(),
                artifact_content_type="application/json",
                artifact_key=f"integrations/{collector_id}/{eid}.json",
                captured_by="integration:" + run_id,
            )
            metric = None
            if measure:
                metric = dict(
                    ref=f"integration:{collector_id}:{eid}",
                    recorded_at=recorded_at,
                    period_start=date.fromisoformat(f["period_start"]),
                    period_end=date.fromisoformat(f["period_end"]),
                    metric_value=f["value"],
                    # The measurement's link and copy of the record are stored
                    # apart from the event, so they are masked here as the
                    # event's are.
                    source_url=storable(
                        masked_link(f["url"])
                        if (settings.event_data_masking or "false") == "true"
                        else redact_url(f["url"])
                    )[:MAX_LINK_CHARS]
                    if f.get("url")
                    else None,
                    # No more values than a signed submission may hold.
                    raw_payload=masked(
                        kept_payload(event["normalized_payload"], MAX_JSON_VALUES)
                    ),
                )
            return index, None, stored, metric

        reader = RecordReader()
        for index, sample, stored, metric in reader.each(enumerate(records), read):
            if sample is not None:
                samples.append(sample)
                continue
            origin = SourceOrigin(connection_key, source, connection_name, {}, {}, {})
            with connection_scope(origin):
                result = store_event_with_artifact(db, **stored)
            if measure and metric:
                # A retried evidence commit can still complete its measurement without duplicating it.
                existing = (
                    db.query(Metric)
                    .filter(
                        Metric.measure_id == measure.id,
                        Metric.source_reference == metric["ref"],
                    )
                    .first()
                )
                if not existing:
                    db.add(
                        Metric(
                            measure_id=measure.id,
                            recorded_at=metric["recorded_at"],
                            period_start=metric["period_start"],
                            period_end=metric["period_end"],
                            metric_value=metric["metric_value"],
                            metric_unit=d.unit,
                            source_type="event",
                            source_reference=metric["ref"],
                            source_event_id=uuid.UUID(result["event_id"]),
                            source_url=metric["source_url"],
                            raw_payload=metric["raw_payload"],
                            notes=f"Collected by {c.name}; revision {run.revision}; run {run.id}",
                        )
                    )
            if result.get("deduped"):
                run.duplicates += 1
            else:
                run.new_records += 1
            run.result = {
                "processed": index + 1,
                "records": len(records),
                "pages": pages,
                "skipped": skipped,
            }
            run.message = (
                f"Storing evidence: {index + 1} of {len(records)} records processed."
            )
            db.commit()
        if reader.invalid:
            skipped = {
                "count": skipped["count"] + reader.invalid,
                "reasons": [
                    *skipped["reasons"],
                    {
                        "reason": "Keen could not read the record",
                        "count": reader.invalid,
                    },
                ],
            }
        run.status, run.finished_at = "succeeded", utc_now_naive()
        run.result = {
            "pages": pages,
            "samples": samples,
            "records": len(records),
            "skipped": skipped,
            "request": {
                "method": d.method,
                "path": d.path,
                "query_parameters": list(d.query),
                "headers": list(d.headers),
                "has_body": d.body is not None,
            },
        }
        run.message = (
            "Preview only: no evidence stored."
            if run.preview
            else f"{run.new_records} new records; {run.duplicates} duplicates."
        ) + skipped_message(skipped)
        if not run.preview:
            c.cursor, c.last_success, c.failures = cursor, utc_now_naive(), 0
        db.commit()
    except TIME_LIMITS:
        # The worker's time limit is no failure of the collector's: the run is
        # cancelled without drawing on its failure budget, and the next run
        # collects from the saved cursor.
        db.rollback()
        with task_deadline.grace():
            db.execute(
                update(Run)
                .where(Run.id == run_id, Run.status == "running")
                .values(
                    status="cancelled",
                    message=STOPPED_AT_TIME_LIMIT,
                    finished_at=utc_now_naive(),
                )
            )
            db.commit()
        raise
    except Exception as exc:
        db.rollback()
        # Recorded even when the deadline passed while the run waited on the
        # failing request: a run left "running" would be failed by tick's
        # stale sweep instead, with a message that hides the real error.
        with task_deadline.grace():
            _record_failure(db, run_id, exc)
    finally:
        db.close()


def _record_failure(db, run_id, exc):
    """Fail the run with a message safe to show, for its collector's budget."""
    run = db.get(Run, run_id)
    if run:
        # Exception text from arbitrary providers/libraries may contain credentials.
        safe = (
            str(exc)
            if isinstance(exc, IntegrationError)
            else "Collection failed; verify definition, connection and worker configuration."
        )
        if isinstance(exc, InvalidToken):
            safe = "Saved credentials could not be decrypted. Check that API and worker use the original shared integration secret key."
        elif isinstance(exc, socket.gaierror):
            safe = "DNS lookup failed for the configured API host."
        elif isinstance(exc, ssl.SSLError):
            safe = "TLS verification failed. Check the upstream certificate and trust configuration."
        elif isinstance(exc, TimeoutError):
            safe = "The upstream API timed out. Narrow the query or check service availability."
        elif isinstance(exc, json.JSONDecodeError):
            safe = "The API response was not valid JSON. Check the endpoint and authentication."
        # Redact even validation errors before persisting.
        fail(db, run, str(redact_obj(safe))[:500])


def dispatch(run_id):
    from app.worker.celery_app import SCHEDULED_COLLECTION_EXPIRY
    from app.worker.tasks import integration_run_task

    # Like a scheduled built-in collection, a run waits its turn on the shared
    # collection worker, and one still waiting after this long, as while the
    # worker is stopped, is dropped; tick() ends its record.
    integration_run_task.apply_async((run_id,), expires=SCHEDULED_COLLECTION_EXPIRY)


def tick():
    db = SessionLocal()
    try:
        now = utc_now_naive()
        if is_paused(db, "api-ingesters"):
            db.execute(
                update(Run)
                .where(Run.status == "queued")
                .values(
                    status="cancelled",
                    message="Source ingestion paused before collection began",
                    finished_at=now,
                )
            )
            db.commit()
            return
        from app.worker.celery_app import SCHEDULED_COLLECTION_EXPIRY

        cutoff = now - timedelta(minutes=10)
        # A queued run waits its turn on the collection worker, which other
        # sources share and a long built-in collection can hold for some time;
        # while it waits no other run of its collector is queued, so it keeps
        # its place. One whose job was dropped unstarted ends without drawing
        # on its failure budget, and the next one is queued as usual.
        db.execute(
            update(Run)
            .where(
                Run.status == "queued",
                Run.created_at < now - timedelta(seconds=SCHEDULED_COLLECTION_EXPIRY),
            )
            .values(status="cancelled", message=WAITED_TOO_LONG, finished_at=now)
        )
        db.commit()
        # A lost worker is surfaced, never automatically requeued in a tight loop.
        stale = (
            db.query(Run)
            .filter((Run.status == "running") & (Run.started_at < cutoff))
            .all()
        )
        for run in stale:
            fail(
                db,
                run,
                "Worker did not finish within ten minutes. Check worker and broker health.",
            )
        collectors = db.scalars(
            select(Collector)
            .where(Collector.enabled.is_(True), Collector.next_run <= now)
            .with_for_update(skip_locked=True)
        ).all()
        pending = []
        for c in collectors:
            revision = db.get(Revision, (c.id, c.live_revision))
            if revision is None:
                # Connection removal can delete a revision a concurrent rollback
                # has just made live; queue_run refuses such a collector too.
                continue
            c.next_run = now + timedelta(
                minutes=revision.definition["interval_minutes"]
            )
            try:
                pending.append(queue_run(db, c).id)
            except ValueError:
                pass
        db.commit()
        for run_id in pending:
            try:
                dispatch(run_id)
            except Exception:
                fail(
                    db, db.get(Run, run_id), "Could not queue run; check broker health."
                )
    finally:
        db.close()
