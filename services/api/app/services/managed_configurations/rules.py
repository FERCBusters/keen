"""Mapping rules: checking a rule, reading, saving and deleting one,
previewing it against an event, sample events, exporting the rules, and
queueing the backfill a saved rule starts."""

from __future__ import annotations

import json
from copy import deepcopy
from typing import Any

import yaml
from mosp.core.datetime_utils import utc_now_naive
from mosp.security.regex import scan_pattern
from mosp.services.errors import DomainError
from pydantic import BaseModel
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.db.models import ControlItem, Event, RuleBackfillJob, User
from app.mapping.collector import collector_pointer_filter
from app.mapping.fields import observed_fields, validate_fields
from app.mapping.rules import (
    _KNOWN_WHEN_KEYS,
    CLAUSE,
    CONTROL,
    TARGET_KINDS,
    evaluate_by_framework,
    event_fields,
    parse_rules,
    rule_problem,
)
from app.security.diary_visibility import diary_filter_condition
from app.services.event_payloads import payloads, without_payloads
from app.services.managed_configurations.connectors import (
    _editable_collector,
    _validate_regex,
)
from app.services.managed_configurations.store import (
    _normalized_rules,
    _safe_document,
    _save,
    _version,
)
from app.services.mapping_provenance import rule_owned_event_ids
from app.services.rule_sources import distinct_sources, reads_source, rule_sources


class RuleInput(BaseModel):
    version: int
    rule: dict[str, Any]
    create_only: bool = False
    apply_existing: bool = True


def _target_kind(db: Session, framework: str, ref: str, kind: Any) -> str:
    """Return the kind a saved target records: the control or clause it names."""
    if kind is not None and kind not in TARGET_KINDS:
        raise DomainError(400, "A target's kind must be control or clause")
    kinds = [
        CLAUSE if item_type == CLAUSE else CONTROL
        for (item_type,) in db.query(ControlItem.type)
        .filter_by(framework_slug=framework, ref=ref)
        .all()
    ]
    if kind is None:
        if CONTROL in kinds and CLAUSE in kinds:
            raise DomainError(
                400,
                f"{framework} / {ref} is both a control and a clause; "
                "choose which one the rule targets",
            )
        if not kinds:
            raise DomainError(400, f"Unknown target: {framework} / {ref}")
        kind = kinds[0]
    if kind not in kinds:
        raise DomainError(400, f"Unknown {kind}: {framework} / {ref}")
    if kinds.count(kind) > 1:
        raise DomainError(
            400,
            f"More than one control in {framework} has the reference {ref}; "
            "rename one before mapping evidence to it",
        )
    return kind


