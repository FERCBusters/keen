"""Anomalies through the assembled application.

anomaly.read lists and reads anomalies and the source watches; anomaly.manage
also dismisses them, makes them into stories or incidents (with the permission
that creates that record) and changes a source's sensitivity or mute. A story
or incident is created only when someone settles the anomaly that way. A
dismissed anomaly can be reopened; one made into a story can still be escalated
to an incident. Each change a person makes is kept in the anomaly's changelog.
The open anomalies whose changes have ended are listed apart from those still
going, and can be dismissed together.
"""

import uuid
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from app.core.source_meta import get_source_meta
from app.db.models import (
    Anomaly,
    AnomalyMember,
    AnomalyWatch,
    Event,
    Framework,
    InboxItem,
    Incident,
    IncidentEvent,
    IncidentStory,
    Story,
    StoryItem,
)
from app.services import inbox
from app.services.anomalies import access, records, watches
from mosp.services import features
from mosp.services.errors import DomainError

# Imported fixture: the assembled application with an in-memory session store.
from tests.test_assembled_authority_regressions import keen, unsafe  # noqa: F401

FW = "fw-anomalies"
START = datetime(2026, 10, 10, 9, 0)


@pytest.fixture
def world(keen):  # noqa: F811 - fixture imported above
    db = keen.db
    db.add(Framework(slug=FW))
    spike = [
        Event(
            source="ci",
            summary=f"deploy {n}",
            timestamp=START + timedelta(minutes=n),
            external_id=uuid.uuid4().hex,
            raw_pointer={},
            normalized_payload={},
        )
        for n in range(15)
    ]
    before = [
        Event(
            source="deploys",
            summary=f"release {n}",
            timestamp=START - timedelta(hours=n + 1),
            external_id=uuid.uuid4().hex,
            raw_pointer={},
            normalized_payload={},
        )
        for n in range(12)
    ]
    db.add_all(spike + before)
    anomaly = Anomaly(
        direction="spike",
        status="open",
        started_at=START,
        detected_at=START + timedelta(hours=2),
        updated_at=START + timedelta(hours=2),
        correlated=True,
    )
    drop = Anomaly(
        direction="drop",
        status="open",
        started_at=START - timedelta(hours=1),
        detected_at=START + timedelta(hours=2),
        updated_at=START + timedelta(hours=2),
    )
    db.add_all([anomaly, drop])
    db.flush()
    db.add_all(
        [
            AnomalyMember(
                anomaly_id=anomaly.id,
                source="ci",
                kind="spike",
                started_at=START,
                ended_at=START + timedelta(hours=1),
                observed_events=15,
                expected_events=1.5,
                score=9.25,
            ),
            AnomalyMember(
                anomaly_id=anomaly.id,
                source="web",
                kind="spike",
                started_at=START,
                observed_events=40,
                expected_events=4,
                score=6,
            ),
            AnomalyMember(
                anomaly_id=drop.id,
                source="deploys",
                kind="quiet",
                started_at=START - timedelta(hours=1),
                expected_events=20,
                score=2.4,
            ),
        ]
    )
    db.commit()

    def client(*codes, role="normal"):
        user = keen.user(*codes, role=role)
        session = keen.client(user)
        session.account = user
        return session

    def post(client, action, body, *, anomaly_id=None):
        return client.post(
            f"/v1/anomalies/{anomaly_id or anomaly.id}/{action}?framework={FW}",
            json=body,
            headers=unsafe(client),
        )

    return SimpleNamespace(
        keen=keen,
        db=db,
        client=client,
        post=post,
        anomaly=anomaly,
        drop=drop,
        spike=spike,
        before=before,
    )


