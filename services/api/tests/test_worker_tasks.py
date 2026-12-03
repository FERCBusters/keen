"""Worker task contracts: session pairing, fanout payloads and backfill flow."""

import contextlib
import uuid
from datetime import datetime, timedelta
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import ANY, MagicMock, patch

import pytest
from app.worker import tasks as wt
from app.worker.celery_app import (
    celery_app,
)
from celery.schedules import crontab
from sqlalchemy.exc import OperationalError

from tests.source_types import HTTP_INGEST_SOURCES, SOURCE_RUN_SECONDS

RESULT = [{"ok": True}]

MATERIALISE_TASKS = [
    ("materialize_scheduled_audits_task", "materialize_due_scheduled_audits"),
    (
        "materialize_missing_monthly_zero_metrics_task",
        "materialize_missing_monthly_zero_metrics",
    ),
]

THREAD = MagicMock(
    id="7f28e6a8-1111-4a2b-9c3d-5e6f70819203",
    event_id="9c01be44-4444-4d5e-af6a-819203456778",
    status="open",
    created_by_user_id="550e8400-e29b-41d4-a716-446655440001",
    created_at=datetime(2026, 10, 9, 12, 0),
    updated_at=datetime(2026, 10, 9, 13, 0),
    last_admin_reply_at=datetime(2026, 10, 9, 14, 0),
)
POST = MagicMock(
    id="aa11ac22-2222-4b3c-8d4e-6f7081920345",
    thread_id="7f28e6a8-1111-4a2b-9c3d-5e6f70819203",
    author_user_id="bb22ad33-3333-4c4d-9e5f-708192034560",
    body="what happened?",
)
EVENT = MagicMock(
    id="e1",
    timestamp=datetime(2026, 10, 9, 12, 30),
    source="taiga",
    system="prod",
    actor="alice",
    action="build",
    outcome="info",
    severity=3,
    summary="A thing happened",
)


USER = MagicMock(username="alice")


def control(c_ref="A.9.1"):
    return MagicMock(
        framework_slug="KEEN-AF:1.0",
        type="annex_control",
        ref=c_ref,
        title="T",
        in_scope=True,
    )


@contextlib.contextmanager
def running_session(dbs):
    """Patch SessionLocal to hand out pre-made fake sessions.

    The fake sessions support both `SessionLocal()` and
    `with SessionLocal() as db:` call sites used by the tasks.
    """

    created: list = []
    pool = list(dbs)

    def make_session():
        db = pool.pop(0) if pool else MagicMock()
        db.__enter__.return_value = db
        db.__exit__.return_value = False
        created.append(db)
        return db

    with patch.object(wt, "SessionLocal", make_session):
        yield created


def make_db(model_results, *, join_rows=None):
    """Mock db whose .query(Model) chains resolve per-model first() values.

    model_results maps a model class name to either a scalar `.first()`
    value or a list consumed in call order; `join_rows` feeds the joined
    attachment/artifact query; `ControlItem_rows` feeds both control queries.
    """
    consumed: dict[str, int] = {}

    def query(model, *extra_models):
        chain = MagicMock()
        name = getattr(model, "__name__", None)
        if extra_models or (name and "Attachment" in name):
            joined = chain.join.return_value.filter.return_value.order_by
            joined.return_value.all.return_value = join_rows or []
            return chain
        result = model_results.get(name)
        import sys as _sys

        print("Q", name, "got", bool(result), file=_sys.stderr)
        if isinstance(result, list):
            index = consumed.setdefault(name, 0)
            consumed[name] += 1
            value = result[min(index, len(result) - 1)]
        else:
            value = result
        chain.filter.return_value.first.return_value = value
        if name == "ControlItem":
            control_rows = model_results.get("ControlItem_rows") or []
            base = chain.join.return_value.filter.return_value
            base.filter.return_value.order_by.return_value.all.return_value = (
                control_rows
            )
            base.filter.return_value.filter.return_value.order_by.return_value.all.return_value = control_rows
            base.order_by.return_value.all.return_value = control_rows
        return chain

    db = MagicMock()
    db.query.side_effect = query
    return db


def fake_webhook_config(enabled=True):
    config = MagicMock()
    config.any_enabled.return_value = enabled
    return config


@contextlib.contextmanager
def webhook_harness(config):
    """Patch from_settings and expose capture slots to callers."""
    stack = contextlib.ExitStack()
    stack.enter_context(
        patch.object(
            wt.OutboundWebhookConfig,
            "from_settings",
            classmethod(lambda cls, **kw: config),
        )
    )
    links = stack.enter_context(
        patch.object(wt, "build_question_links", return_value={"event": "/e"})
    )
    exported = {"links": links, "config": config}
    with stack:
        yield exported


