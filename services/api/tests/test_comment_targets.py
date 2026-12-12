"""Comment threads on every record type, through the assembled application.

Requests run through real sign-in, CSRF, the route feature policy and
permission resolution. Only the Celery queue is replaced, by recorders, so the
webhook tasks a post queues can be checked.
"""

import hashlib
import uuid
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from app.core.config import settings
from app.db.models import (
    Anomaly,
    AnomalyMember,
    Artifact,
    CommentPost,
    CommentPostAttachment,
    CommentRead,
    CommentThread,
    Event,
    IsmsDocument,
    IsmsEffectivenessMeasure,
    IsmsEffectivenessMetricEntry,
    IsmsLegalItem,
    IsmsLicense,
    IsmsMeeting,
    IsmsMeetingAttendee,
    IsmsObjective,
    IsmsOrgNode,
    IsmsOrgNodeUser,
    IsmsPerson,
    IsmsSwot,
    IsmsVendor,
    Permission,
    PestleItem,
    PestleRelevanceLevel,
    Risk,
    RiskAsset,
    RiskAssetSubcategory,
    RiskCategory,
    Story,
    User,
)
from app.services import attachments
from app.services.comments import targets, threads
from app.worker import tasks
from mosp.core.datetime_utils import utc_now_naive
from sqlalchemy import select, text

# Imported fixture: the assembled application with an in-memory session store.
from tests.test_assembled_authority_regressions import (
    keen,  # noqa: F401
    unsafe,
)

PDF = b"%PDF-1.7\nsynthetic report"
PNG = b"\x89PNG\r\n\x1a\nsynthetic image"
DISABLED = "This feature is disabled by an administrator."
NOT_FOUND = "Record not found"
ISMS_TYPES = (
    "isms_document",
    "isms_objective",
    "isms_asset",
    "isms_license",
    "isms_person",
    "isms_vendor",
    "isms_swot",
    "isms_legal_item",
    "isms_effectiveness_measure",
    "isms_effectiveness_metric",
    "isms_meeting",
)
EVERY_TYPE = ("event", "risk", "pestle_item", "story", "anomaly", *ISMS_TYPES)
EVERY_READ = (
    "risk.read",
    "pestle.read",
    "isms.read",
    "events.read",
    "stories.read",
    "anomaly.read",
)
FEATURES = {
    "event": "evidence",
    "risk": "risk_cia",
    "pestle_item": "pestle",
    "story": "stories",
    "anomaly": "anomalies",
    "isms_document": "documents",
    "isms_objective": "objectives",
    "isms_asset": "assets",
    "isms_license": "assets",
    "isms_person": "people",
    "isms_vendor": "vendors",
    "isms_swot": "swot",
    "isms_legal_item": "legal_register",
    "isms_effectiveness_measure": "effectiveness",
    "isms_effectiveness_metric": "effectiveness",
    "isms_meeting": "meetings",
}


def _records(db):
    """One record of every commentable type, stored."""
    category = RiskCategory(name="Data")
    db.add(category)
    db.flush()
    subcategory = RiskAssetSubcategory(name="Databases", category_id=category.id)
    db.add(subcategory)
    db.flush()
    asset = RiskAsset(
        name="Payroll database", category_id=category.id, subcategory_id=subcategory.id
    )
    level = PestleRelevanceLevel(code="high", label="High", sort_order=1)
    measure = IsmsEffectivenessMeasure(
        framework_slug=settings.default_framework_slug,
        summary="Patch latency",
        metric_key="patch.latency",
    )
    anomaly = Anomaly(
        direction="spike",
        started_at=datetime(2026, 5, 1, 9, 0),
        detected_at=datetime(2026, 5, 1, 11, 0),
        updated_at=datetime(2026, 5, 1, 11, 0),
    )
    db.add_all([asset, level, measure, anomaly])
    db.flush()
    db.add(
        AnomalyMember(
            anomaly_id=anomaly.id,
            source="cloud-logs",
            kind="spike",
            started_at=anomaly.started_at,
        )
    )
    rows = {
        "event": Event(
            source="cloud-logs",
            summary="Root account sign-in",
            timestamp=datetime(2026, 5, 1, 9, 30),
            external_id=uuid.uuid4().hex,
            raw_pointer={},
            normalized_payload={},
        ),
        "risk": Risk(asset_id=asset.id, threat_summary="Unauthorised export"),
        "pestle_item": PestleItem(
            framework_slug=settings.default_framework_slug,
            type="Legal",
            lens="External",
            item="Privacy law reform",
            overall_relevance_id=level.id,
        ),
        "story": Story(title="Outage review"),
        "anomaly": anomaly,
        "isms_document": IsmsDocument(title="Access policy", document_type="policy"),
        "isms_objective": IsmsObjective(goal="Fewer incidents"),
        "isms_asset": asset,
        "isms_license": IsmsLicense(name="Office 365"),
        "isms_person": IsmsPerson(name="Ada", position="CISO"),
        "isms_vendor": IsmsVendor(name="Hosting Co"),
        "isms_swot": IsmsSwot(title="Ageing hardware", kind="weakness"),
        "isms_legal_item": IsmsLegalItem(title="Privacy Act"),
        "isms_effectiveness_measure": measure,
        "isms_effectiveness_metric": IsmsEffectivenessMetricEntry(
            measure_id=measure.id,
            recorded_at=datetime(2026, 5, 3, 8, 0),
            metric_value=4.0,
        ),
        "isms_meeting": IsmsMeeting(title="Security committee", date=date(2026, 5, 2)),
    }
    db.add_all(rows.values())
    db.commit()
    return rows


@pytest.fixture
def cm(keen, monkeypatch, tmp_path):  # noqa: F811 - fixture imported above
    queued = SimpleNamespace(started=Mock(), replied=Mock())
    monkeypatch.setattr(tasks.send_comment_webhooks_task, "delay", queued.started)
    monkeypatch.setattr(tasks.send_comment_reply_webhooks_task, "delay", queued.replied)
    db = keen.db
    records = _records(db)
    other_risk = Risk(asset_id=records["risk"].asset_id, threat_summary="Ransomware")
    db.add(other_risk)
    db.commit()
    admin_user = keen.user(role="admin")
    admin = keen.client(admin_user)

    def member(*codes):
        user = keen.user(*codes)
        return user, keen.client(user)

    def path(kind, record_id=None):
        return f"/v1/comments/entities/{kind}/{record_id or records[kind].id}"

    def start(client, kind, body="Why is this rated high?", record_id=None):
        return client.post(
            path(kind, record_id), json={"body": body}, headers=unsafe(client)
        )

    def reply(client, thread_id, body="More detail, please", files=None):
        url = f"/v1/comments/{thread_id}/posts"
        if files is not None:
            return client.post(
                url, data={"body": body}, files=files, headers=unsafe(client)
            )
        return client.post(url, json={"body": body}, headers=unsafe(client))

    def unread(client):
        response = client.get("/v1/comments/summary")
        assert response.status_code == 200, response.text
        return response.json()["unread_count"]

    def listed(client, view=None):
        response = client.get("/v1/comments", params={"view": view} if view else {})
        assert response.status_code == 200, response.text
        return response.json()["items"]

    def switch(**changes):
        version = admin.get("/v1/admin/features").json()["version"]
        response = admin.put(
            "/v1/admin/features",
            json={"version": version, "changes": changes},
            headers=unsafe(admin),
        )
        assert response.status_code == 200, response.text

    def revoke(user, code):
        db.refresh(user)
        user.permissions.remove(db.query(Permission).filter_by(code=code).one())
        user.authz_version += 1
        db.commit()

    def rows(model, **filters):
        db.expire_all()
        return db.query(model).filter_by(**filters).all()

    return SimpleNamespace(
        keen=keen,
        db=db,
        tmp_path=tmp_path,
        records=records,
        risk=records["risk"],
        other_risk=other_risk,
        event=records["event"],
        admin=admin,
        admin_user=admin_user,
        queued=queued,
        member=member,
        path=path,
        start=start,
        reply=reply,
        unread=unread,
        listed=listed,
        switch=switch,
        revoke=revoke,
        rows=rows,
    )


