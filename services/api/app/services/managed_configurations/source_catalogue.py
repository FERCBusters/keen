"""The source catalogue: every kind of source, what it reads and how it is
set up, and the BookStack books and chapters a definition can name."""

from __future__ import annotations

from contextlib import AbstractContextManager, nullcontext
from typing import Any

import httpx2 as httpx
from mosp.core.datetime_utils import iso_or_none
from mosp.services.errors import DomainError
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.managed_configuration import read_stored_configurations
from app.core.source_meta import get_source_meta
from app.db.models import (
    CloudPostureScope,
    Event,
    IntegrationCollector,
    KeenAgent,
    SourceIngestionState,
)
from app.ingest import bookstack, registry
from app.ingest import connections as ingest_connections
from app.ingest.cloud import providers as cloud_providers
from app.services.ingestion_pause import pausable_sources
from app.services.managed_configurations.evidence_definitions import (
    get_evidence_definitions,
)
from app.services.managed_configurations.store import _version, connectors
from app.services.rule_sources import reads_source


def _reads_type(rule: dict, name: str) -> bool:
    """Whether a rule reads events of a source type, by name or by its pattern."""
    when = rule.get("when") or {}
    source = str(when.get("source") or "")
    if source:
        return source.split(":")[0] == name
    return bool(when.get("source_regex")) and reads_source(when, name)


def source_catalogue(*, db: Session):
    """Show supported adapters, collection setup and observed evidence."""
    read_stored_configurations(db, [*connectors(), "imap", "rules"])
    definition_data = get_evidence_definitions(db=db)
    collectors = definition_data["collectors"]
    rules = definition_data["rules"]
    observed = {
        key: (int(count), iso_or_none(last))
        for key, count, last in db.query(
            Event.source, func.count(Event.id), func.max(Event.timestamp)
        )
        .group_by(Event.source)
        .all()
    }
    items: list[dict[str, Any]] = []
    for name in [*connectors(), "imap"]:
        # A demonstration installation withholds the sources it does not offer.
        declared = registry.get(name)
        enabled = declared.enabled
        count = sum(1 for item in collectors if item["adapter"] == name)
        matching_rules = sum(1 for rule in rules if _reads_type(rule, name))
        sources = [
            (src, n, at)
            for src, (n, at) in observed.items()
            if src == name or name == "webhooks" and src.startswith("webhook:")
        ]
        events = sum(n for _, n, _ in sources)
        last_seen = max((at for _, _, at in sources if at), default=None)
        items.append(
            {
                "adapter": name,
                "enabled": enabled,
                "collection_items": count,
                "definitions": matching_rules,
                "observed_events": events,
                "last_seen": last_seen,
                "managed_version": _version(db, name),
                # The streams an input may name, when the source offers a fixed set.
                "streams": list(declared.streams),
                "description": (
                    "Risk Ledger pulls supplier/risk snapshots and a discovered subset of framework controls. Assessment answers and evidence files are not exposed by its public API. See the Risk Ledger help chapter."
                    if name == "riskledger"
                    else "Use the evidence definition wizard to choose inputs and map matched events. Each connection holds its endpoint, credentials and inputs. Source type enablement is configured in Docker."
                ),
            }
        )

    agents_count = db.query(KeenAgent).filter(KeenAgent.enabled.is_(True)).count()
    agent_events, agent_last = observed.get("keen-agent", (0, None))
    items.append(
        {
            "adapter": "keen-agent",
            "enabled": not settings.demo_mode,
            "collection_items": agents_count,
            "definitions": sum(1 for r in rules if _reads_type(r, "keen-agent")),
            "observed_events": agent_events,
            "last_seen": agent_last,
            "managed_version": 0,
            "description": "Register scoped identities under Admin → Keen Agents.",
        }
    )

    pausable = pausable_sources()

    scopes = dict(
        db.query(CloudPostureScope.provider, func.count(CloudPostureScope.id))
        .group_by(CloudPostureScope.provider)
        .tuples()
        .all()
    )
    for provider in cloud_providers():
        if provider.key in connectors():
            continue  # Shown with the source's own collector.
        events, last_seen = observed.get(provider.key, (0, None))
        items.append(
            {
                "adapter": provider.key,
                "enabled": bool(getattr(settings, provider.setting, False)),
                "collection_items": int(scopes.get(provider.key, 0)),
                "definitions": sum(1 for r in rules if _reads_type(r, provider.key)),
                "observed_events": events,
                "last_seen": last_seen,
                "managed_version": 0,
                "description": (
                    f"{provider.label} cloud posture. Credentials and accounts are "
                    "set in the deployment environment; results show on the "
                    "vendor's page."
                ),
            }
        )

    custom_count = (
        db.query(IntegrationCollector)
        .filter(IntegrationCollector.enabled.is_(True))
        .count()
    )
    items.append(
        {
            "adapter": "api-ingesters",
            "label": "Custom API ingesters",
            "enabled": not settings.demo_mode,
            "mapping_source": False,
            "collection_items": custom_count,
            "definitions": 0,
            "observed_events": sum(
                n for src, (n, _) in observed.items() if src.startswith("integration:")
            ),
            "last_seen": None,
            "managed_version": 0,
            "description": "Custom API ingesters configured in the API Ingester builder.",
        }
    )
    states = {row.source: row for row in db.query(SourceIngestionState).all()}
    for item in items:
        # The name people know a source by: its ui_name where one is set.
        item.setdefault("label", get_source_meta(item["adapter"]).label)
        state = states.get(item["adapter"])
        item["paused"] = bool(state and state.paused)
        item["can_pause"] = item["adapter"] in pausable
        item["pause_updated_by"] = state.updated_by if state else None
        item["pause_updated_at"] = state.updated_at.isoformat() if state else None
    return {"items": items, "warnings": definition_data["warnings"]}


