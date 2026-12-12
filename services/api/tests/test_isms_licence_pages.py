"""A licence's own page, and the assets that need attention.

A licence is read whole by ISMS readers: the assets naming it with their
owners, its links and its files. Managers change its links and files; the
register filters licences by where their term stands. An asset in use needs
attention while its stock, licence or warranty warns, and the ISMS overview
lists those assets.
"""

import dataclasses
import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
from app.db.models import (
    EntityChangelog,
    IsmsLicense,
    IsmsLicenseAttachment,
    IsmsLicenseUrl,
    IsmsOrgNode,
    IsmsPerson,
    IsmsPersonAsset,
)
from app.services import record_files
from app.services.isms import asset_alerts, licenses
from app.services.schedules import today_for_schedule
from mosp.services import features
from sqlalchemy import text

# Imported fixture: the assembled application with an in-memory session store.
from tests.test_assembled_authority_regressions import keen, unsafe  # noqa: F401

PDF = b"%PDF-1.7\nsynthetic contract"


@pytest.fixture
def lp(keen, tmp_path):  # noqa: F811 - fixture imported above
    manager = keen.client(keen.user("isms.manage"))
    reader = keen.client(keen.user("isms.read"))
    today = today_for_schedule()

    def call(client, method, path, status=200, **kwargs):
        if method != "GET":
            kwargs.setdefault("headers", unsafe(client))
        response = client.request(method, "/v1/isms/" + path, **kwargs)
        assert response.status_code == status, response.text
        return response.json()

    def manage(method, path, body=None, status=200):
        kwargs = {} if body is None else {"json": body}
        return call(manager, method, path, status, **kwargs)

    def read(path, status=200):
        return call(reader, "GET", path, status)

    def licence(name, **body):
        return manage("POST", "licenses", {"name": name, **body})

    def role(name):
        node = IsmsOrgNode(name=name, node_type="role")
        keen.db.add(node)
        keen.db.commit()
        return str(node.id)

    def asset(name, **body):
        return manage(
            "POST",
            "assets",
            {
                "asset": name,
                "category_name": "Software",
                "subcategory_name": "Subscriptions",
                **body,
            },
        )

    def attach(licence_id, *parts, client=None):
        client = client or manager
        return client.post(
            f"/v1/isms/licenses/{licence_id}/attachments",
            files=[("attachments", part) for part in parts],
            headers=unsafe(client),
        )

    def history(licence_id):
        keen.db.expire_all()
        return (
            keen.db.query(EntityChangelog)
            .filter_by(entity_type="isms_license", entity_id=uuid.UUID(licence_id))
            .order_by(EntityChangelog.changed_at, EntityChangelog.id)
            .all()
        )

    def stored():
        root = tmp_path / "licenses"
        return (
            sorted(p for p in root.rglob("*") if p.is_file()) if root.exists() else []
        )

    def queued():
        keen.db.expire_all()
        return [
            uri
            for (uri,) in keen.db.execute(
                text("SELECT storage_uri FROM evidence_object_cleanup ORDER BY id")
            )
        ]

    return SimpleNamespace(
        keen=keen,
        db=keen.db,
        manager=manager,
        reader=reader,
        today=today,
        call=call,
        manage=manage,
        read=read,
        licence=licence,
        role=role,
        asset=asset,
        attach=attach,
        history=history,
        stored=stored,
        queued=queued,
    )


# --- The licence's page -----------------------------------------------------------


