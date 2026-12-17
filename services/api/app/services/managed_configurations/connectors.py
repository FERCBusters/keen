"""Connector documents: checking a document and each collection it lists,
reading and replacing a document, and the adapter settings."""

from __future__ import annotations

from copy import deepcopy
from typing import Any
from urllib.parse import urlparse

from mosp.security.redaction import redact_url
from mosp.security.regex import scan_pattern, validate_pattern
from mosp.services.errors import DomainError
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.managed_configuration import read_stored_configurations
from app.ingest import registry
from app.ingest.bookstack import book_scope
from app.ingest.elasticsearch import (
    ElasticsearchInputError,
    validate_config,
    validate_input,
)
from app.ingest.webhooks import PROVIDER_NAME, PROVIDER_NAME_HELP
from app.mapping.collector import collector_id
from app.services.managed_configurations.store import (
    COLLECTION_SECTIONS,
    _connector_document,
    _normalized_rules,
    _safe_document,
    _save,
    _version,
    connectors,
)


class DocumentInput(BaseModel):
    version: int
    document: dict[str, Any]


class AdapterSettingsInput(BaseModel):
    version: int
    settings: dict[str, Any]


def get_adapter_settings(*, adapter: str, db: Session):
    if adapter not in connectors():
        raise DomainError(404, "Unknown adapter")
    doc = _connector_document(adapter, db)
    _safe_document(doc)
    return {
        "version": _version(db, adapter),
        "settings": {k: v for k, v in doc.items() if k not in COLLECTION_SECTIONS},
    }


def put_adapter_settings(
    *, adapter: str, payload: AdapterSettingsInput, user, db: Session
):
    if adapter not in connectors():
        raise DomainError(404, "Unknown adapter")
    if COLLECTION_SECTIONS.intersection(payload.settings):
        raise DomainError(400, "Edit collection items in evidence definitions")
    _safe_document(payload.settings)
    doc = deepcopy(_connector_document(adapter, db))
    for key in list(doc):
        if key not in COLLECTION_SECTIONS:
            del doc[key]
    doc.update(payload.settings)
    _validate_connector(adapter, doc)
    return _save(db, adapter, doc, payload.version, user)