def bookstack_catalog(
    *,
    kind: str = "books",
    book_id: int | None = None,
    offset: int = 0,
    connection_id: str | None = None,
    db: Session,
):
    """Small, metadata-only BookStack pages; credentials remain on the server."""
    if not settings.bookstack_enabled:
        raise DomainError(409, "BookStack ingestion is disabled")
    if kind not in ("books", "chapters", "pages"):
        raise DomainError(400, "Choose books, chapters or pages")
    if kind != "books" and (book_id is None or book_id <= 0):
        raise DomainError(400, "Select a book first")
    if offset < 0 or offset > 100_000:
        raise DomainError(400, "Invalid catalogue offset")

    scope: AbstractContextManager[object] = nullcontext()
    if connection_id:
        connection = next(
            (
                c
                for c in ingest_connections.connections(db, "bookstack")
                if c.id == connection_id
            ),
            None,
        )
        if connection is None:
            raise DomainError(404, "Connection not found")
        scope = ingest_connections.connection_scope(
            ingest_connections.resolve(connection)
        )
    db.commit()  # No database transaction spans the remote wait.
    try:
        with scope, bookstack._client() as client:
            params = {"count": 100, "offset": offset}
            if book_id is not None and kind != "books":
                params["filter[book_id]"] = book_id
            response = client.get(f"/api/{kind}", params=params)
            response.raise_for_status()
            body = response.json()
    except (ValueError, httpx.HTTPError) as exc:
        raise DomainError(
            502,
            "BookStack catalogue is unavailable; check the configured backend URL and API credentials",
        ) from exc
    if not isinstance(body, dict) or not isinstance(body.get("data"), list):
        raise DomainError(502, "BookStack returned an unexpected catalogue response")
    items = []
    for value in body["data"][:100]:
        if not isinstance(value, dict) or not isinstance(value.get("id"), int):
            continue
        if (
            book_id is not None
            and kind != "books"
            and isinstance(value.get("book_id"), int)
            and value["book_id"] != book_id
        ):
            continue
        items.append(
            {
                "id": value["id"],
                "name": str(value.get("name") or "")[:250],
                "slug": str(value.get("slug") or "")[:250],
                "book_id": value.get("book_id")
                if isinstance(value.get("book_id"), int)
                else book_id,
                "chapter_id": value.get("chapter_id")
                if isinstance(value.get("chapter_id"), int)
                else None,
            }
        )
    total = body.get("total")
    more = (isinstance(total, int) and offset + len(body["data"]) < total) or (
        not isinstance(total, int) and len(body["data"]) >= 100
    )
    return {"items": items, "next_offset": offset + len(body["data"]) if more else None}