def test_readers_list_and_open_anomalies_and_nobody_else_does(world):
    for codes in ((), ("events.read", "incident.read", "stories.read")):
        refused = world.client(*codes).get("/v1/anomalies")
        assert (refused.status_code, refused.json()) == (
            403,
            {"detail": "anomaly.read permission required"},
        )
    assert world.keen.client().get("/v1/anomalies").status_code == 401
    reader = world.client("anomaly.read")
    # Each source is coloured as the reader colours it on the Sources page.
    reader.account.pref_source_colors = {"ci": "#123456"}
    world.db.commit()
    listed = reader.get("/v1/anomalies?status=open")
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert (body["total"], body["can_manage"]) == (2, False)
    item = next(row for row in body["items"] if row["id"] == str(world.anomaly.id))
    assert item["title"] == "Spikes in Ci and Web"
    assert (item["status"], item["state"]) == ("open", "ongoing")
    assert item["correlated"] is True
    assert [(m["source"], m["label"], m["color"]) for m in item["members"]] == [
        ("ci", "Ci", "#123456"),
        ("web", "Web", get_source_meta("web").color),
    ]
    assert item["members"][0]["expected_events"] == 1.5
    assert item["members"][0]["score"] == 9.2
    assert item["members"][1]["ended_at"] is None
    assert reader.get("/v1/anomalies?status=dismissed").json()["items"] == []
    bad = reader.get("/v1/anomalies?status=closed")
    assert (bad.status_code, bad.json()) == (400, {"detail": "Unknown status"})
    one = reader.get(f"/v1/anomalies/{world.anomaly.id}").json()
    assert one["members"] == item["members"]
    assert one["can_manage"] is False
    assert (one["can_make_story"], one["can_make_incident"]) == (False, False)
    assert (one["story"], one["incident"], one["decided_by"]) == (None, None, None)
    for missing in (uuid.uuid4(), "not-an-id"):
        answer = reader.get(f"/v1/anomalies/{missing}")
        assert (answer.status_code, answer.json()) == (
            404,
            {"detail": "Anomaly not found"},
        )


def test_only_managers_settle_and_a_stale_or_settled_anomaly_is_refused(world):
    reader = world.client("anomaly.read")
    refused = world.post(
        reader, "dismiss", {"dismissal": "expected", "expected_version": 1}
    )
    assert (refused.status_code, refused.json()) == (
        403,
        {"detail": "anomaly.manage permission required"},
    )
    manager = world.client("anomaly.manage")
    stale = world.post(
        manager, "dismiss", {"dismissal": "expected", "expected_version": 7}
    )
    assert (stale.status_code, stale.json()) == (
        409,
        {"detail": "This anomaly changed. Reload before saving."},
    )
    done = world.post(
        manager,
        "dismiss",
        {
            "dismissal": "false_positive",
            "note": "  Load test  ",
            "expected_version": 1,
        },
    )
    assert done.status_code == 200, done.text
    body = done.json()
    assert (body["status"], body["dismissal"], body["note"]) == (
        "dismissed",
        "false_positive",
        "Load test",
    )
    assert body["decided_by"] == manager.account.username and body["version"] == 2
    assert (body["can_make_story"], body["can_make_incident"]) == (False, False)
    for action, payload in (
        ("dismiss", {"dismissal": "expected"}),
        ("promote", {"target": "story"}),
        ("promote", {"target": "incident"}),
    ):
        again = world.post(manager, action, {**payload, "expected_version": 2})
        assert (again.status_code, again.json()) == (
            409,
            {"detail": "This anomaly has already been settled"},
        )


