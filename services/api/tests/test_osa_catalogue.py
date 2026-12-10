"""Canonical catalogue, editable nodes, and one-hop evidence crosswalks."""

import importlib.util
import json
from pathlib import Path

import pytest
from app.api.routes.frameworks import save_framework_node
from app.db.models import (
    ControlItem,
    CrossFrameworkControlLink,
    Event,
    Framework,
    ManagedConfiguration,
    Mapping,
    OsaControlMapping,
)
from app.services.control_inheritance import (
    crosswalk_links,
    evidence_pairs,
    inherited_control_ids,
)
from app.services.frameworks import FrameworkNodeInput
from mosp.core.datetime_utils import utc_now_naive
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from starlette.requests import Request

from tests.crosswalk_reference import reference_rows, resolved_rows

ROOT = Path(__file__).resolve().parents[1]


def migration():
    spec = importlib.util.spec_from_file_location(
        "osa_migration",
        ROOT / "tests/fixtures/historical_migrations/0090_osa_catalogue.py",
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def current_catalogue(connection):
    """Bring a database seeded by ``migration()`` to the catalogue Keen ships now.

    The seed is the first OSA snapshot. Migration 0055 then removed its composed
    descriptions and 0056 applied OSA's later data, so this does the same.
    """
    connection.execute(
        text(
            "UPDATE control_items SET metadata = metadata - 'description'"
            " WHERE metadata->>'source' = 'https://www.opensecurityarchitecture.org/'"
        )
    )
    spec = importlib.util.spec_from_file_location(
        "osa_snapshot_migration",
        ROOT / "alembic/versions/0056_osa_snapshot_2026_11.py",
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.apply_snapshot(connection)


@pytest.fixture
def db(postgres_engine):
    engine = postgres_engine
    with Session(engine) as db:
        yield db
    engine.dispose()


def _request() -> Request:
    """The request a framework node is saved by, as the route reads it."""
    return Request(
        {
            "type": "http",
            "method": "PUT",
            "path": "/api/v1/admin/frameworks",
            "headers": [],
        }
    )


def test_snapshot_has_all_frameworks_and_api_mapping_counts():
    data = json.loads(migration().DATA.read_text())
    assert len(data["frameworks"]) == 88
    assert len({f["id"] for f in data["frameworks"]}) == 88
    assert sum(len(f["clauses"]) for f in data["frameworks"]) == 3608
    assert data["license"] == "CC-BY-SA-4.0"
    for fw in data["frameworks"]:
        assert sum(len(c["controls"]) for c in fw["clauses"]) == fw["total_mappings"]
        assert (
            len({n for c in fw["clauses"] for n in c["controls"]})
            == fw["total_controls"]
        )
        assert len({c["id"] for c in fw["clauses"]}) == len(fw["clauses"])
        assert all(len(c["id"]) <= 64 for c in fw["clauses"])


def test_canonical_reset_preserves_retained_controls_and_editability(db):
    retained = []
    for slug in [
        "KEEN-AF:1.0",
        "UK-DVSTF:1.0",
        "CYBER-ESSENTIALS:2026",
        "RISKLEDGER:ASSESSMENT",
    ]:
        db.add(Framework(slug=slug, name=slug))
        c = ControlItem(
            framework_slug=slug, type="custom", ref="retained", title="Edited"
        )
        db.add(c)
        retained.append(c)
    db.add(Framework(slug="HIPAA:old", name="Old HIPAA"))
    db.add(ControlItem(framework_slug="HIPAA:old", type="custom", ref="old"))
    db.add(
        ManagedConfiguration(
            name="organisation-frameworks",
            version=1,
            document={
                "enabled": ["UK-DVSTF:1.0", "CYBER-ESSENTIALS:2026"],
                "default": "UK-DVSTF:1.0",
            },
        )
    )
    db.flush()
    ids = [c.id for c in retained]
    migration().seed_catalogue(db.connection())
    db.commit()
    db.expire_all()
    assert db.query(Framework).count() == 92
    selection = db.get(ManagedConfiguration, "organisation-frameworks").document
    assert selection["default"] == "UK-DVSTF:1.0"
    assert set(selection["enabled"]) == {"UK-DVSTF:1.0", "CYBER-ESSENTIALS:2026"}
    assert db.query(OsaControlMapping).count() == 23140
    assert not db.query(ControlItem).filter_by(framework_slug="HIPAA:old").count()
    assert all(db.get(ControlItem, ident).title == "Edited" for ident in ids)
    control = (
        db.query(ControlItem).filter_by(framework_slug="soc2_tsc", ref="CC6.1").one()
    )
    count = db.query(OsaControlMapping).filter_by(control_id=control.id).count()
    save_framework_node(
        "soc2_tsc",
        "annex_control",
        "CC6.1",
        FrameworkNodeInput(
            kind="annex_control",
            ref="CC6.1",
            title="My edited control",
            description="Local guidance",
        ),
        request=_request(),
        user=None,
        db=db,
    )
    assert db.get(ControlItem, control.id).title == "My edited control"
    assert db.query(OsaControlMapping).filter_by(control_id=control.id).count() == count
    save_framework_node(
        "soc2_tsc",
        "custom",
        "LOCAL/1",
        FrameworkNodeInput(
            kind="custom", ref="LOCAL/1", title="Additional local control"
        ),
        request=_request(),
        user=None,
        db=db,
    )
    assert (
        db.query(ControlItem).filter_by(framework_slug="soc2_tsc", ref="LOCAL/1").one()
    )


def test_shared_nist_dedup_explicit_precedence_and_no_transitive_evidence(
    db, monkeypatch
):
    from app.core.config import settings

    monkeypatch.setattr(settings, "enabled_frameworks", "")
    db.add_all([Framework(slug=slug) for slug in ["A", "B", "C"]])
    db.add(
        ManagedConfiguration(
            name="organisation-frameworks",
            version=1,
            document={"enabled": ["A", "B", "C"], "default": "B"},
        )
    )
    a, b, c = [
        ControlItem(framework_slug=s, type="annex_control", ref="1")
        for s in ["A", "B", "C"]
    ]
    db.add_all([a, b, c])
    db.flush()
    db.add_all(
        [
            OsaControlMapping(control_id=a.id, nist_ref="AC-01"),
            OsaControlMapping(control_id=a.id, nist_ref="AC-02"),
            OsaControlMapping(control_id=b.id, nist_ref="AC-01"),
            OsaControlMapping(control_id=b.id, nist_ref="AC-02"),
            OsaControlMapping(control_id=b.id, nist_ref="SC-07"),
            OsaControlMapping(control_id=c.id, nist_ref="SC-07"),
        ]
    )
    event = Event(
        source="test", external_id="test", timestamp=utc_now_naive(), summary="Test"
    )
    db.add(event)
    db.flush()
    db.add(
        Mapping(
            event_id=event.id,
            control_item_id=a.id,
            confidence=1,
            method="test",
            mapped_by="test",
        )
    )
    db.flush()
    into_b = crosswalk_links(db, enabled=None, target_ids=[b.id])
    assert [link.source_control_id for link in into_b].count(a.id) == 1
    assert resolved_rows(into_b) == reference_rows(db, target_ids=[b.id])
    assert set(inherited_control_ids(db, [b.id])) == {a.id, b.id, c.id}
    assert db.execute(select(evidence_pairs("B", db))).all() == [(b.id, event.id)]
    assert db.execute(select(evidence_pairs("C", db))).all() == []
    db.add(
        CrossFrameworkControlLink(
            source_control_id=a.id, target_control_id=b.id, rationale="Reviewed link"
        )
    )
    db.flush()
    (link,) = [
        link
        for link in crosswalk_links(db, enabled=None, target_ids=[b.id])
        if link.source_control_id == a.id
    ]
    assert link.rationale == "Reviewed link" and not link.derived
    assert resolved_rows(
        crosswalk_links(db, enabled=None, target_ids=[b.id])
    ) == reference_rows(db, target_ids=[b.id])


def test_only_enabled_frameworks_contribute_inherited_evidence(db, monkeypatch):
    from app.core.config import settings
    from app.services.control_inheritance import (
        effective_framework_ids,
        events_mapped_to,
    )

    monkeypatch.setattr(settings, "enabled_frameworks", "")
    for slug in ["A", "B"]:
        db.add(Framework(slug=slug))
    a = ControlItem(framework_slug="A", type="custom", ref="1")
    b = ControlItem(framework_slug="B", type="custom", ref="1")
    db.add_all([a, b])
    db.flush()
    db.add_all(
        [
            OsaControlMapping(control_id=a.id, nist_ref="AC-01"),
            OsaControlMapping(control_id=b.id, nist_ref="AC-01"),
        ]
    )
    event = Event(
        source="test",
        external_id="enabled",
        timestamp=utc_now_naive(),
        summary="Enabled inheritance",
    )
    db.add(event)
    db.flush()
    db.add(Mapping(event_id=event.id, control_item_id=a.id, method="test"))
    config = ManagedConfiguration(
        name="organisation-frameworks",
        version=1,
        document={"enabled": ["A", "B"], "default": "B"},
    )
    db.add(config)
    db.commit()
    assert db.execute(select(evidence_pairs("B", db))).all() == [(b.id, event.id)]
    inherited = inherited_control_ids(db, [b.id])
    assert set(inherited) == {a.id, b.id}
    assert db.query(Event).filter(events_mapped_to(db, inherited)).one() == event
    config.document = {"enabled": ["B"], "default": "B"}
    db.commit()
    assert db.execute(select(evidence_pairs("B", db))).all() == []
    assert inherited_control_ids(db, [b.id]) == [b.id]
    assert a.id not in effective_framework_ids("B", db)
    assert db.query(Event).filter(events_mapped_to(db, [b.id])).count() == 0
    # Direct mappings remain; hiding a framework is not evidence deletion.
    assert db.query(Mapping).count() == 1


def test_inheritance_fast_path_requires_actual_enabled_evidence(db, monkeypatch):
    from app.core.config import settings
    from app.services.control_inheritance import has_inherited_evidence

    monkeypatch.setattr(settings, "enabled_frameworks", "")
    a, b = [
        ControlItem(framework_slug=s, type="annex_control", ref="1") for s in ["A", "B"]
    ]
    db.add_all([a, b])
    db.flush()
    db.add_all(
        [
            OsaControlMapping(control_id=a.id, nist_ref="AC-01"),
            OsaControlMapping(control_id=b.id, nist_ref="AC-01"),
        ]
    )
    selection = ManagedConfiguration(
        name="organisation-frameworks",
        version=1,
        document={"enabled": ["A", "B"], "default": "B"},
    )
    db.add(selection)
    db.flush()
    assert not has_inherited_evidence(db, "B")
    event = Event(
        source="test",
        external_id="fast-path",
        timestamp=utc_now_naive(),
        summary="Test",
    )
    db.add(event)
    db.flush()
    db.add(
        Mapping(
            event_id=event.id,
            control_item_id=a.id,
            confidence=1,
            method="test",
            mapped_by="test",
        )
    )
    db.flush()
    assert has_inherited_evidence(db, "B")
    selection.document = {"enabled": ["B"], "default": "B"}
    db.flush()
    assert not has_inherited_evidence(db, "B")
    db.add(
        CrossFrameworkControlLink(
            source_control_id=a.id, target_control_id=b.id, rationale="Direct"
        )
    )
    db.flush()
    assert not has_inherited_evidence(db, "B")
    selection.document = {"enabled": ["A", "B"], "default": "B"}
    db.flush()
    assert has_inherited_evidence(db, "B")
