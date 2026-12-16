"""Incidents' notes and meetings' minutes keep every version, as documents do.

An incident's notes and a meeting's agenda, minutes and notes each gain a
version, raised by each save that changes them, and a table of revisions with
each version's text, its SHA-256 checksum, who saved it and when, and the
earlier version it restored, when it was a restore. A revision goes with its
incident or meeting.

The text each incident and meeting holds becomes its first version, saved
when the record was last updated, by no one named, since who wrote it is not
known. A record without text starts at version 0, with no revision.

Downgrading removes the versions and their revisions.

Revision ID: 0082_text_revisions
Revises: 0081_legal_assessment_notices
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0082_text_revisions"
down_revision = "0081_legal_assessment_notices"
branch_labels = None
depends_on = None

# Each record table, its text column and version, and its revisions' table
# and the column naming the record there.
KEPT = (
    ("incidents", "notes", "notes_version", "incident_revisions", "incident_id"),
    (
        "isms_meetings",
        "agenda_minutes_notes",
        "minutes_version",
        "isms_meeting_revisions",
        "meeting_id",
    ),
)
UNIQUE = {
    "incident_revisions": "uq_incident_revision",
    "isms_meeting_revisions": "uq_isms_meeting_revision",
}


def upgrade():
    for records, text, version, revisions, owner in KEPT:
        op.add_column(
            records,
            sa.Column(version, sa.Integer(), nullable=False, server_default="0"),
        )
        op.create_table(
            revisions,
            sa.Column("id", UUID(as_uuid=True), primary_key=True),
            sa.Column(
                owner,
                UUID(as_uuid=True),
                sa.ForeignKey(f"{records}.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("version", sa.Integer(), nullable=False),
            sa.Column("content_html", sa.Text(), nullable=False),
            sa.Column("sha256", sa.String(64), nullable=False),
            sa.Column("restored_from_version", sa.Integer(), nullable=True),
            sa.Column(
                "created_by_user_id",
                UUID(as_uuid=True),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("created_at", sa.DateTime(), nullable=False),
            sa.UniqueConstraint(owner, "version", name=UNIQUE[revisions]),
        )
        op.create_index(f"ix_{revisions}_{owner}", revisions, [owner])
        # The text each record holds is its first version.
        op.execute(f"""
            INSERT INTO {revisions}
                (id, {owner}, version, content_html, sha256, created_at)
            SELECT gen_random_uuid(), id, 1, {text},
                   encode(sha256(convert_to({text}, 'UTF8')), 'hex'), updated_at
            FROM {records}
            WHERE {text} <> ''
        """)
        op.execute(f"UPDATE {records} SET {version} = 1 WHERE {text} <> ''")


def downgrade():
    for records, _text, version, revisions, owner in KEPT:
        op.drop_index(f"ix_{revisions}_{owner}", table_name=revisions)
        op.drop_table(revisions)
        op.drop_column(records, version)