def test_a_story_is_made_only_when_settled_that_way_and_escalates_to_an_incident(
    world,
):
    db = world.db
    assert db.query(Story).count() == 0
    no_story_permission = world.client("anomaly.manage", "events.read")
    refused = world.post(
        no_story_permission, "promote", {"target": "story", "expected_version": 1}
    )
    assert (refused.status_code, refused.json()) == (
        403,
        {"detail": "stories.manage permission required"},
    )
    # The refusal leaves the anomaly open and creates nothing.
    db.expire_all()
    assert db.get(Anomaly, world.anomaly.id).status == "open"
    assert db.query(Story).count() == 0
    manager = world.client(
        "anomaly.manage", "stories.manage", "incident.manage", "events.read"
    )
    opened = manager.get(f"/v1/anomalies/{world.anomaly.id}").json()
    assert (opened["can_make_story"], opened["can_make_incident"]) == (True, True)
    made = world.post(
        manager,
        "promote",
        {"target": "story", "title": " Release storm ", "expected_version": 1},
    )
    assert made.status_code == 200, made.text
    body = made.json()
    assert body["status"] == "promoted" and body["story"]["title"] == "Release storm"
    assert (body["can_make_story"], body["can_make_incident"]) == (False, True)
    story = db.get(Story, uuid.UUID(body["story"]["id"]))
    assert "Ci: 15 events from 2026-10-10T09:00 UTC until" in story.summary
    assert "Web: 40 events from 2026-10-10T09:00 UTC, and continues" in story.summary
    assert "do not usually rise and fall together" in story.summary
    items = db.query(StoryItem).filter_by(story_id=story.id).all()
    # The note and the first ten events of the spike.
    assert sorted(item.kind for item in items) == ["event"] * 10 + ["note"]
    spiked = {item.entity_id for item in items if item.kind == "event"}
    assert spiked == {event.id for event in world.spike[:10]}
    # Escalating gathers the story into a new incident.
    escalated = world.post(
        manager, "promote", {"target": "incident", "expected_version": 2}
    )
    assert escalated.status_code == 200, escalated.text
    body = escalated.json()
    incident = db.get(Incident, uuid.UUID(body["incident"]["id"]))
    assert incident.title == "Spikes in Ci and Web"
    assert "<p>Ci: 15 events" in incident.notes
    assert [row.story_id for row in db.query(IncidentStory)] == [story.id]
    assert db.query(IncidentEvent).filter_by(incident_id=incident.id).count() == 10
    assert body["can_make_incident"] is False
    again = world.post(
        manager, "promote", {"target": "incident", "expected_version": 3}
    )
    assert again.status_code == 409
    # A reader without story or incident access sees that they exist only.
    reader = world.client("anomaly.read")
    seen = reader.get(f"/v1/anomalies/{world.anomaly.id}").json()
    assert (seen["story"], seen["incident"]) == ({"withheld": True}, {"withheld": True})
    # Deleting the story leaves the anomaly naming none.
    db.delete(story)
    db.commit()
    assert reader.get(f"/v1/anomalies/{world.anomaly.id}").json()["story"] is None


def test_an_incident_holds_the_events_before_a_drop_its_author_may_read(world):
    db = world.db
    blind = world.client("anomaly.manage", "incident.manage")
    made = world.post(blind, "promote", {"target": "incident", "expected_version": 1})
    assert made.status_code == 200, made.text
    incident_id = uuid.UUID(made.json()["incident"]["id"])
    assert db.query(IncidentEvent).filter_by(incident_id=incident_id).count() == 0
    assert db.query(IncidentStory).count() == 0
    # The last ten events before the drop, for an author who reads evidence.
    reader = world.client("anomaly.manage", "incident.manage", "events.read")
    made = world.post(
        reader,
        "promote",
        {"target": "incident", "expected_version": 1},
        anomaly_id=world.drop.id,
    )
    assert made.status_code == 200, made.text
    incident_id = uuid.UUID(made.json()["incident"]["id"])
    events = {
        row.event_id
        for row in db.query(IncidentEvent).filter_by(incident_id=incident_id)
    }
    assert events == {event.id for event in world.before[:10]}
    assert made.json()["incident"]["title"] == "Deploys went quiet"
    refused = world.post(
        world.client("anomaly.manage"),
        "promote",
        {"target": "incident", "expected_version": 1},
        anomaly_id=uuid.uuid4(),
    )
    assert refused.status_code == 404


def test_titles_name_the_direction_and_the_sources(world):
    def member(source, kind="spike"):
        return AnomalyMember(source=source, kind=kind)

    spike = Anomaly(direction="spike")
    drop = Anomaly(direction="drop")
    # Named before its sources are stored, or outside a session.
    assert (records.title(spike, []), records.title(drop, [])) == ("Spike", "Drop")
    assert records.names(Anomaly(direction="drop", started_at=START)) == (
        "2026-10-10 09:00 UTC",
        "Drop",
    )
    assert records.title(spike, [member("ci")]) == "Spike in Ci"
    assert (
        records.title(spike, [member(s) for s in ("a", "b", "c", "d", "a")])
        == "Spikes in A, B and 2 more"
    )
    assert records.title(drop, [member("a", "quiet")]) == "A went quiet"
    assert (
        records.title(drop, [member("a", "collection_failing")])
        == "Collection failing for A"
    )
    assert (
        records.title(drop, [member("a", "quiet"), member("b", "collection_failing")])
        == "A and B went quiet"
    )