def feature_gate(enabled=True):
    state_obj = MagicMock()
    state_obj.enabled.return_value = enabled
    return state_obj


# Tasks using `with SessionLocal() as db:` close via __exit__; the rest
# close explicitly in a finally block.
@pytest.mark.parametrize("source", HTTP_INGEST_SOURCES)
def test_ingest_tasks_bound_sessions(source):
    # Each polled source has one collection task, which opens a session for
    # the collector its own module declares and closes it afterwards.
    module = import_module(f"app.ingest.{source}")
    with (
        running_session([]) as sessions,
        patch.object(module, f"ingest_{source}_all", return_value=RESULT) as ingest,
    ):
        task = getattr(wt, f"ingest_{source}_all_task")
        assert task is wt.COLLECTION_TASKS[source]
        output = task()
    assert output == RESULT
    ingest.assert_called_once_with(sessions[0])
    assert sessions[0].__exit__.call_count == 1


@pytest.mark.parametrize("task_name,fn_name", MATERIALISE_TASKS)
def test_materialise_tasks_close_session(task_name, fn_name):
    with (
        running_session([]) as sessions,
        patch.object(wt, fn_name, return_value={"created": 1}),
    ):
        task = getattr(wt, task_name)
        assert task() == {"created": 1}
    sessions[0].close.assert_called_once()


def test_quiz_rounds_close_before_new_ones_open():
    calls = []
    with (
        running_session([]) as sessions,
        patch.object(
            wt,
            "close_due_quiz_rounds",
            side_effect=lambda db: calls.append("close") or 1,
        ),
        patch.object(
            wt,
            "materialize_due_quiz_rounds",
            side_effect=lambda db: calls.append("open") or 2,
        ),
        patch.object(
            wt, "invite_waiting", side_effect=lambda db: calls.append("invite") or 3
        ),
    ):
        assert wt.quiz_rounds_task() == {"closed": 1, "opened": 2, "invited": 3}
    assert calls == ["close", "open", "invite"]
    sessions[0].close.assert_called_once()


def test_quiz_invitations_run_for_the_rounds_queued():
    rid = uuid.uuid4()
    with (
        running_session([]) as sessions,
        patch.object(
            wt, "send_quiz_invitations", return_value={"invited": 2}
        ) as invite,
    ):
        assert wt.send_quiz_invitations_task([str(rid)]) == {"invited": 2}
    invite.assert_called_once_with(sessions[0], [rid])
    sessions[0].close.assert_called_once()


def test_reminders_go_to_audit_attendees_quiz_participants_and_legal_owners():
    with (
        running_session([]) as sessions,
        patch.object(wt, "send_audit_reminders", return_value={"sent": 1}) as audits,
        patch.object(wt, "send_quiz_reminders", return_value={"sent": 2}) as quizzes,
        patch.object(
            wt, "send_assessment_reminders", return_value={"sent": 3}
        ) as legal,
    ):
        assert wt.send_reminders_task() == {
            "audits": {"sent": 1},
            "quizzes": {"sent": 2},
            "legal_register": {"sent": 3},
        }
    audits.assert_called_once_with(sessions[0])
    quizzes.assert_called_once_with(sessions[0])
    legal.assert_called_once_with(sessions[0])
    sessions[0].close.assert_called_once()


def test_refresh_event_counter_cache_task():
    with (
        running_session([]) as sessions,
        patch.object(
            wt, "refresh_framework_event_counts_cache", return_value=["F1"]
        ) as refresh,
    ):
        assert wt.refresh_event_counter_cache_task() == {"frameworks": ["F1"]}
    refresh.assert_called_once_with(sessions[0])


def test_send_question_webhooks_disabled_early():
    with webhook_harness(fake_webhook_config(enabled=False)):
        assert wt.send_question_webhooks_task("t", "p") == {"enabled": False}
        assert wt.send_question_reply_webhooks_task("t", "p") == {"enabled": False}


def test_send_question_webhooks_invalid_ids():
    with webhook_harness(fake_webhook_config(enabled=True)):
        for task in (
            wt.send_question_webhooks_task,
            wt.send_question_reply_webhooks_task,
        ):
            assert task("not-a-uuid", "p") == {
                "enabled": False,
                "error": "invalid ids",
            }
            assert task(None, "p") == {"enabled": False, "error": "invalid ids"}


