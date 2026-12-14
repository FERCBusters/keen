"""Lists read what their records need for all of them at once.

Each list below sends the same number of statements however many records it
shows, and answers with exactly what serialising each record alone answers.
"""

from pathlib import Path
from types import SimpleNamespace

import pytest
from app.core import managed_configuration
from app.core.config import settings
from app.db.models import (
    ControlItem,
    Framework,
    FrameworkClause,
    IsmsEntityControlLink,
    ManagedConfiguration,
    Risk,
    RiskAsset,
)
from app.services.disclosure import EVERYTHING
from app.services.isms import serializers
from app.services.risks import (
    _risk_clauses,
    _risk_controls,
    _risk_list,
    _risk_out,
    risk_links,
)

# Imported fixture: the assembled application with an in-memory session store.
from tests.test_assembled_authority_regressions import (
    keen,  # noqa: F401
    unsafe,
)
from tests.test_session_and_permission_refusals import statements

FW = "A"


@pytest.fixture
def world(keen):  # noqa: F811 - fixture imported above
    db = keen.db
    db.add_all([Framework(slug=FW), Framework(slug="B")])
    controls = [
        ControlItem(framework_slug=FW, ref=f"A.{n}", type="annex_control", title="C")
        for n in (1, 2, 3)
    ]
    clauses = [
        FrameworkClause(framework_slug=FW, ref=f"4.{n}", title="Clause", sort_order=n)
        for n in (1, 2, 3)
    ]
    db.add_all([*controls, *clauses])
    db.flush()
    # Sub-clauses, which the clause list counts for each clause.
    db.add_all(
        FrameworkClause(
            framework_slug=FW,
            ref=f"{clause.ref}.1",
            title="Sub-clause",
            parent_clause_id=clause.id,
            sort_order=9,
        )
        for clause in clauses
    )
    db.commit()
    manager = keen.user("isms.manage", "risk.manage")
    client = keen.client(manager)

    def send(method, path, body=None, **params):
        response = client.request(
            method,
            path,
            params={"framework": FW, **params},
            headers=unsafe(client) if method != "GET" else {},
            **({"json": body} if body is not None else {}),
        )
        assert response.status_code == 200, (path, response.text)
        return response.json()

    created = {"n": 0}

    def grow(count):
        """Add ``count`` linked records of each kind, each naming its own
        category, licence and owning role."""
        links = {
            "controls": [c.ref for c in controls[:2]],
            "clauses": [c.ref for c in clauses[:2]],
        }
        for _ in range(count):
            n = created["n"] = created["n"] + 1
            role = send("POST", "/v1/isms/org-nodes", {"name": f"Role {n}", **links})
            licence = send("POST", "/v1/isms/licenses", {"name": f"Licence {n}"})
            asset = send(
                "POST",
                "/v1/isms/assets",
                {
                    "asset": f"Asset {n}",
                    "category_name": f"Category {n}",
                    "subcategory_name": f"Subcategory {n}",
                    "license_id": licence["id"],
                    "owner_org_node_id": role["id"],
                    **links,
                },
            )
            send(
                "POST",
                "/v1/isms/objectives",
                {"requirement": f"Need {n}", "goal": f"Goal {n}", **links},
            )
            send("POST", "/v1/isms/documents", {"title": f"Policy {n}", **links})
            send(
                "POST",
                "/v1/risks",
                {
                    "asset_id": asset["id"],
                    "risk_types": ["Confidentiality"],
                    "threat_summary": f"Threat {n}",
                    "register_likelihood": 2,
                    "register_impact": 2,
                    "register_residual_likelihood": 1,
                    "register_residual_impact": 1,
                    "framework": FW,
                    **links,
                },
            )

    def count(path, **params):
        with statements(db) as seen:
            send("GET", path, **params)
        return len(seen)

    return SimpleNamespace(
        db=db, keen=keen, grow=grow, count=count, controls=controls, clauses=clauses
    )


LISTS = (
    ("/v1/isms/summary", {}),
    ("/v1/isms/meta", {}),
    ("/v1/isms/assets", {}),
    ("/v1/statement-of-applicability", {}),
    ("/v1/risks", {}),
    ("/v1/risks/categories", {}),
    ("/v1/clauses", {}),
)


def test_lists_send_as_many_statements_for_three_records_as_for_one(world):
    world.grow(1)
    first = {path: world.count(path, **params) for path, params in LISTS}
    world.grow(2)
    after = {path: world.count(path, **params) for path, params in LISTS}
    assert after == first


def test_a_control_lists_its_risks_in_statements_that_do_not_grow(world):
    control = world.controls[0]
    path = f"/v1/controls/{control.id}/risks"
    world.grow(1)
    first = world.count(path)
    world.grow(2)
    assert world.count(path) == first


