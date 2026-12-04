"""Migration 0069: event incident markers become incidents kept in Keen."""

import uuid
from datetime import datetime

from alembic import command
from sqlalchemy import text

from tests.test_comments_migration import _permission, _scalars, _user
from tests.test_link_migrations import release

# Imported fixture (autouse): seed from the repository's config files.
from tests.test_osa_snapshot_migration import shipped_config  # noqa: F401

BEFORE = "0068_comments"
AFTER = "0069_incidents"
T0 = datetime(2026, 11, 20, 9, 30)


def _event(conn, summary):
    ident = uuid.uuid4()
    conn.execute(
        text(
            "INSERT INTO events (id, timestamp, source, summary, external_id,"
            " created_at) VALUES (:id, :t, 'fixture', :summary, :ext, :t)"
        ),
        {"id": ident, "t": T0, "summary": summary, "ext": ident.hex},
    )
    return ident


def _marker(conn, event, author, title, body):
    conn.execute(
        text(
            "INSERT INTO event_incidents (id, event_id, title, text, event_url,"
            " created_by_user_id, webhook_status_code, created_at, metadata)"
            " VALUES (:id, :event, :title, :body, 'https://keen.example/e', :author,"
            " 201, :t, '{}')"
        ),
        {
            "id": uuid.uuid4(),
            "event": event,
            "title": title,
            "body": body,
            "author": author,
            "t": T0,
        },
    )


def _group_codes(conn, name):
    return _scalars(
        conn,
        "SELECT p.code FROM group_permissions gp JOIN groups g ON g.id = gp.group_id"
        " JOIN permissions p ON p.id = gp.permission_id WHERE g.name = :name"
        " ORDER BY p.code",
        name=name,
    )


def test_markers_become_incidents_and_permissions_follow():
    with release(BEFORE, seeds=True) as (conn, config):
        author = _user(conn, "responder")
        creator = _permission(conn, "incident.create")
        _permission(conn, "incident.delete")
        conn.execute(
            text("INSERT INTO user_permissions VALUES (:u, :p)"),
            {"u": author, "p": creator},
        )
        login = _event(conn, "Root sign-in")
        _marker(
            conn,
            login,
            author,
            "Root used",
            "Who signed in?\n\nCheck <the> logs\nfirst",
        )
        _marker(conn, login, None, "Second look", "")
        auditors = _group_codes(conn, "External auditors")
        conn.commit()

        command.upgrade(config, AFTER)

        incidents = conn.execute(
            text(
                "SELECT title, status, notes, created_by_user_id, created_at,"
                " version FROM incidents ORDER BY title"
            )
        ).all()
        assert incidents == [
            (
                "Root used",
                "new",
                "<p>Who signed in?</p><p>Check &lt;the&gt; logs<br>first</p>",
                author,
                T0,
                1,
            ),
            ("Second look", "new", "", None, T0, 1),
        ]
        assert _scalars(conn, "SELECT event_id FROM incident_events") == [
            login,
            login,
        ]
        assert _scalars(conn, "SELECT to_regclass('event_incidents')") == [None]
        codes = set(_scalars(conn, "SELECT code FROM permissions"))
        assert {"incident.read", "incident.manage", "incident.delete"} <= codes
        assert "incident.create" not in codes
        assert _scalars(
            conn,
            "SELECT p.code FROM user_permissions up JOIN permissions p"
            " ON p.id = up.permission_id WHERE up.user_id = :u",
            u=author,
        ) == ["incident.manage"]
        assert _scalars(
            conn, "SELECT authz_version FROM users WHERE id = :u", u=author
        ) == [1]
        assert _group_codes(conn, "External auditors") == sorted(
            [*auditors, "incident.read"]
        )
        assert "incident.manage" in _group_codes(conn, "Internal auditors")
        # The event's deletion takes it out of the incident.
        conn.execute(text("DELETE FROM events WHERE id = :id"), {"id": login})
        assert _scalars(conn, "SELECT count(*) FROM incident_events") == [0]
        conn.commit()

        command.downgrade(config, BEFORE)
        codes = set(_scalars(conn, "SELECT code FROM permissions"))
        assert "incident.create" in codes
        assert not {"incident.read", "incident.manage"} & codes
        assert _group_codes(conn, "External auditors") == auditors
        assert "incident.create" in _group_codes(conn, "Internal auditors")
        assert _scalars(conn, "SELECT to_regclass('incidents')") == [None]
        assert _scalars(conn, "SELECT count(*) FROM event_incidents") == [0]


def test_an_installation_with_its_own_groups_keeps_them():
    with release(BEFORE, seeds=True) as (conn, config):
        conn.execute(
            text(
                "UPDATE groups SET description = 'Ours' WHERE name = 'External auditors'"
            )
        )
        # An installation that already made the new code keeps both grants.
        manager = _permission(conn, "incident.manage")
        holder = _user(conn, "holder")
        conn.execute(
            text("INSERT INTO user_permissions VALUES (:u, :p)"),
            {"u": holder, "p": manager},
        )
        before = _group_codes(conn, "External auditors")
        conn.commit()

        command.upgrade(config, AFTER)
        assert _group_codes(conn, "External auditors") == before
        assert _scalars(
            conn,
            "SELECT p.code FROM user_permissions up JOIN permissions p"
            " ON p.id = up.permission_id WHERE up.user_id = :u",
            u=holder,
        ) == ["incident.manage"]
        assert "incident.manage" in _group_codes(conn, "Internal auditors")
        assert _scalars(
            conn, "SELECT count(*) FROM permissions WHERE code LIKE 'incident.%'"
        ) == [3]
        conn.commit()
        command.downgrade(config, BEFORE)
        assert _group_codes(conn, "External auditors") == before