def _stored_files(cm):
    return sorted(p for p in (cm.tmp_path / "comments").rglob("*") if p.is_file())


# --- Who reads and comments on which record -------------------------------------


ACCESS = [
    ("event", "events.read", True),
    ("event", "risk.read", False),
    ("risk", "risk.read", True),
    ("risk", "risk.manage", True),
    ("risk", "pestle.read", False),
    ("pestle_item", "pestle.read", True),
    ("pestle_item", "risk.read", True),
    ("pestle_item", "isms.read", False),
    ("story", "stories.read", True),
    ("story", "isms.read", False),
    ("anomaly", "anomaly.read", True),
    ("anomaly", "anomaly.manage", True),
    ("anomaly", "events.read", False),
    *[(kind, "isms.read", True) for kind in ISMS_TYPES],
    *[(kind, "risk.read", True) for kind in ISMS_TYPES],
    *[(kind, "events.read", False) for kind in ISMS_TYPES],
]


@pytest.mark.parametrize(
    "kind,permission,allowed",
    ACCESS,
    ids=[f"{kind}-{permission}" for kind, permission, _ in ACCESS],
)
def test_each_record_needs_read_access_to_that_record(cm, kind, permission, allowed):
    _, client = cm.member("comment.create", permission)

    started = cm.start(client, kind, "Who approved this?")
    listed = client.get(cm.path(kind))
    seen = client.post(cm.path(kind) + "/mark-seen", headers=unsafe(client))

    if allowed:
        assert started.status_code == 200, started.text
        body = listed.json()
        (thread,) = body["threads"]
        assert (thread["id"], thread["target_type"], thread["unread"]) == (
            started.json()["thread_id"],
            kind,
            False,
        )
        assert [post["body"] for post in thread["posts"]] == ["Who approved this?"]
        # The author replies to their own thread.
        assert thread["can_reply"] is True
        assert (body["can_comment"], body["can_delete"]) == (True, False)
        assert body["attachments"] is (kind == "event")
        assert seen.json() == {"marked": 1}
        (item,) = cm.listed(client, "mine")
        assert item["target_url"] == targets.BY_KEY[kind].url(
            cm.records[kind].id, thread["id"]
        )
    else:
        for response in (started, listed, seen):
            assert response.status_code == 404, response.text
            assert response.json()["detail"] == NOT_FOUND
        assert cm.rows(CommentThread) == []


def test_reading_comments_needs_record_access_and_starting_needs_comment_create(cm):
    _, reader = cm.member("risk.read")
    _, writer = cm.member("risk.read", "comment.create")
    cm.start(writer, "risk", "Is this still accepted?")

    refused = cm.start(reader, "risk")

    assert refused.status_code == 403
    assert refused.json()["detail"] == "comment.create permission required"
    listed = reader.get(cm.path("risk")).json()
    (thread,) = listed["threads"]
    assert listed["can_comment"] is False
    assert thread["posts"][0]["body"] == "Is this still accepted?"
    assert len(cm.rows(CommentThread)) == 1


def test_risk_owners_read_answer_and_follow_the_risks_they_own(cm):
    owner, owner_client = cm.member("comment.create")
    member, member_client = cm.member("comment.create")
    _, writer = cm.member("comment.create", "risk.read")
    role = IsmsOrgNode(name="Payroll service owners")
    cm.db.add(role)
    cm.db.flush()
    cm.db.add(IsmsOrgNodeUser(org_node_id=role.id, user_id=member.id))
    cm.risk.risk_owner_user_id = owner.id
    cm.other_risk.risk_owner_role_id = role.id
    cm.db.commit()
    on_own = cm.start(writer, "risk").json()["thread_id"]
    on_roles = cm.start(writer, "risk", record_id=cm.other_risk.id).json()["thread_id"]

    for client, own, other, thread in (
        (owner_client, cm.risk, cm.other_risk, on_own),
        (member_client, cm.other_risk, cm.risk, on_roles),
    ):
        assert cm.unread(client) == 1
        assert cm.reply(client, thread, "The owner answers").status_code == 200
        assert cm.start(client, "risk", record_id=own.id).status_code == 200
        refused = cm.start(client, "risk", record_id=other.id)
        assert (refused.status_code, refused.json()["detail"]) == (404, NOT_FOUND)
    # Each owner's replies are unread for the writer, who started both threads.
    assert cm.unread(writer) == 2


def test_story_authors_who_manage_stories_answer_their_own_stories(cm):
    author, author_client = cm.member("stories.manage", "comment.create")
    _, other_manager = cm.member("stories.manage", "comment.create")
    _, story_admin = cm.member("stories.admin")
    _, reader = cm.member("stories.read", "comment.create")
    story = cm.records["story"]
    story.created_by_user_id = author.id
    cm.db.commit()
    thread_id = cm.start(reader, "story", "What happened at 02:00?").json()["thread_id"]

    assert cm.unread(author_client) == 1 and cm.unread(story_admin) == 1
    assert cm.unread(other_manager) == 0
    refused = cm.reply(other_manager, thread_id, "Not mine")
    assert refused.status_code == 403
    assert refused.json()["detail"] == (
        "The thread's author and the people who manage the record reply to it"
    )
    assert cm.reply(author_client, thread_id, "A failed backup").status_code == 200
    assert cm.reply(story_admin, thread_id, "Confirmed").status_code == 200
    assert cm.unread(reader) == 1


def test_meeting_attendees_discuss_the_minutes_they_attended(cm):
    attendee, client = cm.member("comment.create")
    _, absent = cm.member("comment.create")
    meeting = cm.records["isms_meeting"]
    cm.db.add(
        IsmsMeetingAttendee(
            meeting_id=meeting.id, user_id=attendee.id, attendance_type="attendee"
        )
    )
    cm.db.commit()

    assert cm.start(client, "isms_meeting", "Minute 4 is wrong").status_code == 200
    refused = cm.start(absent, "isms_meeting")
    assert (refused.status_code, refused.json()["detail"]) == (404, NOT_FOUND)
    (item,) = cm.listed(client, "mine")
    assert item["target_label"] == "Meeting minutes: 2026-05-02 - Security committee"
    # Attending does not make a person answer for the minutes.
    assert cm.listed(cm.admin, "unread")[0]["thread_id"] == item["thread_id"]


@pytest.mark.parametrize(
    "name",
    ["cia_risk", "Risks", "pestle", "isms-swot", "evidence", "swot", "spaceship"],
)
def test_comment_routes_accept_only_the_stored_type_names(cm, name):
    _, client = cm.member("comment.create", *EVERY_READ)
    path = f"/v1/comments/entities/{name}/{cm.risk.id}"

    for response in (
        client.get(path),
        client.post(path, json={"body": "Hello?"}, headers=unsafe(client)),
        client.post(path + "/mark-seen", headers=unsafe(client)),
    ):
        assert response.status_code == 400, response.text
        assert response.json()["detail"] == "Unsupported comment record type"
    assert cm.rows(CommentThread) == []


@pytest.mark.parametrize("kind", EVERY_TYPE)
def test_comments_about_missing_records_are_refused(cm, kind):
    _, client = cm.member("comment.create", *EVERY_READ)

    unknown = cm.start(client, kind, record_id=uuid.uuid4())
    assert (unknown.status_code, unknown.json()["detail"]) == (404, NOT_FOUND)
    malformed = cm.start(client, kind, record_id="not-a-uuid")
    assert (malformed.status_code, malformed.json()["detail"]) == (
        400,
        "Invalid record id",
    )
    assert client.get(cm.path(kind, "not-a-uuid")).status_code == 400
    assert cm.rows(CommentThread) == []


