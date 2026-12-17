"""A rule's past and its reach into the past: its revisions and restoring
one, and backfills that apply rules to events already stored."""

from __future__ import annotations

import uuid
from copy import deepcopy

from mosp.services.errors import DomainError
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.models import ManagedConfigurationRevision, RuleBackfillJob
from app.services.managed_configurations.rules import (
    RuleInput,
    _queue_rule_backfill,
    _validate_rule,
    put_rule,
)
from app.services.managed_configurations.store import (
    _normalize_rule_document,
    _normalized_rules,
    _version,
)


class RestoreInput(BaseModel):
    version: int


def _rule_history(db: Session, rule_id: str) -> list[dict]:
    """Derive this rule's changes from retained whole-configuration snapshots.

    Unrelated edits and no-op saves do not create rule revisions. A deletion
    resets history so a newly created rule reusing an ID has its own lifetime.
    """
    history: list[dict] = []
    previous = None
    rows = (
        db.query(ManagedConfigurationRevision)
        .filter_by(name="rules")
        .order_by(
            ManagedConfigurationRevision.version,
            ManagedConfigurationRevision.updated_at,
            ManagedConfigurationRevision.id,
        )
        .yield_per(100)
    )
    for row in rows:
        matches = [
            r for r in _normalize_rule_document(row.document) if r["id"] == rule_id
        ]
        if len(matches) > 1:
            raise DomainError(
                409, "Duplicate rule IDs in recorded history; resolve before restoring"
            )
        rule = matches[0] if matches else None
        if rule is None:
            history = []
        elif rule != previous:
            history.append(
                {
                    "revision": len(history) + 1,
                    "version": row.version,
                    "at": row.updated_at.isoformat(),
                    "rule": rule,
                }
            )
        previous = rule
    return history


def _require_current_rule(db: Session, rule_id: str):
    matches = [r for r in _normalized_rules(db) if r["id"] == rule_id]
    if not matches:
        raise DomainError(404, "Rule not found")
    if len(matches) != 1:
        raise DomainError(409, "Duplicate rule IDs; resolve before editing")


def list_rule_revisions(*, rule_id: str, db: Session):
    _require_current_rule(db, rule_id)
    history = _rule_history(db, rule_id)
    return {
        "rule_id": rule_id,
        "total": len(history),
        "items": [
            {k: v for k, v in entry.items() if k != "rule"}
            for entry in reversed(history[-50:])
        ],
    }


def restore_rule_revision(
    *, rule_id: str, revision: int, payload: RestoreInput, user, db: Session
):
    _require_current_rule(db, rule_id)
    entry = next(
        (r for r in _rule_history(db, rule_id) if r["version"] == revision), None
    )
    if entry is None:
        raise DomainError(404, "Revision not found for this rule")
    # put_rule validates targets and uses the global version for conflict detection,
    # but replaces only the selected rule. Collection settings remain independent.
    return put_rule(
        rule_id=rule_id,
        payload=RuleInput(
            version=payload.version, rule=deepcopy(entry["rule"]), apply_existing=False
        ),
        user=user,
        db=db,
    )


def get_rule_backfill(*, job_id: str, db: Session):
    try:
        job = db.get(RuleBackfillJob, uuid.UUID(job_id))
    except ValueError:
        job = None
    if not job:
        raise DomainError(404, "Backfill not found")
    return {
        "id": str(job.id),
        "rule_id": job.rule_id,
        "source": job.source,
        "status": job.status,
        "total_estimate": job.total_estimate,
        "examined": job.examined,
        "matched": job.matched,
        "created_mappings": job.created_mappings,
        "error": job.error,
    }


def cancel_rule_backfill(*, job_id: str, db: Session):
    try:
        job_uuid = uuid.UUID(job_id)
    except ValueError as exc:
        raise DomainError(400, "Invalid job ID") from exc
    job = (
        db.query(RuleBackfillJob).filter_by(id=job_uuid).with_for_update().one_or_none()
    )
    if not job:
        raise DomainError(404, "Backfill not found")
    if job.status in ("queued", "running"):
        job.status = "cancelled"
        db.commit()
    return {"status": job.status}


def start_rule_backfill(*, rule_id: str, user, db: Session):
    rule = next((item for item in _normalized_rules(db) if item["id"] == rule_id), None)
    if not rule:
        raise DomainError(404, "Rule not found")
    _validate_rule(rule, db)
    if rule.get("enabled") is False:
        raise DomainError(400, "Enable this rule before applying it to older evidence")
    result = _queue_rule_backfill(db, rule, _version(db, "rules"))
    return {"backfill": result}


def list_rule_backfills(*, rule_id: str | None = None, db: Session):
    query = db.query(RuleBackfillJob)
    if rule_id:
        query = query.filter(RuleBackfillJob.rule_id == rule_id)
    jobs = query.order_by(RuleBackfillJob.created_at.desc()).limit(20).all()
    return {
        "items": [
            {
                "id": str(job.id),
                "rule_id": job.rule_id,
                "status": job.status,
                "total_estimate": job.total_estimate,
                "examined": job.examined,
                "matched": job.matched,
                "created_mappings": job.created_mappings,
                "error": job.error,
            }
            for job in jobs
        ]
    }
