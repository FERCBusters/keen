"""Incidents through the assembled application.

An incident is Keen's working record of one incident: notes, people, status,
the events and stories it gathers, the documents, assets and risks it relates
to, controls and clauses, and outside links. incident.read reads every
incident, incident.manage creates and edits them, and incident.delete deletes
those its holder can read. The people named on an incident read that one.
Each event, story and related record is shown only to readers who can read it
themselves, and linking one needs that same access.
"""

import uuid
from datetime import datetime
from types import SimpleNamespace

import pytest
from app.db.models import (
    ControlItem,
    EntityChangelog,
    Event,
    Framework,
    FrameworkClause,
    Incident,
    IncidentEvent,
    IncidentPerson,
    IncidentStory,
    IsmsDocument,
    Risk,
    RiskAsset,
    RiskAssetSubcategory,
    RiskCategory,
    Story,
)
from app.security.diary_visibility import LINK_ENTRY_SYSTEM, link_entry_external_id
from app.services import incidents as service
from app.services.evidence_retention import is_referenced
from mosp.services import features
from mosp.services.errors import DomainError

# Imported fixture: the assembled application with an in-memory session store.
from tests.test_assembled_authority_regressions import keen, unsafe  # noqa: F401

FW = "fw-incidents"
MANAGER = ("incident.manage", "events.read", "stories.read", "risk.read", "isms.read")


@pytest.fixture
def world(keen):  # noqa: F811 - fixture imported above
    db = keen.db
    db.add_all([Framework(slug=FW), Framework(slug="fw-other")])
    access = ControlItem(framework_slug=FW, ref="A.5.24", type="annex_control")
    response = ControlItem(framework_slug=FW, ref="A.5.26", type="annex_control")
    elsewhere = ControlItem(
        framework_slug="fw-other", ref="CC7.4", type="annex_control"
    )
    clause = FrameworkClause(framework_slug=FW, ref="10.2", title="Nonconformity")
    db.add_all([access, response, elsewhere, clause])
    category = RiskCategory(name="Systems")
    db.add(category)
    db.flush()
    subcategory = RiskAssetSubcategory(name="Servers", category_id=category.id)
    db.add(subcategory)
    db.flush()
    asset = RiskAsset(
        name="Mail server", category_id=category.id, subcategory_id=subcategory.id
    )
    db.add(asset)
    db.flush()
    risk = Risk(asset_id=asset.id, threat_summary="Account takeover")
    document = IsmsDocument(title="Incident response plan", document_type="process")
    login = Event(
        source="cloud-logs",
        summary="Sign-in from a new country",
        timestamp=datetime(2026, 6, 1, 8, 0),
        external_id=uuid.uuid4().hex,
        raw_pointer={},
        normalized_payload={},
    )
    forward = Event(
        source="cloud-logs",
        summary="Mail forwarding rule added",
        timestamp=datetime(2026, 6, 1, 8, 5),
        external_id=uuid.uuid4().hex,
        raw_pointer={},
        normalized_payload={},
    )
    db.add_all([risk, document, login, forward])
    db.flush()
    # An automatic ISMS link entry in the diary is visible to ISMS readers only.
    diary = Event(
        source="diary",
        system=LINK_ENTRY_SYSTEM,
        summary="Plan linked to A.5.24",
        timestamp=datetime(2026, 6, 1, 9, 0),
        external_id=link_entry_external_id("document", document.id),
        raw_pointer={},
        normalized_payload={},
    )
    story = Story(
        title="Phishing campaign",
        summary="",
        status="open",
        version=1,
        created_at=datetime(2026, 6, 1),
        updated_at=datetime(2026, 6, 1),
    )
    db.add_all([diary, story])
    db.commit()

    def client(*codes, role="normal"):
        user = keen.user(*codes, role=role)
        session = keen.client(user)
        session.account = user
        return session

    def create(client, **fields):
        payload = {"title": "Mailbox compromise", **fields}
        answer = client.post(
            f"/v1/incidents?framework={FW}", json=payload, headers=unsafe(client)
        )
        assert answer.status_code == 200, answer.text
        return answer.json()

    def patch(client, incident, **fields):
        return client.patch(
            f"/v1/incidents/{incident['id']}?framework={FW}",
            json={"expected_version": incident["version"], **fields},
            headers=unsafe(client),
        )

    return SimpleNamespace(
        keen=keen,
        db=db,
        client=client,
        create=create,
        patch=patch,
        access=access,
        response=response,
        elsewhere=elsewhere,
        clause=clause,
        asset=asset,
        risk=risk,
        document=document,
        login=login,
        forward=forward,
        diary=diary,
        story=story,
    )


