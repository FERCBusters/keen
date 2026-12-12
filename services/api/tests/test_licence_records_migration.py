"""Migration 0076: licences keep files and links, and take comments."""

import uuid

from alembic import command
from sqlalchemy import text

from tests.test_comments_migration import T0, _scalars, _user
from tests.test_link_migrations import release

BEFORE = "0075_asset_management"
AFTER = "0076_licence_records"


def _licence(conn, name="Office 365"):
    licence = uuid.uuid4()
    conn.execute(
        text(
            "INSERT INTO isms_licenses (id, name, description, created_at,"
            " updated_at) VALUES (:id, :name, '', :t, :t)"
        ),
        {"id": licence, "name": name, "t": T0},
    )
    return licence


def _thread(conn, licence, author):
    conn.execute(
        text(
            "INSERT INTO comment_threads (id, target_type, target_id,"
            " created_by_user_id, created_at, updated_at)"
            " VALUES (:id, 'isms_license', :l, :u, :t, :t)"
        ),
        {"id": uuid.uuid4(), "l": licence, "u": author, "t": T0},
    )


def test_a_licence_keeps_files_and_links_and_a_downgrade_queues_its_files():
    with release(BEFORE) as (conn, config):
        licence = _licence(conn)
        kept = _licence(conn, "Jira")
        author = _user(conn, "reader")
        conn.commit()

        command.upgrade(config, AFTER)
        uri = "local://local/licenses/contract.pdf"
        conn.execute(
            text(
                "INSERT INTO isms_license_attachments (id, license_id, filename,"
                " content_type, size_bytes, sha256, storage_uri, uploaded_at)"
                " VALUES (:id, :l, 'contract.pdf', 'application/pdf', 8, :sha,"
                " :uri, :t)"
            ),
            {"id": uuid.uuid4(), "l": licence, "sha": "0" * 64, "uri": uri, "t": T0},
        )
        conn.execute(
            text(
                "INSERT INTO isms_license_urls (id, license_id, title, url)"
                " VALUES (:id, :l, 'Portal', 'https://example.org/portal')"
            ),
            {"id": uuid.uuid4(), "l": licence},
        )
        _thread(conn, licence, author)
        _thread(conn, kept, author)
        conn.commit()

        # Deleting a licence deletes its threads, files and links.
        conn.execute(text("DELETE FROM isms_licenses WHERE id = :id"), {"id": licence})
        conn.commit()
        assert _scalars(conn, "SELECT target_id FROM comment_threads") == [kept]
        assert _scalars(conn, "SELECT count(*) FROM isms_license_attachments") == [0]
        assert _scalars(conn, "SELECT count(*) FROM isms_license_urls") == [0]

        second = _licence(conn, "Slack")
        conn.execute(
            text(
                "INSERT INTO isms_license_attachments (id, license_id, filename,"
                " content_type, size_bytes, sha256, storage_uri, uploaded_at)"
                " VALUES (:id, :l, 'certificate.pdf', 'application/pdf', 8, :sha,"
                " :uri, :t)"
            ),
            {"id": uuid.uuid4(), "l": second, "sha": "0" * 64, "uri": uri, "t": T0},
        )
        conn.commit()

        command.downgrade(config, BEFORE)
        assert _scalars(conn, "SELECT count(*) FROM comment_threads") == [0]
        assert _scalars(conn, "SELECT storage_uri FROM evidence_object_cleanup") == [
            uri
        ]
        for table in ("isms_license_attachments", "isms_license_urls"):
            assert _scalars(conn, f"SELECT to_regclass('{table}')") == [None]
        assert _scalars(
            conn,
            "SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid"
            " WHERE c.relname = 'isms_licenses'"
            " AND c.relnamespace = current_schema()::regnamespace"
            " AND t.tgname = 'comment_threads_cleanup'",
        ) == [0]
        # The licences themselves remain.
        assert sorted(_scalars(conn, "SELECT name FROM isms_licenses")) == [
            "Jira",
            "Slack",
        ]
