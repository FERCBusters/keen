from __future__ import annotations

import logging
import time
import uuid

from mosp.core.datetime_utils import iso_or_none
from mosp.core.task_deadline import TIME_LIMITS
from mosp.services.audit_retention import remove_expired as remove_expired_audit_logs
from mosp.services.features import state as feature_state
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.agents.credentials import LOCK_NOT_AVAILABLE
from app.core.config import settings
from app.db.models import (
    Anomaly,
    Artifact,
    CommentPost,
    CommentPostAttachment,
    CommentThread,
    ControlItem,
    Event,
    Mapping,
    User,
)
from app.db.session import SessionLocal
from app.ingest.connections import start_run
from app.ingest.registry import Source, polled
from app.ingest.registry import find as find_source
from app.outbound.comment_webhooks import (
    ANOMALY_EVENTS,
    ANOMALY_OPENED,
    CREATED,
    REPLIED,
    OutboundWebhookConfig,
    build_anomaly_payload,
    build_comment_links,
    build_generic_payload,
    send_anomaly_webhooks,
    send_comment_created_webhooks,
    send_comment_reply_webhooks,
)
from app.services import record_types, review_dates
from app.services.anomalies.detection import detect as detect_anomalies
from app.services.anomalies.records import members_of
from app.services.anomalies.records import summary as anomaly_summary
from app.services.audit_schedules import (
    materialize_due_scheduled_audits,
    send_audit_reminders,
)
from app.services.chat.store import remove_expired as remove_expired_chats
from app.services.comments.targets import target
from app.services.comments.threads import thread_label
from app.services.control_evidence_stats import refresh_framework_event_counts_cache
from app.services.effectiveness_metrics import materialize_missing_monthly_zero_metrics
from app.services.inbox import remove_old_items
from app.services.isms import documents, licenses
from app.services.isms.legal_register import send_assessment_reminders
from app.services.quizzes.rounds import (
    close_due_quiz_rounds,
    invite_waiting,
    materialize_due_quiz_rounds,
    send_quiz_invitations,
    send_quiz_reminders,
)
from app.services.rule_suggestions import refresh_suggestions
from app.worker.celery_app import QUEUED_AT, celery_app

log = logging.getLogger(__name__)

# PostgreSQL's deadlock_detected, and a lock not granted within its timeout.
_LOST_LOCK = frozenset({"40P01", LOCK_NOT_AVAILABLE})


def _collection_task(source: Source):
    """The scheduled task that collects every connection of one source type."""

    @celery_app.task(name=source.task_name, bind=True)
    def collect_all(self):
        if not start_run(source.name, self.request.get(QUEUED_AT)):
            return [
                {
                    "source": source.name,
                    "skipped": True,
                    "reason": "A run that started after this one was queued has "
                    "collected this source",
                }
            ]
        with SessionLocal() as db:
            return source.collect(db)

    return collect_all


# One task per polled source, named ingest_<source>_all_task as beat and the
# manual run route expect.
COLLECTION_TASKS = {source.name: _collection_task(source) for source in polled()}
# Each is also reachable by its name, as any other task of this module is.
globals().update(
    {f"ingest_{name}_all_task": task for name, task in COLLECTION_TASKS.items()}
)


# A provider read covers every configured scope; these bound a stuck vendor.
@celery_app.task(
    name="app.worker.tasks.cloud_posture_refresh_task",
    soft_time_limit=1500,
    time_limit=1800,
)
def cloud_posture_refresh_task(provider: str | None = None) -> list[dict]:
    from app.ingest.cloud import runner

    with SessionLocal() as db:
        if provider is None:
            return runner.refresh_all(db)
        return [runner.refresh(db, provider)]


@celery_app.task(
    name="app.worker.tasks.cloud_activity_task",
    soft_time_limit=1500,
    time_limit=1800,
)
def cloud_activity_task(provider: str | None = None) -> list[dict]:
    from app.ingest.cloud import runner

    with SessionLocal() as db:
        if provider is None:
            return runner.activity_all(db)
        return [runner.collect_activity(db, provider)]


