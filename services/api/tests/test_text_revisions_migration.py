"""Migration 0082: incidents' notes and meetings' minutes keep every version.

The text each incident and meeting holds becomes its first version, saved
when the record was last updated, by no one named; a record without text
starts with none. Revisions go with their record, and downgrading removes
the versions and their revisions.
"""

import hashlib
import uuid
from datetime import timedelta

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.test_comments_migration import T0, _scalars, _user
from tests.test_link_migrations import release

BEFORE = "0081_legal_assessment_notices"
AFTER = "0082_text_revisions"
# Text with a character beyond ASCII, so the checksum covers its UTF-8 bytes.
NOTES = "<p>Contained – 09:10</p>"
MINUTES = "<p>Agreed the plan</p>"
LATER = T0 + timedelta(days=2)


def _incident(conn, notes):
    ident = uuid.uuid4()
    conn.execute(
        text(
            "INSERT INTO incidents (id, title, status, notes, version,"
            " created_at, updated_at)"
            " VALUES (:id, 'Outage', 'new', :notes, 4, :t, :later)"
        ),
        {"id": ident, "notes": notes, "t": T0, "later": LATER},
    )
    return ident


def _meeting(conn, minutes):
    ident = uuid.uuid4()
    conn.execute(
        text(
            "INSERT INTO isms_meetings (id, title, date, agenda_minutes_notes,"
            " created_at, updated_at)"
            " VALUES (:id, 'Review', '2026-11-01', :minutes, :t, :later)"
        ),
        {"id": ident, "minutes": minutes, "t": T0, "later": LATER},
    )
    return ident


def _revisions(conn, table, owner):
    return [
        tuple(row)
        for row in conn.execute(
            text(
                f"SELECT {owner}, version, content_html, sha256, created_by_user_id,"
                f" restored_from_version, created_at FROM {table} ORDER BY {owner}"
            )
        )
    ]


def test_the_text_records_hold_becomes_their_first_version():
    with release(BEFORE) as (conn, config):
        noted, blank = _incident(conn, NOTES), _incident(conn, "")
        minuted, empty = _meeting(conn, MINUTES), _meeting(conn, "")
        conn.commit()

        command.upgrade(config, AFTER)
        versions = dict(
            conn.execute(text("SELECT id, notes_version FROM incidents")).all()
        )
        assert versions == {noted: 1, blank: 0}
        # The incident's own version is left as it was.
        assert _scalars(conn, "SELECT DISTINCT version FROM incidents") == [4]
        sha = hashlib.sha256(NOTES.encode("utf-8")).hexdigest()
        assert _revisions(conn, "incident_revisions", "incident_id") == [
            (noted, 1, NOTES, sha, None, None, LATER)
        ]
        minutes = dict(
            conn.execute(text("SELECT id, minutes_version FROM isms_meetings")).all()
        )
        assert minutes == {minuted: 1, empty: 0}
        assert _revisions(conn, "isms_meeting_revisions", "meeting_id") == [
            (
                minuted,
                1,
                MINUTES,
                hashlib.sha256(MINUTES.encode("utf-8")).hexdigest(),
                None,
                None,
                LATER,
            )
        ]

        # A record numbers each version once, and an author's account may go.
        author = _user(conn, "author")
        conn.execute(
            text(
                "INSERT INTO incident_revisions (id, incident_id, version,"
                " content_html, sha256, created_by_user_id, created_at)"
                " VALUES (:id, :i, 2, '', :sha, :u, :t)"
            ),
            {"id": uuid.uuid4(), "i": noted, "sha": "0" * 64, "u": author, "t": T0},
        )
        conn.commit()
        with pytest.raises(IntegrityError):
            conn.execute(
                text(
                    "INSERT INTO incident_revisions (id, incident_id, version,"
                    " content_html, sha256, created_at)"
                    " VALUES (:id, :i, 2, '', :sha, :t)"
                ),
                {"id": uuid.uuid4(), "i": noted, "sha": "0" * 64, "t": T0},
            )
        conn.rollback()
        conn.execute(text("DELETE FROM users WHERE id = :u"), {"u": author})
        conn.commit()
        assert _scalars(
            conn, "SELECT created_by_user_id FROM incident_revisions WHERE version = 2"
        ) == [None]

        # Revisions go with their incident or meeting.
        conn.execute(text("DELETE FROM incidents WHERE id = :i"), {"i": noted})
        conn.execute(text("DELETE FROM isms_meetings WHERE id = :m"), {"m": minuted})
        conn.commit()
        assert _scalars(conn, "SELECT count(*) FROM incident_revisions") == [0]
        assert _scalars(conn, "SELECT count(*) FROM isms_meeting_revisions") == [0]

        _incident(conn, NOTES)
        conn.commit()
        command.downgrade(config, BEFORE)
        tables = _scalars(
            conn,
            "SELECT table_name FROM information_schema.tables"
            " WHERE table_schema = current_schema()",
        )
        assert "incident_revisions" not in tables
        assert "isms_meeting_revisions" not in tables
        columns = _scalars(
            conn,
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_schema = current_schema()"
            " AND table_name IN ('incidents', 'isms_meetings')",
        )
        assert "notes_version" not in columns and "minutes_version" not in columns
        # The records and their text stay.
        assert sorted(_scalars(conn, "SELECT notes FROM incidents")) == ["", NOTES]
        assert _scalars(conn, "SELECT agenda_minutes_notes FROM isms_meetings") == [""]
