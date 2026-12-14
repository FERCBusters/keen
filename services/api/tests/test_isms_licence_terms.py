"""Licence codes and terms, through the assembled application.

A licence may carry a code, kept encrypted and shown only to ISMS managers,
one request at a time, each read recorded; and a term, from whose notice
before its end the owners of its active assets are told, once for each end
date. Readers see whether a code is recorded and where the term stands.
"""

import uuid
from datetime import timedelta

import pytest
from app.api.mcp import changes as mcp_changes
from app.db.models import (
    EntityChangelog,
    InboxItem,
    IsmsLicense,
    IsmsOrgNode,
    IsmsOrgNodeUser,
)
from app.services import review_dates
from app.services.isms import licenses
from app.services.schedules import today_for_schedule
from cryptography.fernet import Fernet
from fastmcp.exceptions import ToolError
from mosp.services import features

# Imported fixture: the assembled application with an in-memory session store.
from tests.test_assembled_authority_regressions import keen, unsafe  # noqa: F401


@pytest.fixture
def lic(keen, monkeypatch):  # noqa: F811 - fixture imported above
    monkeypatch.setenv("KEEN_INTEGRATION_SECRET_KEY", Fernet.generate_key().decode())
    manager_user = keen.user("isms.manage")
    manager = keen.client(manager_user)
    reader = keen.client(keen.user("isms.read"))
    today = today_for_schedule()

    def call(client, method, path, status=200, body=None):
        kwargs = {} if body is None else {"json": body}
        if method != "GET":
            kwargs["headers"] = unsafe(client)
        response = client.request(method, "/v1/isms/" + path, **kwargs)
        assert response.status_code == status, response.text
        return response.json()

    def manage(method, path, body=None, status=200):
        return call(manager, method, path, status, body)

    def owned_asset(licence_id, *owners, status="active"):
        node = IsmsOrgNode(name="Role " + uuid.uuid4().hex[:6], node_type="role")
        keen.db.add(node)
        keen.db.flush()
        for user in owners:
            keen.db.add(IsmsOrgNodeUser(org_node_id=node.id, user_id=user.id))
        keen.db.commit()
        return manage(
            "POST",
            "assets",
            {
                "asset": "Asset " + uuid.uuid4().hex[:6],
                "category_name": "Software",
                "subcategory_name": "Subscriptions",
                "license_id": licence_id,
                "owner_org_node_id": str(node.id),
                "status": status,
            },
        )

    def told(licence_id):
        keen.db.expire_all()
        return sorted(
            str(row.user_id)
            for row in keen.db.query(InboxItem).filter_by(
                kind="license_expiring", subject_id=uuid.UUID(licence_id)
            )
        )

    def history(licence_id):
        keen.db.expire_all()
        return (
            keen.db.query(EntityChangelog)
            .filter_by(entity_type="isms_license", entity_id=uuid.UUID(licence_id))
            .order_by(EntityChangelog.changed_at, EntityChangelog.id)
            .all()
        )

    def row(licence_id):
        keen.db.expire_all()
        return keen.db.get(IsmsLicense, uuid.UUID(licence_id))

    class Lic:
        pass

    out = Lic()
    out.__dict__.update(
        keen=keen,
        db=keen.db,
        manager=manager,
        manager_user=manager_user,
        reader=reader,
        today=today,
        call=call,
        manage=manage,
        owned_asset=owned_asset,
        told=told,
        history=history,
        row=row,
        monkeypatch=monkeypatch,
    )
    return out


def test_a_code_is_kept_encrypted_and_shown_only_to_managers(lic):
    made = lic.manage(
        "POST",
        "licenses",
        {"name": "Office 365", "code": "  ABCD-1234\nEFGH  ", "description": "E3"},
    )
    assert made["has_code"] is True
    assert "code" not in made and "code_encrypted" not in made
    stored = lic.row(made["id"]).code_encrypted
    assert stored and "ABCD" not in stored
    # The history records that a code exists, never the code.
    (created,) = lic.history(made["id"])
    assert created.after_state["has_code"] is True
    assert "ABCD" not in str(created.after_state)

    response = lic.manager.post(
        f"/v1/isms/licenses/{made['id']}/code", headers=unsafe(lic.manager)
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"code": "ABCD-1234\nEFGH"}
    assert response.headers["cache-control"] == "no-store"
    viewed = lic.history(made["id"])[-1]
    assert (viewed.action, viewed.summary) == ("code_viewed", "Licence code viewed")
    assert viewed.after_state["code_viewed_by"] == lic.manager_user.username

    # Readers know a code is recorded, but cannot read it.
    listed = lic.call(lic.reader, "GET", "licenses")["items"]
    assert [(row["name"], row["has_code"]) for row in listed] == [("Office 365", True)]
    lic.call(lic.reader, "POST", f"licenses/{made['id']}/code", 403)

    # Leaving the code out keeps it; an empty code removes it.
    kept = lic.manage("PATCH", f"licenses/{made['id']}", {"description": "E5"})
    assert kept["has_code"] is True
    cleared = lic.manage("PATCH", f"licenses/{made['id']}", {"code": "   "})
    assert cleared["has_code"] is False
    assert lic.row(made["id"]).code_encrypted == ""
    missing = lic.manage("POST", f"licenses/{made['id']}/code", status=404)
    assert missing["detail"] == "No licence code is recorded"


