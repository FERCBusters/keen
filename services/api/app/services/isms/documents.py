"""ISMS documents domain operations."""

from __future__ import annotations

import hashlib
import os
import uuid
from typing import BinaryIO

from mosp.core.datetime_utils import utc_now_naive as _utcnow
from mosp.security.rich_text import sanitize_rich_text_html
from mosp.services.concurrency import require_version
from mosp.services.context import ChangeContext
from mosp.services.errors import DomainError
from mosp.services.hierarchy import refuse_sibling_name, validate_parent
from mosp.services.text import clean_text
from mosp.services.uploads import upload_size
from sqlalchemy import func, or_
from sqlalchemy.orm import Session, selectinload

from app.db.models import (
    BookStackSectionEvidence,
    IsmsDocument,
    IsmsDocumentFolder,
    IsmsDocumentRevision,
    User,
)
from app.db.session import track_unpublished_object
from app.security.request_policy import MAX_FILE_UPLOAD
from app.services import evidence_retention, inbox, review_dates
from app.services.entity_changelog import record_change
from app.services.frameworks import framework_parameter
from app.services.schedules import today_for_schedule
from app.storage.filenames import kept_filename, safe_download_ext
from app.storage.s3 import put_file

from .common import _by_id_or_404, _list_response, require_active_user
from .constants import DOCUMENT_TYPES
from .mutations import _apply_links, _delete_entity_links
from .schemas import DocumentFolderPayload, DocumentPayload, RevisionRestorePayload
from .serializers import _document_out

MAX_DOCUMENT_BYTES = MAX_FILE_UPLOAD


def _owners(db: Session, row: IsmsDocument) -> set[uuid.UUID]:
    return {row.owner_user_id} if row.owner_user_id else set()


# A document's owner reviews it by its review date, and is told from its
# notice before that date (services/review_dates.py).
REVIEW = review_dates.Dated(
    kind=inbox.DOCUMENT_REVIEW,
    feature="documents",
    model=IsmsDocument,
    date=IsmsDocument.review_due_on,
    notice=IsmsDocument.review_notice_days,
    told_for=IsmsDocument.review_notified_for,
    owners=_owners,
)


def _answer(db: Session, row: IsmsDocument, framework: str) -> dict:
    """A document as its pages read it: its record, and where its review
    stands today. A change history keeps the record alone, since where the
    review stands moves with the calendar."""
    return {
        **_document_out(db, row, framework),
        "review": review_dates.standing(
            row.review_due_on, row.review_notice_days, today_for_schedule()
        ),
    }


def _owner(db: Session, user_id: uuid.UUID | None) -> uuid.UUID | None:
    if user_id:
        require_active_user(db, user_id, "owner")
    return user_id


def _document_folder(db: Session, folder_id: uuid.UUID | None) -> uuid.UUID | None:
    if folder_id and db.get(IsmsDocumentFolder, folder_id) is None:
        raise DomainError(status_code=400, detail="Unknown document folder")
    return folder_id


def _document_tags(tags: list[str] | None) -> list[str]:
    cleaned = list(
        dict.fromkeys(str(tag).strip() for tag in (tags or []) if str(tag).strip())
    )
    if len(cleaned) > 30 or any(len(tag) > 64 for tag in cleaned):
        raise DomainError(
            status_code=400, detail="Use at most 30 tags, each under 65 characters"
        )
    return cleaned


def _save_document_revision(
    db: Session, row: IsmsDocument, user: User, *, restored_from: int | None = None
) -> None:
    db.add(
        IsmsDocumentRevision(
            document_id=row.id,
            version=row.content_version,
            content_html=row.content_html,
            sha256=hashlib.sha256(row.content_html.encode("utf-8")).hexdigest(),
            restored_from_version=restored_from,
            created_by_user_id=user.id,
            created_at=_utcnow(),
        )
    )


def _folder_out(row: IsmsDocumentFolder, document_count: int = 0) -> dict:
    return {
        "id": str(row.id),
        "name": row.name,
        "parent_id": str(row.parent_id) if row.parent_id else None,
        "document_count": document_count,
    }


