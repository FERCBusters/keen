"""Files kept with a record, such as an incident's screenshots or an asset's
receipts: one way to store, list, download and remove them.

Each kind of record keeps its files in a table of its own (``Shelf.model``),
whose rows name the record (``Shelf.owner``), the stored object, its checksum,
size and declared type, the name it was uploaded under, who uploaded it and
when. Uploaded files pass the shared attachment checks
(``app.services.attachments``) before any is stored, and are stored before
the caller locks its record, so no edit of the record waits on storage. An
object stored for a request that is refused afterwards, or fails, is queued
for deletion when its transaction ends. Removing a file, or its record, queues
its stored object for the retention worker, which deletes it once nothing
references it (``evidence_retention.object_referenced``).

The caller decides who may read, add and remove a record's files; these
functions check only that a file belongs to the record named.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from mosp.core.datetime_utils import iso_or_none
from mosp.core.identifiers import try_uuid
from mosp.services.errors import DomainError
from mosp.services.uploads import Upload
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.record_reference import reference
from app.db.models import User
from app.db.session import track_unpublished_object
from app.services import evidence_retention
from app.services.attachments import checked_attachments
from app.services.exports import Export
from app.storage.filenames import (
    content_disposition_attachment,
    kept_filename,
    safe_download_ext,
)
from app.storage.s3 import (
    StoredObject,
    get_object_stream,
    iter_stream,
    parse_s3_uri,
    put_file,
)


@dataclass(frozen=True)
class Shelf:
    """Where one kind of record keeps its files, and how they are named.

    ``download`` gives a file's download path from the record's and the
    file's identifiers; ``holder`` begins the refusal of a file too many, as
    in "An incident holds up to 100 files".
    """

    model: Any
    owner: str
    folder: str
    prefix: str
    noun: str
    holder: str
    limit: int
    download: Callable[[uuid.UUID, uuid.UUID], str]


@dataclass(frozen=True)
class Stored:
    """A checked file written to storage, waiting for its row."""

    filename: str
    content_type: str
    written: StoredObject


def files_of(db: Session, shelf: Shelf, owner_id: uuid.UUID) -> list[Any]:
    """The record's files, oldest first; files added together by name."""
    model = shelf.model
    return (
        db.query(model)
        .filter(getattr(model, shelf.owner) == owner_id)
        .order_by(model.uploaded_at, model.filename, model.id)
        .limit(shelf.limit)
        .all()
    )


def described(db: Session, shelf: Shelf, owner_id: uuid.UUID) -> list[dict[str, Any]]:
    """The record's files as its page lists them, each with its download path."""
    rows = files_of(db, shelf, owner_id)
    if not rows:
        return []
    authors = {row.uploaded_by_user_id for row in rows}
    names: dict[uuid.UUID | None, str] = dict(
        db.query(User.id, User.username).filter(User.id.in_(authors)).tuples().all()
    )
    return [
        {
            **reference(row, "filename", "content_type", "size_bytes", "sha256"),
            "uploaded_by": names.get(row.uploaded_by_user_id),
            "uploaded_at": iso_or_none(row.uploaded_at),
            "download_url": shelf.download(owner_id, row.id),
        }
        for row in rows
    ]


def store(
    db: Session, shelf: Shelf, owner_id: uuid.UUID, files: list[Upload]
) -> list[Stored]:
    """Check the request's files and write them to storage, all or none.

    Call with no transaction open and before locking the record: storage
    writes can be slow. Each object is tracked so that it is queued for
    deletion if the transaction that should keep it does not commit.
    """
    stored: list[Stored] = []
    with checked_attachments(files, prefix=shelf.prefix, noun=shelf.noun) as staged:
        if not staged:
            raise DomainError(400, "Choose a file to attach")
        for file in staged:
            filename = kept_filename(file.filename, "attachment")
            ext = safe_download_ext(os.path.splitext(filename)[1])
            key = f"{shelf.folder}/{owner_id}/{uuid.uuid4()}{ext}"
            with file.path.open("rb") as content:
                written = put_file(key, content, file.content_type)
            track_unpublished_object(db, written.uri)
            stored.append(Stored(filename, file.content_type, written))
    return stored


def keep(
    db: Session,
    shelf: Shelf,
    owner_id: uuid.UUID,
    stored: list[Stored],
    *,
    user: User,
    now: datetime,
) -> list[str]:
    """Add the stored files' rows to the record, within its limit of files.

    Call while holding the record's lock, so files arriving together cannot
    pass the limit. Returns the files' names, for the record's history.
    """
    model = shelf.model
    held = (
        db.query(func.count(model.id))
        .filter(getattr(model, shelf.owner) == owner_id)
        .scalar()
    )
    if held + len(stored) > shelf.limit:
        raise DomainError(400, f"{shelf.holder} holds up to {shelf.limit} files")
    for file in stored:
        db.add(
            model(
                **{shelf.owner: owner_id},
                filename=file.filename,
                content_type=file.content_type,
                size_bytes=file.written.size_bytes,
                sha256=file.written.sha256,
                storage_uri=file.written.uri,
                uploaded_by_user_id=user.id,
                uploaded_at=now,
            )
        )
    return [file.filename for file in stored]


def one(db: Session, shelf: Shelf, owner_id: uuid.UUID, file_id: Any) -> Any:
    """One of the record's files, refused alike when it is missing or another
    record's."""
    fid = try_uuid(str(file_id))
    row = db.get(shelf.model, fid) if fid else None
    if row is None or getattr(row, shelf.owner) != owner_id:
        raise DomainError(404, "Attachment not found")
    return row


def download(row: Any) -> Export:
    """A file as a download, under the name it was uploaded with."""
    try:
        bucket, key = parse_s3_uri(row.storage_uri)
        body = get_object_stream(bucket, key)["Body"]
    except Exception:
        # The storage error names locations and credentials the reader
        # should not see.
        raise DomainError(502, "Failed to fetch the attachment from storage")
    return Export(
        iter_stream(body),
        content_type=row.content_type,
        attributes={
            "Content-Disposition": content_disposition_attachment(row.filename),
            "X-Attachment-SHA256": row.sha256,
        },
    )


def remove(db: Session, row: Any) -> None:
    """Remove a file; its stored object is queued for deletion."""
    evidence_retention.queue_object(db, row.storage_uri)
    db.delete(row)


def remove_all(db: Session, shelf: Shelf, owner_id: uuid.UUID) -> None:
    """Queue every file of a record being deleted; the rows cascade with it."""
    model = shelf.model
    for row in db.query(model).filter(getattr(model, shelf.owner) == owner_id):
        evidence_retention.queue_object(db, row.storage_uri)
