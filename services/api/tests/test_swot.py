"""SWOT regressions through password login, middleware and domain operations."""

from app.db.models import (
    EntityChangelog,
    IsmsSwot,
    IsmsSwotLink,
    Risk,
    RiskAsset,
    RiskAssetSubcategory,
    RiskCategory,
)

from tests.test_assembled_authority_regressions import keen as keen
from tests.test_assembled_authority_regressions import unsafe


def create(client, **values):
    response = client.post(
        "/v1/isms/swot",
        json={"title": "Pandemic", "kind": "threat", **values},
        headers=unsafe(client),
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_swot_permissions_csrf_validation_and_history(keen):
    manager = keen.client(keen.user("isms.manage"))
    reader = keen.client(keen.user("isms.read"))
    denied = keen.client(keen.user())
    anon = keen.client()
    refused = anon.get("/v1/isms/swot")
    assert (refused.status_code, refused.json()) == (
        401,
        {"detail": "Not authenticated"},
    )
    refused = denied.get("/v1/isms/swot")
    assert (refused.status_code, refused.json()) == (
        403,
        {"detail": "isms.read permission required"},
    )
    refused = reader.post(
        "/v1/isms/swot", json={"title": "blocked"}, headers=unsafe(reader)
    )
    assert (refused.status_code, refused.json()) == (
        403,
        {"detail": "isms.manage permission required"},
    )
    refused = manager.post("/v1/isms/swot", json={"title": "blocked"})
    assert (refused.status_code, refused.json()) == (
        403,
        {"detail": "CSRF token missing or invalid"},
    )
    refused = manager.post(
        "/v1/isms/swot",
        json={"title": "blocked"},
        headers={**unsafe(manager), "Origin": "https://evil.example"},
    )
    assert (refused.status_code, refused.json()) == (
        403,
        {"detail": "CSRF token missing or invalid"},
    )
    assert keen.db.query(IsmsSwot).count() == 0
    for value, problem in [
        (0, ("greater_than_equal", "Input should be greater than or equal to 1")),
        (6, ("less_than_equal", "Input should be less than or equal to 5")),
        (True, ("int_type", "Input should be a valid integer")),
        ("3", ("int_type", "Input should be a valid integer")),
    ]:
        refused = manager.post(
            "/v1/isms/swot",
            json={"title": "bad", "significance": value},
            headers=unsafe(manager),
        )
        kind, msg = problem
        assert (refused.status_code, refused.json()) == (
            422,
            {"detail": [{"type": kind, "loc": ["body", "significance"], "msg": msg}]},
        )
    root = create(manager, title="<img src=x onerror=alert(1)>", significance=5)
    assert reader.get("/v1/isms/swot/" + root["id"]).json()["title"] == root["title"]
    assert reader.get("/v1/isms/swot?kind=threat&significance=5").json()["total"] == 1
    assert reader.get("/v1/isms/swot?kind=opportunity").json()["total"] == 0
    path = "/v1/isms/swot/" + root["id"]
    assert (
        manager.patch(
            path,
            json={"status": "planned", "expected_version": 1},
            headers=unsafe(manager),
        ).status_code
        == 200
    )
    refused = manager.patch(
        path,
        json={"status": "completed", "expected_version": 1},
        headers=unsafe(manager),
    )
    assert (refused.status_code, refused.json()) == (
        409,
        {"detail": "This SWOT item changed. Reload before saving."},
    )
    refused = manager.patch(
        path, json={"kind": None, "expected_version": 2}, headers=unsafe(manager)
    )
    assert (refused.status_code, refused.json()) == (
        400,
        {"detail": "kind cannot be empty"},
    )
    refused = manager.patch(
        path,
        json={
            "start_date": "2026-10-20",
            "target_date": "2026-10-01",
            "expected_version": 2,
        },
        headers=unsafe(manager),
    )
    assert (refused.status_code, refused.json()) == (
        400,
        {"detail": "Target date must be on or after start date"},
    )
    assert reader.get(path).json()["status"] == "planned"
    assert (
        keen.db.query(EntityChangelog).filter_by(entity_type="isms_swot").count() == 2
    )
    refused = manager.delete(path + "?expected_version=1", headers=unsafe(manager))
    assert (refused.status_code, refused.json()) == (
        409,
        {"detail": "This SWOT item changed. Reload before saving."},
    )
    assert (
        manager.delete(
            path + "?expected_version=2", headers=unsafe(manager)
        ).status_code
        == 200
    )


def test_swot_hierarchy_cycles_quadrants_and_delete(keen):
    client = keen.client(keen.user("isms.manage"))
    root = create(client)
    child = create(client, title="Supply chain", parent_id=root["id"])
    path = "/v1/isms/swot/" + root["id"]
    for payload, detail in [
        (
            {"parent_id": child["id"]},
            "Hierarchy must be acyclic and at most 12 levels deep",
        ),
        (
            {"parent_id": root["id"]},
            "Hierarchy must be acyclic and at most 12 levels deep",
        ),
        ({"kind": "strength"}, "Move children before changing quadrant"),
    ]:
        result = client.patch(
            path, json={**payload, "expected_version": 1}, headers=unsafe(client)
        )
        assert (result.status_code, result.json()) == (400, {"detail": detail})
    refused = client.delete(path + "?expected_version=1", headers=unsafe(client))
    assert (refused.status_code, refused.json()) == (
        409,
        {"detail": "Move child items and remove audit scopes before deleting"},
    )
    for depth in range(2, 12):
        child = create(client, title=f"Level {depth + 1}", parent_id=child["id"])
    result = client.post(
        "/v1/isms/swot",
        json={"title": "Too deep", "kind": "threat", "parent_id": child["id"]},
        headers=unsafe(client),
    )
    assert (result.status_code, result.json()) == (
        400,
        {"detail": "Hierarchy must be acyclic and at most 12 levels deep"},
    )


def test_links_require_target_access_and_do_not_leak_in_history(keen):
    admin = keen.client(keen.user(role="admin"))
    manager = keen.client(keen.user("isms.manage"))
    root = create(admin)
    category = RiskCategory(name="Category")
    keen.db.add(category)
    keen.db.flush()
    sub = RiskAssetSubcategory(name="Sub", category_id=category.id)
    keen.db.add(sub)
    keen.db.flush()
    asset = RiskAsset(name="Asset", category_id=category.id, subcategory_id=sub.id)
    keen.db.add(asset)
    keen.db.flush()
    risk = Risk(asset_id=asset.id, threat_summary="Restricted risk title")
    keen.db.add(risk)
    keen.db.commit()
    rejected = manager.post(
        "/v1/isms/swot",
        json={
            "title": "Restricted draft",
            "links": [{"target_type": "risk", "target_id": str(risk.id)}],
        },
        headers=unsafe(manager),
    )
    assert (rejected.status_code, rejected.json()) == (
        404,
        {"detail": "Related item not available"},
    )
    assert keen.db.query(IsmsSwot).count() == 1
    body = {"target_type": "risk", "target_id": str(risk.id), "expected_version": 1}
    path = "/v1/isms/swot/" + root["id"]
    refused = manager.post(path + "/links", json=body, headers=unsafe(manager))
    assert (refused.status_code, refused.json()) == (
        404,
        {"detail": "Related item not available"},
    )
    assert keen.db.query(IsmsSwotLink).count() == 0
    assert (
        admin.post(path + "/links", json=body, headers=unsafe(admin)).status_code == 200
    )
    assert len(admin.get(path).json()["links"]) == 1
    assert manager.get(path).json()["links"] == []
    refused = manager.get(f"/v1/isms/swot?target_type=risk&target_id={risk.id}")
    assert (refused.status_code, refused.json()) == (
        404,
        {"detail": "Related item not available"},
    )
    assert manager.get("/v1/isms/swot-choices/risk").json()["items"] == []
    history = manager.get(path + "/changelog").text
    assert str(risk.id) not in history and "Restricted risk title" not in history
    assert (
        admin.get(f"/v1/isms/swot?target_type=risk&target_id={risk.id}").json()["total"]
        == 1
    )


def test_swot_questions_and_audit_scope_permissions(without_implied_permissions, keen):
    from app.db.models import Audit
    from mosp.core.datetime_utils import utc_now_naive

    owner = keen.user("isms.manage", "isms.read", "audits.manage", "question.create")
    client = keen.client(owner)
    root = create(client)
    denied = keen.client(keen.user("question.create", "audits.manage"))
    qpath = f"/v1/questions/entities/isms_swot/{root['id']}"
    refused = denied.get(qpath)
    assert (refused.status_code, refused.json()) == (
        403,
        {"detail": "ISMS access required"},
    )
    refused = denied.post(qpath, json={"body": "blocked"}, headers=unsafe(denied))
    assert (refused.status_code, refused.json()) == (
        403,
        {"detail": "ISMS access required"},
    )
    result = client.post(
        qpath, json={"body": "How do we test continuity?"}, headers=unsafe(client)
    )
    assert result.status_code == 200, result.text
    assert len(client.get(qpath).json()["threads"]) == 1
    audit = Audit(
        title="SWOT audit",
        framework_slug="ISO27001:2022",
        status="open",
        audit_type="internal",
        created_by_user_id=owner.id,
        created_at=utc_now_naive(),
        updated_at=utc_now_naive(),
    )
    keen.db.add(audit)
    keen.db.commit()
    scope = f"/v1/audits/{audit.id}/scope"
    payload = {"swot_ids": [root["id"]]}
    refused = denied.put(scope, json=payload, headers=unsafe(denied))
    assert (refused.status_code, refused.json()) == (
        403,
        {
            "detail": "Only the audit creator or an audit administrator can edit this audit"
        },
    )
    result = client.put(scope, json=payload, headers=unsafe(client))
    assert result.status_code == 200, result.text
    assert result.json()["scoped_swot"][0]["id"] == root["id"]
    refused = client.delete(
        f"/v1/isms/swot/{root['id']}?expected_version=1", headers=unsafe(client)
    )
    assert (refused.status_code, refused.json()) == (
        409,
        {"detail": "Move child items and remove audit scopes before deleting"},
    )
    # An unrelated scope edit preserves explicit SWOT scope.
    assert (
        client.put(scope, json={}, headers=unsafe(client)).json()["scoped_swot"][0][
            "id"
        ]
        == root["id"]
    )
    audit.status = "completed"
    keen.db.commit()
    refused = client.put(scope, json={"swot_ids": []}, headers=unsafe(client))
    assert (refused.status_code, refused.json()) == (
        409,
        {
            "detail": "This audit is completed and cannot be modified. Change its status back to Open or In progress before editing it."
        },
    )


def test_framework_mappings_sampling_and_objective_dates(keen):
    from app.db.models import (
        AuditEvidence,
        ControlItem,
        Framework,
        FrameworkClause,
    )

    client = keen.client(keen.user("isms.manage", "audits.manage", "isms.read"))
    fw = Framework(slug="swot-test", name="SWOT test")
    keen.db.add(fw)
    keen.db.flush()
    control = ControlItem(
        framework_slug=fw.slug, ref="A.1", title="Continuity", type="annex_control"
    )
    clause = FrameworkClause(framework_slug=fw.slug, ref="6.1", title="Planning")
    keen.db.add_all([control, clause])
    keen.db.commit()
    response = client.post(
        "/v1/isms/swot?framework=swot-test",
        json={
            "title": "Continuity",
            "kind": "strength",
            "controls": ["A.1"],
            "clauses": ["6.1"],
        },
        headers=unsafe(client),
    )
    assert response.status_code == 200, response.text
    item = response.json()
    assert item["controls"][0]["ref"] == "A.1"
    assert (
        client.get("/v1/isms/swot?framework=swot-test&control=A.1&clause=6.1").json()[
            "total"
        ]
        == 1
    )
    assert (
        client.get(f"/v1/controls/{control.id}/isms?framework=swot-test").json()[
            "swot"
        ][0]["id"]
        == item["id"]
    )
    before = keen.db.query(IsmsSwot).count()
    refused = client.post(
        "/v1/isms/swot?framework=swot-test",
        json={"title": "Rejected", "controls": ["missing"]},
        headers=unsafe(client),
    )
    assert (refused.status_code, refused.json()) == (
        400,
        {"detail": "Unknown control: missing"},
    )
    assert keen.db.query(IsmsSwot).count() == before
    audit = client.post(
        "/v1/audits",
        json={"title": "Continuity review", "framework_slug": fw.slug},
        headers=unsafe(client),
    ).json()
    sample = client.post(
        f"/v1/audits/{audit['id']}/evidence",
        json={"entity_type": "isms_swot", "entity_id": item["id"]},
        headers=unsafe(client),
    )
    assert sample.status_code == 200, sample.text
    assert keen.db.query(AuditEvidence).count() == 1
    for dates, detail in [
        (
            {"start_date": "2026-11-01", "completion_target_date": "2026-10-01"},
            "Target date must be on or after start date",
        ),
        ({"completion_target_date": "Quarterly"}, "Target date must use YYYY-MM-DD"),
        ({"completion_target_date": "20261101"}, "Target date must use YYYY-MM-DD"),
    ]:
        result = client.post(
            "/v1/isms/objectives",
            json={"requirement": "R", "goal": "G", **dates},
            headers=unsafe(client),
        )
        assert (result.status_code, result.json()) == (400, {"detail": detail})
    result = client.post(
        "/v1/isms/objectives",
        json={
            "requirement": "R",
            "goal": "G",
            "start_date": "2026-10-01",
            "completion_target_date": "2026-11-01",
            "status": "under_review",
        },
        headers=unsafe(client),
    )
    assert result.status_code == 200, result.text
    assert client.get("/v1/isms/objectives?status=under_review").json()["total"] == 1
    assert client.get("/v1/isms/objectives?status=planned").json()["total"] == 0


def test_swot_audit_scope_survives_scheduled_instantiation(keen):
    from app.db.models import Audit, AuditSwotScope
    from app.services.audit_schedules import _copy_template_scope_and_attendees

    client = keen.client(keen.user("isms.manage"))
    item = create(client)
    template = Audit(
        title="Template", framework_slug="ISO27001:2022", status="template"
    )
    audit = Audit(title="Occurrence", framework_slug="ISO27001:2022", status="open")
    keen.db.add_all([template, audit])
    keen.db.flush()
    import uuid

    keen.db.add(AuditSwotScope(audit_id=template.id, swot_id=uuid.UUID(item["id"])))
    keen.db.flush()
    _copy_template_scope_and_attendees(keen.db, template=template, audit=audit)
    keen.db.flush()
    assert keen.db.query(AuditSwotScope).filter_by(audit_id=audit.id).count() == 1


def test_swot_mapping_ids_are_framework_scoped_and_preserve_other_frameworks(keen):
    from app.db.models import ControlItem, Framework, FrameworkClause

    client = keen.client(keen.user("isms.manage", "isms.read"))
    records = {}
    for namespace in ("swot-a", "swot-b"):
        keen.db.add(Framework(slug=namespace, name=namespace))
        keen.db.flush()
        control = ControlItem(
            framework_slug=namespace, ref="A.1", title=namespace, type="annex_control"
        )
        clause = FrameworkClause(framework_slug=namespace, ref="6.1", title=namespace)
        keen.db.add_all([control, clause])
        keen.db.flush()
        records[namespace] = {
            "controls": [str(control.id)],
            "clauses": [str(clause.id)],
        }
    keen.db.commit()
    response = client.post(
        "/v1/isms/swot?framework=swot-a",
        json={"title": "Stable team", "kind": "strength", **records["swot-a"]},
        headers=unsafe(client),
    )
    assert response.status_code == 200, response.text
    item = response.json()
    assert item["start_date"] is None and item["target_date"] is None
    path = "/v1/isms/swot/" + item["id"]
    response = client.patch(
        path + "?framework=swot-b",
        json={**records["swot-b"], "expected_version": item["version"]},
        headers=unsafe(client),
    )
    assert response.status_code == 200, response.text
    version = response.json()["version"]
    for field, kind in (("controls", "control"), ("clauses", "clause")):
        foreign = records["swot-b"][field]
        response = client.patch(
            path + "?framework=swot-a",
            json={field: foreign, "expected_version": version},
            headers=unsafe(client),
        )
        # Another framework's identifiers are unknown in this one.
        assert (response.status_code, response.json()) == (
            400,
            {"detail": f"Unknown {kind}: {foreign[0]}"},
        )
    for namespace in records:
        current = client.get(path + "?framework=" + namespace).json()
        assert current["version"] == version
        for field in ("controls", "clauses"):
            assert [record["id"] for record in current[field]] == records[namespace][
                field
            ]
    response = client.patch(
        path + "?framework=swot-b",
        json={"controls": [], "clauses": [], "expected_version": version},
        headers=unsafe(client),
    )
    assert response.status_code == 200, response.text
    assert client.get(path + "?framework=swot-b").json()["controls"] == []
    assert (
        client.get(path + "?framework=swot-a").json()["controls"][0]["id"]
        == records["swot-a"]["controls"][0]
    )


def test_draft_relationships_create_atomically_and_deduplicate(keen):
    from uuid import uuid4

    from app.db.models import IsmsObjective

    client = keen.client(keen.user("isms.manage"))
    objective = IsmsObjective(goal="Measurable response")
    keen.db.add(objective)
    keen.db.commit()
    link = {"target_type": "objective", "target_id": str(objective.id)}
    invalid = {"target_type": "risk", "target_id": str(uuid4())}
    before_history = keen.db.query(EntityChangelog).count()
    for extra, status, detail in [
        ({"links": [link, invalid]}, 404, "Related item not available"),
        (
            {"links": [link], "controls": ["missing-control"]},
            400,
            "Unknown control: missing-control",
        ),
    ]:
        response = client.post(
            "/v1/isms/swot",
            json={"title": "Atomic draft", **extra},
            headers=unsafe(client),
        )
        assert (response.status_code, response.json()) == (status, {"detail": detail})
        keen.db.expire_all()
        assert keen.db.query(IsmsSwot).count() == 0
        assert keen.db.query(IsmsSwotLink).count() == 0
        assert keen.db.query(EntityChangelog).count() == before_history
    created = create(client, links=[link, link])
    assert len(created["links"]) == 1
    assert created["links"][0]["target_id"] == str(objective.id)
    assert keen.db.query(IsmsSwotLink).count() == 1
    # A save that names no relationships keeps them; one that names them
    # replaces them, here with none.
    kept = client.patch(
        f"/v1/isms/swot/{created['id']}",
        json={"expected_version": 1, "response": "Rehearse"},
        headers=unsafe(client),
    )
    assert kept.status_code == 200, kept.text
    assert keen.db.query(IsmsSwotLink).count() == 1
    response = client.patch(
        f"/v1/isms/swot/{created['id']}",
        json={"expected_version": 2, "links": []},
        headers=unsafe(client),
    )
    assert (response.status_code, response.json()["links"]) == (200, [])
    assert keen.db.query(IsmsSwotLink).count() == 0
    history = client.get(f"/v1/isms/swot/{created['id']}/changelog").text
    assert str(objective.id) not in history
    assert objective.goal not in history


def test_draft_relationships_obey_disabled_features_and_payload_bound(keen):
    from app.db.models import IsmsObjective
    from app.services.features import update

    admin = keen.user(role="admin")
    client = keen.client(admin)
    objective = IsmsObjective(goal="Disabled objective")
    keen.db.add(objective)
    keen.db.commit()
    link = {"target_type": "objective", "target_id": str(objective.id)}
    response = client.post(
        "/v1/isms/swot",
        json={"title": "Too many", "links": [link] * 201},
        headers=unsafe(client),
    )
    assert (response.status_code, response.json()) == (
        422,
        {
            "detail": [
                {
                    "type": "too_long",
                    "loc": ["body", "links"],
                    "msg": "List should have at most 200 items after validation, not 201",
                }
            ]
        },
    )
    update(keen.db, admin, 0, {"objectives": False})
    response = client.post(
        "/v1/isms/swot",
        json={"title": "Disabled", "links": [link]},
        headers=unsafe(client),
    )
    assert (response.status_code, response.json()) == (
        404,
        {"detail": "Related feature is disabled"},
    )
    assert keen.db.query(IsmsSwot).count() == 0
    assert keen.db.query(IsmsSwotLink).count() == 0


def test_soa_swot_framework_scope_permissions_and_feature_gate(keen):
    from app.db.models import ControlItem, Framework, FrameworkClause

    admin = keen.client(keen.user(role="admin"))
    reader = keen.client(keen.user("isms.read"))
    denied = keen.client(keen.user())
    keen.db.add(Framework(slug="soa-test", name="SoA test"))
    keen.db.flush()
    control = ControlItem(
        framework_slug="soa-test", ref="C1", title="Control", type="annex_control"
    )
    clause = FrameworkClause(framework_slug="soa-test", ref="6.2", title="Planning")
    keen.db.add_all([control, clause])
    keen.db.commit()
    for field, target in (("controls", control), ("clauses", clause)):
        response = admin.post(
            "/v1/isms/swot?framework=soa-test",
            json={"title": field, field: [str(target.id)]},
            headers=unsafe(admin),
        )
        assert response.status_code == 200, response.text
    path = "/v1/statement-of-applicability?framework=soa-test"
    refused = keen.client().get(path)
    assert (refused.status_code, refused.json()) == (
        401,
        {"detail": "Not authenticated"},
    )
    from sqlalchemy import event

    statements: list[str] = []

    def record(conn, cursor, statement, *args):
        statements.append(statement)

    engine = keen.db.get_bind().engine
    event.listen(engine, "before_cursor_execute", record)
    try:
        assert len(reader.get(path).json()["swot_items"]) == 2
    finally:
        event.remove(engine, "before_cursor_execute", record)
    # Each item's links are looked up by its key: an uncorrelated IN under OR
    # would hash, or past its memory rescan, every link for each item.
    (chosen,) = [s for s in statements if "ORDER BY isms_swot.significance" in s]
    assert chosen.count("EXISTS") == 2
    assert "isms_swot.id IN" not in chosen
    assert (
        reader.get("/v1/statement-of-applicability?framework=other").json()[
            "swot_items"
        ]
        == []
    )
    assert denied.get(path).json()["swot_items"] == []
    response = admin.put(
        "/v1/admin/features",
        json={"version": 0, "changes": {"swot": False}},
        headers=unsafe(admin),
    )
    assert response.status_code == 200, response.text
    assert reader.get(path).json()["swot_items"] == []


def test_a_relationship_is_removed_only_at_the_current_version(keen):
    from app.db.models import IsmsObjective

    manager = keen.client(keen.user("isms.manage"))
    reader = keen.client(keen.user("isms.read"))
    objective = IsmsObjective(goal="Confidential objective goal")
    keen.db.add(objective)
    keen.db.commit()
    item = create(
        manager, links=[{"target_type": "objective", "target_id": str(objective.id)}]
    )
    path = f"/v1/isms/swot/{item['id']}/links/objective/{objective.id}"

    def remove(client, version=None, headers=None):
        params = {} if version is None else {"expected_version": version}
        return client.delete(
            path, params=params, headers=unsafe(client) if headers is None else headers
        )

    # Readers, requests without the token and stale or missing versions are
    # refused, and the relationship stays.
    refused = remove(reader, item["version"])
    assert (refused.status_code, refused.json()) == (
        403,
        {"detail": "isms.manage permission required"},
    )
    refused = remove(manager, item["version"], headers={})
    assert (refused.status_code, refused.json()) == (
        403,
        {"detail": "CSRF token missing or invalid"},
    )
    refused = remove(manager)
    assert (refused.status_code, refused.json()) == (
        422,
        {
            "detail": [
                {
                    "type": "missing",
                    "loc": ["query", "expected_version"],
                    "msg": "Field required",
                }
            ]
        },
    )
    stale = remove(manager, item["version"] + 1)
    assert (stale.status_code, stale.json()) == (
        409,
        {"detail": "This SWOT item changed. Reload before saving."},
    )
    assert keen.db.query(IsmsSwotLink).count() == 1
    unknown = manager.delete(
        f"/v1/isms/swot/{item['id']}/links/control/{objective.id}",
        params={"expected_version": item["version"]},
        headers=unsafe(manager),
    )
    assert (unknown.status_code, unknown.json()) == (
        422,
        {
            "detail": [
                {
                    "type": "literal_error",
                    "loc": ["path", "target_type"],
                    "msg": "Input should be 'objective', 'document', 'asset', 'person', 'vendor', 'risk' or 'legal_item'",
                }
            ]
        },
    )

    removed = remove(manager, item["version"])

    assert removed.status_code == 200, removed.text
    assert removed.json() == {"ok": True, "version": item["version"] + 1}
    assert keen.db.query(IsmsSwotLink).count() == 0
    assert reader.get(f"/v1/isms/swot/{item['id']}").json()["links"] == []
    history = reader.get(f"/v1/isms/swot/{item['id']}/changelog").json()
    entry = next(e for e in history["items"] if e["action"] == "relationship_removed")
    assert {c["field"]: c["after"] for c in entry["changes"]} == {
        "relationship_type": "objective",
        "version": item["version"] + 1,
    }
    # The history names the kind of relationship, never the target.
    assert (entry["request_method"], entry["request_path"]) == (
        "DELETE",
        f"/v1/isms/swot/{item['id']}/links",
    )
    text = str(history)
    assert str(objective.id) not in text and objective.goal not in text


def test_list_filters_reject_unknown_values_and_narrow_results(keen):
    # Each list filter either narrows the result set or is refused with a clear
    # validation error; a relationship filter needs both halves.
    manager = keen.client(keen.user("isms.manage", "isms.read"))
    root = create(manager, title="Ageing firewall", description="Patch backlog")
    child = create(manager, title="Vendor exit", parent_id=root["id"], status="planned")
    refused = manager.get("/v1/isms/swot?kind=hazard")
    assert (refused.status_code, refused.json()) == (
        400,
        {"detail": "Unknown SWOT type"},
    )
    refused = manager.get("/v1/isms/swot?status=finished")
    assert (refused.status_code, refused.json()) == (400, {"detail": "Unknown status"})
    assert manager.get("/v1/isms/swot?status=planned").json()["total"] == 1
    assert [
        i["id"] for i in manager.get("/v1/isms/swot?status=planned").json()["items"]
    ] == [child["id"]]
    assert manager.get("/v1/isms/swot?q=backlog").json()["total"] == 1
    assert manager.get("/v1/isms/swot?q=BACKLOG").json()["items"][0]["id"] == root["id"]
    assert manager.get("/v1/isms/swot?q=nothing-matches").json()["total"] == 0
    listed = manager.get(f"/v1/isms/swot?parent_id={root['id']}").json()
    assert [i["id"] for i in listed["items"]] == [child["id"]]
    refused = manager.get("/v1/isms/swot?target_type=objective")
    assert (refused.status_code, refused.json()) == (
        400,
        {"detail": "Choose a relationship type and item"},
    )
    refused = manager.get(f"/v1/isms/swot?target_id={root['id']}")
    assert (refused.status_code, refused.json()) == (
        400,
        {"detail": "Choose a relationship type and item"},
    )


def test_control_filter_applies_without_a_clause_filter(keen):
    # A control filter on its own narrows the list; the clause filter stays off.
    from app.db.models import ControlItem, Framework

    client = keen.client(keen.user("isms.manage", "isms.read"))
    keen.db.add(Framework(slug="swot-only-control", name="Only control"))
    keen.db.flush()
    keen.db.add(
        ControlItem(
            framework_slug="swot-only-control",
            ref="A.9",
            title="Access",
            type="annex_control",
        )
    )
    keen.db.commit()
    create(client)
    mapped = client.post(
        "/v1/isms/swot?framework=swot-only-control",
        json={"title": "Mapped", "controls": ["A.9"]},
        headers=unsafe(client),
    )
    assert mapped.status_code == 200, mapped.text
    listed = client.get("/v1/isms/swot?framework=swot-only-control&control=A.9").json()
    assert [i["id"] for i in listed["items"]] == [mapped.json()["id"]]


def test_blank_title_unknown_owner_and_foreign_parent_are_refused(keen):
    # Whitespace titles, owners who are not active users and parents in another
    # quadrant are rejected before anything is written.
    from uuid import uuid4

    client = keen.client(keen.user("isms.manage"))
    inactive = keen.user()
    inactive.is_active = False
    keen.db.commit()
    strength = create(client, title="Strong team", kind="strength")
    for payload, detail in [
        ({"title": "   "}, "Title is required"),
        ({"title": "Owned", "owner_user_id": str(uuid4())}, "Unknown active owner"),
        ({"title": "Owned", "owner_user_id": str(inactive.id)}, "Unknown active owner"),
        (
            {"title": "Orphan", "parent_id": str(uuid4())},
            "Parent must be in the same SWOT quadrant",
        ),
        (
            {"title": "Wrong quadrant", "kind": "threat", "parent_id": strength["id"]},
            "Parent must be in the same SWOT quadrant",
        ),
    ]:
        response = client.post("/v1/isms/swot", json=payload, headers=unsafe(client))
        assert (response.status_code, response.json()) == (400, {"detail": detail})
    assert keen.db.query(IsmsSwot).count() == 1
    owner = keen.user()
    owned = create(client, title="Owned", owner_user_id=str(owner.id))
    assert owned["owner_user_id"] == str(owner.id)


def test_moving_a_subtree_respects_the_depth_limit(keen):
    # Re-parenting an item measures the height of its descendants: a chain that
    # fits on its own is refused once a new parent would push it past 12 levels.
    import uuid

    client = keen.client(keen.user("isms.manage"))
    chain = [create(client, title="Level 1")]
    for level in range(2, 13):
        chain.append(create(client, title=f"Level {level}", parent_id=chain[-1]["id"]))
    new_root = create(client, title="New root")
    path = "/v1/isms/swot/" + chain[0]["id"]
    refused = client.patch(
        path,
        json={"parent_id": new_root["id"], "expected_version": 1},
        headers=unsafe(client),
    )
    assert refused.status_code == 400
    assert "depth" in refused.json()["detail"]
    keen.db.expire_all()
    assert keen.db.get(IsmsSwot, uuid.UUID(chain[0]["id"])).parent_id is None
    # The last two levels can move under the new root because their height fits.
    moved = client.patch(
        "/v1/isms/swot/" + chain[10]["id"],
        json={"parent_id": new_root["id"], "expected_version": 1},
        headers=unsafe(client),
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["parent_id"] == new_root["id"]
    keen.db.expire_all()
    assert keen.db.get(IsmsSwot, uuid.UUID(chain[11]["id"])).parent_id == uuid.UUID(
        chain[10]["id"]
    )


def test_relationship_additions_are_idempotent_and_bounded(keen):
    # Adding an existing relationship again bumps the version without a second
    # row, and an item refuses its 201st relationship.
    import uuid
    from uuid import uuid4

    from app.db.models import IsmsObjective

    manager = keen.client(keen.user("isms.manage"))
    objective = IsmsObjective(goal="Repeatable goal")
    keen.db.add(objective)
    keen.db.commit()
    item = create(manager)
    path = f"/v1/isms/swot/{item['id']}/links"
    body = {"target_type": "objective", "target_id": str(objective.id)}
    first = manager.post(
        path, json={**body, "expected_version": 1}, headers=unsafe(manager)
    )
    assert first.status_code == 200, first.text
    second = manager.post(
        path, json={**body, "expected_version": 2}, headers=unsafe(manager)
    )
    assert second.status_code == 200, second.text
    assert second.json()["version"] == 3
    swot_id = uuid.UUID(item["id"])
    assert keen.db.query(IsmsSwotLink).filter_by(swot_id=swot_id).count() == 1
    for _ in range(199):
        keen.db.add(
            IsmsSwotLink(swot_id=swot_id, target_type="document", target_id=uuid4())
        )
    keen.db.commit()
    other = IsmsObjective(goal="One too many")
    keen.db.add(other)
    keen.db.commit()
    refused = manager.post(
        path,
        json={
            "target_type": "objective",
            "target_id": str(other.id),
            "expected_version": 3,
        },
        headers=unsafe(manager),
    )
    assert refused.status_code == 400
    assert "200" in refused.json()["detail"]
    assert keen.db.query(IsmsSwotLink).filter_by(swot_id=swot_id).count() == 200


def test_change_link_records_history_without_request_context(keen):
    # A relationship change made outside an HTTP request still records history.
    from app.db.models import IsmsObjective
    from app.services.isms import swot as service

    user = keen.user("isms.manage")
    objective = IsmsObjective(goal="Direct goal")
    keen.db.add(objective)
    keen.db.commit()
    item = create(keen.client(user))
    result = service.change_link(
        item_id=item["id"],
        payload=service.LinkPayload(
            target_type="objective", target_id=objective.id, expected_version=1
        ),
        remove=False,
        user=user,
        db=keen.db,
        context=None,
    )
    assert result == {"ok": True, "version": 2}
    entry = (
        keen.db.query(EntityChangelog)
        .filter_by(entity_type="isms_swot", action="relationship_added")
        .one()
    )
    assert entry.request_path is None


def test_a_save_that_names_relationships_replaces_those_its_author_can_read(
    keen, monkeypatch
):
    from app.db.models import IsmsDocument, IsmsObjective
    from app.services.isms import swot as service

    admin = keen.client(keen.user(role="admin"))
    manager = keen.client(keen.user("isms.manage"))
    category = RiskCategory(name="Category")
    keen.db.add(category)
    keen.db.flush()
    sub = RiskAssetSubcategory(name="Sub", category_id=category.id)
    keen.db.add(sub)
    keen.db.flush()
    asset = RiskAsset(name="Asset", category_id=category.id, subcategory_id=sub.id)
    document = IsmsDocument(title="Continuity plan", document_type="policy")
    objective = IsmsObjective(requirement="Recover", goal="Recover in a day")
    keen.db.add_all([asset, document, objective])
    keen.db.flush()
    risk = Risk(asset_id=asset.id, threat_summary="Restricted risk title")
    keen.db.add(risk)
    keen.db.commit()

    def pair(kind, row):
        return {"target_type": kind, "target_id": str(row.id)}

    def stored():
        keen.db.expire_all()
        return sorted(link.target_type for link in keen.db.query(IsmsSwotLink))

    def save(client, version, links, expect=200):
        response = client.patch(
            f"/v1/isms/swot/{item['id']}",
            json={"expected_version": version, "links": links},
            headers=unsafe(client),
        )
        assert response.status_code == expect, response.text
        return response.json()

    item = create(admin, links=[pair("document", document), pair("risk", risk)])
    assert stored() == ["document", "risk"]
    # The manager cannot read the risk: the document goes, the objective
    # arrives, and the risk stays related.
    saved = save(manager, 1, [pair("objective", objective)])
    assert stored() == ["objective", "risk"]
    assert [link["target_type"] for link in saved["links"]] == ["objective"]
    history = manager.get(f"/v1/isms/swot/{item['id']}/changelog").text
    # The history names the kinds of record that changed, never the records.
    assert "relationship_types" in history
    assert "Continuity plan" not in history and "Restricted risk title" not in history
    # A record the author cannot read is refused, and nothing changes.
    refused = save(manager, 2, [pair("risk", risk)], expect=404)
    assert refused == {"detail": "Related item not available"}
    assert stored() == ["objective", "risk"]
    # The limit counts the relationships that stay.
    monkeypatch.setattr(service, "MAX_LINKS", 1)
    refused = save(manager, 2, [pair("objective", objective)], expect=400)
    assert refused == {"detail": "A SWOT item supports up to 1 relationships"}
    monkeypatch.setattr(service, "MAX_LINKS", 200)
    assert stored() == ["objective", "risk"]
    # An author who reads every record replaces them all.
    save(admin, 2, [])
    assert stored() == []


def test_a_legal_register_item_is_related_from_either_end(keen, monkeypatch):
    # One relationship joins a SWOT item and a legal register item. It is made,
    # read, filtered on and removed from the SWOT item as it is from the
    # register item, and is kept once.
    import uuid

    from app.db.models import IsmsLegalItem, IsmsLegalItemLink
    from app.services.isms import related_records

    manager = keen.client(keen.user("isms.manage"))
    law = IsmsLegalItem(title="Privacy Act")
    other = IsmsLegalItem(title="Spam Act")
    keen.db.add_all([law, other])
    keen.db.commit()

    def pair(row):
        return {"target_type": "legal_item", "target_id": str(row.id)}

    def kept():
        keen.db.expire_all()
        return sorted(str(link.item_id) for link in keen.db.query(IsmsLegalItemLink))

    def titles(row):
        return sorted(link["title"] for link in row["links"])

    def register_side(row):
        answer = manager.get(f"/v1/isms/legal-register/{row.id}")
        assert answer.status_code == 200, answer.text
        return [(link["target_type"], link["title"]) for link in answer.json()["links"]]

    # A new item takes the relationship; it is the register item's row.
    item = create(manager, title="Regulatory change", links=[pair(law)])
    path = f"/v1/isms/swot/{item['id']}"
    assert titles(item) == ["Privacy Act"]
    assert item["links"][0]["url"] == f"/legal-register.html?id={law.id}"
    assert keen.db.query(IsmsSwotLink).count() == 0
    assert kept() == [str(law.id)]
    assert register_side(law) == [("swot", "Regulatory change")]

    # One made on the register item shows on the SWOT item too.
    patched = manager.patch(
        f"/v1/isms/legal-register/{other.id}",
        json={
            "expected_version": 1,
            "links": [{"target_type": "swot", "target_id": item["id"]}],
        },
        headers=unsafe(manager),
    )
    assert patched.status_code == 200, patched.text
    assert titles(manager.get(path).json()) == ["Privacy Act", "Spam Act"]

    # The register is filtered by the related item from the SWOT side.
    listed = manager.get(
        "/v1/isms/swot", params={"target_type": "legal_item", "target_id": str(law.id)}
    )
    assert [row["id"] for row in listed.json()["items"]] == [item["id"]]
    unrelated = create(manager, title="Unrelated")
    assert unrelated["links"] == []

    # Adding one that is already there keeps one row; removing it removes it
    # for both ends.
    link_path = path + "/links"
    again = manager.post(
        link_path, json={**pair(law), "expected_version": 1}, headers=unsafe(manager)
    )
    assert (again.status_code, again.json()) == (200, {"ok": True, "version": 2})
    assert kept() == sorted([str(law.id), str(other.id)])
    removed = manager.delete(
        f"{link_path}/legal_item/{law.id}",
        params={"expected_version": 2},
        headers=unsafe(manager),
    )
    assert (removed.status_code, removed.json()) == (200, {"ok": True, "version": 3})
    assert kept() == [str(other.id)]
    assert register_side(law) == []

    # A register item's own limit holds from the SWOT side.
    from dataclasses import replace

    mirror = related_records.MIRRORS["swot"]["legal_item"]
    monkeypatch.setitem(
        related_records.MIRRORS["swot"],
        "legal_item",
        replace(mirror, limit=0),
    )
    refused = manager.post(
        link_path, json={**pair(law), "expected_version": 3}, headers=unsafe(manager)
    )
    assert (refused.status_code, refused.json()) == (
        400,
        {"detail": "A legal register item supports up to 0 relationships"},
    )
    monkeypatch.setitem(related_records.MIRRORS["swot"], "legal_item", mirror)

    # A save that names relationships replaces the register's too, and the
    # choices list the register's items.
    saved = manager.patch(
        path,
        json={"expected_version": 3, "links": [pair(law)]},
        headers=unsafe(manager),
    )
    assert saved.status_code == 200, saved.text
    assert titles(saved.json()) == ["Privacy Act"]
    assert kept() == [str(law.id)]
    choices = manager.get("/v1/isms/swot-choices/legal_item", params={"q": "spam"})
    assert [row["title"] for row in choices.json()["items"]] == ["Spam Act"]

    # Deleting the SWOT item removes the relationships kept for it.
    gone = manager.delete(path, params={"expected_version": 4}, headers=unsafe(manager))
    assert gone.status_code == 200, gone.text
    assert kept() == []
    assert keen.db.get(IsmsSwot, uuid.UUID(item["id"])) is None


def test_a_swot_items_limit_holds_for_relationships_made_from_the_register(
    keen, monkeypatch
):
    # A relationship between a SWOT item and a legal register item is the
    # register item's row, and the SWOT item reads it as its own. So the SWOT
    # item's limit is held when the register makes the relationship too, and
    # an item never resolves more than it supports, whatever is stored.
    from dataclasses import replace

    from app.db.models import IsmsLegalItem, IsmsLegalItemLink, IsmsObjective
    from app.services.isms import related_records
    from app.services.isms import swot as service

    manager = keen.client(keen.user("isms.manage"))
    laws = [IsmsLegalItem(title=f"Act {n}") for n in range(4)]
    objective = IsmsObjective(goal="Own relationship")
    keen.db.add_all([*laws, objective])
    keen.db.commit()
    item = create(
        manager,
        title="Regulatory change",
        links=[{"target_type": "objective", "target_id": str(objective.id)}],
    )
    monkeypatch.setitem(
        related_records.READERS,
        "swot",
        replace(related_records.READERS["swot"], limit=2),
    )
    swot_link = {"target_type": "swot", "target_id": item["id"]}
    full = {"detail": "A SWOT item supports up to 2 relationships"}

    def kept():
        keen.db.expire_all()
        return keen.db.query(IsmsLegalItemLink).count()

    # One more fits beside the item's own relationship.
    added = manager.post(
        f"/v1/isms/legal-register/{laws[0].id}/links",
        json={**swot_link, "expected_version": 1},
        headers=unsafe(manager),
    )
    assert added.status_code == 200, added.text
    # The third is refused however the register makes it: one at a time,
    # in a save that names its relationships, and on a new register item.
    refused = manager.post(
        f"/v1/isms/legal-register/{laws[1].id}/links",
        json={**swot_link, "expected_version": 1},
        headers=unsafe(manager),
    )
    assert (refused.status_code, refused.json()) == (400, full)
    refused = manager.patch(
        f"/v1/isms/legal-register/{laws[2].id}",
        json={"expected_version": 1, "links": [swot_link]},
        headers=unsafe(manager),
    )
    assert (refused.status_code, refused.json()) == (400, full)
    refused = manager.post(
        "/v1/isms/legal-register",
        json={"title": "New act", "links": [swot_link]},
        headers=unsafe(manager),
    )
    assert (refused.status_code, refused.json()) == (400, full)
    assert kept() == 1
    assert keen.db.query(IsmsLegalItem).filter_by(title="New act").count() == 0
    # Adding the one already there again changes nothing and is not refused.
    again = manager.post(
        f"/v1/isms/legal-register/{laws[0].id}/links",
        json={**swot_link, "expected_version": 2},
        headers=unsafe(manager),
    )
    assert again.status_code == 200, again.text
    # A relationship to another kind of record is not the SWOT item's concern.
    other = manager.patch(
        f"/v1/isms/legal-register/{laws[3].id}",
        json={"expected_version": 1, "links": []},
        headers=unsafe(manager),
    )
    assert other.status_code == 200, other.text

    # Rows stored past the limit by other means are not all resolved.
    for law in laws[1:]:
        keen.db.add(
            IsmsLegalItemLink(
                item_id=law.id, target_type="swot", target_id=uuid_of(item)
            )
        )
    keen.db.commit()
    monkeypatch.setattr(service, "MAX_LINKS", 3)
    shown = manager.get(f"/v1/isms/swot/{item['id']}").json()["links"]
    assert len(shown) == 3


def uuid_of(item):
    import uuid

    return uuid.UUID(item["id"])


def test_a_register_items_limit_holds_while_the_item_is_being_saved(
    postgres_engine, monkeypatch
):
    # A relationship made from a SWOT item is the register item's row. A save
    # of the register item, on another connection, may be adding its last
    # relationship at that moment: the SWOT side waits for it, then counts.
    import time
    import uuid
    from concurrent.futures import ThreadPoolExecutor
    from dataclasses import replace

    import pytest
    from app.db.models import IsmsLegalItem, IsmsLegalItemLink, IsmsSwotLink
    from app.services.isms import related_records
    from mosp.services.errors import DomainError
    from sqlalchemy import text
    from sqlalchemy.orm import Session

    from tests.db_helpers import schema_engine

    with postgres_engine.connect() as connection:
        schema = connection.exec_driver_sql("SELECT current_schema()").scalar()
    workers = schema_engine(
        postgres_engine.url.render_as_string(hide_password=False), schema, pool_size=4
    )
    mirror = related_records.MIRRORS["swot"]["legal_item"]
    monkeypatch.setitem(
        related_records.MIRRORS["swot"], "legal_item", replace(mirror, limit=1)
    )
    swot_id, other_id = uuid.uuid4(), uuid.uuid4()
    try:
        with Session(workers) as db:
            law = IsmsLegalItem(title="Act " + uuid.uuid4().hex[:8])
            db.add(law)
            db.commit()
            law_id = law.id

        def relate():
            with Session(workers, autoflush=False) as db:
                try:
                    related_records.add_link(
                        db, IsmsSwotLink, {"swot_id": swot_id}, "legal_item", law_id
                    )
                    db.commit()
                    return "kept"
                except DomainError as error:
                    return error.detail

        with Session(workers) as saving, ThreadPoolExecutor(max_workers=1) as pool:
            # The register's own save: its row locked, its last relationship
            # added and not yet kept.
            saving.query(IsmsLegalItem).filter_by(id=law_id).with_for_update().one()
            saving.add(
                IsmsLegalItemLink(
                    item_id=law_id, target_type="asset", target_id=other_id
                )
            )
            saving.flush()
            waiting = pool.submit(relate)
            try:
                # Wait until the other connection is seen waiting for the row, so
                # the test cannot pass because it merely started late.
                with Session(workers) as watching:
                    blocked = text(
                        "SELECT query FROM pg_stat_activity "
                        "WHERE wait_event_type = 'Lock' "
                        "AND datname = current_database() "
                        "AND query LIKE '%isms_legal_item%' "
                        "AND pid <> pg_backend_pid()"
                    )
                    deadline = time.monotonic() + 10
                    queries: list[str] = []
                    while not queries and time.monotonic() < deadline:
                        queries = list(watching.execute(blocked).scalars())
                        watching.rollback()
                        time.sleep(0.02)
                # What it waits on is the register item's own row, before counting.
                assert len(queries) == 1 and "FROM isms_legal_items" in queries[0]
                assert "FOR UPDATE" in queries[0]
                assert not waiting.done()
                saving.commit()
            finally:
                # Whatever was found, let the other connection go.
                saving.rollback()
            assert waiting.result(timeout=10) == (
                "A legal register item supports up to 1 relationships"
            )
        with Session(workers) as db:
            assert db.query(IsmsLegalItemLink).filter_by(item_id=law_id).count() == 1

        # A register item removed since it was chosen is said to be gone.
        with Session(workers, autoflush=False) as db:
            with pytest.raises(DomainError) as gone:
                related_records.add_link(
                    db, IsmsSwotLink, {"swot_id": swot_id}, "legal_item", uuid.uuid4()
                )
            assert (gone.value.status_code, gone.value.detail) == (
                404,
                "Legal register item not found",
            )
    finally:
        with Session(workers) as db:
            db.query(IsmsLegalItemLink).filter_by(item_id=law_id).delete()
            db.query(IsmsLegalItem).filter_by(id=law_id).delete()
            db.commit()
        workers.dispose()