def test_a_licence_page_names_its_assets_owners_links_and_files(lp):
    made = lp.licence(
        "Office 365",
        description="E3 seats",
        links=[
            {"title": "Portal", "url": "https://example.org/portal"},
            {"title": "", "url": "https://example.org/invoices"},
        ],
    )
    assert [(link["title"], link["url"]) for link in made["links"]] == [
        ("Portal", "https://example.org/portal"),
        ("", "https://example.org/invoices"),
    ]
    assert (made["assets"], made["attachments"], made["asset_count"]) == ([], [], 0)
    created = lp.history(made["id"])[-1]
    assert created.after_state["links"] == [
        "https://example.org/portal",
        "https://example.org/invoices",
    ]

    owner = lp.role("IT lead")
    lp.asset("Word", license_id=made["id"], owner_org_node_id=owner)
    lp.asset("Excel", license_id=made["id"], status="retired")
    page = lp.read(f"licenses/{made['id']}")
    assert page["asset_count"] == 2
    assert [
        (
            a["name"],
            a["status"],
            a["status_label"],
            (a["owner_org_node"] or {}).get("name"),
        )
        for a in page["assets"]
    ] == [
        ("Excel", "retired", "Retired", None),
        ("Word", "active", "Active", "IT lead"),
    ]
    assert "code" not in page and page["has_code"] is False
    assert page["description"] == "E3 seats"

    # An update without links keeps them; a list replaces them.
    kept = lp.manage("PATCH", f"licenses/{made['id']}", {"description": "E5"})
    assert len(kept["links"]) == 2
    replaced = lp.manage(
        "PATCH",
        f"licenses/{made['id']}",
        {"links": [{"title": "Support", "url": "https://example.org/help"}]},
    )
    assert [link["title"] for link in replaced["links"]] == ["Support"]
    entry = lp.history(made["id"])[-1]
    assert (entry.before_state["links"], entry.after_state["links"]) == (
        ["https://example.org/portal", "https://example.org/invoices"],
        ["https://example.org/help"],
    )
    # Readers neither change links nor read a licence that is not there.
    refused = lp.call(
        lp.reader,
        "PATCH",
        f"licenses/{made['id']}",
        403,
        json={"links": []},
    )
    assert refused["detail"]
    assert lp.read(f"licenses/{uuid.uuid4()}", 404)["detail"] == "License not found"
    assert lp.read("licenses/not-a-uuid", 400)["detail"] == (
        "license_id must be a UUID"
    )


@pytest.mark.parametrize(
    "links, detail",
    [
        ([{"title": "x", "url": "javascript:alert(1)"}], "Value error"),
        ([{"title": "x", "url": "https://example.org", "extra": 1}], "Extra inputs"),
        ([{"title": "x", "url": "https://example.org"}] * 51, "at most 50"),
    ],
)
def test_licence_links_are_checked(lp, links, detail):
    refused = lp.manage("POST", "licenses", {"name": "Bad", "links": links}, 422)
    assert detail in str(refused["detail"])


def test_the_register_filters_licences_by_their_term(lp):
    today = lp.today
    lp.licence("No end")
    lp.licence("Current", ends_on=(today + timedelta(days=90)).isoformat())
    lp.licence(
        "Due",
        ends_on=(today + timedelta(days=10)).isoformat(),
        renewal_notice_days=30,
    )
    lp.licence("Due today", ends_on=today.isoformat(), renewal_notice_days=0)
    lp.licence("Expired", ends_on=(today - timedelta(days=1)).isoformat())

    def names(term=""):
        return [item["name"] for item in lp.read(f"licenses?term={term}")["items"]]

    assert names() == ["Current", "Due", "Due today", "Expired", "No end"]
    assert names("due") == ["Due", "Due today"]
    assert names("expired") == ["Expired"]
    assert names("attention") == ["Due", "Due today", "Expired"]
    listed = lp.read("licenses?term=attention")
    assert listed["total"] == 3
    assert [item["term"]["status"] for item in listed["items"]] == [
        "due",
        "due",
        "expired",
    ]
    assert lp.read("licenses?term=soon", 400)["detail"] == "Unknown licence term"


def test_listed_licences_count_their_assets_at_once(lp):
    made = lp.licence("Slack")
    lp.licence("Zoom")
    lp.asset("Chat", license_id=made["id"])
    lp.asset("Calls", license_id=made["id"])
    counts = {
        item["name"]: item["asset_count"] for item in lp.read("licenses")["items"]
    }
    assert counts == {"Slack": 2, "Zoom": 0}
    meta = lp.read("meta?section=assets")
    assert {item["name"]: item["asset_count"] for item in meta["licenses"]} == counts


# --- Files ----------------------------------------------------------------------


