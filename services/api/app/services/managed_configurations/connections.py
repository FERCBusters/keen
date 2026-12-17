"""Evidence connections: what removing one would take with it, removing
it, and pausing or resuming a source's ingestion."""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from datetime import datetime, timezone

from mosp.services.errors import DomainError
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.agents.credentials import LOCK_WAIT_SECONDS, bounded_lock_wait
from app.core.config import settings
from app.db.models import (
    Event,
    IntegrationCollector,
    IntegrationConnection,
    IntegrationRevision,
    IntegrationRun,
    ManagedConfiguration,
    ManagedConfigurationRevision,
    Mapping,
    RuleBackfillJob,
    SourceIngestionState,
)
from app.services.control_evidence_stats import (
    clear_stats_caches,
    rebuild_framework_event_stats,
)
from app.services.ingestion_pause import pausable_sources
from app.services.managed_configurations.store import (
    COLLECTION_SECTIONS,
    _connector_document,
    _normalized_rules,
    _version,
    connectors,
)


class ConnectionRemovalInput(BaseModel):
    fingerprint: str


def _connection_plan(key: str, db: Session):
    """Preview exact source ownership; broad cross-source regex rules are shared."""
    kind, _, identity = key.partition(":")
    document = None
    if kind == "builtin" and identity in connectors():
        name = identity
        document = _connector_document(identity, db)
        sources = [identity]
        if identity == "webhooks":
            sources = [
                "webhook:" + provider for provider in document.get("providers", {})
            ]
        children = []
        versions: dict[str, object] = {"connector": _version(db, identity)}
        count = sum(
            len(document.get(section, []))
            for section in COLLECTION_SECTIONS
            if isinstance(document.get(section), (list, dict))
        )
        blocked = None
    elif kind == "api":
        connection = db.get(IntegrationConnection, identity)
        if connection is None:
            raise DomainError(404, "Connection not found")
        name = connection.name
        children = (
            db.query(IntegrationCollector)
            .filter_by(connection_id=identity)
            .order_by(IntegrationCollector.id)
            .all()
        )
        ids = [c.id for c in children]
        sources = ["integration:" + c.id for c in children]
        versions = {
            "connection": connection.version,
            "collectors": [[c.id, c.version, c.live_revision] for c in children],
        }
        count = len(children)
        active = (
            db.query(IntegrationRun)
            .filter(
                (IntegrationRun.connection_id == identity)
                | IntegrationRun.collector_id.in_(ids),
                IntegrationRun.status == "running",
            )
            .count()
        )
        blocked = (
            "A collection run is active. Wait for it to finish, then preview again."
            if active
            else None
        )
        # A collector moved to a new draft connection can still run an old published revision.
        for revision in db.query(IntegrationRevision).filter_by(connection_id=identity):
            collector = db.get(IntegrationCollector, revision.collector_id)
            if (
                collector
                and collector.id not in ids
                and collector.live_revision == revision.revision
            ):
                blocked = "Another collector still has a published revision using this connection. Republish it with its new connection first."
    elif kind == "collector":
        collector = db.get(IntegrationCollector, identity)
        if collector is None:
            raise DomainError(404, "API ingester not found")
        name = collector.name
        children = [collector]
        sources = ["integration:" + identity]
        versions = {
            "collector": [
                collector.id,
                collector.version,
                collector.live_revision,
                collector.connection_id,
            ]
        }
        count = 1
        active = (
            db.query(IntegrationRun)
            .filter_by(collector_id=identity, status="running")
            .count()
        )
        blocked = (
            "A collection run is active. Wait for it to finish, then preview again."
            if active
            else None
        )
    else:
        raise DomainError(404, "Unknown connection")
    rules = _normalized_rules(db)
    related = [rule for rule in rules if rule.get("when", {}).get("source") in sources]
    mappings = (
        db.query(Mapping)
        .filter(
            Mapping.method == "rule",
            Mapping.event_id.in_(db.query(Event.id).filter(Event.source.in_(sources))),
        )
        .count()
    )
    snapshot = {
        "key": key,
        "versions": versions,
        "rules_version": _version(db, "rules"),
        "rules": [r["id"] for r in related],
        "automatic_mappings": mappings,
    }
    fingerprint = hashlib.sha256(
        json.dumps(snapshot, sort_keys=True).encode()
    ).hexdigest()
    return {
        "key": key,
        "name": name,
        "kind": kind,
        "collections": count,
        "definitions": [
            {"id": r["id"], "name": r.get("description") or r["id"]} for r in related
        ],
        "automatic_mappings": mappings,
        "fingerprint": fingerprint,
        "blocked": blocked,
        "sources": sources,
        "collector_ids": [c.id for c in children],
        "collectors": [{"id": c.id, "name": c.name} for c in children],
    }


def preview_connection_removal(*, key: str, db: Session):
    return _connection_plan(key, db)


