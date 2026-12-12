"""Asset management through the assembled application.

An asset records its lifecycle status, model, location, procurement, warranty
and stock, keeps links to outside pages and files such as receipts, and is
assigned to people within its quantity. When an active asset's stock falls to
its threshold its owners are told once, until it recovers. Readers with
isms.read browse all of it, files included; isms.manage changes it.
"""

import uuid
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from app.db.models import (
    EntityChangelog,
    InboxItem,
    IsmsAssetAttachment,
    IsmsOrgNode,
    IsmsOrgNodeUser,
    IsmsPerson,
    IsmsPersonAsset,
    IsmsVendor,
    RiskAsset,
)
from app.services import record_files
from app.services.isms import asset_alerts, asset_stock
from app.services.isms import assets as service
from mosp.services import features
from sqlalchemy import text

# Imported fixture: the assembled application with an in-memory session store.
from tests.test_assembled_authority_regressions import keen, unsafe  # noqa: F401

PDF = b"%PDF-1.7\nsynthetic purchase order"
PNG = b"\x89PNG\r\n\x1a\nsynthetic receipt"


@pytest.fixture
def reg(keen, tmp_path):  # noqa: F811 - fixture imported above
    manager_user = keen.user("isms.manage")
    manager = keen.client(manager_user)
    reader = keen.client(keen.user("isms.read"))

    def call(client, method, path, status=200, **kwargs):
        if method != "GET":
            kwargs.setdefault("headers", unsafe(client))
        response = client.request(method, "/v1/isms/" + path, **kwargs)
        assert response.status_code == status, response.text
        return response.json()

    def manage(method, path, body=None, status=200):
        kwargs = {} if body is None else {"json": body}
        return call(manager, method, path, status, **kwargs)

    def asset(name="Laptop", **body):
        return manage(
            "POST",
            "assets",
            {
                "asset": name,
                "category_name": "Hardware",
                "subcategory_name": "Laptops",
                **body,
            },
        )

    def person(name, user=None):
        row = IsmsPerson(name=name, user_id=user.id if user else None)
        keen.db.add(row)
        keen.db.commit()
        return str(row.id)

    def owners(*users):
        """An organisation chart role held by ``users``, for owning assets."""
        node = IsmsOrgNode(name="Role " + uuid.uuid4().hex[:6], node_type="role")
        keen.db.add(node)
        keen.db.flush()
        for user in users:
            keen.db.add(IsmsOrgNodeUser(org_node_id=node.id, user_id=user.id))
        keen.db.commit()
        return str(node.id)

    def told(kind, subject):
        keen.db.expire_all()
        return sorted(
            str(row.user_id)
            for row in keen.db.query(InboxItem).filter_by(
                kind=kind, subject_id=uuid.UUID(subject)
            )
        )

    def history(asset_id):
        keen.db.expire_all()
        return (
            keen.db.query(EntityChangelog)
            .filter_by(entity_type="isms_asset", entity_id=uuid.UUID(asset_id))
            .order_by(EntityChangelog.changed_at, EntityChangelog.id)
            .all()
        )

    def stored():
        root = tmp_path / "assets"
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
        manager_user=manager_user,
        reader=reader,
        call=call,
        manage=manage,
        asset=asset,
        person=person,
        owners=owners,
        told=told,
        history=history,
        stored=stored,
        queued=queued,
    )


# --- Details --------------------------------------------------------------------