def _ids(rows):
    return [row["id"] for row in rows]


def _states(world, incident_id):
    """The incident's changelog states, newest first."""
    world.db.expire_all()
    return [
        row.after_state
        for row in world.db.query(EntityChangelog)
        .filter_by(entity_type="incident", entity_id=uuid.UUID(incident_id))
        .order_by(EntityChangelog.changed_at.desc(), EntityChangelog.id)
    ]


# --- A whole incident -------------------------------------------------------------


def test_an_incident_keeps_its_notes_people_records_and_links(world):
    manager = world.client(*MANAGER)
    coordinator = world.keen.user()
    expert = world.keen.user()
    other = world.keen.user()
    incident = world.create(
        manager,
        status="in_progress",
        notes='<p onclick="steal()">Contained at 09:10</p><script>steal()</script>',
        coordinator_user_id=str(coordinator.id),
        sme_user_ids=[str(expert.id), str(expert.id)],
        other_user_ids=[str(other.id)],
        event_ids=[str(world.login.id), str(world.forward.id)],
        story_ids=[str(world.story.id)],
        relationships=[
            {"target_type": "document", "target_id": str(world.document.id)},
            {"target_type": "asset", "target_id": str(world.asset.id)},
            {"target_type": "risk", "target_id": str(world.risk.id)},
        ],
        controls=["a.5.24", str(world.response.id)],
        clauses=["10.2"],
        links=[
            {"title": "Provider status", "url": "https://status.example/1"},
            {"url": "https://tickets.example/INC-7"},
        ],
    )
    assert incident["title"] == "Mailbox compromise"
    assert (incident["status"], incident["status_label"]) == (
        "in_progress",
        "In progress",
    )
    # Notes are rich text, kept through the shared allowlist sanitiser.
    assert incident["notes"].startswith("<p>Contained at 09:10</p>")
    assert "<script" not in incident["notes"] and "onclick" not in incident["notes"]
    assert incident["coordinator"] == {
        "id": str(coordinator.id),
        "username": coordinator.username,
    }
    assert incident["smes"] == [{"id": str(expert.id), "username": expert.username}]
    assert incident["others"] == [{"id": str(other.id), "username": other.username}]
    assert sorted(e["title"] for e in incident["events"]) == [
        "Mail forwarding rule added",
        "Sign-in from a new country",
    ]
    assert all(
        e["url"] == f"/event.html?id={e['id']}" and not e["withheld"]
        for e in incident["events"]
    )
    assert incident["stories"] == [
        {
            "id": str(world.story.id),
            "title": "Phishing campaign",
            "status": "open",
            "url": f"/story.html?id={world.story.id}",
            "withheld": False,
        }
    ]
    assert sorted(
        (r["target_type"], r["title"]) for r in incident["relationships"]
    ) == [
        ("asset", "Mail server"),
        ("document", "Incident response plan"),
        ("risk", "Account takeover"),
    ]
    assert [c["ref"] for c in incident["controls"]] == ["A.5.24", "A.5.26"]
    assert [c["ref"] for c in incident["clauses"]] == ["10.2"]
    assert [(link["title"], link["url"]) for link in incident["links"]] == [
        ("Provider status", "https://status.example/1"),
        ("", "https://tickets.example/INC-7"),
    ]
    assert (incident["version"], incident["can_edit"], incident["can_delete"]) == (
        1,
        True,
        False,
    )
    assert incident["created_by"] == manager.account.username
    # An incident outlives the account that opened it.
    world.db.query(Incident).update({"created_by_user_id": None})
    world.db.commit()
    orphan = manager.get(f"/v1/incidents/{incident['id']}").json()
    assert (orphan["created_by"], orphan["created_by_user_id"]) == (None, None)

    # Another framework keeps its own controls.
    other_fw = manager.get(f"/v1/incidents/{incident['id']}?framework=fw-other")
    assert other_fw.json()["controls"] == []

    listed = manager.get("/v1/incidents").json()
    assert listed["total"] == 1 and listed["can_manage"] is True
    assert listed["items"][0]["event_count"] == 2
    assert listed["items"][0]["story_count"] == 1
    assert listed["items"][0]["coordinator"]["username"] == coordinator.username