@celery_app.task(name="app.worker.tasks.materialize_scheduled_audits_task")
def materialize_scheduled_audits_task() -> dict:
    db: Session = SessionLocal()
    try:
        return materialize_due_scheduled_audits(db)
    finally:
        db.close()


@celery_app.task(name="app.worker.tasks.quiz_rounds_task")
def quiz_rounds_task() -> dict:
    """Close rounds past their due date, open the rounds due today, then
    invite anyone an open round has not reached yet."""
    db: Session = SessionLocal()
    try:
        return {
            "closed": close_due_quiz_rounds(db),
            "opened": materialize_due_quiz_rounds(db),
            "invited": invite_waiting(db),
        }
    finally:
        db.close()


@celery_app.task(name="app.worker.tasks.send_quiz_invitations_task")
def send_quiz_invitations_task(round_ids: list[str]) -> dict:
    """Invite the people of rounds a quiz manager has just started or added to."""
    db: Session = SessionLocal()
    try:
        return send_quiz_invitations(db, [uuid.UUID(str(rid)) for rid in round_ids])
    finally:
        db.close()


@celery_app.task(name="app.worker.tasks.send_reminders_task")
def send_reminders_task() -> dict:
    """Remind audit attendees, quiz participants and legal register owners of
    what is coming up, tell asset owners of licences nearing their end, and
    tell document owners of reviews coming due."""
    db: Session = SessionLocal()
    try:
        return {
            "audits": send_audit_reminders(db),
            "quizzes": send_quiz_reminders(db),
            "legal_register": send_assessment_reminders(db),
            "licences": review_dates.tell_due(db, licenses.EXPIRY),
            "documents": review_dates.tell_due(db, documents.REVIEW),
        }
    finally:
        db.close()


@celery_app.task(name="app.worker.tasks.materialize_missing_monthly_zero_metrics_task")
def materialize_missing_monthly_zero_metrics_task() -> dict:
    db: Session = SessionLocal()
    try:
        return materialize_missing_monthly_zero_metrics(db)
    finally:
        db.close()


@celery_app.task(name="app.worker.tasks.agent_server_keys_task")
def agent_server_keys_task() -> dict:
    """Rotate the agent encryption key when due; erase expired private keys."""
    from app.agents.server_keys import scheduled_maintenance

    db: Session = SessionLocal()
    try:
        return scheduled_maintenance(db)
    finally:
        db.close()


@celery_app.task(name="app.worker.tasks.refresh_event_counter_cache_task")
def refresh_event_counter_cache_task() -> dict:
    db: Session = SessionLocal()
    try:
        return {"frameworks": refresh_framework_event_counts_cache(db)}
    finally:
        db.close()


def _event_details(db: Session, event_id: uuid.UUID) -> tuple[dict, list[dict]]:
    """An evidence event and the controls mapped to it, for a webhook payload."""
    ev = db.query(Event).filter(Event.id == event_id).first()
    event = {
        "id": str(event_id),
        "timestamp": iso_or_none(ev.timestamp) if ev else None,
        "source": ev.source if ev else None,
        "system": ev.system if ev else None,
        "actor": ev.actor if ev else None,
        "action": ev.action if ev else None,
        "outcome": ev.outcome if ev else None,
        "severity": ev.severity if ev else None,
        "summary": ev.summary if ev else None,
    }
    controls: list[dict] = []
    try:
        q = (
            db.query(ControlItem)
            .join(Mapping, Mapping.control_item_id == ControlItem.id)
            .filter(Mapping.event_id == event_id)
        )
        # The default framework's controls, else every framework's.
        rows = (
            q.filter(ControlItem.framework_slug == settings.default_framework_slug)
            .order_by(ControlItem.ref.asc())
            .all()
        ) or q.order_by(ControlItem.framework_slug.asc(), ControlItem.ref.asc()).all()
        # Keep payload bounded.
        controls = [
            {
                "framework_slug": c.framework_slug,
                "type": c.type,
                "ref": c.ref,
                "title": c.title,
                "in_scope": bool(c.in_scope),
            }
            for c in rows[:200]
        ]
    except Exception:
        controls = []
    return event, controls


