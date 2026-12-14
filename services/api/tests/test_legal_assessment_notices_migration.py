"""Migration 0081: legal register owners are told of assessments through the
inbox, each item keeping its notice and the date its owner was told of."""

import uuid
from datetime import date

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.test_comments_migration import T0, _scalars, _user
from tests.test_link_migrations import release

BEFORE = "0080_document_reviews"
AFTER = "0081_legal_assessment_notices"


def _item(conn, title, due, reminded):
    item = uuid.uuid4()
    conn.execute(
        text(
            "INSERT INTO isms_legal_items (id, title, jurisdiction, authority,"
            " requirement, applicability, in_scope, compliance_status,"
            " next_assessment_date, reminded_at, version, created_at, updated_at)"
            " VALUES (:id, :title, '', '', '', '', true, 'not_assessed', :due,"
            " :reminded, 1, :t, :t)"
        ),
        {"id": item, "title": title, "due": due, "reminded": reminded, "t": T0},
    )
    return item


def _notify(conn, user, kind, subject):
    conn.execute(
        text(
            "INSERT INTO inbox_items (id, user_id, kind, subject_id, created_at)"
            " VALUES (:id, :u, :k, :s, :t)"
        ),
        {"id": uuid.uuid4(), "u": user, "k": kind, "s": subject, "t": T0},
    )


def _state(conn):
    return dict(
        conn.execute(
            text(
                "SELECT title, (assessment_notice_days, assessment_notified_for)::text"
                " FROM isms_legal_items"
            )
        ).all()
    )


def test_an_item_reminded_of_its_date_counts_as_told_and_downgrade_restores_it():
    with release(BEFORE) as (conn, config):
        due = date(2027, 1, 31)
        reminded = _item(conn, "Reminded", due, T0)
        _item(conn, "Waiting", due, None)
        _item(conn, "Undated", None, None)
        owner = _user(conn, "owner")
        conn.commit()

        command.upgrade(config, AFTER)
        # Each item has a notice of 30 days; the one whose owner was reminded
        # of its date is told of it, so upgrading tells nobody twice.
        assert _state(conn) == {
            "Reminded": "(30,2027-01-31)",
            "Waiting": "(30,)",
            "Undated": "(30,)",
        }
        columns = _scalars(
            conn,
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_schema = current_schema()"
            " AND table_name = 'isms_legal_items'",
        )
        assert "reminded_at" not in columns
        for days in (-1, 366):
            with pytest.raises(IntegrityError):
                conn.execute(
                    text("UPDATE isms_legal_items SET assessment_notice_days = :d"),
                    {"d": days},
                )
            conn.rollback()
        _notify(conn, owner, "legal_assessment", reminded)
        _notify(conn, owner, "document_review", uuid.uuid4())
        conn.execute(
            text(
                "UPDATE isms_legal_items SET assessment_notified_for = '2026-12-01'"
                " WHERE title = 'Waiting'"
            )
        )
        conn.commit()

        # Downgrading marks an item reminded only when it was told of its
        # current date, and removes the notifications of the new kind.
        command.downgrade(config, BEFORE)
        assert dict(
            conn.execute(
                text("SELECT title, reminded_at IS NOT NULL FROM isms_legal_items")
            ).all()
        ) == {"Reminded": True, "Waiting": False, "Undated": False}
        assert _scalars(conn, "SELECT kind FROM inbox_items") == ["document_review"]
        with pytest.raises(IntegrityError):
            _notify(conn, owner, "legal_assessment", reminded)
        conn.rollback()
