"""Every version of the rich text a record keeps, read, compared and restored.

A policy or process's text written in Keen, an incident's notes and a
meeting's agenda, minutes and notes keep their versions the same way, through
app.services.text_revisions: each save that changes the text raises its
version and keeps the text as that version's revision; an earlier revision is
restored as a new one. Who reads a record's revisions is who reads its change
history (the incident's readers, the people named on it among them; ISMS
readers for a meeting, not its attendees), and who restores them is who edits
the record.

A contract refuses a revision made, or kept text or its version changed, any
other way, and shows it would find one. Requests pass through the assembled
application; tests/test_isms_document_reviews.py covers documents.
"""

from __future__ import annotations

import ast
import hashlib
import uuid
from types import SimpleNamespace

import pytest
from app.db.models import (
    EntityChangelog,
    Framework,
    InboxItem,
    IncidentRevision,
    IsmsMeetingRevision,
    TextRevision,
)
from app.db.session import Base
from mosp.services.errors import DomainError

from tests.source_tree import API

# Imported fixture: the assembled application with an in-memory session store.
from tests.test_assembled_authority_regressions import keen, unsafe  # noqa: F401

FW = "fw-revisions"
STALE_INCIDENT = "This incident changed. Reload before saving."
STALE_MEETING = "This meeting changed. Reload before saving."
# The route policy's refusal of a write under /v1/incidents.
GATE = "incident.manage or incident.delete permission required"


def sha(html):
    return hashlib.sha256(html.encode("utf-8")).hexdigest()


# --- One way to keep a version ----------------------------------------------------


def _name(node):
    return getattr(node, "id", getattr(node, "attr", None))


def _declared():
    """Each Kept the application declares, from its source: the revision
    model's name, and the text and version attributes of its record."""
    found = {}
    for path in sorted((API / "app").rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(), str(path))):
            if isinstance(node, ast.Call) and _name(node.func) == "Kept":
                given = {keyword.arg: keyword.value for keyword in node.keywords}
                found[given["revision"].id] = (
                    given["text"].value,
                    given["version"].value,
                )
    return found


def _record_of(model) -> str:
    """The name of the record class a revision model's rows belong to."""
    (column,) = (
        column
        for column in model.__table__.columns
        if column.foreign_keys and column.name != "created_by_user_id"
    )
    (key,) = column.foreign_keys
    table = key.column.table
    (mapper,) = (m for m in Base.registry.mappers if m.local_table is table)
    return mapper.class_.__name__


def _kept(declared):
    """Each revision model's name, with its record's name and the attributes
    the record keeps its text and version in, as ``declared``; a revision
    model no Kept declares has neither."""
    return {
        model.__name__: (_record_of(model), *declared.get(model.__name__, (None, None)))
        for model in TextRevision.__subclasses__()
    }


def _offenders(tree, label, kept):
    """A revision made, or a record's kept text or version assigned, by a
    module other than app/services/text_revisions.py; the text and version
    are looked for in modules that import their record, on any object but a
    class's own (``self.notes`` is a field of that class)."""
    imported = {
        alias.asname or alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
    }
    guarded = {
        attribute
        for record, text, version in kept.values()
        if record in imported
        for attribute in (text, version)
    }
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if _name(node.func) in kept:
                found.add(f"{label}:{node.lineno}")
            if (
                _name(node.func) == "setattr"
                and len(node.args) > 1
                and isinstance(node.args[1], ast.Constant)
                and node.args[1].value in guarded
            ):
                found.add(f"{label}:{node.lineno}")
        targets = (
            node.targets
            if isinstance(node, ast.Assign)
            else [node.target]
            if isinstance(node, (ast.AugAssign, ast.AnnAssign))
            else []
        )
        for target in targets:
            if (
                isinstance(target, ast.Attribute)
                and target.attr in guarded
                and _name(target.value) != "self"
            ):
                found.add(f"{label}:{node.lineno}")
    return found


