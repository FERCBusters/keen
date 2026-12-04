"""Migration 0068: questions become comment threads on any record."""

import uuid
from datetime import datetime

from alembic import command
from sqlalchemy import text

from tests.test_link_migrations import release

BEFORE = "0067_meeting_link_once"
AFTER = "0068_comments"
T0 = datetime(2026, 11, 1, 9, 0)


def _user(conn, name, active=True):
    ident = uuid.uuid4()
    conn.execute(
        text(
            "INSERT INTO users (id, username, login_key, password_hash, created_at,"
            " updated_at, pref_auto_apply_filters, pref_source_colors,"
            " pref_landing_page, pref_date_format, authz_version, is_active)"
            " VALUES (:id, :name, :name, 'unused', :t, :t, false, '{}', '/', 'dmy',"
            " 0, :active)"
        ),
        {"id": ident, "name": name, "t": T0, "active": active},
    )
    return ident


def _thread(conn, target_type, target_id, author, status, **times):
    ident = uuid.uuid4()
    conn.execute(
        text(
            "INSERT INTO event_question_threads (id, event_id, created_by_user_id,"
            " status, created_at, updated_at, last_admin_reply_at,"
            " author_last_seen_at, target_type, target_id, target_ref, target_title)"
            " VALUES (:id, :event, :author, :status, :t, :t, :replied, :seen,"
            " :type, :target, 'REF', 'Title')"
        ),
        {
            "id": ident,
            "event": target_id if target_type == "event" else None,
            "author": author,
            "status": status,
            "t": T0,
            "replied": times.get("replied"),
            "seen": times.get("seen"),
            "type": target_type,
            "target": None if target_type == "event" else target_id,
        },
    )
    return ident


def _post(conn, thread, author, at):
    ident = uuid.uuid4()
    conn.execute(
        text(
            "INSERT INTO event_question_posts (id, thread_id, author_user_id, body,"
            " created_at) VALUES (:id, :thread, :author, 'body', :t)"
        ),
        {"id": ident, "thread": thread, "author": author, "t": at},
    )
    return ident


def _permission(conn, code):
    """The permission's id, made if the release does not seed it."""
    found = conn.execute(
        text("SELECT id FROM permissions WHERE code = :code"), {"code": code}
    ).scalar()
    if found is not None:
        return found
    ident = uuid.uuid4()
    conn.execute(
        text(
            "INSERT INTO permissions (id, code, description, created_at)"
            " VALUES (:id, :code, 'old', :t)"
        ),
        {"id": ident, "code": code, "t": T0},
    )
    return ident


def _scalars(conn, sql, **params):
    return list(conn.execute(text(sql), params).scalars())


