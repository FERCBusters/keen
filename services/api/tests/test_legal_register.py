"""The legal register through sign-in, middleware and its domain operations:
items and their categories, framework links, related records, assessments,
the export, audit sampling, comments and notifications of assessments due."""

import csv
import io
import uuid
from datetime import datetime, timedelta

import pytest
from app.db.models import (
    AuditEvidence,
    ControlItem,
    EntityChangelog,
    Event,
    Framework,
    FrameworkClause,
    InboxItem,
    IsmsDocument,
    IsmsLegalAssessment,
    IsmsLegalCategory,
    IsmsLegalItem,
    IsmsLegalItemLink,
    Risk,
    RiskAsset,
    RiskAssetSubcategory,
    RiskCategory,
)
from app.services import review_dates
from app.services.isms import legal_register as service
from app.services.schedules import today_for_schedule

from tests.test_assembled_authority_regressions import keen as keen  # noqa: F401
from tests.test_assembled_authority_regressions import unsafe

# Imported fixture: SMTP classes replaced by a recorder, with mail configured.
from tests.test_mailer import smtp  # noqa: F401

BASE = "/v1/isms/legal-register"
HOSTILE = "<img src=x onerror=alert(1)>"
ISO = "iso_27001_2022"


def create(client, expect=200, framework=None, **values):
    response = client.post(
        BASE + (f"?framework={framework}" if framework else ""),
        json={"title": "Data Protection Act 2018", **values},
        headers=unsafe(client),
    )
    assert response.status_code == expect, response.text
    return response.json()


def patch(client, item, expect=200, framework=None, **values):
    response = client.patch(
        f"{BASE}/{item['id']}" + (f"?framework={framework}" if framework else ""),
        json={"expected_version": item["version"], **values},
        headers=unsafe(client),
    )
    assert response.status_code == expect, response.text
    return response.json()


def assess(client, item, expect=200, **values):
    response = client.post(
        f"{BASE}/{item['id']}/assessments",
        json={
            "assessed_on": "2026-06-01",
            "outcome": "compliant",
            "expected_version": item["version"],
            **values,
        },
        headers=unsafe(client),
    )
    assert response.status_code == expect, response.text
    return response.json()


def framework(db, slug, control="A.5.31", clause="4.2"):
    db.add(Framework(slug=slug, name=slug))
    db.flush()
    control_row = ControlItem(
        framework_slug=slug, ref=control, title="Legal requirements", type="annex"
    )
    clause_row = FrameworkClause(framework_slug=slug, ref=clause, title="Parties")
    db.add_all([control_row, clause_row])
    db.commit()
    return control_row, clause_row


def related(db):
    """A document, an asset and a risk an item can relate to."""
    category = RiskCategory(name="Category " + uuid.uuid4().hex[:6])
    db.add(category)
    db.flush()
    sub = RiskAssetSubcategory(name="Sub", category_id=category.id)
    db.add(sub)
    db.flush()
    asset = RiskAsset(name="Payroll", category_id=category.id, subcategory_id=sub.id)
    document = IsmsDocument(title="Privacy policy", document_type="policy")
    db.add_all([asset, document])
    db.flush()
    risk = Risk(asset_id=asset.id, threat_summary="Regulator fine")
    db.add(risk)
    db.commit()
    return document, asset, risk


# --- Access -------------------------------------------------------------------------


def test_reading_and_changing_need_isms_permissions_and_csrf(keen):  # noqa: F811
    manager = keen.client(keen.user("isms.manage"))
    reader = keen.client(keen.user("isms.read"))
    item = create(manager)
    paths = [
        BASE,
        BASE + "/meta",
        BASE + "/export.csv",
        BASE + "/choices/document",
        f"{BASE}/{item['id']}",
    ]
    for path in paths:
        refused = keen.client().get(path)
        assert (refused.status_code, refused.json()) == (
            401,
            {"detail": "Not authenticated"},
        ), path
        refused = keen.client(keen.user()).get(path)
        assert (refused.status_code, refused.json()) == (
            403,
            {"detail": "isms.read permission required"},
        ), path
        assert reader.get(path).status_code == 200, path
    category = keen.db.query(IsmsLegalCategory).first()
    target = uuid.uuid4()
    writes = [
        ("post", BASE, {"title": "blocked"}),
        ("patch", f"{BASE}/{item['id']}", {"title": "blocked", "expected_version": 1}),
        ("delete", f"{BASE}/{item['id']}?expected_version=1", None),
        ("post", BASE + "/categories", {"name": "blocked"}),
        ("patch", f"{BASE}/categories/{category.id}", {"name": "blocked"}),
        ("delete", f"{BASE}/categories/{category.id}", None),
        (
            "post",
            f"{BASE}/{item['id']}/links",
            {"target_type": "asset", "target_id": str(target), "expected_version": 1},
        ),
        (
            "delete",
            f"{BASE}/{item['id']}/links/asset/{target}?expected_version=1",
            None,
        ),
        (
            "post",
            f"{BASE}/{item['id']}/assessments",
            {
                "assessed_on": "2026-01-01",
                "outcome": "compliant",
                "expected_version": 1,
            },
        ),
        (
            "delete",
            f"{BASE}/{item['id']}/assessments/{target}?expected_version=1",
            None,
        ),
    ]
    for method, path, body in writes:
        kwargs = {"json": body} if body is not None else {}
        refused = getattr(reader, method)(path, headers=unsafe(reader), **kwargs)
        assert (refused.status_code, refused.json()) == (
            403,
            {"detail": "isms.manage permission required"},
        ), (method, path)
        refused = getattr(manager, method)(path, **kwargs)
        assert (refused.status_code, refused.json()) == (
            403,
            {"detail": "CSRF token missing or invalid"},
        ), (method, path)
    # Nothing a refused request named was stored or removed.
    assert [row.title for row in keen.db.query(IsmsLegalItem)] == [item["title"]]
    assert keen.db.query(IsmsLegalCategory).filter_by(name="blocked").count() == 0
    assert keen.db.get(IsmsLegalCategory, category.id) is not None


def test_the_domain_operations_check_access_themselves(keen):  # noqa: F811
    # The operations are also called by other features, so each refuses a
    # caller without ISMS access whatever route it arrived by.
    outsider = keen.user("events.read")
    with pytest.raises(service.DomainError) as refused:
        service.list_items(user=outsider, db=keen.db)
    assert (refused.value.status_code, refused.value.detail) == (
        403,
        "isms.read permission required",
    )
    reader = keen.user("isms.read")
    with pytest.raises(service.DomainError) as refused:
        service.save_category(
            payload=service.CategoryPayload(name="x"), user=reader, db=keen.db
        )
    assert (refused.value.status_code, refused.value.detail) == (
        403,
        "isms.manage permission required",
    )
    assert service.list_items(user=reader, db=keen.db)["total"] == 0


def test_a_risk_manager_manages_the_register_as_other_isms_registers(keen):  # noqa: F811
    client = keen.client(keen.user("risk.manage"))
    item = create(client, title="Bribery Act 2010")
    assert client.get(f"{BASE}/{item['id']}").json()["title"] == "Bribery Act 2010"


# --- Items --------------------------------------------------------------------------


