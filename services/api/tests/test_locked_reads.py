"""A row read under a lock holds the values the lock protects.

A session answers a later read of a row it holds with the values it read
before, so a request that reads a record to check access and then locks it
would check its version under the lock against a value another transaction
may have changed. app/db/session.py refreshes the rows every locking read
returns, after flushing the session's own changes to rows of the classes it
locks. These run on separate PostgreSQL connections, as two requests do.
"""

from __future__ import annotations

import uuid

import pytest
from app.db.models import Incident, IncidentPerson, IsmsVendor, Permission, User
from app.services import incidents
from mosp.security.passwords import hash_password
from mosp.services.errors import DomainError
from sqlalchemy import select
from sqlalchemy.orm import Session

# The rows each test stores, removed after it.
_MADE: list[tuple[type, uuid.UUID]] = []


@pytest.fixture
def engine(contract_postgres_engine):
    yield contract_postgres_engine
    with Session(contract_postgres_engine) as db:
        while _MADE:
            model, key = _MADE.pop()
            row = db.get(model, key)
            if row is not None:
                db.delete(row)
        db.commit()


def _vendor(engine, **fields):
    with Session(engine) as db:
        row = IsmsVendor(name="Vendor", **fields)
        db.add(row)
        db.commit()
        _MADE.append((IsmsVendor, row.id))
        return row.id


def _change(engine, model, key, **fields):
    """Commit a change to a row from another connection, as another request."""
    with Session(engine) as db:
        row = db.get(model, key)
        for name, value in fields.items():
            setattr(row, name, value)
        db.commit()


def test_a_locking_read_returns_what_another_transaction_committed(engine):
    vendor_id = _vendor(engine)
    with Session(engine) as db:
        assert db.get(IsmsVendor, vendor_id).name == "Vendor"
        _change(engine, IsmsVendor, vendor_id, name="Renamed")
        locked = db.execute(
            select(IsmsVendor).where(IsmsVendor.id == vendor_id).with_for_update()
        ).scalar_one()
        assert locked.name == "Renamed"
        db.rollback()
        db.get(IsmsVendor, vendor_id)
        _change(engine, IsmsVendor, vendor_id, name="Again")
        assert db.get(IsmsVendor, vendor_id, with_for_update=True).name == "Again"


def test_a_read_without_a_lock_keeps_what_the_session_read(engine):
    vendor_id = _vendor(engine)
    with Session(engine) as db:
        held = db.get(IsmsVendor, vendor_id)
        _change(engine, IsmsVendor, vendor_id, name="Renamed")
        again = db.execute(
            select(IsmsVendor).where(IsmsVendor.id == vendor_id)
        ).scalar_one()
        assert again is held and again.name == "Vendor"


def test_a_locking_read_keeps_the_sessions_own_changes(engine):
    vendor_id = _vendor(engine, description="")
    with Session(engine, autoflush=False) as db:
        held = db.get(IsmsVendor, vendor_id)
        _change(engine, IsmsVendor, vendor_id, name="Renamed")
        held.description = "Kept"
        locked = db.execute(
            select(IsmsVendor).where(IsmsVendor.id == vendor_id).with_for_update()
        ).scalar_one()
        assert (locked.name, locked.description) == ("Renamed", "Kept")
        db.commit()
    with Session(engine) as db:
        assert db.get(IsmsVendor, vendor_id).description == "Kept"


@pytest.fixture
def deleter(engine):
    """An account that deletes incidents and reads one it is named on."""
    with Session(engine) as db:
        code = db.scalar(select(Permission).filter_by(code="incident.delete"))
        if code is None:
            code = Permission(code="incident.delete", description="incident.delete")
            db.add(code)
        user = User(
            username="deleter-" + uuid.uuid4().hex[:8],
            password_hash=hash_password("synthetic-password-for-tests"),
            role="normal",
            is_active=True,
        )
        user.permissions.append(code)
        incident = Incident(title="Breach", status="new")
        db.add_all([user, incident])
        db.flush()
        db.add(IncidentPerson(incident_id=incident.id, user_id=user.id, role="other"))
        db.commit()
        _MADE.extend([(User, user.id), (Incident, incident.id)])
        return user.id, incident.id


def test_an_incident_is_deleted_only_at_the_version_its_deleter_read(engine, deleter):
    user_id, incident_id = deleter
    with Session(engine) as db:
        user = db.get(User, user_id)
        # The deleter reads the incident, then a manager saves it.
        incidents._readable(db, user, incident_id)
        _change(engine, Incident, incident_id, version=2)
        with pytest.raises(DomainError) as refused:
            incidents.delete_incident(
                incident_id=incident_id,
                expected_version=1,
                user=user,
                db=db,
                context=None,
            )
        assert refused.value.status_code == 409
        db.rollback()
        assert incidents.delete_incident(
            incident_id=incident_id,
            expected_version=2,
            user=db.get(User, user_id),
            db=db,
            context=None,
        ) == {"ok": True}
    with Session(engine) as db:
        assert db.get(Incident, incident_id) is None


def test_a_deleter_taken_off_an_incident_cannot_delete_it(engine, deleter, monkeypatch):
    user_id, incident_id = deleter
    lock = incidents._incident

    def taken_off_first(db, ident, **kwargs):
        # A manager takes the deleter off the incident after the deleter's
        # access was checked and before its row is locked; the deleter knows
        # the version that leaves it at.
        with Session(engine) as manager:
            manager.query(IncidentPerson).filter_by(incident_id=incident_id).delete()
            manager.commit()
        return lock(db, ident, **kwargs)

    monkeypatch.setattr(incidents, "_incident", taken_off_first)
    with Session(engine) as db:
        user = db.get(User, user_id)
        with pytest.raises(DomainError) as refused:
            incidents.delete_incident(
                incident_id=incident_id,
                expected_version=1,
                user=user,
                db=db,
                context=None,
            )
        assert (refused.value.status_code, refused.value.detail) == (
            404,
            "Incident not found",
        )
    with Session(engine) as db:
        assert db.get(Incident, incident_id) is not None