def _validate_rule(rule: dict, db: Session):
    if not isinstance(rule.get("id"), str) or not scan_pattern(
        r"[a-zA-Z0-9_-]{1,96}"
    ).fullmatch(rule["id"]):
        raise DomainError(
            400, "Rule ID must be 1-96 letters, numbers, underscores or hyphens"
        )
    when = rule.get("when")
    if not isinstance(when, dict):
        raise DomainError(400, "Choose a source for every rule")
    # A rule reads one source, or several through a source pattern.
    named = isinstance(when.get("source"), str) and bool(when["source"].strip())
    pattern = isinstance(when.get("source_regex"), str) and bool(
        when["source_regex"].strip()
    )
    if not named and not pattern:
        raise DomainError(400, "Choose a source, or several sources, for every rule")
    if not named and (when.get("connection_id") or when.get("collector")):
        raise DomainError(
            400,
            "A rule for several sources cannot be limited to one connection or "
            "collection",
        )
    unknown = set(when) - _KNOWN_WHEN_KEYS
    if unknown:
        raise DomainError(
            400, f"Unsupported match fields: {', '.join(sorted(unknown))}"
        )
    if when.get("collector"):
        try:
            identity = json.loads(when["collector"])
            if (
                not isinstance(identity, list)
                or len(identity) != 3
                or any(
                    not isinstance(v, str) or not v or len(v) > 512 for v in identity
                )
                or not _editable_collector(identity[0], identity[1])
                or when["source"]
                != (
                    f"webhook:{identity[2]}"
                    if identity[0] == "webhooks"
                    else identity[0]
                )
            ):
                raise ValueError("Invalid collection identity")
            collector_pointer_filter(when["collector"])
        except (ValueError, TypeError, KeyError, IndexError) as exc:
            raise DomainError(400, "Invalid collection identity or source") from exc
    for key, value in when.items():
        if key == "fields":
            try:
                validate_fields(value)
            except ValueError as exc:
                raise DomainError(400, str(exc)) from exc
        elif key in ("severity", "bookstack_book_id", "bookstack_page_id"):
            upper = 1000 if key == "severity" else 2147483647
            if (
                isinstance(value, bool)
                or not isinstance(value, int)
                or not 0 <= value <= upper
            ):
                raise DomainError(400, f"{key} must be an integer from 0 to {upper}")
        elif not isinstance(value, str) or len(value) > 512:
            raise DomainError(400, f"{key} must be text under 512 characters")
        elif key.endswith("_regex"):
            _validate_regex(value, key)
    targets = rule.get("map_to")
    if not isinstance(targets, list) or not targets or len(targets) > 100:
        raise DomainError(400, "Select at least one framework control or clause")
    for target in targets:
        if (
            not isinstance(target, dict)
            or not isinstance(target.get("framework"), str)
            or not isinstance(target.get("ref"), str)
            or not target["framework"]
            or not target["ref"]
            or len(target["framework"]) > 64
            or len(target["ref"]) > 64
        ):
            raise DomainError(400, "Each target needs a framework and reference")
        # Saved targets record whether they name a control or a clause, so
        # evidence attaches only to the row the rule was mapped to.
        target["kind"] = _target_kind(
            db, target["framework"], target["ref"], target.get("kind")
        )
    unique = []
    for target in targets:
        if target not in unique:
            unique.append(target)
    rule["map_to"] = unique
    if "enabled" in rule and not isinstance(rule["enabled"], bool):
        raise DomainError(400, "Enabled must be true or false")
    # Collection reads saved rules with the same parser, so a rule it would
    # skip is refused here, paused or not.
    problem = rule_problem({**rule, "enabled": True})
    if problem:
        raise DomainError(400, problem[0].upper() + problem[1:])


def get_rules(*, db: Session):
    rules = _normalized_rules(db)
    return {"version": _version(db, "rules"), "items": rules}


def rule_descriptions(db: Session) -> dict[str, dict]:
    """How each rule is described to readers: its description and targets.

    Event readers see this beside rule names; the conditions stay with the
    administration area.
    """
    return {
        rule["id"]: {
            "description": rule["description"],
            "enabled": rule["enabled"],
            "targets": [f"{t['framework']}:{t['ref']}" for t in rule["map_to"]],
        }
        for rule in _normalized_rules(db)
    }


def _queue_rule_backfill(db: Session, rule: dict, version: int) -> dict | None:
    if rule.get("enabled") is False:
        return None
    from app.worker.tasks import backfill_rule_task

    when = rule["when"]
    source = str(when.get("source") or "").strip()
    current = (
        db.query(RuleBackfillJob)
        .filter_by(rule_id=rule["id"], rules_version=version)
        .filter(RuleBackfillJob.status.in_(["queued", "running"]))
        .order_by(RuleBackfillJob.created_at.desc())
        .first()
    )
    if current:
        return {
            "id": str(current.id),
            "status": current.status,
            "total_estimate": current.total_estimate,
        }
    cutoff = utc_now_naive()

    exists = (
        db.query(Event.id)
        .filter(
            or_(
                Event.source.in_(rule_sources(db, when)),
                Event.id.in_(rule_owned_event_ids(rule["id"])),
            ),
            Event.created_at <= cutoff,
        )
        .first()
    )
    if not exists:
        return {"status": "no_previous_evidence", "total_estimate": 0}
    job = RuleBackfillJob(
        rule_id=rule["id"],
        source=source,
        rule_document=deepcopy(rule),
        rules_version=version,
        total_estimate=0,
        cutoff=cutoff,
        status="queued",
    )
    db.add(job)
    db.commit()
    try:
        backfill_rule_task.delay(str(job.id))
    except Exception:
        # Beat retries queued jobs once the broker becomes available.
        pass
    return {"id": str(job.id), "status": "queued", "total_estimate": 0}


