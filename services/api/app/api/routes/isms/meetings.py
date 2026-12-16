"""HTTP adapters for ISMS meetings."""

from __future__ import annotations

from fastapi import Depends, Request
from mosp.api.routing import Router
from mosp.security.auth import require_authenticated
from mosp.services.context import ChangeContext
from sqlalchemy.orm import Session

from app.api.dependencies.guards import require_isms_manage, require_isms_read
from app.core.config import settings
from app.db.session import get_db
from app.services.isms import meetings as service
from app.services.isms.schemas import MeetingPayload
from app.services.text_revisions import RestorePayload

router = Router()


@router.post("/v1/isms/meetings")
def create_meeting(
    payload: MeetingPayload,
    request: Request,
    framework: str = settings.default_framework_slug,
    user=Depends(require_isms_manage),
    db: Session = Depends(get_db),
):
    return service.create_meeting(
        payload=payload,
        context=ChangeContext(method=request.method, path=request.url.path),
        framework=framework,
        user=user,
        db=db,
    )


@router.get("/v1/isms/meetings")
def list_meetings(
    framework: str = settings.default_framework_slug,
    user=Depends(require_isms_read),
    db: Session = Depends(get_db),
):
    return service.list_meetings(framework=framework, user=user, db=db)


@router.get("/v1/isms/meetings/{meeting_id}")
def get_meeting(
    meeting_id: str,
    framework: str = settings.default_framework_slug,
    # isms.read, or being recorded on the meeting (checked by the service).
    user=Depends(require_authenticated),
    db: Session = Depends(get_db),
):
    return service.get_meeting(
        meeting_id=meeting_id, framework=framework, user=user, db=db
    )


@router.patch("/v1/isms/meetings/{meeting_id}")
def update_meeting(
    meeting_id: str,
    payload: MeetingPayload,
    request: Request,
    framework: str = settings.default_framework_slug,
    user=Depends(require_isms_manage),
    db: Session = Depends(get_db),
):
    return service.update_meeting(
        meeting_id=meeting_id,
        payload=payload,
        context=ChangeContext(method=request.method, path=request.url.path),
        framework=framework,
        user=user,
        db=db,
    )


@router.get("/v1/isms/meetings/{meeting_id}/revisions")
def list_meeting_revisions(
    meeting_id: str,
    # ISMS readers, who read the meeting's change history.
    user=Depends(require_isms_read),
    db: Session = Depends(get_db),
):
    return service.list_meeting_revisions(meeting_id=meeting_id, user=user, db=db)


@router.get("/v1/isms/meetings/{meeting_id}/revisions/{version}")
def get_meeting_revision(
    meeting_id: str,
    version: int,
    user=Depends(require_isms_read),
    db: Session = Depends(get_db),
):
    return service.get_meeting_revision(
        meeting_id=meeting_id, version=version, user=user, db=db
    )


@router.post("/v1/isms/meetings/{meeting_id}/revisions/{version}/restore")
def restore_meeting_revision(
    meeting_id: str,
    version: int,
    payload: RestorePayload,
    request: Request,
    framework: str = settings.default_framework_slug,
    user=Depends(require_isms_manage),
    db: Session = Depends(get_db),
):
    return service.restore_meeting_revision(
        meeting_id=meeting_id,
        version=version,
        payload=payload,
        context=ChangeContext(method=request.method, path=request.url.path),
        framework=framework,
        user=user,
        db=db,
    )


@router.delete("/v1/isms/meetings/{meeting_id}")
def delete_meeting(
    meeting_id: str,
    request: Request,
    framework: str = settings.default_framework_slug,
    user=Depends(require_isms_manage),
    db: Session = Depends(get_db),
):
    return service.delete_meeting(
        meeting_id=meeting_id,
        context=ChangeContext(method=request.method, path=request.url.path),
        framework=framework,
        user=user,
        db=db,
    )