def test_an_item_keeps_its_fields_link_scope_and_category(keen):  # noqa: F811
    owner = keen.user()
    manager = keen.client(keen.user("isms.manage"))
    reader = keen.client(keen.user("isms.read"))
    seeded = keen.db.query(IsmsLegalCategory).count()
    item = create(
        manager,
        title="  Data   Protection\nAct 2018 ",
        url="https://www.legislation.gov.uk/ukpga/2018/12/contents",
        category_name="data protection AND privacy",
        jurisdiction="United Kingdom",
        authority="Information Commissioner's Office",
        requirement=HOSTILE,
        applicability="We process customer personal data.",
        in_scope=False,
        owner_user_id=str(owner.id),
        next_assessment_date="2027-01-31",
    )
    # A category is matched whatever its case; no second one is added.
    assert keen.db.query(IsmsLegalCategory).count() == seeded
    assert item["category"]["name"] == "Data protection and privacy"
    assert item["category_id"] == item["category"]["id"]
    # A title is one line, since it reaches email subjects and calendars.
    assert item["title"] == "Data Protection Act 2018"
    assert item["display"] == item["title"]
    assert item["url"] == "https://www.legislation.gov.uk/ukpga/2018/12/contents"
    assert item["requirement"] == HOSTILE
    assert (item["in_scope"], item["compliance_status"]) == (False, "not_assessed")
    assert item["owner"]["username"] == owner.username
    assert item["owner_user_id"] == str(owner.id)
    assert (item["last_assessed_date"], item["next_assessment_date"]) == (
        None,
        "2027-01-31",
    )
    assert (item["version"], item["links"], item["assessments"]) == (1, [], [])
    assert reader.get(f"{BASE}/{item['id']}").json() == item

    changed = patch(
        manager,
        item,
        url=None,
        in_scope=True,
        category_name="Trade sanctions",
        owner_user_id=None,
        next_assessment_date=None,
        applicability="",
    )
    assert (changed["url"], changed["in_scope"], changed["version"]) == (None, True, 2)
    assert changed["category"]["name"] == "Trade sanctions"
    assert keen.db.query(IsmsLegalCategory).count() == seeded + 1
    assert (changed["owner"], changed["owner_user_id"]) == (None, None)
    assert changed["next_assessment_date"] is None
    # Fields a save does not name stay as they were.
    assert changed["requirement"] == HOSTILE
    assert changed["jurisdiction"] == "United Kingdom"
    # Naming neither an id nor a name leaves the item without a category.
    cleared = patch(manager, changed, category_name="  ")
    assert (cleared["category"], cleared["category_id"]) == (None, None)
    by_id = patch(manager, cleared, category_id=item["category_id"])
    assert by_id["category"]["name"] == "Data protection and privacy"
    actions = [
        row.action
        for row in keen.db.query(EntityChangelog)
        .filter_by(entity_type="isms_legal_item")
        .order_by(EntityChangelog.changed_at, EntityChangelog.id)
    ]
    assert sorted(actions) == ["created", "updated", "updated", "updated"]
    history = reader.get(f"/v1/isms/legal-item/{item['id']}/changelog").json()
    assert history["total"] == 4
    first = history["items"][-1]
    assert first["entity_title"] == "Data Protection Act 2018"


def test_an_item_refuses_values_it_cannot_keep(keen):  # noqa: F811
    manager = keen.client(keen.user("isms.manage"))
    inactive = keen.user()
    inactive.is_active = False
    keen.db.commit()
    for values, status, detail in [
        ({"title": "   "}, 400, "title is required"),
        ({"category_id": str(uuid.uuid4())}, 400, "Unknown legal register category"),
        ({"owner_user_id": str(uuid.uuid4())}, 400, "Unknown active owner"),
        ({"owner_user_id": str(inactive.id)}, 400, "Unknown active owner"),
        ({"in_scope": None}, 400, "in_scope cannot be empty"),
        ({"controls": ["missing"]}, 400, "Unknown control: missing"),
        ({"clauses": ["missing"]}, 400, "Unknown clause: missing"),
    ]:
        refused = create(manager, expect=status, **values)
        assert refused == {"detail": detail}, values
    for values, kind in [
        ({"url": "javascript:alert(1)"}, "value_error"),
        ({"url": "https://user:secret@example.test/"}, "value_error"),
        ({"in_scope": "yes"}, "bool_type"),
        ({"title": ""}, "string_too_short"),
        ({"title": "x" * 257}, "string_too_long"),
        ({"surprise": 1}, "extra_forbidden"),
        ({"next_assessment_date": "soon"}, "date_from_datetime_parsing"),
    ]:
        refused = create(manager, expect=422, **values)
        assert refused["detail"][0]["type"] == kind, values
    refused = manager.post(BASE, json={"requirement": "x"}, headers=unsafe(manager))
    assert (refused.status_code, refused.json()) == (
        400,
        {"detail": "title is required"},
    )
    assert keen.db.query(IsmsLegalItem).count() == 0
    refused = manager.get(BASE + "/not-a-uuid")
    assert refused.status_code == 422
    refused = manager.get(f"{BASE}/{uuid.uuid4()}")
    assert (refused.status_code, refused.json()) == (
        404,
        {"detail": "Legal register item not found"},
    )


def test_a_change_needs_the_version_it_was_read_at(keen):  # noqa: F811
    manager = keen.client(keen.user("isms.manage"))
    item = create(manager)
    newer = patch(manager, item, authority="ICO")
    stale = {"detail": "This legal register item changed. Reload before saving."}
    assert patch(manager, item, expect=409, authority="Other") == stale
    refused = manager.patch(
        f"{BASE}/{item['id']}", json={"authority": "x"}, headers=unsafe(manager)
    )
    assert (refused.status_code, refused.json()) == (409, stale)
    assert assess(manager, item, expect=409) == stale
    refused = manager.delete(
        f"{BASE}/{item['id']}?expected_version=1", headers=unsafe(manager)
    )
    assert (refused.status_code, refused.json()) == (409, stale)
    assert manager.get(f"{BASE}/{item['id']}").json()["authority"] == "ICO"
    deleted = manager.delete(
        f"{BASE}/{item['id']}?expected_version={newer['version']}",
        headers=unsafe(manager),
    )
    assert (deleted.status_code, deleted.json()) == (200, {"ok": True})
    assert keen.db.query(IsmsLegalItem).count() == 0
    last = (
        keen.db.query(EntityChangelog)
        .filter_by(entity_type="isms_legal_item", action="deleted")
        .one()
    )
    assert last.entity_id == uuid.UUID(item["id"])


# --- Controls and clauses -------------------------------------------------------------


def test_a_new_item_starts_with_the_control_for_legal_requirements(keen):  # noqa: F811
    manager = keen.client(keen.user("isms.manage"))
    control, clause = framework(keen.db, ISO)
    other = ControlItem(framework_slug=ISO, ref="A.5.1", title="Policies", type="annex")
    keen.db.add(other)
    framework(keen.db, "legal-plain", control="L.1", clause="1.1")
    keen.db.commit()
    meta = manager.get(f"{BASE}/meta?framework={ISO}").json()
    assert [c["ref"] for c in meta["default_controls"]] == ["A.5.31"]
    assert (meta["framework"], meta["can_manage"]) == (ISO, True)
    assert meta["link_types"] == ["document", "asset", "risk", "swot"]
    assert [s["code"] for s in meta["statuses"]] == [
        "not_assessed",
        "compliant",
        "partially_compliant",
        "non_compliant",
    ]
    assert [s["label"] for s in meta["outcomes"]] == [
        "Compliant",
        "Partially compliant",
        "Non-compliant",
    ]
    # A framework without such a control starts an item with none.
    plain = manager.get(f"{BASE}/meta?framework=legal-plain").json()
    assert plain["default_controls"] == []
    assert (
        keen.client(keen.user("isms.read")).get(BASE + "/meta").json()["can_manage"]
        is False
    )

    started = create(manager, framework=ISO)
    assert [c["ref"] for c in started["controls"]] == ["A.5.31"]
    assert (started["control_count"], started["clause_count"]) == (1, 0)
    # A save that names its controls, even none, is taken at its word.
    assert create(manager, framework=ISO, controls=[])["controls"] == []
    chosen = create(manager, framework=ISO, controls=["A.5.1"], clauses=["4.2"])
    assert [c["ref"] for c in chosen["controls"]] == ["A.5.1"]
    assert [c["ref"] for c in chosen["clauses"]] == ["4.2"]
    assert create(manager, framework="legal-plain")["controls"] == []
    # An update that names no controls leaves them; one that does replaces them.
    kept = patch(manager, started, framework=ISO, authority="ICO")
    assert [c["ref"] for c in kept["controls"]] == ["A.5.31"]
    emptied = patch(manager, kept, framework=ISO, controls=[])
    assert emptied["controls"] == []

    listed = manager.get(f"{BASE}?framework={ISO}&control=A.5.1&clause=4.2").json()
    assert [row["id"] for row in listed["items"]] == [chosen["id"]]
    assert manager.get(f"{BASE}?framework={ISO}&control=A.5.31").json()["total"] == 0
    refused = manager.get(f"{BASE}?framework={ISO}&control=nope")
    assert (refused.status_code, refused.json()) == (
        400,
        {"detail": "Unknown control: nope"},
    )
    refused = manager.get(f"{BASE}?framework={ISO}&clause=nope")
    assert (refused.status_code, refused.json()) == (
        400,
        {"detail": "Unknown clause: nope"},
    )
    # The control and the clause list the item from their own side.
    seen = manager.get(f"/v1/controls/{other.id}/isms?framework={ISO}").json()
    assert [row["id"] for row in seen["legal_items"]] == [chosen["id"]]
    assert seen["legal_items"][0]["title"] == chosen["title"]
    assert "controls" not in seen["legal_items"][0]
    seen = manager.get(f"/v1/clauses/{clause.id}/isms?framework={ISO}").json()
    assert [row["id"] for row in seen["legal_items"]] == [chosen["id"]]
    assert seen["total"] == 1


