"""Keen chat's per-person limits hold when requests arrive together.

Each limit counts what one person already holds and then adds to it; two
requests counting at once must not both pass. These run on committing
sessions in separate threads, so each sees only what the other committed.
"""

import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, BrokenBarrierError

import fakeredis
import pytest
from app.db.models import ChatConversation, User
from app.services.chat import store
from mosp.services.errors import DomainError
from sqlalchemy.orm import Session

from tests.conftest import contract_postgres_engine  # noqa: F401


@pytest.fixture
def person(contract_postgres_engine, monkeypatch):  # noqa: F811
    engine = contract_postgres_engine
    redis = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(store, "get_valkey", lambda: redis)
    with Session(engine) as db:
        user = User(
            username="chat-race-" + uuid.uuid4().hex,
            password_hash="unused-synthetic-test-hash",
            role="normal",
            is_active=True,
        )
        db.add(user)
        db.commit()
        user_id = user.id
    try:
        yield engine, user_id
    finally:
        with Session(engine) as db:
            db.query(ChatConversation).filter_by(user_id=user_id).delete()
            db.query(User).filter_by(id=user_id).delete()
            db.commit()


def _together(engine, user_id, operation, arguments):
    """Run ``operation`` for each argument at once. Each request, once it has
    counted what the person holds, waits for the other to count too before it
    adds anything; a request held back by a lock arrives late, and the first
    goes on alone."""
    meet = Barrier(len(arguments))

    def run(argument):
        with Session(engine) as db:
            user = db.get(User, user_id)
            add = db.add

            def counted_then_add(row):
                try:
                    meet.wait(timeout=2)
                except BrokenBarrierError:
                    pass
                add(row)

            db.add = counted_then_add
            try:
                operation(db, user, argument)
                return 200
            except DomainError as error:
                return error.status_code

    with ThreadPoolExecutor(max_workers=len(arguments)) as pool:
        return sorted(pool.map(run, arguments))


def test_two_turns_started_together_count_against_one_allowance(person, monkeypatch):
    engine, user_id = person
    monkeypatch.setattr(store, "MAX_RUNNING_TURNS", 1)
    with Session(engine) as db:
        user = db.get(User, user_id)
        first, second = (store.create(db, user=user)["id"] for _ in range(2))
    outcomes = _together(
        engine,
        user_id,
        lambda db, user, cid: store.begin_turn(
            db, user=user, conversation_id=cid, text="Hello"
        ),
        [first, second],
    )
    assert outcomes == [200, 429]


def test_uploads_sent_together_count_against_one_allowance(person, monkeypatch):
    engine, user_id = person
    monkeypatch.setattr(store, "MAX_UPLOADS_PER_PERSON", 1)
    with Session(engine) as db:
        user = db.get(User, user_id)
        first, second = (store.create(db, user=user)["id"] for _ in range(2))
    outcomes = _together(
        engine,
        user_id,
        lambda db, user, cid: store.upload(
            db, user=user, conversation_id=cid, filename="a.txt", data=b"a"
        ),
        [first, second],
    )
    assert outcomes == [200, 409]


def test_conversations_started_together_count_against_one_allowance(
    person, monkeypatch
):
    engine, user_id = person
    monkeypatch.setattr(store, "MAX_CONVERSATIONS", 1)
    outcomes = _together(
        engine,
        user_id,
        lambda db, user, _: store.create(db, user=user),
        [1, 2],
    )
    assert outcomes == [200, 409]