def _comment_webhooks(thread_id: str, post_id: str, *, reply: bool) -> dict:
    """Send one comment post, a thread's first or a reply, to the outbound
    webhooks.

    Best-effort: a failed delivery is logged and reported, never raised.
    """
    cfg = OutboundWebhookConfig.from_settings(event="reply" if reply else "created")
    if not cfg.any_enabled():
        return {"enabled": False}

    try:
        tid = uuid.UUID(str(thread_id))
        pid = uuid.UUID(str(post_id))
    except Exception:
        return {"enabled": False, "error": "invalid ids"}

    db: Session = SessionLocal()
    try:
        thread = db.query(CommentThread).filter(CommentThread.id == tid).first()
        post = db.query(CommentPost).filter(CommentPost.id == pid).first()
        if not thread or not post:
            return {"enabled": False, "error": "thread/post not found"}
        kind = target(thread.target_type)
        features = feature_state(db)
        if (
            kind is None
            or not features.enabled("comments")
            or not features.enabled(kind.feature)
        ):
            return {"enabled": False}

        authors: dict[uuid.UUID | None, str] = {
            u.id: u.username
            for u in db.query(User).filter(
                User.id.in_(
                    [i for i in (thread.created_by_user_id, post.author_user_id) if i]
                )
            )
        }
        atts = [
            {
                "artifact_id": str(art.id),
                "filename": art.meta.get("filename")
                if isinstance(art.meta, dict)
                else None,
                "content_type": art.content_type,
                "size_bytes": art.size_bytes,
                "download_url": f"/api/v1/artifacts/{art.id}/download",
            }
            for _att, art in db.query(CommentPostAttachment, Artifact)
            .join(Artifact, Artifact.id == CommentPostAttachment.artifact_id)
            .filter(CommentPostAttachment.post_id == post.id)
            .order_by(CommentPostAttachment.created_at.asc())
            .all()
        ]
        record_path = kind.url(thread.target_id, thread.id)
        event, controls = (
            _event_details(db, thread.target_id)
            if kind.key == "event"
            else (None, None)
        )
        extra = None
        if reply:
            by_author = post.author_user_id == thread.created_by_user_id
            extra = {"reply": {"as": "author" if by_author else "responder"}}

        generic = build_generic_payload(
            record={
                "type": kind.key,
                "id": str(thread.target_id),
                "label": thread_label(thread),
                "ref": thread.target_ref,
                "title": thread.target_title,
            },
            thread={
                "id": str(thread.id),
                "created_by_user_id": str(thread.created_by_user_id)
                if thread.created_by_user_id
                else None,
                "created_by_username": authors.get(thread.created_by_user_id),
                "created_at": iso_or_none(thread.created_at),
                "updated_at": iso_or_none(thread.updated_at),
            },
            post={
                "id": str(post.id),
                "thread_id": str(post.thread_id),
                "author_user_id": str(post.author_user_id)
                if post.author_user_id
                else None,
                "author_username": authors.get(post.author_user_id),
                "body": post.body,
                "created_at": iso_or_none(post.created_at),
                "attachments": atts,
            },
            links=build_comment_links(record_path),
            event=event,
            controls=controls,
            event_type=REPLIED if reply else CREATED,
            extra=extra,
        )

        try:
            if reply:
                return send_comment_reply_webhooks(cfg, generic)
            return send_comment_created_webhooks(cfg, generic)
        except Exception:
            log.warning(
                "comment reply webhook fanout failed"
                if reply
                else "comment webhook fanout failed"
            )
            return {
                "enabled": True,
                "error": "Webhook delivery failed; check connectivity and configuration",
            }
    finally:
        db.close()


@celery_app.task(name="app.worker.tasks.send_comment_webhooks_task")
def send_comment_webhooks_task(thread_id: str, post_id: str) -> dict:
    """Fan a new comment thread out to external webhook destinations."""
    return _comment_webhooks(thread_id, post_id, reply=False)


@celery_app.task(name="app.worker.tasks.send_comment_reply_webhooks_task")
def send_comment_reply_webhooks_task(thread_id: str, post_id: str) -> dict:
    """Fan a reply out to the same destinations."""
    return _comment_webhooks(thread_id, post_id, reply=True)