# --- Related documents, assets and risks ----------------------------------------------


def test_related_records_show_from_both_sides_with_the_readers_access(keen):  # noqa: F811
    document, asset, risk = related(keen.db)
    both = keen.client(keen.user("isms.manage", "risk.read"))
    isms_only = keen.client(keen.user("isms.manage"))
    links = [
        {"target_type": "document", "target_id": str(document.id)},
        {"target_type": "asset", "target_id": str(asset.id)},
        {"target_type": "risk", "target_id": str(risk.id)},
    ]
    # A person who cannot read a record cannot relate an item to it.
    refused = create(isms_only, expect=404, links=links)
    assert refused == {"detail": "Related item not available"}
    assert keen.db.query(IsmsLegalItem).count() == 0

    item = create(both, links=[*links, links[0]])
    assert [(link["target_type"], link["title"]) for link in item["links"]] == [
        ("asset", "Payroll"),
        ("document", "Privacy policy"),
        ("risk", "Regulator fine"),
    ]
    assert item["links"][1]["url"] == f"/isms-document.html?id={document.id}"
    created = (
        keen.db.query(EntityChangelog)
        .filter_by(entity_type="isms_legal_item", action="created")
        .one()
    )
    # The history names the kinds of record, never a record's own title.
    assert "Regulator fine" not in str(created.changes)
    assert "Regulator fine" not in str(created.summary)
    # The risk is withheld from a reader who cannot open it.
    seen = isms_only.get(f"{BASE}/{item['id']}").json()
    assert [link["target_type"] for link in seen["links"]] == ["asset", "document"]

    for kind, row in (("document", document), ("asset", asset), ("risk", risk)):
        listed = both.get(f"{BASE}?target_type={kind}&target_id={row.id}").json()
        assert [found["id"] for found in listed["items"]] == [item["id"]], kind
    refused = isms_only.get(f"{BASE}?target_type=risk&target_id={risk.id}")
    assert (refused.status_code, refused.json()) == (
        404,
        {"detail": "Related item not available"},
    )
    for query in ("target_type=asset", f"target_id={asset.id}", "target_type=person"):
        suffix = f"&target_id={asset.id}" if query == "target_type=person" else ""
        refused = both.get(f"{BASE}?{query}{suffix}")
        assert (refused.status_code, refused.json()) == (
            400,
            {"detail": "Choose a relationship type and item"},
        ), query

    found = both.get(BASE + "/choices/document?q=privacy").json()["items"]
    assert [(c["target_id"], c["title"]) for c in found] == [
        (str(document.id), "Privacy policy")
    ]
    assert both.get(BASE + "/choices/document?q=zzz").json() == {"items": []}
    assert isms_only.get(BASE + "/choices/risk").json() == {"items": []}
    refused = both.get(BASE + "/choices/person")
    assert (refused.status_code, refused.json()) == (
        400,
        {"detail": "Unknown relationship type"},
    )


def test_an_item_relates_to_a_swot_item_while_swot_is_switched_on(keen):  # noqa: F811
    from app.db.models import IsmsSwot

    threat = IsmsSwot(title="New privacy regulation", kind="threat")
    other = IsmsSwot(title="Skilled team", kind="strength")
    keen.db.add_all([threat, other])
    keen.db.commit()
    admin = keen.client(keen.user(role="admin"))
    manager = keen.client(keen.user("isms.manage"))
    found = manager.get(BASE + "/choices/swot?q=PRIVACY").json()["items"]
    assert [(c["target_id"], c["title"]) for c in found] == [
        (str(threat.id), "New privacy regulation")
    ]
    item = create(manager, links=[{"target_type": "swot", "target_id": str(threat.id)}])
    assert item["links"] == [
        {
            "target_type": "swot",
            "target_id": str(threat.id),
            "title": "New privacy regulation",
            "url": f"/swot.html?id={threat.id}",
        }
    ]
    # The SWOT item's own page asks for the items related to it.
    listed = manager.get(f"{BASE}?target_type=swot&target_id={threat.id}").json()
    assert [row["id"] for row in listed["items"]] == [item["id"]]
    assert (
        manager.get(f"{BASE}?target_type=swot&target_id={other.id}").json()["items"]
        == []
    )
    # A relationship is added to and removed from a saved item as for the others.
    added = manager.post(
        f"{BASE}/{item['id']}/links",
        json={"target_type": "swot", "target_id": str(other.id), "expected_version": 1},
        headers=unsafe(manager),
    )
    assert (added.status_code, added.json()) == (200, {"ok": True, "version": 2})
    removed = manager.delete(
        f"{BASE}/{item['id']}/links/swot/{other.id}?expected_version=2",
        headers=unsafe(manager),
    )
    assert (removed.status_code, removed.json()) == (200, {"ok": True, "version": 3})
    assert [link.target_id for link in keen.db.query(IsmsLegalItemLink)] == [threat.id]

    # With SWOT switched off the relationship is kept, withheld and not offered.
    version = admin.get("/v1/admin/features").json()["version"]
    switched = admin.put(
        "/v1/admin/features",
        json={"version": version, "changes": {"swot": False}},
        headers=unsafe(admin),
    )
    assert switched.status_code == 200, switched.text
    assert manager.get(f"{BASE}/{item['id']}").json()["links"] == []
    refused = manager.post(
        f"{BASE}/{item['id']}/links",
        json={"target_type": "swot", "target_id": str(other.id), "expected_version": 3},
        headers=unsafe(manager),
    )
    assert (refused.status_code, refused.json()) == (
        404,
        {"detail": "Related feature is disabled"},
    )
    refused = manager.get(f"{BASE}?target_type=swot&target_id={threat.id}")
    assert (refused.status_code, refused.json()) == (
        404,
        {"detail": "Related feature is disabled"},
    )
    assert keen.db.query(IsmsLegalItemLink).count() == 1