def test_listed_assets_and_risks_answer_as_each_does_alone(world):
    world.grow(3)
    db = world.db
    assets = db.query(RiskAsset).order_by(RiskAsset.name).all()
    for include_links in (True, False):
        alone = [
            serializers._asset_out(
                db, row, FW, reader=EVERYTHING, include_links=include_links
            )
            for row in assets
        ]
        listed = serializers.asset_list_out(
            db, assets, FW, reader=EVERYTHING, include_links=include_links
        )
        assert listed == alone
    assert {item["risk_count"] for item in listed} == {1}
    assert {item["control_count"] for item in alone if "control_count" in item} <= {2}

    risks = db.query(Risk).order_by(Risk.threat_summary).all()
    alone = [_risk_out(db, row, framework=FW, reader=EVERYTHING) for row in risks]
    assert _risk_list(db, risks, reader=EVERYTHING, framework=FW) == alone
    assert {(r["control_count"], r["clause_count"]) for r in alone} == {(2, 2)}
    links = risk_links(db, [row.id for row in risks], FW)
    for row in risks:
        assert links[row.id] == (
            _risk_controls(db, row.id, FW),
            _risk_clauses(db, row.id, FW),
        )
    assert risk_links(db, [], FW) == {}
    assert _risk_list(db, [], reader=EVERYTHING, framework=FW) == []


def test_links_read_for_a_list_are_dropped_when_links_change(world):
    world.grow(1)
    db = world.db
    asset = db.query(RiskAsset).one()
    serializers.prefetch_links(db, "asset", [asset.id], FW)
    # The links are replaced with a bulk delete, as an edit does.
    db.query(IsmsEntityControlLink).filter_by(entity_id=asset.id).delete(
        synchronize_session=False
    )
    out = serializers._attach_links(db, {}, "asset", asset.id, FW, True)
    assert out["controls"] == []
    db.rollback()

    serializers.prefetch_links(db, "asset", [asset.id], FW)
    db.commit()
    with statements(db) as seen:
        serializers._attach_links(db, {}, "asset", asset.id, FW, True)
    # Read afresh after the commit.
    assert len([sql for sql in seen if "FROM control_items" in sql]) == 1
    assert len([sql for sql in seen if "FROM framework_clauses" in sql]) == 1


def test_admin_listings_read_their_configuration_documents_in_one_query(
    world, monkeypatch
):
    # The documents the image ships under /app/config, read from the repository.
    shipped = Path(__file__).resolve().parents[3] / "config"
    for field in type(settings).model_fields:
        value = getattr(settings, field)
        if isinstance(value, str) and value.startswith("/app/config/"):
            monkeypatch.setattr(settings, field, str(shipped / Path(value).name))
    admin = world.keen.user(role="admin")
    client = world.keen.client(admin)
    for path in (
        "/v1/admin/managed-configurations",
        "/v1/admin/evidence-definitions",
        "/v1/admin/source-catalogue",
    ):
        with statements(world.db) as seen:
            assert client.get(path).status_code == 200
        reads = [sql for sql in seen if "FROM managed_configurations" in sql]
        assert len(reads) == 1, (path, len(reads))


def test_an_absent_document_is_read_once_until_the_session_adds_or_commits(world):
    db = world.db

    def reads(seen):
        return len([sql for sql in seen if "FROM managed_configurations" in sql])

    with statements(db) as seen:
        assert managed_configuration.stored_configuration(db, "gitea") is None
        assert managed_configuration.stored_configuration(db, "gitea") is None
    assert reads(seen) == 1
    db.add(ManagedConfiguration(name="gitea", document={"x": 1}, version=1))
    assert managed_configuration.stored_configuration(db, "gitea").document == {"x": 1}
    db.rollback()
    # After the rollback the session asks again and finds nothing stored.
    with statements(db) as seen:
        assert managed_configuration.stored_configuration(db, "gitea") is None
    assert reads(seen) == 1


def test_a_stand_in_session_without_session_state_reads_each_document_itself():
    class StandIn:
        reads = 0

        def get(self, model, name):
            self.reads += 1

    db = StandIn()
    assert managed_configuration.stored_configuration(db, "gitea") is None
    assert managed_configuration.stored_configuration(db, "gitea") is None
    assert db.reads == 2
    # There is nowhere to note what one query found, so none is made.
    managed_configuration.read_stored_configurations(db, ["gitea", "rules"])


def test_shipped_documents_are_parsed_once_and_handed_out_as_copies(tmp_path):
    path = tmp_path / "shipped.yml"
    path.write_text("items:\n  - one\n")
    first = managed_configuration._shipped("shipped", str(path))
    first["items"].append("changed by a caller")
    assert managed_configuration._shipped("shipped", str(path)) == {"items": ["one"]}
    # A replaced file is read again.
    path.write_text("items:\n  - one\n  - two\n")
    assert managed_configuration._shipped("shipped", str(path)) == {
        "items": ["one", "two"]
    }
    path.write_text("- not\n- an object\n")
    with pytest.raises(ValueError, match="must be an object"):
        managed_configuration._shipped("shipped", str(path))