def test_a_save_changes_only_what_it_names(world):
    manager = world.client(*MANAGER)
    expert = world.keen.user()
    incident = world.create(
        manager,
        sme_user_ids=[str(expert.id)],
        event_ids=[str(world.login.id)],
        relationships=[{"target_type": "risk", "target_id": str(world.risk.id)}],
        controls=["A.5.24"],
        links=[{"title": "Ticket", "url": "https://tickets.example/1"}],
    )
    saved = world.patch(manager, incident, status="resolved")
    assert saved.status_code == 200, saved.text
    after = saved.json()
    assert after["status"] == "resolved" and after["version"] == 2
    assert after["smes"][0]["id"] == str(expert.id)
    assert len(after["events"]) == len(after["relationships"]) == 1
    assert [c["ref"] for c in after["controls"]] == ["A.5.24"]
    assert after["links"][0]["title"] == "Ticket"

    cleared = world.patch(
        manager,
        after,
        title="  Mailbox   compromise, contained ",
        notes="<p>Done</p>",
        coordinator_user_id=None,
        sme_user_ids=[],
        event_ids=[],
        story_ids=[],
        relationships=[],
        controls=[],
        clauses=[],
        links=[],
    ).json()
    assert cleared["title"] == "Mailbox compromise, contained"
    assert cleared["notes"] == "<p>Done</p>"
    assert (cleared["smes"], cleared["events"], cleared["relationships"]) == (
        [],
        [],
        [],
    )
    assert (cleared["controls"], cleared["links"]) == ([], [])


def test_an_incident_is_in_a_numbered_phase(world):
    manager = world.client(*MANAGER)
    # An incident starts in phase 0 unless it is opened in another.
    assert world.create(manager)["phase"] == 0
    incident = world.create(manager, phase=3)
    assert incident["phase"] == 3
    moved = world.patch(manager, incident, phase=4).json()
    assert (moved["phase"], moved["version"]) == (4, 2)
    # A save that names no phase leaves it as it is.
    kept = world.patch(manager, moved, status="in_progress").json()
    assert (kept["phase"], kept["status"]) == (4, "in_progress")
    listed = manager.get("/v1/incidents").json()["items"]
    assert sorted(item["phase"] for item in listed) == [0, 4]
    # The form is told the lowest and highest phase it may offer.
    meta = manager.get("/v1/incidents/meta").json()
    assert (meta["min_phase"], meta["max_phase"]) == (0, 99)
    assert (service.MIN_PHASE, service.MAX_PHASE) == (0, 99)

    # A phase is a whole number from 0 to 99.
    for phase in (-1, 100, 2.5, "two", None):
        refused = world.patch(manager, kept, phase=phase)
        assert refused.status_code == (200 if phase is None else 422), phase
    assert manager.get(f"/v1/incidents/{incident['id']}").json()["phase"] == 4
    zero = world.create(manager, phase=0)
    assert zero["phase"] == 0
    assert world.patch(manager, zero, phase=99).json()["phase"] == 99

    # The changelog records each move from one phase to another.
    log = manager.get(f"/v1/incidents/{incident['id']}/changelog").json()["items"]
    moves = [
        (entry["action"], change["label"], change["before"], change["after"])
        for entry in log
        for change in entry["changes"]
        if change["field"] == "phase"
    ]
    assert moves == [("updated", "Phase", 3, 4), ("created", "Phase", None, 3)]
    assert _states(world, incident["id"])[-1]["phase"] == 3