def test_every_revision_table_is_kept_through_the_shared_module():
    kept = _kept(_declared())
    # The three kinds of record that keep their text, each declared once.
    assert kept == {
        "IsmsDocumentRevision": ("IsmsDocument", "content_html", "content_version"),
        "IncidentRevision": ("Incident", "notes", "notes_version"),
        "IsmsMeetingRevision": (
            "IsmsMeeting",
            "agenda_minutes_notes",
            "minutes_version",
        ),
    }
    shared = API / "app" / "services" / "text_revisions.py"
    found = set()
    for path in sorted((API / "app").rglob("*.py")):
        if path != shared:
            label = path.relative_to(API).as_posix()
            found |= _offenders(ast.parse(path.read_text(), label), label, kept)
    assert found == set()


def test_the_contract_finds_a_hand_made_revision_or_version():
    declared = _declared()
    kept = _kept(declared)
    bad = (
        "from app.db.models import Incident, IncidentRevision\n"
        "def save(db, row):\n"
        "    row.notes = 'x'\n"
        "    row.notes_version += 1\n"
        "    db.add(IncidentRevision(incident_id=row.id))\n"
        "    setattr(row, 'notes', 'y')\n"
    )
    assert _offenders(ast.parse(bad), "bad", kept) == {
        "bad:3",
        "bad:4",
        "bad:5",
        "bad:6",
    }
    # Another record's notes are its own module's business, and a class's
    # own field is not a record's.
    other = (
        "from app.db.models import AuditFinding\ndef save(row):\n    row.notes = 'x'\n"
    )
    assert _offenders(ast.parse(other), "other", kept) == set()
    own = (
        "from app.db.models import Incident\n"
        "class Graph:\n"
        "    def __init__(self):\n"
        "        self.notes: list[str] = []\n"
    )
    assert _offenders(ast.parse(own), "own", kept) == set()
    # A revision table no Kept declares is found too.
    del declared["IncidentRevision"]
    assert _kept(declared)["IncidentRevision"] == ("Incident", None, None)


def test_write_keeps_a_version_only_when_the_text_changes():
    from app.services import text_revisions

    added = []
    db = SimpleNamespace(add=added.append)
    row = SimpleNamespace(id=uuid.uuid4(), notes="<p>One</p>", notes_version=1)
    kept = text_revisions.Kept(
        revision=IncidentRevision,
        owner="incident_id",
        text="notes",
        version="notes_version",
        clean=str,
        noun="incident",
    )
    user = SimpleNamespace(id=uuid.uuid4())
    assert text_revisions.write(db, kept, row, "<p>One</p>", user) is False
    assert (row.notes_version, added) == (1, [])
    assert text_revisions.write(db, kept, row, "<p>Two</p>", user, restored_from=1)
    (revision,) = added
    assert (row.notes, row.notes_version) == ("<p>Two</p>", 2)
    assert (
        revision.incident_id,
        revision.version,
        revision.content_html,
        revision.sha256,
        revision.restored_from_version,
        revision.created_by_user_id,
    ) == (row.id, 2, "<p>Two</p>", sha("<p>Two</p>"), 1, user.id)


# --- Incidents --------------------------------------------------------------------


@pytest.fixture
def incidents(keen):  # noqa: F811 - fixture imported above
    keen.db.add(Framework(slug=FW))
    keen.db.commit()

    def client(*codes):
        user = keen.user(*codes)
        session = keen.client(user)
        session.account = user
        return session

    def call(session, method, path, status=200, **kwargs):
        headers = unsafe(session) if method != "GET" else {}
        answer = session.request(
            method, path, params={"framework": FW}, headers=headers, **kwargs
        )
        assert answer.status_code == status, answer.text
        return answer.json()

    manager = client("incident.manage")
    return SimpleNamespace(keen=keen, client=client, call=call, manager=manager)


def _incident(fixture, **fields):
    return fixture.call(
        fixture.manager,
        "POST",
        "/v1/incidents",
        json={"title": "Mailbox compromise", **fields},
    )


def _save(fixture, incident, **fields):
    return fixture.call(
        fixture.manager,
        "PATCH",
        f"/v1/incidents/{incident['id']}",
        json={"expected_version": incident["version"], **fields},
    )


