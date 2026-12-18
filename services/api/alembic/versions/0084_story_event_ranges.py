"""Story items may be event ranges.

An event range keeps a window of time and the Events page filters it was
chosen with, so a story can refer to more events than it holds as items,
such as a spike in the histogram.

Downgrading removes the event range items, and their flow chart links with
them, because the earlier schema cannot hold them.

Revision ID: 0084_story_event_ranges
Revises: 0083_incident_phase
"""

from alembic import op

revision = "0084_story_event_ranges"
down_revision = "0083_incident_phase"
branch_labels = None
depends_on = None

EARLIER_KINDS = (
    "'event','risk','document','asset','objective','swot','person','vendor',"
    "'effectiveness_measure','meeting','legal_item','note'"
)
KINDS = EARLIER_KINDS + ",'event_range'"


def upgrade():
    op.execute(f"""
        ALTER TABLE story_items
            ADD COLUMN range_start timestamp without time zone,
            ADD COLUMN range_end timestamp without time zone,
            ADD COLUMN range_filters jsonb,
            DROP CONSTRAINT ck_story_item_kind,
            DROP CONSTRAINT ck_story_item_entity,
            ADD CONSTRAINT ck_story_item_kind CHECK (kind IN ({KINDS})),
            ADD CONSTRAINT ck_story_item_entity
                CHECK ((kind IN ('note','event_range')) = (entity_id IS NULL)),
            ADD CONSTRAINT ck_story_item_range CHECK (
                (kind = 'event_range') = (
                    range_start IS NOT NULL
                    AND range_end IS NOT NULL
                    AND range_filters IS NOT NULL
                )
            ),
            ADD CONSTRAINT ck_story_item_range_order
                CHECK (range_start IS NULL OR range_end > range_start)
    """)


def downgrade():
    # Links between items go with them.
    op.execute("DELETE FROM story_items WHERE kind = 'event_range'")
    op.execute(f"""
        ALTER TABLE story_items
            DROP CONSTRAINT ck_story_item_range_order,
            DROP CONSTRAINT ck_story_item_range,
            DROP CONSTRAINT ck_story_item_entity,
            DROP CONSTRAINT ck_story_item_kind,
            ADD CONSTRAINT ck_story_item_kind CHECK (kind IN ({EARLIER_KINDS})),
            ADD CONSTRAINT ck_story_item_entity
                CHECK ((kind = 'note') = (entity_id IS NULL)),
            DROP COLUMN range_filters,
            DROP COLUMN range_end,
            DROP COLUMN range_start
    """)
