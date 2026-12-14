"""A policy or process's owner and review date, and restoring an earlier text.

A document may name the account that owns it and the date by which it is
reviewed. From the document's notice before that date, the owner is told
through the inbox, once for each date, by the save that makes it due or by
the daily reminder run; the account notification setting decides whether the
owner is also emailed. A new date or owner is told afresh.

An ISMS manager may restore an earlier revision of the text written in Keen:
its text becomes a new revision, so the text it replaces stays in the
history. Requests pass through the assembled application.
"""

import hashlib
import uuid
from datetime import timedelta

import pytest
from app.db.models import (
    EntityChangelog,
    InboxItem,
    IsmsDocument,
    IsmsDocumentRevision,
    NotificationEmail,
    User,
)
from app.services import inbox, review_dates
from app.services.isms import documents
from app.services.schedules import today_for_schedule
from mosp.services import features

# Imported fixtures: the assembled application, and document helpers on it.
from tests.test_assembled_authority_regressions import keen, unsafe  # noqa: F401
from tests.test_isms_documents_api import DOCS, STALE, docs  # noqa: F401

MANAGE = "isms.manage permission required"


def sha(html):
    return hashlib.sha256(html.encode("utf-8")).hexdigest()


def told(fixture, document_id):
    fixture.keen.db.expire_all()
    return sorted(
        str(row.user_id)
        for row in fixture.keen.db.query(InboxItem).filter_by(
            kind="document_review", subject_id=uuid.UUID(document_id)
        )
    )


def run(fixture, today=None):
    return review_dates.tell_due(fixture.keen.db, documents.REVIEW, today=today)


def day(offset):
    return (today_for_schedule() + timedelta(days=offset)).isoformat()


# --- Owner and review date --------------------------------------------------------


def test_a_document_keeps_its_owner_review_date_and_where_the_review_stands(docs):  # noqa: F811
    owner = docs.keen.user("isms.read")
    created = docs.create(
        owner_user_id=str(owner.id), review_due_on=day(40), review_notice_days=14
    )
    assert {
        key: created[key]
        for key in (
            "owner_user_id",
            "review_due_on",
            "review_notice_days",
            "review",
        )
    } == {
        "owner_user_id": str(owner.id),
        "review_due_on": day(40),
        "review_notice_days": 14,
        "review": {"status": "current", "days": 40},
    }
    assert created["owner"]["username"] == owner.username
    assert docs.call(docs.reader, "GET", f"{DOCS}/{created['id']}") == created
    listed = docs.call(docs.reader, "GET", DOCS)["items"]
    assert listed == [created]

    # A document without a review date has no review, and a notice of 30 days.
    plain = docs.create(title="Plain")
    assert (plain["owner"], plain["review_due_on"], plain["review"]) == (
        None,
        None,
        None,
    )
    assert plain["review_notice_days"] == 30

    path = f"{DOCS}/{created['id']}"
    due = docs.call(docs.manager, "PATCH", path, json={"review_due_on": day(3)})
    assert due["review"] == {"status": "due", "days": 3}
    overdue = docs.call(docs.manager, "PATCH", path, json={"review_due_on": day(-2)})
    assert overdue["review"] == {"status": "overdue", "days": -2}
    # A save that names neither keeps the owner and the date.
    kept = docs.call(docs.manager, "PATCH", path, json={"title": "Renamed"})
    assert (kept["owner_user_id"], kept["review_due_on"]) == (str(owner.id), day(-2))

    # The history names each change, and never where the review stands, which
    # moves with the calendar.
    docs.keen.db.expire_all()
    entries = (
        docs.keen.db.query(EntityChangelog)
        .filter_by(entity_id=uuid.UUID(created["id"]))
        .order_by(EntityChangelog.changed_at)
        .all()
    )
    assert entries[1].summary == "Updated Review by"
    assert [change["label"] for change in entries[1].changes] == ["Review by"]
    assert all("review" not in (entry.after_state or {}) for entry in entries)
    noticed = docs.call(docs.manager, "PATCH", path, json={"review_notice_days": 7})
    assert noticed["review_notice_days"] == 7
    docs.keen.db.expire_all()
    latest = (
        docs.keen.db.query(EntityChangelog)
        .filter_by(entity_id=uuid.UUID(created["id"]))
        .order_by(EntityChangelog.changed_at.desc())
        .first()
    )
    assert latest.summary == "Updated Review reminder (days before)"


