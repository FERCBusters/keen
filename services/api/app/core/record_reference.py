"""How one record names another in an answer or a stored state.

A list answer that embeds each related record's own fields repeats that
record's text on every row that refers to it, and a changelog state that does
so stores the text again on every change: a cheap edit that adds a link then
costs every later reader, or every history entry, the related record's whole
text. A record therefore names another by ``reference``: its id and short
fields, never a description, note, body or payload. A page that shows the
related record's text reads it from that record's own answer.
``tests/test_record_references.py`` refuses an answer that embeds a related
record any other way unless the embedding is reviewed there.
"""

from __future__ import annotations

import datetime
import uuid
from collections.abc import Hashable
from functools import lru_cache
from typing import Any, cast, overload

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Enum,
    Float,
    Integer,
    Interval,
    Numeric,
    String,
    Time,
    Uuid,
    inspect,
)

# The longest text column a reference may carry: names, titles, references
# and links, never prose.
SHORT_TEXT = 2048
_SHORT_TYPES = (
    Boolean,
    Date,
    DateTime,
    Enum,
    Float,
    Integer,
    Interval,
    Numeric,
    Time,
    Uuid,
)


@lru_cache(maxsize=None)
def _short_column(model: Hashable, attribute: str) -> bool:
    mapper: Any = inspect(model, raiseerr=False)
    column = mapper.columns.get(attribute) if mapper is not None else None
    if column is None:
        return False
    kind = column.type
    if isinstance(kind, String) and not isinstance(kind, Enum):
        return kind.length is not None and kind.length <= SHORT_TEXT
    return isinstance(kind, _SHORT_TYPES)


def _plain(value: Any) -> Any:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, (datetime.date, datetime.datetime, datetime.time)):
        return value.isoformat()
    return value


@overload
def reference(row: None, *fields: str, **renamed: str) -> None: ...
@overload
def reference(row: object, *fields: str, **renamed: str) -> dict[str, Any]: ...
def reference(row: Any, *fields: str, **renamed: str) -> dict[str, Any] | None:
    """``row`` as another record names it: its id and the short columns given.

    Each name in ``fields`` is a column read under its own name; each
    ``key=column`` in ``renamed`` is read under ``key``. A column that can
    hold more than a short label (text, JSON or an unbounded string) is
    refused, so a reference never carries a record's prose.
    """
    if row is None:
        return None
    # Model classes are hashable, as the cache needs.
    model = cast(Hashable, type(row))
    out: dict[str, Any] = {"id": str(row.id)}
    for key, column in (*((name, name) for name in fields), *renamed.items()):
        if not _short_column(model, column):
            raise TypeError(
                f"{type(row).__name__}.{column} is not a short column; a reference "
                "names a record by its short fields only"
            )
        out[key] = _plain(getattr(row, column))
    return out