def test_record_lists_keep_threads_apart_by_type_and_record(cm):
    # A SWOT item that shares the risk's identifier keeps its own comments.
    twin = IsmsSwot(id=cm.risk.id, title="Twin", kind="threat")
    cm.db.add(twin)
    cm.db.commit()
    _, client = cm.member("comment.create", *EVERY_READ)
    risk_thread = cm.start(client, "risk", "About the risk").json()["thread_id"]
    cm.start(client, "risk", "About another risk", record_id=cm.other_risk.id)
    cm.start(client, "isms_swot", "About the twin", record_id=twin.id)

    (thread,) = client.get(cm.path("risk")).json()["threads"]

    assert thread["id"] == risk_thread
    assert [post["body"] for post in thread["posts"]] == ["About the risk"]
    (swot_thread,) = client.get(cm.path("isms_swot", twin.id)).json()["threads"]
    assert swot_thread["posts"][0]["body"] == "About the twin"


def test_a_hidden_diary_entry_cannot_be_discussed(cm):
    # A framework-link diary entry about a risk is hidden without risk access.
    entry = Event(
        source="diary",
        system="isms",
        summary="Risk linked to controls",
        timestamp=datetime(2026, 3, 1),
        external_id=f"isms-link:risk:{cm.risk.id}",
        raw_pointer={},
        normalized_payload={},
    )
    cm.db.add(entry)
    cm.db.commit()
    _, blind = cm.member("comment.create", "events.read")
    sighted_user, sighted = cm.member("comment.create", "events.read", "risk.read")

    for response in (
        cm.start(blind, "event", record_id=entry.id),
        blind.get(cm.path("event", entry.id)),
    ):
        assert (response.status_code, response.json()["detail"]) == (404, NOT_FOUND)

    thread_id = cm.start(sighted, "event", record_id=entry.id).json()["thread_id"]
    assert cm.reply(cm.admin, thread_id, "Linked by the risk owner").status_code == 200
    # The thread is listed only for those who see the entry.
    assert [i["thread_id"] for i in cm.listed(sighted, "unread")] == [thread_id]
    cm.revoke(sighted_user, "risk.read")
    assert cm.listed(sighted, "all") == [] and cm.unread(sighted) == 0


# --- Feature switches -----------------------------------------------------------


@pytest.mark.parametrize("kind", EVERY_TYPE)
def test_comments_follow_the_switch_for_their_record(cm, kind):
    _, client = cm.member("comment.create", "comment.delete", *EVERY_READ)
    thread_id = cm.start(client, kind).json()["thread_id"]
    assert cm.reply(cm.admin, thread_id, "Answered").status_code == 200

    cm.switch(**{FEATURES[kind]: False})

    for response in (
        client.get(cm.path(kind)),
        cm.start(client, kind, "Again"),
        client.post(cm.path(kind) + "/mark-seen", headers=unsafe(client)),
        # Thread routes reach the record only through the stored thread.
        cm.reply(client, thread_id, "Follow-up"),
        client.delete(f"/v1/comments/{thread_id}", headers=unsafe(client)),
    ):
        assert response.status_code == 404, response.request.url
        assert response.json()["detail"] == DISABLED
    # Lists leave out threads on records whose feature is off.
    assert cm.listed(client, "mine") == [] and cm.unread(client) == 0
    (thread,) = cm.rows(CommentThread)
    assert [post.body for post in thread.posts] == [
        "Why is this rated high?",
        "Answered",
    ]

    cm.switch(**{FEATURES[kind]: True})
    (item,) = cm.listed(client)
    assert (item["thread_id"], item["unread"]) == (thread_id, True)


def test_the_comments_switch_turns_every_comment_route_off(cm):
    _, client = cm.member("comment.create", "comment.delete", "risk.read")
    thread_id = cm.start(client, "risk").json()["thread_id"]

    cm.switch(comments=False)

    for response in (
        client.get(cm.path("risk")),
        cm.start(client, "risk"),
        cm.reply(client, thread_id),
        client.get("/v1/comments"),
        client.get("/v1/comments/summary"),
        client.post("/v1/comments/mark-all-seen", headers=unsafe(client)),
        client.delete(f"/v1/comments/{thread_id}", headers=unsafe(client)),
    ):
        assert (response.status_code, response.json()["detail"]) == (404, DISABLED)
    me = client.get("/v1/me").json()
    assert (me["can_create_comments"], me["can_delete_comments"]) == (False, False)


def test_route_policy_holds_evidence_comments_back_before_the_body_is_read(
    cm, monkeypatch
):
    _, client = cm.member("comment.create", "events.read")
    cm.switch(evidence=False)
    parsed = []

    async def comment_input(request):
        parsed.append(request.url.path)
        return "", []

    from app.api.routes import comments as routes

    monkeypatch.setattr(routes, "comment_input", comment_input)

    refused = client.post(
        cm.path("event"),
        data={"body": "Attached"},
        files=[("attachments", ("report.pdf", PDF, "application/pdf"))],
        headers=unsafe(client),
    )

    assert (refused.status_code, refused.json()["detail"]) == (404, DISABLED)
    assert parsed == []


# --- Responders: who answers and who is told ---------------------------------------


RESPONDERS = [
    ("event", ("events.read",), False),
    ("risk", ("risk.manage",), True),
    ("risk", ("risk.read",), False),
    ("pestle_item", ("pestle.manage",), True),
    ("pestle_item", ("risk.manage",), True),
    ("pestle_item", ("pestle.read",), False),
    ("story", ("stories.admin",), True),
    ("story", ("stories.manage",), False),
    ("story", ("stories.read",), False),
    ("anomaly", ("anomaly.manage",), True),
    ("anomaly", ("anomaly.read",), False),
    *[(kind, ("isms.manage",), True) for kind in ISMS_TYPES],
    *[(kind, ("risk.manage",), True) for kind in ISMS_TYPES],
    *[(kind, ("isms.read",), False) for kind in ISMS_TYPES],
]


@pytest.mark.parametrize(
    "kind,codes,responds",
    RESPONDERS,
    ids=[f"{kind}-{'+'.join(codes)}" for kind, codes, _ in RESPONDERS],
)
def test_the_people_who_manage_a_record_are_told_and_answer(cm, kind, codes, responds):
    author, writer = cm.member("comment.create", *EVERY_READ)
    _, candidate = cm.member(*codes)
    thread_id = cm.start(writer, kind, "Who signed this off?").json()["thread_id"]
    assert cm.unread(cm.admin) == 1

    replied = cm.reply(candidate, thread_id, "I did")

    if responds:
        assert cm.unread(candidate) == 0  # Their own reply reads the thread.
        assert replied.status_code == 200, replied.text
        assert cm.unread(writer) == 1
        thread = candidate.get(cm.path(kind)).json()["threads"][0]
        assert thread["can_reply"] is True
    else:
        assert replied.status_code == 403
        assert cm.unread(candidate) == 0 and cm.listed(candidate, "all") == []
        thread = candidate.get(cm.path(kind)).json()["threads"][0]
        assert thread["can_reply"] is False
        assert cm.unread(writer) == 0


