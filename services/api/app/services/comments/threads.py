"""Comment threads: reading, posting and replying, and who is notified.

Anyone who reads a record reads every thread on it, and a person holding
``comment.create`` starts a thread on any record they read. A thread's author
and the record's responders (``targets.is_responder``) reply to it, and
``comment.delete`` removes a thread with its posts.

A person is notified of a thread they started or posted in, and of every
thread on a record they respond to, while they can read the record. A thread
is unread for them while its latest post is newer than their reading of it:
their own post or a visit to the record's Comments tab reads it, and "Mark
all as read" reads every thread at once.

Posts on evidence threads may carry attachments, stored as artifacts of the
event, so they are read and downloaded with the event's own access.
"""

from __future__ import annotations

import os
import tempfile
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from mosp.core.datetime_utils import utc_now_naive
from mosp.core.identifiers import try_uuid
from mosp.security.permissions import has_permission
from mosp.security.roles import is_effective_admin
from mosp.services.activity_log import record_action
from mosp.services.context import ChangeContext, signed_in_user
from mosp.services.errors import DomainError
from mosp.services.text import clean_text
from mosp.services.uploads import Upload
from sqlalchemy import ColumnElement, Select, and_, exists, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.db.models import (
    Artifact,
    CommentPost,
    CommentPostAttachment,
    CommentRead,
    CommentThread,
    User,
)
from app.db.session import track_unpublished_object
from app.services.events import COMMENT_ATTACHMENT_KIND
from app.services.features import state as feature_state
from app.storage.filenames import safe_download_ext
from app.storage.s3 import put_bytes

from .targets import (
    BY_KEY,
    TARGETS,
    Target,
    can_read,
    is_responder,
    readable_condition,
    responder_condition,
)

COMMENT_CREATE_PERMISSION = "comment.create"
COMMENT_DELETE_PERMISSION = "comment.delete"
MAX_BODY_CHARS = 10000
# A record holds at most this many threads, and a thread this many posts, so
# a record's Comments tab reads a bounded amount.
MAX_THREADS_PER_RECORD = 100
MAX_POSTS_PER_THREAD = 100
MAX_ATTACHMENTS = 10
MAX_ATTACHMENT_BYTES = 40 * 1024 * 1024
# A list shows this many of the latest threads; a count stops here.
LIST_LIMIT = 200
COUNT_LIMIT = 1000
VIEWS = ("unread", "all", "mine")


def _now() -> datetime:
    return utc_now_naive()


# --- Records -------------------------------------------------------------------


def enabled_targets(db: Session) -> tuple[Target, ...]:
    """The record types that take comments while their features are on."""
    features = feature_state(db)
    if not features.enabled("comments"):
        return ()
    return tuple(kind for kind in TARGETS if features.enabled(kind.feature))


def _kind(db: Session, target_type: str) -> Target:
    kind = BY_KEY.get(str(target_type or "").strip().lower())
    if kind is None:
        raise DomainError(400, "Unsupported comment record type")
    features = feature_state(db)
    features.require("comments", kind.feature)
    return kind


def _readable(db: Session, user: User, kind: Target, record_id: uuid.UUID, lock: bool):
    """The record when it exists and the person can read it, else None."""
    row = db.get(kind.model, record_id, with_for_update=lock)
    return row if row is not None and can_read(db, user, kind, row) else None


def _record(
    db: Session, user: User, target_type: str, target_id: Any, *, lock: bool = False
):
    """The record a thread is on, when the person can read it. ``lock`` holds
    the record's row until the transaction ends, so threads are started on it
    one at a time."""
    kind = _kind(db, target_type)
    record_id = target_id if isinstance(target_id, uuid.UUID) else try_uuid(target_id)
    if record_id is None:
        raise DomainError(400, "Invalid record id")
    row = _readable(db, user, kind, record_id, lock)
    if row is None:
        raise DomainError(404, "Record not found")
    return kind, row