def put_rule(*, rule_id: str, payload: RuleInput, user, db: Session):
    if payload.rule.get("id") != rule_id:
        raise DomainError(400, "Rule ID does not match the URL")
    _validate_rule(payload.rule, db)
    rules = _normalized_rules(db)
    if len({r["id"] for r in rules}) != len(rules):
        raise DomainError(
            409, "Existing rules have duplicate IDs; resolve in YAML before editing"
        )
    found = next((i for i, item in enumerate(rules) if item["id"] == rule_id), None)
    if found is None:
        rules.append(payload.rule)
    elif payload.create_only:
        raise DomainError(
            409, "A rule with this ID already exists. Choose a different ID."
        )
    else:
        rules[found] = payload.rule
    _safe_document({"rules": rules})
    saved = _save(db, "rules", {"rules": rules}, payload.version, user)
    backfill = (
        _queue_rule_backfill(db, payload.rule, saved["version"])
        if payload.apply_existing
        else None
    )
    return {"version": saved["version"], "item": payload.rule, "backfill": backfill}


def delete_rule(*, rule_id: str, version: int, user, db: Session):
    rules = _normalized_rules(db)
    remaining = [rule for rule in rules if rule["id"] != rule_id]
    if len(remaining) == len(rules):
        raise DomainError(404, "Rule not found")
    saved = _save(db, "rules", {"rules": remaining}, version, user)
    return {"version": saved["version"]}


def _plain_mismatch_reasons(event, when):
    reasons = []
    for key, label in (
        ("system", "System"),
        ("actor", "Person/account"),
        ("action", "Activity"),
        ("outcome", "Result"),
        ("severity", "Severity"),
    ):
        expected = when.get(key)
        if expected is not None and expected != "":
            actual = getattr(event, key, None)
            if str(expected) != str(actual if actual is not None else ""):
                reasons.append(
                    f"{label}: the rule asks for '{expected}'; this event has '{actual if actual is not None else 'not supplied'}'."
                )
    return reasons or [
        "A structured field, collection, label, pattern or BookStack selector condition did not match."
    ]


def preview_rule(*, payload: RuleInput, user: User, db: Session):
    _validate_rule(payload.rule, db)
    if payload.rule.get("enabled") is False:
        return {
            "examined": 0,
            "matched": 0,
            "examples": [],
            "nonmatches": [],
            "note": "Rule is paused; enable it to preview matches.",
        }
    rule = parse_rules({"rules": [payload.rule]})[0]
    query = db.query(Event).filter(
        Event.source.in_(rule_sources(db, payload.rule["when"]))
    )
    if payload.rule["when"].get("connection_id"):
        query = query.filter(
            Event.connection_id == payload.rule["when"]["connection_id"]
        )
    if payload.rule["when"].get("collector"):
        query = query.filter(
            Event.raw_pointer.contains(
                collector_pointer_filter(payload.rule["when"]["collector"])
            )
        )
    # A diary link entry is read by whoever may open it. In Keen only an
    # administrator reaches this route and opens them all; an MCP connection
    # that was lent the role here opens the ones its own scopes name.
    query = query.filter(diary_filter_condition(db, user))
    events = (
        query.options(*without_payloads())
        .order_by(Event.timestamp.desc())
        .limit(200)
        .all()
    )
    examples: list[dict[str, Any]] = []
    nonmatches: list[dict[str, Any]] = []
    count = 0
    by_id = {event.id: event for event in events}
    for event_id, raw_pointer, stored in payloads(db, by_id):
        event = by_id[event_id]
        hits = evaluate_by_framework(event_fields(event, (raw_pointer, stored)), [rule])
        if hits:
            count += 1
            if len(examples) < 10:
                examples.append(
                    {
                        "event_id": str(event.id),
                        "summary": event.summary[:180],
                        "targets": hits,
                    }
                )
        elif len(nonmatches) < 10:
            nonmatches.append(
                {
                    "event_id": str(event.id),
                    "summary": event.summary[:180],
                    "system": event.system,
                    "action": event.action,
                    "outcome": event.outcome,
                    "reasons": _plain_mismatch_reasons(event, payload.rule["when"]),
                }
            )
    return {
        "examined": len(events),
        "matched": count,
        "examples": examples,
        "nonmatches": nonmatches,
        "note": "Recent sample only. Saving affects new evidence; remap existing evidence separately.",
    }


