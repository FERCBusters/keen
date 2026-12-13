"""Connection-scoped adapter configuration and trusted evidence identity.

Context variables isolate concurrent runs without mutating process-wide settings.
Only entry points establish a scope; upstream event payloads cannot choose it.
"""

import hashlib
import os
import time
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass, field, replace
from functools import wraps
from pathlib import Path
from typing import Any

import yaml
from mosp.core import task_deadline
from mosp.core.task_deadline import TIME_LIMITS
from mosp.core.valkey import get_valkey
from mosp.security.redaction import redact_obj
from mosp.security.regex import scan_pattern
from sqlalchemy import select, text

from app.core.config import settings as deployment_settings
from app.core.managed_configuration import load_document as deployment_document
from app.db.models import SourceConnection
from app.ingest import registry
from app.integrations.transport import decrypt

_current: ContextVar["Connection | None"] = ContextVar(
    "ingestion_connection", default=None
)
_run_cache: ContextVar[dict[str, Any] | None] = ContextVar(
    "ingestion_run_cache", default=None
)


@dataclass(frozen=True)
class Connection:
    id: str
    source: str
    name: str
    configuration: dict
    credentials: dict = field(repr=False)
    inputs: dict | None
    enabled: bool = True
    managed_by: str = "database"
    encrypted_credentials: str | None = field(default=None, repr=False)
    credential_references: dict | None = field(default=None, repr=False)


@contextmanager
def connection_scope(connection):
    token = _current.set(connection)
    cache_token = _run_cache.set({})
    try:
        yield connection
    finally:
        _run_cache.reset(cache_token)
        _current.reset(token)


@contextmanager
def outside_connection():
    """Store a record that belongs to Keen rather than to the running connection.

    A collection run can change records Keen keeps for itself, such as the
    automatic diary entry of a risk it imports. That record keeps its own
    external ID and storage key and carries no connection identity, exactly as
    when it is saved in Keen. The run's cache, which may hold the connection's
    tokens, is out of reach until the block ends.
    """
    token = _current.set(None)
    cache_token = _run_cache.set(None)
    try:
        yield
    finally:
        _run_cache.reset(cache_token)
        _current.reset(token)


def connection_cache():
    """Transient cache owned by this run; never share credentials across origins.

    Unscoped callers get an uncached dictionary rather than process-global state.
    """
    cache = _run_cache.get()
    return cache if cache is not None else {}


def current_connection():
    return _current.get()


def identity():
    connection = _current.get()
    return (
        {"connection_id": connection.id, "connection_name": connection.name}
        if connection
        else {}
    )


def namespace(value):
    connection = _current.get()
    if connection is None:
        return value
    return connection.id + ":" + hashlib.sha256(str(value).encode()).hexdigest()[:32]


def artifact_key(value):
    connection = _current.get()
    return f"connections/{connection.id}/{value}" if connection else value


class ScopedSettings:
    def __setattr__(self, key, value):
        setattr(deployment_settings, key, value)

    def __delattr__(self, key):
        delattr(deployment_settings, key)

    def __getattr__(self, key):
        connection = _current.get()
        if (
            connection
            and connection.managed_by != "environment"
            and key.startswith(connection.source + "_")
        ):
            field = key[len(connection.source) + 1 :]
            declared = registry.get(connection.source)
            if field in declared.public_fields + declared.secret_fields:
                return connection.credentials.get(
                    field, connection.configuration.get(field, "")
                )
            # Never inherit a different Google account's file/base64 credentials.
            if connection.source == "google_workspace" and field in (
                "sa_keyfile",
                "sa_json_b64",
            ):
                return ""
        return getattr(deployment_settings, key)


settings = ScopedSettings()


def load_document(name, path, *, db=None):
    connection = _current.get()
    if connection and name == connection.source and connection.inputs is not None:
        return deepcopy(connection.inputs)
    return deployment_document(name, path, db=db)


def _secret_reference(value):
    if not isinstance(value, dict) or len(value) != 1:
        raise ValueError(
            "Credentials in the connections file require an env or file reference"
        )
    if "env" in value:
        result = os.environ.get(value["env"])
        if result is None:
            raise ValueError("A connection credential environment variable is missing")
        return result
    if "file" in value:
        return Path(value["file"]).read_text().strip()
    raise ValueError("Unknown credential reference")


