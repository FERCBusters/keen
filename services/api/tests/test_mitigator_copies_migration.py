"""Migration 0077: the Keen Mitigator's copies of people, vendors and assets go."""

import json
import uuid
from datetime import datetime

from alembic import command
from sqlalchemy import text

from tests.test_comments_migration import _scalars
from tests.test_link_migrations import release

# Imported fixture (autouse): seed from the repository's config files.
from tests.test_osa_snapshot_migration import shipped_config  # noqa: F401

BEFORE = "0076_licence_records"
AFTER = "0077_mitigator_copies"
T0 = datetime(2026, 11, 20, 9, 30)

# The note as the Mitigator drafted it.
DRAFTED = (
    "Created from Keen Mitigator questionnaire.\n"
    "Dominant risk weighting: Confidentiality=2, Integrity=0, Availability=1\n"
    "Possibly affected: Ada Lovelace, Acme Ltd\n"
    "Suggested controls: A.5.1 Policies"
)
KEPT = (
    "Created from Keen Mitigator questionnaire.\n"
    "Dominant risk weighting: Confidentiality=2, Integrity=0, Availability=1\n"
    "Suggested controls: A.5.1 Policies"
)
# A person's own words keep the phrase, wherever they wrote it.
WRITTEN = "Possibly affected: the payroll team.\nCreated by hand."
CONTEXT = {
    "source": "keen_mitigator",
    "issue": "Payroll export",
    "affected_suggestions": [{"label": "Ada Lovelace", "kind": "person"}],
}
# Names can hold line breaks: one the Mitigator suggested, as its context
# keeps it, and one a vendor has now. A name after them that Keen no longer
# knows goes too, up to its separator.
MULTILINE = (
    "Created from Keen Mitigator questionnaire.\n"
    "Possibly affected: Grace\nHopper, Initech\nLtd, Gone Ltd\n"
    "Suggested controls: A.5.1\n"
    "Possibly affected: my own words, kept"
)


def _risk(conn, asset, note, context):
    ident = uuid.uuid4()
    conn.execute(
        text(
            "INSERT INTO risks (id, asset_id, note, mitigator_context)"
            " VALUES (:id, :asset, :note, CAST(:context AS jsonb))"
        ),
        {"id": ident, "asset": asset, "note": note, "context": json.dumps(context)},
    )
    return ident


def _entry(conn, entity_type, entity_id, changes, before=None, after=None):
    ident = uuid.uuid4()
    conn.execute(
        text(
            "INSERT INTO entity_changelogs (id, entity_type, entity_id, action,"
            " summary, changes, before_state, after_state, changed_at) VALUES"
            " (:id, :type, :entity, 'updated', 'Updated', CAST(:changes AS jsonb),"
            " CAST(:before AS jsonb), CAST(:after AS jsonb), :t)"
        ),
        {
            "id": ident,
            "type": entity_type,
            "entity": entity_id,
            "changes": json.dumps(changes),
            "before": json.dumps(before),
            "after": json.dumps(after),
            "t": T0,
        },
    )
    return ident


def _json(conn, sql, **values):
    return conn.execute(text(sql), values).scalar_one()


