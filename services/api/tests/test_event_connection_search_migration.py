"""Migration 0079: text searches of events can use an index on every column."""

import re

from alembic import command
from app.db.models import Event
from app.services.event_filters import (
    ANY_FIELD_COLUMNS,
    parse_text_condition,
    text_condition_predicate,
)
from sqlalchemy import select, text

from tests.test_link_migrations import release

BEFORE = "0078_anomaly_ended_notice"
AFTER = "0079_event_connection_search"
TRIGRAM_INDEX = re.compile(r"USING gin \((\w+) (?:public\.)?gin_trgm_ops\)")


def _search_plan(conn, condition: str) -> str:
    query = select(Event.id).where(
        text_condition_predicate(parse_text_condition(condition))
    )
    sql = query.compile(conn, compile_kwargs={"literal_binds": True})
    # An empty table is cheapest to read in full, so reading it is
    # discouraged: a full read remains only when no index can answer.
    conn.execute(text("SET LOCAL enable_seqscan = off"))
    return "\n".join(conn.execute(text(f"EXPLAIN {sql}")).scalars())


def test_a_search_of_every_text_field_uses_indexes_after_the_upgrade():
    with release(BEFORE) as (conn, config):
        assert "Seq Scan on events" in _search_plan(conn, "any:contains:ntp")
        conn.rollback()
        command.upgrade(config, AFTER)
        for condition in ("any:contains:ntp", "connection:starts_with:prod"):
            plan = _search_plan(conn, condition)
            assert "Seq Scan on events" not in plan
            assert "ix_events_connection_name_trgm" in plan
            conn.rollback()
        command.downgrade(config, BEFORE)
        assert "Seq Scan on events" in _search_plan(conn, "any:contains:ntp")


def test_every_column_a_text_filter_searches_has_a_trigram_index(contract_db):
    definitions = contract_db.execute(
        text(
            "SELECT indexdef FROM pg_indexes"
            " WHERE schemaname = current_schema() AND tablename = 'events'"
        )
    ).scalars()
    indexed = {
        match[1]
        for definition in definitions
        for match in TRIGRAM_INDEX.finditer(definition)
    }
    searched = {column.name for column in ANY_FIELD_COLUMNS}
    assert searched - indexed == set()
