"""ISMS common domain operations."""

from __future__ import annotations

from typing import Any

from mosp.core.identifiers import try_uuid as _try_uuid
from mosp.security.rich_text import sanitize_rich_text_html
from mosp.services.context import ChangeContext
from mosp.services.errors import DomainError
from mosp.services.text import clean_text
from sqlalchemy.orm import Session

from app.db.models import ControlItem, FrameworkClause, User
from app.services.control_refs import clause_by_id_or_ref, control_by_id_or_ref
from app.services.entity_changelog import record_entity_changelog

from .constants import ENTITY_TYPES, ISMS_SECTION_ALIASES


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


def _clean_minutes_html(raw: str | None) -> str:
    # Trim/length-check the raw input, then apply the shared server-side
    # rich-text allowlist sanitiser (single source of truth for all Keen
    # rich-text fields; see mosp.security.rich_text).
    value = clean_text(raw, max_len=50000)
    cleaned = sanitize_rich_text_html(value)
    if len(cleaned) > 50000:
        raise DomainError(status_code=400, detail="agenda/minutes/notes is too long")
    return cleaned


def _by_id_or_404(db: Session, model, raw_id: str, label: str, *, lock=False):
    rid = _try_uuid(raw_id)
    if not rid:
        raise DomainError(status_code=400, detail=f"{label} id must be a UUID")
    query = db.query(model).filter(model.id == rid)
    row = (query.with_for_update() if lock else query).one_or_none()
    if not row:
        raise DomainError(status_code=404, detail=f"{label} not found")
    return row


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


# What a history keeps of each linked control: which control it is, as risk and
# PESTLE(E) histories name it, never the text the catalogue holds about it
# (justification, exclusion reason, guidance link).
_CONTROL_KEPT = ("id", "framework", "ref", "title")


def _linked_by_name(state: dict[str, Any] | None) -> dict[str, Any] | None:
    if state is None or not isinstance(state.get("controls"), list):
        return state
    return {
        **state,
        "controls": [
            {key: control.get(key) for key in _CONTROL_KEPT}
            for control in state["controls"]
        ],
    }


def _record(
    db: Session,
    entity_type: str,
    row: Any,
    action: str,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
    user: User,
    context: ChangeContext | None = None,
) -> None:
    _, changelog_type = ENTITY_TYPES[entity_type]
    record_entity_changelog(
        db,
        entity_type=changelog_type,
        entity_id=row.id,
        action=action,
        before=_linked_by_name(before),
        after=_linked_by_name(after),
        user=user,
        request_method=context.method if context else None,
        request_path=context.path if context else None,
    )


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