def test_an_owner_must_be_an_active_account_and_a_notice_within_a_year(docs):  # noqa: F811
    retired = docs.keen.user("isms.read")
    retired.is_active = False
    docs.keen.db.commit()
    original = docs.create()
    for owner in (str(uuid.uuid4()), str(retired.id)):
        for method, path in (("POST", DOCS), ("PATCH", f"{DOCS}/{original['id']}")):
            refused = docs.call(
                docs.manager,
                method,
                path,
                400,
                json={"title": "New", "owner_user_id": owner},
            )
            assert refused["detail"] == "Unknown active owner"
    for days in (-1, 366, None):
        refused = docs.manager.post(
            DOCS,
            json={"title": "New", "review_notice_days": days},
            headers=unsafe(docs.manager),
        )
        assert refused.status_code == 422
    assert docs.create(review_notice_days=365)["review_notice_days"] == 365
    assert docs.create(review_notice_days=0)["review_notice_days"] == 0
    assert docs.call(docs.reader, "GET", DOCS)["total"] == 3


def test_the_owner_is_told_once_for_each_review_date(docs):  # noqa: F811
    owner = docs.keen.user("isms.read")
    created = docs.create(
        owner_user_id=str(owner.id), review_due_on=day(40), review_notice_days=14
    )
    path = f"{DOCS}/{created['id']}"
    # Outside its notice, nobody hears.
    assert told(docs, created["id"]) == []
    assert run(docs) == {"enabled": True, "told": 0}

    # A save that brings the date into its notice tells the owner at once.
    soon = day(5)
    docs.call(docs.manager, "PATCH", path, json={"review_due_on": soon})
    assert told(docs, created["id"]) == [str(owner.id)]
    owner_client = docs.keen.client(owner)
    (item,) = owner_client.get("/v1/me/inbox").json()["items"]
    assert (
        item["kind"],
        item["summary"],
        item["title"],
        item["href"],
        item["date_label"],
        item["date"],
        item["actor"],
    ) == (
        "document_review",
        "Review due soon",
        "Access policy",
        f"/isms-document.html?id={created['id']}",
        "Review by",
        soon,
        docs.manager_user.username,
    )
    # Saving again, or the daily run, tells nobody twice.
    docs.call(docs.manager, "PATCH", path, json={"description": "Reviewed text"})
    assert run(docs) == {"enabled": True, "told": 0}
    assert len(told(docs, created["id"])) == 1

    # A new date withdraws the notification, and the run tells it once the
    # date is within its notice.
    later = day(40)
    docs.call(docs.manager, "PATCH", path, json={"review_due_on": later})
    assert told(docs, created["id"]) == []
    assert docs.row(created["id"]).review_notified_for is None
    assert run(docs) == {"enabled": True, "told": 0}
    assert run(docs, today=today_for_schedule() + timedelta(days=30)) == {
        "enabled": True,
        "told": 1,
    }
    assert docs.row(created["id"]).review_notified_for.isoformat() == later
    (item,) = owner_client.get("/v1/me/inbox").json()["items"]
    # Keen told this one.
    assert item["actor"] is None

    # A new owner is told afresh, and the earlier owner's notification goes.
    successor = docs.keen.user("isms.read")
    docs.call(
        docs.manager,
        "PATCH",
        path,
        json={"owner_user_id": str(successor.id), "review_due_on": day(-1)},
    )
    assert told(docs, created["id"]) == [str(successor.id)]
    (item,) = docs.keen.client(successor).get("/v1/me/inbox").json()["items"]
    assert item["summary"] == "Review overdue"

    # Opening the document's page marks the notification read.
    successor_client = docs.keen.client(successor)
    marked = successor_client.post(
        f"/v1/me/inbox/records/document/{created['id']}/read",
        headers=unsafe(successor_client),
    )
    assert marked.json() == {"marked": 1}

    # Clearing the date withdraws the notification; deleting the document
    # takes any with it.
    docs.call(docs.manager, "PATCH", path, json={"review_due_on": None})
    assert told(docs, created["id"]) == []
    docs.call(docs.manager, "PATCH", path, json={"review_due_on": day(0)})
    assert told(docs, created["id"]) == [str(successor.id)]
    (item,) = successor_client.get("/v1/me/inbox").json()["items"]
    assert item["summary"] == "Review due today"
    docs.call(docs.manager, "DELETE", path)
    assert told(docs, created["id"]) == []


