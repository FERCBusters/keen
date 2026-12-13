"""Anomaly HTTP adapters; all routes use the application's protected middleware.

Each operation checks its permissions itself (``app.services.anomalies``):
anomaly.read or anomaly.manage reads, anomaly.manage settles and tunes, and
making a story or an incident also needs the permission that creates it. The
route policy refuses writes from accounts without anomaly.manage before a body
is read. Anomaly detection's feature switch covers every route.
"""

from fastapi import Depends, Query, Request
from mosp.api.context import change_context
from mosp.api.routing import Router
from mosp.security.auth import require_authenticated
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import get_db
from app.services.anomalies import records, watches

router = Router()


@router.get("/v1/anomalies")
def list_anomalies(
    status: str = Query("", max_length=16),
    ended: bool | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user=Depends(require_authenticated),
    db: Session = Depends(get_db),
):
    return records.list_anomalies(
        user=user, db=db, status=status, ended=ended, limit=limit, offset=offset
    )


@router.get("/v1/anomalies/watches")
def list_watches(user=Depends(require_authenticated), db: Session = Depends(get_db)):
    "Each source's sensitivity and mute, for the sources Keen has watched."
    return watches.list_watches(user=user, db=db)


@router.put("/v1/anomalies/watches")
def update_watch(
    payload: watches.WatchPayload,
    user=Depends(require_authenticated),
    db: Session = Depends(get_db),
):
    "Change one source's sensitivity or mute; the source is named in the body."
    return watches.update_watch(payload=payload, user=user, db=db)


@router.post("/v1/anomalies/dismiss-ended")
def dismiss_ended_anomalies(
    payload: records.DismissEndedPayload,
    request: Request,
    user=Depends(require_authenticated),
    db: Session = Depends(get_db),
):
    return records.dismiss_ended(
        payload=payload, user=user, db=db, context=change_context(request)
    )


@router.get("/v1/anomalies/{anomaly_id}")
def get_anomaly(
    anomaly_id: str,
    user=Depends(require_authenticated),
    db: Session = Depends(get_db),
):
    return records.get_anomaly(anomaly_id=anomaly_id, user=user, db=db)


@router.get("/v1/anomalies/{anomaly_id}/changelog")
def anomaly_changelog(
    anomaly_id: str,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user=Depends(require_authenticated),
    db: Session = Depends(get_db),
):
    "The changes people made to an anomaly, newest first."
    return records.changelog(
        anomaly_id=anomaly_id, limit=limit, offset=offset, user=user, db=db
    )


@router.post("/v1/anomalies/{anomaly_id}/dismiss")
def dismiss_anomaly(
    anomaly_id: str,
    payload: records.DismissPayload,
    request: Request,
    user=Depends(require_authenticated),
    db: Session = Depends(get_db),
):
    return records.dismiss(
        anomaly_id=anomaly_id,
        payload=payload,
        user=user,
        db=db,
        context=change_context(request),
    )


@router.post("/v1/anomalies/{anomaly_id}/reopen")
def reopen_anomaly(
    anomaly_id: str,
    payload: records.ReopenPayload,
    request: Request,
    user=Depends(require_authenticated),
    db: Session = Depends(get_db),
):
    "Open a dismissed anomaly again."
    return records.reopen(
        anomaly_id=anomaly_id,
        payload=payload,
        user=user,
        db=db,
        context=change_context(request),
    )


@router.post("/v1/anomalies/{anomaly_id}/promote")
def promote_anomaly(
    anomaly_id: str,
    payload: records.PromotePayload,
    request: Request,
    framework: str = settings.default_framework_slug,
    user=Depends(require_authenticated),
    db: Session = Depends(get_db),
):
    "Make a story or an incident from an anomaly, which settles it."
    return records.promote(
        anomaly_id=anomaly_id,
        payload=payload,
        framework=framework,
        user=user,
        db=db,
        context=change_context(request),
    )