def test_send_question_webhooks_task_full_flow():
    config = fake_webhook_config()
    feature_state = feature_gate(True)
    user = MagicMock(username="alice")
    db = make_db(
        {
            "EventQuestionThread": THREAD,
            "EventQuestionPost": POST,
            "Event": EVENT,
            "User": [user],
            "ControlItem_rows": [control()],
        },
        join_rows=[
            (
                MagicMock(post_id="p1", created_at=datetime(2026, 10, 1)),
                MagicMock(
                    id="a1",
                    meta={"filename": "report.pdf"},
                    content_type="application/pdf",
                    size_bytes=120,
                ),
            )
        ],
    )
    built: dict = {}

    with (
        running_session([db]),
        patch("app.services.features.state", lambda d: feature_state),
        webhook_harness(config),
        patch.object(
            wt, "send_question_created_webhooks", return_value={"enabled": True}
        ) as send_created,
        patch.object(
            wt, "build_generic_payload", side_effect=lambda **kw: built.update(kw) or kw
        ),
    ):
        result = wt.send_question_webhooks_task(THREAD.id, POST.id)
    assert result == {"enabled": True}
    send_created.assert_called_once_with(config, built)
    assert built["event"]["summary"] == "A thing happened"
    assert built["event"]["source"] == "taiga"
    assert built["thread"]["created_by_username"] == "alice"
    assert built["thread"]["status"] == "open"
    assert built["post"]["body"] == "what happened?"
    assert built["post"]["author_username"] == "alice"
    assert built["post"]["attachments"] == [
        {
            "artifact_id": "a1",
            "filename": "report.pdf",
            "content_type": "application/pdf",
            "size_bytes": 120,
            "download_url": "/api/v1/artifacts/a1/download",
        }
    ]
    assert built["controls"] == [
        {
            "framework_slug": "KEEN-AF:1.0",
            "type": "annex_control",
            "ref": "A.9.1",
            "title": "T",
            "in_scope": True,
        }
    ]
    assert built["links"] == {"event": "/e"}
    db.close.assert_called_once()


def test_send_question_reply_webhooks_task_full_flow():
    config = fake_webhook_config()
    feature_state = feature_gate(True)
    poster = MagicMock(username="bob", role="admin")
    db = make_db(
        {
            "EventQuestionThread": THREAD,
            "EventQuestionPost": POST,
            "Event": EVENT,
            "User": [USER, poster],
            "ControlItem_rows": [],
        },
        join_rows=[],
    )
    built: dict = {}

    with (
        running_session([db]),
        patch("app.services.features.state", lambda d: feature_state),
        webhook_harness(config),
        patch.object(
            wt, "send_question_reply_webhooks", return_value={"enabled": True}
        ) as send_reply,
        patch.object(
            wt, "build_generic_payload", side_effect=lambda **kw: built.update(kw) or kw
        ),
    ):
        result = wt.send_question_reply_webhooks_task(THREAD.id, POST.id)
    assert result == {"enabled": True}
    assert built["event_type"] == "keen.question.replied"
    assert built["extra"]["reply"] == {"as": "admin"}
    assert built["post"]["author_username"] == "bob"
    assert built["thread"]["created_by_username"] == "alice"
    assert built["thread"]["last_admin_reply_at"].startswith("2026-10-09T14:")
    send_reply.assert_called_once()


def test_send_question_webhooks_reply_role_falls_back_to_author():
    config = fake_webhook_config()
    feature_state = feature_gate(True)
    poster = MagicMock(username="bob", role="COPYIST")
    db = make_db(
        {
            "EventQuestionThread": THREAD,
            "EventQuestionPost": POST,
            "Event": EVENT,
            "User": [MagicMock(username="alice"), poster],
            "ControlItem_rows": [],
        },
        join_rows=[],
    )
    built: dict = {}
    with (
        running_session([db]),
        patch("app.services.features.state", lambda d: feature_state),
        webhook_harness(config),
        patch.object(wt, "send_question_reply_webhooks", return_value={}),
        patch.object(
            wt, "build_generic_payload", side_effect=lambda **kw: built.update(kw) or kw
        ),
    ):
        wt.send_question_reply_webhooks_task(THREAD.id, POST.id)
    assert built["extra"]["reply"] == {"as": "author"}


def test_send_question_webhooks_features_gate():
    config = fake_webhook_config()
    feature_state = feature_gate(False)
    db = make_db({"EventQuestionThread": None})
    with (
        running_session([db]),
        patch("app.services.features.state", lambda d: feature_state),
        webhook_harness(config),
    ):
        for task in (
            wt.send_question_webhooks_task,
            wt.send_question_reply_webhooks_task,
        ):
            assert task(THREAD.id, POST.id) == {"enabled": False}


