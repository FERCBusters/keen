"""How managed configuration documents are stored: each connector's
document and version, saving a new revision, the rules document in its
one shape, and every credential withheld from what is shown."""

from __future__ import annotations

import json
from copy import deepcopy
from functools import lru_cache
from typing import Any

from mosp.services.concurrency import require_version, stale
from mosp.services.errors import DomainError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.managed_configuration import load_document, stored_configuration
from app.db.models import ManagedConfiguration, ManagedConfigurationRevision
from app.ingest import registry
from app.mapping.rules import _as_rule_entries, parse_rules


def connectors() -> dict[str, registry.Source]:
    """The source types with a configuration document, by name."""
    return {source.name: source for source in registry.configured()}


COLLECTION_SECTIONS = {
    "jobs",
    "queries",
    "feeds",
    "organizations",
    "repos",
    "orgs",
    "users",
    "groups",
    "projects",
    "streams",
    "providers",
    "selected_pages",
    "capture_pages",
    "page_mappings",
    "pages",
}
# Common credential names, and every credential field a source connection reads.
# Collectors take credentials from the environment or a connection's encrypted
# store, so these names never belong in editable collection documents.
_CREDENTIAL_WORDS = (
    "password",
    "passwd",
    "passphrase",
    "token",
    "bearer",
    "api_key",
    "apikey",
    "access_key",
    "secret_key",
    "subscription_key",
    "functions_key",
    "authorization",
    "credentials",
    "signature",
    "client_secret",
    "cookie",
    "private_key",
    "secret",
)


@lru_cache(maxsize=1)
def secret_keys() -> frozenset[str]:
    """Names that hold a credential: the common words and every source's secret fields."""
    return frozenset(
        {
            *_CREDENTIAL_WORDS,
            *(name for source in registry.sources() for name in source.secret_fields),
        }
    )


# Credential names that qualify a credential word, as header and field names
# such as X-Api-Key, Private-Token, X-Auth-Token, Proxy-Authorization,
# Ocp-Apim-Subscription-Key and X-Functions-Key do.
SECRET_SUFFIXES = tuple("_" + word for word in _CREDENTIAL_WORDS)
# Shown in place of a value that listings withhold.
WITHHELD = "[withheld]"


def credential_name(key: Any) -> bool:
    """Whether a configuration or header name holds a credential."""
    name = str(key).lower().replace("-", "_")
    return name in secret_keys() or name.endswith(SECRET_SUFFIXES)


def withheld_inputs(source: str, section: str, entry: Any) -> Any:
    """A collection entry as administrators see it, with credentials withheld.

    Values under credential names are withheld, and so are every RSS feed's
    custom headers and feed credentials whatever their names, which the
    configuration editor also refuses to show. Collection uses the stored
    entry; only listings use this copy.
    """

    def withhold(value: Any) -> Any:
        if isinstance(value, dict):
            return {key: WITHHELD for key in value}
        return WITHHELD

    def walk(value: Any) -> Any:
        if isinstance(value, dict):
            return {
                key: WITHHELD if credential_name(key) else walk(child)
                for key, child in value.items()
            }
        if isinstance(value, list):
            return [walk(child) for child in value]
        return value

    shown = walk(entry)
    if source == "rss" and section == "feeds" and isinstance(entry, dict):
        for key in ("headers", "auth"):
            if entry.get(key):
                shown[key] = withhold(entry[key])
    return shown


def _safe_document(document: dict[str, Any]):
    if len(json.dumps(document, ensure_ascii=False)) > 2_000_000:
        raise DomainError(400, "Configuration exceeds 2 MB")

    def walk(value: Any, path: str = ""):
        if isinstance(value, dict):
            for key, child in value.items():
                key = str(key)
                if credential_name(key):
                    raise DomainError(
                        400,
                        f"Move credential {path + key} into a server environment variable",
                    )
                walk(child, path + key + ".")
        elif isinstance(value, list):
            for child in value:
                walk(child, path)

    walk(document)


def _connector_document(name: str, db: Session) -> dict:
    return load_document(name, connectors()[name].config_path, db=db)


def _version(db: Session, name: str) -> int:
    row = stored_configuration(db, name)
    return row.version if row else 0


def _save(db: Session, name: str, document: dict, version: int, user: Any):
    row = (
        db.query(ManagedConfiguration)
        .filter_by(name=name)
        .with_for_update()
        .one_or_none()
    )
    require_version(row.version if row else 0, version, "configuration")
    if row is None:
        row = ManagedConfiguration(
            name=name, document=document, version=1, updated_by=user.id
        )
        db.add(row)
    else:
        row.version += 1
        row.document = document
        row.updated_by = user.id
    db.add(
        ManagedConfigurationRevision(
            name=name,
            version=row.version,
            document=deepcopy(document),
            updated_by=user.id,
        )
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise stale("configuration") from exc
    return {"version": row.version, "document": document}


def _normalized_rules(db: Session) -> list[dict]:
    return _normalize_rule_document(load_document("rules", settings.rules_path, db=db))


def _normalize_rule_document(raw: dict) -> list[dict]:
    out = []
    for hint, item in _as_rule_entries(raw):
        # A single rule under its inherited framework is parsed exactly as it
        # would be during ingestion, including multi-framework map_to forms.
        parsed = parse_rules({"framework": hint, "rules": [{**item, "enabled": True}]})
        if not parsed:
            continue
        rule = parsed[0]
        out.append(
            {
                "id": rule.id,
                "description": item.get("description") or "",
                "when": {k: v for k, v in vars(rule.when).items() if v is not None},
                "map_to": [
                    {
                        "framework": t.framework_slug,
                        "ref": t.ref,
                        **({"kind": t.kind} if t.kind else {}),
                    }
                    for t in rule.targets
                ],
                "confidence": rule.confidence,
                "enabled": item.get("enabled") is not False,
            }
        )
    return out
