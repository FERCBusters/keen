"""Edits made from a version that has moved on are refused, by one check.

services/concurrency.require_version is the one check that a record is still
at the version its editor read, and services/entity_changelog.record_change
the one way a change is recorded, with the request that made it. The sweeps
below refuse a version compared by hand, a changelog entry written another
way and a request path written into a service, and prove each would catch one.
"""

import ast

import pytest
from app.services.concurrency import require_version, stale
from mosp.services.errors import DomainError

from tests.source_tree import API

APP = API / "app"
SERVICES = APP / "services"
# Versions compared for other reasons: a cached feature state, a rule
# backfill job's rule set, and an object store's version of a stored file.
NOT_AN_EDIT = {
    ("services/features.py", "state"),
    ("worker/rule_backfill.py", "process_batch"),
    ("storage/s3.py", "_store"),
}


def _is_version(side: ast.AST) -> bool:
    """A record's version, or the version an editor says they read."""
    for node in ast.walk(side):
        name = (
            node.attr
            if isinstance(node, ast.Attribute)
            else node.id
            if isinstance(node, ast.Name)
            else ""
        )
        if name in {"version", "content_version"} or (
            "expected" in name and "version" in name
        ):
            return True
    return False


def _version_compares(source: str) -> list[str]:
    """The functions that compare a version, by name."""
    tree = ast.parse(source)
    found = []
    for function in ast.walk(tree):
        if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        for node in ast.walk(function):
            if (
                isinstance(node, ast.Compare)
                and any(isinstance(op, ast.Eq | ast.NotEq) for op in node.ops)
                and any(_is_version(side) for side in (node.left, *node.comparators))
            ):
                found.append(function.name)
    return found


def _hand_written(source: str) -> list[str]:
    """Changelog entries built directly, and request paths passed by hand."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call):
            callee = node.func
            name = (
                callee.id
                if isinstance(callee, ast.Name)
                else callee.attr
                if isinstance(callee, ast.Attribute)
                else ""
            )
            if name == "EntityChangelog":
                found.append(name)
            found.extend(
                keyword.arg
                for keyword in node.keywords
                if keyword.arg in {"request_method", "request_path"}
            )
    return found


def _modules():
    for path in sorted(APP.rglob("*.py")):
        yield str(path.relative_to(APP)), path.read_text(encoding="utf-8")


def test_a_stale_version_is_refused():
    require_version(3, 3, "story")
    for expected in (2, None):
        with pytest.raises(DomainError) as refused:
            require_version(3, expected, "story")
        assert (refused.value.status_code, refused.value.detail) == (
            409,
            "This story changed. Reload before saving.",
        )
    raced = stale("configuration")
    assert (raced.status_code, raced.detail) == (
        409,
        "This configuration changed. Reload before saving.",
    )


def test_versions_are_compared_only_by_the_shared_check():
    compared = {
        (name, function)
        for name, source in _modules()
        if name != "services/concurrency.py"
        for function in _version_compares(source)
    }
    assert compared == NOT_AN_EDIT


def test_changes_are_recorded_only_by_the_shared_helper():
    written = {
        name: found
        for name, source in _modules()
        if name != "services/entity_changelog.py" and (found := _hand_written(source))
    }
    assert written == {}


def test_the_sweeps_find_a_version_or_a_change_written_by_hand():
    source = """
def save(row, payload, db):
    if row.version != payload.expected_version:
        raise Conflict()
    db.add(EntityChangelog(entity_type="risk"))
    record(db, request_method="PATCH", request_path="/v1/risks/1")


def put(current, version):
    if current == version:
        return
"""
    assert _version_compares(source) == ["save", "put"]
    assert sorted(_hand_written(source)) == [
        "EntityChangelog",
        "request_method",
        "request_path",
    ]