def test_an_asset_records_its_model_location_procurement_warranty_and_links(reg):
    office = reg.manage(
        "POST", "asset-locations", {"name": " Sydney\n office ", "description": "L3"}
    )
    vendor = IsmsVendor(name="Apple")
    reg.db.add(vendor)
    reg.db.commit()
    made = reg.asset(
        "MacBook Pro",
        status="maintenance",
        manufacturer=" Apple ",
        model="A2442",
        era="2021",
        location_id=office["id"],
        vendor_id=str(vendor.id),
        purchased_from="JB Hi-Fi",
        purchase_date="2021-11-02",
        purchase_reference="PO-1042",
        purchase_cost="2499.5",
        purchase_currency="aud",
        warranty_expires_on="2024-11-02",
        links=[
            {"title": " Support\n ticket ", "url": "https://support.example/1"},
            {"url": "https://example.org/spec"},
        ],
    )

    assert office["name"] == "Sydney office"
    assert {
        key: made[key]
        for key in (
            "status",
            "status_label",
            "manufacturer",
            "model",
            "era",
            "location",
            "vendor",
            "purchased_from",
            "purchase_date",
            "purchase_reference",
            "purchase_cost",
            "purchase_currency",
            "warranty_expires_on",
            "quantity",
            "stock",
            "license_term",
            "links",
            "assignments",
            "attachments",
        )
    } == {
        "status": "maintenance",
        "status_label": "In maintenance",
        "manufacturer": "Apple",
        "model": "A2442",
        "era": "2021",
        "location": {"id": office["id"], "name": "Sydney office"},
        "vendor": {"id": str(vendor.id), "name": "Apple"},
        "purchased_from": "JB Hi-Fi",
        "purchase_date": "2021-11-02",
        "purchase_reference": "PO-1042",
        "purchase_cost": "2499.50",
        "purchase_currency": "AUD",
        "warranty_expires_on": "2024-11-02",
        "quantity": None,
        "stock": None,
        "license_term": None,
        "links": [
            {
                "id": made["links"][0]["id"],
                "title": "Support ticket",
                "url": "https://support.example/1",
            },
            {
                "id": made["links"][1]["id"],
                "title": "",
                "url": "https://example.org/spec",
            },
        ],
        "assignments": [],
        "attachments": [],
    }
    # Past its end, the warranty shows as expired.
    assert made["warranty"]["status"] == "expired"
    assert reg.call(reg.reader, "GET", f"assets/{made['id']}") == made

    # The history names the location and vendor, and the links' addresses.
    (created,) = reg.history(made["id"])
    assert created.after_state["location"] == {
        "id": office["id"],
        "name": "Sydney office",
    }
    assert created.after_state["vendor"] == {"id": str(vendor.id), "name": "Apple"}
    assert created.after_state["links"] == [
        "https://support.example/1",
        "https://example.org/spec",
    ]
    for derived in ("stock", "warranty", "license_term", "status_label"):
        assert derived not in created.after_state

    # A save names only what changes; links are replaced as a whole.
    changed = reg.manage(
        "PATCH",
        f"assets/{made['id']}",
        {
            "status": "retired",
            "links": [],
            "location_id": None,
            "purchase_currency": "",
        },
    )
    assert (changed["status"], changed["links"], changed["location"]) == (
        "retired",
        [],
        None,
    )
    assert (changed["model"], changed["purchase_currency"]) == ("A2442", "")
    labels = {change["label"] for change in reg.history(made["id"])[-1].changes}
    assert {"Status", "Supporting links", "Location", "Purchase currency"} <= labels
    # Saving the same values again records nothing.
    reg.manage("PATCH", f"assets/{made['id']}", {"model": "A2442"})
    assert len(reg.history(made["id"])) == 2


@pytest.mark.parametrize(
    "change,status,detail",
    [
        (
            {"purchase_currency": "A$D"},
            400,
            "Currency must be a three-letter code, such as AUD",
        ),
        (
            {"purchase_currency": "ÄUD"},
            400,
            "Currency must be a three-letter code, such as AUD",
        ),
        (
            {"location_id": "00000000-0000-0000-0000-000000000000"},
            400,
            "Unknown location",
        ),
        ({"vendor_id": "00000000-0000-0000-0000-000000000000"}, 400, "Unknown vendor"),
        ({"low_stock_threshold": 2}, 400, "A low-stock threshold needs a quantity"),
        (
            {"quantity": None, "low_stock_threshold": 1},
            400,
            "A low-stock threshold needs a quantity",
        ),
        ({"manufacturer": "x" * 300}, 422, None),
        ({"purchase_cost": -1}, 422, None),
        ({"status": "lost"}, 422, None),
        ({"links": [{"url": "javascript:alert(1)"}]}, 422, None),
    ],
    ids=[
        "currency-symbol",
        "currency-non-ascii",
        "unknown-location",
        "unknown-vendor",
        "threshold-alone",
        "threshold-uncounted",
        "long-manufacturer",
        "negative-cost",
        "unknown-status",
        "script-link",
    ],
)
def test_invalid_details_are_refused_on_create_and_update(reg, change, status, detail):
    original = reg.asset("Kiosk")
    created = reg.manage(
        "POST",
        "assets",
        {
            "asset": "Tablet",
            "category_name": "Hardware",
            "subcategory_name": "Tablets",
            **change,
        },
        status,
    )
    updated = reg.manage("PATCH", f"assets/{original['id']}", change, status)
    if detail:
        assert (created["detail"], updated["detail"]) == (detail, detail)
    assert reg.call(reg.reader, "GET", f"assets/{original['id']}") == original
    assert [a["asset"] for a in reg.call(reg.reader, "GET", "assets")["items"]] == [
        "Kiosk"
    ]


