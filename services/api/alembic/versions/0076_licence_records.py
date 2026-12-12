"""Licences are records of their own: files, links and comments.

A licence keeps files, such as its contract or certificate, stored as an
asset's are, and links to outside pages, each with a title. Licences take
comments: deleting a licence deletes its comment threads through the
statement trigger migration 0068 adds to each commentable table.

Downgrading removes the files' rows and links and the licences' comment
threads, and queues the files' stored objects for the retention worker, which
deletes each one that nothing else references.

Revision ID: 0076_licence_records
Revises: 0075_asset_management
"""

import sqlalchemy as sa
from alembic import op

revision = "0076_licence_records"
down_revision = "0075_asset_management"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE isms_license_urls (
            id uuid PRIMARY KEY,
            license_id uuid NOT NULL REFERENCES isms_licenses(id) ON DELETE CASCADE,
            title varchar(256) NOT NULL DEFAULT '',
            url varchar(2048) NOT NULL,
            position integer NOT NULL DEFAULT 0
        )
    """)
    op.create_index(
        "ix_isms_license_urls_license_id", "isms_license_urls", ["license_id"]
    )
    op.execute("""
        CREATE TABLE isms_license_attachments (
            id uuid PRIMARY KEY,
            license_id uuid NOT NULL REFERENCES isms_licenses(id) ON DELETE CASCADE,
            filename varchar(255) NOT NULL,
            content_type varchar(128) NOT NULL,
            size_bytes integer NOT NULL,
            sha256 varchar(64) NOT NULL,
            storage_uri varchar(512) NOT NULL,
            uploaded_by_user_id uuid REFERENCES users(id) ON DELETE SET NULL,
            uploaded_at timestamp NOT NULL
        )
    """)
    for column in ("license_id", "storage_uri", "uploaded_by_user_id"):
        op.create_index(
            f"ix_isms_license_attachments_{column}",
            "isms_license_attachments",
            [column],
        )
    op.execute("""
        CREATE TRIGGER comment_threads_cleanup AFTER DELETE ON isms_licenses
        REFERENCING OLD TABLE AS old_rows
        FOR EACH STATEMENT EXECUTE FUNCTION keen_delete_record_comments('isms_license')
    """)


def downgrade():
    op.execute("DELETE FROM comment_threads WHERE target_type = 'isms_license'")
    op.execute("DROP TRIGGER IF EXISTS comment_threads_cleanup ON isms_licenses")
    # The objects outlive their rows only until the retention worker runs.
    op.get_bind().execute(
        sa.text("""
        INSERT INTO evidence_object_cleanup (storage_uri, next_attempt_at)
        SELECT storage_uri, now() AT TIME ZONE 'utc' FROM isms_license_attachments
        ON CONFLICT (storage_uri) DO NOTHING
    """)
    )
    op.drop_table("isms_license_attachments")
    op.drop_table("isms_license_urls")