def test_the_mitigators_copies_leave_risks_factors_and_their_history():
    with release(BEFORE, seeds=True) as (conn, config):
        asset = _scalars(conn, "SELECT id FROM risk_assets LIMIT 1")[0]
        relevance = _scalars(conn, "SELECT id FROM pestle_relevance_levels LIMIT 1")[0]
        drafted = _risk(conn, asset, DRAFTED, CONTEXT)
        written = _risk(conn, asset, WRITTEN, {"source": "keen_mitigator"})
        multiline = _risk(
            conn,
            asset,
            MULTILINE,
            {"affected_suggestions": [{"label": "Grace\nHopper", "kind": "person"}]},
        )
        # The text box the note was saved from turned the name's carriage
        # return into a line feed.
        returned = _risk(
            conn,
            asset,
            "Created from Keen Mitigator questionnaire.\n"
            "Dominant risk weighting: Confidentiality=1\n"
            "Detected PESTLE(E) types: Legal\n"
            "Possibly affected: Alan\nTuring, Acme Ltd\n"
            "Suggested controls: A.5.1",
            {"affected_suggestions": [{"label": "Alan\r\nTuring", "kind": "person"}]},
        )
        # A drafted note without the line keeps a person's own line that
        # begins the same way.
        own = (
            "Created from Keen Mitigator questionnaire.\n"
            "Dominant risk weighting: Confidentiality=1\n"
            "Suggested controls: A.5.1\n"
            "Possibly affected: the payroll team"
        )
        kept_own = _risk(conn, asset, own, {})
        weighting = (
            "Created from Keen Mitigator questionnaire.\n"
            "Dominant risk weighting: Confidentiality=1\n"
        )
        # Where the Mitigator drafted a line after it, the names between go
        # whatever they hold, known or not.
        before_controls = _risk(
            conn,
            asset,
            weighting + "Possibly affected: Lost\nName, Other\nSuggested controls: X",
            {},
        )
        # A vendor named "Acme" now does not end "Acme Cloud", a record since
        # renamed, and a name an asset had before it was renamed is known from
        # the asset's history.
        renamed = uuid.uuid4()
        _entry(
            conn,
            "isms_asset",
            renamed,
            [{"field": "name", "before": "Old\nServer", "after": "Server"}],
        )
        for name in ("Acme", "Server"):
            conn.execute(
                text(
                    "INSERT INTO isms_vendors (id, name, created_at, updated_at)"
                    " VALUES (:id, :name, :t, :t)"
                ),
                {"id": uuid.uuid4(), "name": name, "t": T0},
            )
        last = _risk(
            conn,
            asset,
            weighting + "Possibly affected: Acme Cloud, Old\nServer",
            {},
        )
        conn.execute(
            text(
                "INSERT INTO isms_vendors (id, name, created_at, updated_at)"
                " VALUES (:id, :name, :t, :t)"
            ),
            {"id": uuid.uuid4(), "name": "Initech\nLtd", "t": T0},
        )
        factor = uuid.uuid4()
        conn.execute(
            text(
                "INSERT INTO pestle_items (id, framework_slug, type, lens,"
                " overall_relevance_id, rationale) VALUES (:id, 'iso_27001_2022',"
                " 'Legal', 'External', :relevance, :rationale)"
            ),
            # The wizard put a switched draft's note after the item's rationale.
            {"id": factor, "relevance": relevance, "rationale": "Why\n\n" + DRAFTED},
        )
        created = _entry(
            conn,
            "risk",
            drafted,
            [
                {"field": "note", "before": None, "after": DRAFTED},
                {"field": "mitigator_context", "before": None, "after": CONTEXT},
                {"field": "title", "before": None, "after": "Payroll"},
            ],
            after={"note": DRAFTED, "mitigator_context": CONTEXT, "title": "Payroll"},
        )
        # A person's edit that only took the drafted line out records no
        # difference once the line is gone.
        edited = _entry(
            conn,
            "risk",
            drafted,
            [{"field": "note", "before": DRAFTED, "after": KEPT}],
            before={"note": DRAFTED},
            after={"note": KEPT},
        )
        item_entry = _entry(
            conn,
            "pestle_item",
            factor,
            [{"field": "rationale", "before": "", "after": DRAFTED}],
        )
        conn.commit()

        command.upgrade(config, AFTER)

        assert _json(conn, "SELECT note FROM risks WHERE id = :id", id=drafted) == KEPT
        assert _json(
            conn, "SELECT mitigator_context FROM risks WHERE id = :id", id=drafted
        ) == {"source": "keen_mitigator", "issue": "Payroll export"}
        assert (
            _json(conn, "SELECT note FROM risks WHERE id = :id", id=written) == WRITTEN
        )
        assert _json(conn, "SELECT note FROM risks WHERE id = :id", id=returned) == (
            "Created from Keen Mitigator questionnaire.\n"
            "Dominant risk weighting: Confidentiality=1\n"
            "Detected PESTLE(E) types: Legal\n"
            "Suggested controls: A.5.1"
        )
        assert _json(conn, "SELECT note FROM risks WHERE id = :id", id=kept_own) == own
        assert (
            _json(conn, "SELECT note FROM risks WHERE id = :id", id=before_controls)
            == weighting + "Suggested controls: X"
        )
        assert (
            _json(conn, "SELECT note FROM risks WHERE id = :id", id=last)
            == weighting[:-1]
        )
        assert _json(conn, "SELECT note FROM risks WHERE id = :id", id=multiline) == (
            "Created from Keen Mitigator questionnaire.\n"
            "Suggested controls: A.5.1\n"
            "Possibly affected: my own words, kept"
        )
        assert (
            _json(conn, "SELECT rationale FROM pestle_items WHERE id = :id", id=factor)
            == "Why\n\n" + KEPT
        )
        changes = _json(
            conn, "SELECT changes FROM entity_changelogs WHERE id = :id", id=created
        )
        assert changes == [
            {"field": "note", "before": None, "after": KEPT},
            {
                "field": "mitigator_context",
                "before": None,
                "after": {"source": "keen_mitigator", "issue": "Payroll export"},
            },
            {"field": "title", "before": None, "after": "Payroll"},
        ]
        assert _json(
            conn, "SELECT after_state FROM entity_changelogs WHERE id = :id", id=created
        ) == {
            "note": KEPT,
            "mitigator_context": {
                "source": "keen_mitigator",
                "issue": "Payroll export",
            },
            "title": "Payroll",
        }
        assert (
            _json(
                conn, "SELECT changes FROM entity_changelogs WHERE id = :id", id=edited
            )
            == []
        )
        assert _json(
            conn, "SELECT before_state FROM entity_changelogs WHERE id = :id", id=edited
        ) == {"note": KEPT}
        assert _json(
            conn, "SELECT changes FROM entity_changelogs WHERE id = :id", id=item_entry
        ) == [{"field": "rationale", "before": "", "after": KEPT}]
        stored = _scalars(
            conn,
            "SELECT changes::text || coalesce(after_state::text, '') FROM entity_changelogs",
        )
        assert not any("Ada Lovelace" in row for row in stored)
        notes = _scalars(conn, "SELECT note FROM risks")
        assert not any(
            name in note
            for note in notes
            for name in ("Hopper", "Initech", "Gone", "Turing")
        )
        conn.commit()

        command.downgrade(config, BEFORE)
        assert _json(conn, "SELECT note FROM risks WHERE id = :id", id=drafted) == KEPT
