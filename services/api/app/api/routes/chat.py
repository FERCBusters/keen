"""Keen chat: each person's conversations, uploads and change approvals, and
the administrators' review of every conversation and retention setting.

Every conversation route needs KEEN_CHAT_ENABLED and the chat.use permission
(administrators hold it), and reaches only the signed-in person's own
conversations. An MCP connection never reaches these routes: its in-process
requests reach only the tools' routes, and ``can_chat`` refuses an account
narrowed to a connection's scopes. Sending a message or answering a change
runs a turn (app.api.chat.agent) and returns the conversation as it then
stands.
"""

from __future__ import annotations

from fastapi import Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import JSONResponse
from mosp.api.routing import Router
from mosp.security.auth import require_admin, require_authenticated
from mosp.security.client_ip import request_ip
from mosp.security.permissions import permission_refused
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.api.chat import agent
from app.core.config import settings
from app.db.models import User
from app.db.session import get_db
from app.security.permissions import can_chat
from app.services.chat import store
from app.services.chat.store import DecisionIn, MessageIn, RetentionIn

router = Router()


def require_chat(request: Request, db: Session = Depends(get_db)) -> User:
    if not settings.chat_enabled:
        raise HTTPException(404, "Keen chat is not enabled")
    user = require_authenticated(request)
    if not can_chat(db, user):
        raise permission_refused("chat.use")
    return user


def _rendered(view: dict) -> JSONResponse:
    """A conversation, rendered where it is read: in a worker thread, never on
    the event loop every request shares. It holds JSON values only, so it is
    rendered without FastAPI's encoder, which walks every value in Python."""
    return JSONResponse(view)


def _view(db: Session, *, user: User, conversation_id: str) -> JSONResponse:
    return _rendered(store.view(db, user=user, conversation_id=conversation_id))


@router.get("/v1/chat/conversations")
def conversations(user: User = Depends(require_chat), db: Session = Depends(get_db)):
    return store.listing(db, user=user)


@router.post("/v1/chat/conversations", status_code=201)
def start(user: User = Depends(require_chat), db: Session = Depends(get_db)):
    return store.create(db, user=user)


@router.get("/v1/chat/conversations/{conversation_id}")
def conversation(
    conversation_id: str,
    user: User = Depends(require_chat),
    db: Session = Depends(get_db),
):
    return _rendered(store.view(db, user=user, conversation_id=conversation_id))


@router.delete("/v1/chat/conversations/{conversation_id}")
def delete(
    conversation_id: str,
    user: User = Depends(require_chat),
    db: Session = Depends(get_db),
):
    return store.delete(db, user=user, conversation_id=conversation_id)


@router.post("/v1/chat/conversations/{conversation_id}/messages")
async def send(
    conversation_id: str,
    payload: MessageIn,
    request: Request,
    user: User = Depends(require_chat),
    db: Session = Depends(get_db),
):
    started = await run_in_threadpool(
        store.begin_turn,
        db,
        user=user,
        conversation_id=conversation_id,
        text=payload.text,
    )
    await agent.converse(
        db,
        user=user,
        conversation_id=started,
        client_ip=request_ip(request) or "127.0.0.1",
    )
    return await run_in_threadpool(_view, db, user=user, conversation_id=started)


@router.post("/v1/chat/conversations/{conversation_id}/changes/{message_id}")
async def decide(
    conversation_id: str,
    message_id: str,
    payload: DecisionIn,
    request: Request,
    user: User = Depends(require_chat),
    db: Session = Depends(get_db),
):
    change = await run_in_threadpool(
        store.begin_decision,
        db,
        user=user,
        conversation_id=conversation_id,
        message_id=message_id,
        approve=payload.approve,
    )
    await agent.converse(
        db,
        user=user,
        conversation_id=conversation_id,
        client_ip=request_ip(request) or "127.0.0.1",
        change=change,
    )
    return await run_in_threadpool(
        _view, db, user=user, conversation_id=conversation_id
    )


@router.post("/v1/chat/conversations/{conversation_id}/uploads", status_code=201)
def upload(
    conversation_id: str,
    file: UploadFile = File(...),
    user: User = Depends(require_chat),
    db: Session = Depends(get_db),
):
    # One byte past the limit is enough to refuse a larger file.
    data = file.file.read(store.MAX_UPLOAD_BYTES + 1)
    return store.upload(
        db,
        user=user,
        conversation_id=conversation_id,
        filename=file.filename,
        data=data,
    )


@router.delete("/v1/chat/conversations/{conversation_id}/uploads/{upload_id}")
def remove_upload(
    conversation_id: str,
    upload_id: str,
    user: User = Depends(require_chat),
    db: Session = Depends(get_db),
):
    return store.remove_upload(
        db, user=user, conversation_id=conversation_id, upload_id=upload_id
    )


# Administrators read every person's conversations, whether or not Keen chat
# is enabled, and change none of them; the audit trail records each read.
@router.get("/v1/admin/chat/conversations")
def every_conversation(
    username: str = Query("", max_length=128),
    offset: int = Query(0, ge=0, le=100_000),
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    return store.all_conversations(db, username=username, offset=offset)


@router.get("/v1/admin/chat/conversations/{conversation_id}")
def review_conversation(
    conversation_id: str,
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    return _rendered(store.review(db, conversation_id=conversation_id))


@router.get("/v1/admin/chat-retention")
def retention(user: User = Depends(require_admin), db: Session = Depends(get_db)):
    return store.retention(db)


@router.put("/v1/admin/chat-retention")
def set_retention(
    payload: RetentionIn,
    user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    return store.set_retention(db, user=user, payload=payload)