def test_participants_follow_the_threads_they_post_in(cm):
    author, writer = cm.member("comment.create", "risk.read")
    manager_user, manager = cm.member("risk.manage")
    thread_id = cm.start(writer, "risk").json()["thread_id"]
    cm.reply(manager, thread_id, "Looking into it")
    # The manager loses risk.manage but keeps reading risks: they posted, so
    # they follow the thread, though they can no longer reply.
    cm.db.refresh(manager_user)
    manager_user.permissions.append(
        cm.db.query(Permission).filter_by(code="risk.read").one()
    )
    cm.db.commit()
    cm.revoke(manager_user, "risk.manage")

    cm.reply(writer, thread_id, "Any news?")

    assert cm.unread(manager) == 1
    assert cm.reply(manager, thread_id, "Still here").status_code == 403
    (item,) = cm.listed(manager, "mine")
    assert item["thread_id"] == thread_id and item["posts"] == 3


def test_unread_follows_posts_and_reading(cm):
    author, writer = cm.member("comment.create", "risk.read")
    first = cm.start(writer, "risk").json()["thread_id"]
    second = cm.start(writer, "risk", record_id=cm.other_risk.id).json()["thread_id"]
    assert cm.unread(writer) == 0
    assert cm.unread(cm.admin) == 2
    cm.reply(cm.admin, first, "Answer one")
    cm.reply(cm.admin, second, "Answer two")
    assert cm.unread(cm.admin) == 0

    # Reading one record leaves the other unread.
    marked = writer.post(cm.path("risk") + "/mark-seen", headers=unsafe(writer))
    assert marked.json() == {"marked": 1}
    assert {i["thread_id"]: i["unread"] for i in cm.listed(writer, "all")} == {
        first: False,
        second: True,
    }
    assert [i["thread_id"] for i in cm.listed(writer)] == [second]
    # An author's reply reads the thread too.
    cm.reply(writer, second, "Thanks")
    assert cm.unread(writer) == 0
    assert cm.unread(cm.admin) == 1

    marked = cm.admin.post("/v1/comments/mark-all-seen", headers=unsafe(cm.admin))
    assert marked.json() == {"unread_count": 0}
    assert cm.unread(cm.admin) == 0
    assert cm.rows(CommentRead, user_id=cm.admin_user.id) == []
    # Later posts are unread again.
    cm.reply(writer, first, "One more thing")
    assert [i["thread_id"] for i in cm.listed(cm.admin)] == [first]


def test_people_who_join_later_are_not_told_of_older_threads(cm):
    _, writer = cm.member("comment.create", "risk.read")
    cm.start(writer, "risk")
    newcomer, client = cm.member("risk.manage")
    newcomer.created_at = utc_now_naive() + timedelta(seconds=5)
    cm.db.commit()

    assert cm.unread(client) == 0
    (item,) = cm.listed(client, "all")
    assert item["unread"] is False


def test_lists_show_newest_activity_first_and_refuse_unknown_views(cm):
    _, writer = cm.member("comment.create", *EVERY_READ)
    older = cm.start(writer, "risk").json()["thread_id"]
    newer = cm.start(writer, "isms_swot").json()["thread_id"]
    cm.reply(writer, older, "Bump")

    listed = cm.admin.get("/v1/comments", params={"view": "all"}).json()

    assert listed["view"] == "all" and listed["can_delete"] is True
    assert [i["thread_id"] for i in listed["items"]] == [older, newer]
    first = listed["items"][0]
    assert first["target_label"] == "Risk: Payroll database - Unauthorised export"
    assert (first["posts"], first["created_by_username"]) == (2, writer_name(cm, older))
    refused = cm.admin.get("/v1/comments", params={"view": "everything"})
    assert (refused.status_code, refused.json()["detail"]) == (
        400,
        "Unknown comments view",
    )


def writer_name(cm, thread_id):
    thread = cm.db.get(CommentThread, uuid.UUID(thread_id))
    return cm.db.get(User, thread.created_by_user_id).username


def test_lists_and_counts_stop_at_their_limits(cm, monkeypatch):
    _, writer = cm.member("comment.create", "risk.read", "pestle.read")
    for kind in ("risk", "pestle_item"):
        cm.start(writer, kind)
    monkeypatch.setattr(threads, "LIST_LIMIT", 1)
    monkeypatch.setattr(threads, "COUNT_LIMIT", 1)

    assert len(cm.listed(cm.admin)) == 1
    assert cm.unread(cm.admin) == 1


# --- Replies --------------------------------------------------------------------


def test_reply_requests_are_checked_before_anything_is_stored(cm):
    _, writer = cm.member("comment.create", "risk.read")
    _, stranger = cm.member("comment.create", "risk.read")
    thread_id = cm.start(writer, "risk").json()["thread_id"]

    for target, status, detail in (
        ("not-a-uuid", 400, "Invalid thread id"),
        (uuid.uuid4(), 404, "Thread not found"),
    ):
        response = cm.reply(writer, target)
        assert (response.status_code, response.json()["detail"]) == (status, detail)
    refused = cm.reply(stranger, thread_id, "Me too")
    assert refused.status_code == 403
    for body, detail in (
        ("   ", "Comment is required"),
        ("x" * (threads.MAX_BODY_CHARS + 1), "Comment is too long"),
    ):
        response = cm.reply(writer, thread_id, body)
        assert (response.status_code, response.json()["detail"]) == (400, detail)
    blank = writer.post(
        f"/v1/comments/{thread_id}/posts", json={"body": 7}, headers=unsafe(writer)
    )
    assert (blank.status_code, blank.json()["detail"]) == (400, "Comment is required")
    attached = cm.reply(
        writer,
        thread_id,
        files=[("attachments", ("report.pdf", PDF, "application/pdf"))],
    )
    assert (attached.status_code, attached.json()["detail"]) == (
        400,
        "Attachments are only supported on evidence comments",
    )
    assert len(cm.rows(CommentPost)) == 1 and cm.rows(Artifact) == []


def test_replies_recheck_that_the_author_can_still_read_the_record(cm):
    author, writer = cm.member("comment.create", "risk.read")
    thread_id = cm.start(writer, "risk").json()["thread_id"]

    cm.revoke(author, "risk.read")

    refused = cm.reply(writer, thread_id, "Still there?")
    assert (refused.status_code, refused.json()["detail"]) == (404, "Thread not found")
    assert cm.listed(writer, "mine") == []
    (thread,) = cm.rows(CommentThread)
    assert len(thread.posts) == 1


def test_records_and_threads_hold_a_bounded_number_of_posts(cm, monkeypatch):
    _, writer = cm.member("comment.create", "risk.read")
    monkeypatch.setattr(threads, "MAX_THREADS_PER_RECORD", 2)
    monkeypatch.setattr(threads, "MAX_POSTS_PER_THREAD", 2)
    thread_id = cm.start(writer, "risk").json()["thread_id"]
    assert cm.start(writer, "risk").status_code == 200

    third = cm.start(writer, "risk")
    assert (third.status_code, third.json()["detail"]) == (
        400,
        "A record holds up to 2 comment threads",
    )
    assert cm.reply(writer, thread_id).status_code == 200
    full = cm.reply(writer, thread_id)
    assert (full.status_code, full.json()["detail"]) == (
        400,
        "A thread holds up to 2 posts",
    )
    # Other records keep their own allowance.
    assert cm.start(writer, "risk", record_id=cm.other_risk.id).status_code == 200


def test_posts_outlive_the_account_that_wrote_them(cm):
    author, writer = cm.member("comment.create", "risk.read")
    thread_id = cm.start(writer, "risk", "Who owns this?").json()["thread_id"]
    cm.reply(cm.admin, thread_id, "The payroll team")
    cm.db.delete(cm.db.get(User, author.id))
    cm.db.commit()

    (thread,) = cm.admin.get(cm.path("risk")).json()["threads"]

    assert (thread["created_by_user_id"], thread["created_by_username"]) == (None, "")
    first = thread["posts"][0]
    assert (first["author_user_id"], first["author_username"]) == (None, "")
    assert first["body"] == "Who owns this?"
    (item,) = cm.listed(cm.admin, "all")
    assert item["created_by_username"] == ""


