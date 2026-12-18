"""Stories through the assembled application.

A story holds events, risks, ISMS records and notes with a timeline and a flow
chart. Three permissions govern it: stories.read views stories,
stories.manage creates and edits its holder's own stories, stories.admin edits
any story. Every item is shown only to readers who can read the referenced
record themselves, and adding an item needs that same access.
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
    IsmsDocument,
    IsmsEffectivenessMeasure,
    IsmsMeeting,
    IsmsPerson,
    IsmsSwot,
    IsmsVendor,
    Mapping,
    Risk,
    RiskAsset,
    RiskAssetSubcategory,
    RiskCategory,
    Story,
    StoryItem,
    StoryLink,
)
from app.security.diary_visibility import LINK_ENTRY_SYSTEM, link_entry_external_id
from app.services import stories as service
from mosp.services import features

# Imported fixture: the assembled application with an in-memory session store.
from tests.test_assembled_authority_regressions import keen, unsafe  # noqa: F401

FW = "fw-stories"


@pytest.fixture
def world(keen):  # noqa: F811 - fixture imported above
    db = keen.db
    db.add_all([Framework(slug=FW), Framework(slug="fw-other")])
    access = ControlItem(framework_slug=FW, ref="A.5.15", type="annex_control")
    backup = ControlItem(framework_slug=FW, ref="A.8.13", type="annex_control")
    elsewhere = ControlItem(
        framework_slug="fw-other", ref="CC6.1", type="annex_control"
    )
    db.add_all([access, backup, elsewhere])
    category = RiskCategory(name="Data")
    db.add(category)
    db.flush()
    subcategory = RiskAssetSubcategory(name="Databases", category_id=category.id)
    db.add(subcategory)
    db.flush()
    asset = RiskAsset(
        name="Payroll database", category_id=category.id, subcategory_id=subcategory.id
    )
    db.add(asset)
    db.flush()
    risk = Risk(asset_id=asset.id, threat_summary="Unauthorised export")
    document = IsmsDocument(title="Access control policy", document_type="policy")
    login = Event(
        source="cloud-logs",
        summary="Root account sign-in",
        timestamp=datetime(2026, 5, 1, 9, 30),
        external_id=uuid.uuid4().hex,
        raw_pointer={},
        normalized_payload={},
    )
    export = Event(
        source="cloud-logs",
        summary="Bulk export started",
        timestamp=datetime(2026, 5, 1, 9, 45),
        external_id=uuid.uuid4().hex,
        raw_pointer={},
        normalized_payload={},
    )
    db.add_all([risk, document, login, export])
    db.flush()
    # An automatic ISMS link entry in the diary is visible to ISMS readers only.
    diary = Event(
        source="diary",
        system=LINK_ENTRY_SYSTEM,
        summary="Policy linked to A.5.15",
        timestamp=datetime(2026, 5, 1, 10, 0),
        external_id=link_entry_external_id("document", document.id),
        raw_pointer={},
        normalized_payload={},
    )
    db.add(diary)
    db.flush()
    db.add_all(
        [
            Mapping(event_id=login.id, control_item_id=access.id, method="manual"),
            Mapping(event_id=export.id, control_item_id=backup.id, method="manual"),
            Mapping(event_id=export.id, control_item_id=access.id, method="manual"),
            Mapping(event_id=export.id, control_item_id=elsewhere.id, method="manual"),
        ]
    )
    db.commit()

    def client(*codes, role="normal"):
        return keen.client(keen.user(*codes, role=role))

    def create(client, **overrides):
        payload = {"title": "Payroll export incident", **overrides}
        response = client.post(
            f"/v1/stories?framework={FW}", json=payload, headers=unsafe(client)
        )
        assert response.status_code == 200, response.text
        return response.json()

    def item(kind, entity=None, **fields):
        return {"kind": kind, "entity_id": str(entity.id) if entity else None, **fields}

    return SimpleNamespace(
        keen=keen,
        db=db,
        client=client,
        create=create,
        item=item,
        risk=risk,
        document=document,
        login=login,
        export=export,
        diary=diary,
        access=access,
        backup=backup,
    )


def _items(story):
    return {(i["kind"], i["title"]): i for i in story["items"]}


# --- Permissions ----------------------------------------------------------------


def test_reading_and_writing_follow_the_three_permissions(world):
    nobody = world.client()
    reader = world.client("stories.read")
    author = world.client("stories.manage", "events.read")
    other_author = world.client("stories.manage")
    admin = world.client("stories.admin")

    refused_2 = nobody.get("/v1/stories")
    assert (refused_2.status_code, refused_2.json()) == (
        403,
        {"detail": "stories.read permission required"},
    )
    assert reader.get("/v1/stories").status_code == 200
    refused = reader.post("/v1/stories", json={"title": "No"}, headers=unsafe(reader))
    assert (refused.status_code, refused.json()) == (
        403,
        {"detail": "stories.manage permission required"},
    )

    story = world.create(author, items=[world.item("event", world.login)])
    assert story["can_edit"] is True and story["item_count"] == 1
    assert reader.get(f"/v1/stories/{story['id']}").json()["can_edit"] is False
    refused_2 = nobody.get(f"/v1/stories/{story['id']}")
    assert (refused_2.status_code, refused_2.json()) == (
        403,
        {"detail": "stories.read permission required"},
    )

    rename = {"title": "Renamed", "expected_version": story["version"]}
    refused = other_author.patch(
        f"/v1/stories/{story['id']}", json=rename, headers=unsafe(other_author)
    )
    assert (refused.status_code, refused.json()) == (
        403,
        {
            "detail": "You can edit the stories you created; stories.admin covers every story"
        },
    )
    refused_2 = other_author.delete(
        f"/v1/stories/{story['id']}?expected_version={story['version']}",
        headers=unsafe(other_author),
    )
    assert (refused_2.status_code, refused_2.json()) == (
        403,
        {
            "detail": "You can edit the stories you created; stories.admin covers every story"
        },
    )
    renamed = admin.patch(
        f"/v1/stories/{story['id']}", json=rename, headers=unsafe(admin)
    )
    assert renamed.status_code == 200, renamed.text
    assert (renamed.json()["title"], renamed.json()["version"]) == ("Renamed", 2)
    # The author's own next save carries a stale version.
    stale = author.patch(
        f"/v1/stories/{story['id']}", json=rename, headers=unsafe(author)
    )
    assert (stale.status_code, stale.json()) == (
        409,
        {"detail": "This story changed. Reload before saving."},
    )
    listed = admin.get("/v1/stories").json()["items"]
    assert [(s["title"], s["item_count"], s["can_edit"]) for s in listed] == [
        ("Renamed", 1, True)
    ]
    assert (
        admin.delete(
            f"/v1/stories/{story['id']}?expected_version=2", headers=unsafe(admin)
        ).status_code
        == 200
    )
    refused_2 = reader.get(f"/v1/stories/{story['id']}")
    assert (refused_2.status_code, refused_2.json()) == (
        404,
        {"detail": "Story not found"},
    )


def test_me_reports_story_permissions_and_the_feature(world):
    manager = world.client("stories.manage")
    flags = manager.get("/v1/me").json()
    assert (
        flags["can_view_stories"],
        flags["can_manage_stories"],
        flags["can_admin_stories"],
    ) == (True, True, False)
    reader = world.client("stories.read").get("/v1/me").json()
    assert (reader["can_view_stories"], reader["can_manage_stories"]) == (True, False)
    features.update(world.db, world.keen.user(role="admin"), 0, {"stories": False})
    assert manager.get("/v1/me").json()["can_view_stories"] is False
    refused = manager.get("/v1/stories")
    assert (refused.status_code, refused.json()) == (
        404,
        {"detail": "This feature is disabled by an administrator."},
    )


# --- Item visibility ------------------------------------------------------------


def test_each_item_is_shown_only_to_readers_of_its_record(world):
    author = world.client("stories.manage", "events.read", "risk.read", "isms.read")
    story = world.create(
        author,
        items=[
            world.item("event", world.login, note="Where it started"),
            world.item("event", world.diary),
            world.item("risk", world.risk, label="The risk this realised"),
            world.item("document", world.document),
            world.item("note", label="Containment", note="Keys rotated"),
        ],
    )
    assert [i["kind"] for i in story["items"]] == [
        "event",
        "event",
        "risk",
        "document",
        "note",
    ]
    assert all(i["withheld"] is False for i in story["items"])
    assert story["items"][0]["controls"] == [
        {"id": str(world.access.id), "ref": "A.5.15", "title": None}
    ]
    assert story["items"][2]["url"] == f"/risk.html?id={world.risk.id}"
    assert story["items"][3]["title"] == "Access control policy"

    evidence_only = world.client("stories.read", "events.read")
    seen = evidence_only.get(f"/v1/stories/{story['id']}?framework={FW}").json()
    by_kind = {(i["kind"], i["withheld"]): i for i in seen["items"]}
    assert set(by_kind) == {
        ("event", False),
        ("event", True),
        ("risk", True),
        ("document", True),
        ("note", False),
    }
    withheld = by_kind[("risk", True)]
    assert (
        withheld["entity_id"],
        withheld["label"],
        withheld["note"],
        withheld["url"],
        withheld["occurred_at"],
        withheld["title"],
    ) == (None, "", "", None, None, "Risk you cannot view")
    assert "unauthorised" not in str(seen).lower()  # no risk text leaks
    assert by_kind[("note", False)]["note"] == "Keys rotated"
    assert seen["controls"] == [
        {"id": str(world.access.id), "ref": "A.5.15", "title": None}
    ]

    # A reader without evidence access sees no event at all, by placeholder.
    isms_only = world.client("stories.read", "isms.read")
    seen = isms_only.get(f"/v1/stories/{story['id']}?framework={FW}").json()
    assert [(i["kind"], i["withheld"]) for i in seen["items"]] == [
        ("event", True),
        ("event", True),
        ("risk", True),
        ("document", False),
        ("note", False),
    ]
    assert seen["controls"] == []


def test_controls_follow_the_requested_framework(world):
    author = world.client("stories.manage", "events.read")
    story = world.create(author, items=[world.item("event", world.export)])
    assert [c["ref"] for c in story["controls"]] == ["A.5.15", "A.8.13"]
    other = author.get(f"/v1/stories/{story['id']}?framework=fw-other").json()
    assert [c["ref"] for c in other["controls"]] == ["CC6.1"]
    assert other["items"][0]["controls"][0]["ref"] == "CC6.1"


# --- Adding items ---------------------------------------------------------------


def test_adding_an_item_needs_read_access_to_its_record(world):
    author = world.client("stories.manage")
    story = world.create(author)

    def add(client, *items, status=200):
        response = client.post(
            f"/v1/stories/{story['id']}/items",
            json={"items": list(items), "expected_version": story["version"]},
            headers=unsafe(client),
        )
        assert response.status_code == status, response.text
        return response.json()

    refused = add(author, world.item("event", world.login), status=403)
    assert refused["detail"] == "events.read permission required"
    assert add(author, world.item("risk", world.risk), status=404)["detail"] == (
        "Related item not available"
    )
    assert add(author, world.item("document", world.document), status=404) == {
        "detail": "Related item not available"
    }
    missing = add(
        author, world.item("note", label="x", entity_id=str(uuid.uuid4())), status=400
    )
    assert missing["detail"] == "A note has no record"
    assert add(author, world.item("note"), status=400)["detail"] == (
        "A note needs a label or text"
    )
    assert add(author, {"kind": "risk"}, status=400)["detail"] == (
        "Risk items need a record"
    )
    # Nothing above changed the story.
    assert author.get(f"/v1/stories/{story['id']}").json()["version"] == 1

    # The author's own permissions are what count, not the story creator's.
    reader = world.client("stories.read", "events.read")
    assert add(reader, world.item("event", world.login), status=403) == {
        "detail": "stories.manage permission required"
    }

    able = world.client("stories.admin", "events.read", "risk.read")
    saved = add(able, world.item("event", world.login), world.item("risk", world.risk))
    assert [i["kind"] for i in saved["items"]] == ["event", "risk"]
    assert saved["version"] == 2


def test_disabled_features_withhold_items_and_refuse_additions(world):
    author = world.client("stories.manage", "events.read", "risk.read")
    story = world.create(
        author, items=[world.item("event", world.login), world.item("risk", world.risk)]
    )
    admin = world.keen.user(role="admin")
    features.update(world.db, admin, 0, {"risk_cia": False})
    seen = author.get(f"/v1/stories/{story['id']}").json()
    assert [(i["kind"], i["withheld"]) for i in seen["items"]] == [
        ("event", False),
        ("risk", True),
    ]
    features.update(world.db, admin, 1, {"evidence": False})
    seen = author.get(f"/v1/stories/{story['id']}").json()
    assert [i["withheld"] for i in seen["items"]] == [True, True]
    assert seen["controls"] == []
    without_events = author.post(
        f"/v1/stories/{story['id']}/items",
        json={"items": [world.item("event", world.export)], "expected_version": 1},
        headers=unsafe(author),
    )
    assert (without_events.status_code, without_events.json()) == (
        404,
        {"detail": "This feature is disabled by an administrator."},
    )
    features.update(world.db, admin, 2, {"evidence": True})
    refused = author.post(
        f"/v1/stories/{story['id']}/items",
        json={"items": [world.item("risk", world.risk)], "expected_version": 1},
        headers=unsafe(author),
    )
    assert refused.status_code == 404
    assert refused.json()["detail"] == "Related feature is disabled"


def test_duplicate_records_are_kept_once_and_the_story_is_bounded(world, monkeypatch):
    author = world.client("stories.manage", "events.read")
    story = world.create(
        author,
        items=[
            world.item("event", world.login),
            world.item("event", world.login, note="again"),
            world.item("note", label="one"),
            world.item("note", label="one"),
        ],
    )
    # Records appear once; notes are free text and may repeat.
    assert [i["kind"] for i in story["items"]] == ["event", "note", "note"]
    assert story["items"][0]["note"] == ""
    assert [(i["x"], i["y"]) for i in story["items"]] == [
        (40, 40),
        (280, 40),
        (520, 40),
    ]
    monkeypatch.setattr(service, "MAX_ITEMS", 4)
    response = author.post(
        f"/v1/stories/{story['id']}/items",
        json={
            "items": [world.item("event", world.export), world.item("note", label="n")],
            "expected_version": story["version"],
        },
        headers=unsafe(author),
    )
    assert response.status_code == 400
    assert response.json()["detail"] == (
        "Too many items for this story: it holds up to 4, and has room for 1 "
        "more. Choose fewer events or a shorter range."
    )
    assert author.get(f"/v1/stories/{story['id']}").json()["item_count"] == 3


def test_a_request_with_more_items_than_a_story_holds_says_so(world):
    author = world.client("stories.manage", "events.read")
    notes = [world.item("note", label=f"n{n}") for n in range(service.MAX_ITEMS + 1)]
    response = author.post(
        f"/v1/stories?framework={FW}",
        json={"title": "Spike", "items": notes},
        headers=unsafe(author),
    )
    assert response.status_code == 422
    (problem,) = response.json()["detail"]
    assert problem["msg"] == (
        "Too many items for one story: it holds up to 200, and this request has "
        "201. Choose fewer events or a shorter range."
    )
    assert world.db.query(Story).count() == 0


def test_timeline_order_uses_the_event_time_unless_the_author_sets_one(world):
    author = world.client("stories.manage", "events.read")
    story = world.create(
        author,
        items=[
            world.item("note", label="Decision", occurred_at="2026-05-01T09:40:00Z"),
            world.item("event", world.login),
        ],
    )
    note, login = story["items"]
    assert note["occurred_at"] == "2026-05-01T09:40:00"
    assert login["occurred_at"] == "2026-05-01T09:30:00"
    changed = author.patch(
        f"/v1/stories/{story['id']}/items/{login['id']}",
        json={
            "occurred_at": "2026-05-01T11:00:00+02:00",
            "label": "Attacker signs in",
            "expected_version": story["version"],
        },
        headers=unsafe(author),
    )
    assert changed.status_code == 200, changed.text
    login = changed.json()["items"][1]
    assert (login["occurred_at"], login["label"]) == (
        "2026-05-01T09:00:00",
        "Attacker signs in",
    )
    cleared = author.patch(
        f"/v1/stories/{story['id']}/items/{login['id']}",
        json={"clear_occurred_at": True, "expected_version": 2},
        headers=unsafe(author),
    )
    assert cleared.json()["items"][1]["occurred_at"] == "2026-05-01T09:30:00"
    emptied = author.patch(
        f"/v1/stories/{story['id']}/items/{note['id']}",
        json={"label": "", "expected_version": 3},
        headers=unsafe(author),
    )
    assert (emptied.status_code, emptied.json()) == (
        400,
        {"detail": "A note needs a label or text"},
    )
    unknown = author.patch(
        f"/v1/stories/{story['id']}/items/{uuid.uuid4()}",
        json={"label": "x", "expected_version": 3},
        headers=unsafe(author),
    )
    assert (unknown.status_code, unknown.json()) == (
        404,
        {"detail": "Story item not found"},
    )


# --- Layout -----------------------------------------------------------------------


def test_layout_names_only_the_story_own_items(world):
    author = world.client("stories.manage", "events.read")
    story = world.create(
        author,
        items=[
            world.item("event", world.login),
            world.item("event", world.export),
            world.item("note", label="Impact"),
        ],
    )
    other = world.create(author, items=[world.item("note", label="elsewhere")])
    a, b, c = (i["id"] for i in story["items"])
    foreign = other["items"][0]["id"]

    def layout(body, status=200, version=None):
        response = author.put(
            f"/v1/stories/{story['id']}/layout",
            json={**body, "expected_version": version or story["version"]},
            headers=unsafe(author),
        )
        assert response.status_code == status, response.text
        return response.json()

    assert layout({"positions": [{"item_id": foreign, "x": 1, "y": 1}]}, 400) == {
        "detail": "Position refers to an item outside this story"
    }
    assert layout({"links": [{"from_item_id": a, "to_item_id": foreign}]}, 400) == {
        "detail": "Link refers to an item outside this story"
    }
    assert layout({"links": [{"from_item_id": a, "to_item_id": a}]}, 400) == {
        "detail": "A link joins two different items"
    }
    assert layout(
        {
            "links": [
                {"from_item_id": a, "to_item_id": b},
                {"from_item_id": a, "to_item_id": b, "label": "twice"},
            ]
        },
        400,
    ) == {"detail": "Links between the same items are listed once"}
    assert layout({"positions": [{"item_id": a, "x": 1.5, "y": 1}]}, 422) == {
        "detail": [
            {
                "type": "int_type",
                "loc": ["body", "positions", 0, "x"],
                "msg": "Input should be a valid integer",
            }
        ]
    }
    assert layout({"positions": [{"item_id": a, "x": 30000, "y": 1}]}, 422) == {
        "detail": [
            {
                "type": "less_than_equal",
                "loc": ["body", "positions", 0, "x"],
                "msg": "Input should be less than or equal to 20000",
            }
        ]
    }
    assert layout({}, 409, version=99) == {
        "detail": "This story changed. Reload before saving."
    }

    saved = layout(
        {
            "positions": [
                {"item_id": a, "x": 10, "y": 20},
                {"item_id": c, "x": 5, "y": 5},
            ],
            "links": [
                {"from_item_id": a, "to_item_id": b, "label": "then"},
                {"from_item_id": b, "to_item_id": c},
            ],
        }
    )
    assert [(i["x"], i["y"]) for i in saved["items"]] == [(10, 20), (280, 40), (5, 5)]
    assert [
        (link["from_item_id"], link["to_item_id"], link["label"])
        for link in saved["links"]
    ] == [
        (a, b, "then"),
        (b, c, ""),
    ]
    # Saving again replaces the links wholesale.
    again = layout(
        {"links": [{"from_item_id": c, "to_item_id": a}]}, version=saved["version"]
    )
    assert [(link["from_item_id"], link["to_item_id"]) for link in again["links"]] == [
        (c, a)
    ]
    # Removing an item removes the links that touch it.
    removed = author.delete(
        f"/v1/stories/{story['id']}/items/{c}?expected_version={again['version']}",
        headers=unsafe(author),
    )
    assert removed.status_code == 200, removed.text
    assert removed.json()["links"] == []
    assert [i["id"] for i in removed.json()["items"]] == [a, b]
    assert world.db.query(StoryLink).count() == 0
    assert world.db.query(StoryItem).filter_by(id=uuid.UUID(c)).first() is None


# --- Comments -------------------------------------------------------------------


def test_a_story_title_is_one_line_within_its_limit(world):
    author = world.client("stories.manage")
    refused = author.post(
        f"/v1/stories?framework={FW}", json={"title": "  \n "}, headers=unsafe(author)
    )
    assert (refused.status_code, refused.json()) == (
        400,
        {"detail": "title is required"},
    )
    folded = world.create(author, title="  Payroll\n  export  ")
    assert folded["title"] == "Payroll export"


def test_story_comments_are_shared_comment_threads_that_leave_the_story_alone(world):
    author = world.client("stories.manage")
    story = world.create(author)
    sid = story["id"]
    reader = world.client("stories.read", "comment.create")
    # The story's own comment routes are gone: a read finds nothing and a
    # write meets the default refusal for unlisted writes.
    gone = reader.get(f"/v1/stories/{sid}/comments")
    assert gone.status_code in (404, 405), gone.text
    refused = reader.post(
        f"/v1/stories/{sid}/comments", json={"body": "x"}, headers=unsafe(reader)
    )
    assert (refused.status_code, refused.json()) == (
        403,
        {"detail": "Read-only users cannot perform write actions"},
    )
    posted = reader.post(
        f"/v1/comments/entities/story/{sid}",
        json={"body": "Looks complete."},
        headers=unsafe(reader),
    )
    assert posted.status_code == 200, posted.text
    # A comment changes neither the story's version nor its history.
    detail = reader.get(f"/v1/stories/{sid}").json()
    assert detail["version"] == 1 and "comment_count" not in detail
    log = reader.get(f"/v1/stories/{sid}/changelog").json()["items"]
    assert [entry["action"] for entry in log] == ["created"]


# --- Other features -------------------------------------------------------------


def test_sampling_a_story_into_an_audit_needs_story_read_access(world):
    author = world.client("stories.manage", "events.read")
    story = world.create(
        author,
        summary="An export after a root sign-in",
        items=[world.item("event", world.login), world.item("event", world.export)],
    )
    auditor = world.client("audits.admin", "events.read")
    created = auditor.post(
        "/v1/audits",
        json={"title": "Q2", "framework_slug": FW},
        headers=unsafe(auditor),
    )
    assert created.status_code == 200, created.text
    audit_id = created.json()["id"]
    target = {"entity_type": "story", "entity_id": story["id"]}
    refused = auditor.post(
        f"/v1/audits/{audit_id}/evidence", json=target, headers=unsafe(auditor)
    )
    assert refused.status_code == 403
    assert refused.json()["detail"] == "Read access to the sampled source is required"

    reader = world.client("audits.admin", "events.read", "stories.read")
    sampled = reader.post(
        f"/v1/audits/{audit_id}/evidence", json=target, headers=unsafe(reader)
    )
    assert sampled.status_code == 200, sampled.text
    sample = sampled.json()
    assert sample["title"] == "Story: Payroll export incident"
    assert sample["evidence_url"] == f"/story.html?id={story['id']}&framework={FW}"
    entity = sample["entity"]
    assert entity["subtitle"] == "An export after a root sign-in"
    assert [c["ref"] for c in entity["controls"]] == ["A.5.15", "A.8.13"]

    admin = world.client("stories.admin")
    admin.delete(f"/v1/stories/{story['id']}?expected_version=1", headers=unsafe(admin))
    (sample,) = reader.get(f"/v1/audits/{audit_id}").json()["evidence"]
    assert sample["entity"]["missing"] is True


def test_comments_target_stories_readers_can_see(world):
    author = world.client("stories.manage")
    story = world.create(author)
    asker = world.client("stories.read", "comment.create")
    path = f"/v1/comments/entities/story/{story['id']}"
    posted = asker.post(
        path, json={"body": "Why was the export allowed?"}, headers=unsafe(asker)
    )
    assert posted.status_code == 200, posted.text
    (thread,) = asker.get(path).json()["threads"]
    (listed,) = asker.get("/v1/comments", params={"view": "mine"}).json()["items"]
    assert listed["target_label"] == "Story: open - Payroll export incident"
    assert listed["target_url"] == (
        f"/story.html?id={story['id']}&tab=comments&thread={thread['id']}"
    )
    not_found = (404, {"detail": "Record not found"})
    stranger = world.client("comment.create")
    refused = stranger.get(path)
    assert (refused.status_code, refused.json()) == not_found
    refused = stranger.post(path, json={"body": "x"}, headers=unsafe(stranger))
    assert (refused.status_code, refused.json()) == not_found
    unknown = asker.get(f"/v1/comments/entities/story/{uuid.uuid4()}")
    assert (unknown.status_code, unknown.json()) == not_found


def test_changes_are_recorded_in_the_story_changelog(world):
    author = world.client("stories.manage", "events.read")
    story = world.create(author, items=[world.item("event", world.login)])
    sid = story["id"]
    author.put(
        f"/v1/stories/{sid}/layout",
        json={"positions": [], "links": [], "expected_version": 1},
        headers=unsafe(author),
    )
    author.patch(
        f"/v1/stories/{sid}",
        json={"status": "closed", "expected_version": 2},
        headers=unsafe(author),
    )
    log = author.get(f"/v1/stories/{sid}/changelog").json()["items"]
    assert [e["action"] for e in log] == [
        "updated",
        "layout_saved",
        "created",
    ]
    assert all(e["entity_title"] == "Payroll export incident" for e in log)
    assert log[0]["summary"] == "Updated Status, Version"
    assert log[0]["changes"] == [
        {"after": "closed", "field": "status", "label": "Status", "before": "open"},
        {"after": 3, "field": "version", "label": "Version", "before": 2},
    ]
    refused = world.client().get(f"/v1/stories/{sid}/changelog")
    assert (refused.status_code, refused.json()) == (
        403,
        {"detail": "stories.read permission required"},
    )
    author.delete(f"/v1/stories/{sid}?expected_version=3", headers=unsafe(author))
    deleted = world.db.query(EntityChangelog).filter_by(action="deleted").one()
    assert deleted.entity_type == "story" and deleted.entity_id == uuid.UUID(sid)
    assert world.db.query(Story).count() == 0


def test_choices_list_readable_records_for_authors(world):
    author = world.client("stories.manage")
    refused = author.get("/v1/stories/choices/event")
    assert (refused.status_code, refused.json()) == (
        400,
        {"detail": "Unknown story item kind"},
    )
    assert author.get("/v1/stories/choices/document").json()["items"] == []
    refused = world.client("stories.read").get("/v1/stories/choices/document")
    assert (refused.status_code, refused.json()) == (
        403,
        {"detail": "stories.manage permission required"},
    )
    isms_author = world.client("stories.manage", "isms.read")
    found = isms_author.get("/v1/stories/choices/document?q=access").json()["items"]
    assert [(i["title"], i["url"]) for i in found] == [
        ("Access control policy", f"/isms-document.html?id={world.document.id}")
    ]
    assert isms_author.get("/v1/stories/choices/document?q=zzz").json()["items"] == []


@pytest.fixture
def records(world):
    """A SWOT item, a person, a vendor, a measure and meeting minutes."""
    db = world.db
    rows = SimpleNamespace(
        swot=IsmsSwot(title="Single backup region", kind="weakness"),
        person=IsmsPerson(name="Riley Example", position="On-call engineer"),
        vendor=IsmsVendor(name="Example Hosting"),
        measure=IsmsEffectivenessMeasure(
            framework_slug=FW, summary="Restore tests pass", metric_key="restores"
        ),
        meeting=IsmsMeeting(title="Incident review", date=datetime(2026, 5, 3).date()),
    )
    db.add_all(vars(rows).values())
    db.commit()
    return rows


NEW_KINDS = (
    ("swot", "swot", "SWOT item", "Single backup region", "/swot.html?id={}"),
    (
        "person",
        "person",
        "Person",
        "Riley Example",
        "/person.html?id={}",
    ),
    (
        "vendor",
        "vendor",
        "Vendor / 3rd party",
        "Example Hosting",
        "/vendor.html?id={}",
    ),
    (
        "effectiveness_measure",
        "measure",
        "Effectiveness measure",
        "Restore tests pass",
        "/isms-effectiveness-measure.html?id={}",
    ),
    (
        "meeting",
        "meeting",
        "Meeting minutes",
        "Incident review",
        "/isms-meeting.html?id={}",
    ),
)


def test_stories_include_swot_items_people_vendors_measures_and_minutes(world, records):
    author = world.client("stories.manage", "isms.read")
    story = world.create(
        author,
        items=[
            world.item(kind, getattr(records, attr)) for kind, attr, *_ in NEW_KINDS
        ],
    )
    assert [
        (i["kind"], i["kind_label"], i["title"], i["url"], i["withheld"])
        for i in story["items"]
    ] == [
        (kind, label, title, url.format(getattr(records, attr).id), False)
        for kind, attr, label, title, url in NEW_KINDS
    ]

    # Each needs ISMS read access, like the records' own pages.
    seen = world.client("stories.read").get(f"/v1/stories/{story['id']}").json()
    assert [(i["title"], i["entity_id"]) for i in seen["items"]] == [
        (f"{label} you cannot view", None) for _, _, label, _, _ in NEW_KINDS
    ]
    assert "Riley" not in str(seen) and "Hosting" not in str(seen)
    unable = world.client("stories.manage")
    blank = world.create(unable)
    for kind, attr, *_ in NEW_KINDS:
        refused = unable.post(
            f"/v1/stories/{blank['id']}/items",
            json={
                "items": [world.item(kind, getattr(records, attr))],
                "expected_version": 1,
            },
            headers=unsafe(unable),
        )
        assert refused.status_code == 404, kind
        assert refused.json()["detail"] == "Related item not available"

    # Authors find them by name or title.
    for kind, attr, _, title, url in NEW_KINDS:
        found = author.get(
            f"/v1/stories/choices/{kind}?q={title.split()[0].lower()}"
        ).json()["items"]
        assert [(i["title"], i["url"]) for i in found] == [
            (title, url.format(getattr(records, attr).id))
        ], kind

    # A disabled feature withholds its records and refuses new ones.
    features.update(world.db, world.keen.user(role="admin"), 0, {"meetings": False})
    seen = author.get(f"/v1/stories/{story['id']}").json()
    assert [i["withheld"] for i in seen["items"]] == [False, False, False, False, True]
    own = world.create(author)
    refused = author.post(
        f"/v1/stories/{own['id']}/items",
        json={"items": [world.item("meeting", records.meeting)], "expected_version": 1},
        headers=unsafe(author),
    )
    assert refused.status_code == 404
    assert refused.json()["detail"] == "Related feature is disabled"


def test_a_record_page_lists_the_stories_that_include_it(world, records):
    author_user = world.keen.user("stories.manage", "isms.read", "events.read")
    author = world.keen.client(author_user)
    older = world.create(
        author,
        title="Backup failure",
        items=[world.item("swot", records.swot), world.item("event", world.login)],
    )
    newer = world.create(
        author,
        title="Restore test",
        items=[
            world.item("swot", records.swot),
            world.item("meeting", records.meeting),
        ],
    )
    world.create(author, title="Unrelated", items=[world.item("note", label="n")])

    def related(client, kind, entity_id, status=200):
        response = client.get(f"/v1/stories/related/{kind}/{entity_id}")
        assert response.status_code == status, response.text
        return response.json()

    listed = related(author, "swot", records.swot.id)
    assert (listed["kind"], listed["entity_id"]) == ("swot", str(records.swot.id))
    assert [
        (s["title"], s["item_count"], s["created_by"], s["can_edit"])
        for s in listed["items"]
    ] == [
        ("Restore test", 2, author_user.username, True),
        ("Backup failure", 2, author_user.username, True),
    ]
    assert [
        s["id"] for s in related(author, "meeting", records.meeting.id)["items"]
    ] == [newer["id"]]
    assert [s["id"] for s in related(author, "event", world.login.id)["items"]] == [
        older["id"]
    ]
    assert related(author, "vendor", records.vendor.id)["items"] == []
    # Another reader sees the same stories without the right to edit them.
    reader = world.client("stories.read", "isms.read")
    assert [
        s["can_edit"] for s in related(reader, "swot", records.swot.id)["items"]
    ] == [
        False,
        False,
    ]

    # The record itself must be readable, so the list confirms nothing more.
    assert related(world.client("stories.read"), "swot", records.swot.id, 404) == {
        "detail": "SWOT item not found"
    }
    assert related(world.client("stories.read"), "event", world.login.id, 404) == {
        "detail": "Event not found"
    }
    assert related(world.client("isms.read"), "swot", records.swot.id, 403) == {
        "detail": "stories.read permission required"
    }
    assert related(author, "note", uuid.uuid4(), 400)["detail"] == (
        "Unknown story item kind"
    )
    assert related(author, "books", uuid.uuid4(), 400) == {
        "detail": "Unknown story item kind"
    }
    assert related(author, "swot", "not-a-uuid", 404) == {
        "detail": "SWOT item not found"
    }
    assert related(author, "swot", uuid.uuid4(), 404) == {
        "detail": "SWOT item not found"
    }
    features.update(world.db, world.keen.user(role="admin"), 0, {"swot": False})
    assert related(author, "swot", records.swot.id, 404) == {
        "detail": "SWOT item not found"
    }


def test_swot_relationships_keep_their_own_record_types(world, records):
    reader = world.client("isms.read")
    assert reader.get("/v1/isms/swot-choices/document").status_code == 200
    for kind in ("swot", "effectiveness_measure", "meeting"):
        refused = reader.get(f"/v1/isms/swot-choices/{kind}")
        assert refused.status_code == 400, kind
        assert refused.json()["detail"] == "Unknown relationship type"


def test_list_filters_by_status_and_text(world):
    author = world.client("stories.manage")
    first = world.create(author, title="Phishing wave", summary="Mail campaign")
    second = world.create(author, title="Payroll export incident", status="closed")
    items = author.get("/v1/stories").json()["items"]
    assert [s["title"] for s in items] == [second["title"], first["title"]]
    assert [
        s["id"] for s in author.get("/v1/stories?status=closed").json()["items"]
    ] == [second["id"]]
    assert [s["id"] for s in author.get("/v1/stories?q=campaign").json()["items"]] == [
        first["id"]
    ]
    refused = author.get("/v1/stories?status=archived")
    assert (refused.status_code, refused.json()) == (400, {"detail": "Unknown status"})
    assert (
        author.get("/v1/stories?limit=1&offset=1").json()["items"][0]["id"]
        == first["id"]
    )


def test_the_service_checks_permissions_itself(world):
    """Callers outside the HTTP adapters meet the same gates."""
    from mosp.services.errors import DomainError

    author = world.keen.user("stories.manage")
    reader = world.keen.user("stories.read")
    nobody = world.keen.user()
    story = service.create_story(
        payload=service.StoryPayload(title="Service"),
        framework=FW,
        user=author,
        db=world.db,
        context=None,
    )
    for call, needed in (
        (lambda: service.list_stories(user=nobody, db=world.db), "stories.read"),
        (
            lambda: service.create_story(
                payload=service.StoryPayload(title="x"),
                framework=FW,
                user=reader,
                db=world.db,
                context=None,
            ),
            "stories.manage",
        ),
        (
            lambda: service.choices(kind="risk", q="", user=reader, db=world.db),
            "stories.manage",
        ),
        (
            lambda: service.related_stories(
                kind="event", entity_id=str(world.login.id), user=nobody, db=world.db
            ),
            "stories.read",
        ),
        (
            lambda: service.changelog(
                story_id=story["id"], limit=10, offset=0, user=nobody, db=world.db
            ),
            "stories.read",
        ),
        (
            lambda: service._editable_story(world.db, reader, story["id"]),
            "stories.manage",
        ),
    ):
        with pytest.raises(DomainError) as refused:
            call()
        assert (refused.value.status_code, refused.value.detail) == (
            403,
            f"{needed} permission required",
        )
        world.db.rollback()
    # A manager who did not create the story is told about ownership.
    with pytest.raises(
        DomainError,
        match="^You can edit the stories you created; stories.admin covers every story$",
    ):
        service._editable_story(
            world.db, world.keen.user("stories.manage"), story["id"]
        )
    world.db.rollback()


def test_story_edits_change_named_fields_and_keep_items_to_their_action(world):
    # A story edit updates the summary alone when that is all it names, and
    # items cannot be smuggled into a story edit.
    author = world.client("stories.manage", "events.read")
    story = world.create(
        author, summary="Before", items=[world.item("event", world.login)]
    )
    path = f"/v1/stories/{story['id']}"
    refused = author.patch(
        path,
        json={"items": [world.item("event", world.export)], "expected_version": 1},
        headers=unsafe(author),
    )
    assert (refused.status_code, refused.json()) == (
        400,
        {"detail": "Use the items action to add items to a story"},
    )
    changed = author.patch(
        path,
        json={"summary": "  After  ", "expected_version": 1},
        headers=unsafe(author),
    )
    assert changed.status_code == 200, changed.text
    assert (changed.json()["summary"], changed.json()["title"]) == (
        "After",
        story["title"],
    )
    assert len(changed.json()["items"]) == 1
    (item,) = changed.json()["items"]
    noted = author.patch(
        f"{path}/items/{item['id']}",
        json={"note": "  Reviewed by the on-call engineer  ", "expected_version": 2},
        headers=unsafe(author),
    )
    assert noted.status_code == 200, noted.text
    assert noted.json()["items"][0]["note"] == "Reviewed by the on-call engineer"
    assert noted.json()["items"][0]["label"] == item["label"]
    # An author-set time with an offset is stored in UTC.
    timed = author.patch(
        f"{path}/items/{item['id']}",
        json={"occurred_at": "2026-05-02T09:30:00+10:00", "expected_version": 3},
        headers=unsafe(author),
    )
    assert timed.status_code == 200, timed.text
    assert timed.json()["items"][0]["occurred_at"] == "2026-05-01T23:30:00"
    plain = author.patch(
        f"{path}/items/{item['id']}",
        json={"occurred_at": "2026-05-03T08:00:00", "expected_version": 4},
        headers=unsafe(author),
    )
    assert plain.json()["items"][0]["occurred_at"] == "2026-05-03T08:00:00"


def test_an_event_item_needs_an_existing_event(world):
    author = world.client("stories.manage", "events.read")
    story = world.create(author)
    missing = author.post(
        f"/v1/stories/{story['id']}/items",
        json={
            "items": [{"kind": "event", "entity_id": str(uuid.uuid4())}],
            "expected_version": 1,
        },
        headers=unsafe(author),
    )
    assert missing.status_code == 404
    assert missing.json()["detail"] == "Event not found"
    assert world.db.query(StoryItem).count() == 0


def test_the_author_helper_names_only_a_known_account(world):
    assert service._username(world.db, None) is None
    author = world.keen.user("stories.manage")
    assert service._username(world.db, author.id) == author.username


# --- Assigned controls and clauses ----------------------------------------------


@pytest.fixture
def clauses(world):
    from app.db.models import FrameworkClause

    context = FrameworkClause(framework_slug=FW, ref="4.2", title="Interested parties")
    planning = FrameworkClause(framework_slug=FW, ref="6.1", title="Risks")
    elsewhere = FrameworkClause(framework_slug="fw-other", ref="CC1", title="Control")
    world.db.add_all([context, planning, elsewhere])
    world.db.commit()
    return SimpleNamespace(context=context, planning=planning, elsewhere=elsewhere)


def _refs(story):
    return (
        [c["ref"] for c in story["linked_controls"]],
        [c["ref"] for c in story["linked_clauses"]],
    )


def test_an_author_assigns_controls_and_clauses_to_a_story(world, clauses):
    author = world.client("stories.manage", "events.read")
    # A control or clause is named by its id or its reference, in any case.
    story = world.create(
        author,
        controls=[str(world.backup.id), "a.5.15", "A.5.15"],
        clauses=["4.2"],
        items=[world.item("event", world.login)],
    )
    assert _refs(story) == (["A.5.15", "A.8.13"], ["4.2"])
    assert story["linked_controls"][0] == {
        "id": str(world.access.id),
        "ref": "A.5.15",
        "title": None,
    }
    assert story["linked_clauses"][0]["title"] == "Interested parties"
    # Controls the story's events map to stay a separate list.
    assert [c["ref"] for c in story["controls"]] == ["A.5.15"]

    def patch(client, version, expect=200, framework=FW, **fields):
        response = client.patch(
            f"/v1/stories/{story['id']}?framework={framework}",
            json={"expected_version": version, **fields},
            headers=unsafe(client),
        )
        assert response.status_code == expect, response.text
        return response.json()

    # A save that names neither list keeps both; a list replaces its own kind.
    kept = patch(author, 1, status="closed")
    assert _refs(kept) == (["A.5.15", "A.8.13"], ["4.2"])
    changed = patch(author, 2, controls=["A.8.13"])
    assert _refs(changed) == (["A.8.13"], ["4.2"])
    changed = patch(author, 3, clauses=["6.1", "4.2"], controls=[])
    assert _refs(changed) == ([], ["4.2", "6.1"])

    # Each framework keeps its own assignments.
    other = patch(author, 4, framework="fw-other", controls=["CC6.1"], clauses=["CC1"])
    assert _refs(other) == (["CC6.1"], ["CC1"])
    assert other["framework"] == "fw-other"
    here = author.get(f"/v1/stories/{story['id']}?framework={FW}").json()
    assert _refs(here) == ([], ["4.2", "6.1"])

    # A reference the framework lacks is refused, and nothing changes.
    for fields, detail in (
        ({"controls": ["A.8.13", "CC6.1"]}, "Unknown control: CC6.1"),
        ({"controls": ["A.8.13"], "clauses": ["CC1"]}, "Unknown clause: CC1"),
        ({"clauses": [str(uuid.uuid4())]}, None),
    ):
        refused = patch(author, 5, expect=400, **fields)
        if detail:
            assert refused == {"detail": detail}
    assert _refs(author.get(f"/v1/stories/{story['id']}?framework={FW}").json()) == (
        [],
        ["4.2", "6.1"],
    )
    assert author.get(f"/v1/stories/{story['id']}").json()["version"] == 5
    for fields, kind in (
        ({"controls": [""]}, "string_too_short"),
        ({"controls": ["x" * 129]}, "string_too_long"),
        ({"clauses": ["4.2"] * 201}, "too_long"),
        ({"controls": "A.8.13"}, "list_type"),
    ):
        refused = patch(author, 5, expect=422, **fields)
        assert refused["detail"][0]["type"] == kind, fields
    created = author.post(
        f"/v1/stories?framework={FW}",
        json={"title": "Refused", "controls": ["missing"]},
        headers=unsafe(author),
    )
    assert (created.status_code, created.json()) == (
        400,
        {"detail": "Unknown control: missing"},
    )
    assert world.db.query(Story).filter_by(title="Refused").count() == 0


def test_assigning_controls_follows_the_story_edit_rules(world, clauses):
    author = world.client("stories.manage")
    story = world.create(author, controls=["A.5.15"])
    path = f"/v1/stories/{story['id']}?framework={FW}"
    body = {"controls": ["A.8.13"], "clauses": ["4.2"], "expected_version": 1}
    for client, detail in (
        (world.client("stories.read"), "stories.manage permission required"),
        (
            world.client("stories.manage"),
            "You can edit the stories you created; stories.admin covers every story",
        ),
    ):
        refused = client.patch(path, json=body, headers=unsafe(client))
        assert (refused.status_code, refused.json()) == (403, {"detail": detail})
    refused = author.patch(path, json=body)
    assert (refused.status_code, refused.json()) == (
        403,
        {"detail": "CSRF token missing or invalid"},
    )
    refused = author.patch(
        path, json={**body, "expected_version": 7}, headers=unsafe(author)
    )
    assert refused.status_code == 409
    # Every reader of the story sees what its author assigned.
    reader = world.client("stories.read")
    assert _refs(reader.get(path).json()) == (["A.5.15"], [])
    admin = world.client("stories.admin")
    saved = admin.patch(path, json=body, headers=unsafe(admin))
    assert saved.status_code == 200, saved.text
    assert _refs(saved.json()) == (["A.8.13"], ["4.2"])


def test_assignments_are_recorded_sampled_and_listed_from_their_side(world, clauses):
    author = world.client("stories.manage", "events.read")
    story = world.create(
        author,
        controls=["A.8.13"],
        clauses=["4.2"],
        items=[world.item("event", world.login)],
    )
    other = world.create(author, title="Second story", controls=["A.8.13"])
    sid = story["id"]
    author.patch(
        f"/v1/stories/{sid}?framework={FW}",
        json={"controls": ["A.5.15", "A.8.13"], "clauses": [], "expected_version": 1},
        headers=unsafe(author),
    )
    log = author.get(f"/v1/stories/{sid}/changelog").json()["items"]
    assert [entry["action"] for entry in log] == ["updated", "created"]
    changes = {change["field"]: change for change in log[0]["changes"]}
    assert (changes["controls"]["before"], changes["controls"]["after"]) == (
        ["A.8.13"],
        ["A.5.15", "A.8.13"],
    )
    assert (changes["clauses"]["before"], changes["clauses"]["after"]) == (["4.2"], [])

    # A sample of the story carries its assigned controls with those its
    # events map to, each once.
    world.db.add(
        Mapping(
            event_id=world.login.id, control_item_id=world.backup.id, method="manual"
        )
    )
    world.db.commit()
    assert [c["ref"] for c in service.story_controls(world.db, sid, FW)] == [
        "A.5.15",
        "A.8.13",
    ]
    assert service.story_controls(world.db, other["id"], FW)[0]["ref"] == "A.8.13"
    assert service.story_controls(world.db, other["id"], "fw-other") == []

    def related(client, kind, record, expect=200):
        response = client.get(f"/v1/stories/related/{kind}/{record}")
        assert response.status_code == expect, response.text
        return response.json()

    reader = world.client("stories.read")
    listed = related(reader, "control", world.backup.id)
    assert (listed["kind"], listed["entity_id"]) == ("control", str(world.backup.id))
    assert {entry["title"] for entry in listed["items"]} == {
        "Payroll export incident",
        "Second story",
    }
    assert all(entry["can_edit"] is False for entry in listed["items"])
    assert [e["id"] for e in related(reader, "control", world.access.id)["items"]] == [
        sid
    ]
    # The clause was unassigned, so it lists no story.
    assert related(reader, "clause", clauses.context.id)["items"] == []
    author.patch(
        f"/v1/stories/{other['id']}?framework={FW}",
        json={"clauses": ["6.1"], "expected_version": 1},
        headers=unsafe(author),
    )
    assert [
        e["title"] for e in related(reader, "clause", clauses.planning.id)["items"]
    ] == ["Second story"]
    for kind, record, detail in (
        ("control", uuid.uuid4(), "Control not found"),
        ("control", "not-a-uuid", "Control not found"),
        ("clause", world.backup.id, "Clause not found"),
    ):
        assert related(reader, kind, record, 404) == {"detail": detail}
    refused = world.client("events.read").get(
        f"/v1/stories/related/control/{world.backup.id}"
    )
    assert (refused.status_code, refused.json()) == (
        403,
        {"detail": "stories.read permission required"},
    )
    # Deleting a story removes its assignments with it.
    from app.db.models import StoryClauseLink, StoryControlLink

    admin = world.client("stories.admin")
    for target, version in ((sid, 2), (other["id"], 2)):
        gone = admin.delete(
            f"/v1/stories/{target}?expected_version={version}", headers=unsafe(admin)
        )
        assert gone.status_code == 200, gone.text
    assert world.db.query(StoryControlLink).count() == 0
    assert world.db.query(StoryClauseLink).count() == 0
    assert related(reader, "control", world.backup.id)["items"] == []


# --- Legal register items --------------------------------------------------------


def test_stories_include_legal_register_items_for_isms_readers(world):
    from app.db.models import IsmsLegalItem

    law = IsmsLegalItem(title="Data Protection Act 2018", requirement="Lawful use")
    world.db.add(law)
    world.db.commit()
    author = world.client("stories.manage", "isms.read")
    found = author.get("/v1/stories/choices/legal_item?q=protection").json()["items"]
    assert [(c["target_id"], c["title"]) for c in found] == [
        (str(law.id), "Data Protection Act 2018")
    ]
    story = world.create(author, items=[world.item("legal_item", law, note="Applies")])
    (item,) = story["items"]
    assert (item["kind_label"], item["title"], item["url"], item["note"]) == (
        "Legal register item",
        "Data Protection Act 2018",
        f"/legal-register.html?id={law.id}",
        "Applies",
    )
    # A reader without ISMS access sees that an item is there, and no more.
    (withheld,) = (
        world.client("stories.read").get(f"/v1/stories/{story['id']}").json()["items"]
    )
    assert (withheld["withheld"], withheld["title"], withheld["entity_id"]) == (
        True,
        "Legal register item you cannot view",
        None,
    )
    assert withheld["note"] == ""
    # Adding one needs ISMS read access, and the item's page lists the story.
    outsider = world.client("stories.manage")
    refused = outsider.post(
        f"/v1/stories?framework={FW}",
        json={"title": "Refused", "items": [world.item("legal_item", law)]},
        headers=unsafe(outsider),
    )
    assert (refused.status_code, refused.json()) == (
        404,
        {"detail": "Related item not available"},
    )
    listed = author.get(f"/v1/stories/related/legal_item/{law.id}").json()
    assert [entry["id"] for entry in listed["items"]] == [story["id"]]
    refused = outsider.get(f"/v1/stories/related/legal_item/{law.id}")
    assert (refused.status_code, refused.json()) == (
        404,
        {"detail": "Legal register item not found"},
    )
    # With the legal register switched off, the item is withheld from everyone.
    features.update(
        world.db, world.keen.user(role="admin"), 0, {"legal_register": False}
    )
    (hidden,) = author.get(f"/v1/stories/{story['id']}").json()["items"]
    assert hidden["withheld"] is True
    # A SWOT item relates to a legal register item, as the item does to it; a
    # register item does not relate to another, nor a SWOT item to another.
    features.update(
        world.db, world.keen.user(role="admin"), 1, {"legal_register": True}
    )
    isms = world.client("isms.manage")
    assert isms.get("/v1/isms/swot-choices/legal_item").status_code == 200
    assert isms.get("/v1/isms/swot-choices/swot").status_code == 400
    assert isms.get("/v1/isms/legal-register/choices/legal_item").status_code == 400


# --- Event ranges ---------------------------------------------------------------


def _range(**filters):
    return {
        "kind": "event_range",
        "range": {
            "start_ts": "2026-05-01T09:00:00Z",
            "end_ts": "2026-05-01T10:30:00Z",
            **filters,
        },
    }


def test_an_event_range_refers_to_a_window_of_events_and_opens_them(world):
    author = world.client("stories.manage", "events.read")
    story = world.create(
        author,
        items=[
            _range(),
            {**_range(source="cloud-logs", control="A.8.13"), "label": "Exports"},
        ],
    )
    whole, exports = story["items"]
    assert whole["kind"] == "event_range" and whole["kind_label"] == "Event range"
    assert whole["entity_id"] is None and whole["withheld"] is False
    assert whole["title"] == "Events from 2026-05-01 09:00 to 2026-05-01 10:30 UTC"
    assert whole["occurred_at"] == "2026-05-01T09:00:00"
    # The diary's ISMS link entry stays out of the count for a reader without
    # ISMS access, as it stays out of their Events list.
    assert whole["range"] == {
        "start_ts": "2026-05-01T09:00:00Z",
        "end_ts": "2026-05-01T10:30:00Z",
        "framework": FW,
        "filters": {},
        "event_count": 2,
    }
    assert whole["url"] == (
        f"/events.html?framework={FW}&start_ts=2026-05-01T09%3A00%3A00Z"
        "&end_ts=2026-05-01T10%3A30%3A00Z"
    )
    assert exports["title"] == "Exports"
    assert exports["range"]["filters"] == {"source": "cloud-logs", "control": "A.8.13"}
    assert exports["range"]["event_count"] == 1
    assert exports["url"].endswith("&source=cloud-logs&control=A.8.13")

    # Each reader's count is of the events they may see.
    isms_reader = world.client("stories.read", "events.read", "isms.read")
    seen = isms_reader.get(f"/v1/stories/{story['id']}?framework={FW}").json()
    assert [i["range"]["event_count"] for i in seen["items"]] == [3, 1]
    # The filters keep the framework they were chosen in.
    other = isms_reader.get(f"/v1/stories/{story['id']}?framework=fw-other").json()
    assert other["items"][1]["range"]["event_count"] == 1
    assert f"framework={FW}" in other["items"][1]["url"]

    # A reader who cannot read events sees a placeholder.
    no_events = world.client("stories.read", "isms.read")
    seen = no_events.get(f"/v1/stories/{story['id']}?framework={FW}").json()
    placeholder = seen["items"][1]
    assert placeholder["withheld"] is True and "range" not in placeholder
    assert (placeholder["title"], placeholder["url"], placeholder["label"]) == (
        "Event range you cannot view",
        None,
        "",
    )
    assert "cloud-logs" not in str(seen)


def test_an_unmapped_range_keeps_its_switch_and_one_too_long_to_link_has_no_link(world):
    author = world.client("stories.manage", "events.read")
    long_source = ",".join(letter * 500 for letter in "abcde")
    story = world.create(
        author, items=[_range(unmapped=True), _range(source=long_source)]
    )
    unmapped, too_long = story["items"]
    assert unmapped["range"]["filters"] == {"unmapped": True}
    assert unmapped["url"].endswith("&unmapped=true")
    # The range is kept and counted, but its Events address is longer than a
    # link Keen keeps, so it has none.
    assert too_long["range"]["filters"] == {"source": long_source}
    assert too_long["range"]["event_count"] == 0
    assert too_long["url"] is None


def test_an_event_range_with_a_regular_expression_is_not_counted(world):
    author = world.client("stories.manage", "events.read")
    story = world.create(author, items=[_range(f=["summary:regex:^Root"])])
    (item,) = story["items"]
    assert item["range"]["event_count"] is None
    assert item["range"]["filters"] == {"f": ["summary:regex:^Root"]}
    assert item["url"].endswith("&f=summary%3Aregex%3A%5ERoot")


@pytest.mark.parametrize(
    "item,status,detail",
    [
        (
            _range(f=["summary-contains"]),
            400,
            "A text filter is written field:operator:value",
        ),
        (
            {
                "kind": "event_range",
                "range": {
                    "start_ts": "2026-05-01T10:00:00Z",
                    "end_ts": "2026-05-01T10:00:00Z",
                },
            },
            400,
            "An event range ends after it starts",
        ),
        ({"kind": "event_range"}, 400, "An event range needs its start and end"),
        (
            {**_range(), "entity_id": str(uuid.uuid4())},
            400,
            "An event range has no record",
        ),
        (
            {"kind": "note", "label": "x", "range": _range()["range"]},
            400,
            "Only an event range has a range",
        ),
    ],
    ids=["filter", "order", "window", "record", "note"],
)
def test_event_ranges_are_checked_as_they_are_added(world, item, status, detail):
    author = world.client("stories.manage", "events.read")
    response = author.post(
        f"/v1/stories?framework={FW}",
        json={"title": "Spike", "items": [item]},
        headers=unsafe(author),
    )
    assert (response.status_code, response.json()["detail"]) == (status, detail)
    assert world.db.query(Story).count() == 0


def test_adding_an_event_range_needs_evidence_access(world, monkeypatch):
    author = world.client("stories.manage")
    response = author.post(
        f"/v1/stories?framework={FW}",
        json={"title": "Spike", "items": [_range()]},
        headers=unsafe(author),
    )
    assert response.status_code == 403
    assert world.db.query(Story).count() == 0

    reader = world.client("stories.manage", "events.read")
    story = world.create(reader, items=[_range()])
    monkeypatch.setattr(service, "MAX_RANGES", 2)
    response = reader.post(
        f"/v1/stories/{story['id']}/items",
        json={"items": [_range(), _range()], "expected_version": story["version"]},
        headers=unsafe(reader),
    )
    assert (response.status_code, response.json()["detail"]) == (
        400,
        "A story holds up to 2 event ranges",
    )
    # A second range over the same window is its own item.
    response = reader.post(
        f"/v1/stories/{story['id']}/items",
        json={"items": [_range()], "expected_version": story["version"]},
        headers=unsafe(reader),
    )
    assert [i["kind"] for i in response.json()["items"]] == ["event_range"] * 2


def test_an_event_range_is_edited_and_removed_like_other_items(world):
    author = world.client("stories.manage", "events.read")
    story = world.create(author, items=[_range()])
    (item,) = story["items"]
    edited = author.patch(
        f"/v1/stories/{story['id']}/items/{item['id']}",
        json={
            "label": "The spike",
            "note": "Deploy storm",
            "occurred_at": "2026-05-01T09:40:00Z",
            "expected_version": story["version"],
        },
        headers=unsafe(author),
    ).json()
    (item,) = edited["items"]
    assert (item["title"], item["note"], item["occurred_at"]) == (
        "The spike",
        "Deploy storm",
        "2026-05-01T09:40:00",
    )
    assert item["range"]["event_count"] == 2
    removed = author.delete(
        f"/v1/stories/{story['id']}/items/{item['id']}?expected_version={edited['version']}",
        headers=unsafe(author),
    ).json()
    assert removed["items"] == []
    # A range is no record, so no record page lists its stories.
    reader = world.client("stories.read", "events.read")
    refused = reader.get(f"/v1/stories/related/event_range/{uuid.uuid4()}")
    assert refused.status_code == 400