def evidence_event_samples(
    *,
    source: str | None = None,
    collector: str | None = None,
    connection_id: str | None = None,
    source_regex: str | None = None,
    user: User,
    db: Session,
):
    """Expose the event fields used by exact-match rule conditions.

    A source pattern samples the recent events of every source it matches, as
    a rule for several sources reads them.
    """
    if source_regex:
        if source or collector or connection_id:
            raise DomainError(
                400, "Sample one source, or several sources through a pattern"
            )
        _validate_regex(source_regex, "source_regex")
        sources = rule_sources(db, {"source_regex": source_regex})
        query = db.query(Event).filter(Event.source.in_(sources))
    elif not source:
        return {"sources": distinct_sources(db, limit=100), "items": []}
    else:
        source = source.strip()[:128]
        query = db.query(Event).filter(Event.source == source)
        if connection_id:
            query = query.filter(Event.connection_id == connection_id)
        if collector:
            try:
                adapter, _, _ = json.loads(collector)
                if adapter != source and not (
                    adapter == "webhooks" and source.startswith("webhook:")
                ):
                    raise ValueError("Source and collection item differ")
                query = query.filter(
                    Event.raw_pointer.contains(collector_pointer_filter(collector))
                )
            except (ValueError, TypeError, KeyError, IndexError) as exc:
                raise DomainError(400, "Invalid collection item") from exc
    # As in preview_rule: link entries follow the caller's own authority.
    query = query.filter(diary_filter_condition(db, user))
    rows = (
        query.options(*without_payloads())
        .order_by(Event.timestamp.desc())
        .limit(20)
        .all()
    )
    fields = {
        event_id: observed_fields(payload or {})
        for event_id, _, payload in payloads(db, [row.id for row in rows])
    }
    return {
        "items": [
            {
                "id": str(row.id),
                "source": row.source,
                "connection_id": row.connection_id,
                "connection_name": row.connection_name,
                "system": row.system,
                "actor": row.actor,
                "action": row.action,
                "outcome": row.outcome,
                "severity": row.severity,
                "summary": row.summary[:180],
                "fields": fields.get(row.id, []),
            }
            for row in rows
            if row.id in fields
        ]
    }


def export_rules(*, source: str, db: Session):
    if len(source) > 256:
        raise DomainError(400, "Source is too long")
    rules = _normalized_rules(db)
    if source:
        # A source's export holds its own rules and the rules for several
        # sources that read it.
        rules = [
            r
            for r in rules
            if r.get("when", {}).get("source") == source
            or (
                not r.get("when", {}).get("source")
                and r.get("when", {}).get("source_regex")
                and reads_source(r["when"], source)
            )
        ]
    document = {"rules": sorted(rules, key=lambda r: r.get("id", ""))}
    filename = scan_pattern(r"[^a-zA-Z0-9_-]").sub("_", source)[:80] or "all"
    return yaml.safe_dump(document, sort_keys=False, allow_unicode=True), filename