@celery_app.task(
    name="app.worker.tasks.detect_anomalies_task", soft_time_limit=1500, time_limit=1800
)
def detect_anomalies_task() -> dict:
    """Judge every watched source for anomalies, and tell the outbound
    webhooks about each anomaly announced, as it opens, becomes correlated or
    ends, as soon as its announcement is committed."""

    def queue(opened: list[str], correlated: list[str], ended: list[str]) -> None:
        for event, ids in (
            ("opened", opened),
            ("correlated", correlated),
            ("ended", ended),
        ):
            for anomaly_id in ids:
                send_anomaly_webhooks_task.delay(anomaly_id, event)

    with SessionLocal() as db:
        if not feature_state(db).enabled("anomalies"):
            return {"skipped": True, "opened": [], "correlated": [], "ended": []}
        return detect_anomalies(db, announced=queue)


@celery_app.task(name="app.worker.tasks.send_anomaly_webhooks_task")
def send_anomaly_webhooks_task(anomaly_id: str, event: str) -> dict:
    """Send an anomaly to the outbound webhooks: its title, sources and
    counts, and a link to review it.

    Best-effort: a failed delivery is logged and reported, never raised.
    """
    cfg = OutboundWebhookConfig.from_settings(event="anomaly")
    if not cfg.any_enabled():
        return {"enabled": False}
    with SessionLocal() as db:
        if not feature_state(db).enabled("anomalies"):
            return {"enabled": False}
        row = db.get(Anomaly, uuid.UUID(str(anomaly_id)))
        if row is None:
            return {"enabled": False, "error": "anomaly not found"}
        # Settled since it was announced, or going again after an announced
        # end: the message would no longer be true, as when detection records
        # an announcement it tells nobody.
        if row.status != "open" or (event == "ended" and row.ended_at is None):
            return {"enabled": False, "error": "anomaly changed since announced"}
        payload = build_anomaly_payload(
            event_type=ANOMALY_EVENTS.get(event, ANOMALY_OPENED),
            anomaly=anomaly_summary(row, members_of(db, [row.id])[row.id]),
            link=record_types.link("anomaly", row.id),
        )
    try:
        return send_anomaly_webhooks(cfg, payload)
    except Exception:
        log.warning("anomaly webhook fanout failed")
        return {
            "enabled": True,
            "error": "Webhook delivery failed; check connectivity and configuration",
        }


@celery_app.task(name="app.worker.tasks.backfill_rule_task")
def backfill_rule_task(job_id: str) -> None:
    from app.db.models import RuleBackfillJob
    from app.worker.rule_backfill import process_batch

    try:
        for _ in range(20):
            if not process_batch(uuid.UUID(job_id)):
                return
        backfill_rule_task.delay(job_id)
    except TIME_LIMITS:
        # A batch commits whole or not at all, so the job is left running;
        # recovery continues it from its cursor.
        log.warning(
            "Rule backfill %s reached its time limit; it will be resumed", job_id
        )
        raise
    except Exception as exc:
        if (
            isinstance(exc, OperationalError)
            and getattr(exc.orig, "pgcode", None) in _LOST_LOCK
        ):
            # A batch commits whole or not at all, so one that lost a lock to
            # other evidence writers changed nothing; the recovery task
            # continues the job from its cursor.
            log.warning("Rule backfill %s lost a lock; it will be resumed", job_id)
            return
        log.error("Rule backfill %s failed (%s)", job_id, type(exc).__name__)
        with SessionLocal() as db:
            job = db.get(RuleBackfillJob, uuid.UUID(job_id))
            if job and job.status not in ("completed", "cancelled"):
                job.status = "failed"
                job.error = "Rule backfill failed; check the saved rule, database and worker configuration"
                db.commit()


@celery_app.task(name="app.worker.tasks.recover_rule_backfills_task")
def recover_rule_backfills_task() -> None:
    from app.worker.rule_backfill import recover_jobs

    for job_id in recover_jobs():
        backfill_rule_task.delay(str(job_id))


@celery_app.task(
    name="app.worker.tasks.rule_suggestions_task", soft_time_limit=600, time_limit=660
)
def rule_suggestions_task() -> dict:
    """Suggest mapping rules from a sample of the latest unmapped events."""
    with SessionLocal() as db:
        return refresh_suggestions(db)