def test_a_save_that_names_relationships_replaces_those_its_author_can_read(  # noqa: F811
    keen, monkeypatch
):
    document, asset, risk = related(keen.db)
    both = keen.client(keen.user("isms.manage", "risk.read"))
    isms_only = keen.client(keen.user("isms.manage"))

    def pair(kind, row):
        return {"target_type": kind, "target_id": str(row.id)}

    def stored():
        keen.db.expire_all()
        return sorted(link.target_type for link in keen.db.query(IsmsLegalItemLink))

    item = create(both, links=[pair("document", document), pair("risk", risk)])
    assert stored() == ["document", "risk"]
    # A save that names no relationships leaves them as they are.
    item = patch(both, item, title="Data Protection Act")
    assert stored() == ["document", "risk"]

    # Naming them replaces those the author can read: the document goes, the
    # asset arrives, and the risk this author cannot see stays related.
    item = patch(isms_only, item, links=[pair("asset", asset)])
    assert stored() == ["asset", "risk"]
    assert [link["target_type"] for link in item["links"]] == ["asset"]
    changed = (
        keen.db.query(EntityChangelog)
        .filter_by(entity_type="isms_legal_item", action="updated")
        .order_by(EntityChangelog.changed_at.desc())
        .first()
    )
    # The history names the kinds of record that changed, never the records.
    assert "relationship_types" in str(changed.changes)
    assert "'asset', 'document'" in str(changed.changes), changed.changes
    assert "Payroll" not in str(changed.changes)

    # A record the author cannot read is refused, and nothing changes.
    refused = patch(
        isms_only, item, expect=404, links=[pair("asset", asset), pair("risk", risk)]
    )
    assert refused == {"detail": "Related item not available"}
    assert stored() == ["asset", "risk"]
    # Naming the same relationships again changes none of them.
    item = patch(isms_only, item, links=[pair("asset", asset)])
    assert stored() == ["asset", "risk"]
    # The limit counts the relationships that stay.
    monkeypatch.setattr(service, "MAX_LINKS", 1)
    refused = patch(
        isms_only,
        item,
        expect=400,
        links=[pair("asset", asset), pair("document", document)],
    )
    assert refused == {"detail": "A legal register item supports up to 1 relationships"}
    monkeypatch.setattr(service, "MAX_LINKS", 200)
    assert stored() == ["asset", "risk"]
    # An empty list, or none, removes what the author can read.
    item = patch(both, item, links=[])
    assert stored() == []
    item = patch(both, item, links=[pair("risk", risk)])
    item = patch(both, item, links=None)
    assert stored() == []


def test_relationships_are_added_and_removed_one_at_a_time(keen):  # noqa: F811
    document, asset, risk = related(keen.db)
    manager = keen.client(keen.user("isms.manage"))
    item = create(manager)
    path = f"{BASE}/{item['id']}/links"

    def link(kind, row, version):
        return manager.post(
            path,
            json={
                "target_type": kind,
                "target_id": str(row.id),
                "expected_version": version,
            },
            headers=unsafe(manager),
        )

    added = link("document", document, 1)
    assert (added.status_code, added.json()) == (200, {"ok": True, "version": 2})
    # Linking the same record again keeps one relationship.
    again = link("document", document, 2)
    assert again.json() == {"ok": True, "version": 3}
    assert keen.db.query(IsmsLegalItemLink).count() == 1
    refused = link("asset", asset, 1)
    assert refused.status_code == 409
    refused = link("risk", risk, 3)
    assert (refused.status_code, refused.json()) == (
        404,
        {"detail": "Related item not available"},
    )
    refused = manager.post(
        path,
        json={
            "target_type": "person",
            "target_id": str(asset.id),
            "expected_version": 3,
        },
        headers=unsafe(manager),
    )
    assert refused.status_code == 422
    assert link("asset", asset, 3).json()["version"] == 4
    removed = manager.delete(
        f"{path}/document/{document.id}?expected_version=4", headers=unsafe(manager)
    )
    assert (removed.status_code, removed.json()) == (200, {"ok": True, "version": 5})
    refused = manager.delete(
        f"{path}/person/{document.id}?expected_version=5", headers=unsafe(manager)
    )
    assert refused.status_code == 422
    seen = manager.get(f"{BASE}/{item['id']}").json()
    assert [(row["target_type"], row["title"]) for row in seen["links"]] == [
        ("asset", "Payroll")
    ]
    entries = (
        keen.db.query(EntityChangelog)
        .filter(EntityChangelog.action.like("relationship_%"))
        .all()
    )
    assert sorted(entry.action for entry in entries) == [
        "relationship_added",
        "relationship_added",
        "relationship_added",
        "relationship_removed",
    ]
    # A removal's own path names its target; the history records the collection.
    assert {entry.request_path for entry in entries} == {path}
    # A record deleted elsewhere drops out of the item without an error.
    keen.db.query(Risk).delete()
    keen.db.query(RiskAsset).filter_by(id=asset.id).delete()
    keen.db.commit()
    assert manager.get(f"{BASE}/{item['id']}").json()["links"] == []


def test_an_item_holds_a_bounded_number_of_relationships(keen, monkeypatch):  # noqa: F811
    document, asset, _ = related(keen.db)
    manager = keen.client(keen.user("isms.manage"))
    item = create(manager, links=[{"target_type": "asset", "target_id": str(asset.id)}])
    monkeypatch.setattr(service, "MAX_LINKS", 1)
    refused = manager.post(
        f"{BASE}/{item['id']}/links",
        json={
            "target_type": "document",
            "target_id": str(document.id),
            "expected_version": 1,
        },
        headers=unsafe(manager),
    )
    assert (refused.status_code, refused.json()) == (
        400,
        {"detail": "A legal register item supports up to 1 relationships"},
    )
    assert keen.db.query(IsmsLegalItemLink).count() == 1


# --- Assessments ----------------------------------------------------------------------


def test_assessments_set_the_items_status_and_dates(keen):  # noqa: F811
    assessor = keen.user()
    account = keen.user("isms.manage")
    manager = keen.client(account)
    item = create(manager, next_assessment_date="2026-06-01")
    first = assess(
        manager,
        item,
        outcome="partially_compliant",
        notes="  Retention schedule missing.  ",
        next_assessment_date="2026-12-01",
    )
    assert (first["compliance_status"], first["last_assessed_date"]) == (
        "partially_compliant",
        "2026-06-01",
    )
    assert (first["next_assessment_date"], first["version"]) == ("2026-12-01", 2)
    (entry,) = first["assessments"]
    assert (entry["outcome"], entry["notes"]) == (
        "partially_compliant",
        "Retention schedule missing.",
    )
    # The person saving an assessment is its assessor unless another is named.
    assert entry["assessed_by"]["username"] == account.username

    # An assessment that names no next date leaves the one the item has, and an
    # earlier-dated one never replaces the newest as the item's status.
    earlier = assess(
        manager,
        first,
        assessed_on="2026-03-01",
        outcome="non_compliant",
        assessed_by_user_id=str(assessor.id),
    )
    assert (earlier["compliance_status"], earlier["last_assessed_date"]) == (
        "partially_compliant",
        "2026-06-01",
    )
    assert earlier["next_assessment_date"] == "2026-12-01"
    assert [a["assessed_on"] for a in earlier["assessments"]] == [
        "2026-06-01",
        "2026-03-01",
    ]
    assert earlier["assessments"][1]["assessed_by"]["username"] == assessor.username
    cleared = assess(
        manager,
        earlier,
        assessed_on="2026-07-01",
        outcome="compliant",
        next_assessment_date=None,
    )
    assert (cleared["compliance_status"], cleared["next_assessment_date"]) == (
        "compliant",
        None,
    )
    listed = manager.get(BASE + "?status=compliant").json()
    assert [row["id"] for row in listed["items"]] == [item["id"]]
    assert manager.get(BASE + "?status=non_compliant").json()["total"] == 0
    assessed = (
        keen.db.query(EntityChangelog)
        .filter_by(entity_type="isms_legal_item", action="assessed")
        .count()
    )
    assert assessed == 3

    # Removing an assessment recorded in error returns the item to the newest left.
    newest = cleared["assessments"][0]["id"]
    path = f"{BASE}/{item['id']}/assessments"
    refused = manager.delete(
        f"{path}/{newest}?expected_version=1", headers=unsafe(manager)
    )
    assert refused.status_code == 409
    refused = manager.delete(
        f"{path}/{uuid.uuid4()}?expected_version=4", headers=unsafe(manager)
    )
    assert (refused.status_code, refused.json()) == (
        404,
        {"detail": "Assessment not found"},
    )
    after = manager.delete(
        f"{path}/{newest}?expected_version=4", headers=unsafe(manager)
    ).json()
    assert (after["compliance_status"], after["last_assessed_date"]) == (
        "partially_compliant",
        "2026-06-01",
    )
    assert after["version"] == 5
    for assessment in after["assessments"]:
        after = manager.delete(
            f"{path}/{assessment['id']}?expected_version={after['version']}",
            headers=unsafe(manager),
        ).json()
    assert (after["compliance_status"], after["last_assessed_date"]) == (
        "not_assessed",
        None,
    )
    assert keen.db.query(IsmsLegalAssessment).count() == 0
    # Another item's assessment cannot be removed through this one.
    other = assess(manager, create(manager, title="Other"))
    refused = manager.delete(
        f"{path}/{other['assessments'][0]['id']}?expected_version={after['version']}",
        headers=unsafe(manager),
    )
    assert refused.status_code == 404
    assert keen.db.query(IsmsLegalAssessment).count() == 1


