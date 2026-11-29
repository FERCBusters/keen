"""Framework node edits for frameworks known only from their controls, clauses
saved again, and imported clause hierarchies, through the assembled app."""

import uuid

from app.db.models import ControlClauseLink, ControlItem, Framework, FrameworkClause
from app.services import frameworks

from tests.test_assembled_authority_regressions import keen as keen
from tests.test_framework_api_workflows import HOSTILE, _node
from tests.test_framework_api_workflows import admin as admin

BASE = "/v1/admin/frameworks/A/nodes"


def test_a_framework_known_only_from_its_controls_gains_its_row_on_edit(keen, admin):
    keen.db.add(ControlItem(framework_slug="legacy", type="annex_control", ref="L.1"))
    keen.db.commit()
    assert keen.db.query(Framework).filter_by(slug="legacy").count() == 0

    saved = admin(
        "PUT",
        "/v1/admin/frameworks/legacy/nodes/annex_control/L.2",
        _node(ref="L.2", title="Legacy logging"),
    )
    assert saved["created"] is True
    keen.db.expire_all()
    row = keen.db.query(Framework).filter_by(slug="legacy").one()
    assert (row.slug, row.name) == ("legacy", "legacy")
    refs = {
        c.ref for c in keen.db.query(ControlItem).filter_by(framework_slug="legacy")
    }
    assert refs == {"L.1", "L.2"}
    # A framework with its row keeps it, and gains no second one.
    admin(
        "PUT",
        "/v1/admin/frameworks/legacy/nodes/annex_control/L.3",
        _node(ref="L.3", title="Legacy alerts"),
    )
    assert keen.db.query(Framework).filter_by(slug="legacy").count() == 1


def test_saving_a_clause_again_updates_its_one_clause_record(keen, admin):
    admin("PUT", f"{BASE}/clause/4", _node("clause", "4", "Context", sort_order=1))
    admin("PUT", f"{BASE}/clause/5", _node("clause", "5", "Leadership"))
    again = admin(
        "PUT",
        f"{BASE}/clause/5",
        _node("clause", "5", "Leadership and commitment", parent_ref="4", sort_order=3),
    )
    assert again["created"] is False
    keen.db.expire_all()
    (clause,) = keen.db.query(FrameworkClause).filter_by(framework_slug="A", ref="5")
    assert (clause.title, clause.sort_order, clause.parent.ref) == (
        "Leadership and commitment",
        3,
        "4",
    )
    assert clause.meta["parent_ref"] == "4"


def test_an_imported_clause_with_child_clauses_cannot_be_deleted(keen, admin):
    # Imported catalogues record the clause hierarchy on the clause records;
    # their catalogue rows carry no parent reference.
    db = keen.db
    parent = FrameworkClause(framework_slug="A", ref="6", title="Planning")
    db.add(parent)
    db.flush()
    db.add(
        FrameworkClause(
            framework_slug="A", ref="6.1", title="Risks", parent_clause_id=parent.id
        )
    )
    db.add_all(
        [
            ControlItem(framework_slug="A", type="clause", ref="6", title="Planning"),
            ControlItem(framework_slug="A", type="clause", ref="6.1", title="Risks"),
        ]
    )
    db.commit()

    refused = admin("DELETE", f"{BASE}/clause/6", status=409)
    assert refused["detail"] == "Move or delete child clauses first"
    db.expire_all()
    assert {c.ref for c in db.query(FrameworkClause).filter_by(framework_slug="A")} == {
        "6",
        "6.1",
    }
    assert db.query(ControlItem).filter_by(framework_slug="A", ref="6").count() == 1