def test_send_question_webhooks_missing_thread_or_post():
    config = fake_webhook_config()
    feature_state = feature_gate(True)
    db = make_db({"EventQuestionThread": THREAD, "EventQuestionPost": None})
    with (
        running_session([db]),
        patch("app.services.features.state", lambda d: feature_state),
        webhook_harness(config),
    ):
        assert wt.send_question_webhooks_task(THREAD.id, POST.id) == {
            "enabled": False,
            "error": "thread/post not found",
        }


def test_send_question_webhooks_fanout_failures_are_best_effort():
    config = fake_webhook_config()
    feature_state = feature_gate(True)
    for task, send_attr in (
        (wt.send_question_webhooks_task, "send_question_created_webhooks"),
        (wt.send_question_reply_webhooks_task, "send_question_reply_webhooks"),
    ):
        db = make_db(
            {"EventQuestionThread": THREAD, "EventQuestionPost": POST, "Event": EVENT}
        )
        with (
            running_session([db]),
            patch("app.services.features.state", lambda d: feature_state),
            webhook_harness(config),
            patch.object(wt, send_attr, side_effect=OSError("down")),
        ):
            result = task(THREAD.id, POST.id)
        assert result == {
            "enabled": True,
            "error": "Webhook delivery failed; check connectivity and configuration",
        }


def test_backfill_rule_task_short_batch_completion():
    dbs = [MagicMock()]
    with (
        running_session(dbs),
        patch("app.worker.rule_backfill.process_batch", return_value=False) as batch,
        patch.object(wt.backfill_rule_task, "delay") as requeue,
    ):
        wt.backfill_rule_task("11111111-1111-1111-1111-111111111111")
    batch.assert_called_once()
    requeue.assert_not_called()
    dbs[0].get.assert_not_called()


def test_backfill_rule_task_requeues_after_batches():
    dbs = [MagicMock()]
    calls = {"count": 0}

    def batch(_id):
        calls["count"] += 1
        return True

    with (
        running_session(dbs),
        patch("app.worker.rule_backfill.process_batch", side_effect=batch),
        patch.object(wt.backfill_rule_task, "delay") as requeue,
    ):
        wt.backfill_rule_task("11111111-1111-1111-1111-111111111111")
    assert calls["count"] == 20
    requeue.assert_called_once_with("11111111-1111-1111-1111-111111111111")


def test_backfill_rule_task_failures_mark_the_job_failed():
    dbs = [MagicMock()]
    job = MagicMock(status="running")
    dbs[0].get.return_value = job
    with (
        running_session(dbs),
        patch(
            "app.worker.rule_backfill.process_batch",
            side_effect=RuntimeError("rule exploded"),
        ),
        patch.object(wt.backfill_rule_task, "delay") as requeue,
    ):
        wt.backfill_rule_task("11111111-1111-1111-1111-111111111111")
    assert job.status == "failed"
    assert "check the saved rule" in job.error
    dbs[0].commit.assert_called_once()
    requeue.assert_not_called()

    # Terminal jobs are left alone.
    dbs2 = [MagicMock()]
    done_job = MagicMock(status="completed")
    dbs2[0].get.return_value = done_job
    with (
        running_session(dbs2),
        patch(
            "app.worker.rule_backfill.process_batch", side_effect=RuntimeError("boom")
        ),
    ):
        wt.backfill_rule_task("11111111-1111-1111-1111-111111111111")
    assert done_job.status == "completed"
    dbs2[0].commit.assert_not_called()


@pytest.mark.parametrize("pgcode", ["40P01", "55P03"], ids=["deadlock", "lock-timeout"])
def test_a_backfill_batch_that_loses_a_lock_is_left_for_the_recovery_task(pgcode):
    # A batch commits whole or rolls back whole. One that loses a deadlock or
    # a lock wait to other evidence writers changed nothing, so the job is not
    # failed: the recovery task continues it from its cursor.
    lost = OperationalError("INSERT", {}, SimpleNamespace(pgcode=pgcode))
    dbs = [MagicMock()]
    with (
        running_session(dbs),
        patch("app.worker.rule_backfill.process_batch", side_effect=lost) as batch,
        patch.object(wt.backfill_rule_task, "delay") as requeue,
    ):
        wt.backfill_rule_task("11111111-1111-1111-1111-111111111111")
    batch.assert_called_once()
    requeue.assert_not_called()
    # No session was opened to mark the job failed.
    dbs[0].get.assert_not_called()
    dbs[0].commit.assert_not_called()