def test_broad_and_continuing_anomalies_say_so_in_their_notes(world):
    row = Anomaly(
        direction="drop",
        started_at=START,
        detected_at=START,
        broad=True,
    )
    lines = records._lines(
        row,
        [
            AnomalyMember(
                source="ci",
                kind="collection_failing",
                started_at=START,
                expected_events=3.4,
            )
        ],
    )
    assert lines[1] == (
        "Ci: collection failing; its last event was at 2026-10-10T09:00 UTC, "
        "where about 3 events are usual over the same hours, and continues."
    )
    assert lines[-1].startswith("Most watched sources changed together")
    plain = Anomaly(direction="spike", started_at=START, detected_at=START)
    assert len(records._lines(plain, [])) == 1


def test_watches_are_read_by_readers_and_changed_by_managers(world):
    reader = world.client("anomaly.read")
    assert reader.get("/v1/anomalies/watches").json() == {"items": []}
    refused = reader.put(
        "/v1/anomalies/watches",
        json={"source": "ci", "sensitivity": "high"},
        headers=unsafe(reader),
    )
    assert (refused.status_code, refused.json()) == (
        403,
        {"detail": "anomaly.manage permission required"},
    )
    manager = world.client("anomaly.manage")

    def put(**body):
        return manager.put("/v1/anomalies/watches", json=body, headers=unsafe(manager))

    saved = put(source="ci", sensitivity="high", mute_hours=24)
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert (body["source"], body["sensitivity"]) == ("ci", "high")
    assert body["muted_until"] is not None and body["evaluated_through"] is None
    assert body["muted_forever"] is False
    row = world.db.get(AnomalyWatch, "ci")
    assert row.updated_by_user_id == manager.account.id
    unmuted = put(source="ci", mute_hours=0).json()
    assert (unmuted["sensitivity"], unmuted["muted_until"]) == ("high", None)
    # Each watched source is named and coloured as the reader's Sources page
    # shows it.
    reader.account.pref_source_colors = {"ci": "#123456"}
    world.db.commit()
    listed = reader.get("/v1/anomalies/watches").json()["items"]
    assert [
        (w["source"], w["label"], w["color"], w["sensitivity"]) for w in listed
    ] == [("ci", "Ci", "#123456", "high")]
    assert manager.get("/v1/anomalies/watches").json()["items"][0]["color"] == (
        get_source_meta("ci").color
    )
    # A source Keen holds no events from has no watch.
    for source in ("nowhere", "   "):
        missing = put(source=source)
        assert missing.status_code in (400, 404)
    assert put(source="nowhere").json() == {"detail": "Source not found"}
    assert put(source="   ").json() == {
        "detail": "source must be between 1 and 64 characters"
    }
    # A timed mute lasts a year at most.
    day, year = (
        datetime.fromisoformat(put(source="ci", mute_hours=hours).json()["muted_until"])
        for hours in (24, 24 * 365)
    )
    assert timedelta(days=364) <= year - day < timedelta(days=364, minutes=1)
    too_long = put(source="ci", mute_hours=24 * 365 + 1)
    assert too_long.status_code == 422


def test_a_source_muted_forever_stays_muted_until_someone_unmutes_it(world):
    manager = world.client("anomaly.manage")

    def put(**body):
        return manager.put("/v1/anomalies/watches", json=body, headers=unsafe(manager))

    assert put(source="ci", mute_hours=6).json()["muted_until"] is not None
    forever = put(source="ci", mute_forever=True).json()
    assert (forever["muted_forever"], forever["muted_until"]) == (True, None)
    row = world.db.get(AnomalyWatch, "ci")
    world.db.refresh(row)
    assert watches.muted(row, datetime(9999, 1, 1))
    # Changing the sensitivity, or sending false, leaves the mute alone.
    kept = put(source="ci", sensitivity="low", mute_forever=False).json()
    assert (kept["sensitivity"], kept["muted_forever"]) == ("low", True)
    listed = manager.get("/v1/anomalies/watches").json()["items"]
    assert [(w["muted_forever"], w["muted_until"]) for w in listed] == [(True, None)]
    # A timed mute replaces it, and unmuting ends either.
    again = put(source="ci", mute_hours=6).json()
    assert again["muted_forever"] is False and again["muted_until"] is not None
    assert put(source="ci", mute_forever=True).json()["muted_forever"] is True
    ended = put(source="ci", mute_hours=0).json()
    assert (ended["muted_forever"], ended["muted_until"]) == (False, None)
    world.db.refresh(row)
    assert not watches.muted(row, datetime(2026, 10, 10))
    # One mute at a time.
    both = put(source="ci", mute_hours=24, mute_forever=True)
    assert both.status_code == 422
    assert "Give mute_hours or mute_forever, not both" in both.text