def remove_evidence_connection(
    *, key: str, payload: ConnectionRemovalInput, user, db: Session
):

    if settings.demo_mode:
        raise DomainError(403, "Connection removal is unavailable in demo environments")
    kind, _, identity = key.partition(":")
    # Every later evidence write queues behind a request that waits for this
    # lock, so the wait is bounded: while a collection is storing evidence the
    # removal is refused and nothing waits behind it for longer.
    with bounded_lock_wait(
        db,
        busy=DomainError(
            409,
            "Evidence is being stored at the moment. Try the removal again shortly.",
            headers={"Retry-After": str(LOCK_WAIT_SECONDS)},
        ),
    ):
        db.execute(text("SELECT pg_advisory_xact_lock(1262830926)"))
    # Serialize against collector scheduling/edits and already-running backfill batches.
    if kind == "api":
        db.query(IntegrationConnection).filter_by(id=identity).with_for_update().all()
        children = (
            db.query(IntegrationCollector)
            .filter_by(connection_id=identity)
            .with_for_update()
            .all()
        )
        db.query(IntegrationRun).filter(
            (IntegrationRun.connection_id == identity)
            | IntegrationRun.collector_id.in_([c.id for c in children])
        ).with_for_update().all()
    elif kind == "collector":
        db.query(IntegrationCollector).filter_by(id=identity).with_for_update().all()
        db.query(IntegrationRun).filter_by(
            collector_id=identity
        ).with_for_update().all()
    db.query(RuleBackfillJob).filter(
        RuleBackfillJob.status.in_(["queued", "running"])
    ).with_for_update().all()
    db.query(ManagedConfiguration).filter(
        ManagedConfiguration.name.in_(["rules", identity])
    ).order_by(ManagedConfiguration.name).with_for_update().all()
    plan = _connection_plan(key, db)
    if plan["blocked"]:
        raise DomainError(409, plan["blocked"])
    if plan["fingerprint"] != payload.fingerprint:
        raise DomainError(
            409, "Connection or evidence changed. Review a fresh deletion preview."
        )
    ids = {r["id"] for r in plan["definitions"]}
    db.query(RuleBackfillJob).filter(
        RuleBackfillJob.rule_id.in_(ids),
        RuleBackfillJob.status.in_(["queued", "running"]),
    ).update({"status": "cancelled"}, synchronize_session=False)

    def save_document(name, document):
        row = db.get(ManagedConfiguration, name)
        if row is None:
            row = ManagedConfiguration(
                name=name, document=document, version=1, updated_by=user.id
            )
            db.add(row)
        else:
            row.document = document
            row.version += 1
            row.updated_by = user.id
        db.add(
            ManagedConfigurationRevision(
                name=name,
                version=row.version,
                document=deepcopy(document),
                updated_by=user.id,
            )
        )

    save_document(
        "rules", {"rules": [r for r in _normalized_rules(db) if r["id"] not in ids]}
    )
    if kind == "builtin":
        document = deepcopy(_connector_document(identity, db))
        for section in COLLECTION_SECTIONS:
            if section in document:
                document[section] = {} if isinstance(document[section], dict) else []
        save_document(identity, document)
    elif kind == "collector":
        db.query(IntegrationRun).filter_by(collector_id=identity).delete(
            synchronize_session=False
        )
        db.query(IntegrationRevision).filter_by(collector_id=identity).delete(
            synchronize_session=False
        )
        db.query(IntegrationCollector).filter_by(id=identity).delete(
            synchronize_session=False
        )
    else:
        children = plan["collector_ids"]
        db.query(IntegrationRun).filter(
            (IntegrationRun.connection_id == identity)
            | IntegrationRun.collector_id.in_(children)
        ).delete(synchronize_session=False)
        db.query(IntegrationRevision).filter(
            (IntegrationRevision.connection_id == identity)
            | IntegrationRevision.collector_id.in_(children)
        ).delete(synchronize_session=False)
        db.query(IntegrationCollector).filter(
            IntegrationCollector.id.in_(children)
        ).delete(synchronize_session=False)
        db.query(IntegrationConnection).filter_by(id=identity).delete(
            synchronize_session=False
        )
    deleted = (
        db.query(Mapping)
        .filter(
            Mapping.method == "rule",
            Mapping.event_id.in_(
                db.query(Event.id).filter(Event.source.in_(plan["sources"]))
            ),
        )
        .delete(synchronize_session=False)
    )
    db.flush()
    rebuild_framework_event_stats(db, clear_cache=False)
    db.commit()
    clear_stats_caches()
    return {
        "deleted_definitions": len(ids),
        "deleted_automatic_mappings": deleted,
        "retained_evidence": True,
    }


class SourcePauseInput(BaseModel):
    paused: bool


def set_source_ingestion_state(
    *, source: str, payload: SourcePauseInput, db: Session, user
):

    if source not in pausable_sources():
        raise DomainError(404, "Unknown ingestion source type")
    values = dict(
        source=source,
        paused=payload.paused,
        updated_at=datetime.now(timezone.utc).replace(tzinfo=None),
        updated_by=user.username,
    )
    db.execute(
        insert(SourceIngestionState)
        .values(**values)
        .on_conflict_do_update(
            index_elements=["source"],
            set_={key: value for key, value in values.items() if key != "source"},
        )
    )
    db.commit()
    return {"source": source, "paused": payload.paused}
