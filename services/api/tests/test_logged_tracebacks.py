"""Logs name a failure without the data around it.

A traceback carries what the failing code held: a mail error names the
recipient's address and the mail server's answer, an upstream error what the
upstream sent. Keen logs a failure by what it knows, such as a row's id and the
error's class; every place that logs a traceback is reviewed here, with why its
traceback holds nothing a log must not.
"""

import ast
import textwrap

from tests.source_tree import SOURCES, name_in

APP = SOURCES

REVIEWED_TRACEBACKS = {
    "services/effectiveness_metrics.py": 1,  # resolving the configured time zone
    "services/schedules.py": 1,  # resolving the configured time zone
    "services/quizzes/audience.py": 1,  # handing a task to the broker
    "worker/rule_backfill.py": 1,  # clearing the statistics cache
}


def traceback_logs(tree: ast.Module) -> int:
    """Calls that log a traceback: ``.exception(...)``, or any logging call
    given ``exc_info`` other than a literal False or None."""
    found = 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr == "exception":
            found += 1
            continue
        for keyword in node.keywords:
            if keyword.arg == "exc_info" and not (
                isinstance(keyword.value, ast.Constant)
                and keyword.value.value in (False, None)
            ):
                found += 1
    return found


def test_every_logged_traceback_is_reviewed():
    found = {}
    for path in sorted(APP.rglob("*.py")):
        if count := traceback_logs(ast.parse(path.read_text())):
            found[name_in(path, APP).as_posix()] = count
    assert found == REVIEWED_TRACEBACKS


def test_the_check_finds_the_traceback_that_logged_an_address():
    source = textwrap.dedent(
        """
        try:
            send(to_email=email)
        except Exception:
            log.exception("Failed to email attendee %s", email)
        try:
            send(to_email=email)
        except Exception as exc:
            log.warning("Failed", exc_info=exc)
            log.error("Failed to email attendee_id=%s (%s)", 1, type(exc).__name__)
            log.info("kept", exc_info=False)
        """
    )
    assert traceback_logs(ast.parse(source)) == 2