def test_an_assessment_refuses_what_it_cannot_record(keen, monkeypatch):  # noqa: F811
    manager = keen.client(keen.user("isms.manage"))
    item = create(manager)
    today = today_for_schedule()
    for values, status, detail in [
        (
            {"assessed_on": (today + timedelta(days=2)).isoformat()},
            400,
            "An assessment cannot be dated in the future",
        ),
        (
            {"next_assessment_date": "2026-05-31"},
            400,
            "The next assessment date must be on or after the assessment date",
        ),
        ({"assessed_by_user_id": str(uuid.uuid4())}, 400, "Unknown active assessor"),
    ]:
        assert assess(manager, item, expect=status, **values) == {"detail": detail}
    for values, kind in [
        ({"outcome": "not_assessed"}, "literal_error"),
        ({"outcome": None}, "literal_error"),
        ({"assessed_on": None}, "date_type"),
        ({"notes": "x" * 20001}, "string_too_long"),
    ]:
        refused = assess(manager, item, expect=422, **values)
        assert refused["detail"][0]["type"] == kind, values
    assert keen.db.query(IsmsLegalAssessment).count() == 0
    # Tomorrow is accepted: the assessor's date may be ahead of the server's.
    ahead = assess(manager, item, assessed_on=(today + timedelta(days=1)).isoformat())
    monkeypatch.setattr(service, "MAX_ASSESSMENTS", 1)
    refused = assess(manager, ahead, expect=400)
    assert refused == {"detail": "A legal register item keeps up to 1 assessments"}


# --- Categories -----------------------------------------------------------------------


def test_categories_are_seeded_and_managed(keen):  # noqa: F811
    manager = keen.client(keen.user("isms.manage"))
    names = [c["name"] for c in manager.get(BASE + "/meta").json()["categories"]]
    assert names == sorted(names, key=str.lower)
    assert {"Data protection and privacy", "Corporate governance", "Labour law"} <= set(
        names
    )
    added = manager.post(
        BASE + "/categories",
        json={"name": " Export  control ", "description": " Sanctions. "},
        headers=unsafe(manager),
    )
    assert added.status_code == 200, added.text
    category = added.json()
    assert (category["name"], category["description"], category["item_count"]) == (
        "Export control",
        "Sanctions.",
        0,
    )
    path = f"{BASE}/categories/{category['id']}"
    for method, target in (("post", BASE + "/categories"), ("patch", path)):
        name = "export CONTROL" if method == "post" else "labour law"
        refused = getattr(manager, method)(
            target, json={"name": name}, headers=unsafe(manager)
        )
        assert (refused.status_code, refused.json()) == (
            409,
            {"detail": "A category with this name already exists"},
        ), method
    refused = manager.post(
        BASE + "/categories", json={"name": "   "}, headers=unsafe(manager)
    )
    assert (refused.status_code, refused.json()) == (
        400,
        {"detail": "name is required"},
    )
    # Renaming keeps a description the change does not name.
    renamed = manager.patch(
        path, json={"name": "Export controls"}, headers=unsafe(manager)
    ).json()
    assert (renamed["name"], renamed["description"]) == (
        "Export controls",
        "Sanctions.",
    )
    described = manager.patch(
        path,
        json={"name": "Export controls", "description": None},
        headers=unsafe(manager),
    ).json()
    assert described["description"] == ""
    item = create(manager, category_id=category["id"])
    found = manager.get(f"{BASE}?category_id={category['id']}").json()
    assert [row["id"] for row in found["items"]] == [item["id"]]
    counts = {
        c["name"]: c["item_count"]
        for c in manager.get(BASE + "/meta").json()["categories"]
    }
    assert (counts["Export controls"], counts["Labour law"]) == (1, 0)
    assert (
        manager.patch(
            path, json={"name": "Export controls"}, headers=unsafe(manager)
        ).json()["item_count"]
        == 1
    )
    refused = manager.delete(path, headers=unsafe(manager))
    assert (refused.status_code, refused.json()) == (
        409,
        {"detail": "Move this category's items to another category before deleting it"},
    )
    patch(manager, item, category_id=None)
    removed = manager.delete(path, headers=unsafe(manager))
    assert (removed.status_code, removed.json()) == (200, {"ok": True})
    refused = manager.delete(path, headers=unsafe(manager))
    assert (refused.status_code, refused.json()) == (
        404,
        {"detail": "Category not found"},
    )
    refused = manager.patch(path, json={"name": "Gone"}, headers=unsafe(manager))
    assert refused.status_code == 404


# --- The register and its export ------------------------------------------------------


def test_the_register_filters_pages_and_exports(keen):  # noqa: F811
    owner = keen.user()
    manager = keen.client(keen.user("isms.manage"))
    framework(keen.db, "legal-export", control="L.1", clause="1.1")
    today = today_for_schedule()
    overdue = create(
        manager,
        framework="legal-export",
        title="bribery Act 2010",
        category_name="Corporate governance",
        authority="Serious Fraud Office",
        owner_user_id=str(owner.id),
        next_assessment_date=(today - timedelta(days=1)).isoformat(),
        controls=["L.1"],
        clauses=["1.1"],
    )
    later = create(
        manager,
        title="Companies Act 2006",
        jurisdiction="United Kingdom",
        next_assessment_date=(today + timedelta(days=30)).isoformat(),
    )
    out = create(
        manager,
        # Sorts first whether the database's collation weighs the "=" or
        # skips it: before every letter, or as "abs" before "bribery".
        title="=ABS(1)",
        requirement="line one\n=cmd",
        in_scope=False,
        next_assessment_date=(today - timedelta(days=5)).isoformat(),
    )
    assess(manager, later, outcome="non_compliant")

    def ids(query=""):
        answer = manager.get(f"{BASE}?{query}")
        assert answer.status_code == 200, answer.text
        return [row["id"] for row in answer.json()["items"]]

    # Titles sort without regard to case.
    assert ids() == [out["id"], overdue["id"], later["id"]]
    assert ids("q=fraud") == [overdue["id"]]
    assert ids("q=kingdom") == [later["id"]]
    assert ids("in_scope=false") == [out["id"]]
    assert ids("in_scope=true") == [overdue["id"], later["id"]]
    assert ids(f"owner_user_id={owner.id}") == [overdue["id"]]
    assert ids("status=non_compliant") == [later["id"]]
    # An item out of scope is never due, however old its date.
    assert ids("due=true") == [overdue["id"]]
    assert ids("due=false") == [out["id"], later["id"]]
    listed = manager.get(BASE).json()["items"]
    assert [row["assessment_due"] for row in listed] == [False, True, False]
    assert "links" not in listed[0] and "controls" not in listed[0]
    page = manager.get(BASE + "?limit=1&offset=1").json()
    assert (page["total"], page["limit"], page["offset"]) == (3, 1, 1)
    assert [row["id"] for row in page["items"]] == [overdue["id"]]
    refused = manager.get(BASE + "?status=unknown")
    assert (refused.status_code, refused.json()) == (
        400,
        {"detail": "Unknown compliance status"},
    )
    assert manager.get(BASE + "?limit=0").status_code == 422
    # Called directly, the operation still bounds its page.
    direct = service.list_items(
        user=keen.user("isms.read"), db=keen.db, limit=5000, offset=-3
    )
    assert (direct["limit"], direct["offset"], len(direct["items"])) == (200, 0, 3)

    exported = manager.get(BASE + "/export.csv?framework=legal-export")
    assert exported.status_code == 200
    assert exported.headers["content-type"].startswith("text/csv")
    assert (
        exported.headers["content-disposition"]
        == "attachment; filename=keen-legal-register.csv"
    )
    rows = list(csv.DictReader(io.StringIO(exported.text)))
    assert list(rows[0]) == list(service.CSV_COLUMNS)
    by_title = {row["title"]: row for row in rows}
    assert len(rows) == 3
    bribery = by_title["bribery Act 2010"]
    assert (bribery["category"], bribery["owner"], bribery["in_scope"]) == (
        "Corporate governance",
        owner.username,
        "yes",
    )
    assert (bribery["controls"], bribery["clauses"]) == ("L.1", "1.1")
    assert (bribery["compliance_status"], bribery["last_assessed_date"]) == (
        "Not assessed",
        "",
    )
    companies = by_title["Companies Act 2006"]
    assert (companies["compliance_status"], companies["last_assessed_date"]) == (
        "Non-compliant",
        "2026-06-01",
    )
    assert (companies["category"], companies["owner"], companies["url"]) == ("", "", "")
    # Text a spreadsheet would read as a formula is written as text.
    hostile = by_title["'=ABS(1)"]
    assert (hostile["in_scope"], hostile["requirement"]) == ("no", "line one\n'=cmd")
    # The export takes the register's filters.
    filtered = manager.get(BASE + "/export.csv?in_scope=false")
    assert [row["title"] for row in csv.DictReader(io.StringIO(filtered.text))] == [
        "'=ABS(1)"
    ]
    refused = manager.get(BASE + "/export.csv?status=unknown")
    assert refused.status_code == 400