def test_anomalies_follow_their_feature_switch(world):
    admin = world.client(role="admin")
    assert admin.get("/v1/anomalies").status_code == 200
    me = admin.get("/v1/me").json()
    assert me["can_view_anomalies"] and me["can_manage_anomalies"]
    features.update(world.db, admin.account, 0, {"anomalies": False})
    assert admin.get("/v1/anomalies").status_code == 404
    assert admin.get("/v1/me").json()["can_view_anomalies"] is False


def test_notifications_name_the_anomaly_for_its_readers_only(world):
    db = world.db
    manager = world.client("anomaly.manage")
    for kind in (inbox.ANOMALY_OPENED, inbox.ANOMALY_CORRELATED):
        db.add(
            InboxItem(
                user_id=manager.account.id, kind=kind, subject_id=world.anomaly.id
            )
        )
    db.commit()
    listed = manager.get("/v1/me/inbox").json()["items"]
    assert sorted((item["summary"], item["title"]) for item in listed) == [
        ("Anomaly detected", "Spikes in Ci and Web"),
        ("Sources changed together", "Spikes in Ci and Web"),
    ]
    assert listed[0]["href"] == f"/anomaly.html?id={world.anomaly.id}"
    assert listed[0]["date"] == "2026-10-10"
    # Without anomaly access the notifications are not shown.
    revoked = world.client()
    for kind in (inbox.ANOMALY_OPENED,):
        db.add(
            InboxItem(
                user_id=revoked.account.id, kind=kind, subject_id=world.anomaly.id
            )
        )
    db.commit()
    assert revoked.get("/v1/me/inbox").json()["items"] == []
    # Opening the anomaly, however it was reached, marks both as read.
    path = f"/v1/me/inbox/records/anomaly/{world.anomaly.id}/read"
    opened = manager.post(path, headers=unsafe(manager))
    assert (opened.status_code, opened.json()) == (200, {"marked": 2})
    assert manager.get("/v1/me/inbox/summary").json() == {"unread_count": 0}
    # Someone who cannot open it marks nothing, and theirs waits unread.
    assert revoked.post(path, headers=unsafe(revoked)).json() == {"marked": 0}
    assert db.query(InboxItem).filter_by(user_id=revoked.account.id).one().read_at is (
        None
    )


def test_settling_anomalies_marks_the_settlers_notifications_read_and_no_one_elses(
    world,
):
    """Whoever settles anomalies has dealt with their notifications about
    them, even settling from the list without opening any: dismissing ended
    ones together, dismissing one, or making a story of one. A colleague's
    stay unread."""
    db = world.db
    third = Anomaly(
        direction="drop",
        status="open",
        started_at=START,
        detected_at=START + timedelta(hours=3),
        updated_at=START + timedelta(hours=3),
    )
    db.add(third)
    db.flush()
    _ended(world, world.drop, third)
    manager = world.client("anomaly.manage", "stories.manage")
    colleague = world.client("anomaly.manage")
    for person in (manager, colleague):
        for anomaly in (world.anomaly, world.drop, third):
            for kind in (inbox.ANOMALY_OPENED, inbox.ANOMALY_CORRELATED):
                db.add(
                    InboxItem(
                        user_id=person.account.id, kind=kind, subject_id=anomaly.id
                    )
                )
    db.commit()

    def unread():
        return tuple(
            person.get("/v1/me/inbox/summary").json()["unread_count"]
            for person in (manager, colleague)
        )

    assert unread() == (6, 6)
    together = manager.post(
        f"/v1/anomalies/dismiss-ended?framework={FW}",
        json={
            "dismissal": "expected",
            "anomalies": [{"id": str(world.drop.id), "expected_version": 1}],
        },
        headers=unsafe(manager),
    )
    assert together.status_code == 200, together.text
    assert unread() == (4, 6)
    alone = world.post(
        manager,
        "dismiss",
        {"dismissal": "false_positive", "expected_version": 1},
        anomaly_id=third.id,
    )
    assert alone.status_code == 200, alone.text
    assert unread() == (2, 6)
    story = world.post(manager, "promote", {"target": "story", "expected_version": 1})
    assert story.status_code == 200, story.text
    assert unread() == (0, 6)


