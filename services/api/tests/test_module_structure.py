"""Imports sit at the top of a module, and route guards come from one factory.

A function-level import is kept only where hoisting it breaks an import cycle
(each was tried by importing every module first in a fresh interpreter) or
where loading is deliberately late: Celery's task module, mosp's hooks and
the settings. The inventory below holds that set, so a new function-level
import fails here until it is hoisted or recorded with its reason.

api/dependencies/guards makes every route guard that admits a signed-in
caller through a permission check, with mosp's ``permission_guard`` or
``guard_with`` (``mosp.api.guards``); the sweep refuses one written by hand.
"""

import ast

from tests.source_tree import API

APP = API / "app"

LATE_IMPORTS = {
    "api/routes/agent_enrollment.py": 2,
    "core/config.py": 5,
    "db/session.py": 3,
    "hosted_health.py": 1,
    "integrations/runtime.py": 3,
    "mosp_hooks.py": 17,
    "services/admin/ingestion.py": 2,
    "services/assurance.py": 1,
    "services/audits/access.py": 2,
    "services/cloud_posture.py": 1,
    "services/comments/threads.py": 1,
    "services/isms/related_records.py": 1,
    "services/isms/serializers.py": 2,
    "services/managed_configurations/connectors.py": 1,
    "services/managed_configurations/evidence_definitions.py": 1,
    "services/managed_configurations/rules.py": 1,
    "services/quizzes/audience.py": 1,
    "services/rule_suggestions.py": 1,
    "services/source_connections.py": 2,
    "services/ueu_evidence.py": 1,
    "services/users.py": 3,
    "worker/tasks.py": 16,
}
# Guards of another shape: chat answers 404 while it is off, and the evidence
# check is called from route bodies with the session they already hold.
OWN_GUARDS = {
    ("api/routes/chat.py", "require_chat"),
    ("api/dependencies/events.py", "require_events_read"),
}


def _late_imports(source: str) -> int:
    return sum(
        isinstance(node, ast.Import | ast.ImportFrom)
        for function in ast.walk(ast.parse(source))
        if isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef)
        for node in ast.walk(function)
    )


def _guards(source: str) -> list[str]:
    """Module-level functions that hand a route its signed-in user."""
    return [
        node.name
        for node in ast.parse(source).body
        if isinstance(node, ast.FunctionDef)
        and node.returns is not None
        and ast.unparse(node.returns) == "User"
    ]


def _modules():
    for path in sorted(APP.rglob("*.py")):
        yield path.relative_to(APP).as_posix(), path.read_text(encoding="utf-8")


def test_imports_sit_at_the_top_unless_a_cycle_or_late_loading_needs_them():
    found = {
        name: count for name, source in _modules() if (count := _late_imports(source))
    }
    assert found == LATE_IMPORTS


def test_route_guards_come_from_the_shared_factory():
    found = {
        (name, guard)
        for name, source in _modules()
        if name.startswith("api/") and name != "api/dependencies/guards.py"
        for guard in _guards(source)
    }
    assert found == OWN_GUARDS


def test_the_sweeps_find_a_late_import_and_a_guard_written_by_hand():
    source = """
from app.db.models import User


def _reader(request, db) -> User:
    from app.services import stories

    user = require_authenticated(request)
    stories.require_read(db, user)
    return user


def listing() -> list:
    return []
"""
    assert _late_imports(source) == 1
    assert _guards(source) == ["_reader"]
