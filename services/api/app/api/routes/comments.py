from __future__ import annotations

from typing import Any

from fastapi import Depends, Request
from mosp.api.context import change_context
from mosp.api.errors import json_object
from mosp.api.routing import Router
from mosp.api.uploads import upload_inputs
from mosp.security.auth import require_authenticated
from mosp.security.redaction import storable
from mosp.services.uploads import Upload
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.db.session import get_db
from app.services.comments import threads as service

router = Router()


@router.get("/v1/comments")
def list_comments(
    request: Request, view: str | None = None, db: Session = Depends(get_db)
):
    """The threads the signed-in person follows: unread, all or their own."""
    require_authenticated(request)
    return service.list_comments(view=view, context=change_context(request), db=db)


@router.get("/v1/comments/summary")
def comments_summary(request: Request, db: Session = Depends(get_db)):
    require_authenticated(request)
    return service.unread_count(context=change_context(request), db=db)


@router.post("/v1/comments/mark-all-seen")
def mark_all_comments_seen(request: Request, db: Session = Depends(get_db)):
    require_authenticated(request)
    return service.mark_all_seen(context=change_context(request), db=db)


@router.get("/v1/comments/entities/{entity_type}/{entity_id}")
def list_record_comments(
    entity_type: str, entity_id: str, request: Request, db: Session = Depends(get_db)
):
    require_authenticated(request)
    return service.list_record_comments(
        target_type=entity_type,
        target_id=entity_id,
        context=change_context(request),
        db=db,
    )


@router.post("/v1/comments/entities/{entity_type}/{entity_id}")
async def create_comment(
    entity_type: str, entity_id: str, request: Request, db: Session = Depends(get_db)
):
    require_authenticated(request)
    body, files = await comment_input(request)
    context = change_context(request)
    return await run_in_threadpool(
        lambda: service.create_comment(
            target_type=entity_type,
            target_id=entity_id,
            context=context,
            db=db,
            body=body,
            files=files,
        )
    )


@router.post("/v1/comments/entities/{entity_type}/{entity_id}/mark-seen")
def mark_record_comments_seen(
    entity_type: str, entity_id: str, request: Request, db: Session = Depends(get_db)
):
    require_authenticated(request)
    return service.mark_record_seen(
        target_type=entity_type,
        target_id=entity_id,
        context=change_context(request),
        db=db,
    )


@router.post("/v1/comments/{thread_id}/posts")
async def reply_to_comment(
    thread_id: str, request: Request, db: Session = Depends(get_db)
):
    require_authenticated(request)
    body, files = await comment_input(request)
    context = change_context(request)
    return await run_in_threadpool(
        lambda: service.reply(
            thread_id=thread_id,
            context=context,
            db=db,
            body=body,
            files=files,
        )
    )


@router.delete("/v1/comments/{thread_id}")
def delete_comment_thread(
    thread_id: str, request: Request, db: Session = Depends(get_db)
):
    require_authenticated(request)
    return service.delete_thread(
        thread_id=thread_id, context=change_context(request), db=db
    )


async def comment_input(request: Request) -> tuple[Any, list[Upload]]:
    """A post's text and files: a JSON object with ``body``, or a form with
    ``body`` and ``attachments``."""
    if request.headers.get("content-type", "").startswith("application/json"):
        data = await json_object(request)
        return data.get("body"), []
    form = await request.form()
    body = form.get("body")
    # Decoded JSON bodies receive the same NUL replacement.
    text = storable(body) if isinstance(body, str) else None
    return text, upload_inputs(form.getlist("attachments"))
