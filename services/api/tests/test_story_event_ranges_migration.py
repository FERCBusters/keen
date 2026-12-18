"""Migration 0084: story items may be event ranges, and downgrading drops them."""

import json
import uuid
from datetime import datetime

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.test_comments_migration import T0, _scalars
from tests.test_link_migrations import release

BEFORE = "0083_incident_phase"
AFTER = "0084_story_event_ranges"
START, END = datetime(2026, 12, 1, 9, 0), datetime(2026, 12, 1, 10, 0)
FILTERS = json.dumps({"framework": "iso_27001_2022", "source": "github"})


def _item(conn, story, kind, *, entity=None, start=None, end=None, filters=None):
    item = uuid.uuid4()
    conn.execute(
        text(
            "INSERT INTO story_items (id, story_id, kind, entity_id, label, range_start,"
            " range_end, range_filters) VALUES (:id, :story, :kind, :entity, 'x',"
            " :start, :end, CAST(:filters AS jsonb))"
        ),
        {
            "id": item,
            "story": story,
            "kind": kind,
            "entity": entity,
            "start": start,
            "end": end,
            "filters": filters,
        },
    )
    return item


def _refused(conn, constraint, **item):
    with pytest.raises(IntegrityError, match=constraint):
        with conn.begin_nested():
            _item(conn, **item)


def test_story_items_hold_event_ranges_and_downgrading_drops_them():
    with release(BEFORE) as (conn, config):
        story = uuid.uuid4()
        conn.execute(
            text(
                "INSERT INTO stories (id, title, created_at, updated_at)"
                " VALUES (:id, 'Spike', :t, :t)"
            ),
            {"id": story, "t": T0},
        )
        note = uuid.uuid4()
        conn.execute(
            text(
                "INSERT INTO story_items (id, story_id, kind, label)"
                " VALUES (:id, :story, 'note', 'Before')"
            ),
            {"id": note, "story": story},
        )
        conn.commit()

        command.upgrade(config, AFTER)
        ranged = _item(
            conn, story, "event_range", start=START, end=END, filters=FILTERS
        )
        conn.execute(
            text(
                "INSERT INTO story_links (id, story_id, from_item_id, to_item_id)"
                " VALUES (:id, :story, :a, :b)"
            ),
            {"id": uuid.uuid4(), "story": story, "a": note, "b": ranged},
        )
        conn.commit()
        # A range has its window and filters and no record; nothing else has a range.
        _refused(conn, "ck_story_item_range", story=story, kind="event_range")
        _refused(
            conn,
            "ck_story_item_entity",
            story=story,
            kind="event_range",
            entity=uuid.uuid4(),
            start=START,
            end=END,
            filters=FILTERS,
        )
        _refused(
            conn,
            "ck_story_item_range_order",
            story=story,
            kind="event_range",
            start=END,
            end=START,
            filters=FILTERS,
        )
        _refused(
            conn,
            "ck_story_item_range",
            story=story,
            kind="note",
            start=START,
            end=END,
            filters=FILTERS,
        )
        conn.commit()

        command.downgrade(config, BEFORE)
        assert _scalars(conn, "SELECT kind FROM story_items") == ["note"]
        assert _scalars(conn, "SELECT count(*) FROM story_links") == [0]
        columns = _scalars(
            conn,
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_schema = current_schema() AND table_name = 'story_items'",
        )
        assert not {"range_start", "range_end", "range_filters"} & set(columns)
        with pytest.raises(IntegrityError, match="ck_story_item_kind"):
            with conn.begin_nested():
                conn.execute(
                    text(
                        "INSERT INTO story_items (id, story_id, kind, entity_id)"
                        " VALUES (:id, :story, 'event_range', :entity)"
                    ),
                    {"id": uuid.uuid4(), "story": story, "entity": uuid.uuid4()},
                )