def test_a_backfill_batch_that_fails_at_the_database_otherwise_fails_the_job():
    refused = OperationalError("SELECT", {}, SimpleNamespace(pgcode="57014"))
    dbs = [MagicMock()]
    job = MagicMock(status="running")
    dbs[0].get.return_value = job
    with (
        running_session(dbs),
        patch("app.worker.rule_backfill.process_batch", side_effect=refused),
        patch.object(wt.backfill_rule_task, "delay"),
    ):
        wt.backfill_rule_task("11111111-1111-1111-1111-111111111111")
    assert job.status == "failed"
    dbs[0].commit.assert_called_once()


def test_recover_rule_backfills_task_requeues():
    with (
        patch.object(wt.backfill_rule_task, "delay") as requeue,
        patch(
            "app.worker.rule_backfill.recover_jobs",
            lambda *a, **kw: [uuid.UUID("22222222-2222-2222-2222-222222222222")],
        ),
    ):
        wt.recover_rule_backfills_task()
    requeue.assert_called_once_with("22222222-2222-2222-2222-222222222222")


def test_integration_tasks_delegate():
    with patch("app.integrations.runtime.run_job") as run_job:
        wt.integration_run_task("run-1")
    run_job.assert_called_once_with("run-1")
    with patch("app.integrations.runtime.tick") as tick:
        wt.integration_tick_task()
    tick.assert_called_once()


class FakeSelfTask:
    def __init__(self):
        self.calls = []

    def apply_async(self, **kwargs):
        self.calls.append(kwargs)


def test_evidence_retention_task_self_schedules_only_on_progress():
    import fakeredis

    store = fakeredis.FakeRedis()
    for run_result in (True, False):
        with (
            running_session([]),
            patch("app.services.evidence_retention.get_valkey", return_value=store),
            patch.object(wt.evidence_retention_task, "apply_async") as requeue,
            patch(
                "app.services.evidence_retention.run_retention", return_value=run_result
            ),
        ):
            wt.evidence_retention_task()
        calls = [c.kwargs for c in requeue.call_args_list]
        if run_result:
            assert calls == [{"kwargs": {"chain": ANY}, "countdown": 1}]
            store.delete("keen:evidence-retention:chain")
        else:
            assert calls == []
            assert store.get("keen:evidence-retention:chain") is None


def test_one_evidence_retention_chain_works_at_a_time():
    # Each scheduled run that found work used to start a chain of its own, so a
    # long transaction met one exclusive lease request per accumulated chain.
    import fakeredis
    from app.services import evidence_retention as r

    store = fakeredis.FakeRedis()
    results = [True, True, False]
    with (
        patch.object(r, "get_valkey", return_value=store),
        patch.object(r, "run_retention", side_effect=results) as run,
        patch.object(wt.evidence_retention_task, "apply_async") as requeue,
    ):
        wt.evidence_retention_task()
        (call,) = requeue.call_args_list
        token = call.kwargs["kwargs"]["chain"]
        # Scheduled runs while the chain is live leave the work to it.
        wt.evidence_retention_task()
        wt.evidence_retention_task()
        assert run.call_count == 1
        # A run of a chain that is no longer live stops.
        wt.evidence_retention_task(chain="another")
        assert run.call_count == 1
        wt.evidence_retention_task(chain=token)
        assert run.call_count == 2
        assert 0 < store.ttl(r.CHAIN_KEY) <= r.CHAIN_SECONDS
        # Another chain's end leaves this one live.
        r.end_chain("another")
        assert store.get(r.CHAIN_KEY) is not None
        # The chain ends when its work does, and the next scheduled run starts one.
        wt.evidence_retention_task(chain=token)
        assert store.get(r.CHAIN_KEY) is None
    assert run.call_count == 3


def test_a_failed_retention_run_lets_the_next_scheduled_run_start_a_chain():
    import fakeredis
    from app.services import evidence_retention as r

    store = fakeredis.FakeRedis()
    with (
        patch.object(r, "get_valkey", return_value=store),
        patch.object(r, "run_retention", side_effect=RuntimeError("stopped")),
        pytest.raises(RuntimeError),
    ):
        wt.evidence_retention_task()
    assert store.get(r.CHAIN_KEY) is None


def test_without_valkey_retention_runs_as_before():
    from app.services import evidence_retention as r

    with (
        patch.object(r, "get_valkey", side_effect=ConnectionError("down")),
        patch.object(r, "run_retention", return_value=True) as run,
        patch.object(wt.evidence_retention_task, "apply_async") as requeue,
    ):
        wt.evidence_retention_task()
        wt.evidence_retention_task(chain="kept")
        r.end_chain("kept")
    assert run.call_count == 2
    assert requeue.call_args_list[1].kwargs["kwargs"] == {"chain": "kept"}


