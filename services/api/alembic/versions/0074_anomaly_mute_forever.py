"""A source can be muted until someone unmutes it.

A mute either ends at muted_until or lasts until someone unmutes the source,
never both.

Revision ID: 0074_anomaly_mute_forever
Revises: 0073_anomaly_comments
"""

from alembic import op

revision = "0074_anomaly_mute_forever"
down_revision = "0073_anomaly_comments"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE anomaly_watches
            ADD COLUMN muted_forever boolean NOT NULL DEFAULT false,
            ADD CONSTRAINT ck_anomaly_watches_one_mute
                CHECK (NOT (muted_forever AND muted_until IS NOT NULL))
    """)


def downgrade():
    op.execute("""
        ALTER TABLE anomaly_watches
            DROP CONSTRAINT IF EXISTS ck_anomaly_watches_one_mute,
            DROP COLUMN IF EXISTS muted_forever
    """)