def list_document_folders(*, user: User, db: Session):
    counts: dict[uuid.UUID | None, int] = {
        folder_id: count
        for folder_id, count in db.query(
            IsmsDocument.folder_id, func.count(IsmsDocument.id)
        )
        .filter(IsmsDocument.folder_id.isnot(None))
        .group_by(IsmsDocument.folder_id)
    }
    return [
        _folder_out(row, counts.get(row.id, 0))
        for row in db.query(IsmsDocumentFolder).order_by(IsmsDocumentFolder.name).all()
    ]


def _folder_name(
    db: Session,
    name: str,
    parent: uuid.UUID | None,
    folder_id: uuid.UUID | None = None,
) -> str:
    """The folder name, refused when blank or when a sibling already has it.

    Called after validate_parent, whose lock serialises folder changes.
    """
    name = clean_text(
        name, max_len=256, required=True, label="Folder name", single_line=True
    )
    refuse_sibling_name(db, IsmsDocumentFolder, name, parent, folder_id)
    return name


def create_document_folder(*, payload: DocumentFolderPayload, user: User, db: Session):
    parent = _document_folder(db, payload.parent_id)
    validate_parent(db, IsmsDocumentFolder, parent)
    row = IsmsDocumentFolder(
        name=_folder_name(db, payload.name, parent), parent_id=parent
    )
    db.add(row)
    db.commit()
    return _folder_out(row)


def update_document_folder(
    *, folder_id: uuid.UUID, payload: DocumentFolderPayload, user: User, db: Session
):
    row = db.get(IsmsDocumentFolder, folder_id)
    if row is None:
        raise DomainError(status_code=404, detail="Folder not found")
    parent = _document_folder(db, payload.parent_id)
    validate_parent(db, IsmsDocumentFolder, parent, row.id)
    row.name = _folder_name(db, payload.name, parent, row.id)
    row.parent_id = parent
    db.commit()
    count = db.query(IsmsDocument.id).filter(IsmsDocument.folder_id == row.id).count()
    return _folder_out(row, count)


def delete_document_folder(*, folder_id: uuid.UUID, user: User, db: Session):
    row = db.get(IsmsDocumentFolder, folder_id)
    if row is None:
        raise DomainError(status_code=404, detail="Folder not found")
    if (
        db.query(IsmsDocument.id).filter(IsmsDocument.folder_id == row.id).first()
        or db.query(IsmsDocumentFolder.id)
        .filter(IsmsDocumentFolder.parent_id == row.id)
        .first()
    ):
        raise DomainError(
            status_code=409,
            detail="Move documents and child folders before deleting this folder",
        )
    db.delete(row)
    db.commit()
    return {"ok": True}


def list_document_revisions(*, document_id: uuid.UUID, user: User, db: Session):
    if db.get(IsmsDocument, document_id) is None:
        raise DomainError(status_code=404, detail="Document not found")
    return [
        {
            "version": row.version,
            "sha256": row.sha256,
            "created_at": row.created_at.isoformat(),
            "created_by_user_id": str(row.created_by_user_id)
            if row.created_by_user_id
            else None,
            "restored_from_version": row.restored_from_version,
        }
        for row in db.query(IsmsDocumentRevision)
        .filter_by(document_id=document_id)
        .order_by(IsmsDocumentRevision.version.desc())
        .all()
    ]


def get_document_revision(
    *, document_id: uuid.UUID, version: int, user: User, db: Session
):
    row = (
        db.query(IsmsDocumentRevision)
        .filter_by(document_id=document_id, version=version)
        .first()
    )
    if row is None:
        raise DomainError(status_code=404, detail="Revision not found")
    return {
        "version": row.version,
        "sha256": row.sha256,
        "content_html": row.content_html,
        "created_at": row.created_at.isoformat(),
        "restored_from_version": row.restored_from_version,
    }


def restore_document_revision(
    *,
    document_id: uuid.UUID,
    version: int,
    payload: RevisionRestorePayload,
    context: ChangeContext,
    framework: str,
    user: User,
    db: Session,
):
    """Make an earlier revision's text the document's text again, as a new
    revision, so the text it replaces stays in the history."""
    fw = framework_parameter(framework)
    # Locked as a text save is, so the version checked is the one replaced.
    row = _by_id_or_404(db, IsmsDocument, str(document_id), "Document", lock=True)
    require_version(row.content_version, payload.expected_content_version, "document")
    revision = (
        db.query(IsmsDocumentRevision)
        .filter_by(document_id=row.id, version=version)
        .first()
    )
    if revision is None:
        raise DomainError(status_code=404, detail="Revision not found")
    # Stored text passes the sanitiser again, as any text saved now does.
    html = sanitize_rich_text_html(revision.content_html)
    if html == row.content_html:
        raise DomainError(
            status_code=409, detail=f"Version {version} matches the current text"
        )
    before = _document_out(db, row, fw)
    row.content_html = html
    row.content_version += 1
    row.updated_at = _utcnow()
    _save_document_revision(db, row, user, restored_from=version)
    db.flush()
    after = {**_document_out(db, row, fw), "restored_from_version": version}
    record_change(db, "document", row.id, "restored", before, after, user, context)
    db.commit()
    db.refresh(row)
    return _answer(db, row, fw)