def _validate_connector(name: str, document: dict):
    if settings.demo_mode and name == "rss":
        raise DomainError(
            403, "The public mig5 RSS preset is fixed in demo environments."
        )
    _safe_document(document)
    check = connectors()[name].validate_config
    if check is not None:
        try:
            check(document)
        except ValueError as exc:
            raise DomainError(400, str(exc)) from None
    key = connectors()[name].section
    rows = document.get(key, {} if name == "webhooks" else [])
    if name == "webhooks":
        if not isinstance(rows, dict) or any(
            not isinstance(v, dict) for v in rows.values()
        ):
            raise DomainError(
                400, "providers must be an object of named provider settings"
            )
        # Provider names become webhook paths and source names in every editor.
        for provider, entry in rows.items():
            _validate_collection_entry(name, "providers", entry, str(provider))
    elif (
        not isinstance(rows, list)
        or len(rows) > 500
        or any(not isinstance(v, dict) for v in rows)
    ):
        raise DomainError(400, f"{key} must be a list of up to 500 objects")
    id_fields = {
        "jenkins": "name",
        "elasticsearch": "name",
        "loki": "name",
        "rss": "url",
        "github": "org",
        "forgejo": "url",
        "gitea": "url",
        "gitlab": "group",
        "cloudwatch_logs": "name",
        "google_workspace": "name",
    }
    identity = id_fields.get(name)
    if identity:
        keys = [str(item.get(identity) or "").strip() for item in rows]
        if any(not value for value in keys) or len(set(keys)) != len(keys):
            raise DomainError(400, f"Every {name} entry needs a distinct {identity}")
    if name in ("forgejo", "gitea", "gitlab"):
        product = {"forgejo": "Forgejo", "gitea": "Gitea", "gitlab": "GitLab"}[name]
        for section, field in (
            (("groups", "group"), ("users", "user"))
            if name == "gitlab"
            else (("organizations", "org"), ("users", "user"))
        ):
            entries = document.get(section, [])
            if not isinstance(entries, list) or len(entries) > 500:
                raise DomainError(
                    400, f"{section} must be a list of up to 500 accounts"
                )
            names = []
            for entry in entries:
                value = entry.get(field) if isinstance(entry, dict) else None
                if (
                    not isinstance(value, str)
                    or not scan_pattern(
                        r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*+"
                        if name == "gitlab" and section == "groups"
                        else r"[A-Za-z0-9_.-]{1,100}"
                    ).fullmatch(value)
                    or value in (".", "..")
                ):
                    raise DomainError(
                        400, f"Enter a valid {product} {field} account name"
                    )
                names.append(value.lower())
            if len(set(names)) != len(names):
                raise DomainError(400, f"Duplicate {product} {section}")
    if name == "rss":
        for feed in rows:
            address = urlparse(str(feed.get("url") or ""))
            if address.scheme != "https" or not address.hostname:
                raise DomainError(400, "RSS feeds require an HTTPS URL")
            if feed.get("verify_tls") is False:
                raise DomainError(400, "TLS verification cannot be disabled")
            if feed.get("auth") or feed.get("headers"):
                raise DomainError(
                    400,
                    "RSS credentials and custom headers require administrator review outside the web editor",
                )
    if name == "elasticsearch":
        try:
            validate_config(document)
        except ElasticsearchInputError as exc:
            raise DomainError(400, str(exc)) from None
    if name == "loki":
        for query in rows:
            if not query.get("name") or not query.get("logql"):
                raise DomainError(400, "Each Loki query needs a name and LogQL")
    if name == "jenkins" and any(
        not scan_pattern(r"[A-Za-z0-9_. -]{1,128}").fullmatch(j["name"]) for j in rows
    ):
        raise DomainError(400, "Jenkins job names must be simple top-level names")
    if name == "bookstack":
        try:
            book_scope(document)
        except ValueError as exc:
            raise DomainError(400, str(exc)) from None
        selected = document.get("selected_pages", [])
        if (
            not isinstance(selected, list)
            or len(selected) > 500
            or any(not isinstance(page, dict) for page in selected)
        ):
            raise DomainError(
                400, "BookStack selected pages must be a list of up to 500 pages"
            )
        page_ids = [page.get("id") for page in selected]
        if any(
            not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0
            for pid in page_ids
        ) or len(set(page_ids)) != len(page_ids):
            raise DomainError(400, "BookStack pages need distinct positive IDs")
        for mapping in rows:
            match = mapping.get("match", {})
            if not isinstance(match, dict):
                raise DomainError(400, "BookStack page match must be an object")
            for key in ("title_regex", "slug_regex"):
                if match.get(key):
                    _validate_regex(match[key], key)

    for section in COLLECTION_SECTIONS:
        if not _editable_collector(name, section) or section == "providers":
            continue
        entries = document.get(section, [])
        if (
            not isinstance(entries, list)
            or len(entries) > 500
            or any(not isinstance(row, dict) for row in entries)
        ):
            raise DomainError(400, f"{section} must be a list of up to 500 objects")
        identities = [_collector_key(name, section, entry) for entry in entries]
        if any(not key for key in identities) or len(identities) != len(
            set(identities)
        ):
            raise DomainError(400, f"{section} needs distinct nonempty identities")
        for entry, key in zip(entries, identities):
            _validate_collection_entry(name, section, entry, key)


def list_configurations(*, db: Session):
    read_stored_configurations(db, connectors())
    return {
        "items": [
            {
                "name": n,
                "section": spec.section,
                "key": spec.id_field,
                "streams": list(spec.streams),
                "version": _version(db, n),
            }
            for n, spec in connectors().items()
        ]
    }


def get_configuration(*, name: str, db: Session):
    if name not in connectors():
        raise DomainError(404, "Unknown connector")
    document = _connector_document(name, db)
    _safe_document(document)
    if name == "rss" and any(
        feed.get("headers") or feed.get("auth")
        for feed in document.get("feeds", [])
        if isinstance(feed, dict)
    ):
        raise DomainError(
            409,
            "This RSS configuration contains headers or credentials. Move them out of YAML before editing it in the web UI.",
        )
    return {
        "name": name,
        "version": _version(db, name),
        "document": document,
        "origin": "database" if _version(db, name) else "shipped YAML",
    }


def put_configuration(*, name: str, payload: DocumentInput, user, db: Session):
    if name not in connectors():
        raise DomainError(404, "Unknown connector")
    _validate_connector(name, payload.document)
    _check_linked_collectors(name, payload.document, db)
    return _save(db, name, payload.document, payload.version, user)


def _collector_key(
    adapter: str, section: str, entry: dict, provider: str | None = None
) -> str:
    if adapter == "webhooks":
        return str(provider or "").strip()
    if adapter == "gitlab" and section in ("groups", "users"):
        return str(entry.get("group" if section == "groups" else "user") or "").strip()
    if adapter in ("forgejo", "gitea") and section in ("organizations", "users"):
        return str(
            entry.get("org" if section == "organizations" else "user") or ""
        ).strip()
    if adapter == "github" and section == "repos":
        return f"{entry.get('owner', '')}/{entry.get('repo', '')}"
    if adapter == "bookstack" and section == "selected_pages":
        return str(entry.get("id") or "")
    declared = registry.find(adapter)
    field = declared.key_field if declared else None
    if adapter == "github" and section == "feeds":
        field = "url"
    return str(entry.get(field) or "").strip() if field else ""