def connections(db, source=None):
    sources = [source] if source else [s.name for s in registry.sources()]
    result = [
        Connection(
            "env:" + s,
            s,
            "Environment default",
            {},
            {},
            None,
            bool(getattr(deployment_settings, s + "_enabled", False)),
            "environment",
        )
        for s in sources
    ]
    path = os.environ.get("KEEN_SOURCE_CONNECTIONS_FILE")
    if path:
        document = yaml.safe_load(Path(path).read_text()) or {}
        for entry in document.get("connections", []):
            if entry.get("source") not in sources:
                continue
            declared = registry.get(entry["source"])
            if set(entry.get("configuration", {})) - set(declared.public_fields) or set(
                entry.get("credentials", {})
            ) - set(declared.secret_fields):
                raise ValueError("Unsupported field in source connections file")
            key = str(entry.get("id", ""))
            if not scan_pattern(r"[a-zA-Z0-9_-]{1,80}").fullmatch(key):
                raise ValueError(
                    "Connection file IDs must be stable alphanumeric identifiers"
                )
            result.append(
                Connection(
                    "file:" + key,
                    entry["source"],
                    entry["name"],
                    entry.get("configuration", {}),
                    {},
                    entry.get("inputs", {}),
                    entry.get("enabled", True),
                    "file",
                    credential_references=entry.get("credentials", {}),
                )
            )
    if db is not None:
        rows = db.scalars(
            select(SourceConnection).where(SourceConnection.source.in_(sources))
        ).all()
        result.extend(
            Connection(
                c.id,
                c.source,
                c.name,
                c.configuration,
                {},
                c.inputs,
                c.enabled,
                encrypted_credentials=c.encrypted_credentials,
            )
            for c in rows
        )
    ids = [c.id for c in result]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate source connection ID")
    return result


def resolve(connection):
    credentials = (
        decrypt(connection.encrypted_credentials)
        if connection.encrypted_credentials
        else dict(connection.credentials)
    )
    credentials.update(
        {
            k: _secret_reference(v)
            for k, v in (connection.credential_references or {}).items()
        }
    )
    return replace(connection, credentials=credentials)


@contextmanager
def run_lock(db, key):
    """Keep a session lock on a dedicated handle across adapter commits."""
    if db is None:
        yield True
        return
    number = int.from_bytes(
        hashlib.sha256(("keen:connection:" + key).encode()).digest()[:8], "big"
    ) & ((1 << 63) - 1)
    with advisory_lock(db, number) as acquired:
        yield acquired


@contextmanager
def advisory_lock(db, number: int):
    """Whether a PostgreSQL session advisory lock was free, held while in use.

    The lock lives on a connection of its own, so it lasts across the commits a
    collection makes. It is released as the block ends; when the release fails,
    the connection is discarded so a held lock never returns to the pool.
    """
    with db.get_bind().engine.connect() as handle:
        acquired = bool(
            handle.execute(
                text("SELECT pg_try_advisory_lock(:key)"), {"key": number}
            ).scalar()
        )
        try:
            yield acquired
        finally:
            if acquired:
                try:
                    # Released even when the task's time limit ended the run.
                    with task_deadline.grace():
                        handle.execute(
                            text("SELECT pg_advisory_unlock(:key)"), {"key": number}
                        )
                        handle.commit()
                except Exception:
                    handle.invalidate()
                    raise


# Credentials and tuning options alone do not select evidence to collect.
def environment_has_inputs(source, db):
    # BookStack also supports polling the whole account without page selectors.
    if source == "bookstack" and all(
        getattr(deployment_settings, "bookstack_" + key, "")
        for key in ("base_url", "token_id", "token_secret")
    ):
        return True
    if source == "imap":
        return False  # IMAP requires explicit named connections.
    declared = registry.get(source)
    sections = declared.input_sections
    document = deployment_document(source, declared.config_path, db=db)
    return any(document.get(section) for section in sections)


def rotated(source, items, key=lambda c: c.id):
    """Start each run of ``source`` one item further along than the last.

    A run that its time limit ends, or that is stopped while reading one item
    (a worker stopped at its memory limit), leaves its last items uncollected;
    the next run starts after the previous starting point, so no item is
    always last. ``key`` gives each item's place in a stable order (a
    connection's id by default). Without Valkey the order is unchanged.
    """
    if len(items) < 2:
        return items
    try:
        turn = int(get_valkey().incr("keen:ingest:rotation:" + source))
    except Exception:
        return items
    # Database rows arrive in no set order, so rotate a stable one.
    items = sorted(items, key=key)
    offset = turn % len(items)
    return items[offset:] + items[:offset]


