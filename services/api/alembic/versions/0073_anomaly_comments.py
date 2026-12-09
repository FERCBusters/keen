"""Anomalies take comments.

Deleting an anomaly, as retention does once its events are gone, deletes its
comment threads through the same statement trigger migration 0068 adds to
each commentable table.

Revision ID: 0073_anomaly_comments
Revises: 0072_anomaly_announcements
"""

from alembic import op

revision = "0073_anomaly_comments"
down_revision = "0072_anomaly_announcements"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TRIGGER comment_threads_cleanup AFTER DELETE ON anomalies
        REFERENCING OLD TABLE AS old_rows
        FOR EACH STATEMENT EXECUTE FUNCTION keen_delete_record_comments('anomaly')
    """)


def downgrade():
    op.execute("DELETE FROM comment_threads WHERE target_type = 'anomaly'")
    op.execute("DROP TRIGGER IF EXISTS comment_threads_cleanup ON anomalies")