def create_document(
    *,
    payload: DocumentPayload,
    context: ChangeContext,
    framework: str,
    user: User,
    db: Session,
):
    fw = framework_parameter(framework)
    dtype = (payload.document_type or "policy").strip().lower() or "policy"
    if dtype not in DOCUMENT_TYPES:
        raise DomainError(status_code=400, detail="Invalid document_type")
    row = IsmsDocument(
        title=clean_text(payload.title, max_len=256, required=True, label="title"),
        document_type=dtype,
        description=clean_text(payload.description, max_len=20000),
        external_url=clean_text(payload.external_url, max_len=2048) or None,
        folder_id=_document_folder(db, payload.folder_id),
        tags=_document_tags(payload.tags),
        content_html=sanitize_rich_text_html(payload.content_html or "")
        if payload.content_html
        else "",
        content_version=1 if payload.content_html else 0,
        owner_user_id=_owner(db, payload.owner_user_id),
        review_due_on=payload.review_due_on,
        review_notice_days=payload.review_notice_days,
        created_by_user_id=user.id,
        created_at=_utcnow(),
        updated_at=_utcnow(),
    )
    db.add(row)
    db.flush()
    if row.content_version:
        _save_document_revision(db, row, user)
    _apply_links(db, "document", row.id, fw, payload, user)
    after = _document_out(db, row, fw)
    record_change(db, "document", row.id, "created", None, after, user, context)
    review_dates.tell(db, REVIEW, row, actor=user, today=today_for_schedule())
    db.commit()
    db.refresh(row)
    return _answer(db, row, fw)


