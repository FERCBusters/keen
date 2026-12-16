"""Numbered revisions of the rich text a record keeps.

A policy or process's text written in Keen, an incident's notes and a
meeting's agenda, minutes and notes each keep every version of their text.
Each save that changes the text raises the record's text version and keeps
the new text as that version's revision, with its SHA-256 checksum, who
saved it and when. Any revision can be read, so any two can be compared, and
an earlier one restored: its text, cleaned as a save cleans new text, becomes
the record's text again as a new revision, so the text it replaces stays in
the history.

Each kind of record declares how it keeps its text with a ``Kept``, and
writes its text only through ``write`` (``tests/test_text_revisions.py``
refuses a revision made any other way). Who reads and restores a record's
revisions is the record's own rule, checked by its module before these run:
its revisions are read by those who read its change history, and restored by
those who edit it. A restore takes the record's row lock first, as a save
does, so the version it checks is the one it replaces.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from mosp.core.datetime_utils import iso_or_none
from mosp.core.datetime_utils import utc_now_naive as _utcnow
from mosp.services.concurrency import require_version
from mosp.services.errors import DomainError
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.db.models import TextRevision, User


@dataclass(frozen=True)
class Kept:
    """How one kind of record keeps the revisions of its text."""

    # The revision table, and its column naming the record.
    revision: type[TextRevision]
    owner: str
    # The record's text and the version of it, as attributes of its row.
    text: str
    version: str
    # The cleaning a save gives new text; a restored text is cleaned the same.
    clean: Callable[[str], str]
    # How a refusal names the record: "This incident changed."
    noun: str


class RestorePayload(BaseModel):
    """A restore names the text version its editor opened, so a restore made
    from a page another save has moved on from is refused."""

    model_config = ConfigDict(extra="forbid")
    expected_content_version: int


def checksum(html: str) -> str:
    return hashlib.sha256(html.encode("utf-8")).hexdigest()


def write(
    db: Session,
    kept: Kept,
    row: Any,
    html: str,
    user: User,
    *,
    restored_from: int | None = None,
) -> bool:
    """Make ``html``, already cleaned, the record's text; whether it changed.

    A change raises the record's text version and keeps the text as that
    version's revision. The record must have its id, and a saved record its
    row lock, so two saves never number the same version.
    """
    if html == getattr(row, kept.text):
        return False
    version = getattr(row, kept.version) + 1
    setattr(row, kept.text, html)
    setattr(row, kept.version, version)
    db.add(
        kept.revision(
            **{kept.owner: row.id},
            version=version,
            content_html=html,
            sha256=checksum(html),
            restored_from_version=restored_from,
            created_by_user_id=user.id,
            created_at=_utcnow(),
        )
    )
    return True


def _revisions(db: Session, kept: Kept, record_id: uuid.UUID):
    return db.query(kept.revision).filter(
        getattr(kept.revision, kept.owner) == record_id
    )


def _one(db: Session, kept: Kept, record_id: uuid.UUID, version: int):
    found = _revisions(db, kept, record_id).filter_by(version=version).one_or_none()
    if found is None:
        raise DomainError(status_code=404, detail="Revision not found")
    return found


def _out(row: TextRevision) -> dict[str, Any]:
    return {
        "version": row.version,
        "sha256": row.sha256,
        "created_at": iso_or_none(row.created_at),
        "created_by_user_id": str(row.created_by_user_id)
        if row.created_by_user_id
        else None,
        "restored_from_version": row.restored_from_version,
    }


def listing(db: Session, kept: Kept, record_id: uuid.UUID) -> list[dict[str, Any]]:
    """The record's revisions, newest first, without their text."""
    return [
        _out(row)
        for row in _revisions(db, kept, record_id)
        .order_by(kept.revision.version.desc())
        .all()
    ]


def one(db: Session, kept: Kept, record_id: uuid.UUID, version: int) -> dict:
    """One of the record's revisions, with its text."""
    row = _one(db, kept, record_id, version)
    return {**_out(row), "content_html": row.content_html}


def restorable(db: Session, kept: Kept, row: Any, version: int, expected: int) -> str:
    """The text restoring ``version`` gives the record, row-locked by its
    caller: refused when the record's text has moved on from ``expected``,
    when the version is not one of the record's revisions, and when its text
    is the record's text already. Its caller saves it with ``write``, naming
    the version restored.

    Stored text is cleaned again, as text saved now is.
    """
    require_version(getattr(row, kept.version), expected, kept.noun)
    html = kept.clean(_one(db, kept, row.id, version).content_html)
    if html == getattr(row, kept.text):
        raise DomainError(
            status_code=409, detail=f"Version {version} matches the current text"
        )
    return html
