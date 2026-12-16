"""Incident HTTP adapters; all routes use the application's protected middleware.

Each operation checks its permissions itself (``app.services.incidents``): the
people named on an incident read it without ``incident.read``. The route
policy refuses writes from accounts holding neither incident.manage nor
incident.delete before a body is read.
"""

from fastapi import Depends, Query, Request
from fastapi.responses import StreamingResponse
from mosp.api.context import change_context
from mosp.api.routing import Router
from mosp.api.uploads import upload_inputs
from mosp.security.auth import require_authenticated
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.db.session import get_db
from app.services import incidents as service
from app.services.text_revisions import RestorePayload
from app.storage.filenames import attachment_media_type

router = Router()


@router.get("/v1/incidents")
def list_incidents(
    q: str = Query("", max_length=256),
    status: str = Query("", max_length=24),
    mine: bool = False,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user=Depends(require_authenticated),
    db: Session = Depends(get_db),
):
    return service.list_incidents(
        user=user, db=db, q=q, status=status, mine=mine, limit=limit, offset=offset
    )


@router.post("/v1/incidents")
def create_incident(
    payload: service.IncidentPayload,
    request: Request,
    framework: str = settings.default_framework_slug,
    user=Depends(require_authenticated),
    db: Session = Depends(get_db),
):
    return service.create_incident(
        payload=payload,
        framework=framework,
        user=user,
        db=db,
        context=change_context(request),
    )


@router.get("/v1/incidents/meta")
def incident_meta(user=Depends(require_authenticated), db: Session = Depends(get_db)):
    return service.meta(user=user, db=db)


@router.get("/v1/incidents/choices/{kind}")
def incident_choices(
    kind: str,
    q: str = Query("", max_length=256),
    user=Depends(require_authenticated),
    db: Session = Depends(get_db),
):
    return service.choices(kind=kind, q=q, user=user, db=db)


@router.get("/v1/incidents/related/{kind}/{entity_id}")
def related_incidents(
    kind: str,
    entity_id: str,
    user=Depends(require_authenticated),
    db: Session = Depends(get_db),
):
    return service.related_incidents(kind=kind, entity_id=entity_id, user=user, db=db)


@router.get("/v1/incidents/{incident_id}")
def get_incident(
    incident_id: str,
    framework: str = settings.default_framework_slug,
    user=Depends(require_authenticated),
    db: Session = Depends(get_db),
):
    return service.get_incident(
        incident_id=incident_id, framework=framework, user=user, db=db
    )


@router.patch("/v1/incidents/{incident_id}")
def update_incident(
    incident_id: str,
    payload: service.IncidentPayload,
    request: Request,
    framework: str = settings.default_framework_slug,
    user=Depends(require_authenticated),
    db: Session = Depends(get_db),
):
    return service.update_incident(
        incident_id=incident_id,
        payload=payload,
        framework=framework,
        user=user,
        db=db,
        context=change_context(request),
    )


@router.delete("/v1/incidents/{incident_id}")
def delete_incident(
    incident_id: str,
    request: Request,
    expected_version: int = Query(..., ge=1),
    user=Depends(require_authenticated),
    db: Session = Depends(get_db),
):
    return service.delete_incident(
        incident_id=incident_id,
        expected_version=expected_version,
        user=user,
        db=db,
        context=change_context(request),
    )


@router.get("/v1/incidents/{incident_id}/changelog")
def incident_changelog(
    incident_id: str,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user=Depends(require_authenticated),
    db: Session = Depends(get_db),
):
    return service.changelog(
        incident_id=incident_id, limit=limit, offset=offset, user=user, db=db
    )


@router.get("/v1/incidents/{incident_id}/revisions")
def incident_revisions(
    incident_id: str,
    user=Depends(require_authenticated),
    db: Session = Depends(get_db),
):
    return service.revisions(incident_id=incident_id, user=user, db=db)


@router.get("/v1/incidents/{incident_id}/revisions/{version}")
def incident_revision(
    incident_id: str,
    version: int,
    user=Depends(require_authenticated),
    db: Session = Depends(get_db),
):
    return service.revision(incident_id=incident_id, version=version, user=user, db=db)


@router.post("/v1/incidents/{incident_id}/revisions/{version}/restore")
def restore_incident_revision(
    incident_id: str,
    version: int,
    payload: RestorePayload,
    request: Request,
    framework: str = settings.default_framework_slug,
    user=Depends(require_authenticated),
    db: Session = Depends(get_db),
):
    return service.restore_revision(
        incident_id=incident_id,
        version=version,
        payload=payload,
        framework=framework,
        user=user,
        db=db,
        context=change_context(request),
    )


@router.post("/v1/incidents/{incident_id}/records")
def add_records(
    incident_id: str,
    payload: service.RecordsPayload,
    request: Request,
    framework: str = settings.default_framework_slug,
    user=Depends(require_authenticated),
    db: Session = Depends(get_db),
):
    return service.add_records(
        incident_id=incident_id,
        payload=payload,
        framework=framework,
        user=user,
        db=db,
        context=change_context(request),
    )


@router.post("/v1/incidents/{incident_id}/attachments")
async def add_attachments(
    incident_id: str,
    request: Request,
    framework: str = settings.default_framework_slug,
    db: Session = Depends(get_db),
):
    """Attach the form's ``attachments`` files to the incident."""
    user = require_authenticated(request)
    # Only incident managers' forms are read: incident.delete passes the
    # route policy's gate for writes under /v1/incidents.
    await run_in_threadpool(service.require_manage, db, user)
    form = await request.form()
    files = upload_inputs(form.getlist("attachments"))
    context = change_context(request)
    # Reading, checking and storing the files runs in the thread pool.
    return await run_in_threadpool(
        lambda: service.add_attachments(
            incident_id=incident_id,
            files=files,
            framework=framework,
            user=user,
            db=db,
            context=context,
        )
    )


@router.get("/v1/incidents/{incident_id}/attachments/{attachment_id}/download")
def download_attachment(
    incident_id: str,
    attachment_id: str,
    user=Depends(require_authenticated),
    db: Session = Depends(get_db),
):
    result = service.download_attachment(
        incident_id=incident_id, attachment_id=attachment_id, user=user, db=db
    )
    return StreamingResponse(
        result.content,
        media_type=attachment_media_type(result.content_type),
        headers=result.attributes,
    )


@router.delete("/v1/incidents/{incident_id}/attachments/{attachment_id}")
def remove_attachment(
    incident_id: str,
    attachment_id: str,
    request: Request,
    framework: str = settings.default_framework_slug,
    user=Depends(require_authenticated),
    db: Session = Depends(get_db),
):
    return service.remove_attachment(
        incident_id=incident_id,
        attachment_id=attachment_id,
        framework=framework,
        user=user,
        db=db,
        context=change_context(request),
    )
