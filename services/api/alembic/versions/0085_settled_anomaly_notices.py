"""Settling an anomaly marks the settler's notifications about it as read.

Dismissing an anomaly, dismissing ended ones together, or making a story or
an incident of it now marks as read the notifications about it of the person
who did so, as opening the anomaly already did. Anomalies settled before this
had their settler's notifications left unread when they were settled from
the list; they are marked read as of the moment each was decided. Other
people's notifications are left as they were.

Downgrading leaves them read: which were marked here is not kept.

Revision ID: 0085_settled_anomaly_notices
Revises: 0084_story_event_ranges
"""

from alembic import op

revision = "0085_settled_anomaly_notices"
down_revision = "0084_story_event_ranges"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        UPDATE inbox_items
           SET read_at = anomalies.decided_at
          FROM anomalies
         WHERE inbox_items.read_at IS NULL
           AND inbox_items.kind IN ('anomaly_opened', 'anomaly_correlated')
           AND inbox_items.subject_id = anomalies.id
           AND anomalies.status <> 'open'
           AND anomalies.decided_at IS NOT NULL
           AND inbox_items.user_id = anomalies.decided_by_user_id
    """)


def downgrade():
    pass
