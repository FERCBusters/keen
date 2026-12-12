"""Migration 0075: asset management, licence terms and their notifications."""

import uuid

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.test_comments_migration import T0, _scalars, _user
from tests.test_link_migrations import release

BEFORE = "0074_anomaly_mute_forever"
AFTER = "0075_asset_management"


def _asset(conn, name="Laptop"):
    category, subcategory, asset = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    conn.execute(
        text(
            "INSERT INTO risk_categories (id, name, created_at, updated_at)"
            " VALUES (:id, :name, :t, :t)"
        ),
        {"id": category, "name": "Hardware " + name, "t": T0},
    )
    conn.execute(
        text(
            "INSERT INTO risk_asset_subcategories (id, category_id, name,"
            " created_at, updated_at) VALUES (:id, :c, 'General', :t, :t)"
        ),
        {"id": subcategory, "c": category, "t": T0},
    )
    conn.execute(
        text(
            "INSERT INTO risk_assets (id, name, category_id, subcategory_id,"
            " license, description, created_at, updated_at)"
            " VALUES (:id, :name, :c, :s, '', '', :t, :t)"
        ),
        {"id": asset, "name": name, "c": category, "s": subcategory, "t": T0},
    )
    return asset


def test_existing_records_take_the_defaults_and_a_downgrade_removes_the_rest():
    with release(BEFORE) as (conn, config):
        asset = _asset(conn)
        person = uuid.uuid4()
        conn.execute(
            text(
                "INSERT INTO isms_people (id, name, email, position, notes,"
                " created_at, updated_at) VALUES (:id, 'Ada', '', '', '', :t, :t)"
            ),
            {"id": person, "t": T0},
        )
        conn.execute(
            text("INSERT INTO isms_person_assets VALUES (:p, :a, 'uses')"),
            {"p": person, "a": asset},
        )
        licence = uuid.uuid4()
        conn.execute(
            text(
                "INSERT INTO isms_licenses (id, name, description, created_at,"
                " updated_at) VALUES (:id, 'MIT', '', :t, :t)"
            ),
            {"id": licence, "t": T0},
        )
        reader = _user(conn, "reader")
        conn.commit()

        command.upgrade(config, AFTER)
        assert conn.execute(
            text(
                "SELECT status, manufacturer, quantity, low_stock_threshold,"
                " location_id FROM risk_assets"
            )
        ).one() == ("active", "", None, None, None)
        assert conn.execute(
            text("SELECT quantity, assigned_on, notes FROM isms_person_assets")
        ).one() == (1, None, "")
        assert conn.execute(
            text(
                "SELECT code_encrypted, ends_on, auto_renews, renewal_notice_days"
                " FROM isms_licenses"
            )
        ).one() == ("", None, False, 30)

        uri = "local://local/assets/order.pdf"
        conn.execute(
            text(
                "INSERT INTO isms_asset_attachments (id, asset_id, filename,"
                " content_type, size_bytes, sha256, storage_uri, uploaded_at)"
                " VALUES (:id, :a, 'order.pdf', 'application/pdf', 8, :sha, :uri, :t)"
            ),
            {"id": uuid.uuid4(), "a": asset, "sha": "0" * 64, "uri": uri, "t": T0},
        )
        conn.execute(
            text(
                "INSERT INTO isms_asset_urls (id, asset_id, title, url)"
                " VALUES (:id, :a, 'Ticket', 'https://example.org/1')"
            ),
            {"id": uuid.uuid4(), "a": asset},
        )
        for kind, subject in (
            ("license_expiring", licence),
            ("asset_stock_low", asset),
            ("audit_started", uuid.uuid4()),
        ):
            conn.execute(
                text(
                    "INSERT INTO inbox_items (id, user_id, kind, subject_id,"
                    " created_at) VALUES (:id, :u, :k, :s, :t)"
                ),
                {"id": uuid.uuid4(), "u": reader, "k": kind, "s": subject, "t": T0},
            )
        conn.commit()

        command.downgrade(config, BEFORE)
        assert _scalars(conn, "SELECT kind FROM inbox_items") == ["audit_started"]
        assert _scalars(conn, "SELECT storage_uri FROM evidence_object_cleanup") == [
            uri
        ]
        assert _scalars(conn, "SELECT to_regclass('isms_asset_attachments')") == [None]
        assert _scalars(conn, "SELECT to_regclass('isms_asset_locations')") == [None]
        columns = set(
            _scalars(
                conn,
                "SELECT column_name FROM information_schema.columns"
                " WHERE table_name = 'risk_assets' AND table_schema = current_schema()",
            )
        )
        assert not {"status", "quantity", "location_id", "era"} & columns
        # The asset, its person and its licence remain.
        assert _scalars(conn, "SELECT count(*) FROM isms_person_assets") == [1]
        assert _scalars(conn, "SELECT name FROM isms_licenses") == ["MIT"]


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE risk_assets SET low_stock_threshold = 1",
        "UPDATE risk_assets SET quantity = -1",
        "UPDATE risk_assets SET status = 'lost'",
        "UPDATE risk_assets SET purchase_cost = -0.01",
        "UPDATE isms_person_assets SET quantity = 0",
        "UPDATE isms_licenses SET starts_on = '2026-02-01', ends_on = '2026-01-01'",
        "UPDATE isms_licenses SET renewal_notice_days = 366",
        "INSERT INTO inbox_items (id, user_id, kind, subject_id, created_at)"
        " SELECT gen_random_uuid(), id, 'licence_gone', id, now() FROM users",
    ],
)
def test_the_schema_refuses_values_the_application_refuses(sql):
    with release(AFTER) as (conn, _config):
        asset = _asset(conn)
        person = uuid.uuid4()
        conn.execute(
            text(
                "INSERT INTO isms_people (id, name, email, position, notes,"
                " created_at, updated_at) VALUES (:id, 'Ada', '', '', '', :t, :t)"
            ),
            {"id": person, "t": T0},
        )
        conn.execute(
            text(
                "INSERT INTO isms_person_assets (person_id, asset_id,"
                " relationship_type) VALUES (:p, :a, 'uses')"
            ),
            {"p": person, "a": asset},
        )
        conn.execute(
            text(
                "INSERT INTO isms_licenses (id, name, description, created_at,"
                " updated_at) VALUES (:id, 'MIT', '', :t, :t)"
            ),
            {"id": uuid.uuid4(), "t": T0},
        )
        _user(conn, "reader")
        # A counted asset may have a threshold.
        conn.execute(
            text("UPDATE risk_assets SET quantity = 2, low_stock_threshold = 0")
        )
        conn.execute(
            text("UPDATE risk_assets SET quantity = NULL, low_stock_threshold = NULL")
        )
        with pytest.raises(IntegrityError):
            conn.execute(text(sql))