# --- Outbound notifications -----------------------------------------------------


def test_every_record_queues_its_posts_for_outbound_webhooks(cm):
    _, writer = cm.member("comment.create", "events.read", "risk.read")
    on_event = cm.start(writer, "event", "Was this expected?").json()
    on_risk = cm.start(writer, "risk").json()

    reply = cm.reply(cm.admin, on_risk["thread_id"], "Yes").json()

    assert [c.args for c in cm.queued.started.call_args_list] == [
        (on_event["thread_id"], on_event["post_id"]),
        (on_risk["thread_id"], on_risk["post_id"]),
    ]
    cm.queued.replied.assert_called_once_with(reply["thread_id"], reply["post_id"])


def test_comments_are_saved_when_webhooks_cannot_be_queued(cm, monkeypatch):
    for task in (
        tasks.send_comment_webhooks_task,
        tasks.send_comment_reply_webhooks_task,
    ):
        monkeypatch.setattr(
            task, "delay", Mock(side_effect=ConnectionError("broker down"))
        )
    _, writer = cm.member("comment.create", "events.read")

    started = cm.start(writer, "event", "See attached")
    assert started.status_code == 200, started.text
    replied = cm.reply(cm.admin, started.json()["thread_id"], "Planned work")
    assert replied.status_code == 200, replied.text

    (thread,) = writer.get(cm.path("event")).json()["threads"]
    assert [post["body"] for post in thread["posts"]] == [
        "See attached",
        "Planned work",
    ]


def test_marking_a_record_without_threads_marks_nothing(cm):
    _, reader = cm.member("risk.read")
    marked = reader.post(cm.path("risk") + "/mark-seen", headers=unsafe(reader))
    assert marked.json() == {"marked": 0}
    assert cm.rows(CommentRead) == []


def test_no_record_type_takes_comments_while_comments_are_off(cm):
    def kinds():
        # Each switch is read afresh, as a new request would read it.
        cm.db.info.pop("mosp_features", None)
        return {kind.key for kind in threads.enabled_targets(cm.db)}

    assert kinds() == set(EVERY_TYPE)
    cm.switch(swot=False)
    assert kinds() == set(EVERY_TYPE) - {"isms_swot"}
    cm.switch(comments=False)
    assert kinds() == set()


@pytest.fixture
def outbound(cm, monkeypatch):
    """The webhook tasks, run in-process against the test database with an
    enabled destination; what they would send is recorded."""
    from app.outbound.comment_webhooks import OutboundWebhookConfig
    from sqlalchemy.orm import sessionmaker

    factory = sessionmaker(
        bind=cm.db.get_bind(), join_transaction_mode="create_savepoint"
    )
    monkeypatch.setattr(tasks, "SessionLocal", factory)
    config = OutboundWebhookConfig(
        slack_urls=[],
        teams_urls=[],
        google_chat_urls=[],
        generic_urls=["https://hooks.example/keen"],
        generic_headers={},
        generic_signing_secret="",
        timeout_seconds=1.0,
    )
    monkeypatch.setattr(
        tasks.OutboundWebhookConfig, "from_settings", classmethod(lambda c, **k: config)
    )
    sent = []

    def recorder(kind):
        def send(cfg, payload):
            assert cfg is config
            sent.append((kind, payload))
            return {"enabled": True}

        return send

    monkeypatch.setattr(tasks, "send_comment_created_webhooks", recorder("created"))
    monkeypatch.setattr(tasks, "send_comment_reply_webhooks", recorder("replied"))
    return SimpleNamespace(config=config, sent=sent)


@pytest.mark.parametrize("kind", EVERY_TYPE)
def test_a_new_thread_on_any_record_is_sent_with_its_record_and_link(
    cm, outbound, kind
):
    started = cm.start(cm.admin, kind, "Is this current?").json()

    result = tasks.send_comment_webhooks_task(started["thread_id"], started["post_id"])

    assert result == {"enabled": True}
    ((sent_as, payload),) = outbound.sent
    thread = cm.db.get(CommentThread, uuid.UUID(started["thread_id"]))
    record_id = cm.records[kind].id
    assert sent_as == "created"
    assert payload["type"] == "keen.comment.created"
    assert payload["record"] == {
        "type": kind,
        "id": str(record_id),
        "label": threads.thread_label(thread),
        "ref": thread.target_ref,
        "title": thread.target_title,
    }
    assert payload["links"] == {
        "record": settings.public_base_url
        + targets.BY_KEY[kind].url(record_id, started["thread_id"]),
        "comments": settings.public_base_url + "/comments.html",
    }
    assert payload["thread"]["created_by_username"] == cm.admin_user.username
    assert payload["post"]["body"] == "Is this current?"
    assert payload["post"]["attachments"] == []
    # Only evidence carries its event and the controls mapped to it.
    assert ("event" in payload, "controls" in payload) == (kind == "event",) * 2


def test_a_reply_is_sent_as_the_authors_or_a_responders(cm, outbound):
    _, writer = cm.member("comment.create", "risk.read")
    started = cm.start(writer, "risk").json()
    answered = cm.reply(cm.admin, started["thread_id"], "Yes").json()
    followed = cm.reply(writer, started["thread_id"], "Thanks").json()

    for post in (answered, followed):
        assert tasks.send_comment_reply_webhooks_task(
            post["thread_id"], post["post_id"]
        ) == {"enabled": True}

    roles = [
        (kind, p["type"], p["reply"], p["post"]["body"]) for kind, p in outbound.sent
    ]
    assert roles == [
        ("replied", "keen.comment.replied", {"as": "responder"}, "Yes"),
        ("replied", "keen.comment.replied", {"as": "author"}, "Thanks"),
    ]


def test_evidence_threads_carry_their_attachments_event_and_controls(cm, outbound):
    from app.db.models import ControlItem, Mapping

    default = ControlItem(
        framework_slug=settings.default_framework_slug, type="control", ref="A.8.15"
    )
    other = ControlItem(framework_slug="other-fw", type="control", ref="X.1")
    cm.db.add_all([default, other])
    cm.db.flush()
    for control in (default, other):
        cm.db.add(
            Mapping(event_id=cm.event.id, control_item_id=control.id, method="rule")
        )
    cm.db.commit()
    started = cm.admin.post(
        cm.path("event"),
        data={"body": "Screenshot attached"},
        files={"attachments": ("screen.png", PNG, "image/png")},
        headers=unsafe(cm.admin),
    ).json()
    (artifact,) = cm.rows(Artifact, kind="comment_attachment")

    tasks.send_comment_webhooks_task(started["thread_id"], started["post_id"])

    ((_, payload),) = outbound.sent
    assert payload["event"]["summary"] == "Root account sign-in"
    assert payload["event"]["source"] == "cloud-logs"
    # The default framework's controls are preferred.
    assert [c["ref"] for c in payload["controls"]] == ["A.8.15"]
    assert payload["post"]["attachments"] == [
        {
            "artifact_id": str(artifact.id),
            "filename": "screen.png",
            "content_type": "image/png",
            "size_bytes": len(PNG),
            "download_url": f"/api/v1/artifacts/{artifact.id}/download",
        }
    ]

    # Without the default framework's mappings every framework's are sent, and
    # metadata that is not an object names no file.
    cm.db.query(Mapping).filter_by(control_item_id=default.id).delete()
    artifact.meta = "not-an-object"
    cm.db.commit()
    outbound.sent.clear()
    tasks.send_comment_webhooks_task(started["thread_id"], started["post_id"])
    ((_, payload),) = outbound.sent
    assert [c["ref"] for c in payload["controls"]] == ["X.1"]
    assert payload["post"]["attachments"][0]["filename"] is None