def _thread(db: Session, user: User, thread_id: Any, *, lock: bool = False):
    """The thread with its record, when the person can read the record."""
    tid = thread_id if isinstance(thread_id, uuid.UUID) else try_uuid(thread_id)
    if tid is None:
        raise DomainError(400, "Invalid thread id")
    query = db.query(CommentThread).filter(CommentThread.id == tid)
    thread = (query.with_for_update() if lock else query).one_or_none()
    if thread is None:
        raise DomainError(404, "Thread not found")
    kind = _kind(db, thread.target_type)
    row = _readable(db, user, kind, thread.target_id, False)
    if row is None:
        raise DomainError(404, "Thread not found")
    return thread, kind, row


def thread_label(thread: CommentThread) -> str:
    """How a thread names its record in lists and notifications."""
    kind = BY_KEY.get(thread.target_type)
    prefix = kind.label if kind else "Record"
    parts = [
        p
        for p in (
            (thread.target_ref or "").strip(),
            (thread.target_title or "").strip(),
        )
        if p
    ]
    return f"{prefix}: {' - '.join(parts)}" if parts else prefix


def _url(thread: CommentThread) -> str:
    kind = BY_KEY.get(thread.target_type)
    if kind is None:
        return "/comments.html"
    return kind.url(thread.target_id, thread.id)


def _can_create(db: Session, user: User) -> bool:
    return is_effective_admin(db, user) or has_permission(
        db, user, COMMENT_CREATE_PERMISSION
    )


def _can_delete(db: Session, user: User) -> bool:
    return is_effective_admin(db, user) or has_permission(
        db, user, COMMENT_DELETE_PERMISSION
    )


def _body(raw: Any) -> str:
    return clean_text(
        raw if isinstance(raw, str) else None,
        max_len=MAX_BODY_CHARS,
        required=True,
        label="Comment",
    )


# --- Reading ---------------------------------------------------------------------


def _seen(user: User) -> ColumnElement[Any]:
    """When the person last read a thread, joined with CommentRead."""
    return func.coalesce(
        CommentRead.seen_at,
        user.comments_seen_before or user.created_at,
    )


def _read_join(query: Select, user: User) -> Select:
    return query.outerjoin(
        CommentRead,
        and_(CommentRead.thread_id == CommentThread.id, CommentRead.user_id == user.id),
    )


def _mark_read(db: Session, user: User, thread_ids: list[uuid.UUID], when: datetime):
    if not thread_ids:
        return
    statement = insert(CommentRead).values(
        [{"thread_id": tid, "user_id": user.id, "seen_at": when} for tid in thread_ids]
    )
    db.execute(
        statement.on_conflict_do_update(
            index_elements=[CommentRead.thread_id, CommentRead.user_id],
            set_={
                "seen_at": func.greatest(
                    CommentRead.seen_at, statement.excluded.seen_at
                )
            },
        )
    )