def _editable_collector(adapter: str, section: str) -> bool:
    declared = connectors().get(adapter)
    return declared is not None and section in declared.definition_sections


def _check_linked_collectors(adapter: str, document: dict, db: Session):
    """Keep advanced edits from silently orphaning published definitions."""
    linked = {rule.get("when", {}).get("collector") for rule in _normalized_rules(db)}
    for section in (
        "jobs",
        "queries",
        "feeds",
        "organizations",
        "users",
        "groups",
        "repos",
        "projects",
        "streams",
        "providers",
        "selected_pages",
    ):
        if not _editable_collector(adapter, section):
            continue
        old = _connector_document(adapter, db).get(
            section, {} if adapter == "webhooks" else []
        )
        new = document.get(section, {} if adapter == "webhooks" else [])

        def ids(rows):
            iterator = (
                rows.items() if adapter == "webhooks" else ((None, row) for row in rows)
            )
            return {
                collector_id(
                    adapter, section, _collector_key(adapter, section, row, provider)
                )
                for provider, row in iterator
            }

        if ids(old) & linked - ids(new):
            raise DomainError(
                409,
                "A collection item has framework mappings. Remove those rules before deleting or renaming it.",
            )


def _validate_collection_entry(adapter: str, section: str, entry: dict, key: str):
    if adapter == "elasticsearch":
        try:
            validate_input(entry)
        except ElasticsearchInputError as exc:
            raise DomainError(400, str(exc)) from None
    """Reject entries that cannot be ingested even if the generic JSON is valid."""
    if adapter == "riskledger":
        from app.ingest.riskledger import RiskLedgerError, validate_config

        try:
            validate_config({"organizations": [entry]})
        except RiskLedgerError as exc:
            raise DomainError(400, str(exc)) from None
    if adapter == "webhooks" and not PROVIDER_NAME.fullmatch(key):
        raise DomainError(400, PROVIDER_NAME_HELP)
    if section == "feeds":
        url = urlparse(key)
        if url.scheme != "https" or not url.hostname or url.username or url.password:
            raise DomainError(
                400, "Feed URLs must be HTTPS without embedded credentials"
            )
        if redact_url(key) != key:
            raise DomainError(
                400,
                "Feed URLs containing credentials cannot be linked to evidence definitions",
            )
    if adapter == "github" and section in ("organizations", "repos"):
        parts = [key] if section == "organizations" else key.split("/")
        if len(parts) != (1 if section == "organizations" else 2) or any(
            not scan_pattern(r"[A-Za-z0-9_.-]{1,100}").fullmatch(part) for part in parts
        ):
            raise DomainError(
                400, "Give a valid GitHub organisation or owner/repository name"
            )
    if adapter == "taiga":
        try:
            if int(key) <= 0:
                raise ValueError
        except ValueError as exc:
            raise DomainError(
                400, "Taiga project ID must be a positive integer"
            ) from exc
    if adapter == "bookstack":
        if (
            not isinstance(entry.get("id"), int)
            or isinstance(entry.get("id"), bool)
            or entry["id"] <= 0
        ):
            raise DomainError(400, "Select a BookStack page from the catalogue")
        if entry.get("book_id") is not None and (
            not isinstance(entry["book_id"], int) or entry["book_id"] <= 0
        ):
            raise DomainError(400, "BookStack book ID must be a positive integer")
    if adapter == "google_workspace" and not entry.get("application"):
        raise DomainError(400, "Choose a Google Workspace application for this stream")
    if adapter in ("loki", "cloudwatch_logs"):
        if adapter == "loki" and not entry.get("logql"):
            raise DomainError(400, "Enter a LogQL query")
        if adapter == "cloudwatch_logs" and not entry.get("log_group"):
            raise DomainError(400, "Enter the CloudWatch log group")
        event_defaults = entry.get("event") or {}
        if not isinstance(event_defaults, dict):
            raise DomainError(400, "Event fields must be an object")
        if event_defaults.get("source") not in (None, adapter):
            raise DomainError(400, "The event source must match its adapter")


def _validate_regex(pattern: str, key: str):
    try:
        validate_pattern(pattern)
    except ValueError as exc:
        raise DomainError(400, f"{key}: {exc}") from exc