def test_the_register_filters_by_status_location_and_model(reg):
    office = reg.manage("POST", "asset-locations", {"name": "Office"})
    reg.asset("Laptop", model="X1 Carbon", location_id=office["id"])
    reg.asset("Phone", manufacturer="Fairphone", status="retired")

    def listed(**params):
        return [
            a["asset"]
            for a in reg.call(reg.reader, "GET", "assets", params=params)["items"]
        ]

    assert listed(status="retired") == ["Phone"]
    assert listed(location_id=office["id"]) == ["Laptop"]
    assert listed(q="carbon") == ["Laptop"]
    assert listed(q="fairphone") == ["Phone"]
    assert listed(status="") == ["Laptop", "Phone"]
    refused = reg.call(reg.reader, "GET", "assets", 400, params={"status": "lost"})
    assert refused["detail"] == "Unknown asset status"
    refused = reg.call(reg.reader, "GET", "assets", 400, params={"location_id": "x"})
    assert refused["detail"] == "location_id must be a UUID"


# --- Locations ------------------------------------------------------------------


def test_locations_are_listed_renamed_and_deleted_once_empty(reg):
    office = reg.manage("POST", "asset-locations", {"name": "Office"})
    store = reg.manage("POST", "asset-locations", {"name": "Store room"})
    assert office == {
        "id": office["id"],
        "name": "Office",
        "description": "",
        "asset_count": 0,
        "created_at": office["created_at"],
        "updated_at": office["updated_at"],
    }
    refusals = [
        ("POST", "asset-locations", {"name": "OFFICE"}, 400, "Location already exists"),
        ("POST", "asset-locations", {"name": "  "}, 400, "name is required"),
        (
            "PATCH",
            f"asset-locations/{store['id']}",
            {"name": "office"},
            400,
            "Location already exists",
        ),
        (
            "PATCH",
            "asset-locations/not-a-uuid",
            {"name": "x"},
            404,
            "Location not found",
        ),
        ("DELETE", f"asset-locations/{uuid.uuid4()}", None, 404, "Location not found"),
    ]
    for method, path, body, status, detail in refusals:
        assert reg.manage(method, path, body, status)["detail"] == detail, path

    reg.asset("Printer", location_id=office["id"])
    renamed = reg.manage(
        "PATCH", f"asset-locations/{office['id']}", {"name": "Head office"}
    )
    assert (renamed["name"], renamed["asset_count"]) == ("Head office", 1)
    described = reg.manage(
        "PATCH", f"asset-locations/{office['id']}", {"description": "Level 3"}
    )
    assert (described["name"], described["description"]) == ("Head office", "Level 3")
    # The same name, for the location that has it, is no conflict.
    reg.manage("PATCH", f"asset-locations/{office['id']}", {"name": "head office"})

    refused = reg.manage("DELETE", f"asset-locations/{office['id']}", status=400)
    assert refused["detail"] == "Cannot delete a location that holds assets"
    assert reg.manage("DELETE", f"asset-locations/{store['id']}") == {"ok": True}
    listed = reg.call(reg.reader, "GET", "asset-locations")["items"]
    assert [(row["name"], row["asset_count"]) for row in listed] == [("head office", 1)]
    # Readers list locations; only managers change them.
    reg.call(reg.reader, "POST", "asset-locations", 403, json={"name": "Garage"})
    meta = reg.call(reg.reader, "GET", "meta", params={"section": "assets"})
    assert [row["name"] for row in meta["asset_locations"]] == ["head office"]


