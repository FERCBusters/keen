"""Resolve the controls that callers name by id or by reference."""

from __future__ import annotations

from typing import Any

from mosp.core.identifiers import try_uuid
from mosp.services.errors import DomainError
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.record_reference import reference
from app.core.references import control_justification, control_upstream_url
from app.db.models import ControlItem, FrameworkClause

# Framework clauses are also kept in the control catalogue as rows of this
# type, alongside their first-class FrameworkClause rows. A caller that names a
# control by reference means a control, so reference lookups skip these rows.
CLAUSE_ROW_TYPE = "clause"

# The longest reason for excluding a control that an administrator can record.
EXCLUSION_REASON_MAX_LENGTH = 4000


def control_exclusion_reason(control: ControlItem) -> str | None:
    """Why a control is out of scope, as an administrator recorded it.

    Only an out-of-scope control has one; the framework editor requires it
    when a control is taken out of scope and drops it when the control returns.
    """
    if control.in_scope:
        return None
    return (control.meta or {}).get("exclusion_reason") or None


def control_by_ref(
    db: Session, framework: str, ref: str | None, *, ignore_case: bool = False
) -> ControlItem | None:
    """Return the control with this reference in the framework, or None.

    Clause rows that share the reference are skipped. When the reference still
    names more than one control, the request is refused so that the caller can
    send the control's id. With ``ignore_case`` an exact match wins over
    matches that differ only in case.
    """
    value = (ref or "").strip()
    if not value:
        return None
    query = db.query(ControlItem).filter(
        ControlItem.framework_slug == framework,
        ControlItem.type != CLAUSE_ROW_TYPE,
    )
    if ignore_case:
        rows = query.filter(func.lower(ControlItem.ref) == func.lower(value)).all()
        exact = [row for row in rows if row.ref == value]
        if len(rows) > 1 and len(exact) == 1:
            return exact[0]
    else:
        rows = query.filter(ControlItem.ref == value).all()
    if len(rows) > 1:
        raise DomainError(
            status_code=400,
            detail=(
                f"More than one control in {framework} has the reference {value}; "
                "use the control id"
            ),
        )
    return rows[0] if rows else None


def control_by_id_or_ref(
    db: Session, framework: str, value: str | None, *, ignore_case: bool = False
) -> ControlItem | None:
    """Return the control named by UUID or by reference in the framework.

    A UUID names exactly one catalogue row and is used as given; references are
    resolved by :func:`control_by_ref`.
    """
    text = (value or "").strip()
    cid = try_uuid(text)
    if cid:
        return (
            db.query(ControlItem)
            .filter(ControlItem.framework_slug == framework, ControlItem.id == cid)
            .one_or_none()
        )
    return control_by_ref(db, framework, text, ignore_case=ignore_case)


def clause_by_id_or_ref(
    db: Session, framework: str, value: str | None
) -> FrameworkClause | None:
    """Return the framework's clause named by UUID or by reference, or None."""
    text = (value or "").strip()
    qry = db.query(FrameworkClause).filter(FrameworkClause.framework_slug == framework)
    cid = try_uuid(text)
    if cid:
        return qry.filter(FrameworkClause.id == cid).one_or_none()
    return qry.filter(func.lower(FrameworkClause.ref) == func.lower(text)).one_or_none()


def control_summary(control: ControlItem | None) -> dict[str, Any]:
    """Return the control fields shown wherever an entity lists its controls."""
    if not control:
        return {}
    return {
        "id": str(control.id),
        "framework": control.framework_slug,
        "type": control.type,
        "ref": control.ref,
        "title": control.title,
        "in_scope": control.in_scope,
        "justification": control_justification(control),
        "exclusion_reason": control_exclusion_reason(control),
        "upstream_url": control_upstream_url(control),
    }


def control_reference(control: ControlItem | None) -> dict[str, Any]:
    """A control as a record that links to it names it: its catalogue text
    (justification, exclusion reason, guidance link) stays on the control's
    own answers, so a list of linked records repeats none of it per row."""
    return (
        reference(
            control, "type", "ref", "title", "in_scope", framework="framework_slug"
        )
        or {}
    )


def clause_summary(clause: FrameworkClause | None) -> dict[str, Any]:
    """Return the clause fields shown wherever an entity lists its clauses."""
    if not clause:
        return {}
    return {
        **reference(
            clause,
            "ref",
            "title",
            "sort_order",
            framework="framework_slug",
            parent_id="parent_clause_id",
        ),
        "parent_ref": clause.parent.ref if clause.parent else None,
    }