def test_people_hold_one_role_and_are_active_accounts(world):
    manager = world.client(*MANAGER)
    person = world.keen.user()
    both = manager.post(
        "/v1/incidents",
        json={
            "title": "Overlap",
            "coordinator_user_id": str(person.id),
            "other_user_ids": [str(person.id)],
        },
        headers=unsafe(manager),
    )
    assert (both.status_code, both.json()["detail"]) == (
        400,
        "A person has one role on an incident",
    )
    gone = world.keen.user()
    gone.is_active = False
    world.db.commit()
    for user_id in (gone.id, uuid.uuid4()):
        refused = manager.post(
            "/v1/incidents",
            json={"title": "Inactive", "sme_user_ids": [str(user_id)]},
            headers=unsafe(manager),
        )
        assert (refused.status_code, refused.json()["detail"]) == (
            400,
            "Choose active Keen accounts for the incident",
        )
    # Moving someone to another role is a change; naming the same people is not.
    incident = world.create(manager, sme_user_ids=[str(person.id)])
    moved = world.patch(
        manager, incident, sme_user_ids=[], other_user_ids=[str(person.id)]
    ).json()
    assert (moved["smes"], _ids(moved["others"])) == ([], [str(person.id)])
    same = world.patch(manager, moved, other_user_ids=[str(person.id)]).json()
    states = _states(world, incident["id"])
    assert states[1]["changed"] == ["people"]
    assert "changed" not in states[0] and same["version"] == 3


def test_payloads_are_checked(world):
    manager = world.client(*MANAGER)
    for payload, status in (
        ({"title": ""}, 422),
        ({}, 400),
        ({"title": "x", "status": "closed"}, 422),
        ({"title": "x", "links": [{"url": "javascript:alert(1)"}]}, 422),
        ({"title": "x", "links": [{"url": "   "}]}, 422),
        ({"title": "x", "links": [{"url": "https://a.example/‮"}]}, 422),
        ({"title": "x", "unknown": 1}, 422),
        ({"title": "x", "controls": ["Z.9"]}, 400),
        ({"title": "x" * 257}, 422),
    ):
        answer = manager.post("/v1/incidents", json=payload, headers=unsafe(manager))
        assert answer.status_code == status, (payload, answer.text)
    assert world.db.query(Incident).count() == 0


# --- Who may do what --------------------------------------------------------------


def test_permissions_govern_reading_editing_and_deleting(world):
    manager = world.client(*MANAGER)
    incident = world.create(manager)
    path = f"/v1/incidents/{incident['id']}"

    reader = world.client("incident.read")
    assert reader.get(path).json()["can_edit"] is False
    assert reader.get("/v1/incidents").json()["total"] == 1
    refused = reader.patch(
        path, json={"title": "x", "expected_version": 1}, headers=unsafe(reader)
    )
    assert (refused.status_code, refused.json()["detail"]) == (
        403,
        "incident.manage or incident.delete permission required",
    )

    nobody = world.client()
    assert nobody.get("/v1/incidents").json()["items"] == []
    assert nobody.get(path).status_code == 404
    assert nobody.get(f"{path}/changelog").status_code == 404
    for kind in ("meta", "choices/document"):
        assert nobody.get(f"/v1/incidents/{kind}").status_code == 403

    # incident.delete alone passes the write gate, and reaches no incident.
    deleter = world.client("incident.delete")
    assert (
        deleter.delete(
            f"{path}?expected_version=1", headers=unsafe(deleter)
        ).status_code
        == 404
    )
    as_creator = deleter.post(
        "/v1/incidents", json={"title": "x"}, headers=unsafe(deleter)
    )
    assert (as_creator.status_code, as_creator.json()["detail"]) == (
        403,
        "incident.manage permission required",
    )
    # A manager who may not delete is refused; a reader who may, deletes.
    kept = manager.delete(f"{path}?expected_version=1", headers=unsafe(manager))
    assert (kept.status_code, kept.json()["detail"]) == (
        403,
        "incident.delete permission required",
    )
    remover = world.client("incident.read", "incident.delete")
    assert remover.get(path).json()["can_delete"] is True
    stale = remover.delete(f"{path}?expected_version=9", headers=unsafe(remover))
    assert stale.status_code == 409
    gone = remover.delete(f"{path}?expected_version=1", headers=unsafe(remover))
    assert gone.json() == {"ok": True}
    assert world.db.query(Incident).count() == 0
    log = (
        world.db.query(EntityChangelog)
        .filter_by(entity_type="incident")
        .order_by(EntityChangelog.changed_at)
        .all()
    )
    assert [entry.action for entry in log] == ["created", "deleted"]