def test_the_asset_form_offers_vendors_while_their_register_is_on(reg):
    reg.db.add(IsmsVendor(name="Dell"))
    reg.db.commit()
    meta = reg.call(reg.reader, "GET", "meta", params={"section": "assets"})
    assert [row["name"] for row in meta["vendors"]] == ["Dell"]
    admin = reg.keen.user(role="admin")
    features.update(reg.db, admin, 0, {"vendors": False})
    meta = reg.call(reg.reader, "GET", "meta", params={"section": "assets"})
    assert "vendors" not in meta


# --- Stock and assignments --------------------------------------------------------


def test_assignments_draw_on_stock_and_low_stock_tells_the_owners_once(reg):
    owner = reg.keen.user("isms.read")
    deputy = reg.keen.user("isms.read")
    role = reg.owners(owner, deputy, reg.manager_user)
    made = reg.asset(
        "Yubikey", quantity=3, low_stock_threshold=1, owner_org_node_id=role
    )
    assert made["stock"] == {
        "quantity": 3,
        "assigned": 0,
        "available": 3,
        "threshold": 1,
        "low": False,
        "over_allocated": False,
    }
    ada = reg.person("Ada")
    bob = reg.person("Bob")
    path = f"assets/{made['id']}/assignments"

    held = reg.manage(
        "PUT",
        f"{path}/{ada}",
        {"quantity": 1, "assigned_on": "2026-01-05", "notes": " SN 1 "},
    )
    assert held["assignments"] == [
        {
            "person": {"id": ada, "name": "Ada", "position": ""},
            "quantity": 1,
            "assigned_on": "2026-01-05",
            "notes": "SN 1",
        }
    ]
    assert reg.told("asset_stock_low", made["id"]) == []

    # Bob takes the next unit, leaving one: the owners hear, but not the
    # manager who made the change.
    low = reg.manage("PUT", f"{path}/{bob}", {})
    assert low["stock"]["available"] == 1 and low["stock"]["low"]
    assert reg.told("asset_stock_low", made["id"]) == sorted(
        [str(owner.id), str(deputy.id)]
    )
    owner_client = reg.keen.client(owner)
    (item,) = owner_client.get("/v1/me/inbox").json()["items"]
    assert (item["summary"], item["title"], item["href"]) == (
        "Low stock, 1 of 3 left",
        "Yubikey",
        f"/isms-asset.html?id={made['id']}",
    )
    # Changing Bob's units again tells nobody twice.
    reg.manage("PUT", f"{path}/{bob}", {"quantity": 2})
    assert len(reg.told("asset_stock_low", made["id"])) == 2

    # No more than the quantity is assigned, counting Bob's own units once.
    refused = reg.manage("PUT", f"{path}/{ada}", {"quantity": 2}, 400)
    assert refused["detail"] == "Yubikey has 1 of 3 units left to assign"
    refused = reg.manage("PATCH", f"assets/{made['id']}", {"quantity": 2}, 400)
    assert refused["detail"] == "The quantity cannot be less than the 3 units assigned"

    # Taking units back recovers the stock and withdraws the notification, so
    # the next fall is told again.
    recovered = reg.manage("DELETE", f"{path}/{bob}")
    assert recovered["stock"]["available"] == 2
    assert reg.told("asset_stock_low", made["id"]) == []
    reg.manage("PUT", f"{path}/{bob}", {})
    assert len(reg.told("asset_stock_low", made["id"])) == 2

    # The history names who holds how many.
    states = [entry.after_state["assignments"] for entry in reg.history(made["id"])]
    assert states[-1] == ["Ada (1)", "Bob (1)"]
    labels = {change["label"] for change in reg.history(made["id"])[-1].changes}
    assert "Assigned to" in labels

    refused = reg.manage("DELETE", f"{path}/{uuid.uuid4()}", status=404)
    assert refused["detail"] == "This person holds none of this asset"
    refused = reg.manage("PUT", f"{path}/{uuid.uuid4()}", {}, 404)
    assert refused["detail"] == "Person not found"
    reg.call(reg.reader, "PUT", f"{path}/{ada}", 403, json={})


