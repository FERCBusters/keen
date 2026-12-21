"""Migration 0085: anomalies settled before settling marked the settler's
notifications read have them marked read, as of the decision."""

import uuid

from alembic import command
from sqlalchemy import text

from tests.test_comments_migration import T0, _user
from tests.test_link_migrations import release

BEFORE = "0084_story_event_ranges"
AFTER = "0085_settled_anomaly_notices"
DECIDED = T0.replace(hour=12)
READ = T0.replace(hour=10)


def _anomaly(conn, status, decided_by=None):
    anomaly = uuid.uuid4()
    conn.execute(
        text(
            "INSERT INTO anomalies (id, direction, status, started_at, detected_at,"
            " updated_at, decided_by_user_id, decided_at)"
            " VALUES (:id, 'spike', :status, :t, :t, :t, :by, :at)"
        ),
        {
            "id": anomaly,
            "status": status,
            "t": T0,
            "by": decided_by,
            "at": DECIDED if decided_by else None,
        },
    )
    return anomaly


def _notify(conn, user, kind, subject, read_at=None):
    conn.execute(
        text(
            "INSERT INTO inbox_items (id, user_id, kind, subject_id, created_at,"
            " read_at) VALUES (:id, :u, :k, :s, :t, :r)"
        ),
        {"id": uuid.uuid4(), "u": user, "k": kind, "s": subject, "t": T0, "r": read_at},
    )


def test_the_settlers_notifications_about_settled_anomalies_are_read_as_of_the_decision():
    with release(BEFORE) as (conn, config):
        settler = _user(conn, "settler")
        colleague = _user(conn, "colleague")
        dismissed = _anomaly(conn, "dismissed", settler)
        promoted = _anomaly(conn, "promoted", settler)
        still_open = _anomaly(conn, "open")
        names = {dismissed: "dismissed", promoted: "promoted", still_open: "open"}
        people = {settler: "settler", colleague: "colleague"}
        for person in people:
            for anomaly in names:
                _notify(conn, person, "anomaly_opened", anomaly)
        # One the settler had already read keeps when they read it.
        _notify(conn, settler, "anomaly_correlated", dismissed, READ)
        # Another kind about the same record is not an anomaly's notification.
        _notify(conn, settler, "audit_started", promoted)
        conn.commit()

        command.upgrade(config, AFTER)
        state = {
            (people[user], kind, names[subject]): read_at
            for user, kind, subject, read_at in conn.execute(
                text("SELECT user_id, kind, subject_id, read_at FROM inbox_items")
            )
        }
        assert state == {
            ("settler", "anomaly_opened", "dismissed"): DECIDED,
            ("settler", "anomaly_opened", "promoted"): DECIDED,
            ("settler", "anomaly_opened", "open"): None,
            ("settler", "anomaly_correlated", "dismissed"): READ,
            ("settler", "audit_started", "promoted"): None,
            ("colleague", "anomaly_opened", "dismissed"): None,
            ("colleague", "anomaly_opened", "promoted"): None,
            ("colleague", "anomaly_opened", "open"): None,
        }
        # Downgrading keeps them read: which were marked is not recorded.
        command.downgrade(config, BEFORE)
        assert (
            conn.execute(
                text("SELECT count(*) FROM inbox_items WHERE read_at = :at"),
                {"at": DECIDED},
            ).scalar_one()
            == 2
        )
