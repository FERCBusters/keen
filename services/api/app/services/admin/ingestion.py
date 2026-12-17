"""Collection and mapping runs started by an administrator: running a
source's ingestion, resetting Loki's cursors, the state of every source,
and mapping stored events again."""

from __future__ import annotations

from datetime import date, datetime, time, timezone

from mosp.core.datetime_utils import to_utc_naive, utc_now_naive
from mosp.services.errors import DomainError
from sqlalchemy import desc
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.models import Event, IngestionCursor, Mapping
from app.ingest import connections as ingest_connections
from app.ingest import registry
from app.ingest.bookstack import apply_bookstack_config_mappings
from app.ingest.cloud import providers as cloud_providers
from app.ingest.cloud.runner import enabled as cloud_enabled
from app.ingest.common import apply_rules
from app.ingest.loki import load_loki_queries
from app.services import ingestion_pause
from app.services.control_evidence_stats import (
    clear_stats_caches,
    rebuild_framework_event_stats,
)
from app.services.presentation import parse_iso_dt as _parse_iso_dt


def _ensure_dt_iso_for_admin(value: datetime | None) -> str | None:
    if value is None:
        return None
    # Cursor timestamps are stored without a zone, in UTC.
    return value.replace(tzinfo=timezone.utc).isoformat()


def admin_run_imap_ingest(*, user, db: Session):
    from app.worker.tasks import dispatch_imap_task

    if not settings.imap_enabled or settings.demo_mode:
        raise DomainError(409, "IMAP collection is disabled")
    if ingestion_pause.is_paused(db, "imap"):
        raise DomainError(409, "IMAP ingestion is paused")
    # Only dispatch on the request path; mail is collected by the isolated worker.
    task = dispatch_imap_task.apply_async(expires=240)
    return {
        "queued": True,
        "task_id": task.id,
        "note": "IMAP polling queued for enabled named connections. Check each connection's collection health for results.",
    }


def admin_run_ingest(*, source: str, user, db: Session):
    """Queue a collection of every connection of one source type."""
    from app.worker import tasks

    if source == "imap":
        return admin_run_imap_ingest(user=user, db=db)
    declared = registry.find(source)
    if declared is None or not declared.polled:
        raise DomainError(404, "Unknown source type")
    if not getattr(settings, source + "_enabled"):
        raise DomainError(409, "Source type is disabled")
    if settings.demo_mode and not declared.demo:
        raise DomainError(409, "Source type is unavailable in demo mode")
    if ingestion_pause.is_paused(db, source):
        raise DomainError(409, "Ingestion is paused")
    task = tasks.COLLECTION_TASKS[source].apply_async(expires=300)
    return {
        "queued": True,
        "task_id": task.id,
        "note": "Collection queued on the HTTP ingestion worker; completion is asynchronous.",
    }


def admin_reset_loki_cursors(
    *, query_name: str = "", connection_id: str | None = None, user, db: Session
):
    """Reset Loki ingestion cursors to now.

    If query_name is omitted, reset all configured Loki query cursors plus any
    existing cursors for the selected connections. This retains events and
    moves the checkpoint so future runs start from the reset time.
    """
    now = datetime.now(timezone.utc)
    raw_query_name = (query_name or "").strip()

    selected = [
        c
        for c in ingest_connections.connections(db, "loki")
        if not connection_id or c.id == connection_id
    ]
    if connection_id and not selected:
        raise DomainError(404, "Connection not found")
    cursor_names = []
    for connection in selected:
        with ingest_connections.connection_scope(connection):
            if raw_query_name:
                cursor_names.append(
                    ingest_connections.namespace(
                        raw_query_name
                        if raw_query_name.startswith("loki:")
                        else "loki:" + raw_query_name
                    )
                )
            else:
                cfg = load_loki_queries(settings.loki_queries_path)
                cursor_names.extend(
                    ingest_connections.namespace("loki:" + q["name"])
                    for q in cfg.get("queries", [])
                    if q.get("name")
                )
                cursor_names.extend(
                    c.name
                    for c in db.query(IngestionCursor)
                    .filter(
                        IngestionCursor.name.startswith(
                            connection.id + ":", autoescape=True
                        )
                    )
                    .all()
                )

    cursor_names = sorted(set(cursor_names))
    reset_cursors: list[str] = []
    for cursor_name in cursor_names:
        cur = (
            db.query(IngestionCursor)
            .filter(IngestionCursor.name == cursor_name)
            .one_or_none()
        )
        if cur is None:
            cur = IngestionCursor(name=cursor_name, last_ts=None, meta={})
            db.add(cur)
            db.flush()

        previous = _ensure_dt_iso_for_admin(cur.last_ts)
        meta = dict(cur.meta or {})
        meta.update(
            {
                "manual_reset_at": now.isoformat(),
                "manual_reset_by": getattr(user, "username", None),
                "manual_reset_previous_cursor": previous,
            }
        )
        cur.meta = meta
        cur.last_ts = now
        cur.updated_at = utc_now_naive()
        db.add(cur)
        reset_cursors.append(cursor_name)

    db.commit()
    return {
        "ok": True,
        "reset_to": now.isoformat(),
        "count": len(reset_cursors),
        "cursors": reset_cursors,
    }