def test_codes_need_the_secret_key_and_the_key_that_sealed_them(lic):
    made = lic.manage("POST", "licenses", {"name": "Adobe", "code": "KEY-1"})
    lic.monkeypatch.setenv(
        "KEEN_INTEGRATION_SECRET_KEY", Fernet.generate_key().decode()
    )
    rotated = lic.manage("POST", f"licenses/{made['id']}/code", status=409)
    assert rotated["detail"] == (
        "The licence code cannot be read with the current key; enter it again"
    )
    lic.monkeypatch.delenv("KEEN_INTEGRATION_SECRET_KEY")
    refused = lic.manage("POST", f"licenses/{made['id']}/code", status=503)
    assert refused["detail"] == licenses.NO_KEY
    refused = lic.manage("PATCH", f"licenses/{made['id']}", {"code": "KEY-2"}, 503)
    assert refused["detail"] == licenses.NO_KEY
    refused = lic.manage("POST", "licenses", {"name": "Zoom", "code": "Z"}, 503)
    assert refused["detail"] == licenses.NO_KEY
    # Without a code, a licence is saved without the key.
    lic.manage("POST", "licenses", {"name": "MIT"})


def test_a_term_shows_where_it_stands_and_refuses_ending_before_it_starts(lic):
    today = lic.today
    made = lic.manage(
        "POST",
        "licenses",
        {
            "name": "Slack",
            "starts_on": (today - timedelta(days=300)).isoformat(),
            "ends_on": (today + timedelta(days=10)).isoformat(),
            "renewal_notice_days": 14,
            "auto_renews": True,
        },
    )
    assert made["term"] == {"status": "due", "days": 10, "label": "Renews in 10 days"}
    assert (made["auto_renews"], made["renewal_notice_days"]) == (True, 14)
    assert "term" not in lic.history(made["id"])[0].after_state
    refused = lic.manage(
        "PATCH",
        f"licenses/{made['id']}",
        {"ends_on": (today - timedelta(days=400)).isoformat()},
        400,
    )
    assert refused["detail"] == "A licence cannot end before it starts"
    lic.manage("PATCH", f"licenses/{made['id']}", {"renewal_notice_days": 400}, 422)
    plain = lic.manage("POST", "licenses", {"name": "GPL-3.0"})
    assert (plain["term"], plain["auto_renews"], plain["renewal_notice_days"]) == (
        None,
        False,
        30,
    )
    # An asset shows its licence's term.
    asset = lic.owned_asset(made["id"])
    assert asset["license_term"]["label"] == "Renews in 10 days"


def test_owners_of_active_assets_are_told_once_for_each_end_date(lic):
    today = lic.today
    owner = lic.keen.user("isms.read")
    retired_owner = lic.keen.user("isms.read")
    made = lic.manage(
        "POST",
        "licenses",
        {"name": "Jira", "ends_on": (today + timedelta(days=40)).isoformat()},
    )
    lic.owned_asset(made["id"], owner, lic.manager_user)
    lic.owned_asset(made["id"], retired_owner, status="retired")
    # Outside its notice, nobody hears.
    assert lic.told(made["id"]) == []

    # Moving the end into its notice tells the active asset's owners, but not
    # the manager who saved it, nor the owner of a retired asset.
    soon = (today + timedelta(days=5)).isoformat()
    lic.manage("PATCH", f"licenses/{made['id']}", {"ends_on": soon})
    assert lic.told(made["id"]) == [str(owner.id)]
    owner_client = lic.keen.client(owner)
    (item,) = owner_client.get("/v1/me/inbox").json()["items"]
    assert (item["summary"], item["title"], item["href"], item["date"]) == (
        "Licence expires soon",
        "Jira",
        f"/license.html?id={made['id']}",
        soon,
    )
    assert item["date_label"] == "Ends"
    # Saving again, or the daily run, tells nobody twice.
    lic.manage("PATCH", f"licenses/{made['id']}", {"description": "Cloud"})
    assert review_dates.tell_due(lic.db, licenses.EXPIRY) == {
        "enabled": True,
        "told": 0,
    }
    assert len(lic.told(made["id"])) == 1

    # A new end date withdraws the notification; the daily run tells it once
    # the new date is within its notice.
    later = (today + timedelta(days=40)).isoformat()
    lic.manage("PATCH", f"licenses/{made['id']}", {"ends_on": later})
    assert lic.told(made["id"]) == []
    assert lic.row(made["id"]).expiry_notified_for is None
    assert review_dates.tell_due(lic.db, licenses.EXPIRY) == {
        "enabled": True,
        "told": 0,
    }
    in_notice = today + timedelta(days=15)
    # Keen itself tells the run's news, so every owner hears, the manager too.
    assert review_dates.tell_due(lic.db, licenses.EXPIRY, today=in_notice) == {
        "enabled": True,
        "told": 2,
    }
    assert lic.told(made["id"]) == sorted([str(owner.id), str(lic.manager_user.id)])

    # Opening the licence's page marks the notification read.
    marked = owner_client.post(
        f"/v1/me/inbox/records/license/{made['id']}/read", headers=unsafe(owner_client)
    )
    assert marked.json() == {"marked": 1}

    # Deleting the licence takes its notifications with it.
    for asset in lic.call(lic.reader, "GET", "assets")["items"]:
        lic.manage("PATCH", f"assets/{asset['id']}", {"license_id": None})
    lic.manage("DELETE", f"licenses/{made['id']}")
    assert lic.told(made["id"]) == []