def test_a_single_unit_refusal_and_an_uncounted_asset(reg):
    one = reg.asset("Projector", quantity=1)
    ada, bob = reg.person("Ada"), reg.person("Bob")
    reg.manage("PUT", f"assets/{one['id']}/assignments/{ada}", {})
    refused = reg.manage("PUT", f"assets/{one['id']}/assignments/{bob}", {}, 400)
    assert refused["detail"] == "Projector has 0 of 1 unit left to assign"

    # An asset not counted in stock takes any number of people and units.
    shared = reg.asset("Office wifi")
    for person in (ada, bob):
        reg.manage(
            "PUT", f"assets/{shared['id']}/assignments/{person}", {"quantity": 500}
        )
    assert reg.manage("GET", f"assets/{shared['id']}")["stock"] is None

    # Stopping counting removes the threshold too.
    counted = reg.asset("Monitors", quantity=10, low_stock_threshold=2)
    uncounted = reg.manage("PATCH", f"assets/{counted['id']}", {"quantity": None})
    assert (uncounted["quantity"], uncounted["low_stock_threshold"]) == (None, None)


def test_only_active_assets_with_owners_tell_and_stock_alerts_follow_changes(reg):
    owner = reg.keen.user("isms.read")
    role = reg.owners(owner)
    made = reg.asset("Headsets", quantity=2, low_stock_threshold=0)
    ada = reg.person("Ada")
    reg.manage("PUT", f"assets/{made['id']}/assignments/{ada}", {"quantity": 2})
    # Low, but no one owns it yet: nothing is marked, so owners hear later.
    reg.db.expire_all()
    assert reg.db.get(RiskAsset, uuid.UUID(made["id"])).stock_alerted_at is None
    reg.manage("PATCH", f"assets/{made['id']}", {"owner_org_node_id": role})
    assert reg.told("asset_stock_low", made["id"]) == [str(owner.id)]
    # Retiring it withdraws the notification; a retired asset never tells.
    reg.manage("PATCH", f"assets/{made['id']}", {"status": "retired"})
    assert reg.told("asset_stock_low", made["id"]) == []
    reg.manage("PATCH", f"assets/{made['id']}", {"low_stock_threshold": 1})
    assert reg.told("asset_stock_low", made["id"]) == []
    # Raising the quantity of an active asset above its threshold keeps quiet.
    reg.manage("PATCH", f"assets/{made['id']}", {"status": "active", "quantity": 5})
    assert reg.told("asset_stock_low", made["id"]) == []
    # Deleting the asset removes what anyone was told about it.
    reg.manage("PATCH", f"assets/{made['id']}", {"quantity": 2})
    assert reg.told("asset_stock_low", made["id"]) == [str(owner.id)]
    reg.manage("DELETE", f"assets/{made['id']}")
    assert reg.told("asset_stock_low", made["id"]) == []


def test_the_people_register_assigns_one_unit_within_stock(reg):
    owner = reg.keen.user("isms.read")
    role = reg.owners(owner)
    keys = reg.asset(
        "Door key", quantity=2, low_stock_threshold=0, owner_org_node_id=role
    )
    laptop = reg.asset("Laptop")
    manager = reg.manager

    def save(person_id, asset_ids, status=200, name="Ada"):
        method, path = (
            ("PATCH", f"/v1/isms/people/{person_id}")
            if person_id
            else ("POST", "/v1/isms/people")
        )
        response = manager.request(
            method,
            path,
            json={"name": name, "asset_ids": asset_ids},
            headers=unsafe(manager),
        )
        assert response.status_code in (status, 201 if status == 200 else status), (
            response.text
        )
        return response.json()

    ada = save(None, [keys["id"], laptop["id"]])
    bob = save(None, [keys["id"]], name="Bob")
    assert reg.told("asset_stock_low", keys["id"]) == [str(owner.id)]
    refused = save(None, [keys["id"]], 400, name="Cy")
    assert refused["detail"] == "Door key has 0 of 2 units left to assign"
    # Keeping an asset keeps its units and note; dropping one frees its unit.
    reg.manage(
        "PUT",
        f"assets/{laptop['id']}/assignments/{ada['id']}",
        {"quantity": 2, "notes": "two"},
    )
    save(ada["id"], [laptop["id"]])
    reg.db.expire_all()
    kept = reg.db.get(IsmsPersonAsset, (uuid.UUID(ada["id"]), uuid.UUID(laptop["id"])))
    assert (kept.quantity, kept.notes) == (2, "two")
    assert reg.told("asset_stock_low", keys["id"]) == []
    # The person's page lists the units they hold.
    detail = manager.get(f"/v1/isms/people/{ada['id']}").json()
    assert detail["assets"] == [{"id": laptop["id"], "name": "Laptop", "quantity": 2}]

    # Deleting a person returns their units.
    save(ada["id"], [laptop["id"], keys["id"]])
    assert reg.told("asset_stock_low", keys["id"]) == [str(owner.id)]
    deleted = manager.delete(f"/v1/isms/people/{bob['id']}", headers=unsafe(manager))
    assert deleted.status_code == 204, deleted.text
    assert reg.manage("GET", f"assets/{keys['id']}")["stock"]["available"] == 1
    assert reg.told("asset_stock_low", keys["id"]) == []