def test_audit_log_retention_deletes_expired_records_in_short_batches(
    contract_db, monkeypatch
):
    from app.db.models import AuditLog
    from app.worker.celery_app import celery_app
    from mosp.core.datetime_utils import utc_now_naive
    from mosp.services import audit_retention
    from sqlalchemy.orm import sessionmaker

    # Each batch commits in its own session, as the worker's would.
    monkeypatch.setattr(
        audit_retention,
        "SessionLocal",
        sessionmaker(
            bind=contract_db.get_bind(),
            autoflush=False,
            join_transaction_mode="create_savepoint",
        ),
    )
    monkeypatch.setattr(audit_retention, "BATCH_SIZE", 2)
    monkeypatch.setattr(audit_retention, "BATCHES_PER_RUN", 2)
    monkeypatch.setattr(audit_retention.settings, "audit_log_retention_days", 400)
    now = utc_now_naive()
    ages = [900, 700, 600, 500, 401, 399, 1, 0]
    for days in ages:
        contract_db.add(
            AuditLog(
                ts=now - timedelta(days=days, minutes=1),
                method="GET",
                path=f"/v1/aged/{days}",
                status_code=200,
                duration_ms=1,
            )
        )
    contract_db.commit()

    def kept():
        contract_db.expire_all()
        return sorted(
            int(path.rsplit("/", 1)[1])
            for (path,) in contract_db.query(AuditLog.path).filter(
                AuditLog.path.like("/v1/aged/%")
            )
        )

    with patch.object(wt.audit_log_retention_task, "apply_async") as requeue:
        # A run stops after its batches and queues the next at once.
        assert wt.audit_log_retention_task() == {"removed": 4, "more": True}
        assert [c.kwargs for c in requeue.call_args_list] == [{"countdown": 1}]
        assert kept() == [0, 1, 399, 401]
        assert wt.audit_log_retention_task() == {"removed": 1, "more": False}
        assert requeue.call_count == 1
    assert kept() == [0, 1, 399]

    # 0 keeps every record.
    monkeypatch.setattr(audit_retention.settings, "audit_log_retention_days", 0)
    contract_db.add(
        AuditLog(
            ts=now - timedelta(days=10000),
            method="GET",
            path="/v1/aged/10000",
            status_code=200,
            duration_ms=1,
        )
    )
    contract_db.commit()
    assert wt.audit_log_retention_task() == {"removed": 0, "more": False}
    assert kept() == [0, 1, 399, 10000]
    # The nightly schedule runs it on the internal queue.
    entry = celery_app.conf.beat_schedule["audit-log-retention-daily"]
    assert entry["task"] == wt.audit_log_retention_task.name
    assert celery_app.amqp.router.route({}, entry["task"])["queue"].name == "celery"


def test_security_notifications_task():
    with (
        patch(
            "mosp.services.security_notifications.deliver_pending", return_value=[1]
        ) as deliver,
        patch("app.services.inbox.tidy") as tidy,
        patch("app.services.inbox.withhold") as withhold,
    ):
        assert wt.security_notifications_task() == [1]
    deliver.assert_called_once()
    # Mail for accounts deactivated since it was queued is failed first.
    (model,), _ = withhold.call_args
    assert model.__name__ == "SecurityNotification"
    # What the outbox keeps of sent mail is tidied after every run.
    (model,), _ = tidy.call_args
    assert model.__name__ == "SecurityNotification"


def test_notification_emails_task():
    # Notification mail is sent from its own outbox, on its own schedule.
    with patch("app.services.inbox.deliver_pending", return_value=2) as deliver:
        assert wt.notification_emails_task() == 2
    deliver.assert_called_once()
    entry = celery_app.conf.beat_schedule["notification-emails"]
    assert entry["task"] == wt.notification_emails_task.name


def test_ingest_source_connection_task_routes_and_validates():
    dbs = [MagicMock()]
    with (
        running_session(dbs),
        patch.object(
            wt.ingest_imap_connection_task, "delay", return_value=MagicMock(id="task-9")
        ) as imap_delay,
    ):
        assert wt.ingest_source_connection_task("imap", "conn-1") == {
            "task_id": "task-9"
        }
    imap_delay.assert_called_once_with("conn-1")

    dbs = [MagicMock()]
    with (
        running_session(dbs),
        patch("app.ingest.taiga.ingest_taiga_all", return_value=RESULT) as taiga_ingest,
    ):
        assert wt.ingest_source_connection_task("taiga", "conn-2") == RESULT
    taiga_ingest.assert_called_once_with(dbs[0], connection_id="conn-2")

    with pytest.raises(ValueError, match="^Unknown polling source$"):
        wt.ingest_source_connection_task("kermit", "conn-1")


