"""Controls and clauses a record's author assigns to it, framework by framework.

A story and an incident each keep the controls and clauses they bear on in a
pair of link tables of their own, one row per control or clause with the
framework it belongs to. These are kept apart from the controls events map to,
which follow the mapping rules. Controls and clauses are the framework's
catalogue, which every signed-in person reads, so a record's readers see what
is assigned to it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.db.models import ControlItem, FrameworkClause
from app.services.isms.common import _clause_by_ref_or_id, _control_by_ref_or_id

# The most controls, or clauses, one record is assigned in a framework.
MAX_ASSIGNED = 200


@dataclass(frozen=True)
class Assignments:
    """A kind of record's two link tables and the column that names the record
    in each."""

    controls: Any
    clauses: Any
    owner: str


def _rows(rows) -> list[dict[str, str]]:
    return [{"id": str(id_), "ref": ref, "title": title} for id_, ref, title in rows]


def assigned(
    db: Session, spec: Assignments, record_id, framework: str
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """The controls and clauses assigned to the record in ``framework``."""
    controls = (
        db.query(ControlItem.id, ControlItem.ref, ControlItem.title)
        .join(spec.controls, spec.controls.control_item_id == ControlItem.id)
        .filter(
            getattr(spec.controls, spec.owner) == record_id,
            spec.controls.framework_slug == framework,
        )
        .order_by(ControlItem.ref, ControlItem.id)
        .limit(MAX_ASSIGNED)
    )
    clauses = (
        db.query(FrameworkClause.id, FrameworkClause.ref, FrameworkClause.title)
        .join(spec.clauses, spec.clauses.clause_id == FrameworkClause.id)
        .filter(
            getattr(spec.clauses, spec.owner) == record_id,
            spec.clauses.framework_slug == framework,
        )
        .order_by(FrameworkClause.ref, FrameworkClause.id)
        .limit(MAX_ASSIGNED)
    )
    return _rows(controls), _rows(clauses)


def assign(
    db: Session,
    spec: Assignments,
    record_id,
    framework: str,
    *,
    controls: list[str] | None,
    clauses: list[str] | None,
) -> None:
    """Replace the controls and clauses a save names, in ``framework`` only.

    A list left out (``None``) keeps what is assigned. Every reference is
    resolved in the framework before anything is removed, so an unknown one
    leaves the record's assignments as they were.
    """
    for refs, lookup, model, column in (
        (controls, _control_by_ref_or_id, spec.controls, "control_item_id"),
        (clauses, _clause_by_ref_or_id, spec.clauses, "clause_id"),
    ):
        if refs is None:
            continue
        ids = {lookup(db, ref, framework).id for ref in refs}
        owner = {spec.owner: record_id}
        db.query(model).filter_by(**owner, framework_slug=framework).delete(
            synchronize_session=False
        )
        for assigned_id in sorted(ids, key=str):
            db.add(model(**owner, framework_slug=framework, **{column: assigned_id}))
    db.flush()


def assigned_to(spec: Assignments, kind: str):
    """The link table and its column for records assigned to one control
    (``kind`` "control") or clause."""
    if kind == "control":
        return spec.controls, spec.controls.control_item_id
    return spec.clauses, spec.clauses.clause_id