def test_licence_files_are_kept_downloaded_and_removed(lp):
    made = lp.licence("Adobe")
    added = lp.attach(
        made["id"],
        ("contract.pdf", PDF, "application/pdf"),
        ("certificate.pdf", PDF, "application/pdf"),
    )
    assert added.status_code == 200, added.text
    files = added.json()["attachments"]
    assert [f["filename"] for f in files] == ["certificate.pdf", "contract.pdf"]
    assert files[0]["download_url"] == (
        f"/api/v1/isms/licenses/{made['id']}/attachments/{files[0]['id']}/download"
    )
    assert len(lp.stored()) == 2
    entry = lp.history(made["id"])[-1]
    assert (entry.action, sorted(entry.after_state["attachments"])) == (
        "attachments_added",
        ["certificate.pdf", "contract.pdf"],
    )

    download = lp.reader.get(
        f"/v1/isms/licenses/{made['id']}/attachments/{files[0]['id']}/download"
    )
    assert download.status_code == 200, download.text
    assert download.content == PDF
    assert download.headers["content-disposition"].startswith("attachment;")
    assert (
        lp.attach(
            made["id"], ("x.pdf", PDF, "application/pdf"), client=lp.reader
        ).status_code
        == 403
    )
    refused = lp.reader.delete(
        f"/v1/isms/licenses/{made['id']}/attachments/{files[0]['id']}",
        headers=unsafe(lp.reader),
    )
    assert refused.status_code == 403

    removed = lp.manage("DELETE", f"licenses/{made['id']}/attachments/{files[0]['id']}")
    assert [f["filename"] for f in removed["attachments"]] == ["contract.pdf"]
    entry = lp.history(made["id"])[-1]
    assert (entry.action, entry.before_state["attachment"]) == (
        "attachment_removed",
        "certificate.pdf",
    )
    assert len(lp.queued()) == 1

    # A file is reached only through its own licence.
    other = lp.licence("Figma")
    missing = lp.reader.get(
        f"/v1/isms/licenses/{other['id']}/attachments/{files[1]['id']}/download"
    )
    assert (missing.status_code, missing.json()["detail"]) == (
        404,
        "Attachment not found",
    )

    # Deleting the licence queues its remaining files and drops its links.
    lp.manage(
        "PATCH",
        f"licenses/{made['id']}",
        {"links": [{"title": "Portal", "url": "https://example.org/portal"}]},
    )
    lp.manage("DELETE", f"licenses/{made['id']}")
    lp.db.expire_all()
    assert lp.db.query(IsmsLicenseAttachment).count() == 0
    assert lp.db.query(IsmsLicenseUrl).count() == 0
    assert len(lp.queued()) == 2


def test_licence_file_limits_and_a_licence_deleted_while_storing(lp, monkeypatch):
    made = lp.licence("Atlassian")
    monkeypatch.setattr(licenses, "FILES", dataclasses.replace(licenses.FILES, limit=1))
    assert lp.attach(made["id"], ("a.pdf", PDF, "application/pdf")).status_code == 200
    full = lp.attach(made["id"], ("b.pdf", PDF, "application/pdf"))
    assert (full.status_code, full.json()["detail"]) == (
        400,
        "A licence holds up to 1 files",
    )

    gone = lp.licence("Gone")
    store = record_files.put_file

    def storing(*args, **kwargs):
        stored = store(*args, **kwargs)
        lp.db.execute(
            text("DELETE FROM isms_licenses WHERE id = :id"),
            {"id": uuid.UUID(gone["id"])},
        )
        lp.db.commit()
        return stored

    monkeypatch.setattr(record_files, "put_file", storing)
    refused = lp.attach(gone["id"], ("c.pdf", PDF, "application/pdf"))
    assert (refused.status_code, refused.json()["detail"]) == (
        404,
        "License not found",
    )
    lp.db.expire_all()
    assert lp.db.get(IsmsLicense, uuid.UUID(gone["id"])) is None


def test_licence_pages_need_the_asset_register(lp):
    made = lp.licence("Notion")
    features.update(lp.db, lp.keen.user(role="admin"), 0, {"assets": False})
    refused = lp.read(f"licenses/{made['id']}", 404)
    assert refused["detail"] == "This feature is disabled by an administrator."


# --- Attention ------------------------------------------------------------------


def _person_holding(lp, asset_id, units):
    person = IsmsPerson(name="Holder " + uuid.uuid4().hex[:6])
    lp.db.add(person)
    lp.db.flush()
    lp.db.add(
        IsmsPersonAsset(
            person_id=person.id, asset_id=uuid.UUID(asset_id), quantity=units
        )
    )
    lp.db.commit()


