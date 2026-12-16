"""Incidents gain the phase they are in.

An incident's phase is a whole number from 0 to 99, as the team working on it
numbers the phases of its response. Every incident starts in phase 0 unless
it is given another, the ones already recorded among them.

Downgrading removes the phase.

Revision ID: 0083_incident_phase
Revises: 0082_text_revisions
"""

from alembic import op

revision = "0083_incident_phase"
down_revision = "0082_text_revisions"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE incidents
            ADD COLUMN phase integer NOT NULL DEFAULT 0,
            ADD CONSTRAINT ck_incidents_phase CHECK (phase BETWEEN 0 AND 99)
    """)


def downgrade():
    op.execute("""
        ALTER TABLE incidents
            DROP CONSTRAINT ck_incidents_phase,
            DROP COLUMN phase
    """)