def test_each_operation_checks_its_own_permission(world):
    reader = world.keen.user("anomaly.read")
    with pytest.raises(DomainError, match="^anomaly.manage permission required$"):
        records.dismiss(
            anomaly_id=world.anomaly.id,
            payload=records.DismissPayload(dismissal="expected", expected_version=1),
            user=reader,
            db=world.db,
        )
    with pytest.raises(DomainError, match="^anomaly.manage permission required$"):
        watches.update_watch(
            payload=watches.WatchPayload(source="ci"), user=reader, db=world.db
        )
    # An MCP connection reads no anomaly, whatever its account holds.
    manager = world.keen.user("anomaly.manage")
    manager.scope_limited = True
    assert not access.can_read(world.db, manager)
    assert not access.can_manage(world.db, manager)


def test_a_watch_keeps_its_mute_when_only_its_sensitivity_changes(world):
    manager = world.client("anomaly.manage")

    def put(**body):
        answer = manager.put(
            "/v1/anomalies/watches", json=body, headers=unsafe(manager)
        )
        assert answer.status_code == 200, answer.text
        return answer.json()

    muted = put(source="ci", mute_hours=6)["muted_until"]
    assert put(source="ci", sensitivity="low") == {
        "source": "ci",
        "sensitivity": "low",
        "muted_until": muted,
        "muted_forever": False,
        "evaluated_through": None,
    }


def test_an_anomaly_says_when_retention_has_deleted_its_events(world):
    db = world.db
    reader = world.client("anomaly.read")

    def held():
        return reader.get(f"/v1/anomalies/{world.drop.id}").json()["evidence_held"]

    # A continuing change, and one whose events are still held.
    assert held() is True
    member = db.query(AnomalyMember).filter_by(anomaly_id=world.drop.id).one()
    member.ended_at = START
    db.commit()
    assert held() is True
    db.query(Event).filter(Event.source == "deploys").delete()
    db.commit()
    assert held() is False


def test_a_dismissed_anomaly_is_reopened_and_its_changes_are_kept(world):
    reader = world.client("anomaly.read")
    manager = world.client("anomaly.manage", "stories.manage")

    def changelog(client=reader):
        answer = client.get(f"/v1/anomalies/{world.anomaly.id}/changelog")
        assert answer.status_code == 200, answer.text
        return answer.json()["items"]

    assert changelog() == []
    # Only a dismissed anomaly is reopened.
    refused = world.post(manager, "reopen", {"expected_version": 1})
    assert (refused.status_code, refused.json()) == (
        409,
        {"detail": "Only a dismissed anomaly can be reopened"},
    )
    dismissed = world.post(
        manager,
        "dismiss",
        {"dismissal": "expected", "note": "Planned work", "expected_version": 1},
    ).json()
    assert dismissed["can_reopen"] is True
    assert reader.get(f"/v1/anomalies/{world.anomaly.id}").json()["can_reopen"] is (
        False
    )
    denied = world.post(reader, "reopen", {"expected_version": 2})
    assert denied.status_code == 403
    stale = world.post(manager, "reopen", {"expected_version": 1})
    assert stale.status_code == 409
    reopened = world.post(manager, "reopen", {"expected_version": 2})
    assert reopened.status_code == 200, reopened.text
    body = reopened.json()
    assert (body["status"], body["dismissal"], body["note"]) == ("open", None, "")
    assert (body["decided_by"], body["decided_at"], body["version"]) == (None, None, 3)
    assert (body["can_reopen"], body["can_make_story"]) == (False, True)
    # Settled again, as a story this time.
    made = world.post(manager, "promote", {"target": "story", "expected_version": 3})
    assert made.status_code == 200, made.text
    again = world.post(manager, "reopen", {"expected_version": 4})
    assert again.status_code == 409
    entries = changelog()
    assert [entry["summary"] for entry in entries] == [
        "Updated Status, Story",
        "Updated Dismissed as, Note, Status",
        "Updated Dismissed as, Note, Status",
    ]
    assert {entry["changed_by_username"] for entry in entries} == {
        manager.account.username
    }
    assert entries[2]["request_path"] == f"/v1/anomalies/{world.anomaly.id}/dismiss"
    assert entries[2]["entity_title"] == "Spikes in Ci and Web"
    changes = {(c["field"], c["before"], c["after"]) for c in entries[1]["changes"]}
    assert changes == {
        ("dismissal", "Expected", None),
        ("note", "Planned work", None),
        ("status", "Dismissed", "Open"),
    }
    assert {(c["field"], c["after"]) for c in entries[0]["changes"]} == {
        ("status", "Made into a record"),
        ("story", "Made"),
    }
    # The changelog is read as the anomaly is.
    assert world.client().get(f"/v1/anomalies/{world.anomaly.id}/changelog").json() == {
        "detail": "anomaly.read permission required"
    }
    missing = reader.get(f"/v1/anomalies/{uuid.uuid4()}/changelog")
    assert (missing.status_code, missing.json()) == (
        404,
        {"detail": "Anomaly not found"},
    )
    paged = reader.get(f"/v1/anomalies/{world.anomaly.id}/changelog?limit=1&offset=1")
    assert [e["summary"] for e in paged.json()["items"]] == [
        "Updated Dismissed as, Note, Status"
    ]