def test_an_event_whose_controls_cannot_be_read_is_sent_without_them():
    events = Mock()
    events.filter.return_value.first.return_value = None
    db = Mock()
    db.query.side_effect = [events, RuntimeError("catalogue unavailable")]
    event_id = uuid.uuid4()

    event, controls = tasks._event_details(db, event_id)

    assert event == {
        "id": str(event_id),
        "timestamp": None,
        "source": None,
        "system": None,
        "actor": None,
        "action": None,
        "outcome": None,
        "severity": None,
        "summary": None,
    }
    assert controls == []


def test_webhook_tasks_send_nothing_they_should_not(cm, outbound, monkeypatch):
    started = cm.start(cm.admin, "risk").json()
    ids = (started["thread_id"], started["post_id"])
    both = (tasks.send_comment_webhooks_task, tasks.send_comment_reply_webhooks_task)
    for task in both:
        assert task("not-a-uuid", ids[1]) == {"enabled": False, "error": "invalid ids"}
        assert task(ids[0], str(uuid.uuid4())) == {
            "enabled": False,
            "error": "thread/post not found",
        }
    # A record type Keen no longer knows is not sent.
    stray = CommentThread(target_type="retired", target_id=uuid.uuid4())
    cm.db.add(stray)
    cm.db.flush()
    stray_post = CommentPost(thread_id=stray.id, body="Old")
    cm.db.add(stray_post)
    cm.db.commit()
    assert tasks.send_comment_webhooks_task(str(stray.id), str(stray_post.id)) == {
        "enabled": False
    }
    # Nor is a comment while comments, or the record's own feature, are off.
    for switch in ({"comments": False}, {"risk_cia": False}):
        cm.switch(**switch)
        for task in both:
            assert task(*ids) == {"enabled": False}
        cm.switch(**{key: True for key in switch})
    assert outbound.sent == []

    # With no destination configured the task stops before reading anything.
    disabled = tasks.OutboundWebhookConfig(
        slack_urls=[],
        teams_urls=[],
        google_chat_urls=[],
        generic_urls=[],
        generic_headers={},
        generic_signing_secret="",
        timeout_seconds=1.0,
    )
    monkeypatch.setattr(
        tasks.OutboundWebhookConfig,
        "from_settings",
        classmethod(lambda c, **k: disabled),
    )
    monkeypatch.setattr(tasks, "SessionLocal", Mock(side_effect=AssertionError))
    for task in both:
        assert task(*ids) == {"enabled": False}


def test_a_failed_delivery_is_reported_and_logged_without_its_text(
    cm, outbound, monkeypatch, caplog
):
    started = cm.start(cm.admin, "risk", "secret body").json()
    failing = Mock(side_effect=OSError("https://hooks.example/token refused"))
    monkeypatch.setattr(tasks, "send_comment_created_webhooks", failing)
    monkeypatch.setattr(tasks, "send_comment_reply_webhooks", failing)
    failed = {
        "enabled": True,
        "error": "Webhook delivery failed; check connectivity and configuration",
    }
    with caplog.at_level("WARNING", logger=tasks.log.name):
        for task in (
            tasks.send_comment_webhooks_task,
            tasks.send_comment_reply_webhooks_task,
        ):
            assert task(started["thread_id"], started["post_id"]) == failed
    assert [r.getMessage() for r in caplog.records] == [
        "comment webhook fanout failed",
        "comment reply webhook fanout failed",
    ]
    assert "secret body" not in caplog.text and "token" not in caplog.text


# --- Deletion -------------------------------------------------------------------


def test_deleting_a_thread_needs_comment_delete_and_sight_of_the_record(cm):
    author, writer = cm.member("comment.create", "risk.read")
    _, blind = cm.member("comment.delete")
    _, moderator = cm.member("comment.delete", "risk.read")
    thread_id = cm.start(writer, "risk").json()["thread_id"]
    cm.reply(cm.admin, thread_id, "Answer")
    assert cm.unread(writer) == 1

    def delete(who, target=thread_id):
        return who.delete(f"/v1/comments/{target}", headers=unsafe(who))

    own = delete(writer)
    assert (own.status_code, own.json()["detail"]) == (
        403,
        "comment.delete permission required",
    )
    hidden = delete(blind)
    assert (hidden.status_code, hidden.json()["detail"]) == (404, "Thread not found")
    assert len(cm.rows(CommentThread)) == 1
    assert delete(moderator, "not-a-uuid").status_code == 400
    assert delete(moderator, uuid.uuid4()).status_code == 404

    assert delete(moderator).json() == {"thread_id": thread_id, "deleted": True}

    assert cm.rows(CommentThread) == [] and cm.rows(CommentPost) == []
    assert cm.rows(CommentRead) == []
    assert cm.unread(writer) == 0 and cm.listed(writer, "mine") == []


def test_deleting_an_evidence_thread_removes_its_attachments(cm):
    collected = Artifact(
        event_id=cm.event.id,
        kind="raw",
        storage_uri="local/collected.json",
        sha256="0" * 64,
        content_type="application/json",
        size_bytes=2,
    )
    cm.db.add(collected)
    cm.db.commit()
    _, writer = cm.member("comment.create", "events.read")
    started = _event_comment(
        cm,
        writer,
        [("report.pdf", PDF, "application/pdf"), ("photo.png", PNG, "image/png")],
    )
    assert started.status_code == 200, started.text
    stored = cm.rows(Artifact, kind="comment_attachment")
    assert sorted(a.content_type for a in stored) == ["application/pdf", "image/png"]
    assert sorted(p.read_bytes() for p in _stored_files(cm)) == sorted([PDF, PNG])
    uris = sorted(a.storage_uri for a in stored)
    # An attachment row that names collected evidence leaves that artifact be.
    (post,) = cm.rows(CommentPost)
    cm.db.add(CommentPostAttachment(post_id=post.id, artifact_id=collected.id))
    cm.db.commit()

    deleted = cm.admin.delete(
        f"/v1/comments/{started.json()['thread_id']}", headers=unsafe(cm.admin)
    )

    assert deleted.status_code == 200, deleted.text
    assert cm.rows(Artifact, kind="comment_attachment") == []
    assert cm.rows(CommentPostAttachment) == []
    queue = cm.db.execute(text("SELECT storage_uri FROM evidence_object_cleanup"))
    assert sorted(queue.scalars()) == uris
    assert [a.id for a in cm.rows(Artifact)] == [collected.id]


# --- Deleting a record removes its threads ----------------------------------------


@pytest.mark.parametrize("kind", EVERY_TYPE)
def test_deleting_a_record_removes_its_threads(cm, kind):
    _, writer = cm.member("comment.create", *EVERY_READ)
    thread_id = cm.start(writer, kind).json()["thread_id"]
    # A thread on another record of a different type is left alone.
    kept = cm.start(writer, "risk" if kind != "risk" else "isms_swot").json()
    cm.reply(cm.admin, thread_id, "Answer")
    row = cm.records[kind]
    if kind == "isms_asset":
        # Risks name the shared asset; a thread on an unused asset is deleted.
        row = RiskAsset(
            name="Spare laptop",
            category_id=row.category_id,
            subcategory_id=row.subcategory_id,
        )
        cm.db.add(row)
        cm.db.commit()
        cm.db.query(CommentThread).filter_by(id=uuid.UUID(thread_id)).update(
            {"target_id": row.id}
        )
        cm.db.commit()
    table = type(row).__tablename__

    # Every delete counts, an ORM one or a statement over many rows.
    cm.db.execute(text(f'DELETE FROM "{table}" WHERE id = :id'), {"id": row.id})
    cm.db.commit()

    assert [t.id for t in cm.rows(CommentThread)] == [uuid.UUID(kept["thread_id"])]
    assert len(cm.rows(CommentPost)) == 1