# --- Audit sampling and comments ------------------------------------------------------


def test_an_item_is_sampled_into_an_audit_with_its_controls(keen):  # noqa: F811
    client = keen.client(keen.user("isms.manage", "audits.manage", "isms.read"))
    framework(keen.db, "legal-audit", control="L.1")
    item = create(
        client,
        framework="legal-audit",
        requirement="Keep   records\nfor six years.",
        controls=["L.1"],
    )
    audit = client.post(
        "/v1/audits",
        json={"title": "Legal review", "framework_slug": "legal-audit"},
        headers=unsafe(client),
    ).json()
    sample = client.post(
        f"/v1/audits/{audit['id']}/evidence",
        json={"entity_type": "isms_legal_item", "entity_id": item["id"]},
        headers=unsafe(client),
    )
    assert sample.status_code == 200, sample.text
    assert keen.db.query(AuditEvidence).one().entity_type == "isms_legal_item"
    detail = client.get(f"/v1/audits/{audit['id']}").json()
    (evidence,) = detail["evidence"]
    entity = evidence["entity"]
    assert (entity["kind"], entity["title"], entity["subtitle"]) == (
        "Legal register item",
        "Legal register: Data Protection Act 2018",
        "Keep records for six years.",
    )
    assert entity["href"] == (
        f"/legal-register.html?id={item['id']}&framework=legal-audit"
    )
    assert [c["ref"] for c in evidence["controls"]] == ["L.1"]
    # Someone without ISMS access cannot sample an item they cannot read.
    auditor = keen.client(keen.user("audits.manage"))
    own = auditor.post(
        "/v1/audits",
        json={"title": "Own review", "framework_slug": "legal-audit"},
        headers=unsafe(auditor),
    ).json()
    keen.db.query(IsmsLegalItem).filter_by(id=item["id"]).update({"version": 1})
    keen.db.commit()
    assert client.delete(
        f"{BASE}/{item['id']}?expected_version=1", headers=unsafe(client)
    ).json() == {"ok": True}
    refused = auditor.post(
        f"/v1/audits/{own['id']}/evidence",
        json={"entity_type": "isms_legal_item", "entity_id": item["id"]},
        headers=unsafe(auditor),
    )
    assert refused.status_code == 404
    # The sample of a deleted item says so and still names what it was.
    gone = client.get(f"/v1/audits/{audit['id']}").json()["evidence"][0]["entity"]
    assert (gone["missing"], gone["subtitle"]) == (
        True,
        "This sampled item no longer exists.",
    )


def test_comments_are_made_on_an_item_by_those_who_read_it(keen):  # noqa: F811
    manager = keen.client(keen.user("isms.manage", "comment.create"))
    outsider = keen.client(keen.user("comment.create"))
    item = create(manager, category_name="Labour law")
    bare = create(manager, title="Uncategorised")
    path = f"/v1/comments/entities/isms_legal_item/{item['id']}"
    asked = manager.post(
        path, json={"body": "Who confirmed this applies?"}, headers=unsafe(manager)
    )
    assert asked.status_code == 200, asked.text
    (thread,) = manager.get(path).json()["threads"]
    assert (thread["target_type"], thread["target_id"]) == (
        "isms_legal_item",
        item["id"],
    )
    asked = manager.post(
        f"/v1/comments/entities/isms_legal_item/{bare['id']}",
        json={"body": "Which category?"},
        headers=unsafe(manager),
    )
    assert asked.status_code == 200, asked.text
    mine = {
        row["target_id"]: row
        for row in manager.get("/v1/comments", params={"view": "mine"}).json()["items"]
    }
    assert mine[item["id"]]["target_label"] == (
        "Legal register item: Labour law - Data Protection Act 2018"
    )
    assert mine[item["id"]]["target_url"] == (
        f"/legal-register.html?id={item['id']}&tab=comments&thread={thread['id']}"
    )
    assert mine[bare["id"]]["target_label"] == (
        "Legal register item: Legal register - Uncategorised"
    )
    not_found = {"detail": "Record not found"}
    refused = outsider.post(path, json={"body": "x"}, headers=unsafe(outsider))
    assert (refused.status_code, refused.json()) == (404, not_found)
    refused = manager.post(
        f"/v1/comments/entities/isms_legal_item/{uuid.uuid4()}",
        json={"body": "x"},
        headers=unsafe(manager),
    )
    assert (refused.status_code, refused.json()) == (404, not_found)


# --- The feature switch ---------------------------------------------------------------


def test_the_register_is_withdrawn_when_its_feature_is_off(keen, smtp):  # noqa: F811
    admin = keen.client(keen.user(role="admin"))
    manager = keen.client(keen.user("isms.manage", "comment.create"))
    item = create(manager)
    version = admin.get("/v1/admin/features").json()["version"]
    switched = admin.put(
        "/v1/admin/features",
        json={"version": version, "changes": {"legal_register": False}},
        headers=unsafe(admin),
    )
    assert switched.status_code == 200, switched.text
    disabled = {"detail": "This feature is disabled by an administrator."}
    for path in (
        BASE,
        BASE + "/meta",
        f"{BASE}/{item['id']}",
        f"/v1/isms/legal-item/{item['id']}/changelog",
        f"/v1/comments/entities/isms_legal_item/{item['id']}",
    ):
        refused = manager.get(path)
        assert (refused.status_code, refused.json()) == (404, disabled), path
    refused = manager.post(BASE, json={"title": "x"}, headers=unsafe(manager))
    assert (refused.status_code, refused.json()) == (404, disabled)
    assert review_dates.tell_due(keen.db, service.ASSESSMENT) == {
        "enabled": False,
        "told": 0,
    }
    # Other ISMS registers stay available.
    assert manager.get("/v1/isms/swot").status_code == 200


# --- Notifications of assessments due ------------------------------------------------