def test_people_named_on_an_incident_read_it_without_permissions(world):
    manager = world.client(*MANAGER)
    expert = world.client()
    named = world.create(
        manager,
        sme_user_ids=[str(expert.account.id)],
        event_ids=[str(world.login.id)],
        story_ids=[str(world.story.id)],
        relationships=[{"target_type": "risk", "target_id": str(world.risk.id)}],
    )
    other = world.create(manager, title="Lost laptop")
    assert expert.get("/v1/me").json()["can_view_incidents"] is True
    listed = expert.get("/v1/incidents").json()
    assert (listed["total"], listed["can_manage"]) == (1, False)
    assert _ids(listed["items"]) == [named["id"]]
    # Their own access decides what of the incident's records they see.
    seen = expert.get(f"/v1/incidents/{named['id']}").json()
    assert seen["events"] == [
        {"id": None, "title": "Event you cannot view", "withheld": True}
    ]
    assert seen["stories"] == [
        {"id": None, "title": "Story you cannot view", "withheld": True}
    ]
    assert seen["relationships"] == []
    assert (seen["can_edit"], seen["can_delete"]) == (False, False)
    assert expert.get(f"/v1/incidents/{named['id']}/changelog").status_code == 200
    assert expert.get(f"/v1/incidents/{other['id']}").status_code == 404
    edit = world.patch(expert, seen, title="Mine now")
    assert edit.status_code == 403
    # Taken off the incident, they no longer read it.
    world.patch(manager, named, sme_user_ids=[])
    assert expert.get(f"/v1/incidents/{named['id']}").status_code == 404
    assert expert.get("/v1/me").json()["can_view_incidents"] is False


def test_mine_lists_the_incidents_naming_the_caller(world):
    manager = world.client(*MANAGER)
    mine = world.create(manager, coordinator_user_id=str(manager.account.id))
    world.create(manager, title="Someone else's", status="waiting")
    listed = manager.get("/v1/incidents?mine=true").json()
    assert _ids(listed["items"]) == [mine["id"]]
    assert manager.get("/v1/incidents?status=waiting").json()["total"] == 1
    assert manager.get("/v1/incidents?q=else").json()["total"] == 1
    unknown = manager.get("/v1/incidents?status=closed")
    assert (unknown.status_code, unknown.json()["detail"]) == (400, "Unknown status")
    paged = manager.get("/v1/incidents?limit=1&offset=1").json()
    assert (paged["total"], len(paged["items"])) == (2, 1)


def test_the_feature_switch_closes_incidents(world):
    manager = world.client(*MANAGER)
    me = manager.get("/v1/me").json()
    assert (
        me["can_view_incidents"],
        me["can_manage_incidents"],
        me["can_delete_incidents"],
    ) == (True, True, False)
    features.update(world.db, world.keen.user(role="admin"), 0, {"incidents": False})
    assert manager.get("/v1/me").json()["can_view_incidents"] is False
    refused = manager.get("/v1/incidents")
    assert (refused.status_code, refused.json()) == (
        404,
        {"detail": "This feature is disabled by an administrator."},
    )


def test_edits_check_the_version_they_were_made_from(world):
    manager = world.client(*MANAGER)
    incident = world.create(manager)
    assert world.patch(manager, incident, title="First").status_code == 200
    stale = world.patch(manager, incident, title="Second")
    assert (stale.status_code, stale.json()["detail"]) == (
        409,
        "This incident changed. Reload before saving.",
    )
    unversioned = manager.patch(
        f"/v1/incidents/{incident['id']}", json={"title": "x"}, headers=unsafe(manager)
    )
    assert unversioned.status_code == 409
    missing = manager.patch(
        f"/v1/incidents/{uuid.uuid4()}",
        json={"title": "x", "expected_version": 1},
        headers=unsafe(manager),
    )
    assert missing.status_code == 404
    assert manager.get("/v1/incidents/not-a-uuid").status_code == 404


