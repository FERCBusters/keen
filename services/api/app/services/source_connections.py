"""Source connections application operations."""

from __future__ import annotations

import uuid
from urllib.parse import urlsplit

from cryptography.fernet import InvalidToken
from mosp.core.email_address import single_mailbox
from mosp.security.regex import scan_pattern
from mosp.services.concurrency import require_version
from mosp.services.errors import DomainError
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.core.source_meta import get_source_meta
from app.db.models import SourceConnection
from app.ingest import registry
from app.ingest.cloudflare import ACCOUNT_ID
from app.ingest.connections import connections, deployment_settings, run_lock
from app.ingest.imap_support.config import configuration
from app.ingest.imap_support.config import configuration as imap_configuration
from app.ingest.op_events import SERVERS
from app.ingest.webhooks import PROVIDER_NAME, PROVIDER_NAME_HELP
from app.integrations.errors import IntegrationError
from app.integrations.transport import decrypt, encrypt
from app.services.managed_configurations.connectors import _validate_connector
from app.services.managed_configurations.store import (
    WITHHELD,
    _safe_document,
    credential_name,
    withheld_inputs,
)


class ConnectionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str
    name: str = Field(min_length=1, max_length=128)
    enabled: bool = True
    configuration: dict[str, str] = Field(default_factory=dict)
    credentials: dict[str, str] = Field(default_factory=dict)
    clear_credentials: list[str] = Field(default_factory=list)
    inputs: dict = Field(default_factory=dict)
    version: int = 0


def shown_inputs(source, inputs):
    """A connection's inputs as listed, with credential values withheld."""

    def show(section, value):
        if credential_name(section):
            return WITHHELD
        if isinstance(value, list):
            return [withheld_inputs(source, section, entry) for entry in value]
        if isinstance(value, dict):
            # Named entries, such as webhook providers.
            return {
                name: withheld_inputs(source, section, entry)
                for name, entry in value.items()
            }
        return value

    return {section: show(section, value) for section, value in (inputs or {}).items()}


def view(row):
    return {
        k: getattr(row, k)
        for k in (
            "id",
            "source",
            "name",
            "enabled",
            "configuration",
            "version",
        )
    } | {
        "inputs": shown_inputs(row.source, row.inputs),
        "managed_by": "database",
        "has_credentials": bool(row.encrypted_credentials),
    }


def validate(payload):
    declared = registry.find(payload.source)
    if declared is None:
        raise DomainError(422, "Unknown source type")
    public, secret = set(declared.public_fields), set(declared.secret_fields)
    if (
        set(payload.configuration) - public
        or (set(payload.credentials) | set(payload.clear_credentials)) - secret
    ):
        raise DomainError(422, "Unsupported connection field")

    if payload.source == "imap":
        try:
            configuration(payload.configuration)
            password = payload.credentials.get("password", "")
            if len(password) > 4096 or any(
                ord(c) < 32 or ord(c) > 126 for c in password
            ):
                raise ValueError(
                    "IMAP password must use printable ASCII characters, up to 4096"
                )
            if payload.inputs:
                raise ValueError(
                    "IMAP uses one folder per connection; extra inputs are unsupported"
                )
        except ValueError as exc:
            raise DomainError(422, str(exc)) from None
    else:
        _validate_connector(payload.source, payload.inputs)
    _safe_document(payload.inputs)
    url = payload.configuration.get("base_url")
    for endpoint in (url, payload.configuration.get("identity_url")):
        if not endpoint:
            continue
        try:
            parsed = urlsplit(endpoint)
            valid = (
                parsed.scheme in ("http", "https")
                and parsed.hostname
                and not parsed.username
                and not parsed.password
                and not parsed.query
                and not parsed.fragment
            )
        except ValueError:
            # Unbalanced brackets, for one, are refused by the URL parser.
            valid = False
        if not valid:
            raise DomainError(
                422,
                "Use an endpoint URL without embedded credentials, query or fragment",
            )
    if payload.source == "elasticsearch" and (
        not url or urlsplit(url).scheme != "https"
    ):
        raise DomainError(422, "Elasticsearch requires an HTTPS endpoint")
    if payload.source == "op_events":
        # The token is sent to 1Password's own Events API servers alone.
        if (url or "").strip().rstrip("/") not in SERVERS:
            raise DomainError(
                422, "Choose a 1Password Events API server: " + ", ".join(SERVERS)
            )
    if payload.source == "bitwarden" and any(
        urlsplit(payload.configuration.get(name) or "").scheme != "https"
        for name in ("base_url", "identity_url")
    ):
        raise DomainError(422, "Bitwarden requires HTTPS API and identity URLs")
    if payload.source == "cloudflare":
        # The account ID is a segment of every request's path.
        account = payload.configuration.get("account_id")
        if account and not ACCOUNT_ID.fullmatch(account):
            raise DomainError(
                422,
                "Enter the Cloudflare account ID: 32 lowercase hexadecimal characters",
            )
    if payload.source == "mosyle":
        # The administrator Keen signs in to Mosyle as is one mailbox.
        email = payload.configuration.get("email")
        if email and single_mailbox(email) is None:
            raise DomainError(
                422, "Enter the email address of one Mosyle administrator"
            )
    if payload.configuration.get("auth_mode", "token") not in (
        "",
        "token",
        "bearer",
        "basic",
        "query",
        "cookie",
        "none",
    ):
        raise DomainError(422, "Choose a supported authentication mode")
    for key in ("header_name", "secret_header"):
        value = payload.configuration.get(key)
        if value and not scan_pattern(r"[A-Za-z0-9-]{1,128}").fullmatch(value):
            raise DomainError(422, "Enter a valid HTTP header name")
    if payload.source == "webhooks" and not PROVIDER_NAME.fullmatch(
        payload.configuration.get("provider", "")
    ):
        raise DomainError(422, PROVIDER_NAME_HELP)
    if not payload.name.strip():
        raise DomainError(422, "A connection name is required")