def test_questions_carry_over_as_comment_threads_and_downgrade_restores_them():
    with release(BEFORE) as (conn, config):
        author = _user(conn, "author")
        other = _user(conn, "other")
        retired = _user(conn, "retired", active=False)
        event = uuid.uuid4()
        conn.execute(
            text(
                "INSERT INTO events (id, timestamp, source, summary, external_id,"
                " created_at) VALUES (:id, :t, 'fixture', 'Backup ran', 'x', :t)"
            ),
            {"id": event, "t": T0},
        )
        story = uuid.uuid4()
        conn.execute(
            text(
                "INSERT INTO stories (id, title, created_at, updated_at)"
                " VALUES (:id, 'Story', :t, :t)"
            ),
            {"id": story, "t": T0},
        )
        conn.execute(
            text(
                "INSERT INTO story_comments (id, story_id, body, created_at)"
                " VALUES (:id, :story, 'old comment', :t)"
            ),
            {"id": uuid.uuid4(), "story": story, "t": T0},
        )
        # Answered, with an admin reply its author has not seen.
        answered = _thread(
            conn,
            "event",
            event,
            author,
            "answered",
            replied=datetime(2026, 11, 3),
            seen=datetime(2026, 11, 2),
        )
        _post(conn, answered, author, datetime(2026, 11, 1, 10))
        reply = _post(conn, answered, other, datetime(2026, 11, 3))
        artifact = uuid.uuid4()
        conn.execute(
            text(
                "INSERT INTO artifacts (id, event_id, kind, storage_uri, sha256,"
                " captured_at) VALUES (:id, :event, 'question_attachment',"
                " 'local://x', :sha, :t)"
            ),
            {"id": artifact, "event": event, "sha": "0" * 64, "t": T0},
        )
        conn.execute(
            text(
                "INSERT INTO event_question_post_attachments (id, post_id,"
                " artifact_id, created_at) VALUES (:id, :post, :artifact, :t)"
            ),
            {"id": uuid.uuid4(), "post": reply, "artifact": artifact, "t": T0},
        )
        # Still waiting for an answer.
        waiting = _thread(conn, "story", story, author, "unanswered")
        _post(conn, waiting, author, T0)
        # Its record is gone.
        orphan = _thread(conn, "risk", uuid.uuid4(), author, "answered")
        _post(conn, orphan, author, T0)

        grant = _permission(conn, "question.create")
        _permission(conn, "question.delete")
        conn.execute(
            text("INSERT INTO user_permissions VALUES (:u, :p)"),
            {"u": other, "p": grant},
        )
        conn.execute(
            text(
                "INSERT INTO managed_configurations (name, document, version,"
                " updated_at) VALUES ('features', :doc, 1, :t)"
            ),
            {"doc": '{"questions": false, "risks": true}', "t": T0},
        )
        conn.commit()

        command.upgrade(config, AFTER)

        threads = dict(
            conn.execute(text("SELECT id, target_type FROM comment_threads")).all()
        )
        assert threads == {answered: "event", waiting: "story"}
        assert _scalars(
            conn, "SELECT updated_at FROM comment_threads WHERE id = :id", id=answered
        ) == [datetime(2026, 11, 3)]
        assert _scalars(conn, "SELECT count(*) FROM comment_posts") == [3]
        assert _scalars(conn, "SELECT artifact_id FROM comment_post_attachments") == [
            artifact
        ]
        assert _scalars(conn, "SELECT kind FROM artifacts") == ["comment_attachment"]
        reads = {
            (thread, user): seen
            for thread, user, seen in conn.execute(
                text("SELECT thread_id, user_id, seen_at FROM comment_reads")
            ).all()
        }
        # The author has yet to see the reply; the waiting thread stays unread
        # for every active account, its author included.
        assert reads == {
            (answered, author): datetime(2026, 11, 2),
            (waiting, author): T0,
            (waiting, other): datetime(1970, 1, 1),
        }
        assert retired not in {user for _, user in reads}
        assert None not in _scalars(conn, "SELECT comments_seen_before FROM users")
        for table in ("event_question_threads", "story_comments"):
            assert _scalars(conn, f"SELECT to_regclass('{table}')") == [None]

        codes = set(_scalars(conn, "SELECT code FROM permissions"))
        assert {"comment.create", "comment.delete"} <= codes
        assert not {code for code in codes if code.startswith("question.")}
        assert _scalars(
            conn,
            "SELECT p.code FROM user_permissions g JOIN permissions p"
            " ON p.id = g.permission_id WHERE g.user_id = :u",
            u=other,
        ) == ["comment.create"]
        assert _scalars(
            conn, "SELECT authz_version FROM users WHERE id = :u", u=other
        ) == [1]
        assert _scalars(conn, "SELECT document FROM managed_configurations") == [
            {"comments": False, "risks": True}
        ]

        # Deleting a record deletes its threads.
        conn.execute(text("DELETE FROM stories WHERE id = :id"), {"id": story})
        assert _scalars(conn, "SELECT id FROM comment_threads") == [answered]
        conn.commit()

        command.downgrade(config, BEFORE)
        restored = conn.execute(
            text("SELECT id, event_id, status FROM event_question_threads")
        ).all()
        assert restored == [(answered, event, "answered")]
        assert _scalars(conn, "SELECT count(*) FROM event_question_posts") == [2]
        assert _scalars(conn, "SELECT kind FROM artifacts") == ["question_attachment"]
        codes = set(_scalars(conn, "SELECT code FROM permissions"))
        assert {"question.create", "question.delete"} <= codes
        assert not {code for code in codes if code.startswith("comment.")}
        assert _scalars(conn, "SELECT document FROM managed_configurations") == [
            {"questions": False, "risks": True}
        ]
        assert _scalars(conn, "SELECT to_regclass('comment_threads')") == [None]
        # Deleting a record no longer touches comments.
        conn.execute(text("DELETE FROM events WHERE id <> :id"), {"id": event})
        conn.commit()


def test_an_installation_that_already_has_the_new_code_merges_the_grants():
    with release(BEFORE) as (conn, config):
        holder = _user(conn, "holder")
        old = _permission(conn, "question.create")
        new = _permission(conn, "comment.create")
        group = conn.execute(
            text("SELECT id FROM groups WHERE name = 'External auditors'")
        ).scalar_one()
        conn.execute(
            text(
                "INSERT INTO group_permissions VALUES (:g, :p) ON CONFLICT DO NOTHING"
            ),
            {"g": group, "p": old},
        )
        conn.execute(
            text("INSERT INTO user_groups VALUES (:u, :g)"), {"u": holder, "g": group}
        )
        conn.commit()

        command.upgrade(config, AFTER)
        assert _scalars(
            conn, "SELECT id FROM permissions WHERE code = 'comment.create'"
        ) == [new]
        granted = _scalars(
            conn,
            "SELECT permission_id FROM group_permissions WHERE group_id = :g",
            g=group,
        )
        assert new in granted and old not in granted
        assert _scalars(conn, "SELECT authz_version FROM users") == [1]
        assert _scalars(
            conn, "SELECT description FROM groups WHERE id = :g", g=group
        ) == [
            "Create and run their own audits; read evidence, ISMS records, risks,"
            " PESTLE(E), stories and anonymised quiz results; comment on the records"
            " they read. Change no record."
        ]