# --- What a save may link ---------------------------------------------------------


def test_linking_a_record_needs_read_access_to_it(world):
    blind = world.client("incident.manage")
    for field, value, detail in (
        ("event_ids", [str(world.login.id)], "Event not available"),
        ("story_ids", [str(world.story.id)], "Story not available"),
        (
            "relationships",
            [{"target_type": "risk", "target_id": str(world.risk.id)}],
            "Related item not available",
        ),
    ):
        refused = blind.post(
            "/v1/incidents", json={"title": "x", field: value}, headers=unsafe(blind)
        )
        assert (refused.status_code, refused.json()["detail"]) == (404, detail)
    # A diary entry is linked only by those its visibility admits.
    evidence = world.client("incident.manage", "events.read")
    refused = evidence.post(
        "/v1/incidents",
        json={"title": "x", "event_ids": [str(world.diary.id)]},
        headers=unsafe(evidence),
    )
    assert refused.status_code == 404
    reader = world.client(*MANAGER)
    linked = world.create(reader, event_ids=[str(world.diary.id)])
    assert linked["events"][0]["title"] == "Plan linked to A.5.24"
    # A disabled feature's records are not linked.
    admin = world.keen.user(role="admin")
    features.update(world.db, admin, 0, {"stories": False})
    off = reader.post(
        "/v1/incidents",
        json={"title": "x", "story_ids": [str(world.story.id)]},
        headers=unsafe(reader),
    )
    assert (off.status_code, off.json()["detail"]) == (404, "Story not available")


def test_a_save_keeps_the_records_its_author_cannot_see(world):
    full = world.client(*MANAGER)
    incident = world.create(
        full,
        event_ids=[str(world.login.id)],
        story_ids=[str(world.story.id)],
        relationships=[{"target_type": "risk", "target_id": str(world.risk.id)}],
    )
    # This manager reads documents but no events, stories or risks.
    partial = world.client("incident.manage", "isms.read")
    view = partial.get(f"/v1/incidents/{incident['id']}").json()
    assert [e["withheld"] for e in view["events"]] == [True]
    saved = world.patch(
        partial,
        view,
        event_ids=[],
        story_ids=[],
        relationships=[
            {"target_type": "document", "target_id": str(world.document.id)}
        ],
    ).json()
    assert len(saved["events"]) == len(saved["stories"]) == 1
    again = full.get(f"/v1/incidents/{incident['id']}").json()
    assert sorted(r["target_type"] for r in again["relationships"]) == [
        "document",
        "risk",
    ]
    assert not again["events"][0]["withheld"]


def test_an_incident_holds_a_bounded_number_of_records(world, monkeypatch):
    manager = world.client(*MANAGER)
    monkeypatch.setitem(service.RECORD_TABLES, "event", (IncidentEvent, "event_id", 1))
    refused = manager.post(
        "/v1/incidents",
        json={"title": "x", "event_ids": [str(world.login.id), str(world.forward.id)]},
        headers=unsafe(manager),
    )
    assert (refused.status_code, refused.json()["detail"]) == (
        400,
        "An incident holds up to 1 events",
    )
    monkeypatch.setattr(service, "MAX_LINKS", 1)
    too_many = manager.post(
        "/v1/incidents",
        json={
            "title": "x",
            "relationships": [
                {"target_type": "risk", "target_id": str(world.risk.id)},
                {"target_type": "asset", "target_id": str(world.asset.id)},
            ],
        },
        headers=unsafe(manager),
    )
    assert (too_many.status_code, too_many.json()["detail"]) == (
        400,
        "An incident supports up to 1 relationships",
    )