def test_each_change_of_an_incidents_notes_is_a_numbered_revision(incidents):
    blank = _incident(incidents)
    # An incident without notes has no version of them yet.
    assert blank["notes_version"] == 0
    assert (
        incidents.call(
            incidents.manager, "GET", f"/v1/incidents/{blank['id']}/revisions"
        )
        == []
    )

    incident = _incident(incidents, notes="<p>Seen at 09:00</p>")
    path = f"/v1/incidents/{incident['id']}"
    assert incident["notes_version"] == 1
    second = _save(incidents, incident, notes="<p>Contained at 09:10</p>")
    # A save that leaves the notes as they are keeps their version.
    third = _save(incidents, second, title="Mailbox takeover", notes=second["notes"])
    assert [(r["notes_version"], r["version"]) for r in (second, third)] == [
        (2, 2),
        (2, 3),
    ]
    editor = str(incidents.manager.account.id)
    revisions = incidents.call(incidents.manager, "GET", path + "/revisions")
    assert [
        (r["version"], r["sha256"], r["created_by_user_id"], r["restored_from_version"])
        for r in revisions
    ] == [
        (2, sha("<p>Contained at 09:10</p>"), editor, None),
        (1, sha("<p>Seen at 09:00</p>"), editor, None),
    ]
    first = incidents.call(incidents.manager, "GET", path + "/revisions/1")
    assert (first["version"], first["content_html"]) == (1, "<p>Seen at 09:00</p>")
    missing = incidents.call(incidents.manager, "GET", path + "/revisions/9", 404)
    assert missing["detail"] == "Revision not found"


def test_restoring_notes_saves_them_as_a_new_revision_and_moves_the_incident_on(
    incidents,
):
    incident = _incident(incidents, notes="<p>One</p>", status="in_progress")
    path = f"/v1/incidents/{incident['id']}"
    edited = _save(incidents, incident, notes="<p>Two</p>")

    restored = incidents.call(
        incidents.manager,
        "POST",
        path + "/revisions/1/restore",
        json={"expected_content_version": 2},
    )
    assert (
        restored["notes"],
        restored["notes_version"],
        restored["version"],
        restored["status"],
    ) == ("<p>One</p>", 3, 3, "in_progress")
    newest = incidents.call(incidents.manager, "GET", path + "/revisions")[0]
    assert (newest["version"], newest["restored_from_version"]) == (3, 1)
    # An edit opened before the restore is refused, so it cannot undo it.
    stale = incidents.call(
        incidents.manager,
        "PATCH",
        path,
        409,
        json={"expected_version": edited["version"], "notes": "<p>Lost</p>"},
    )
    assert stale["detail"] == STALE_INCIDENT

    # The history names the restore and the version it came from, and counts
    # the notes without copying them.
    log = incidents.call(incidents.manager, "GET", path + "/changelog")["items"]
    assert (log[0]["action"], log[0]["summary"]) == (
        "restored",
        "Incident text restored",
    )
    incidents.keen.db.expire_all()
    entry = (
        incidents.keen.db.query(EntityChangelog)
        .filter_by(entity_id=uuid.UUID(incident["id"]), action="restored")
        .one()
    )
    assert {
        change["field"]: (change["before"], change["after"]) for change in entry.changes
    } == {
        "notes_version": (2, 3),
        "version": (2, 3),
        "restored_from_version": (None, 1),
    }
    assert "One" not in str(entry.after_state)


