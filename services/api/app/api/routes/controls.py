from __future__ import annotations

from fastapi import Depends, Request
from mosp.api.routing import Router
from mosp.security.auth import require_authenticated
from sqlalchemy.orm import Session

from app.api.dependencies.events import require_events_read
from app.core.config import settings
from app.db.session import get_db
from app.services import controls as service

router = Router()


@router.get("/v1/controls")
def list_controls(
    framework: str = settings.default_framework_slug,
    limit: int = 500,
    offset: int = 0,
    db: Session = Depends(get_db),
):
    return service.list_controls(framework=framework, limit=limit, offset=offset, db=db)


@router.get("/v1/controls/{control_id}")
def get_control(control_id: str, db: Session = Depends(get_db)):
    return service.get_control(control_id=control_id, db=db)


@router.get("/v1/controls/{control_id}/changelog")
def control_changelog(
    control_id: str,
    limit: int = 50,
    offset: int = 0,
    user=Depends(require_authenticated),
    db: Session = Depends(get_db),
):
    return service.control_changelog(
        control_id=control_id, limit=limit, offset=offset, user=user, db=db
    )


@router.get("/v1/controls/{control_id}/evidence/summary")
def control_evidence_summary(
    request: Request, control_id: str, db: Session = Depends(get_db)
):
    user = require_events_read(db, request)
    return service.control_evidence_summary(control_id=control_id, db=db, user=user)