def test_assignments_need_the_people_register(reg):
    made = reg.asset("Badge")
    ada = reg.person("Ada")
    admin = reg.keen.user(role="admin")
    features.update(reg.db, admin, 0, {"people": False})
    refused = reg.manager.put(
        f"/v1/isms/assets/{made['id']}/assignments/{ada}",
        json={},
        headers=unsafe(reg.manager),
    )
    assert refused.status_code == 404, refused.text
    # The rest of the register is unaffected.
    assert reg.manage("GET", f"assets/{made['id']}")["asset"] == "Badge"


def test_a_workstation_link_beyond_stock_shows_as_over_allocated(reg):
    made = reg.asset("Workstation", quantity=1)
    for name in ("Ada", "Bob"):
        reg.db.add(
            IsmsPersonAsset(
                person_id=uuid.UUID(reg.person(name)), asset_id=uuid.UUID(made["id"])
            )
        )
    reg.db.commit()
    stock = reg.manage("GET", f"assets/{made['id']}")["stock"]
    assert (stock["available"], stock["over_allocated"]) == (0, True)
    listed = reg.call(reg.reader, "GET", "assets")["items"][0]["stock"]
    assert listed == stock


# --- Files ----------------------------------------------------------------------


def _attach(reg, asset_id, *parts, client=None):
    client = client or reg.manager
    return client.post(
        f"/v1/isms/assets/{asset_id}/attachments",
        files=[("attachments", part) for part in parts],
        headers=unsafe(client),
    )


def test_files_are_kept_downloaded_and_removed(reg):
    made = reg.asset("Server")
    added = _attach(
        reg,
        made["id"],
        ("order.pdf", PDF, "application/pdf"),
        ("receipt.png", PNG, "image/png"),
    )
    assert added.status_code == 200, added.text
    files = added.json()["attachments"]
    assert [(f["filename"], f["size_bytes"]) for f in files] == [
        ("order.pdf", len(PDF)),
        ("receipt.png", len(PNG)),
    ]
    assert files[0]["download_url"] == (
        f"/api/v1/isms/assets/{made['id']}/attachments/{files[0]['id']}/download"
    )
    assert len(reg.stored()) == 2
    entry = reg.history(made["id"])[-1]
    assert (entry.action, entry.after_state["attachments"]) == (
        "attachments_added",
        ["order.pdf", "receipt.png"],
    )

    # Readers download files as attachments with a passive media type.
    download = reg.reader.get(
        f"/v1/isms/assets/{made['id']}/attachments/{files[0]['id']}/download"
    )
    assert download.status_code == 200, download.text
    assert download.content == PDF
    assert download.headers["content-disposition"].startswith("attachment;")
    # Only managers add and remove files.
    assert (
        _attach(
            reg, made["id"], ("x.pdf", PDF, "application/pdf"), client=reg.reader
        ).status_code
        == 403
    )
    refused = reg.reader.delete(
        f"/v1/isms/assets/{made['id']}/attachments/{files[0]['id']}",
        headers=unsafe(reg.reader),
    )
    assert refused.status_code == 403

    removed = reg.manage("DELETE", f"assets/{made['id']}/attachments/{files[0]['id']}")
    assert [f["filename"] for f in removed["attachments"]] == ["receipt.png"]
    assert reg.history(made["id"])[-1].action == "attachment_removed"
    assert len(reg.queued()) == 1

    # A file is reached only through its own asset.
    other = reg.asset("Router")
    missing = reg.reader.get(
        f"/v1/isms/assets/{other['id']}/attachments/{files[1]['id']}/download"
    )
    assert (missing.status_code, missing.json()["detail"]) == (
        404,
        "Attachment not found",
    )
    missing = reg.reader.get(
        f"/v1/isms/assets/{made['id']}/attachments/not-a-uuid/download"
    )
    assert missing.status_code == 404

    # Deleting the asset queues its remaining files.
    reg.manage("DELETE", f"assets/{made['id']}")
    reg.db.expire_all()
    assert reg.db.query(IsmsAssetAttachment).count() == 0
    assert len(reg.queued()) == 2


