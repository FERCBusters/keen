"""Each kind of record is named once, in services/record_types.py.

A record type's two names (the one links use and the one changelogs, comment
threads and audit samples store), its model, its feature, its labels and its
page are read from there. The sweep below refuses a record page written
anywhere else, so a page and the code that links to it cannot drift apart.
"""

import ast

import pytest
from app.core.config import settings
from app.services import features, record_types
from app.services.audits.validation import AUDIT_SAMPLE_ENTITY_LABELS
from app.services.comments import targets
from app.services.isms.constants import ENTITY_TYPES

from tests.source_tree import API

APP = API / "app"
REGISTRY = APP / "services" / "record_types.py"


def _prefixes() -> dict[str, str]:
    """The fixed start of each record page, before its identifier."""
    return {
        kind.page.split("{id}")[0]: kind.key
        for kind in record_types.TYPES
        if kind.page is not None
    }


def _pages_written(source: str) -> list[str]:
    """The record pages a module's strings name, its docstrings aside."""
    tree = ast.parse(source)
    docstrings = {
        id(node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
    }
    found = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in docstrings
        ):
            found.extend(prefix for prefix in _prefixes() if prefix in node.value)
    return found


def test_record_pages_are_written_only_in_the_registry():
    written = {
        str(path.relative_to(APP)): pages
        for path in sorted(APP.rglob("*.py"))
        if path != REGISTRY
        and (pages := _pages_written(path.read_text(encoding="utf-8")))
    }
    assert written == {}


def test_the_sweep_finds_a_page_written_by_hand():
    source = '''
"""Links to /risk.html?id= are explained here, which is allowed."""
def link(risk_id):
    return f"/risk.html?id={risk_id}&tab=comments"
ORG = "/isms.html?tab=org"
'''
    assert sorted(_pages_written(source)) == ["/isms.html?tab=org", "/risk.html?id="]


def test_a_record_type_is_found_by_either_name():
    measure = record_types.record_type("isms_effectiveness_measure")
    assert measure is record_types.record_type("effectiveness_measure")
    assert (measure.key, measure.feature) == ("effectiveness_measure", "effectiveness")
    assert record_types.page("meeting", "m1") == "/isms-meeting.html?id=m1"
    assert record_types.page("org_node", "n1") == "/isms.html?tab=org"
    assert record_types.link("anomaly", "a1") == (
        f"{settings.public_base_url}/anomaly.html?id=a1"
    )
    with pytest.raises(KeyError):
        record_types.record_type("isms_aws_account")
    assert record_types.page("isms_license", "l1") == (
        "/isms.html?tab=assets&license=l1"
    )
    with pytest.raises(ValueError, match="^bookstack_section records have no page$"):
        record_types.page("bookstack_section", "b1")


def test_every_name_of_every_record_type_is_distinct():
    names = [kind.key for kind in record_types.TYPES]
    stored = [kind.entity_type for kind in record_types.TYPES]
    assert len(set(names)) == len(names)
    assert len(set(stored)) == len(stored)
    # A name means one record type, whichever spelling it is.
    for kind in record_types.TYPES:
        assert record_types.BY_ENTITY_TYPE.get(kind.key, kind) is kind
        assert record_types.BY_KEY.get(kind.entity_type, kind) is kind


def test_the_maps_of_record_types_read_the_registry():
    assert features.ENTITY_FEATURES == record_types.features()
    for name, feature in features.ENTITY_FEATURES.items():
        assert feature in features.KEYS, name
    for name, (model, stored) in ENTITY_TYPES.items():
        kind = record_types.BY_KEY[name]
        assert (model, stored) == (kind.model, kind.entity_type)
    for name, label in AUDIT_SAMPLE_ENTITY_LABELS.items():
        assert label == record_types.record_type(name).label
    for target in targets.TARGETS:
        kind = record_types.BY_ENTITY_TYPE[target.key]
        assert (target.model, target.feature, target.label) == (
            kind.model,
            kind.feature,
            kind.label,
        )
        assert target.page == f"{kind.page}&tab=comments"
