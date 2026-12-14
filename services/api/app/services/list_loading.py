"""Reading what a list of records names, for the whole list at once.

A record that names another by a single reference reads it from the session
when the session already holds it. A list reads each kind of named record for
all its rows in one query, so serialising row after row asks the database
nothing more however long the list is.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from sqlalchemy.orm import Session


def load_references(
    db: Session, rows: Iterable[Any], references: Sequence[tuple[Any, str]]
) -> list[list[Any]]:
    """Read the records ``rows`` name through each ``(model, column)``.

    Returns what it read. The caller keeps that until the rows are written
    out: the session holds only records that something still refers to.
    """
    rows = list(rows)
    found: list[list[Any]] = []
    for model, column in references:
        wanted = {getattr(row, column) for row in rows} - {None}
        if wanted:
            found.append(db.query(model).filter(model.id.in_(wanted)).all())
    return found
