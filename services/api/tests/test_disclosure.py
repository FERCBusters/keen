"""Each answer that carries other records classifies every field it holds.

app/services/disclosure.py gives each reader the fields of an answer whose
kinds of record it reads, by the answer's plan, and withholds a field the
plan does not name from every reader who does not read all the record could
carry. Here each plan is held to the answers Keen serves: every field an
answer holds is classified, and every classified field is one an answer
holds, so a field added without a decision fails here before it reaches a
reader. A change history is held to its plan in the same way.

The mechanism itself is tested directly: what a reader without a kind sees,
how a field the plan does not name is withheld, how a change history is
filtered, and that each kind's rule is asked once. The ad-hoc ``readable``
flag that the plans replace is refused anywhere in the application.
"""

from __future__ import annotations

import ast
from types import SimpleNamespace

import pytest
from app.services import disclosure, record_types
from app.services.disclosure import EVERYTHING, Plan, Reader, changes_shown, shown
from app.services.entity_changelog import (
    pestle_item_changelog_state,
    risk_changelog_state,
)
from app.services.isms.serializers import (
    ASSET_FILE_CHANGES,
    _asset_history,
    _documents_by_title,
    _register_emails_left_out,
    _without_licence_reasons,
)
from app.services.risk_mitigator import (
    MITIGATOR_CONTEXT_FIELDS,
    kept_mitigator_context,
)

from tests.source_tree import API
from tests.test_assembled_authority_regressions import keen as keen  # noqa: F401
from tests.test_assembled_authority_regressions import unsafe
from tests.test_record_disclosure import World
from tests.test_route_access_enforcement import (
    shipped_configuration as shipped_configuration,  # noqa: F401 - fixture
)


@pytest.fixture
def world(keen, shipped_configuration):  # noqa: F811
    from app import main

    seeded = World(keen, main.app.openapi())
    seeded.seed()
    return seeded


def _answers(world):
    """Each plan's answers as Keen serves them, from every route that serves
    one: an administrator's, and the probe's from its own pages."""
    admin, ids = world.admin, world.ids
    probe = world.keen.client(world.probe)

    def got(client, path):
        response = client.get(path)
        assert response.status_code == 200, (path, response.text)
        return response.json()

    return {
        "risk": [
            got(admin, f"/v1/risks/{ids['risk']}"),
            got(admin, "/v1/risks")["items"][0],
        ],
        "PESTLE(E) item": [
            got(admin, f"/v1/pestle/items/{ids['pestle_item']}"),
            got(admin, "/v1/pestle/items")["items"][0],
        ],
        "PESTLE(E) item in the Statement of Applicability": [
            got(admin, "/v1/statement-of-applicability")["pestle_items"][0]
        ],
        "asset": [
            got(admin, f"/v1/isms/assets/{ids['owned_asset']}"),
            got(admin, "/v1/isms/assets")["items"][0],
            got(probe, "/v1/me/isms-assets")["items"][0],
        ],
        "meeting": [
            got(admin, f"/v1/isms/meetings/{ids['meeting']}"),
            got(probe, "/v1/me/isms-meetings")["items"][0],
        ],
        "objective": [
            got(admin, f"/v1/isms/objectives/{ids['objective']}"),
            got(probe, "/v1/me/isms-objectives")["items"][0],
        ],
        "legal register item its owner reads": [
            got(probe, "/v1/me/isms-legal-items")["items"][0]
        ],
        # An account and a People record attend the audit.
        "audit attendee": got(admin, f"/v1/audits/{ids['audit']}")["attendees"],
        "Mitigator analysis": [_analysis(admin)],
    }


