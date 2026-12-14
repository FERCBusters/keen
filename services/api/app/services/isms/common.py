"""ISMS common domain operations."""

from __future__ import annotations

from typing import Any

from mosp.core.identifiers import try_uuid as _try_uuid
from mosp.services.errors import DomainError
from sqlalchemy.orm import Session

from app.db.models import ControlItem, FrameworkClause, User
from app.services.control_refs import clause_by_id_or_ref, control_by_id_or_ref

from .constants import ISMS_SECTION_ALIASES


def _clean_isms_section(section: str | None) -> str | None:
    if section is None:
        return None
    raw = str(section or "").strip()
    if not raw:
        return None
    key = raw.lower().replace(" ", "_")
    normalized = key.replace("-", "_")
    value = ISMS_SECTION_ALIASES.get(key) or ISMS_SECTION_ALIASES.get(normalized)
    if not value:
        raise DomainError(status_code=400, detail="Unknown ISMS section")
    return value


def _by_id_or_404(db: Session, model, raw_id: str, label: str, *, lock=False):
    rid = _try_uuid(raw_id)
    if not rid:
        raise DomainError(status_code=400, detail=f"{label} id must be a UUID")
    query = db.query(model).filter(model.id == rid)
    row = (query.with_for_update() if lock else query).one_or_none()
    if not row:
        raise DomainError(status_code=404, detail=f"{label} not found")
    return row


def require_active_user(db: Session, user_id: Any, label: str) -> None:
    """Refuse an account that does not exist or is deactivated, such as an
    owner a save names."""
    if (
        not db.query(User.id)
        .filter(User.id == user_id, User.is_active.is_(True))
        .first()
    ):
        raise DomainError(400, f"Unknown active {label}")


def _control_by_ref_or_id(db: Session, raw: str, framework: str) -> ControlItem:
    value = (raw or "").strip()
    row = control_by_id_or_ref(db, framework, value, ignore_case=True)
    if not row:
        raise DomainError(status_code=400, detail=f"Unknown control: {value}")
    return row


def _clause_by_ref_or_id(db: Session, raw: str, framework: str) -> FrameworkClause:
    value = (raw or "").strip()
    row = clause_by_id_or_ref(db, framework, value)
    if not row:
        raise DomainError(status_code=400, detail=f"Unknown clause: {value}")
    return row


def _list_response(
    items: list[dict[str, Any]], total: int, limit: int, offset: int, framework: str
) -> dict[str, Any]:
    return {
        "framework": framework,
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": items,
    }