def test_file_checks_limits_and_storage_failures(reg, monkeypatch):
    made = reg.asset("Firewall")
    page = _attach(reg, made["id"], ("page.pdf", b"<script>", "application/pdf"))
    assert (page.status_code, page.json()["detail"]) == (
        400,
        "Invalid file type: file content does not match declared content-type",
    )
    empty = _attach(reg, made["id"], ("empty.pdf", b"", "application/pdf"))
    assert (empty.status_code, empty.json()["detail"]) == (
        400,
        "Choose a file to attach",
    )
    import dataclasses

    monkeypatch.setattr(service, "FILES", dataclasses.replace(service.FILES, limit=1))
    assert (
        _attach(reg, made["id"], ("a.pdf", PDF, "application/pdf")).status_code == 200
    )
    full = _attach(reg, made["id"], ("b.pdf", PDF, "application/pdf"))
    assert (full.status_code, full.json()["detail"]) == (
        400,
        "An asset holds up to 1 files",
    )
    assert len(reg.queued()) == 1

    (kept,) = reg.manage("GET", f"assets/{made['id']}")["attachments"]

    def unavailable(bucket, key):
        raise OSError(f"cannot open {bucket}/{key} with secret-token")

    monkeypatch.setattr(record_files, "get_object_stream", unavailable)
    failed = reg.reader.get(
        f"/v1/isms/assets/{made['id']}/attachments/{kept['id']}/download"
    )
    assert (failed.status_code, failed.json()["detail"]) == (
        502,
        "Failed to fetch the attachment from storage",
    )
    assert "secret-token" not in failed.text


def test_an_asset_deleted_while_files_are_stored_takes_none(reg, monkeypatch):
    made = reg.asset("Switch")
    store = record_files.put_file

    def storing(*args, **kwargs):
        stored = store(*args, **kwargs)
        reg.db.execute(
            text("DELETE FROM risk_assets WHERE id = :id"),
            {"id": uuid.UUID(made["id"])},
        )
        reg.db.commit()
        return stored

    monkeypatch.setattr(record_files, "put_file", storing)
    refused = _attach(reg, made["id"], ("order.pdf", PDF, "application/pdf"))
    assert (refused.status_code, refused.json()["detail"]) == (404, "Asset not found")
    (written,) = reg.stored()
    assert any(uri.endswith(written.name) for uri in reg.queued())


# --- Alerts ---------------------------------------------------------------------


def test_terms_stand_current_due_or_expired():
    today = date(2026, 6, 1)
    term = asset_alerts.term
    assert term(None, 30, today) is None
    assert term(today + timedelta(days=31), 30, today) == {
        "status": "current",
        "days": 31,
        "label": "Current",
    }
    assert term(today + timedelta(days=30), 30, today)["label"] == "Expires in 30 days"
    assert term(today + timedelta(days=1), 30, today)["label"] == "Expires in 1 day"
    assert term(today, 30, today) == {
        "status": "due",
        "days": 0,
        "label": "Expires today",
    }
    assert term(today, 0, today, renews=True)["label"] == "Renews today"
    assert (
        term(today + timedelta(days=2), 30, today, renews=True)["label"]
        == "Renews in 2 days"
    )
    assert term(today - timedelta(days=1), 30, today) == {
        "status": "expired",
        "days": -1,
        "label": "Expired",
    }
    assert (
        term(today - timedelta(days=1), 30, today, renews=True)["label"]
        == "Renewal date passed"
    )


def test_stock_and_owners_without_records(reg):
    assert asset_alerts.assigned_units(reg.db, []) == {}
    assert asset_alerts.owner_accounts(reg.db, []) == set()
    assert asset_stock.lock_assets(reg.db, []) == {}
    level = asset_alerts.Stock(quantity=2, assigned=1, threshold=None)
    assert (level.available, level.low, level.over) == (1, False, False)