@celery_app.task(name="app.worker.tasks.inbox_housekeeping_task")
def inbox_housekeeping_task() -> dict:
    """Remove inbox notifications read long ago, and very old unread ones."""
    with SessionLocal() as db:
        return {"removed": remove_old_items(db)}


@celery_app.task(
    name="app.worker.tasks.integration_run_task",
    soft_time_limit=140,
    time_limit=160,
    max_retries=0,
)
def integration_run_task(run_id):
    from app.integrations.runtime import run_job

    run_job(run_id)


@celery_app.task(name="app.worker.tasks.integration_tick_task")
def integration_tick_task():
    from app.integrations.runtime import tick

    tick()


@celery_app.task(name="app.worker.tasks.evidence_retention_task")
def evidence_retention_task(chain: str | None = None):
    from app.services.evidence_retention import end_chain, join_chain, run_retention

    # A scheduled run while a chain is live leaves the work to that chain, so
    # a long transaction meets one exclusive lease request per scheduled run.
    token = join_chain(chain)
    if token is None:
        return
    try:
        more = run_retention()
    except BaseException:
        end_chain(token)
        raise
    if more:
        evidence_retention_task.apply_async(kwargs={"chain": token}, countdown=1)
    else:
        end_chain(token)


@celery_app.task(name="app.worker.tasks.chat_retention_task")
def chat_retention_task() -> dict:
    """Delete expired Keen chat uploads, and conversations past retention."""
    with SessionLocal() as db:
        removed = remove_expired_chats(db)
    if removed["more"]:
        chat_retention_task.apply_async(countdown=1)
    return removed


@celery_app.task(name="app.worker.tasks.audit_log_retention_task")
def audit_log_retention_task() -> dict:
    """Delete audit-trail records older than the configured retention."""
    removed, more = remove_expired_audit_logs()
    if more:
        audit_log_retention_task.apply_async(countdown=1)
    return {"removed": removed, "more": more}


@celery_app.task
def security_notifications_task():
    from mosp.services.security_notifications import deliver_pending

    from app.db.models import SecurityNotification
    from app.services.inbox import tidy, withhold

    # As for notification mail, nothing is sent for an account deactivated or
    # deleted since its notice was queued.
    withhold(SecurityNotification)
    sent = deliver_pending()
    tidy(SecurityNotification)
    return sent


@celery_app.task
def notification_emails_task():
    """Send waiting notification emails, from their own outbox so that account
    security mail never waits behind them."""
    from app.services.inbox import deliver_pending

    return deliver_pending()


@celery_app.task(name="keen.ingest_source_connection")
def ingest_source_connection_task(source: str, connection_id: str):
    """Use the same entry point and global gates as scheduled polling."""
    if source == "imap":
        return {"task_id": ingest_imap_connection_task.delay(connection_id).id}
    declared = find_source(source)
    if declared is None or not declared.polled:
        raise ValueError("Unknown polling source")
    with SessionLocal() as db:
        return declared.collect(db, connection_id=connection_id)


@celery_app.task(name="keen.dispatch_imap")
def dispatch_imap_task():
    from app.ingest.connections import connections
    from app.services.ingestion_pause import is_paused

    if not settings.imap_enabled or settings.demo_mode:
        return {"queued": 0}
    with SessionLocal() as db:
        if is_paused(db, "imap"):
            return {"queued": 0, "paused": True}
        ids = sorted(
            c.id
            for c in connections(db, "imap")
            if c.enabled and c.managed_by != "environment"
        )
    if ids:
        # With a single worker and expiring jobs, a fixed ordering can starve
        # the same later mailboxes under sustained load. Rotate each beat period.
        offset = int(time.time() // 300) % len(ids)
        ids = ids[offset:] + ids[:offset]
    for key in ids:
        ingest_imap_connection_task.delay(key)
    return {"queued": len(ids)}


@celery_app.task(
    name="keen.ingest_imap_connection", soft_time_limit=65, time_limit=75, expires=240
)
def ingest_imap_connection_task(connection_id):
    from app.ingest.imap import ingest_imap_all

    with SessionLocal() as db:
        return ingest_imap_all(db, connection_id=connection_id)
