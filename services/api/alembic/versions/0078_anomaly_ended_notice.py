"""Anomalies record when their end was announced.

The outbound webhooks that are told when an anomaly opens are told again when
it ends, while it is still open for review. Anomalies that had already ended
count as announced, so upgrading tells no channel about past ones.

Revision ID: 0078_anomaly_ended_notice
Revises: 0077_mitigator_copies
"""

from alembic import op

revision = "0078_anomaly_ended_notice"
down_revision = "0077_mitigator_copies"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE anomalies ADD COLUMN ended_notified_at timestamp")
    op.execute(
        "UPDATE anomalies SET ended_notified_at = ended_at WHERE ended_at IS NOT NULL"
    )


def downgrade():
    op.drop_column("anomalies", "ended_notified_at")