def test_an_owner_who_sets_their_own_date_is_told_by_the_daily_run(docs):  # noqa: F811
    owner_user = docs.keen.user("isms.manage")
    owner = docs.keen.client(owner_user)
    response = owner.post(
        DOCS,
        json={
            "title": "Backup standard",
            "owner_user_id": str(owner_user.id),
            "review_due_on": day(2),
        },
        headers=unsafe(owner),
    )
    assert response.status_code == 200, response.text
    created = response.json()
    # The owner made it due, so the save tells nobody and it stays due.
    assert told(docs, created["id"]) == []
    assert docs.row(created["id"]).review_notified_for is None
    assert run(docs) == {"enabled": True, "told": 1}
    assert told(docs, created["id"]) == [str(owner_user.id)]

    # A document without an owner stays due until it has one.
    unowned = docs.create(title="Unowned", review_due_on=day(-3))
    assert run(docs) == {"enabled": True, "told": 0}
    assert docs.row(unowned["id"]).review_notified_for is None
    reader = docs.keen.user("isms.read")
    docs.call(
        docs.manager,
        "PATCH",
        f"{DOCS}/{unowned['id']}",
        json={"owner_user_id": str(reader.id)},
    )
    assert told(docs, unowned["id"]) == [str(reader.id)]


def test_the_owners_notification_setting_decides_whether_they_are_emailed(
    docs,  # noqa: F811
    monkeypatch,
):
    monkeypatch.setattr(inbox, "smtp_configured", lambda: True)
    db = docs.keen.db
    emailed = docs.keen.user("isms.read")
    in_keen = docs.keen.user("isms.read")
    for account, delivery in ((emailed, "email"), (in_keen, "app")):
        row = db.get(User, account.id)
        row.email = f"{account.username}@example.test"
        row.pref_notification_delivery = delivery
    db.commit()
    for account in (emailed, in_keen):
        docs.create(
            title=f"Policy of {account.username}",
            owner_user_id=str(account.id),
            review_due_on=day(1),
        )
    db.expire_all()
    (mail,) = db.query(NotificationEmail).all()
    assert mail.recipient == f"{emailed.username}@example.test"
    assert mail.subject == f"Keen: Review due soon: Policy of {emailed.username}"
    # Emailed only, the notification is listed as read; kept in Keen, unread.
    items = {item.user_id: item for item in db.query(InboxItem)}
    assert items[emailed.id].read_at is not None
    assert items[in_keen.id].read_at is None


def test_review_notifications_reach_only_isms_readers_and_need_documents(docs):  # noqa: F811
    stranger = docs.keen.user()
    created = docs.create(owner_user_id=str(stranger.id), review_due_on=day(0))
    # The account was told, but cannot open the document, so it sees nothing.
    assert told(docs, created["id"]) == [str(stranger.id)]
    assert docs.keen.client(stranger).get("/v1/me/inbox").json()["items"] == []

    owner = docs.keen.user("isms.read")
    docs.create(owner_user_id=str(owner.id), review_due_on=day(0))
    owner_client = docs.keen.client(owner)
    assert len(owner_client.get("/v1/me/inbox").json()["items"]) == 1
    admin = docs.keen.user(role="admin")
    features.update(docs.keen.db, admin, 0, {"documents": False})
    assert owner_client.get("/v1/me/inbox").json()["items"] == []
    assert run(docs) == {"enabled": False, "told": 0}


def test_the_daily_run_skips_a_document_deleted_after_it_was_listed(docs, monkeypatch):  # noqa: F811
    owner = docs.keen.user("isms.read")
    # Told of nothing on saving: its notice starts on the day itself.
    gone = docs.create(
        title="Gone",
        owner_user_id=str(owner.id),
        review_due_on=day(10),
        review_notice_days=0,
    )
    checks = []

    def check():
        # The run's first check finds the document it listed already deleted.
        if not checks:
            docs.keen.db.query(IsmsDocument).filter_by(
                id=uuid.UUID(gone["id"])
            ).delete()
            docs.keen.db.commit()
        checks.append(1)

    monkeypatch.setattr(review_dates.task_deadline, "check", check)
    assert run(docs, today=today_for_schedule() + timedelta(days=10)) == {
        "enabled": True,
        "told": 0,
    }
    assert checks == [1]


@pytest.mark.parametrize(
    "due,notice,status",
    [
        (None, 30, None),
        (10, 30, {"status": "due", "days": 10}),
        (31, 30, {"status": "current", "days": 31}),
        (0, 0, {"status": "due", "days": 0}),
        (-1, 0, {"status": "overdue", "days": -1}),
    ],
)
def test_a_date_stands_current_due_or_overdue(due, notice, status):
    today = today_for_schedule()
    on = None if due is None else today + timedelta(days=due)
    assert review_dates.standing(on, notice, today) == status


# --- Restoring an earlier revision ------------------------------------------------


