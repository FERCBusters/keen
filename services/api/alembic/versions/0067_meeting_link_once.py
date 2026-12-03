"""Link a document to a meeting once.

A meeting listed every document it linked to with the document's content, and
nothing stopped the same document being linked many times, so one write could
make every later reading of the meeting copy that content again for each link.
Meetings now name their documents only, and keep each document once: this
removes repeated links, keeping the earliest, and lets the database refuse
another.

Revision ID: 0067_meeting_link_once
Revises: 0066_notification_emails
"""

from alembic import op

revision = "0067_meeting_link_once"
down_revision = "0066_notification_emails"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        """
        DELETE FROM isms_meeting_links AS link
        USING (
            SELECT id,
                   row_number() OVER (
                       PARTITION BY meeting_id, document_id
                       ORDER BY created_at, id
                   ) AS place
            FROM isms_meeting_links
            WHERE document_id IS NOT NULL
        ) AS ranked
        WHERE link.id = ranked.id AND ranked.place > 1
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_isms_meeting_links_document "
        "ON isms_meeting_links (meeting_id, document_id) "
        "WHERE document_id IS NOT NULL"
    )


def downgrade():
    op.execute("DROP INDEX IF EXISTS uq_isms_meeting_links_document")
