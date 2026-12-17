"""Evidence definitions: each source's collections with the rules that map
them, saved as one change, and the controls suggested for one."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from mosp.security.redaction import redact_url
from mosp.services.concurrency import require_version, stale
from mosp.services.errors import DomainError
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.managed_configuration import read_stored_configurations
from app.db.models import (
    ControlItem,
    ManagedConfiguration,
    ManagedConfigurationRevision,
    SourceConnection,
)
from app.ingest import connections as ingest_connections
from app.mapping.collector import collector_id
from app.services.control_suggestions import rank_controls
from app.services.managed_configurations.connectors import (
    _collector_key,
    _editable_collector,
    _validate_collection_entry,
    _validate_connector,
)
from app.services.managed_configurations.rules import (
    _queue_rule_backfill,
    _validate_rule,
)
from app.services.managed_configurations.store import (
    _connector_document,
    _normalized_rules,
    _safe_document,
    _save,
    _version,
    connectors,
    withheld_inputs,
)


class EvidenceDefinitionInput(BaseModel):
    connection_id: str | None = None
    adapter: str
    section: str
    entry_key: str | None = None
    entry: dict[str, Any]
    rule: dict[str, Any]
    connector_version: int
    rules_version: int
    apply_existing: bool = True


class ControlSuggestionInput(BaseModel):
    framework: str = Field(min_length=1, max_length=64)
    description: str = Field(min_length=1, max_length=4000)
    sample_summary: str = Field(default="", max_length=4000)


def suggest_controls(*, payload: ControlSuggestionInput, db: Session):
    """Explainable catalogue and related-concept suggestions, for human review."""
    from app.services.frameworks import list_frameworks

    enabled = {item["slug"] for item in list_frameworks(db=db)["items"]}
    if payload.framework not in enabled:
        raise DomainError(400, "Choose an enabled framework for control suggestions")
    candidates = (
        db.query(ControlItem)
        .filter(
            ControlItem.framework_slug == payload.framework,
            ControlItem.in_scope.is_(True),
        )
        .order_by(ControlItem.ref, ControlItem.id)
        .limit(5000)
        .all()
    )
    return {
        "items": rank_controls(
            candidates,
            description=payload.description,
            sample_summary=payload.sample_summary,
        ),
        "note": "Suggestions use catalogue text and related concepts. Review each control before mapping evidence.",
    }


def get_evidence_definitions(*, db: Session):
    """Show collection items alongside source-wide and item-specific definitions."""
    items = []
    warnings = []
    sections = {name: spec.definition_sections for name, spec in connectors().items()}
    read_stored_configurations(db, [*sections, "rules"])
    for adapter, groups in sections.items():
        doc = _connector_document(adapter, db)
        try:
            _safe_document(doc)
        except DomainError:
            warnings.append(
                f"{adapter} contains sensitive settings that require server administrator review"
            )
            continue
        for section in groups:
            entries = doc.get(section, {} if adapter == "webhooks" else [])
            for provider, entry in (
                entries.items()
                if adapter == "webhooks"
                else ((None, e) for e in entries)
            ):
                key = _collector_key(adapter, section, entry, provider)
                if key:
                    if section == "feeds" and redact_url(key) != key:
                        warnings.append(
                            f"{adapter} has a feed with a credential in its URL; edit it outside the evidence definition editor"
                        )
                        continue
                    items.append(
                        {
                            "adapter": adapter,
                            "section": section,
                            "key": key,
                            "collector": collector_id(adapter, section, key),
                            "entry": withheld_inputs(adapter, section, entry),
                            "version": _version(db, adapter),
                        }
                    )

    for connection in ingest_connections.connections(db):
        if connection.managed_by == "environment":
            continue
        for section in sections.get(connection.source, []):
            entries = connection.inputs.get(
                section, {} if connection.source == "webhooks" else []
            )
            for provider, entry in (
                entries.items()
                if isinstance(entries, dict)
                else ((None, e) for e in entries)
            ):
                key = _collector_key(connection.source, section, entry, provider)
                if key:
                    version = 0
                    if connection.managed_by == "database":
                        stored = db.get(SourceConnection, connection.id)
                        if stored is None:
                            continue  # Deleted since the connections were listed.
                        version = stored.version
                    items.append(
                        {
                            "adapter": connection.source,
                            "section": section,
                            "key": key,
                            "collector": collector_id(connection.source, section, key),
                            "entry": withheld_inputs(connection.source, section, entry),
                            "connection_id": connection.id,
                            "connection_name": connection.name,
                            "version": version,
                        }
                    )
    rules = _normalized_rules(db)
    return {
        "collectors": items,
        "rules": rules,
        "rules_version": _version(db, "rules"),
        "warnings": warnings,
    }


def save_evidence_definition(
    *, rule_id: str, payload: EvidenceDefinitionInput, user, db: Session
):
    """Publish a collection item and mapping rule in one database transaction."""
    adapter, section = payload.adapter, payload.section
    connection = None
    if payload.connection_id and payload.connection_id.startswith("file:"):
        managed = next(
            (
                c
                for c in ingest_connections.connections(None, adapter)
                if c.id == payload.connection_id
            ),
            None,
        )
        if not managed:
            raise DomainError(400, "Unknown deployment-managed connection")
        rule = deepcopy(payload.rule)
        when = rule.setdefault("when", {})
        when["source"] = adapter
        when["connection_id"] = managed.id
        if section != "source":
            key = _collector_key(adapter, section, payload.entry)
            # Only the rule is saved here; the entry, stored or as listed with
            # its credentials withheld, names the input.
            inputs = managed.inputs.get(section, [])
            if payload.entry not in inputs and payload.entry not in [
                withheld_inputs(adapter, section, entry) for entry in inputs
            ]:
                raise DomainError(
                    409, "Edit this input in the deployment connections file"
                )
            when["collector"] = collector_id(adapter, section, key)
        if rule.get("id") != rule_id:
            raise DomainError(400, "Rule ID does not match the URL")
        _validate_rule(rule, db)
        rules = _normalized_rules(db)
        rules = [r for r in rules if r["id"] != rule_id] + [rule]
        saved = _save(db, "rules", {"rules": rules}, payload.rules_version, user)
        return {
            "rules_version": saved["version"],
            "rule": rule,
            "backfill": _queue_rule_backfill(db, rule, saved["version"])
            if payload.apply_existing
            else None,
        }
    if (
        payload.connection_id
        and payload.connection_id.startswith("env:")
        and payload.connection_id != "env:" + adapter
    ):
        raise DomainError(400, "Connection does not belong to this source")
    if payload.connection_id and not payload.connection_id.startswith("env:"):
        connection = (
            db.query(SourceConnection)
            .filter_by(id=payload.connection_id)
            .with_for_update()
            .one_or_none()
        )
        if not connection or connection.source != adapter:
            raise DomainError(400, "Choose a connection belonging to this source")
        if section != "source":
            require_version(connection.version, payload.connector_version, "connection")
    if payload.connection_id:
        payload.rule.setdefault("when", {})["connection_id"] = payload.connection_id
    if section == "source":
        rule = deepcopy(payload.rule)
        if rule.get("id") != rule_id or not isinstance(rule.get("when"), dict):
            raise DomainError(400, "Rule identity is required")
        source = rule["when"].get("source")
        if (
            source != adapter
            and not (
                adapter == "webhooks"
                and isinstance(source, str)
                and source.startswith("webhook:")
            )
            or rule["when"].get("collector")
        ):
            raise DomainError(
                400, "Source-wide definition must use the selected source"
            )
        _validate_rule(rule, db)
        rules = _normalized_rules(db)
        if len({r["id"] for r in rules}) != len(rules):
            raise DomainError(409, "Existing rules have duplicate IDs")
        found = next((i for i, item in enumerate(rules) if item["id"] == rule_id), None)
        if found is None:
            rules.append(rule)
        else:
            rules[found] = rule
        saved = _save(db, "rules", {"rules": rules}, payload.rules_version, user)
        return {
            "rules_version": saved["version"],
            "rule": rule,
            "backfill": _queue_rule_backfill(db, rule, saved["version"])
            if payload.apply_existing
            else None,
        }
    if not _editable_collector(adapter, section):
        raise DomainError(
            400, "This adapter entry requires the advanced configuration editor"
        )
    key = _collector_key(
        adapter,
        section,
        payload.entry,
        payload.entry_key if adapter == "webhooks" else None,
    )
    if not key or len(key) > 512:
        raise DomainError(400, "Provide a stable name or URL for the collection item")
    _validate_collection_entry(adapter, section, payload.entry, key)
    if payload.entry_key is not None and payload.entry_key != key:
        raise DomainError(
            400,
            "Collection identity cannot be renamed; create a new definition instead",
        )
    rule = deepcopy(payload.rule)
    if rule.get("id") != rule_id:
        raise DomainError(400, "Rule ID does not match the URL")
    when = rule.setdefault("when", {})
    expected_source = f"webhook:{key}" if adapter == "webhooks" else adapter
    if when.get("source") not in (None, "", expected_source):
        raise DomainError(400, "Rule source must match the selected adapter")
    when["source"] = expected_source
    when["collector"] = collector_id(adapter, section, key)
    _validate_rule(rule, db)

    document = deepcopy(
        connection.inputs if connection else _connector_document(adapter, db)
    )
    rules = _normalized_rules(db)
    if len({r["id"] for r in rules}) != len(rules):
        raise DomainError(409, "Existing rules have duplicate IDs")
    entries = document.setdefault(section, {} if adapter == "webhooks" else [])
    if adapter == "webhooks":
        # A provider is named by its entry key, which every request carries.
        entries[key] = deepcopy(payload.entry)
    else:
        found = next(
            (
                i
                for i, item in enumerate(entries)
                if _collector_key(adapter, section, item) == key
            ),
            None,
        )
        if payload.entry_key is None and found is not None:
            raise DomainError(409, "Collection item already exists; reload and edit it")
        if payload.entry_key is not None and found is None:
            raise DomainError(409, "Collection item was removed; reload before saving")
        if found is None:
            entries.append(deepcopy(payload.entry))
        else:
            entries[found] = deepcopy(payload.entry)
    found_rule = next(
        (i for i, item in enumerate(rules) if item["id"] == rule_id), None
    )
    if found_rule is None:
        rules.append(rule)
    else:
        previous = rules[found_rule].get("when", {}).get("collector")
        if previous and previous != when["collector"]:
            raise DomainError(409, "Rule is linked to a different collection item")
        rules[found_rule] = rule
    _validate_connector(adapter, document)
    _safe_document({"rules": rules})

    # Lock in a consistent order, check both versions, then commit both revisions.
    # Readers never observe a partial definition.
    docs = {adapter: document, "rules": {"rules": rules}}
    expected = {adapter: payload.connector_version, "rules": payload.rules_version}
    if connection:
        connection.inputs = document
        connection.version += 1
        docs.pop(adapter)
    staged = {}
    for name in sorted(docs):
        row = (
            db.query(ManagedConfiguration)
            .filter_by(name=name)
            .with_for_update()
            .one_or_none()
        )
        try:
            require_version(
                row.version if row else 0, expected[name], f"{name} configuration"
            )
        except DomainError:
            # Leave nothing staged, the connection's inputs included.
            db.rollback()
            raise
        staged[name] = row
    for name in sorted(docs):
        row = staged[name]
        if row is None:
            row = ManagedConfiguration(
                name=name, document=docs[name], version=1, updated_by=user.id
            )
            db.add(row)
        else:
            row.version += 1
            row.document = docs[name]
            row.updated_by = user.id
        db.add(
            ManagedConfigurationRevision(
                name=name,
                version=row.version,
                document=deepcopy(docs[name]),
                updated_by=user.id,
            )
        )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise stale("configuration") from exc
    version = expected["rules"] + 1
    backfill = (
        _queue_rule_backfill(db, rule, version) if payload.apply_existing else None
    )
    return {
        "rules_version": version,
        "connector_version": expected[adapter] + 1,
        "rule": rule,
        "backfill": backfill,
    }