def test_an_incident_restore_is_refused_when_stale_unknown_or_unchanged(incidents):
    incident = _incident(incidents, notes="<p>One</p>")
    path = f"/v1/incidents/{incident['id']}"
    _save(incidents, incident, notes="<p>Two</p>")

    def restore(version, expected, status, client=None):
        return incidents.call(
            client or incidents.manager,
            "POST",
            f"{path}/revisions/{version}/restore",
            status,
            json={"expected_content_version": expected},
        )

    assert restore(1, 1, 409)["detail"] == STALE_INCIDENT
    assert restore(9, 2, 404)["detail"] == "Revision not found"
    assert restore(2, 2, 409)["detail"] == "Version 2 matches the current text"
    unknown = incidents.call(
        incidents.manager,
        "POST",
        f"/v1/incidents/{uuid.uuid4()}/revisions/1/restore",
        404,
        json={"expected_content_version": 2},
    )
    assert unknown["detail"] == "Incident not found"
    # A reader is stopped at the gate every incident write passes.
    reader = incidents.client("incident.read")
    refused = restore(1, 2, 403, reader)
    assert refused["detail"] == GATE
    # A restore names the version its editor opened, and nothing else.
    for body in ({}, {"expected_content_version": 2, "notes": "<p>x</p>"}):
        incidents.call(
            incidents.manager, "POST", f"{path}/revisions/1/restore", 422, json=body
        )
    current = incidents.call(incidents.manager, "GET", path)
    assert (current["notes"], current["notes_version"]) == ("<p>Two</p>", 2)


def test_incident_revisions_are_read_by_the_incidents_readers_only(incidents):
    named = incidents.keen.user()
    incident = _incident(incidents, notes="<p>One</p>", other_user_ids=[str(named.id)])
    path = f"/v1/incidents/{incident['id']}"
    # Someone named on the incident reads its notes' versions, as they read
    # its history, and restores none.
    participant = incidents.keen.client(named)
    assert [
        r["version"] for r in incidents.call(participant, "GET", path + "/revisions")
    ] == [1]
    assert incidents.call(participant, "GET", path + "/revisions/1")[
        "content_html"
    ] == ("<p>One</p>")
    refused = incidents.call(
        participant,
        "POST",
        path + "/revisions/1/restore",
        403,
        json={"expected_content_version": 1},
    )
    assert refused["detail"] == GATE
    # Anyone else is told the incident is not there, whether or not it is.
    outsider = incidents.client("events.read")
    for suffix in ("/revisions", "/revisions/1"):
        withheld = incidents.call(outsider, "GET", path + suffix, 404)
        assert withheld["detail"] == "Incident not found"
        absent = incidents.call(
            outsider, "GET", f"/v1/incidents/{uuid.uuid4()}{suffix}", 404
        )
        assert absent == withheld
    reader = incidents.client("incident.read")
    assert len(incidents.call(reader, "GET", path + "/revisions")) == 1


def test_restored_notes_pass_the_sanitiser_and_the_limit_again(incidents, monkeypatch):
    from app.services import incidents as service

    incident = _incident(incidents, notes="<p>One</p>")
    path = f"/v1/incidents/{incident['id']}"
    revision = incidents.keen.db.query(IncidentRevision).one()
    revision.content_html = '<p onclick="steal()">Old</p><script>alert(1)</script>'
    incidents.keen.db.commit()
    restored = incidents.call(
        incidents.manager,
        "POST",
        path + "/revisions/1/restore",
        json={"expected_content_version": 1},
    )
    assert (restored["notes"], restored["notes_version"]) == ("<p>Old</p>alert(1)", 2)
    # Notes too long for a save now are refused by a restore too.
    monkeypatch.setattr(service, "NOTES_MAX", 5)
    too_long = incidents.call(
        incidents.manager,
        "POST",
        path + "/revisions/1/restore",
        400,
        json={"expected_content_version": 2},
    )
    assert too_long["detail"] == "notes is too long"


def test_an_incidents_revisions_go_with_it(incidents):
    incident = _incident(incidents, notes="<p>One</p>")
    deleter = incidents.client("incident.delete", "incident.read")
    answer = deleter.delete(
        f"/v1/incidents/{incident['id']}",
        params={"expected_version": incident["version"]},
        headers=unsafe(deleter),
    )
    assert answer.status_code == 200, answer.text
    incidents.keen.db.expire_all()
    assert incidents.keen.db.query(IncidentRevision).count() == 0


def test_a_restore_needs_incident_manage_past_the_gate(incidents):
    incident = _incident(incidents, notes="<p>One</p>")
    # incident.delete passes the gate for writes, and restores nothing.
    deleter = incidents.client("incident.delete", "incident.read")
    refused = incidents.call(
        deleter,
        "POST",
        f"/v1/incidents/{incident['id']}/revisions/1/restore",
        403,
        json={"expected_content_version": 1},
    )
    assert refused["detail"] == "incident.manage permission required"


