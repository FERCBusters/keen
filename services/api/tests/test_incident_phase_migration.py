"""Migration 0083: incidents gain the phase they are in, from 0 to 99.

Incidents already recorded are in phase 0, and downgrading removes the phase.
"""

import uuid

import pytest
from alembic import command
from app.db.models import INCIDENT_MAX_PHASE, INCIDENT_MIN_PHASE
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.test_comments_migration import T0, _scalars
from tests.test_link_migrations import release

BEFORE = "0082_text_revisions"
AFTER = "0083_incident_phase"


def _incident(conn):
    ident = uuid.uuid4()
    conn.execute(
        text(
            "INSERT INTO incidents (id, title, status, notes, version,"
            " created_at, updated_at)"
            " VALUES (:id, 'Outage', 'new', '', 1, :t, :t)"
        ),
        {"id": ident, "t": T0},
    )
    return ident


def test_incidents_start_in_phase_zero_and_stay_within_the_phases():
    with release(BEFORE) as (conn, config):
        recorded = _incident(conn)
        conn.commit()

        command.upgrade(config, AFTER)
        assert _scalars(conn, "SELECT phase FROM incidents") == [0]
        # The database holds the bounds the application offers.
        for phase in (INCIDENT_MIN_PHASE, 2, INCIDENT_MAX_PHASE):
            conn.execute(
                text("UPDATE incidents SET phase = :p WHERE id = :i"),
                {"p": phase, "i": recorded},
            )
            conn.commit()
        for phase in (INCIDENT_MIN_PHASE - 1, INCIDENT_MAX_PHASE + 1):
            with pytest.raises(IntegrityError):
                conn.execute(
                    text("UPDATE incidents SET phase = :p WHERE id = :i"),
                    {"p": phase, "i": recorded},
                )
            conn.rollback()
        _incident(conn)
        conn.commit()
        assert sorted(_scalars(conn, "SELECT phase FROM incidents")) == [
            0,
            INCIDENT_MAX_PHASE,
        ]

        command.downgrade(config, BEFORE)
        columns = _scalars(
            conn,
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_schema = current_schema() AND table_name = 'incidents'",
        )
        assert "phase" not in columns
        assert _scalars(conn, "SELECT count(*) FROM incidents") == [2]