def test_an_asset_in_use_shows_why_it_needs_attention(lp):
    today = lp.today
    expired = lp.licence("Expired", ends_on=(today - timedelta(days=2)).isoformat())
    due = lp.licence(
        "Renews", ends_on=(today + timedelta(days=3)).isoformat(), auto_renews=True
    )
    current = lp.licence("Current", ends_on=(today + timedelta(days=200)).isoformat())

    low = lp.asset("Laptops", quantity=3, low_stock_threshold=1, license_id=due["id"])
    _person_holding(lp, low["id"], 2)
    over = lp.asset(
        "Phones",
        quantity=1,
        license_id=expired["id"],
        warranty_expires_on=(today + timedelta(days=5)).isoformat(),
    )
    _person_holding(lp, over["id"], 2)
    fine = lp.asset(
        "Monitors",
        quantity=5,
        low_stock_threshold=1,
        license_id=current["id"],
        warranty_expires_on=(today - timedelta(days=1)).isoformat(),
        status="maintenance",
    )
    retired = lp.asset(
        "Old server",
        license_id=expired["id"],
        warranty_expires_on=(today - timedelta(days=1)).isoformat(),
        status="retired",
    )

    def reasons(asset_id):
        return [
            (r["kind"], r["tone"], r["label"])
            for r in lp.read(f"assets/{asset_id}")["attention"]
        ]

    assert reasons(low["id"]) == [
        ("stock", "warning", "Low stock, 1 of 3 left"),
        ("license", "warning", "Licence renews in 3 days"),
    ]
    assert reasons(over["id"]) == [
        ("stock", "danger", "Over-allocated"),
        ("license", "danger", "Licence expired"),
        ("warranty", "warning", "Warranty expires in 5 days"),
    ]
    assert reasons(fine["id"]) == [("warranty", "danger", "Warranty expired")]
    assert reasons(retired["id"]) == []
    # The register lists the same reasons; a history leaves them out.
    listed = {item["name"]: item["attention"] for item in lp.read("assets")["items"]}
    assert listed["Laptops"] == lp.read(f"assets/{low['id']}")["attention"]
    lp.db.expire_all()
    history = (
        lp.db.query(EntityChangelog)
        .filter_by(entity_type="isms_asset", entity_id=uuid.UUID(low["id"]))
        .first()
    )
    assert "attention" not in history.after_state


def test_the_overview_lists_the_assets_needing_attention(lp, monkeypatch):
    today = lp.today
    expired = lp.licence("Lapsed", ends_on=(today - timedelta(days=1)).isoformat())
    owner = lp.role("Facilities")
    lp.asset(
        "Badge readers",
        warranty_expires_on=(today + timedelta(days=1)).isoformat(),
        owner_org_node_id=owner,
    )
    lp.asset("CAD seats", license_id=expired["id"])
    lp.asset("Adapters", quantity=2, low_stock_threshold=2)
    lp.asset("Desks")
    lp.asset("Retired kit", license_id=expired["id"], status="retired")

    summary = lp.read("summary?section=overview")
    attention = summary["asset_attention"]
    assert attention["total"] == 3
    # Danger first, then by name.
    assert [
        (
            item["name"],
            (item["owner_org_node"] or {}).get("name"),
            [r["label"] for r in item["reasons"]],
        )
        for item in attention["items"]
    ] == [
        ("CAD seats", None, ["Licence expired"]),
        ("Adapters", None, ["Low stock, 2 of 2 left"]),
        ("Badge readers", "Facilities", ["Warranty expires in 1 day"]),
    ]
    monkeypatch.setattr(asset_alerts, "ATTENTION_SHOWN", 1)
    trimmed = lp.read("summary")["asset_attention"]
    assert (trimmed["total"], [i["name"] for i in trimmed["items"]]) == (
        3,
        ["CAD seats"],
    )
    # Other sections, and a register switched off, leave it out.
    assert "asset_attention" not in lp.read("summary?section=objectives")
    features.update(lp.db, lp.keen.user(role="admin"), 0, {"assets": False})
    assert "asset_attention" not in lp.read("summary?section=overview")


def test_attention_reasons_for_stock_without_a_threshold():
    level = asset_alerts.Stock(quantity=4, assigned=1, threshold=None)
    assert asset_alerts.attention("active", level, None, None) == []
    assert asset_alerts.attention("disposed", None, None, None) == []