def test_records_are_added_from_their_own_pages(world):
    manager = world.client(*MANAGER)
    incident = world.create(manager, event_ids=[str(world.login.id)])
    path = f"/v1/incidents/{incident['id']}/records?framework={FW}"
    added = manager.post(
        path,
        json={
            "expected_version": 1,
            "records": [
                {"kind": "event", "entity_id": str(world.login.id)},
                {"kind": "event", "entity_id": str(world.forward.id)},
                {"kind": "story", "entity_id": str(world.story.id)},
                {"kind": "asset", "entity_id": str(world.asset.id)},
            ],
        },
        headers=unsafe(manager),
    )
    assert added.status_code == 200, added.text
    after = added.json()
    assert (len(after["events"]), len(after["stories"]), after["version"]) == (2, 1, 2)
    assert [r["title"] for r in after["relationships"]] == ["Mail server"]
    again = manager.post(
        path,
        json={
            "expected_version": 2,
            "records": [{"kind": "asset", "entity_id": str(world.asset.id)}],
        },
        headers=unsafe(manager),
    ).json()
    assert len(again["relationships"]) == 1
    events_only = manager.post(
        path,
        json={
            "expected_version": 3,
            "records": [{"kind": "event", "entity_id": str(world.forward.id)}],
        },
        headers=unsafe(manager),
    ).json()
    assert (len(events_only["events"]), events_only["version"]) == (2, 4)
    states = _states(world, incident["id"])
    assert [state["added"] for state in states[:3]] == [
        {"event": 0},
        {"relationship": 0},
        {"event": 1, "story": 1, "relationship": 1},
    ]
    stale = manager.post(
        path,
        json={
            "expected_version": 2,
            "records": [{"kind": "risk", "entity_id": str(world.risk.id)}],
        },
        headers=unsafe(manager),
    )
    assert stale.status_code == 409
    blind = world.client("incident.manage", "events.read")
    unreadable = blind.post(
        path,
        json={
            "expected_version": 4,
            "records": [{"kind": "risk", "entity_id": str(world.risk.id)}],
        },
        headers=unsafe(blind),
    )
    assert (unreadable.status_code, unreadable.json()["detail"]) == (
        404,
        "Related item not available",
    )


def test_deleting_a_story_or_event_removes_it_from_incidents(world):
    manager = world.client(*MANAGER)
    incident = world.create(
        manager, event_ids=[str(world.forward.id)], story_ids=[str(world.story.id)]
    )
    world.db.delete(world.db.get(Story, world.story.id))
    world.db.delete(world.db.get(Event, world.forward.id))
    world.db.commit()
    after = manager.get(f"/v1/incidents/{incident['id']}").json()
    assert (after["events"], after["stories"]) == ([], [])
    assert world.db.query(IncidentStory).count() == 0


# --- Records' own pages -----------------------------------------------------------


def test_each_record_lists_the_incidents_that_include_it(world):
    manager = world.client(*MANAGER)
    incident = world.create(
        manager,
        event_ids=[str(world.login.id)],
        story_ids=[str(world.story.id)],
        relationships=[
            {"target_type": kind, "target_id": str(record.id)}
            for kind, record in (
                ("document", world.document),
                ("asset", world.asset),
                ("risk", world.risk),
            )
        ],
        controls=["A.5.24"],
        clauses=["10.2"],
    )
    for kind, record in (
        ("event", world.login),
        ("story", world.story),
        ("document", world.document),
        ("asset", world.asset),
        ("risk", world.risk),
        ("control", world.access),
        ("clause", world.clause),
    ):
        listed = manager.get(f"/v1/incidents/related/{kind}/{record.id}")
        assert listed.status_code == 200, (kind, listed.text)
        body = listed.json()
        assert (body["kind"], _ids(body["items"]), body["can_manage"]) == (
            kind,
            [incident["id"]],
            True,
        )
    assert (
        manager.get(f"/v1/incidents/related/event/{world.forward.id}").json()["items"]
        == []
    )
    assert (
        manager.get(f"/v1/incidents/related/control/{world.response.id}").json()[
            "items"
        ]
        == []
    )


