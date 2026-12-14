"""Text searches of events can use an index on the connection's name.

A text filter on every field matches an event when any of its text columns
contains the value. PostgreSQL combines one index per column for that, and the
connection name was the only column without a trigram index, so each such
search, its count and its facets read the whole events table.

Revision ID: 0079_event_connection_search
Revises: 0078_anomaly_ended_notice
"""

from alembic import op

revision = "0079_event_connection_search"
down_revision = "0078_anomaly_ended_notice"
branch_labels = None
depends_on = None


def upgrade():
    # The operator class lives with the extension in public, as in the
    # release schema, including when tests migrate a private schema.
    op.execute(
        "CREATE INDEX ix_events_connection_name_trgm ON events "
        "USING gin (connection_name public.gin_trgm_ops)"
    )


def downgrade():
    op.drop_index("ix_events_connection_name_trgm", table_name="events")
