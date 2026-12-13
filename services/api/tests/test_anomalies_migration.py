"""Migrations 0071 to 0078: anomalies, source watches, their permissions and
when they were announced."""

import uuid

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.test_comments_migration import T0, _scalars, _user
from tests.test_incidents_migration import _group_codes
from tests.test_link_migrations import release

# Imported fixture (autouse): seed from the repository's config files.
from tests.test_osa_snapshot_migration import shipped_config  # noqa: F401

BEFORE = "0070_incident_attachments"
AFTER = "0071_anomalies"


def _description(conn, name):
    return conn.execute(
        text("SELECT description FROM groups WHERE name = :name"), {"name": name}
    ).scalar()


def _authz(conn, user):
    return conn.execute(
        text("SELECT authz_version FROM users WHERE id = :id"), {"id": user}
    ).scalar()


def test_the_starting_groups_gain_anomaly_permissions_and_a_downgrade_removes_them():
    with release(BEFORE, seeds=True) as (conn, config):
        member = _user(conn, "auditor")
        conn.execute(
            text(
                "INSERT INTO user_groups (user_id, group_id) SELECT :u, id FROM groups"
                " WHERE name = 'Internal auditors'"
            ),
            {"u": member},
        )
        external = _description(conn, "External auditors")
        internal = _description(conn, "Internal auditors")
        before = _authz(conn, member)
        conn.commit()

        command.upgrade(config, AFTER)
        assert "anomaly.manage" in _group_codes(conn, "Internal auditors")
        assert "anomaly.read" in _group_codes(conn, "External auditors")
        assert "anomaly" not in " ".join(_group_codes(conn, "Staff"))
        assert "anomaly" in _description(conn, "Internal auditors")
        assert "anomalies" in _description(conn, "External auditors")
        assert _authz(conn, member) == before + 1
        # An anomaly, its source and a notification about it are stored.
        anomaly = uuid.uuid4()
        conn.execute(
            text(
                "INSERT INTO anomalies (id, direction, status, started_at,"
                " detected_at, updated_at) VALUES (:id, 'spike', 'open', :t, :t, :t)"
            ),
            {"id": anomaly, "t": T0},
        )
        conn.execute(
            text(
                "INSERT INTO anomaly_members (id, anomaly_id, source, kind,"
                " started_at) VALUES (:id, :a, 'ci', 'spike', :t)"
            ),
            {"id": uuid.uuid4(), "a": anomaly, "t": T0},
        )
        conn.execute(
            text(
                "INSERT INTO inbox_items (id, user_id, kind, subject_id, created_at)"
                " VALUES (:id, :u, 'anomaly_opened', :a, :t)"
            ),
            {"id": uuid.uuid4(), "u": member, "a": anomaly, "t": T0},
        )
        conn.commit()

        command.downgrade(config, BEFORE)
        for table in ("anomalies", "anomaly_members", "anomaly_watches"):
            assert _scalars(conn, f"SELECT to_regclass('{table}')") == [None]
        assert _scalars(
            conn, "SELECT count(*) FROM permissions WHERE code LIKE 'anomaly.%'"
        ) == [0]
        assert _scalars(conn, "SELECT count(*) FROM inbox_items") == [0]
        assert _description(conn, "External auditors") == external
        assert _description(conn, "Internal auditors") == internal
        assert _authz(conn, member) == before + 2


def test_a_starting_group_an_administrator_changed_is_left_alone():
    with release(BEFORE, seeds=True) as (conn, config):
        conn.execute(
            text(
                "UPDATE groups SET description = 'Ours' WHERE name = 'External auditors'"
            )
        )
        conn.commit()
        command.upgrade(config, AFTER)
        assert "anomaly.read" not in _group_codes(conn, "External auditors")
        assert _description(conn, "External auditors") == "Ours"
        conn.commit()
        command.downgrade(config, BEFORE)
        assert _description(conn, "External auditors") == "Ours"


def test_anomalies_stored_before_announcements_count_as_announced():
    with release(AFTER) as (conn, config):
        for correlated in (False, True):
            conn.execute(
                text(
                    "INSERT INTO anomalies (id, direction, status, started_at,"
                    " detected_at, updated_at, correlated) VALUES"
                    " (:id, 'spike', 'open', :t, :t, :u, :c)"
                ),
                {
                    "id": uuid.uuid4(),
                    "t": T0,
                    "u": T0.replace(hour=11),
                    "c": correlated,
                },
            )
        conn.commit()
        command.upgrade(config, "0072_anomaly_announcements")
        assert sorted(
            conn.execute(
                text(
                    "SELECT correlated, opened_notified_at, correlated_notified_at"
                    " FROM anomalies"
                )
            ).all()
        ) == [(False, T0, None), (True, T0, T0.replace(hour=11))]
        conn.commit()
        command.downgrade(config, AFTER)
        assert "opened_notified_at" not in _scalars(
            conn,
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_name = 'anomalies' AND table_schema = :s",
            s=conn.info["schema"],
        )


def test_a_source_can_be_muted_forever_and_a_downgrade_unmutes_it():
    with release("0073_anomaly_comments") as (conn, config):
        conn.execute(
            text(
                "INSERT INTO anomaly_watches (source, muted_until, updated_at)"
                " VALUES ('ci', :t, :t)"
            ),
            {"t": T0},
        )
        conn.commit()
        command.upgrade(config, "0074_anomaly_mute_forever")
        # An existing mute is a timed one.
        assert conn.execute(
            text("SELECT muted_until, muted_forever FROM anomaly_watches")
        ).all() == [(T0, False)]
        conn.execute(
            text(
                "INSERT INTO anomaly_watches (source, muted_forever, updated_at)"
                " VALUES ('web', true, :t)"
            ),
            {"t": T0},
        )
        conn.commit()
        # A mute ends at a time or lasts until someone unmutes it, never both.
        with pytest.raises(IntegrityError, match="ck_anomaly_watches_one_mute"):
            conn.execute(
                text(
                    "UPDATE anomaly_watches SET muted_until = :t WHERE source = 'web'"
                ),
                {"t": T0},
            )
        conn.rollback()
        command.downgrade(config, "0073_anomaly_comments")
        assert "muted_forever" not in _scalars(
            conn,
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_name = 'anomaly_watches' AND table_schema = :s",
            s=conn.info["schema"],
        )
        assert sorted(
            conn.execute(text("SELECT source, muted_until FROM anomaly_watches")).all()
        ) == [("ci", T0), ("web", None)]


def test_anomalies_that_had_ended_count_as_announced_ending():
    with release("0077_mitigator_copies") as (conn, config):
        for ended in (None, T0.replace(hour=11)):
            conn.execute(
                text(
                    "INSERT INTO anomalies (id, direction, status, started_at,"
                    " ended_at, detected_at, updated_at) VALUES"
                    " (:id, 'drop', 'open', :t, :e, :t, :t)"
                ),
                {"id": uuid.uuid4(), "t": T0, "e": ended},
            )
        conn.commit()
        command.upgrade(config, "0078_anomaly_ended_notice")
        assert sorted(
            conn.execute(
                text("SELECT ended_at, ended_notified_at FROM anomalies")
            ).all(),
            key=str,
        ) == sorted([(None, None), (T0.replace(hour=11), T0.replace(hour=11))], key=str)
        conn.commit()
        command.downgrade(config, "0077_mitigator_copies")
        assert "ended_notified_at" not in _scalars(
            conn,
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_name = 'anomalies' AND table_schema = :s",
            s=conn.info["schema"],
        )