def test_a_record_page_never_confirms_a_record_its_reader_cannot_see(world):
    manager = world.client(*MANAGER)
    world.create(manager, event_ids=[str(world.login.id)])
    reader = world.client("incident.read")
    for kind, record_id in (
        ("event", world.login.id),
        ("story", world.story.id),
        ("risk", world.risk.id),
        ("control", uuid.uuid4()),
        ("clause", uuid.uuid4()),
        ("event", "not-a-uuid"),
    ):
        refused = reader.get(f"/v1/incidents/related/{kind}/{record_id}")
        assert refused.status_code == 404, (kind, refused.text)
    unknown = reader.get(f"/v1/incidents/related/vendor/{uuid.uuid4()}")
    assert (unknown.status_code, unknown.json()["detail"]) == (
        400,
        "Unknown record kind",
    )
    # Someone named on no incident sees an empty list for a record they read.
    outsider = world.client("events.read")
    listed = outsider.get(f"/v1/incidents/related/event/{world.login.id}").json()
    assert (listed["items"], listed["can_manage"]) == ([], False)


def test_managers_choose_records_they_can_read(world):
    manager = world.client(*MANAGER)
    stories = manager.get("/v1/incidents/choices/story?q=phish").json()["items"]
    assert _ids(stories) == [str(world.story.id)]
    assert manager.get("/v1/incidents/choices/story").json()["items"]
    documents = manager.get("/v1/incidents/choices/document?q=response").json()
    assert [d["title"] for d in documents["items"]] == ["Incident response plan"]
    unknown = manager.get("/v1/incidents/choices/event")
    assert (unknown.status_code, unknown.json()["detail"]) == (
        400,
        "Unknown record kind",
    )
    no_stories = world.client("incident.manage")
    refused = no_stories.get("/v1/incidents/choices/story")
    assert (refused.status_code, refused.json()["detail"]) == (
        403,
        "stories.read permission required",
    )
    meta = manager.get("/v1/incidents/meta").json()
    assert [s["code"] for s in meta["statuses"]] == [
        "new",
        "in_progress",
        "pending_review",
        "waiting",
        "resolved",
    ]
    assert [r["code"] for r in meta["roles"]] == ["coordinator", "sme", "other"]
    assert meta["link_types"] == ["document", "asset", "risk"]
    assert manager.account.username in [u["username"] for u in meta["users"]]
    assert all(set(u) == {"id", "username"} for u in meta["users"])


# --- History and evidence ---------------------------------------------------------


def test_the_changelog_counts_records_without_naming_them(world):
    manager = world.client(*MANAGER)
    incident = world.create(
        manager,
        event_ids=[str(world.login.id)],
        relationships=[{"target_type": "risk", "target_id": str(world.risk.id)}],
        controls=["A.5.24"],
        links=[{"url": "https://status.example/1"}],
    )
    same = world.patch(
        manager,
        incident,
        relationships=[{"target_type": "risk", "target_id": str(world.risk.id)}],
    ).json()
    world.patch(manager, same, event_ids=[], relationships=[], story_ids=[])
    log = manager.get(f"/v1/incidents/{incident['id']}/changelog").json()["items"]
    assert [entry["action"] for entry in log] == ["updated", "updated", "created"]
    assert all(entry["entity_title"] == "Mailbox compromise" for entry in log)
    states = _states(world, incident["id"])
    assert "changed" not in states[1]
    created = states[2]
    assert (created["events"], created["relationships"]) == (1, 1)
    assert created["controls"] == ["A.5.24"]
    assert created["links"] == ["https://status.example/1"]
    assert states[0]["changed"] == ["events", "relationships"]
    text = str(states) + str(log)
    assert "Account takeover" not in text and "Sign-in from" not in text


def test_evidence_retention_and_diary_cleanup_keep_incident_events(world):
    from app.services.isms.link_diary import remove_entity_link_diary

    manager = world.client(*MANAGER)
    assert not is_referenced(world.db, world.login.id)
    world.create(manager, event_ids=[str(world.login.id), str(world.diary.id)])
    assert is_referenced(world.db, world.login.id)
    remove_entity_link_diary(world.db, "document", world.document.id)
    world.db.commit()
    assert world.db.get(Event, world.diary.id) is not None


def test_the_service_refuses_writes_without_manage(world):
    reader = world.keen.user("incident.read")
    with pytest.raises(DomainError) as refused:
        service.create_incident(
            payload=service.IncidentPayload(title="x"),
            framework=FW,
            user=reader,
            db=world.db,
            context=None,
        )
    assert refused.value.status_code == 403
    assert world.db.query(IncidentPerson).count() == 0