def test_every_commentable_table_has_the_cleanup_trigger(cm):
    found = set(
        cm.db.execute(
            text("""
            SELECT c.relname, pg_get_triggerdef(t.oid)
            FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid
            WHERE t.tgname = 'comment_threads_cleanup'
              AND c.relnamespace = current_schema()::regnamespace
        """)
        ).all()
    )

    assert {table for table, _ in found} == {
        kind.model.__tablename__ for kind in targets.TARGETS
    }
    for table, definition in found:
        (kind,) = [k for k in targets.TARGETS if k.model.__tablename__ == table]
        assert definition.endswith(
            f"FOR EACH STATEMENT EXECUTE FUNCTION keen_delete_record_comments('{kind.key}')"
        ), definition
    assert set(targets.BY_KEY) == set(EVERY_TYPE)


# --- Attachments ----------------------------------------------------------------


def _event_comment(cm, client, files):
    return client.post(
        cm.path("event"),
        data={"body": "See attached"},
        files=[("attachments", f) for f in files],
        headers=unsafe(client),
    )


@pytest.mark.parametrize(
    "files,status,detail",
    [
        (
            [("report.pdf", b"MZ not a PDF", "application/pdf")],
            400,
            "Invalid file type: file content does not match declared content-type",
        ),
        (
            # The whole batch is checked before any file is written.
            [("report.pdf", PDF, "application/pdf"), ("photo.png", PDF, "image/png")],
            400,
            "Invalid file type: file content does not match declared content-type",
        ),
        (
            [("report.pdf", PDF, "application/pdf")] * 11,
            400,
            "At most 10 attachments are allowed",
        ),
    ],
    ids=["mismatched", "one-bad-in-a-batch", "too-many"],
)
def test_rejected_attachments_store_nothing(cm, files, status, detail):
    _, writer = cm.member("comment.create", "events.read")

    refused = _event_comment(cm, writer, files)

    assert (refused.status_code, refused.json()["detail"]) == (status, detail)
    assert cm.rows(CommentThread) == [] and cm.rows(Artifact) == []
    assert not (cm.tmp_path / "comments").exists()


def test_attachment_limits_are_inclusive(cm, monkeypatch):
    _, writer = cm.member("comment.create", "events.read")
    monkeypatch.setattr(attachments, "MAX_ATTACHMENT_BYTES", len(PDF) - 1)

    large = _event_comment(cm, writer, [("report.pdf", PDF, "application/pdf")])
    assert (large.status_code, large.json()["detail"]) == (
        413,
        "Comment attachment is too large",
    )
    assert cm.rows(CommentThread) == [] and cm.rows(Artifact) == []

    monkeypatch.setattr(attachments, "MAX_ATTACHMENT_BYTES", len(PDF))
    ten = _event_comment(cm, writer, [("report.pdf", PDF, "application/pdf")] * 10)
    assert ten.status_code == 200, ten.text
    assert len(cm.rows(Artifact, kind="comment_attachment")) == 10
    # Empty parts are skipped rather than stored.
    empty = _event_comment(cm, writer, [("empty.txt", b"", "text/plain")])
    assert empty.status_code == 200
    assert len(cm.rows(Artifact, kind="comment_attachment")) == 10


def test_a_reply_on_evidence_can_carry_attachments(cm):
    _, writer = cm.member("comment.create", "events.read")
    thread_id = cm.start(writer, "event").json()["thread_id"]

    replied = cm.reply(
        cm.admin,
        thread_id,
        "The export",
        files=[("attachments", ("report.pdf", PDF, "application/pdf"))],
    )

    assert replied.status_code == 200, replied.text
    (thread,) = writer.get(cm.path("event")).json()["threads"]
    assert [len(p["attachments"]) for p in thread["posts"]] == [0, 1]


def test_only_evidence_comments_take_attachments(cm):
    _, writer = cm.member("comment.create", "risk.read")

    refused = writer.post(
        cm.path("risk"),
        data={"body": "See attached"},
        files=[("attachments", ("report.pdf", PDF, "application/pdf"))],
        headers=unsafe(writer),
    )

    assert (refused.status_code, refused.json()["detail"]) == (
        400,
        "Attachments are only supported on evidence comments",
    )
    assert cm.rows(CommentThread) == [] and cm.rows(Artifact) == []


def test_form_posts_without_attachments_are_read_like_json(cm):
    _, writer = cm.member("comment.create", "risk.read")

    started = writer.post(
        cm.path("risk"), data={"body": "  Plain form  "}, headers=unsafe(writer)
    )
    missing = writer.post(cm.path("risk"), data={"other": "x"}, headers=unsafe(writer))

    assert started.status_code == 200, started.text
    assert (missing.status_code, missing.json()["detail"]) == (
        400,
        "Comment is required",
    )
    (thread,) = cm.rows(CommentThread)
    assert [p.body for p in thread.posts] == ["Plain form"]


def test_attachments_download_as_files_and_stay_out_of_collected_evidence(cm):
    _, writer = cm.member("comment.create", "events.read")
    page = b"<script>alert(document.cookie)</script>"
    hostile = "../<b>report</b>.html"
    started = _event_comment(cm, writer, [(hostile, page, "text/html")])
    assert started.status_code == 200, started.text

    (thread,) = writer.get(cm.path("event")).json()["threads"]
    (attachment,) = thread["posts"][0]["attachments"]
    # The uploaded name is kept as data and never used for the download.
    assert attachment["filename"] == hostile
    assert (attachment["content_type"], attachment["size_bytes"]) == (
        "text/html",
        len(page),
    )
    artifact_id = attachment["artifact_id"]
    assert attachment["download_url"] == f"/api/v1/artifacts/{artifact_id}/download"

    download = writer.get(f"/v1/artifacts/{artifact_id}/download")

    assert download.status_code == 200
    assert download.content == page
    name = f"artifact-{artifact_id}.html"
    assert download.headers["content-disposition"] == (
        f"attachment; filename=\"{name}\"; filename*=UTF-8''{name}"
    )
    assert download.headers["x-content-type-options"] == "nosniff"
    assert download.headers["x-artifact-sha256"] == hashlib.sha256(page).hexdigest()
    # Discussion material never joins the event's collected evidence.
    assert writer.get(f"/v1/events/{cm.event.id}").json()["artifacts"] == []


DOCX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"


@pytest.mark.parametrize(
    "name,data,content_type,accepted",
    [
        ("tiny.txt", b"abc", "text/plain", False),
        ("notes.txt", "café notes".encode(), "text/plain", True),
        # Text that is not UTF-8 is accepted only under a text file name.
        ("notes.txt", b"\xff\xfe\x00 binary", "text/plain", True),
        ("notes.exe", b"\xff\xfe\x00 binary", "text/plain", False),
        (
            "sheet.xls",
            b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1 rest",
            "application/vnd.ms-excel",
            True,
        ),
        ("deck.pptx", b"PK\x03\x04 rest", DOCX, True),
        ("deck.pptx", b"%PDF-1.4 rest", DOCX, False),
        ("photo.gif", b"GIF89a rest", "image/gif", True),
        ("photo.jpg", b"\xff\xd8\xff\xe0 rest", "image/jpeg", True),
        ("tool.exe", b"MZ\x90\x00 rest", "application/x-msdownload", False),
        # Undeclared types are inferred from the file name and checked against it.
        ("report.pdf", b"%PDF-1.4 rest", "application/octet-stream", True),
        ("report.pdf", b"MZ\x90\x00 rest", "application/octet-stream", False),
        ("export.csv", b"a,b\n1,2\n", "application/octet-stream", True),
        ("README", b"plain words", "application/octet-stream", False),
    ],
)
def test_attachments_are_accepted_only_when_their_content_fits_their_type(
    cm, name, data, content_type, accepted
):
    _, writer = cm.member("comment.create", "events.read")

    response = _event_comment(cm, writer, [(name, data, content_type)])

    stored = cm.rows(Artifact, kind="comment_attachment")
    if accepted:
        assert response.status_code == 200, response.text
        assert [(a.content_type, a.meta["filename"]) for a in stored] == [
            (content_type, name)
        ]
    else:
        assert (response.status_code, response.json()["detail"]) == (
            400,
            "Invalid file type: file content does not match declared content-type",
        )
        assert stored == [] and cm.rows(CommentThread) == []


