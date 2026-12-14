"""Read administrator overrides from Postgres, falling back to shipped YAML.

Each read opens its own short session so Celery workers, API workers and beat
see changes on their next run without touching the image's configuration files.
"""

from __future__ import annotations

import os
from copy import deepcopy
from threading import Lock
from typing import Any

import yaml
from sqlalchemy import event, select
from sqlalchemy.orm import Session
from sqlalchemy.orm.util import identity_key

from app.db.models import ManagedConfiguration
from app.db.session import SessionLocal

# Names a session found no stored document for. A session keeps each stored
# row it reads, but cannot keep a row that does not exist, so without this
# every read of a shipped default asked the database again: one request read
# the same absent documents dozens of times.
_ABSENT = "keen_absent_configurations"


def _absences(db: Session) -> set[str] | None:
    """The names ``db`` found no document for; None for a stand-in session
    that keeps no session state, which then reads every document itself."""
    info = getattr(db, "info", None)
    return info.setdefault(_ABSENT, set()) if isinstance(info, dict) else None


def stored_configuration(db: Session, name: str) -> ManagedConfiguration | None:
    """The stored document row ``name``, or None while none is stored.

    An absence is remembered until the session adds a document, commits or
    rolls back, so one transaction answers consistently and its own saves
    are seen.
    """
    absent = _absences(db)
    if absent is not None and name in absent:
        return None
    row = db.get(ManagedConfiguration, name)
    if row is None and absent is not None:
        absent.add(name)
    return row


def read_stored_configurations(db: Session, names) -> None:
    """Read the stored rows of several documents in one query.

    A listing that then reads each document by name finds the rows, or their
    absence, in the session instead of asking once per document.
    """
    absent = _absences(db)
    if absent is None:
        return
    # Names the session already holds a row or an absence for need no query.
    wanted = {
        name
        for name in names
        if name not in absent
        and identity_key(ManagedConfiguration, name) not in db.identity_map
    }
    if not wanted:
        return
    found = set(
        db.execute(
            select(ManagedConfiguration).where(
                ManagedConfiguration.name.in_(sorted(wanted))
            )
        )
        .scalars()
        .all()
    )
    absent.update(wanted - {row.name for row in found})


@event.listens_for(Session, "transient_to_pending")
def _forget_absence_on_add(session, instance) -> None:
    if isinstance(instance, ManagedConfiguration):
        session.info.get(_ABSENT, set()).discard(instance.name)


@event.listens_for(Session, "after_commit")
@event.listens_for(Session, "after_rollback")
def _forget_absences(session) -> None:
    session.info.pop(_ABSENT, None)


def load_document(name: str, path: str, *, db: Session | None = None) -> dict[str, Any]:
    if db is None:
        with SessionLocal() as session:
            row = session.get(ManagedConfiguration, name)
            if row is not None:
                return row.document
    else:
        row = stored_configuration(db, name)
        if row is not None:
            return row.document
    return _shipped(name, path)


def load_documents(paths: dict[str, str]) -> dict[str, dict[str, Any]]:
    """``load_document`` for several documents, read in one short session.

    ``paths`` maps each document name to its shipped YAML file.
    """
    with SessionLocal() as session:
        stored: dict[str, dict[str, Any]] = {
            name: document
            for name, document in session.execute(
                select(ManagedConfiguration.name, ManagedConfiguration.document).where(
                    ManagedConfiguration.name.in_(sorted(paths))
                )
            )
        }
    return {
        name: stored[name] if name in stored else _shipped(name, path)
        for name, path in paths.items()
    }


# Parsed shipped files, by path, with the file's size and modification time:
# a file replaced on disk, as by a mount over the image's configuration, is
# read again. Callers receive copies, so none can change another's document.
_parsed: dict[str, tuple[tuple[int, int], dict[str, Any]]] = {}
_parsed_lock = Lock()


def _shipped(name: str, path: str) -> dict[str, Any]:
    stat = os.stat(path)
    stamp = (stat.st_mtime_ns, stat.st_size)
    with _parsed_lock:
        found = _parsed.get(path)
    if found is None or found[0] != stamp:
        with open(path, encoding="utf-8") as stream:
            data = yaml.safe_load(stream) or {}
        if not isinstance(data, dict):
            raise ValueError(f"{name} configuration must be an object")
        found = (stamp, data)
        with _parsed_lock:
            _parsed[path] = found
    return deepcopy(found[1])
