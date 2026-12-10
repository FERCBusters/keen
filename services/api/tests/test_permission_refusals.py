"""A caller without a permission is refused in one wording.

security/permissions.permission_refused words the refusal as mosp's route
policy words its own, "events.read permission required", naming the
permission the check needed. Refusals that explain a condition beyond a
permission (ownership, a creator's own record, a demo environment) keep their
own words. The sweep below refuses a permission refusal written out by hand,
and proves it would catch one.
"""

import ast
import re

import pytest
from app.security.permissions import permission_refused
from app.services.isms.access import require_isms, require_posture_read
from mosp.services.errors import DomainError

from tests.source_tree import API
from tests.test_assembled_authority_regressions import keen as keen  # noqa: F401

APP = API / "app"
# A permission named by hand, or ISMS access described in words.
_BY_HAND = re.compile(
    r"^[a-z_]+\.[a-z_]+( or [a-z_]+\.[a-z_]+)* permission required$"
    r"|\bISMS\b.*\baccess\b"
)


def _refusals(source: str) -> list[str]:
    """The permission refusals a module writes out by hand."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in {"DomainError", "HTTPException"}
        ):
            continue
        values = [*node.args, *(k.value for k in node.keywords)]
        texts = [
            v.value
            for v in values
            if isinstance(v, ast.Constant) and isinstance(v.value, str)
        ]
        if any(isinstance(v, ast.Constant) and v.value == 403 for v in values):
            found.extend(text for text in texts if _BY_HAND.search(text))
    return found


def test_permission_refusals_are_worded_only_by_the_shared_helper():
    found = {
        str(path.relative_to(APP)): refusals
        for path in sorted(APP.rglob("*.py"))
        if path.relative_to(APP).as_posix() != "security/permissions.py"
        and (refusals := _refusals(path.read_text(encoding="utf-8")))
    }
    assert found == {}


def test_the_sweep_finds_a_refusal_written_by_hand():
    source = """
raise DomainError(403, "events.read permission required")
raise HTTPException(status_code=403, detail="risk.read or risk.manage permission required")
raise DomainError(403, "ISMS read access required")
raise DomainError(403, "Only the audit creator can edit this audit")
raise DomainError(400, "isms.read permission required")
"""
    assert _refusals(source) == [
        "events.read permission required",
        "risk.read or risk.manage permission required",
        "ISMS read access required",
    ]


def test_a_refusal_names_the_permission_the_check_needed():
    refused = permission_refused("events.read")
    assert (refused.status_code, refused.detail) == (
        403,
        "events.read permission required",
    )
    assert permission_refused("risk.read", "risk.manage").detail == (
        "risk.read or risk.manage permission required"
    )


@pytest.mark.parametrize(
    "write,detail",
    [
        (False, "isms.read permission required"),
        (True, "isms.manage permission required"),
    ],
)
def test_isms_registers_refuse_by_the_permission_an_operation_needs(
    keen,
    write,
    detail,  # noqa: F811
):
    with pytest.raises(DomainError) as refused:
        require_isms(keen.db, keen.user("events.read"), write=write)
    assert (refused.value.status_code, refused.value.detail) == (403, detail)
    require_isms(keen.db, keen.user("isms.manage"), write=write)


def test_posture_needs_isms_read_and_events_read_and_names_the_one_missing(keen):  # noqa: F811
    for codes, detail in (
        (("events.read",), "isms.read permission required"),
        (("isms.read",), "events.read permission required"),
    ):
        with pytest.raises(DomainError) as refused:
            require_posture_read(keen.db, keen.user(*codes))
        assert (refused.value.status_code, refused.value.detail) == (403, detail)
    require_posture_read(keen.db, keen.user("isms.read", "events.read"))