def told(keen, item_id):  # noqa: F811
    keen.db.expire_all()
    return sorted(
        str(row.user_id)
        for row in keen.db.query(InboxItem).filter_by(
            kind="legal_assessment", subject_id=uuid.UUID(item_id)
        )
    )


def run(keen, today=None):  # noqa: F811
    return review_dates.tell_due(keen.db, service.ASSESSMENT, today=today)


def day(offset):
    return (today_for_schedule() + timedelta(days=offset)).isoformat()


def test_owners_are_told_once_of_each_assessment_date(keen):  # noqa: F811
    owner = keen.user("isms.read")
    manager_user = keen.user("isms.manage")
    manager = keen.client(manager_user)
    mine = str(owner.id)

    soon = create(
        manager, title="Soon", owner_user_id=mine, next_assessment_date=day(7)
    )
    later = create(
        manager, title="Later", owner_user_id=mine, next_assessment_date=day(40)
    )
    short = create(
        manager,
        title="Short notice",
        owner_user_id=mine,
        next_assessment_date=day(10),
        assessment_notice_days=5,
    )
    outside = create(
        manager,
        title="Out of scope",
        owner_user_id=mine,
        next_assessment_date=day(1),
        in_scope=False,
    )
    unowned = create(manager, title="Unowned", next_assessment_date=day(1))
    # A save that makes an in-scope, owned item due tells its owner at once.
    assert told(keen, soon["id"]) == [mine]
    assert (soon["assessment_notice_days"], short["assessment_notice_days"]) == (30, 5)
    for item in (later, short, outside, unowned):
        assert told(keen, item["id"]) == [], item["title"]
    owner_client = keen.client(owner)
    (shown,) = owner_client.get("/v1/me/inbox").json()["items"]
    assert (
        shown["kind"],
        shown["summary"],
        shown["title"],
        shown["href"],
        shown["date_label"],
        shown["date"],
        shown["actor"],
    ) == (
        "legal_assessment",
        "Assessment due soon",
        "Soon",
        f"/legal-register.html?id={soon['id']}",
        "Assess by",
        day(7),
        manager_user.username,
    )

    # The daily run tells nobody twice, and tells each item once in its notice.
    assert run(keen) == {"enabled": True, "told": 0}
    assert run(keen, today_for_schedule() + timedelta(days=5)) == {
        "enabled": True,
        "told": 1,
    }
    assert told(keen, short["id"]) == [mine]
    assert run(keen, today_for_schedule() + timedelta(days=5))["told"] == 0

    # Other changes tell nobody again; a new date withdraws the notification
    # and is told once it is within the notice.
    # A save naming the same date and owner is no new date.
    current = patch(
        manager, soon, authority="ICO", owner_user_id=mine, next_assessment_date=day(7)
    )
    assert told(keen, soon["id"]) == [mine]
    assert (
        keen.db.get(IsmsLegalItem, uuid.UUID(soon["id"])).assessment_notified_for
        is not None
    )
    current = patch(manager, current, next_assessment_date=day(45))
    assert told(keen, soon["id"]) == []
    assert (
        keen.db.get(IsmsLegalItem, uuid.UUID(soon["id"])).assessment_notified_for
        is None
    )
    # An assessment that sets the next date within the notice tells it then.
    assess(manager, current, next_assessment_date=day(-1))
    assert told(keen, soon["id"]) == [mine]
    (shown,) = [
        item
        for item in owner_client.get("/v1/me/inbox").json()["items"]
        if item["title"] == "Soon"
    ]
    assert shown["summary"] == "Assessment overdue"

    # Bringing an item into scope, or naming an owner, tells them.
    patch(manager, outside, in_scope=True)
    assert told(keen, outside["id"]) == [mine]
    successor = keen.user("isms.read")
    patch(manager, unowned, owner_user_id=str(successor.id))
    assert told(keen, unowned["id"]) == [str(successor.id)]
    # A new owner is told afresh, and the earlier owner's notification goes.
    current = manager.get(f"{BASE}/{outside['id']}").json()
    current = patch(manager, current, owner_user_id=str(successor.id))
    assert told(keen, outside["id"]) == [str(successor.id)]
    # Taking an item out of scope withdraws its notification.
    patch(manager, current, in_scope=False)
    assert told(keen, outside["id"]) == []

    # A date due today says so, and opening the item marks it read.
    today_item = create(
        manager, title="Today", owner_user_id=mine, next_assessment_date=day(0)
    )
    (shown,) = [
        item
        for item in owner_client.get("/v1/me/inbox").json()["items"]
        if item["title"] == "Today"
    ]
    assert shown["summary"] == "Assessment due today"
    marked = owner_client.post(
        f"/v1/me/inbox/records/legal_item/{today_item['id']}/read",
        headers=unsafe(owner_client),
    )
    assert marked.json() == {"marked": 1}

    # Deleting an item takes its notifications with it.
    response = manager.delete(
        f"{BASE}/{today_item['id']}?expected_version={today_item['version']}",
        headers=unsafe(manager),
    )
    assert response.status_code == 200, response.text
    assert told(keen, today_item["id"]) == []


def test_an_owner_without_isms_read_is_told_but_shown_nothing(keen):  # noqa: F811
    owner = keen.user()
    manager = keen.client(keen.user("isms.manage"))
    item = create(manager, owner_user_id=str(owner.id), next_assessment_date=day(0))
    # Told, but the item's page needs ISMS read access, so nothing shows and
    # nothing is emailed; the account page still lists the item.
    assert told(keen, item["id"]) == [str(owner.id)]
    client = keen.client(owner)
    assert client.get("/v1/me/inbox").json()["items"] == []
    (listed,) = client.get("/v1/me/isms-legal-items").json()["items"]
    assert (listed["next_assessment_date"], listed["assessment_notice_days"]) == (
        day(0),
        30,
    )


def test_an_owner_who_sets_their_own_date_is_told_by_the_daily_run(keen):  # noqa: F811
    owner = keen.user("isms.manage")
    client = keen.client(owner)
    item = create(client, owner_user_id=str(owner.id), next_assessment_date=day(3))
    assert told(keen, item["id"]) == []
    assert run(keen) == {"enabled": True, "told": 1}
    assert told(keen, item["id"]) == [str(owner.id)]


def test_a_notice_is_a_number_of_days_within_a_year(keen):  # noqa: F811
    manager = keen.client(keen.user("isms.manage"))
    for days in (-1, 366, None):
        create(manager, expect=422, assessment_notice_days=days)
    item = create(manager, assessment_notice_days=365)
    changed = patch(manager, item, assessment_notice_days=0)
    assert changed["assessment_notice_days"] == 0
    # A save that leaves it out keeps it.
    assert patch(manager, changed, authority="ICO")["assessment_notice_days"] == 0
    keen.db.expire_all()
    entry = (
        keen.db.query(EntityChangelog)
        .filter_by(entity_id=uuid.UUID(item["id"]), action="updated")
        .order_by(EntityChangelog.changed_at)
        .first()
    )
    assert entry.summary == "Updated Assessment reminder (days before), Version"


def test_a_date_cleared_after_the_run_listed_the_item_tells_nobody(keen, monkeypatch):  # noqa: F811
    owner = keen.user("isms.read")
    manager = keen.client(keen.user("isms.manage"))
    item = create(
        manager,
        owner_user_id=str(owner.id),
        next_assessment_date=day(10),
        assessment_notice_days=0,
    )
    checks = []

    def check():
        if not checks:
            keen.db.query(IsmsLegalItem).filter_by(id=uuid.UUID(item["id"])).update(
                {"next_assessment_date": None}
            )
            keen.db.commit()
        checks.append(1)

    monkeypatch.setattr(review_dates.task_deadline, "check", check)
    assert run(keen, today_for_schedule() + timedelta(days=10)) == {
        "enabled": True,
        "told": 0,
    }
    assert checks == [1]
    assert told(keen, item["id"]) == []


# --- Automatic diary entries ----------------------------------------------------------