def _analysis(client):
    response = client.post(
        "/v1/risks/mitigator/analyse",
        json={"issue": "A supplier's payroll export leaked staff records"},
        headers=unsafe(client),
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_a_risk_reader_who_reads_no_other_register_gets_none_of_it(world, monkeypatch):
    # A risk reader whose access stands in for no other register, as a
    # connection with risk.read alone: the asset picker refuses it, and the
    # Mitigator answers without the records of other registers.
    for kind in ("person", "vendor", "asset", "pestle_item"):
        monkeypatch.setitem(disclosure.KIND_RULES, kind, lambda db, user: False)
    admin = world.admin
    assert admin.get("/v1/risks/assets").status_code == 403
    analysis = _analysis(admin)
    assert analysis["affected_suggestions"] == []
    assert analysis["pestle_suggestions"] == []
    assert analysis["draft_pestle_item"] is None
    assert analysis["existing_matches"]["pestle_items"] == []
    assert "cia_risks" in analysis["existing_matches"]
    assert analysis["draft_risk"]["note"]


def test_every_field_of_every_answer_is_classified(world):
    answers = _answers(world)
    assert set(answers) == set(disclosure.PLANS)
    for name, served in answers.items():
        fields = set().union(*(set(answer) for answer in served))
        declared = disclosure.PLANS[name].fields
        assert fields - declared == set(), f"{name}: fields with no decision"
        assert declared - fields == set(), f"{name}: decisions for no field"


def test_every_field_of_every_history_is_classified(world):
    from app.db.models import PestleItem, Risk, RiskAsset

    db = world.keen.db
    states = {
        "risk": risk_changelog_state(db, db.get(Risk, world.ids["risk"])),
        "pestle_item": pestle_item_changelog_state(
            db, db.get(PestleItem, world.ids["pestle_item"])
        ),
        "isms_asset": _asset_history(
            db,
            db.get(RiskAsset, world.ids["owned_asset"]),
            "iso_27001_2022",
        ),
    }
    # Each plan is kept under the entity type its entries are stored with.
    assert set(states) == set(disclosure.HISTORIES)
    assert {record_types.record_type(name).entity_type for name in states} == set(
        states
    )
    for entity_type, state in states.items():
        declared = disclosure.HISTORIES[entity_type]
        assert set(state) - declared.fields == set(), entity_type
    # Beyond the states recorded now: the fields of a risk's answer that
    # register edits recorded, an asset's files by name, and the fields
    # earlier versions of each state held.
    retired = {
        "risk": {
            "threat_score",
            "vulnerability_score",
            "impact_score",
            "residual_vulnerability_score",
            "residual_impact_score",
            "interested_parties",
        },
        "pestle_item": {"business_processes"},
        "isms_asset": {"register_held_by_org_node", "register_held_by_org_node_id"},
    }
    risk = disclosure.HISTORIES["risk"]
    assert risk.fields - set(states["risk"]) - retired["risk"] <= (
        disclosure.PLANS["risk"].fields
    )
    assert (
        disclosure.HISTORIES["pestle_item"].fields
        == set(states["pestle_item"]) | (retired["pestle_item"])
    )
    assert (
        disclosure.HISTORIES["isms_asset"].fields
        == set(states["isms_asset"]) | set(ASSET_FILE_CHANGES) | (retired["isms_asset"])
    )


def test_an_asset_history_withholds_what_its_reader_cannot_open(world):
    from app.services.entity_changelog import list_entity_changelogs

    db = world.keen.db

    def fields(reader):
        page = list_entity_changelogs(
            db,
            reader=reader,
            entity_type="isms_asset",
            entity_id=world.ids["owned_asset"],
        )
        return {change["field"] for item in page["items"] for change in item["changes"]}

    assert {"name", "risk_count", "vendor"} <= fields(EVERYTHING)
    # An ISMS reader who reads no risks.
    shown = fields(Reader(db, world.keen.user("isms.read")))
    assert "name" in shown and "vendor" in shown
    assert "risk_count" not in shown


def test_every_kind_a_plan_names_is_a_record_type_with_a_reading_rule():
    import app.main  # noqa: F401 - every owning module declares its kinds

    for declared in [*disclosure.PLANS.values(), *disclosure.HISTORIES.values()]:
        for kind in declared.kinds:
            assert kind in record_types.BY_KEY, (declared.name, kind)
            assert kind in disclosure.KIND_RULES, (declared.name, kind)


# --- The mechanism ---------------------------------------------------------


@pytest.fixture
def kinds(monkeypatch):
    """Reading rules for the made-up kinds below, each answering from the set
    the test chooses, and a registry of plans of the test's own."""
    readable: set[str] = set()
    asked: list[str] = []

    def rule_for(kind):
        def rule(db, user):
            asked.append(kind)
            return kind in readable

        return rule

    monkeypatch.setattr(
        disclosure,
        "KIND_RULES",
        {kind: rule_for(kind) for kind in ("thing", "person", "vendor")},
    )
    monkeypatch.setattr(disclosure, "PLANS", {})
    monkeypatch.setattr(disclosure, "HISTORIES", {})
    monkeypatch.setitem(
        record_types.BY_KEY, "thing", SimpleNamespace(entity_type="thing")
    )
    return SimpleNamespace(readable=readable, asked=asked)


def _thing(**extra):
    return disclosure.plan(
        "thing",
        kind="thing",
        own=("id", "title"),
        carries={"people": ("person",), "vendor": ("vendor",)},
        **extra,
    )


def _answer():
    return {"id": 1, "title": "t", "people": ["p"], "vendor": {"name": "v"}}


def test_a_reader_of_every_kind_sees_the_whole_answer(kinds):
    declared = _thing()
    kinds.readable |= {"thing", "person", "vendor"}
    assert shown(declared, {**_answer(), "new": 1}, Reader(None, None)) == {
        **_answer(),
        "new": 1,
    }


def test_a_reader_without_a_kind_sees_none_of_the_fields_carrying_it(kinds):
    declared = _thing()
    kinds.readable |= {"thing", "vendor"}
    # A list stays a list, so a page can still iterate it.
    assert shown(declared, _answer(), Reader(None, None)) == {
        **_answer(),
        "people": [],
    }
    kinds.readable.clear()
    assert shown(declared, _answer(), Reader(None, None)) == {
        "id": 1,
        "title": "t",
        "people": [],
        "vendor": None,
    }


def test_a_field_with_no_decision_reaches_only_readers_of_everything(kinds):
    declared = _thing()
    # A reader named on the record, reading none of its register.
    kinds.readable |= {"person", "vendor"}
    assert "new" not in shown(declared, {**_answer(), "new": 1}, Reader(None, None))
    kinds.readable.add("thing")
    assert shown(declared, {**_answer(), "new": 1}, Reader(None, None))["new"] == 1


def test_a_plan_can_give_readers_without_a_kind_a_narrower_form(kinds):
    declared = _thing(reduced={"people": lambda people: [p.upper() for p in people]})
    kinds.readable.add("thing")
    out = shown(declared, _answer(), Reader(None, None))
    assert (out["people"], out["vendor"]) == (["P"], None)


def test_a_reader_asks_each_kind_once_and_a_kind_without_a_rule_is_unread(kinds):
    reader = Reader(None, None)
    kinds.readable.add("thing")
    assert reader.reads("thing", "thing") and reader.reads("thing")
    assert not reader.reads("thing", "unknown")
    assert kinds.asked == ["thing"]
    assert EVERYTHING.reads("thing", "unknown", "anything")


def test_a_change_history_keeps_only_the_changes_its_reader_may_see(kinds):
    _thing(history_of="thing")
    changes = [
        {"field": "title"},
        {"field": "people"},
        {"field": "vendor"},
        {"field": "retired"},
    ]
    kinds.readable |= {"vendor"}
    assert changes_shown("thing", changes, Reader(None, None)) == [
        {"field": "title"},
        {"field": "vendor"},
    ]
    kinds.readable |= {"thing", "person"}
    assert changes_shown("thing", changes, Reader(None, None)) == changes
    # An entity type with no history plan carries no other records.
    kinds.readable.clear()
    assert changes_shown("other", changes, Reader(None, None)) == changes


def test_a_plan_is_declared_once_and_consistently(kinds):
    _thing()
    with pytest.raises(ValueError, match="thing already has a plan"):
        _thing()
    with pytest.raises(ValueError, match="both its own and carried"):
        disclosure.plan("a", kind="thing", own=("x",), carries={"x": ("person",)})
    with pytest.raises(ValueError, match="names no kind"):
        disclosure.plan("b", kind="thing", own=(), carries={"x": ()})
    with pytest.raises(ValueError, match="only a carried field"):
        disclosure.plan(
            "c", kind="thing", own=("x",), carries={}, reduced={"x": lambda v: v}
        )
    with pytest.raises(ValueError, match="thing already has a reading rule"):
        disclosure.reads_kinds(lambda db, user: True, "thing")
    assert isinstance(disclosure.PLANS["thing"], Plan)


def test_a_meeting_names_people_and_documents_without_their_register_data():
    attendees = [
        {"person_id": "p", "name": "Ada", "email": "ada@example.org"},
        # The meeting's copy of a People record since deleted.
        {"person_id": None, "name": "Gone", "email": "gone@example.org"},
        {"id": "u", "username": "grace", "email": "grace@example.org"},
        None,
    ]
    assert _register_emails_left_out(attendees) == [
        {"person_id": "p", "name": "Ada", "email": None},
        {"person_id": None, "name": "Gone", "email": None},
        {"id": "u", "username": "grace", "email": "grace@example.org"},
        None,
    ]
    links = [
        {
            "title": "Policy",
            "document": {"id": "d", "title": "Policy", "display": "Policy", "x": 1},
        },
        {"title": "Site", "url": "https://example.org/", "document": None},
    ]
    assert _documents_by_title(links) == [
        {
            "title": "Policy",
            "document": {"id": "d", "title": "Policy", "display": "Policy"},
        },
        {"title": "Site", "url": "https://example.org/", "document": None},
    ]


def test_an_asset_owner_is_told_of_its_stock_but_not_its_licence():
    reasons = [{"kind": "stock"}, {"kind": "license"}, {"kind": "warranty"}]
    assert _without_licence_reasons(reasons) == [
        {"kind": "stock"},
        {"kind": "warranty"},
    ]


def test_a_mitigator_context_keeps_only_the_questionnaires_fields():
    context = {
        "source": "keen_mitigator",
        "risk_weights": {"Integrity": 3},
        "affected_suggestions": [{"label": "Ada"}],
    }
    assert kept_mitigator_context(context) == {
        "source": "keen_mitigator",
        "risk_weights": {"Integrity": 3},
    }
    assert kept_mitigator_context(None) == {}
    assert "affected_suggestions" not in MITIGATOR_CONTEXT_FIELDS


# --- No hand-rolled masks --------------------------------------------------


def readable_flags(source: str, filename: str) -> list[str]:
    """Each function taking a ``readable`` flag: an answer masking fields by a
    hand-passed boolean instead of its plan."""
    return [
        f"{filename}:{node.lineno} {node.name}"
        for node in ast.walk(ast.parse(source, filename))
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and any(
            argument.arg == "readable"
            for argument in [*node.args.args, *node.args.kwonlyargs]
        )
    ]


def test_answers_mask_fields_by_their_plans_alone():
    app = API / "app"
    found = [
        flag
        for path in sorted(app.rglob("*.py"))
        for flag in readable_flags(path.read_text(), str(path.relative_to(app)))
    ]
    assert found == []
    # The check finds the flag the risk answer once took.
    old = "def _risk_out(db, risk, *, readable: bool):\n    pass\n"
    assert readable_flags(old, "services/risks.py") == ["services/risks.py:1 _risk_out"]