def _ended(world, *anomalies, at=START + timedelta(hours=3)):
    for anomaly in anomalies:
        anomaly.ended_at = at
    world.db.commit()


def test_open_anomalies_are_listed_as_ended_or_still_going(world):
    _ended(world, world.drop)
    reader = world.client("anomaly.read")

    def listed(query):
        answer = reader.get(f"/v1/anomalies?{query}")
        assert answer.status_code == 200, answer.text
        body = answer.json()
        return [item["id"] for item in body["items"]], body

    ids, body = listed("status=open&ended=true")
    assert ids == [str(world.drop.id)]
    assert [item["state"] for item in body["items"]] == ["awaiting_review"]
    # Every anomaly is counted in its state, whichever are listed.
    counts = {"ongoing": 1, "awaiting_review": 1, "dismissed": 0, "promoted": 0}
    assert (body["total"], body["counts"]) == (1, counts)
    ids, body = listed("status=open&ended=false")
    assert ids == [str(world.anomaly.id)]
    assert [item["state"] for item in body["items"]] == ["ongoing"]
    assert body["counts"] == counts
    assert len(listed("status=open")[0]) == 2
    # A dismissed anomaly that ended is not awaiting review.
    world.drop.status = "dismissed"
    world.db.commit()
    ids, body = listed("ended=true")
    assert ids == [str(world.drop.id)]
    assert [item["state"] for item in body["items"]] == ["dismissed"]
    assert listed("status=open")[1]["counts"] == {
        "ongoing": 1,
        "awaiting_review": 0,
        "dismissed": 1,
        "promoted": 0,
    }
    # Made into a record, whether or not its change ended, it is promoted.
    world.anomaly.status = "promoted"
    world.db.commit()
    assert listed("status=dismissed")[1]["counts"] == {
        "ongoing": 0,
        "awaiting_review": 0,
        "dismissed": 1,
        "promoted": 1,
    }