def test_dispatch_imap_task_gates_and_queues():
    with (
        patch.object(wt.settings, "imap_enabled", False),
        patch.object(wt.settings, "demo_mode", False),
    ):
        assert wt.dispatch_imap_task() == {"queued": 0}

    dbs = [MagicMock()]
    with (
        patch.object(wt.settings, "imap_enabled", True),
        patch.object(wt.settings, "demo_mode", True),
    ):
        assert wt.dispatch_imap_task() == {"queued": 0}

    with (
        patch.object(wt.settings, "imap_enabled", True),
        patch.object(wt.settings, "demo_mode", False),
        patch("app.services.ingestion_pause.is_paused", lambda db, source: True),
        running_session(dbs),
    ):
        assert wt.dispatch_imap_task() == {"queued": 0, "paused": True}

    from app.ingest.connections import Connection

    manageable = Connection("conn-1", "imap", "Primary", {}, {}, None, True, "database")
    environment = Connection(
        "conn-2", "imap", "Managed", {}, {}, None, True, "environment"
    )

    dbs = [MagicMock()]
    with (
        patch.object(wt.settings, "imap_enabled", True),
        patch.object(wt.settings, "demo_mode", False),
        patch("app.services.ingestion_pause.is_paused", lambda db, source: False),
        patch(
            "app.ingest.connections.connections", return_value=[manageable, environment]
        ),
        patch("app.ingest.connections.deployment_settings.demo_mode", False),
        patch("app.ingest.connections.deployment_settings.imap_enabled", True),
        running_session(dbs),
        patch.object(wt.ingest_imap_connection_task, "delay") as imap_delay,
    ):
        assert wt.dispatch_imap_task() == {"queued": 1}
    imap_delay.assert_called_once_with("conn-1")
    # Environment-managed connections never get queued.
    assert [call.args[0] for call in imap_delay.call_args_list] == ["conn-1"]


class _BrokenControl:
    """A catalogue row whose attributes fail when the payload is built."""

    framework_slug = "KEEN-AF:1.0"
    type = "annex_control"
    ref = "A.1"
    title = "T"

    @property
    def in_scope(self):
        raise RuntimeError("catalogue unavailable")


def test_reply_webhook_reports_missing_thread_or_post():
    # A reply fanout for a post that no longer exists reports the gap instead
    # of building a payload from missing rows.
    config = fake_webhook_config()
    feature_state = feature_gate(True)
    db = make_db({"EventQuestionThread": THREAD, "EventQuestionPost": None})
    with (
        running_session([db]),
        patch("app.services.features.state", lambda d: feature_state),
        webhook_harness(config),
        patch.object(wt, "send_question_reply_webhooks") as send_reply,
    ):
        assert wt.send_question_reply_webhooks_task(THREAD.id, POST.id) == {
            "enabled": False,
            "error": "thread/post not found",
        }
    send_reply.assert_not_called()
    db.close.assert_called_once()


def test_reply_webhook_payload_lists_attachments_and_controls():
    # A reply carries the post's attachments and the event's control mappings.
    config = fake_webhook_config()
    feature_state = feature_gate(True)
    poster = MagicMock(username="bob", role="normal")
    db = make_db(
        {
            "EventQuestionThread": THREAD,
            "EventQuestionPost": POST,
            "Event": EVENT,
            "User": [USER, poster],
            "ControlItem_rows": [control("A.5.1"), control("A.5.2")],
        },
        join_rows=[
            (
                MagicMock(post_id="p1", created_at=datetime(2026, 10, 1)),
                MagicMock(
                    id="a2",
                    meta={"filename": "screenshot.png"},
                    content_type="image/png",
                    size_bytes=42,
                ),
            )
        ],
    )
    built: dict = {}
    with (
        running_session([db]),
        patch("app.services.features.state", lambda d: feature_state),
        webhook_harness(config),
        patch.object(wt, "send_question_reply_webhooks", return_value={}),
        patch.object(
            wt, "build_generic_payload", side_effect=lambda **kw: built.update(kw) or kw
        ),
    ):
        wt.send_question_reply_webhooks_task(THREAD.id, POST.id)
    assert built["post"]["attachments"] == [
        {
            "artifact_id": "a2",
            "filename": "screenshot.png",
            "content_type": "image/png",
            "size_bytes": 42,
            "download_url": "/api/v1/artifacts/a2/download",
        }
    ]
    assert [c["ref"] for c in built["controls"]] == ["A.5.1", "A.5.2"]
    assert built["controls"][0]["in_scope"] is True