def test_the_service_refuses_a_restore_without_manage(incidents):
    from app.services import incidents as service
    from app.services.text_revisions import RestorePayload

    incident = _incident(incidents, notes="<p>One</p>")
    with pytest.raises(DomainError) as refused:
        service.restore_revision(
            incident_id=incident["id"],
            version=1,
            payload=RestorePayload(expected_content_version=1),
            framework=FW,
            user=incidents.keen.user("incident.read"),
            db=incidents.keen.db,
            context=None,
        )
    assert refused.value.status_code == 403


# --- Meetings ---------------------------------------------------------------------


@pytest.fixture
def meetings(keen):  # noqa: F811 - fixture imported above
    keen.db.add(Framework(slug=FW))
    keen.db.commit()
    attendee = keen.user()

    def call(session, method, path, status=200, **kwargs):
        headers = unsafe(session) if method != "GET" else {}
        answer = session.request(
            method, path, params={"framework": FW}, headers=headers, **kwargs
        )
        assert answer.status_code == status, answer.text
        return answer.json()

    manager = keen.client(keen.user("isms.manage"))

    def create(**fields):
        return call(
            manager,
            "POST",
            "/v1/isms/meetings",
            json={
                "title": "Management review",
                "date": "2026-12-01",
                "attendee_user_ids": [str(attendee.id)],
                **fields,
            },
        )

    def save(meeting, status=200, **fields):
        return call(
            manager, "PATCH", f"/v1/isms/meetings/{meeting['id']}", status, json=fields
        )

    return SimpleNamespace(
        keen=keen,
        call=call,
        manager=manager,
        create=create,
        save=save,
        attendee=attendee,
    )


def _told(fixture, meeting):
    fixture.keen.db.expire_all()
    return (
        fixture.keen.db.query(InboxItem)
        .filter_by(kind="meeting_minutes", subject_id=uuid.UUID(meeting["id"]))
        .count()
    )


def test_each_change_of_a_meetings_minutes_is_a_numbered_revision(meetings):
    assert meetings.create()["minutes_version"] == 0
    meeting = meetings.create(agenda_minutes_notes="<p>Agenda</p>")
    path = f"/v1/isms/meetings/{meeting['id']}"
    assert meeting["minutes_version"] == 1
    second = meetings.save(meeting, agenda_minutes_notes="<p>Minutes</p>")
    # A save naming the version it opened is checked against it; the
    # meeting's other fields change without a version of the minutes.
    third = meetings.save(
        second,
        agenda_minutes_notes="<p>Minutes and actions</p>",
        expected_minutes_version=2,
    )
    retitled = meetings.save(third, title="Quarterly review")
    assert [m["minutes_version"] for m in (second, third, retitled)] == [2, 3, 3]
    stale = meetings.save(
        third, 409, agenda_minutes_notes="<p>Lost</p>", expected_minutes_version=2
    )
    assert stale["detail"] == STALE_MEETING
    revisions = meetings.call(meetings.manager, "GET", path + "/revisions")
    assert [(r["version"], r["sha256"]) for r in revisions] == [
        (3, sha("<p>Minutes and actions</p>")),
        (2, sha("<p>Minutes</p>")),
        (1, sha("<p>Agenda</p>")),
    ]
    assert (
        meetings.call(meetings.manager, "GET", path + "/revisions/2")["content_html"]
        == "<p>Minutes</p>"
    )


