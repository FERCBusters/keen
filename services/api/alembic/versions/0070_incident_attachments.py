"""Incident attachments: files kept with an incident.

An incident takes files, such as screenshots, exported logs or a supplier's
report, under the rules comment attachments follow. Each row names the stored
object, its checksum, size and declared type, the name it was uploaded under,
who uploaded it and when. The object is read with the incident's own access.

Downgrading removes the rows and queues their objects for the retention
worker, which deletes each one that nothing else references.
"""

import sqlalchemy as sa
from alembic import op

revision = "0070_incident_attachments"
down_revision = "0069_incidents"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE incident_attachments (
            id uuid PRIMARY KEY,
            incident_id uuid NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
            filename varchar(255) NOT NULL,
            content_type varchar(128) NOT NULL,
            size_bytes integer NOT NULL,
            sha256 varchar(64) NOT NULL,
            storage_uri varchar(512) NOT NULL,
            uploaded_by_user_id uuid REFERENCES users(id) ON DELETE SET NULL,
            uploaded_at timestamp NOT NULL
        )
    """)
    for column in ("incident_id", "storage_uri", "uploaded_by_user_id"):
        op.create_index(
            f"ix_incident_attachments_{column}", "incident_attachments", [column]
        )


def downgrade():
    # The objects outlive their rows only until the retention worker runs.
    op.get_bind().execute(
        sa.text("""
        INSERT INTO evidence_object_cleanup (storage_uri, next_attempt_at)
        SELECT storage_uri, now() AT TIME ZONE 'utc' FROM incident_attachments
        ON CONFLICT (storage_uri) DO NOTHING
    """)
    )
    op.drop_table("incident_attachments")