def test_a_control_out_of_scope_needs_a_reason_and_keeps_its_justification(keen, admin):
    base = f"{BASE}/annex_control/A.5"
    saved = admin(
        "PUT", base, _node(ref="A.5", title="Policies", justification="best_practice")
    )
    keen.db.add(ControlItem(framework_slug="A", type="clause", ref="4", title="Ctx"))
    keen.db.commit()

    # Out of scope needs a reason; an empty or blank one is refused.
    for reason in (None, "", "   "):
        refused = admin(
            "PUT",
            base,
            _node(ref="A.5", in_scope=False, exclusion_reason=reason),
            status=400,
        )
        assert refused["detail"] == "Explain why this control is out of scope"
    admin(
        "PUT",
        base,
        _node(
            ref="A.5",
            in_scope=False,
            justification="Best Practice",
            exclusion_reason=f"  {HOSTILE}  ",
        ),
    )
    (node,) = [n for n in admin("GET", BASE)["items"] if n["ref"] == "A.5"]
    assert (node["in_scope"], node["justification"], node["exclusion_reason"]) == (
        False,
        "Best Practice",
        HOSTILE,
    )
    # The control's own record carries the reason to every reader.
    detail = admin("GET", f"/v1/controls/{saved['id']}?framework=A")
    assert (detail["in_scope"], detail["exclusion_reason"]) == (False, HOSTILE)

    # Back in scope, the reason goes; clearing the justification clears it.
    admin("PUT", base, _node(ref="A.5", exclusion_reason="ignored while in scope"))
    keen.db.expire_all()
    meta = keen.db.get(ControlItem, uuid.UUID(saved["id"])).meta
    assert "exclusion_reason" not in meta and "justification" not in meta
    (node,) = [n for n in admin("GET", BASE)["items"] if n["ref"] == "A.5"]
    assert (node["justification"], node["exclusion_reason"]) == (None, None)

    rejected = (
        (base, _node(ref="A.5", justification="Because"), 400),
        (base, _node(ref="A.5", justification="x" * 129), 422),
        (
            base,
            _node(ref="A.5", in_scope=False, exclusion_reason="x" * 4001),
            422,
        ),
        (
            f"{BASE}/clause/4",
            _node("clause", "4", "Ctx", justification="Best Practice"),
            400,
        ),
        (f"{BASE}/clause/4", _node("clause", "4", "Ctx", exclusion_reason="No"), 400),
    )
    for path, body, status in rejected:
        admin("PUT", path, body, status=status)
    # A clause out of scope needs no reason: only controls have one.
    admin("PUT", f"{BASE}/clause/4", _node("clause", "4", "Ctx", in_scope=False))


def test_a_legacy_justification_key_is_read_and_replaced_on_save(keen, admin):
    keen.db.add(
        ControlItem(
            framework_slug="A",
            type="annex_control",
            ref="A.6",
            title="Legacy",
            meta={"soa_justification": "risk_assessment"},
        )
    )
    keen.db.commit()
    (node,) = [n for n in admin("GET", BASE)["items"] if n["ref"] == "A.6"]
    assert node["justification"] == "Result of Risk Assessment"
    admin(
        "PUT",
        f"{BASE}/annex_control/A.6",
        _node(ref="A.6", title="Legacy", justification="Limited Applicability"),
    )
    keen.db.expire_all()
    (row,) = keen.db.query(ControlItem).filter_by(framework_slug="A", ref="A.6")
    assert "soa_justification" not in row.meta
    assert row.meta["justification"] == "Limited Applicability"


def test_saving_a_control_keeps_the_applicability_of_its_clauses(keen, admin):
    for ref in ("4.1", "4.2"):
        admin("PUT", f"{BASE}/clause/{ref}", _node("clause", ref, f"Clause {ref}"))
    saved = admin(
        "PUT", f"{BASE}/annex_control/A.7", _node(ref="A.7", clause_refs=["4.1"])
    )
    control_id = uuid.UUID(saved["id"])
    (link,) = keen.db.query(ControlClauseLink).filter_by(control_item_id=control_id)
    link.applicability = "partially_applicable"
    keen.db.commit()

    admin(
        "PUT",
        f"{BASE}/annex_control/A.7",
        _node(ref="A.7", title="Edited", clause_refs=["4.1", "4.2"]),
    )
    keen.db.expire_all()
    links = {
        link.clause.ref: link.applicability
        for link in keen.db.query(ControlClauseLink).filter_by(
            control_item_id=control_id
        )
    }
    assert links == {"4.1": "partially_applicable", "4.2": "applicable"}
    admin("PUT", f"{BASE}/annex_control/A.7", _node(ref="A.7", clause_refs=["4.2"]))
    keen.db.expire_all()
    refs = [
        link.clause.ref
        for link in keen.db.query(ControlClauseLink).filter_by(
            control_item_id=control_id
        )
    ]
    assert refs == ["4.2"]


def test_control_edits_are_in_its_changelog_and_refresh_cached_lists(
    keen, admin, monkeypatch
):
    cleared = []
    monkeypatch.setattr(frameworks, "cache_delete_prefix", lambda: cleared.append(1))
    saved = admin("PUT", f"{BASE}/annex_control/A.8", _node(ref="A.8", title="Backups"))
    admin(
        "PUT",
        f"{BASE}/annex_control/A.8",
        _node(
            ref="A.8", title="Backups", in_scope=False, exclusion_reason="Cloud only"
        ),
    )
    history = admin("GET", f"/v1/controls/{saved['id']}/changelog")["items"]
    assert [item["action"] for item in history] == ["updated", "created"]
    changes = {c["field"]: (c["before"], c["after"]) for c in history[0]["changes"]}
    assert changes["in_scope"] == (True, False)
    assert changes["exclusion_reason"] == (None, "Cloud only")
    assert history[0]["changed_by_username"]
    assert (
        history[0]["request_path"] == "/v1/admin/frameworks/A/nodes/annex_control/A.8"
    )
    admin("DELETE", f"{BASE}/annex_control/A.8")
    assert len(cleared) == 3
