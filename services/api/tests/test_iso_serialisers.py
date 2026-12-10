"""Dates and times reach the API through mosp's two ISO serialisers.

iso_or_none writes a date, time or time of day as the API serialises it, and
iso_utc a naive UTC time with the Z a browser needs to read it as UTC; both
answer None for a missing value. The sweep below refuses either written out by hand, and
proves it would catch each form.
"""

import ast
from datetime import date, datetime, time

from mosp.core.datetime_utils import iso_or_none, iso_utc

from tests.source_tree import API

APP = API / "app"


def _formats(node: ast.AST) -> ast.AST | None:
    """The value a bare ``isoformat()`` call writes out, if it is one."""
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "isoformat"
        and not node.args
        and not node.keywords
    ):
        return node.func.value
    return None


def _guards(test: ast.AST, value: ast.AST) -> bool:
    """Whether ``test`` is ``value`` itself, or ``value is not None``."""
    if ast.dump(test) == ast.dump(value):
        return True
    return (
        isinstance(test, ast.Compare)
        and len(test.ops) == 1
        and isinstance(test.ops[0], ast.IsNot)
        and isinstance(test.comparators[0], ast.Constant)
        and test.comparators[0].value is None
        and ast.dump(test.left) == ast.dump(value)
    )


def _written_by_hand(source: str) -> list[int]:
    """The lines that serialise an optional date or time without the helpers."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if not (
            isinstance(node, ast.IfExp)
            and isinstance(node.orelse, ast.Constant)
            and node.orelse.value is None
        ):
            continue
        body = node.body
        if isinstance(body, ast.BinOp) and isinstance(body.op, ast.Add):
            body = body.left
        value = _formats(body)
        if value is not None and _guards(node.test, value):
            found.append(node.lineno)
    return found


def test_optional_dates_and_times_are_serialised_only_by_the_helpers():
    found = {
        str(path.relative_to(APP)): len(lines)
        for path in sorted(APP.rglob("*.py"))
        if (lines := _written_by_hand(path.read_text(encoding="utf-8")))
    }
    assert found == {}


def test_the_sweep_finds_each_form_written_by_hand():
    source = """
a = row.created_at.isoformat() if row.created_at else None
b = row.due_on.isoformat() if row.due_on is not None else None
c = row.sent_at.isoformat() + "Z" if row.sent_at else None
d = row.sent_at.isoformat() if row else None
e = iso_or_none(row.created_at)
"""
    assert _written_by_hand(source) == [2, 3, 4]


def test_the_helpers_write_what_the_api_has_always_written():
    moment = datetime(2026, 5, 1, 9, 30, 15, 120000)
    assert iso_or_none(moment) == "2026-05-01T09:30:15.120000"
    assert iso_or_none(date(2026, 5, 1)) == "2026-05-01"
    # A meeting's start and end are times of day; midnight is one too.
    assert iso_or_none(time(9, 30)) == "09:30:00"
    assert iso_or_none(time(0, 0)) == "00:00:00"
    assert iso_utc(moment) == "2026-05-01T09:30:15.120000Z"
    assert iso_or_none(None) is None and iso_utc(None) is None