def listing(*, db):
    rows = db.scalars(
        select(SourceConnection).order_by(
            SourceConnection.source, SourceConnection.name
        )
    ).all()
    managed = [
        {
            "id": c.id,
            "source": c.source,
            "name": c.name,
            "enabled": c.enabled,
            "configuration": c.configuration,
            "inputs": shown_inputs(c.source, c.inputs),
            "version": 0,
            "managed_by": c.managed_by,
            "has_credentials": bool(c.credential_references),
        }
        for c in connections(None)
        if c.managed_by == "file"
    ]
    return {
        "connections": [view(row) for row in rows] + managed,
        "types": [
            {
                "source": s,
                "label": get_source_meta(s).label,
                "enabled": bool(getattr(deployment_settings, s + "_enabled", False))
                and not (s == "imap" and deployment_settings.demo_mode),
                "fields": list(declared.public_fields),
                "credential_fields": list(declared.secret_fields),
            }
            for s, declared in ((d.name, d) for d in registry.sources())
        ],
    }


def create(*, payload: ConnectionInput, db):
    validate(payload)
    row = SourceConnection(id=str(uuid.uuid4()), source=payload.source)
    return save(row, payload, db)


# Fields that decide where, or how, stored credentials are presented upstream.
DESTINATION_FIELDS = ("base_url", "identity_url", "auth_mode", "header_name")


def _destination(configuration, source=None):
    values = dict(configuration or {})
    if source == "imap":
        # Use exactly the account identity sent on the wire. Whitespace and a
        # trailing slash are significant inside a quoted IMAP username.
        parsed = imap_configuration(values)
        return parsed["host"], parsed["port"], parsed["username"]
    values["auth_mode"] = values.get("auth_mode") or "token"  # blank means token
    return tuple(
        str(values.get(name) or "").strip().rstrip("/") for name in DESTINATION_FIELDS
    )


def save(row, payload, db):
    try:
        secret = decrypt(row.encrypted_credentials)
    except (IntegrationError, InvalidToken):
        raise DomainError(
            503,
            "Check KEEN_INTEGRATION_SECRET_KEY on API and worker before changing credentials",
        ) from None
    for key in payload.clear_credentials:
        secret.pop(key, None)
    supplied = {k for k, v in payload.credentials.items() if v}
    if (
        row.configuration is not None
        and _destination(row.configuration, row.source)
        != _destination(payload.configuration, payload.source)
        and set(secret) - supplied
    ):
        # Saved secrets are write-only; never let an edit redirect them elsewhere.
        raise DomainError(
            422,
            "Re-enter or clear the saved credentials when changing the endpoint, "
            "authentication mode or credential header",
        )
    secret.update({k: v for k, v in payload.credentials.items() if v})
    row.name = payload.name.strip()
    row.enabled = payload.enabled
    row.configuration = payload.configuration
    row.inputs = payload.inputs
    try:
        row.encrypted_credentials = encrypt(secret) if secret else None
    except IntegrationError:
        raise DomainError(
            503,
            "Set KEEN_INTEGRATION_SECRET_KEY on API and worker before storing credentials",
        ) from None
    row.version = (row.version or 0) + 1
    db.add(row)
    db.commit()
    return view(row)


def require(db, key, version):
    row = db.scalar(
        select(SourceConnection).where(SourceConnection.id == key).with_for_update()
    )
    if row is None:
        raise DomainError(404, "Connection not found")
    require_version(row.version, version, "connection")
    return row


def update(*, key: str, payload: ConnectionInput, db):
    validate(payload)
    row = require(db, key, payload.version)
    if row.source != payload.source:
        raise DomainError(422, "The source type of a connection is fixed")
    return save(row, payload, db)


def delete(*, key: str, version: int, db):
    row = require(db, key, version)
    # A run of the connection holds its run lock while it collects with the
    # connection's credentials; the connection is removed only between runs,
    # and a run that starts after the removal finds no connection.
    with run_lock(db, key) as idle:
        if not idle:
            raise DomainError(
                409, "This connection is collecting; remove it once its run ends"
            )
        db.delete(row)
        db.commit()
    return {"deleted": key, "evidence_retained": True}


def run(*, key: str, db):
    connection = next((c for c in connections(db) if c.id == key), None)
    if not connection:
        raise DomainError(404, "Connection not found")
    if connection.source == "webhooks":
        raise DomainError(422, "Webhooks receive events at their callback URL")
    if not connection.enabled or not getattr(
        deployment_settings, connection.source + "_enabled", False
    ):
        raise DomainError(409, "Connection or source type is disabled")
    from app.worker.tasks import ingest_source_connection_task

    if connection.source == "imap":
        from app.worker.tasks import ingest_imap_connection_task

        task = ingest_imap_connection_task.delay(key)
    else:
        task = ingest_source_connection_task.delay(connection.source, key)
    return {"task_id": task.id}