def test_restoring_a_revision_saves_its_text_as_a_new_revision(docs):  # noqa: F811
    created = docs.create(content_html="<p>One</p>")
    path = f"{DOCS}/{created['id']}"
    docs.call(
        docs.manager,
        "PATCH",
        path,
        json={"content_html": "<p>Two</p>", "expected_content_version": 1},
    )

    restored = docs.call(
        docs.manager,
        "POST",
        f"{path}/revisions/1/restore",
        json={"expected_content_version": 2},
    )
    assert (restored["content_html"], restored["content_version"]) == (
        "<p>One</p>",
        3,
    )
    editor = str(docs.manager_user.id)
    revisions = docs.call(docs.reader, "GET", path + "/revisions")
    assert [
        (r["version"], r["sha256"], r["created_by_user_id"], r["restored_from_version"])
        for r in revisions
    ] == [
        (3, sha("<p>One</p>"), editor, 1),
        (2, sha("<p>Two</p>"), editor, None),
        (1, sha("<p>One</p>"), editor, None),
    ]
    third = docs.call(docs.reader, "GET", path + "/revisions/3")
    assert (third["content_html"], third["restored_from_version"]) == ("<p>One</p>", 1)
    assert docs.call(docs.reader, "GET", path) == restored

    # The history names the restore and the version it came from.
    docs.keen.db.expire_all()
    entry = (
        docs.keen.db.query(EntityChangelog)
        .filter_by(entity_id=uuid.UUID(created["id"]))
        .order_by(EntityChangelog.changed_at.desc())
        .first()
    )
    assert (entry.action, entry.summary) == (
        "restored",
        "Policy or process text restored",
    )
    assert {
        change["field"]: (change["label"], change["before"], change["after"])
        for change in entry.changes
    } == {
        "content_html": ("Content Html", "<p>Two</p>", "<p>One</p>"),
        "content_version": ("Content Version", 2, 3),
        "restored_from_version": ("Restored from version", None, 1),
    }


def test_a_restore_is_refused_when_stale_unknown_or_unchanged(docs):  # noqa: F811
    created = docs.create(content_html="<p>One</p>")
    path = f"{DOCS}/{created['id']}"
    docs.call(
        docs.manager,
        "PATCH",
        path,
        json={"content_html": "<p>Two</p>", "expected_content_version": 1},
    )
    # Restoring from a page another save has moved on from is refused.
    stale = docs.call(
        docs.manager,
        "POST",
        f"{path}/revisions/1/restore",
        409,
        json={"expected_content_version": 1},
    )
    assert stale["detail"] == STALE
    missing = docs.call(
        docs.manager,
        "POST",
        f"{path}/revisions/9/restore",
        404,
        json={"expected_content_version": 2},
    )
    assert missing["detail"] == "Revision not found"
    unknown = docs.call(
        docs.manager,
        "POST",
        f"{DOCS}/{uuid.uuid4()}/revisions/1/restore",
        404,
        json={"expected_content_version": 2},
    )
    assert unknown["detail"] == "Document not found"
    same = docs.call(
        docs.manager,
        "POST",
        f"{path}/revisions/2/restore",
        409,
        json={"expected_content_version": 2},
    )
    assert same["detail"] == "Version 2 matches the current text"
    refused = docs.reader.post(
        f"{path}/revisions/1/restore",
        json={"expected_content_version": 2},
        headers=unsafe(docs.reader),
    )
    assert (refused.status_code, refused.json()["detail"]) == (403, MANAGE)
    # A restore must name the version its editor opened.
    assert (
        docs.manager.post(
            f"{path}/revisions/1/restore", json={}, headers=unsafe(docs.manager)
        ).status_code
        == 422
    )
    assert docs.call(docs.reader, "GET", path)["content_version"] == 2
    assert docs.changelog(created["id"]) == ["created", "updated"]


def test_restored_text_passes_the_sanitiser_again(docs):  # noqa: F811
    created = docs.create(content_html="<p>One</p>")
    path = f"{DOCS}/{created['id']}"
    # Text stored before the sanitiser refused something it now refuses: the
    # restore keeps a disallowed element's text, as text.
    revision = (
        docs.keen.db.query(IsmsDocumentRevision)
        .filter_by(document_id=uuid.UUID(created["id"]))
        .one()
    )
    revision.content_html = '<p onclick="steal()">Old</p><script>alert(1)</script>'
    docs.keen.db.commit()
    restored = docs.call(
        docs.manager,
        "POST",
        f"{path}/revisions/1/restore",
        json={"expected_content_version": 1},
    )
    assert (restored["content_html"], restored["content_version"]) == (
        "<p>Old</p>alert(1)",
        2,
    )