def test_ended_anomalies_are_dismissed_together_or_not_at_all(world):
    db = world.db
    third = Anomaly(
        direction="drop",
        status="open",
        started_at=START,
        detected_at=START + timedelta(hours=3),
        updated_at=START + timedelta(hours=3),
    )
    db.add(third)
    db.flush()
    db.add(
        AnomalyMember(
            anomaly_id=third.id,
            source="ci",
            kind="quiet",
            started_at=START,
            ended_at=START + timedelta(hours=2),
        )
    )
    _ended(world, world.drop, third)
    reader = world.client("anomaly.read")
    manager = world.client("anomaly.manage")

    def dismiss(client, listed, **change):
        return client.post(
            f"/v1/anomalies/dismiss-ended?framework={FW}",
            json={
                "dismissal": "expected",
                "note": "  Maintenance window  ",
                "anomalies": [
                    {"id": str(row.id), "expected_version": version}
                    for row, version in listed
                ],
                **change,
            },
            headers=unsafe(client),
        )

    both = [(world.drop, 1), (third, 1)]
    refused = dismiss(reader, both)
    assert (refused.status_code, refused.json()) == (
        403,
        {"detail": "anomaly.manage permission required"},
    )
    for listed, answer in (
        (
            [(world.drop, 1), (world.drop, 1)],
            (400, "An anomaly is listed more than once"),
        ),
        ([(world.drop, 1), (Anomaly(id=uuid.uuid4()), 1)], (404, "Anomaly not found")),
        (
            [(world.drop, 1), (third, 2)],
            (409, "This anomaly changed. Reload before saving."),
        ),
        # One whose change continues is reviewed on its own.
        ([(world.drop, 1), (world.anomaly, 1)], (409, "This anomaly is still going")),
    ):
        refused = dismiss(manager, listed)
        assert (refused.status_code, refused.json()) == (
            answer[0],
            {"detail": answer[1]},
        )
    assert dismiss(manager, []).status_code == 422
    assert dismiss(manager, both, dismissal="resolved").status_code == 422
    # Nothing was dismissed by a refused request.
    db.expire_all()
    assert {db.get(Anomaly, world.drop.id).status, third.status} == {"open"}
    done = dismiss(manager, both)
    assert done.status_code == 200, done.text
    assert done.json() == {"dismissed": 2}
    db.expire_all()
    for row in (world.drop, third):
        row = db.get(Anomaly, row.id)
        assert (row.status, row.dismissal, row.note, row.version) == (
            "dismissed",
            "expected",
            "Maintenance window",
            2,
        )
        assert row.decided_by_user_id == manager.account.id
        [entry] = reader.get(f"/v1/anomalies/{row.id}/changelog").json()["items"]
        assert entry["summary"] == "Updated Dismissed as, Note, Status"
        assert entry["request_path"] == "/v1/anomalies/dismiss-ended"
        assert entry["changed_by_username"] == manager.account.username
    # Dismissed already: listing them again is refused.
    again = dismiss(manager, [(world.drop, 2)])
    assert (again.status_code, again.json()) == (
        409,
        {"detail": "This anomaly has already been settled"},
    )
    assert world.anomaly.status == "open"


def test_open_anomalies_need_attention_on_home_for_their_readers(world):
    db = world.db
    dismissed = Anomaly(
        direction="spike",
        status="dismissed",
        started_at=START,
        detected_at=START + timedelta(hours=5),
        updated_at=START,
    )
    db.add(dismissed)
    db.commit()

    def attention(client):
        answer = client.get(f"/v1/home?framework={FW}")
        assert answer.status_code == 200, answer.text
        body = answer.json()
        return body.get("open_anomalies"), [
            (item["label"], item["detail"], item["href"])
            for item in body["attention"]
            if item["kind"] == "anomaly"
        ]

    detail = "Ongoing anomaly · {} detected 2026-10-10 11:00 UTC"
    reader = world.client("anomaly.read")
    count, items = attention(reader)
    assert count == 2
    assert sorted(items) == [
        (
            "Deploys went quiet",
            detail.format("drop"),
            f"/anomaly.html?id={world.drop.id}",
        ),
        (
            "Spikes in Ci and Web",
            detail.format("spike"),
            f"/anomaly.html?id={world.anomaly.id}",
        ),
    ]
    # One whose change has ended awaits review, and says when it ended.
    _ended(world, world.drop, at=START + timedelta(hours=4, minutes=5))
    assert sorted(attention(reader)[1])[0] == (
        "Deploys went quiet",
        "Anomaly awaiting review · drop ended 2026-10-10 13:05 UTC",
        f"/anomaly.html?id={world.drop.id}",
    )
    # At most five, newest first.
    db.query(Anomaly).filter(Anomaly.id == world.drop.id).update(
        {"detected_at": START + timedelta(hours=3)}
    )
    for n in range(5):
        older = Anomaly(
            direction="spike",
            status="open",
            started_at=START,
            detected_at=START - timedelta(days=n + 1),
            updated_at=START,
        )
        db.add(older)
        db.flush()
        db.add(
            AnomalyMember(
                anomaly_id=older.id,
                source="ci",
                kind="spike",
                started_at=START,
                ended_at=START,
            )
        )
    db.commit()
    count, items = attention(reader)
    assert count == 7 and len(items) == 5
    assert items[0][2] == f"/anomaly.html?id={world.drop.id}"
    # Nobody else is told, nor anyone while the feature is off.
    assert attention(world.client("events.read")) == (None, [])
    admin = world.client(role="admin")
    assert attention(admin)[0] == 7
    features.update(db, admin.account, 0, {"anomalies": False})
    assert attention(admin) == (None, [])