def test_restoring_minutes_saves_a_new_revision_and_tells_attendees_as_a_save_does(
    meetings,
):
    meeting = meetings.create(agenda_minutes_notes="<p>Minutes</p>")
    path = f"/v1/isms/meetings/{meeting['id']}"
    assert _told(meetings, meeting) == 1
    # The minutes are cleared, and the attendee's notification is kept.
    meetings.keen.db.query(InboxItem).delete()
    meetings.keen.db.commit()
    cleared = meetings.save(meeting, agenda_minutes_notes="")
    assert (cleared["agenda_minutes_notes"], cleared["minutes_version"]) == ("", 2)
    assert _told(meetings, meeting) == 0

    restored = meetings.call(
        meetings.manager,
        "POST",
        path + "/revisions/1/restore",
        json={"expected_content_version": 2},
    )
    assert (restored["agenda_minutes_notes"], restored["minutes_version"]) == (
        "<p>Minutes</p>",
        3,
    )
    # Minutes that appear again are news to the attendees, as after a save.
    assert _told(meetings, meeting) == 1
    newest = meetings.call(meetings.manager, "GET", path + "/revisions")[0]
    assert (newest["version"], newest["restored_from_version"]) == (3, 1)
    log = meetings.call(
        meetings.manager, "GET", f"/v1/isms/meeting/{meeting['id']}/changelog"
    )
    assert (log["items"][0]["action"], log["items"][0]["summary"]) == (
        "restored",
        "Meeting minutes text restored",
    )
    # Restoring over minutes that were there tells no one again.
    meetings.call(
        meetings.manager,
        "POST",
        path + "/revisions/2/restore",
        json={"expected_content_version": 3},
    )
    meetings.call(
        meetings.manager,
        "POST",
        path + "/revisions/3/restore",
        json={"expected_content_version": 4},
    )
    assert _told(meetings, meeting) == 1


def test_meeting_revisions_are_for_isms_readers_and_restores_for_managers(meetings):
    meeting = meetings.create(agenda_minutes_notes="<p>One</p>")
    path = f"/v1/isms/meetings/{meeting['id']}"
    meetings.save(meeting, agenda_minutes_notes="<p>Two</p>")
    # An attendee reads the minutes, but not their versions, as they do not
    # read the meeting's change history.
    attendee = meetings.keen.client(meetings.attendee)
    assert meetings.call(attendee, "GET", path)["agenda_minutes_notes"] == "<p>Two</p>"
    for suffix in ("/revisions", "/revisions/1"):
        refused = meetings.call(attendee, "GET", path + suffix, 403)
        assert refused["detail"] == "isms.read permission required"
    reader = meetings.keen.client(meetings.keen.user("isms.read"))
    assert len(meetings.call(reader, "GET", path + "/revisions")) == 2
    refused = meetings.call(
        reader,
        "POST",
        path + "/revisions/1/restore",
        403,
        json={"expected_content_version": 2},
    )
    assert refused["detail"] == "isms.manage permission required"


def test_a_meeting_restore_is_refused_when_stale_unknown_or_unchanged(meetings):
    meeting = meetings.create(agenda_minutes_notes="<p>One</p>")
    path = f"/v1/isms/meetings/{meeting['id']}"
    meetings.save(meeting, agenda_minutes_notes="<p>Two</p>")

    def restore(target, version, expected, status):
        return meetings.call(
            meetings.manager,
            "POST",
            f"{target}/revisions/{version}/restore",
            status,
            json={"expected_content_version": expected},
        )

    assert restore(path, 1, 1, 409)["detail"] == STALE_MEETING
    assert restore(path, 7, 2, 404)["detail"] == "Revision not found"
    assert restore(path, 2, 2, 409)["detail"] == "Version 2 matches the current text"
    unknown = f"/v1/isms/meetings/{uuid.uuid4()}"
    assert restore(unknown, 1, 2, 404)["detail"] == "Meeting not found"
    for suffix in ("/revisions", "/revisions/1"):
        missing = meetings.call(meetings.manager, "GET", unknown + suffix, 404)
        assert missing["detail"] == "Meeting not found"
    assert meetings.call(meetings.manager, "GET", path)["minutes_version"] == 2


def test_a_meetings_revisions_go_with_it(meetings):
    meeting = meetings.create(agenda_minutes_notes="<p>One</p>")
    meetings.call(meetings.manager, "DELETE", f"/v1/isms/meetings/{meeting['id']}")
    meetings.keen.db.expire_all()
    assert meetings.keen.db.query(IsmsMeetingRevision).count() == 0