def _usernames(db: Session, ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not ids:
        return {}
    return {
        row.id: row.username
        for row in db.query(User.id, User.username).filter(User.id.in_(ids))
    }


def _attachments(db: Session, post_ids: list[uuid.UUID]) -> dict[uuid.UUID, list]:
    out: dict[uuid.UUID, list] = {}
    if not post_ids:
        return out
    rows = (
        db.query(CommentPostAttachment, Artifact)
        .join(Artifact, Artifact.id == CommentPostAttachment.artifact_id)
        .filter(CommentPostAttachment.post_id.in_(post_ids))
        .order_by(CommentPostAttachment.created_at.asc())
        .all()
    )
    for attachment, artifact in rows:
        out.setdefault(attachment.post_id, []).append(
            {
                "artifact_id": str(artifact.id),
                "filename": (artifact.meta or {}).get("filename"),
                "content_type": artifact.content_type,
                "size_bytes": artifact.size_bytes,
                "download_url": f"/api/v1/artifacts/{artifact.id}/download",
            }
        )
    return out


def list_record_comments(
    *, target_type: str, target_id: str, context: ChangeContext, db: Session
):
    user = signed_in_user(context)
    kind, row = _record(db, user, target_type, target_id)
    responder = is_responder(db, user, kind, row)
    seen = _seen(user).label("seen")
    rows = db.execute(
        _read_join(select(CommentThread, seen), user)
        .where(CommentThread.target_type == kind.key, CommentThread.target_id == row.id)
        .order_by(CommentThread.created_at.asc(), CommentThread.id.asc())
    ).all()
    threads = [thread for thread, _ in rows]
    posts = (
        db.query(CommentPost)
        .filter(CommentPost.thread_id.in_([t.id for t in threads]))
        .order_by(CommentPost.created_at.asc(), CommentPost.id.asc())
        .all()
        if threads
        else []
    )
    by_thread: dict[uuid.UUID, list[CommentPost]] = {}
    for post in posts:
        by_thread.setdefault(post.thread_id, []).append(post)
    names = _usernames(
        db,
        {t.created_by_user_id for t in threads if t.created_by_user_id}
        | {p.author_user_id for p in posts if p.author_user_id},
    )
    files = _attachments(db, [p.id for p in posts]) if kind.key == "event" else {}

    def post_out(post: CommentPost) -> dict:
        return {
            "id": str(post.id),
            "body": post.body,
            "author_user_id": str(post.author_user_id) if post.author_user_id else None,
            "author_username": names.get(post.author_user_id, "")
            if post.author_user_id
            else "",
            "created_at": post.created_at.isoformat(),
            "attachments": files.get(post.id, []),
        }

    return {
        "target_type": kind.key,
        "target_id": str(row.id),
        "can_comment": _can_create(db, user),
        "can_delete": _can_delete(db, user),
        "attachments": kind.key == "event",
        "threads": [
            {
                "id": str(thread.id),
                "target_type": thread.target_type,
                "target_id": str(thread.target_id),
                "created_by_user_id": str(thread.created_by_user_id)
                if thread.created_by_user_id
                else None,
                "created_by_username": names.get(thread.created_by_user_id, "")
                if thread.created_by_user_id
                else "",
                "created_at": thread.created_at.isoformat(),
                "updated_at": thread.updated_at.isoformat(),
                "unread": thread.updated_at > when,
                "can_reply": responder or thread.created_by_user_id == user.id,
                "posts": [post_out(p) for p in by_thread.get(thread.id, [])],
            }
            for thread, when in rows
        ],
    }


def _involved(user: User) -> ColumnElement[bool]:
    """The threads a person started or posted in."""
    return or_(
        CommentThread.created_by_user_id == user.id,
        exists(
            select(CommentPost.id).where(
                CommentPost.thread_id == CommentThread.id,
                CommentPost.author_user_id == user.id,
            )
        ),
    )


def _followed(db: Session, user: User, view: str) -> Select:
    """The threads a person is notified of, newest activity first, with
    when they last read each."""
    kinds = enabled_targets(db)
    seen = _seen(user).label("seen")
    query = _read_join(select(CommentThread, seen), user).where(
        readable_condition(db, user, kinds)
    )
    if view == "mine":
        query = query.where(_involved(user))
    else:
        query = query.where(or_(responder_condition(db, user, kinds), _involved(user)))
    if view == "unread":
        query = query.where(CommentThread.updated_at > seen)
    return query.order_by(CommentThread.updated_at.desc(), CommentThread.id.desc())


def unread_count(*, context: ChangeContext, db: Session) -> dict:
    user = signed_in_user(context)
    followed = _followed(db, user, "unread").limit(COUNT_LIMIT).subquery()
    return {
        "unread_count": int(db.scalar(select(func.count()).select_from(followed)) or 0)
    }


def list_comments(*, view: str | None, context: ChangeContext, db: Session) -> dict:
    """The threads a person follows: ``unread`` (the default), ``all`` or
    ``mine``, the threads they started or posted in."""
    user = signed_in_user(context)
    chosen = str(view or "unread").strip().lower()
    if chosen not in VIEWS:
        raise DomainError(400, "Unknown comments view")
    rows = db.execute(_followed(db, user, chosen).limit(LIST_LIMIT)).all()
    threads = [thread for thread, _ in rows]
    counts: dict[uuid.UUID, int] = {
        row.thread_id: row.posts
        for row in db.execute(
            select(CommentPost.thread_id, func.count(CommentPost.id).label("posts"))
            .where(CommentPost.thread_id.in_([t.id for t in threads]))
            .group_by(CommentPost.thread_id)
        )
    }
    names = _usernames(
        db, {t.created_by_user_id for t in threads if t.created_by_user_id}
    )
    return {
        "view": chosen,
        "can_delete": _can_delete(db, user),
        "items": [
            {
                "thread_id": str(thread.id),
                "target_type": thread.target_type,
                "target_id": str(thread.target_id),
                "target_ref": thread.target_ref,
                "target_title": thread.target_title,
                "target_label": thread_label(thread),
                "target_url": _url(thread),
                "created_by_username": names.get(thread.created_by_user_id, "")
                if thread.created_by_user_id
                else "",
                "created_at": thread.created_at.isoformat(),
                "updated_at": thread.updated_at.isoformat(),
                "posts": counts.get(thread.id, 0),
                "unread": thread.updated_at > when,
            }
            for thread, when in rows
        ],
    }


# --- Writing ---------------------------------------------------------------------


def _store_attachments(
    db: Session,
    *,
    event_id: uuid.UUID,
    thread_id: uuid.UUID,
    post_id: uuid.UUID,
    files: list[Upload],
    captured_by: str,
) -> list[uuid.UUID]:
    """Store a post's files as artifacts of the event, all or none."""
    if len(files) > MAX_ATTACHMENTS:
        raise DomainError(400, f"At most {MAX_ATTACHMENTS} attachments are allowed")
    now = _now()
    out: list[uuid.UUID] = []
    # Every file is checked before any is stored, one at a time on disk so the
    # batch is never held in memory together.
    with tempfile.TemporaryDirectory(prefix="keen_comment_") as temporary:
        staged = []
        for index, upload in enumerate(files):
            data = upload.read(MAX_ATTACHMENT_BYTES + 1)
            if len(data) > MAX_ATTACHMENT_BYTES:
                raise DomainError(413, "Comment attachment is too large")
            if not data:
                continue
            if not valid_file_magic(data, upload.content_type, upload.filename):
                raise DomainError(
                    400,
                    "Invalid file type: file content does not match declared content-type",
                )
            path = Path(temporary) / str(index)
            path.write_bytes(data)
            staged.append((path, upload.filename, upload.content_type))
            del data
        for path, filename, content_type in staged:
            ext = safe_download_ext(os.path.splitext(filename)[1])
            key = (
                f"comments/{now:%Y-%m-%d}/{event_id}/{thread_id}/{post_id}/"
                f"{uuid.uuid4()}{ext}"
            )
            stored = put_bytes(key, path.read_bytes(), content_type)
            track_unpublished_object(db, stored.uri)
            artifact = Artifact(
                event_id=event_id,
                kind=COMMENT_ATTACHMENT_KIND,
                storage_uri=stored.uri,
                sha256=stored.sha256,
                content_type=content_type,
                size_bytes=stored.size_bytes,
                captured_at=now,
                captured_by=captured_by,
                meta={
                    "filename": filename,
                    "thread_id": str(thread_id),
                    "post_id": str(post_id),
                },
            )
            db.add(artifact)
            db.flush()
            db.add(
                CommentPostAttachment(
                    post_id=post_id, artifact_id=artifact.id, created_at=now
                )
            )
            out.append(artifact.id)
    return out


def _post(
    db: Session,
    *,
    user: User,
    kind: Target,
    thread: CommentThread,
    body: str,
    files: list[Upload],
) -> tuple[CommentPost, int]:
    if files and kind.key != "event":
        raise DomainError(400, "Attachments are only supported on evidence comments")
    now = _now()
    post = CommentPost(
        thread_id=thread.id, author_user_id=user.id, body=body, created_at=now
    )
    db.add(post)
    db.flush()
    stored = (
        _store_attachments(
            db,
            event_id=thread.target_id,
            thread_id=thread.id,
            post_id=post.id,
            files=files,
            captured_by=f"keen:comment:{user.username}",
        )
        if files
        else []
    )
    thread.updated_at = now
    # Whoever posts has read the thread up to their post.
    _mark_read(db, user, [thread.id], now)
    return post, len(stored)


def _queue_webhooks(task_name: str, thread: CommentThread, post: CommentPost):
    # Best effort: a webhook that cannot be queued never fails the post.
    try:
        from app.worker import tasks

        getattr(tasks, task_name).delay(str(thread.id), str(post.id))
    except Exception:
        pass


def create_comment(
    *,
    target_type: str,
    target_id: str,
    context: ChangeContext,
    db: Session,
    body: Any,
    files: list[Upload],
) -> dict:
    user = signed_in_user(context)
    if not _can_create(db, user):
        raise DomainError(403, "comment.create permission required")
    text = _body(body)
    kind, row = _record(db, user, target_type, target_id, lock=True)
    held = db.scalar(
        select(func.count(CommentThread.id)).where(
            CommentThread.target_type == kind.key, CommentThread.target_id == row.id
        )
    )
    if int(held or 0) >= MAX_THREADS_PER_RECORD:
        raise DomainError(
            400, f"A record holds up to {MAX_THREADS_PER_RECORD} comment threads"
        )
    ref, title = kind.names(row)
    now = _now()
    thread = CommentThread(
        target_type=kind.key,
        target_id=row.id,
        target_ref=(ref or "")[:128],
        target_title=(title or "")[:512],
        created_by_user_id=user.id,
        created_at=now,
        updated_at=now,
    )
    db.add(thread)
    db.flush()
    post, attachments = _post(
        db, user=user, kind=kind, thread=thread, body=text, files=files
    )
    record_action(
        db,
        context,
        user,
        "comment_thread_created",
        {
            "target_type": kind.key,
            "target_id": row.id,
            "thread_id": thread.id,
            "post_id": post.id,
            "attachments": attachments,
        },
    )
    db.commit()
    _queue_webhooks("send_comment_webhooks_task", thread, post)
    return {"thread_id": str(thread.id), "post_id": str(post.id)}


def reply(
    *,
    thread_id: str,
    context: ChangeContext,
    db: Session,
    body: Any,
    files: list[Upload],
) -> dict:
    user = signed_in_user(context)
    # The row lock keeps replies to one thread in order.
    thread, kind, row = _thread(db, user, thread_id, lock=True)
    if thread.created_by_user_id != user.id and not is_responder(db, user, kind, row):
        raise DomainError(
            403,
            "The thread's author and the people who manage the record reply to it",
        )
    text = _body(body)
    held = db.scalar(
        select(func.count(CommentPost.id)).where(CommentPost.thread_id == thread.id)
    )
    if int(held or 0) >= MAX_POSTS_PER_THREAD:
        raise DomainError(400, f"A thread holds up to {MAX_POSTS_PER_THREAD} posts")
    post, attachments = _post(
        db, user=user, kind=kind, thread=thread, body=text, files=files
    )
    record_action(
        db,
        context,
        user,
        "comment_replied",
        {
            "target_type": kind.key,
            "target_id": row.id,
            "thread_id": thread.id,
            "post_id": post.id,
            "attachments": attachments,
        },
    )
    db.commit()
    _queue_webhooks("send_comment_reply_webhooks_task", thread, post)
    return {"thread_id": str(thread.id), "post_id": str(post.id)}


def delete_thread(*, thread_id: str, context: ChangeContext, db: Session) -> dict:
    user = signed_in_user(context)
    if not _can_delete(db, user):
        raise DomainError(403, "comment.delete permission required")
    thread, kind, row = _thread(db, user, thread_id, lock=True)
    attached = (
        db.query(CommentPostAttachment, Artifact)
        .join(Artifact, Artifact.id == CommentPostAttachment.artifact_id)
        .join(CommentPost, CommentPost.id == CommentPostAttachment.post_id)
        .filter(CommentPost.thread_id == thread.id)
        .all()
    )
    posts = db.scalar(
        select(func.count(CommentPost.id)).where(CommentPost.thread_id == thread.id)
    )
    from app.services.evidence_retention import queue_object

    for attachment, _artifact in attached:
        db.delete(attachment)
    db.flush()
    for artifact in {
        a.id: a for _, a in attached if a.kind == COMMENT_ATTACHMENT_KIND
    }.values():
        # The stored file goes too; the cleanup worker keeps a shared object.
        queue_object(db, artifact.storage_uri)
        db.delete(artifact)
    record_action(
        db,
        context,
        user,
        "comment_thread_deleted",
        {
            "target_type": kind.key,
            "target_id": row.id,
            "thread_id": thread.id,
            "posts": int(posts or 0),
            "attachments": len(attached),
        },
    )
    db.delete(thread)
    db.commit()
    return {"thread_id": str(thread.id), "deleted": True}


def mark_record_seen(
    *, target_type: str, target_id: str, context: ChangeContext, db: Session
) -> dict:
    """Read every thread on the record."""
    user = signed_in_user(context)
    kind, row = _record(db, user, target_type, target_id)
    ids = list(
        db.scalars(
            select(CommentThread.id).where(
                CommentThread.target_type == kind.key, CommentThread.target_id == row.id
            )
        )
    )
    _mark_read(db, user, ids, _now())
    db.commit()
    return {"marked": len(ids)}


def mark_all_seen(*, context: ChangeContext, db: Session) -> dict:
    """Read every thread there is, as of now."""
    user = signed_in_user(context)
    db.query(User).filter(User.id == user.id).update(
        {User.comments_seen_before: _now()}, synchronize_session=False
    )
    db.query(CommentRead).filter(CommentRead.user_id == user.id).delete(
        synchronize_session=False
    )
    db.commit()
    return {"unread_count": 0}


# --- Attachment types ---------------------------------------------------------------

# Each allowed type with its leading bytes, or None for text checked as UTF-8.
_SIGNATURES: tuple[tuple[bytes | None, frozenset[str], frozenset[str]], ...] = (
    (b"%PDF-", frozenset({"application/pdf"}), frozenset({".pdf"})),
    (b"\x89PNG\r\n\x1a\n", frozenset({"image/png"}), frozenset({".png"})),
    (
        b"\xff\xd8\xff",
        frozenset({"image/jpeg", "image/jpg"}),
        frozenset({".jpg", ".jpeg"}),
    ),
    (b"GIF87a", frozenset({"image/gif"}), frozenset({".gif"})),
    (b"GIF89a", frozenset({"image/gif"}), frozenset({".gif"})),
    (
        b"PK\x03\x04",
        frozenset(
            {
                "application/zip",
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            }
        ),
        frozenset({".zip", ".docx", ".xlsx", ".pptx"}),
    ),
    (
        b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",
        frozenset(
            {
                "application/msword",
                "application/vnd.ms-word.document.82",
                "application/vnd.ms-excel",
            }
        ),
        frozenset({".doc", ".xls"}),
    ),
    (
        None,
        frozenset({"text/plain", "text/csv", "text/xml", "application/json"}),
        frozenset({".txt", ".csv", ".xml", ".json", ".yml", ".yaml"}),
    ),
    (None, frozenset({"text/html"}), frozenset({".html", ".htm"})),
)


def valid_file_magic(data: bytes, content_type: str, filename: str) -> bool:
    """Whether a file's content is of the type it declares.

    A file declared only as ``application/octet-stream`` (or with no type) is
    judged by its extension instead. Text types need UTF-8 text, or an
    extension of the type.
    """
    if len(data) < 4:
        return False
    ext = os.path.splitext(filename)[1].lower()

    def matches(magic: bytes | None, exts: frozenset[str]) -> bool:
        if magic is not None:
            return data.startswith(magic)
        try:
            data[:1024].decode("utf-8")
            return True
        except UnicodeDecodeError:
            return ext in exts

    if any(
        content_type in types and matches(magic, exts)
        for magic, types, exts in _SIGNATURES
    ):
        return True
    if content_type in ("", "application/octet-stream"):
        return any(
            ext in exts and (magic is None or data.startswith(magic))
            for magic, _types, exts in _SIGNATURES
        )
    return False