@pytest.mark.parametrize(
    "task_name,send_attr",
    [
        ("send_question_webhooks_task", "send_question_created_webhooks"),
        ("send_question_reply_webhooks_task", "send_question_reply_webhooks"),
    ],
)
def test_webhook_payloads_tolerate_malformed_artifact_metadata_and_catalogue_errors(
    task_name, send_attr
):
    # Artifact metadata that is not an object yields no filename, and a failing
    # control lookup leaves the controls list empty; the fanout still happens.
    config = fake_webhook_config()
    feature_state = feature_gate(True)
    db = make_db(
        {
            "EventQuestionThread": THREAD,
            "EventQuestionPost": POST,
            "Event": EVENT,
            "User": [USER, MagicMock(username="bob", role="normal")],
            "ControlItem_rows": [_BrokenControl()],
        },
        join_rows=[
            (
                MagicMock(post_id="p1", created_at=datetime(2026, 10, 1)),
                MagicMock(
                    id="a3",
                    meta="not-an-object",
                    content_type="text/plain",
                    size_bytes=7,
                ),
            )
        ],
    )
    built: dict = {}
    with (
        running_session([db]),
        patch("app.services.features.state", lambda d: feature_state),
        webhook_harness(config),
        patch.object(wt, send_attr, return_value={"enabled": True}) as send,
        patch.object(
            wt, "build_generic_payload", side_effect=lambda **kw: built.update(kw) or kw
        ),
    ):
        assert getattr(wt, task_name)(THREAD.id, POST.id) == {"enabled": True}
    send.assert_called_once()
    assert built["post"]["attachments"][0]["filename"] is None
    assert built["post"]["attachments"][0]["artifact_id"] == "a3"
    assert built["controls"] == []


def test_ingest_imap_connection_task_binds_a_session_to_one_connection():
    # The per-connection IMAP task hands its own session and the connection id
    # to the collector and closes the session afterwards.
    with (
        running_session([]) as sessions,
        patch("app.ingest.imap.ingest_imap_all", return_value=RESULT) as ingest,
    ):
        assert wt.ingest_imap_connection_task("conn-7") == RESULT
    ingest.assert_called_once_with(sessions[0], connection_id="conn-7")
    assert sessions[0].__exit__.call_count == 1


def test_dispatch_imap_task_queues_nothing_without_enabled_connections():
    dbs = [MagicMock()]
    with (
        patch.object(wt.settings, "imap_enabled", True),
        patch.object(wt.settings, "demo_mode", False),
        patch("app.services.ingestion_pause.is_paused", lambda db, source: False),
        patch("app.ingest.connections.connections", return_value=[]),
        patch("app.ingest.connections.deployment_settings.demo_mode", False),
        patch("app.ingest.connections.deployment_settings.imap_enabled", True),
        running_session(dbs),
        patch.object(wt.ingest_imap_connection_task, "delay") as imap_delay,
    ):
        assert wt.dispatch_imap_task() == {"queued": 0}
    imap_delay.assert_not_called()


def test_every_scheduled_interval_is_the_interval_its_schedule_names():
    """A crontab step only divides its field: "*/110" minutes runs hourly.

    Each stepped crontab field must therefore divide its range, so the gap
    between runs is the step throughout; a collection whose interval is no
    divisor of an hour is scheduled in seconds, as its entry name says.
    """

    def step(text):
        return int(text[2:]) if str(text).startswith("*/") else None

    assert step("*/110") == 110 and 60 % 110 != 0  # the shape this test refuses
    entries = celery_app.conf.beat_schedule
    for name, entry in entries.items():
        schedule = entry["schedule"]
        if isinstance(schedule, crontab):
            for text, size in ((schedule._orig_minute, 60), (schedule._orig_hour, 24)):
                if step(text) is not None:
                    assert size % step(text) == 0, name
    assert entries["ingest-github"]["schedule"] == 110 * 60
    assert entries["ingest-forgejo"]["schedule"] == 95 * 60
    assert entries["ingest-jenkins"]["schedule"] == 75 * 60
    assert entries["ingest-bookstack"]["schedule"] == 61 * 60
    assert entries["ingest-rss"]["schedule"] == 45 * 60
    assert entries["ingest-taiga"]["schedule"] == 25 * 60
    # A source's run budget sits below the interval between its runs.
    for source in HTTP_INGEST_SOURCES:
        task = f"app.worker.tasks.ingest_{source}_all_task"
        (schedule,) = [e["schedule"] for e in entries.values() if e["task"] == task]
        interval = (
            60 * 60 // len(schedule.minute)
            if isinstance(schedule, crontab)
            else schedule
        )
        assert SOURCE_RUN_SECONDS[source] < interval, source