def admin_ingest_status(*, user):
    """Return runtime enablement for ingestion plugins.

    Used by the Admin UI to hide "Run" buttons for disabled providers.
    """

    return {
        "enabled": {source.name: source.enabled for source in registry.collected()},
        # Cloud vendor posture providers, keyed apart from the ingesters:
        # Google Workspace is both.
        "cloud": {p.key: cloud_enabled(p) for p in cloud_providers()},
    }


def admin_remap_run(
    *,
    limit: int = 500,
    include_mapped: bool = False,
    from_date: str | None = None,
    to_date: str | None = None,
    source: str | None = None,
    system: str | None = None,
    action: str | None = None,
    outcome: str | None = None,
    user,
    db: Session,
):
    """(Re)apply rules to existing events.

    By default this targets events with no mappings. When include_mapped=true,
    it will also process already-mapped events (only adding missing mappings).

    Optional from_date/to_date (YYYY-MM-DD) filter by Event.timestamp.
    Optional source/system/action/outcome filters allow targeted remapping,
    for example source=jenkins.
    """

    def _coerce_range_dt(s: str | None, *, end: bool) -> datetime | None:
        if not s:
            return None
        # Blank text is neither a date nor a datetime, so it gives None below.
        txt = str(s).strip()
        # Date-only (preferred)
        try:
            d = date.fromisoformat(txt)
            return datetime.combine(d, time.max if end else time.min)
        except ValueError:
            pass
        # Datetime fallback; times without an offset are read as UTC.
        dt = _parse_iso_dt(txt)
        if not dt:
            return None
        return to_utc_naive(dt)

    def _clean_filter(v: str | None) -> str | None:
        txt = str(v or "").strip()
        return txt or None

    dt_from = _coerce_range_dt(from_date, end=False)
    dt_to = _coerce_range_dt(to_date, end=True)
    source_f = _clean_filter(source)
    system_f = _clean_filter(system)
    action_f = _clean_filter(action)
    outcome_f = _clean_filter(outcome)

    qry = db.query(Event)

    if not include_mapped:
        has_mapping = db.query(Mapping.id).filter(Mapping.event_id == Event.id).exists()
        qry = qry.filter(~has_mapping)

    if dt_from is not None:
        qry = qry.filter(Event.timestamp >= dt_from)
    if dt_to is not None:
        qry = qry.filter(Event.timestamp <= dt_to)
    if source_f is not None:
        qry = qry.filter(Event.source == source_f)
    if system_f is not None:
        qry = qry.filter(Event.system == system_f)
    if action_f is not None:
        qry = qry.filter(Event.action == action_f)
    if outcome_f is not None:
        qry = qry.filter(Event.outcome == outcome_f)

    qry = qry.order_by(desc(Event.timestamp))

    # Allow limit=0 to mean "no limit".
    lim = int(limit or 0)
    if lim > 0:
        qry = qry.limit(lim)

    # Events are read one at a time and released once mapped, so a remap of
    # many events never holds their stored evidence together.
    event_ids = [event_id for (event_id,) in qry.with_entities(Event.id)]

    processed = 0
    created_total = 0
    rule_mappings_created = 0
    bookstack_config_mappings_created = 0
    for event_id in event_ids:
        e = db.get(Event, event_id)
        if e is None:
            continue
        processed += 1
        try:
            rule_created = int(apply_rules(db, e) or 0)
            bookstack_created = int(apply_bookstack_config_mappings(db, e) or 0)
            rule_mappings_created += rule_created
            bookstack_config_mappings_created += bookstack_created
            created_total += rule_created + bookstack_created
            db.commit()
        except Exception:
            db.rollback()
            continue
        finally:
            db.expunge(e)

    cache_keys_deleted: dict[str, int] | int = 0
    stats_rebuilt: dict[str, int] = {}
    if created_total:
        stats_rebuilt = rebuild_framework_event_stats(db, clear_cache=False)
        db.commit()
        cache_keys_deleted = clear_stats_caches()

    return {
        "processed_events": processed,
        "created_mappings": created_total,
        "rule_mappings_created": rule_mappings_created,
        "bookstack_config_mappings_created": bookstack_config_mappings_created,
        "stats_rebuilt": stats_rebuilt,
        "include_mapped": bool(include_mapped),
        "from_date": from_date,
        "to_date": to_date,
        "limit": lim,
        "filters": {
            "source": source_f,
            "system": system_f,
            "action": action_f,
            "outcome": outcome_f,
        },
        "cache_keys_deleted": cache_keys_deleted,
    }