@pytest.mark.parametrize(
    "renews,days,summary,label",
    [
        (False, -3, "Licence expired", "Ends"),
        (True, -3, "Licence renewal date passed", "Renews"),
        (True, 3, "Licence renews soon", "Renews"),
    ],
)
def test_the_inbox_words_a_licence_by_how_its_term_stands(
    lic, renews, days, summary, label
):
    owner = lic.keen.user("isms.read")
    made = lic.manage(
        "POST",
        "licenses",
        {
            "name": "Licence",
            "ends_on": (lic.today + timedelta(days=days)).isoformat(),
            "auto_renews": renews,
        },
    )
    # Linking an asset whose owners hear brings the notice with it.
    lic.owned_asset(made["id"], owner)
    (item,) = lic.keen.client(owner).get("/v1/me/inbox").json()["items"]
    assert (item["summary"], item["date_label"]) == (summary, label)


def test_the_daily_run_needs_the_asset_register_and_skips_what_went(lic, monkeypatch):
    owner = lic.keen.user("isms.read")
    made = lic.manage(
        "POST",
        "licenses",
        {"name": "Figma", "ends_on": (lic.today + timedelta(days=60)).isoformat()},
    )
    lic.owned_asset(made["id"], owner)
    # A licence without owners in its notice is told once an owner appears.
    unowned = lic.manage(
        "POST",
        "licenses",
        {"name": "Miro", "ends_on": (lic.today + timedelta(days=1)).isoformat()},
    )
    assert review_dates.tell_due(lic.db, licenses.EXPIRY) == {
        "enabled": True,
        "told": 0,
    }
    assert lic.row(unowned["id"]).expiry_notified_for is None
    # Asked about a later day, the run finds the licence within its notice.
    later = lic.today + timedelta(days=45)
    assert review_dates.tell_due(lic.db, licenses.EXPIRY, today=later) == {
        "enabled": True,
        "told": 1,
    }

    gone = lic.manage(
        "POST",
        "licenses",
        {"name": "Notion", "ends_on": (lic.today + timedelta(days=2)).isoformat()},
    )
    checks = []

    def check():
        # The run's first check finds the licence it listed already deleted.
        if not checks:
            lic.db.query(IsmsLicense).filter_by(id=uuid.UUID(gone["id"])).delete()
            lic.db.commit()
        checks.append(1)

    monkeypatch.setattr(review_dates.task_deadline, "check", check)
    assert review_dates.tell_due(lic.db, licenses.EXPIRY) == {
        "enabled": True,
        "told": 0,
    }
    assert checks

    admin = lic.keen.user(role="admin")
    features.update(lic.db, admin, 0, {"assets": False})
    assert review_dates.tell_due(lic.db, licenses.EXPIRY) == {
        "enabled": False,
        "told": 0,
    }


def test_notifications_reach_only_readers_of_the_asset_register(lic):
    owner = lic.keen.user("isms.read")
    stranger = lic.keen.user()
    made = lic.manage(
        "POST",
        "licenses",
        {"name": "GitHub", "ends_on": lic.today.isoformat()},
    )
    lic.owned_asset(made["id"], owner, stranger)
    # Both were told; only the reader can open the licence, so only they see it.
    assert len(lic.told(made["id"])) == 2
    assert len(lic.keen.client(owner).get("/v1/me/inbox").json()["items"]) == 1
    assert lic.keen.client(stranger).get("/v1/me/inbox").json()["items"] == []
    admin = lic.keen.user(role="admin")
    features.update(lic.db, admin, 0, {"assets": False})
    assert lic.keen.client(owner).get("/v1/me/inbox").json()["items"] == []


def test_model_context_protocol_connections_never_set_a_code():
    with pytest.raises(ToolError, match="^A licence has no field code"):
        mcp_changes._payload("licence", {"name": "MIT", "code": "K"}, partial=False)
    assert mcp_changes._payload("licence", {"name": "MIT"}, partial=False) == {
        "name": "MIT"
    }
