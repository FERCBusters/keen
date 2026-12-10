"""The semantic change log: what it records, what it refuses and how it
describes entities that no longer exist."""

import uuid
from datetime import datetime

import pytest
from app.db.models import (
    EntityChangelog,
)
from app.services import entity_changelog as log


def test_an_unknown_entity_type_is_refused(contract_db):
    with pytest.raises(ValueError, match="Unsupported changelog entity_type: widget"):
        log.record_change(
            contract_db,
            "widget",
            uuid.uuid4(),
            "created",
            None,
            {"title": "x"},
            None,
            None,
        )
    assert contract_db.query(EntityChangelog).count() == 0


@pytest.mark.parametrize("action", ["updated", "relinked"])
def test_a_save_that_changes_nothing_records_nothing(contract_db, action):
    # Blank strings and missing keys are the same value, so neither is a change.
    state = {"title": "Backups", "note": ""}
    entry = log.record_change(
        contract_db,
        "risk",
        str(uuid.uuid4()),
        action,
        state,
        {"title": "Backups", "updated_at": "later"},
        None,
        None,
    )
    assert entry is None
    assert contract_db.query(EntityChangelog).count() == 0


def test_identifiers_and_times_are_stored_as_text(contract_db):
    owner = uuid.uuid4()
    when = datetime(2026, 10, 1, 9, 30)
    entry = log.record_change(
        contract_db,
        "risk",
        uuid.uuid4(),
        "updated",
        {"owner": None, "due": None, "tags": ["a"]},
        {"owner": owner, "due": when, "tags": ("a", "b")},
        None,
        None,
    )
    assert entry.after_state == {
        "owner": str(owner),
        "due": "2026-10-01T09:30:00",
        "tags": ["a", "b"],
    }
    assert {c["field"] for c in entry.changes} == {"owner", "due", "tags"}


def test_long_titles_are_shortened_and_blank_ones_are_left_empty(contract_db):
    long_title = "word " * 200
    entry = log.record_change(
        contract_db,
        "risk",
        uuid.uuid4(),
        "created",
        None,
        {"title": long_title},
        None,
        None,
    )
    assert len(entry.entity_title) == 512
    assert entry.entity_title.endswith("…")
    assert entry.summary == "Risk created"

    blank = log.record_change(
        contract_db,
        "risk",
        uuid.uuid4(),
        "created",
        None,
        {"title": "   ", "note": "kept"},
        None,
        None,
    )
    assert blank.entity_title is None


def test_a_summary_names_the_first_four_changes_and_counts_the_rest(contract_db):
    before = {f"field_{n}": "old" for n in range(6)}
    after = {f"field_{n}": "new" for n in range(6)}
    entry = log.record_change(
        contract_db, "control", uuid.uuid4(), "updated", before, after, None, None
    )
    assert entry.summary == ("Updated Field 0, Field 1, Field 2, Field 3 and 2 more")


@pytest.mark.parametrize(
    "state",
    [
        log.control_changelog_state,
        log.clause_changelog_state,
        log.risk_changelog_state,
        log.pestle_item_changelog_state,
    ],
)
def test_the_state_of_a_missing_entity_is_empty(contract_db, state):
    assert state(contract_db, uuid.uuid4()) is None
    assert state(contract_db, str(uuid.uuid4())) is None