# --- Labels and links ------------------------------------------------------------


@pytest.mark.parametrize(
    "target_type,ref,title,label",
    [
        ("story", "", "Quarterly review", "Story: Quarterly review"),
        ("risk", "Payroll", "", "Risk: Payroll"),
        ("isms_swot", "", "", "SWOT item"),
        ("retired_type", "", "", "Record"),
    ],
    ids=["title-only", "ref-only", "neither", "unknown-type"],
)
def test_thread_labels_use_whichever_parts_the_thread_recorded(
    target_type, ref, title, label
):
    thread = CommentThread(target_type=target_type, target_ref=ref, target_title=title)
    assert threads.thread_label(thread) == label


def test_a_thread_of_an_unknown_type_links_to_the_comments_list():
    thread = CommentThread(
        id=uuid.uuid4(), target_type="retired", target_id=uuid.uuid4()
    )
    assert threads._url(thread) == "/comments.html"
    assert targets.target("retired") is None


@pytest.mark.parametrize("kind", EVERY_TYPE)
def test_each_record_type_names_its_record(cm, kind):
    row = cm.records[kind]
    ref, title = targets.BY_KEY[kind].names(row)
    expected = {
        "event": ("cloud-logs", "Root account sign-in"),
        "risk": ("Payroll database", "Unauthorised export"),
        "pestle_item": ("Legal / External", "Privacy law reform"),
        "story": ("open", "Outage review"),
        "anomaly": ("2026-05-01 09:00 UTC", "Spike in Cloud logs"),
        "isms_document": ("policy", "Access policy"),
        "isms_objective": ("", "Fewer incidents"),
        "isms_asset": ("", "Payroll database"),
        "isms_license": ("", "Office 365"),
        "isms_person": ("CISO", "Ada"),
        "isms_vendor": ("", "Hosting Co"),
        "isms_swot": ("weakness", "Ageing hardware"),
        "isms_legal_item": ("Legal register", "Privacy Act"),
        "isms_effectiveness_measure": ("patch.latency", "Patch latency"),
        "isms_effectiveness_metric": ("2026-05-03", "Patch latency"),
        "isms_meeting": ("2026-05-02", "Security committee"),
    }[kind]
    assert (ref, title) == expected


def test_records_with_sparse_details_still_have_a_name():
    def name(kind, **fields):
        return targets.BY_KEY[kind].names(SimpleNamespace(**fields))

    assert name("event", source=None, summary=None) == ("evidence", "Evidence")
    assert name("risk", asset=None, threat_summary="  ") == ("Risk", "Risk")
    assert name("pestle_item", type="Legal", lens="External", item=None) == (
        "Legal / External",
        "Legal / External",
    )
    assert name("isms_effectiveness_measure", metric_key=None, summary="") == (
        "",
        "Effectiveness measure",
    )
    assert name(
        "isms_effectiveness_metric", recorded_at=datetime(2026, 1, 2), measure=None
    ) == ("2026-01-02", "Effectiveness metric")
    assert name("isms_meeting", date=date(2026, 1, 2), title="") == (
        "2026-01-02",
        "Meeting minutes 2026-01-02",
    )
    assert name("isms_objective", goal="", requirement="Keep logs") == ("", "Keep logs")
    assert name(
        "isms_legal_item", category=SimpleNamespace(name="Privacy"), title="A"
    ) == (
        "Privacy",
        "A",
    )


# --- The rule for one record and the condition for many agree --------------------


PROFILES = [
    (),
    ("events.read",),
    ("risk.read",),
    ("risk.manage",),
    ("pestle.read",),
    ("pestle.manage",),
    ("isms.read",),
    ("isms.manage",),
    ("stories.read",),
    ("stories.manage",),
    ("stories.admin",),
]


@pytest.mark.parametrize(
    "codes", PROFILES, ids=["+".join(c) or "none" for c in PROFILES]
)
def test_list_conditions_admit_exactly_the_records_the_record_rules_admit(cm, codes):
    owner = cm.keen.user(*codes)
    role = IsmsOrgNode(name="Owners " + uuid.uuid4().hex[:6])
    cm.db.add(role)
    cm.db.flush()
    cm.db.add(IsmsOrgNodeUser(org_node_id=role.id, user_id=owner.id))
    cm.db.add(
        IsmsMeetingAttendee(
            meeting_id=cm.records["isms_meeting"].id,
            user_id=owner.id,
            attendance_type="attendee",
        )
    )
    cm.other_risk.risk_owner_role_id = role.id
    cm.records["story"].created_by_user_id = owner.id
    hidden_diary = Event(
        source="diary",
        system="isms",
        summary="Risk linked",
        timestamp=datetime(2026, 3, 1),
        external_id=f"isms-link:risk:{cm.risk.id}",
        raw_pointer={},
        normalized_payload={},
    )
    cm.db.add(hidden_diary)
    cm.db.commit()
    rows = [(kind, cm.records[kind]) for kind in EVERY_TYPE] + [
        ("risk", cm.other_risk),
        ("event", hidden_diary),
    ]
    for kind, row in rows:
        cm.db.add(
            CommentThread(
                target_type=kind,
                target_id=row.id,
                created_at=utc_now_naive(),
                updated_at=utc_now_naive(),
            )
        )
    cm.db.commit()
    cm.db.refresh(owner)
    kinds = targets.TARGETS

    def ids(condition):
        query = select(CommentThread.target_type, CommentThread.target_id).where(
            condition
        )
        return set(cm.db.execute(query).all())

    readable = ids(targets.readable_condition(cm.db, owner, kinds))
    responded = ids(targets.responder_condition(cm.db, owner, kinds))
    for kind, row in rows:
        target = targets.BY_KEY[kind]
        assert ((kind, row.id) in readable) is targets.can_read(
            cm.db, owner, target, row
        ), (kind, row)
        assert ((kind, row.id) in responded) is targets.is_responder(
            cm.db, owner, target, row
        ), (kind, row)
    # An administrator reads and answers everything.
    admin = cm.db.get(User, cm.admin_user.id)
    assert len(ids(targets.readable_condition(cm.db, admin, kinds))) == len(rows)
    assert len(ids(targets.responder_condition(cm.db, admin, kinds))) == len(rows)


def test_a_connection_acting_for_an_owner_owns_nothing(cm):
    owner = cm.keen.user()
    cm.risk.risk_owner_user_id = owner.id
    cm.db.commit()
    owner.scope_limited = True

    assert targets._owned_risks(cm.db, owner) is None
    assert not targets.can_read(cm.db, owner, targets.BY_KEY["risk"], cm.risk)


def test_an_anomaly_thread_names_the_change_and_when_it_started(cm):
    _, writer = cm.member("comment.create", "anomaly.read")
    started = cm.start(writer, "anomaly", "Was this the load test?")
    assert started.status_code == 200, started.text
    (item,) = cm.listed(writer, "mine")
    assert item["target_url"] == (
        f"/anomaly.html?id={cm.records['anomaly'].id}"
        f"&tab=comments&thread={started.json()['thread_id']}"
    )
    (thread,) = cm.rows(CommentThread)
    assert threads.thread_label(thread) == (
        "Anomaly: 2026-05-01 09:00 UTC - Spike in Cloud logs"
    )