def list_documents(
    *, q: str, framework: str, limit: int, offset: int, user: User, db: Session
):
    fw = framework_parameter(framework)
    limit = max(1, min(int(limit or 200), 1000))
    offset = max(0, int(offset or 0))
    # Each document names the accounts that own it and uploaded its file.
    qry = db.query(IsmsDocument).options(
        selectinload(IsmsDocument.owner), selectinload(IsmsDocument.uploaded_by)
    )
    if q.strip():
        needle = f"%{q.strip()}%"
        qry = qry.filter(
            or_(
                IsmsDocument.title.ilike(needle),
                IsmsDocument.description.ilike(needle),
                IsmsDocument.external_url.ilike(needle),
            )
        )
    total = int(qry.count() or 0)
    rows = (
        qry.order_by(IsmsDocument.updated_at.desc(), IsmsDocument.title.asc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return _list_response([_answer(db, r, fw) for r in rows], total, limit, offset, fw)


def get_document(*, document_id: str, framework: str, user: User, db: Session):
    return _answer(
        db,
        _by_id_or_404(db, IsmsDocument, document_id, "Document"),
        framework_parameter(framework),
    )


def update_document(
    *,
    document_id: str,
    payload: DocumentPayload,
    context: ChangeContext,
    framework: str,
    user: User,
    db: Session,
):
    fw = framework_parameter(framework)
    # Saves of one document queue on its row, so each checks the version the
    # previous save committed.
    row = _by_id_or_404(db, IsmsDocument, document_id, "Document", lock=True)
    before = _document_out(db, row, fw)
    fields = set(payload.model_fields_set or set())
    if "title" in fields:
        row.title = clean_text(payload.title, max_len=256, required=True, label="title")
    if "document_type" in fields:
        dtype = (payload.document_type or "policy").strip().lower() or "policy"
        if dtype not in DOCUMENT_TYPES:
            raise DomainError(status_code=400, detail="Invalid document_type")
        row.document_type = dtype
    if "description" in fields:
        row.description = clean_text(payload.description, max_len=20000)
    if "external_url" in fields:
        row.external_url = clean_text(payload.external_url, max_len=2048) or None
    if "folder_id" in fields:
        row.folder_id = _document_folder(db, payload.folder_id)
    if "tags" in fields:
        row.tags = _document_tags(payload.tags)
    owner = (
        _owner(db, payload.owner_user_id)
        if "owner_user_id" in fields
        else row.owner_user_id
    )
    due = payload.review_due_on if "review_due_on" in fields else row.review_due_on
    if (owner, due) != (row.owner_user_id, row.review_due_on):
        # A new owner, or a new date, is told afresh.
        row.owner_user_id = owner
        row.review_due_on = due
        review_dates.moved(db, REVIEW, row)
    if "review_notice_days" in fields:
        row.review_notice_days = payload.review_notice_days
    if "content_html" in fields:
        require_version(
            row.content_version, payload.expected_content_version, "document"
        )
        html = sanitize_rich_text_html(payload.content_html or "")
        if html != (row.content_html or ""):
            row.content_html = html
            row.content_version += 1
            _save_document_revision(db, row, user)
    row.updated_at = _utcnow()
    db.add(row)
    db.flush()
    # The owner is read again, for the new account a save may name.
    db.expire(row, ["owner"])
    _apply_links(db, "document", row.id, fw, payload, user)
    after = _document_out(db, row, fw)
    record_change(db, "document", row.id, "updated", before, after, user, context)
    review_dates.tell(db, REVIEW, row, actor=user, today=today_for_schedule())
    db.commit()
    db.refresh(row)
    return _answer(db, row, fw)


def upload_document_file(
    *,
    document_id: str,
    content: BinaryIO,
    filename: str | None,
    content_type: str,
    framework: str,
    user: User,
    db: Session,
    context: ChangeContext,
):
    fw = framework_parameter(framework)
    # Locked so a concurrent replacement or deletion retires this file in turn.
    row = _by_id_or_404(db, IsmsDocument, document_id, "Document", lock=True)
    before = _document_out(db, row, fw)
    filename = kept_filename(filename, "isms-document")
    size = upload_size(content)
    if not size:
        raise DomainError(400, "Uploaded file is empty")
    if size > MAX_DOCUMENT_BYTES:
        raise DomainError(413, "ISMS document is too large")
    ext = safe_download_ext(os.path.splitext(filename)[1])
    stored = put_file(
        f"isms-documents/{row.id}/{uuid.uuid4()}{ext}", content, content_type
    )
    track_unpublished_object(db, stored.uri)

    evidence_retention.queue_object(
        db, row.storage_uri
    )  # the replaced file is no longer reachable
    now = _utcnow()
    row.storage_uri = stored.uri
    row.filename = filename
    row.content_type = content_type
    row.sha256 = stored.sha256
    row.size_bytes = stored.size_bytes
    row.uploaded_at = now
    row.uploaded_by_user_id = user.id
    row.updated_at = now
    db.add(row)
    db.flush()
    after = _document_out(db, row, fw)
    record_change(db, "document", row.id, "updated", before, after, user, context)
    db.commit()
    db.refresh(row)
    return {"ok": True, "document": _answer(db, row, fw)}


def document_file(*, db: Session, document_id: str):
    row = _by_id_or_404(db, IsmsDocument, document_id, "Document")
    if not row.storage_uri:
        raise DomainError(404, "No file uploaded")
    return (
        row.storage_uri,
        row.filename or "isms-document",
        row.content_type or "application/octet-stream",
    )


def delete_document(
    *, document_id: str, context: ChangeContext, framework: str, user: User, db: Session
):
    fw = framework_parameter(framework)
    row = _by_id_or_404(db, IsmsDocument, document_id, "Document", lock=True)
    if (
        db.query(BookStackSectionEvidence.id)
        .filter(BookStackSectionEvidence.document_id == row.id)
        .first()
    ):
        raise DomainError(
            status_code=409,
            detail="This document has captured BookStack policy evidence and cannot be deleted",
        )
    before = _document_out(db, row, fw)
    record_change(db, "document", row.id, "deleted", before, None, user, context)
    _delete_entity_links(db, "document", row.id, fw)
    inbox.forget(db, REVIEW.kind, row.id)

    evidence_retention.queue_object(db, row.storage_uri)
    db.delete(row)
    db.commit()
    return {"ok": True}