def start_run(source, queued_at) -> bool:
    """Whether a run of ``source`` queued at ``queued_at`` should collect.

    A run of the source that started after this one was queued has collected
    what this one would, so this one is not needed. Otherwise this run's start
    is noted for the runs queued behind it. Without Valkey every run collects.

    A run its time limit ends keeps its turn: the runs of its source queued
    behind it end at once, and what it left is collected, from the saved
    cursors, by the source's next scheduled run. Handing the turn back would
    let a source whose every run reaches its limit run each queued copy in
    full, holding the worker from the sources queued between them.
    """
    key = "keen:ingest:started:" + source
    try:
        store = get_valkey()
        started = store.get(key)
        if queued_at is not None and started is not None and float(started) > queued_at:
            return False
        store.set(key, time.time(), ex=2 * 24 * 3600)
    except Exception:
        return True
    return True


_OUTCOME = "keen:ingest:outcome:"
# A source's last outcome is forgotten after this long without another run.
OUTCOME_SECONDS = 7 * 24 * 3600


def note_outcome(source: str, results: list[dict]) -> None:
    """Note whether a run of every connection of ``source`` collected from at
    least one of the connections and inputs it tried. Without Valkey nothing
    is noted, and anomaly detection treats the source as collecting."""
    tried = [row for row in results if not row.get("skipped")]
    if not tried:
        return
    failed = all(row.get("error") for row in tried)
    try:
        get_valkey().set(
            _OUTCOME + source, "failed" if failed else "ok", ex=OUTCOME_SECONDS
        )
    except Exception:
        return


def last_run_failed(source: str) -> bool:
    """Whether every connection and input of the source's last run failed."""
    try:
        outcome = get_valkey().get(_OUTCOME + source)
    except Exception:
        return False
    return outcome in (b"failed", "failed")


def _saved_now(db, source, connection):
    """``connection`` as it is configured now, or None once it is removed.

    A run lists its connections when it starts and reaches each in turn, so
    another request may change or remove one meanwhile; removal waits for a
    run that holds the connection's lock, and a run that takes the lock after
    removal finds nothing to collect with.
    """
    return next((c for c in connections(db, source) if c.id == connection.id), None)


def connection_runs(source):
    """Fan out a scheduled/manual run; one failed connection cannot starve others."""

    def decorate(function):
        @wraps(function)
        def run(db, *args, connection_id=None, **kwargs):
            if not getattr(deployment_settings, source + "_enabled", False):
                return [
                    {
                        "source": source,
                        "skipped": True,
                        "reason": "Source type is disabled",
                    }
                ]
            results = []
            selected = [
                c
                for c in connections(db, source)
                if c.enabled and (not connection_id or c.id == connection_id)
            ]
            for connection in rotated(source, selected):
                # A run past its task's deadline starts no further connection.
                task_deadline.check()
                with connection_scope(connection):
                    try:
                        if (
                            connection.managed_by == "environment"
                            and not deployment_settings.demo_mode
                            and not environment_has_inputs(source, db)
                        ):
                            continue
                        with run_lock(db, connection.id) as acquired:
                            if not acquired:
                                results.append(
                                    {
                                        **identity(),
                                        "skipped": True,
                                        "reason": "Connection is already running",
                                    }
                                )
                                continue
                            current = _saved_now(db, source, connection)
                            if current is None:
                                results.append(
                                    {
                                        **identity(),
                                        "skipped": True,
                                        "reason": "Connection was removed",
                                    }
                                )
                                continue
                            with connection_scope(resolve(current)):
                                if db is not None:
                                    # The connection listing and pause checks
                                    # end here, so no transaction of this run's
                                    # spans the collector's first remote wait.
                                    db.commit()
                                rows = function(db, *args, **kwargs)
                        results.extend(
                            redact_obj({**row, **identity()}) for row in rows
                        )
                    except TIME_LIMITS:
                        # The task's time limit ends the whole run.
                        raise
                    except Exception:
                        if db is not None:
                            db.rollback()
                        # Adapter exception strings can contain URLs or credentials.
                        results.append(
                            {
                                **identity(),
                                "source": source,
                                "error": "Connection ingestion failed",
                            }
                        )
            # A run of one connection says nothing about the others.
            if not connection_id:
                note_outcome(source, results)
            return results

        return run

    return decorate


def aws_credentials():
    connection = _current.get()
    if not connection or connection.managed_by == "environment":
        return {}
    values = connection.credentials
    if not values.get("aws_access_key_id") or not values.get("aws_secret_access_key"):
        raise ValueError("This AWS connection requires its own access key and secret")
    return {k: v for k, v in values.items() if k.startswith("aws_") and v}
