from __future__ import annotations

import hashlib
import hmac
import json
import os
import time as time_module
from datetime import datetime, timezone
from typing import Any, cast

from mosp.core.valkey import get_valkey
from mosp.security.json_shape import decodes_within
from mosp.security.placeholders import is_placeholder
from mosp.security.regex import scan_pattern
from sqlalchemy import String
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.models import Event
from app.ingest.common import store_event_with_artifact
from app.ingest.connections import current_connection, load_document, namespace
from app.ingest.registry import Source, register

# The providers defined in the webhooks.yml Keen ships. Each has its own
# delivery allowance per client address; any other provider name shares one.
BUILT_IN_PROVIDERS = frozenset({"cloudtrail_source_ip", "enroll"})
_MAX_WEBHOOK_PAYLOAD_BYTES = 10 * 1024 * 1024  # 10MB
# A provider's deliveries are stored as events of the source
# "webhook:<provider>", so a provider name is as long as the events table's
# source column leaves room for. Both editors that name a provider refuse a
# longer one.
SOURCE_PREFIX = "webhook:"
# SQLAlchemy types each column's type as TypeEngine and a String's length as
# optional; the events table's source column is a String(64).
PROVIDER_CHARS = cast(int, cast(String, Event.__table__.c.source.type).length) - len(
    SOURCE_PREFIX
)
PROVIDER_NAME = scan_pattern(rf"[A-Za-z0-9_-]{{1,{PROVIDER_CHARS}}}")
PROVIDER_NAME_HELP = (
    "Enter a webhook provider name of up to "
    f"{PROVIDER_CHARS} letters, numbers, hyphens or underscores"
)
# An event type names the delivery's action and a folder of its artefacts.
EVENT_TYPE_CHARS = 128
# Replay protection: reject webhooks older than 15 minutes
_WEBHOOK_TIMESTAMP_TOLERANCE_SECONDS = 900


def load_webhook_policies(path: str, db: Session | None = None) -> dict[str, Any]:
    """The webhook providers' policies, read with ``db`` when a request holds
    one, so that admitting a delivery takes no second database connection."""
    return load_document("webhooks", path, db=db)


def _secret_matches(got, expected) -> bool:
    # compare_digest raises TypeError for non-ASCII str; compare UTF-8 bytes.
    # A placeholder left in the environment is no secret: anyone can read it
    # in the example file, so it verifies nothing.
    if not got or not expected or is_placeholder(str(expected)):
        return False
    return hmac.compare_digest(
        str(got).encode("utf-8", "surrogatepass"),
        str(expected).encode("utf-8", "surrogatepass"),
    )


def verify_secret(
    provider: str, headers: dict[str, str], db: Session | None = None
) -> bool:
    connection = current_connection()
    if connection and connection.managed_by != "environment":
        if provider != connection.configuration.get("provider"):
            return False
        expected = connection.credentials.get("secret")
        header = connection.configuration.get(
            "secret_header", "X-Webhook-Secret"
        ).lower()
        got = {k.lower(): v for k, v in headers.items()}.get(header)
        return _secret_matches(got, expected)
    pol = (
        load_webhook_policies(settings.webhooks_path, db=db)
        .get("providers", {})
        .get(provider, {})
    )
    secret_header = pol.get("secret_header")
    secret_env = pol.get("secret_env")
    # Always fail closed: if the provider is not configured with a secret
    # policy, reject the request.
    if not secret_header or not secret_env:
        return False

    expected = os.environ.get(secret_env)

    if not expected:
        return False

    # Case-insensitive header lookup.
    headers_lc = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
    got = headers_lc.get(str(secret_header).lower())
    if not got:
        return False

    # Constant-time compare.
    return _secret_matches(got, expected)


def _fingerprint(provider: str, event_type: str, body: bytes) -> str:
    return hashlib.sha256(f"{provider}|{event_type}|".encode() + body).hexdigest()[:32]


def _check_replay_protection(
    provider: str, event_type: str, body: bytes, headers: dict[str, str]
) -> bool:
    """Check for replay attacks using Redis-based deduplication with TTL.

    Validates timestamp headers if present and rejects payloads outside the tolerance window.
    Returns True if the webhook should be rejected as a potential replay.
    """
    r = get_valkey()

    timestamp_header = headers.get("x-webhook-timestamp") or headers.get("x-timestamp")
    if timestamp_header:
        try:
            webhook_ts = int(timestamp_header)
            current_ts = int(time_module.time())
            age_seconds = current_ts - webhook_ts

            if age_seconds < 0:
                return True

            if age_seconds > _WEBHOOK_TIMESTAMP_TOLERANCE_SECONDS:
                return True
        except (ValueError, TypeError):
            pass

    existing = r.set(
        _replay_key(provider, event_type, body),
        "1",
        nx=True,
        ex=_WEBHOOK_TIMESTAMP_TOLERANCE_SECONDS + 60,
    )
    # redis-py returns None when SET NX loses to an existing key.
    return not bool(existing)


