"""Migration 0080: documents gain an owner and a review date, revisions record
restores, and the inbox tells owners of a review."""

import uuid
from datetime import date

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.test_comments_migration import T0, _scalars, _user
from tests.test_link_migrations import release

BEFORE = "0079_event_connection_search"
AFTER = "0080_document_reviews"


def _document(conn, title="Access policy"):
    document = uuid.uuid4()
    conn.execute(
        text(
            "INSERT INTO isms_documents (id, title, document_type, description,"
            " tags, content_html, content_version, created_at, updated_at)"
            " VALUES (:id, :title, 'policy', '', '[]', '<p>One</p>', 1, :t, :t)"
        ),
        {"id": document, "title": title, "t": T0},
    )
    conn.execute(
        text(
            "INSERT INTO isms_document_revisions (id, document_id, version,"
            " content_html, sha256, created_at)"
            " VALUES (:id, :d, 1, '<p>One</p>', :sha, :t)"
        ),
        {"id": uuid.uuid4(), "d": document, "sha": "0" * 64, "t": T0},
    )
    return document


def _notify(conn, user, kind, subject):
    conn.execute(
        text(
            "INSERT INTO inbox_items (id, user_id, kind, subject_id, created_at)"
            " VALUES (:id, :u, :k, :s, :t)"
        ),
        {"id": uuid.uuid4(), "u": user, "k": kind, "s": subject, "t": T0},
    )


def test_documents_keep_their_records_and_gain_an_owner_and_review_date():
    with release(BEFORE) as (conn, config):
        document = _document(conn)
        owner = _user(conn, "owner")
        conn.commit()

        command.upgrade(config, AFTER)
        # An existing document has no owner or review date, and a default
        # notice of 30 days; its revision restored nothing.
        assert conn.execute(
            text(
                "SELECT owner_user_id, review_due_on, review_notice_days,"
                " review_notified_for FROM isms_documents"
            )
        ).one() == (None, None, 30, None)
        assert _scalars(
            conn, "SELECT restored_from_version FROM isms_document_revisions"
        ) == [None]
        conn.execute(
            text(
                "UPDATE isms_documents SET owner_user_id = :u,"
                " review_due_on = '2027-01-31', review_notified_for = '2027-01-31'"
            ),
            {"u": owner},
        )
        _notify(conn, owner, "document_review", document)
        _notify(conn, owner, "license_expiring", uuid.uuid4())
        conn.commit()
        assert _scalars(conn, "SELECT review_due_on FROM isms_documents") == [
            date(2027, 1, 31)
        ]

        # The notice is a number of days within a year.
        for days in (-1, 366):
            with pytest.raises(IntegrityError):
                conn.execute(
                    text("UPDATE isms_documents SET review_notice_days = :d"),
                    {"d": days},
                )
            conn.rollback()

        # Deleting the owner's account leaves the document without an owner.
        conn.execute(text("DELETE FROM inbox_items WHERE user_id = :u"), {"u": owner})
        conn.execute(text("DELETE FROM users WHERE id = :u"), {"u": owner})
        conn.commit()
        assert _scalars(conn, "SELECT owner_user_id FROM isms_documents") == [None]

        owner = _user(conn, "next owner")
        _notify(conn, owner, "document_review", document)
        _notify(conn, owner, "license_expiring", uuid.uuid4())
        conn.commit()

        # Downgrading removes the columns and the review notifications only.
        command.downgrade(config, BEFORE)
        assert _scalars(conn, "SELECT kind FROM inbox_items") == ["license_expiring"]
        columns = _scalars(
            conn,
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_schema = current_schema()"
            " AND table_name IN ('isms_documents', 'isms_document_revisions')",
        )
        for column in (
            "owner_user_id",
            "review_due_on",
            "review_notice_days",
            "review_notified_for",
            "restored_from_version",
        ):
            assert column not in columns
        with pytest.raises(IntegrityError):
            _notify(conn, owner, "document_review", document)
        conn.rollback()
        assert _scalars(conn, "SELECT title FROM isms_documents") == ["Access policy"]
