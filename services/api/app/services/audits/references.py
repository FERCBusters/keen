from __future__ import annotations

from typing import Any

from app.core.record_reference import reference
from app.db.models import (
    ControlItem,
    FrameworkClause,
    IsmsDocument,
)


def control_out(c: ControlItem) -> dict[str, Any]:
    return reference(c, "ref", "title", "type")


def clause_out(c: FrameworkClause) -> dict[str, Any]:
    return {
        **reference(c, "ref", "title", parent_id="parent_clause_id"),
        "parent_ref": c.parent.ref if getattr(c, "parent", None) else None,
    }


def document_out(d: IsmsDocument) -> dict[str, Any]:
    return reference(d, "title", "document_type", "external_url", "filename")