def _replay_key(provider: str, event_type: str, body: bytes) -> str:
    payload_hash = hashlib.sha256(body).hexdigest()
    return namespace(f"keen:webhook:replay:{provider}:{event_type}:{payload_hash}")


def _release_replay_claim(provider: str, event_type: str, body: bytes) -> None:
    """Let the sender retry a delivery that this request failed to persist."""
    try:
        get_valkey().delete(_replay_key(provider, event_type, body))
    except Exception:
        # Without the store the claim expires with the replay window; the event
        # fingerprint still de-duplicates any delivery that did persist.
        pass


def ingest_webhook(
    db: Session, provider: str, event_type: str, body: bytes, headers: dict[str, str]
) -> dict[str, Any]:
    if len(body) > _MAX_WEBHOOK_PAYLOAD_BYTES:
        raise ValueError("Webhook payload too large")
    if len(event_type) > EVENT_TYPE_CHARS:
        raise ValueError(
            f"Webhook event type must be at most {EVENT_TYPE_CHARS} characters"
        )

    # Check for replay attacks with timestamp validation
    if _check_replay_protection(provider, event_type, body, headers):
        raise ValueError("Potential replay attack detected: duplicate webhook payload")

    try:
        return _store_webhook_event(
            db,
            provider=provider,
            event_type=event_type,
            body=body,
            headers=headers,
        )
    except BaseException:
        # The delivery was claimed before persistence; a failed attempt must not
        # turn the sender's legitimate retry into a rejected replay.
        _release_replay_claim(provider, event_type, body)
        raise


def _store_webhook_event(
    db: Session, *, provider: str, event_type: str, body: bytes, headers: dict[str, str]
) -> dict[str, Any]:
    summary = f"webhook:{provider}/{event_type}"
    try:
        # A body of more values than Keen decodes is kept as text, as one that
        # is not JSON is: decoded, it would cost the API many times its size.
        if not decodes_within(body):
            raise ValueError("too many values to decode")
        parsed = json.loads(body.decode("utf-8"))
    except Exception:
        parsed = {"raw": body.decode("utf-8", errors="replace")}

    pol = (
        load_webhook_policies(settings.webhooks_path, db=db)
        .get("providers", {})
        .get(provider, {})
    )
    connection = current_connection()
    secret_header = (
        connection.configuration.get("secret_header", "X-Webhook-Secret")
        if connection and connection.managed_by != "environment"
        else pol.get("secret_header", "")
    )
    for k in pol.get("summary_hints", []) or []:
        if isinstance(parsed, dict) and k in parsed:
            hint_val = str(parsed.get(k) or "")
            hint_val = hint_val.replace("\n", " ").replace("\r", " ")
            summary += f" {k}={hint_val}"

    external_id = _fingerprint(provider, event_type, body)
    ts = datetime.now(timezone.utc)
    key = f"webhooks/{provider}/{event_type}/{ts.date().isoformat()}/{external_id}.json"

    res = store_event_with_artifact(
        db,
        timestamp=ts,
        source=SOURCE_PREFIX + provider,
        system=None,
        actor=None,
        action=event_type,
        outcome="info",
        severity=3,
        summary=summary,
        raw_pointer={
            "webhook": {
                "provider": provider,
                "event_type": event_type,
                "headers": {
                    k: v
                    for k, v in headers.items()
                    if k.lower()
                    in {"content-type", "user-agent", "x-webhook-timestamp"}
                    and k.lower() != str(secret_header or "").lower()
                },
            }
        },
        normalized_payload=parsed if isinstance(parsed, dict) else {"payload": parsed},
        external_id=external_id,
        artifact_kind="webhook_payload",
        artifact_bytes=body,
        artifact_content_type="application/json",
        artifact_key=key,
        captured_by=f"keen:webhook:{provider}",
    )
    return res


# Webhooks are sent to Keen, so no collector, queue or schedule.
register(
    Source(
        name="webhooks",
        module=__name__,
        config_setting="webhooks_path",
        public_fields=("provider", "secret_header"),
        secret_fields=("secret",),
        section="providers",
        definition_sections=("providers",),
    )
)
