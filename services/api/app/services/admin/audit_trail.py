"""The audit trail and every record's changelog, for those allowed to read
them."""

from __future__ import annotations

from mosp.core.datetime_utils import iso_or_none
from mosp.core.identifiers import try_uuid as _try_uuid
from mosp.security.roles import is_effective_admin
from mosp.services.errors import DomainError
from sqlalchemy import desc
from sqlalchemy.orm import Session

from app.db.models import AuditLog
from app.services.disclosure import Reader
from app.services.entity_changelog import list_entity_changelogs


def _require_audit_trail_reader(db: Session, user) -> None:
    # The audit trail spans every register's change history and every account's
    # requests, so it belongs to administrators alone.
    if not is_effective_admin(db, user):
        raise DomainError(status_code=403, detail="Admin role required")


def admin_audit_trail(
    *,
    limit: int = 50,
    offset: int = 0,
    username: str | None = None,
    path: str | None = None,
    method: str | None = None,
    status_min: int | None = None,
    status_max: int | None = None,
    user,
    db: Session,
):
    """List internal UI->API audit trail entries, for administrators.

    Records are written by middleware in app/main.py.
    """
    _require_audit_trail_reader(db, user)

    limit = max(1, min(int(limit or 50), 200))
    offset = max(0, int(offset or 0))

    qry = db.query(AuditLog)

    if username:
        qry = qry.filter(AuditLog.username.ilike(f"%{username.strip()}%"))

    if path:
        qry = qry.filter(AuditLog.path.ilike(f"%{path.strip()}%"))

    if method:
        m = method.strip().upper()
        if m:
            qry = qry.filter(AuditLog.method == m)

    if status_min is not None:
        qry = qry.filter(AuditLog.status_code >= int(status_min))

    if status_max is not None:
        qry = qry.filter(AuditLog.status_code <= int(status_max))

    total = qry.order_by(None).count()

    rows = qry.order_by(desc(AuditLog.ts)).limit(limit).offset(offset).all()
    items = [
        {
            "id": str(r.id),
            "ts": iso_or_none(r.ts),
            "username": r.username,
            "method": r.method,
            "path": r.path,
            "query_string": r.query_string,
            "status_code": r.status_code,
            "duration_ms": r.duration_ms,
            "client_ip": r.client_ip,
            "user_agent": r.user_agent,
            "referer": r.referer,
        }
        for r in rows
    ]

    return {"total": total, "limit": limit, "offset": offset, "items": items}


def admin_entity_changelog(
    *,
    limit: int = 50,
    offset: int = 0,
    entity_type: str | None = None,
    entity_id: str | None = None,
    username: str | None = None,
    q: str | None = None,
    user,
    db: Session,
):
    """List semantic entity changelogs for Admin → Audit trail.

    This complements the lower-level context AuditLog by showing the user-facing
    before/after diff of every recorded change, whatever the register, so it is
    for administrators only. The type filter names controls, clauses and risks.
    """
    _require_audit_trail_reader(db, user)
    if entity_type:
        entity_type = entity_type.strip().lower()
        if entity_type not in {"control", "clause", "risk"}:
            raise DomainError(status_code=400, detail="Invalid entity_type")
    eid = None
    if entity_id:
        eid = _try_uuid(entity_id)
        if not eid:
            raise DomainError(status_code=400, detail="entity_id must be a UUID")
    return list_entity_changelogs(
        db,
        reader=Reader(db, user),
        entity_type=entity_type,
        entity_id=eid,
        username=username,
        q=q,
        limit=limit,
        offset=offset,
    )
