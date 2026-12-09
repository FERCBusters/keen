"""Anomalies record when they were announced.

An anomaly records when its opening, and its becoming correlated, were
announced to administrators and holders of anomaly.manage, so an anomaly that
a detection pass committed without announcing, as when its time ran out, is
announced by the next pass. Anomalies already stored were announced as they
were detected.

Revision ID: 0072_anomaly_announcements
Revises: 0071_anomalies
"""

from alembic import op

revision = "0072_anomaly_announcements"
down_revision = "0071_anomalies"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        "ALTER TABLE anomalies ADD COLUMN opened_notified_at timestamp,"
        " ADD COLUMN correlated_notified_at timestamp"
    )
    op.execute(
        "UPDATE anomalies SET opened_notified_at = detected_at,"
        " correlated_notified_at = CASE WHEN correlated THEN updated_at END"
    )


def downgrade():
    op.drop_column("anomalies", "correlated_notified_at")
    op.drop_column("anomalies", "opened_notified_at")