def test_linking_controls_records_one_diary_entry_for_the_item(keen):  # noqa: F811
    manager = keen.client(keen.user("isms.manage"))
    framework(keen.db, "legal-diary", control="L.1")
    item = create(manager, framework="legal-diary", controls=["L.1"])
    entries = keen.db.query(Event).filter_by(source="diary").all()
    assert len(entries) == 1
    assert "Legal register item" in entries[0].summary
    assert f"/legal-register.html?id={item['id']}" in str(entries[0].normalized_payload)
    assert isinstance(entries[0].timestamp, datetime)
    deleted = manager.delete(
        f"{BASE}/{item['id']}?expected_version=1&framework=legal-diary",
        headers=unsafe(manager),
    )
    assert deleted.status_code == 200, deleted.text
    # Deleting the item withdraws the entry that recorded its links.
    assert keen.db.query(Event).filter_by(source="diary").count() == 0


# --- Concurrent saves -----------------------------------------------------------------


def test_a_category_name_taken_by_a_concurrent_save_is_never_duplicated(  # noqa: F811
    keen, monkeypatch
):
    # Two saves can both find a name free. The unique index refuses the second
    # insert; an item then takes the category the first save added, and a
    # category save is told the name is taken.
    manager = keen.client(keen.user("isms.manage"))
    real = service._category_by_name
    seeded = keen.db.query(IsmsLegalCategory).count()

    def free_once():
        calls = []

        def lookup(db, name, **kwargs):
            calls.append(name)
            return None if len(calls) == 1 else real(db, name, **kwargs)

        return lookup

    monkeypatch.setattr(service, "_category_by_name", free_once())
    item = create(manager, category_name="Labour law")
    assert item["category"]["name"] == "Labour law"
    assert keen.db.query(IsmsLegalCategory).count() == seeded

    for method, path in (
        ("post", BASE + "/categories"),
        ("patch", f"{BASE}/categories/{item['category_id']}"),
    ):
        monkeypatch.setattr(service, "_category_by_name", free_once())
        name = "labour LAW" if method == "post" else "fire safety"
        refused = getattr(manager, method)(
            path, json={"name": name}, headers=unsafe(manager)
        )
        assert (refused.status_code, refused.json()) == (
            409,
            {"detail": "A category with this name already exists"},
        ), method
    keen.db.expire_all()
    assert keen.db.query(IsmsLegalCategory).count() == seeded
    assert keen.db.get(IsmsLegalCategory, uuid.UUID(item["category_id"])).name == (
        "Labour law"
    )


# --- Statement of Applicability -------------------------------------------------------


def test_the_statement_of_applicability_counts_items_mapped_to_the_framework(keen):  # noqa: F811
    manager = keen.client(keen.user("isms.manage"))
    framework(keen.db, "legal-soa", control="L.1", clause="1.1")
    framework(keen.db, "legal-soa-other", control="O.1", clause="9.9")
    create(manager, framework="legal-soa", title="By control", controls=["L.1"])
    create(manager, framework="legal-soa", title="By clause", clauses=["1.1"])
    create(
        manager,
        framework="legal-soa",
        title="By both",
        controls=["L.1"],
        clauses=["1.1"],
    )
    create(manager, framework="legal-soa", title="Unmapped", controls=[])
    create(manager, framework="legal-soa-other", title="Elsewhere", controls=["O.1"])

    def soa(client, slug="legal-soa"):
        response = client.get(f"/v1/statement-of-applicability?framework={slug}")
        assert response.status_code == 200, response.text
        return response.json()

    # An item counts once, however many controls and clauses it maps to.
    seen = soa(manager)
    assert (seen["can_view_legal_register"], seen["counts"]["legal_items"]) == (True, 3)
    # The items are listed by title for the Legal register tab, each with its
    # controls and clauses in the framework and the label of its status.
    assert [
        (
            row["title"],
            [c["ref"] for c in row["controls"]],
            [c["ref"] for c in row["clauses"]],
            row["compliance_status_label"],
            row["in_scope"],
        )
        for row in seen["legal_items"]
    ] == [
        ("By both", ["L.1"], ["1.1"], "Not assessed", True),
        ("By clause", [], ["1.1"], "Not assessed", True),
        ("By control", ["L.1"], [], "Not assessed", True),
    ]
    assert soa(manager, "legal-soa-other")["counts"]["legal_items"] == 1
    assert service.mapped_count(keen.db, "no-such-framework") == 0
    # Without ISMS access, or with the register switched off, nothing is counted.
    outsider = soa(keen.client(keen.user("events.read")))
    assert (outsider["can_view_legal_register"], outsider["counts"]["legal_items"]) == (
        False,
        0,
    )
    assert outsider["legal_items"] == []
    admin = keen.client(keen.user(role="admin"))
    version = admin.get("/v1/admin/features").json()["version"]
    admin.put(
        "/v1/admin/features",
        json={"version": version, "changes": {"legal_register": False}},
        headers=unsafe(admin),
    )
    off = soa(manager)
    assert (off["can_view_legal_register"], off["counts"]["legal_items"]) == (False, 0)
    assert off["legal_items"] == []


# --- The owner's own items ------------------------------------------------------------


def test_an_items_links_are_looked_up_by_its_key():
    # An uncorrelated IN under OR makes PostgreSQL hash, or past its memory
    # rescan, every link for each item; each link table is instead an EXISTS
    # keyed on the item.
    from sqlalchemy import select

    sql = str(
        select(IsmsLegalItem.id)
        .where(service._mapped("A"))
        .compile(compile_kwargs={"literal_binds": True})
    )
    assert sql.count("EXISTS") == 2
    assert sql.count("= isms_legal_items.id") == 2
    assert "isms_legal_items.id IN" not in sql


def test_an_owner_lists_the_items_they_own_on_their_account(keen):  # noqa: F811
    owner = keen.user()
    other = keen.user()
    manager = keen.client(keen.user("isms.manage"))
    later = create(
        manager,
        title="Bribery Act 2010",
        owner_user_id=str(owner.id),
        next_assessment_date="2031-06-01",
    )
    undated = create(manager, title="Companies Act 2006", owner_user_id=str(owner.id))
    sooner = create(
        manager,
        title="Data Protection Act 2018",
        owner_user_id=str(owner.id),
        next_assessment_date="2020-01-01",
    )
    create(manager, title="Someone else's", owner_user_id=str(other.id))
    create(manager, title="Nobody's")

    # The owner holds no ISMS permission: owning the item is what shows it.
    mine = keen.client(owner).get("/v1/me/isms-legal-items")
    assert mine.status_code == 200, mine.text
    rows = mine.json()["items"]
    # The next assessment leads, and an item without a date comes last.
    assert [row["id"] for row in rows] == [sooner["id"], later["id"], undated["id"]]
    assert (
        rows[0]["title"],
        rows[0]["compliance_status_label"],
        rows[0]["assessment_due"],
        rows[0]["next_assessment_date"],
    ) == ("Data Protection Act 2018", "Not assessed", True, "2020-01-01")
    assert rows[1]["assessment_due"] is False
    # Related records, controls and assessments are not part of the list.
    assert not {"links", "assessments", "controls", "clauses"} & set(rows[0])
    assert (
        keen.client(other).get("/v1/me/isms-legal-items").json()["items"][0]["title"]
        == "Someone else's"
    )
    assert manager.get("/v1/me/isms-legal-items").json() == {"items": []}
    anonymous = keen.client(None).get("/v1/me/isms-legal-items")
    assert anonymous.status_code == 401

    # With the register switched off the list is withdrawn with it.
    admin = keen.client(keen.user(role="admin"))
    version = admin.get("/v1/admin/features").json()["version"]
    admin.put(
        "/v1/admin/features",
        json={"version": version, "changes": {"legal_register": False}},
        headers=unsafe(admin),
    )
    refused = keen.client(owner).get("/v1/me/isms-legal-items")
    assert (refused.status_code, refused.json()) == (
        404,
        {"detail": "This feature is disabled by an administrator."},
    )
