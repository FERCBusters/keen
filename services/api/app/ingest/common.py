from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterable, Iterator
from datetime import datetime
from typing import Any, NamedTuple, Optional, TypeVar, cast
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from mosp.core import task_deadline
from mosp.security.json_shape import MAX_DECODED_VALUES, json_depth
from mosp.security.redaction import (
    combine_redaction_status,
    mask_event_data_bytes,
    mask_event_data_obj,
    mask_event_data_str,
    redact_bytes,
    redact_obj,
    redact_str,
    redact_url,
    storable,
)
from sqlalchemy import String, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.models import Artifact, ControlItem, Event, Framework, Mapping
from app.db.session import track_unpublished_object
from app.ingest import connections as ingest_connections
from app.ingest import http as ingest_http
from app.ingest.connections import artifact_key as scoped_artifact_key
from app.ingest.connections import identity
from app.mapping.rules import (
    CLAUSE,
    evaluate_by_framework,
    event_fields,
    load_rules,
)
from app.mapping.targets import Target, resolve_targets
from app.services import ingestion_pause
from app.storage.s3 import attempt_key, put_bytes


def masked_link(url: str) -> str:
    """``url`` with secrets removed and email and IP addresses masked in its
    host, its path, and its query and fragment values read decoded, where a
    percent-encoded address would not read as one."""
    # A link redaction cannot read comes back as REDACTED, which splits.
    parts = urlsplit(redact_url(url))

    def mask(text: str) -> str:
        return mask_event_data_str(text) or ""

    def values(text: str) -> str:
        if "=" not in text:
            return mask(text)
        pairs = parse_qsl(text, keep_blank_values=True)
        return urlencode([(mask(k), mask(v)) for k, v in pairs])

    return urlunsplit(
        (
            parts.scheme,
            mask(parts.netloc),
            mask(parts.path),
            values(parts.query),
            values(parts.fragment),
        )
    )


def is_safe_url(url: str) -> bool:
    try:
        ingest_http.destination(url)
        return True
    except (ValueError, OSError):
        return False


class UnusableRecord(ValueError):
    """One collected record cannot be read; the records around it still are."""


# What reading a record raises when the upstream chose a shape or value the
# collector cannot use: a member of another type, a missing member, a number
# out of range, or nesting deeper than the interpreter recurses.
_UNREADABLE = (
    AttributeError,
    IndexError,
    KeyError,
    OverflowError,
    RecursionError,
    TypeError,
    ValueError,
)

T = TypeVar("T")
R = TypeVar("R")


class RecordReader:
    """Reads a collection's records one at a time, so that one record cannot
    stop the run.

    Every loop that stores collected records iterates ``each``, and
    ``tests/test_record_containment.py`` refuses one that does not. ``read``
    turns one upstream record into what is stored for it, or None for a
    record that is passed over, such as one at or before the cursor. It works
    on data already fetched and does no network or database work, so nothing
    needs undoing when it fails. A record it cannot read is counted in
    ``invalid`` and the next is read; the collector reports the count as its
    result's ``invalid_records``. Storing a record, and every upstream or
    storage failure, stays in the loop body, where it fails the input with
    its cursor retained, as before. So does a time limit, which ends the run.
    """

    def __init__(self) -> None:
        self.invalid = 0

    def read(self, read_one: Callable[[T], R | None], record: T) -> R | None:
        """``read_one(record)``, or None counted as invalid when it cannot be read."""
        try:
            return read_one(record)
        except _UNREADABLE:
            self.invalid += 1
            return None

    def each(
        self, records: Iterable[T], read_one: Callable[[T], R | None]
    ) -> Iterator[R]:
        """What ``read_one`` makes of each record it can read, in order.

        A run past its task's deadline reads no further record.
        """
        for record in records:
            task_deadline.check()
            value = self.read(read_one, record)
            if value is not None:
                yield value


def fingerprint(parts: list[str], payload: bytes) -> str:
    h = hashlib.sha256()
    for p in parts:
        h.update(p.encode("utf-8", "surrogatepass"))
        h.update(b"|")
    h.update(payload)
    return h.hexdigest()[:32]


def ensure_controls(
    db: Session, framework_slug: str, targets: list[Target]
) -> dict[Target, ControlItem]:
    """Return the catalogue row each (reference, kind) rule target names.

    A control reference the catalogue lacks gets a placeholder control, whose
    title and details come later from a catalogue or SoA import. Clause targets
    name existing catalogue clauses only, so a missing clause attaches nothing.
    """
    if not db.query(Framework.id).filter_by(slug=framework_slug).first():
        return {}  # A stale rule must not resurrect a removed catalogue.
    found, absent = resolve_targets(db, framework_slug, targets)
    placeholders: dict[str, ControlItem] = {}
    for ref, kind in absent:
        if kind == CLAUSE:
            continue
        if ref not in placeholders:
            item = ControlItem(
                framework_slug=framework_slug, type="annex_control", ref=ref, title=None
            )
            db.add(item)
            db.flush()
            placeholders[ref] = item
        found[(ref, kind)] = placeholders[ref]
    return found


def apply_rules(db: Session, ev: Event) -> int:
    # Coordinate rule evaluation with connection removal, until this transaction commits.
    db.execute(text("SELECT pg_advisory_xact_lock_shared(1262830926)"))
    rules = load_rules(settings.rules_path, db=db)
    matched = evaluate_by_framework(event_fields(ev), rules, details=True)
    if not matched:
        return 0

    # If rules are re-applied to an event that already has mappings, skip any
    # mapping pairs that already exist. This makes remapping idempotent and
    # prevents unique-constraint errors on (event_id, control_item_id).
    existing_control_ids = {
        cid
        for (cid,) in (
            db.query(Mapping.control_item_id).filter(Mapping.event_id == ev.id).all()
        )
    }

    new: list[Mapping] = []
    for framework_slug, entries in matched.items():
        rows = ensure_controls(
            db,
            framework_slug,
            [(item["ref"], item["kind"]) for item in entries],
        )

        for item in entries:
            ci = rows.get((item["ref"], item["kind"]))
            if not ci:
                continue
            if ci.id in existing_control_ids:
                continue
            # Two targets, such as a control target and a target without a
            # kind, can name the same row; it is mapped once.
            existing_control_ids.add(ci.id)
            mp = Mapping(
                event_id=ev.id,
                control_item_id=ci.id,
                confidence=item["confidence"],
                method="rule",
                rationale=item["rationale"],
                mapped_by="system",
            )
            new.append(mp)

    # Each mapping locks its control's evidence-count row until the transaction
    # ends. Every event's mappings are inserted in control order, so two events
    # stored at once for the same controls cannot each wait for the other.
    new.sort(key=lambda mapping: mapping.control_item_id)
    db.add_all(new)
    # Flush once (faster, and any unexpected constraint errors will surface here).
    if new:
        db.flush()
    return len(new)


class NormalisedFields(NamedTuple):
    """Event fields after redaction, optional masking and storage bounds."""

    system: Optional[str]
    actor: Optional[str]
    action: Optional[str]
    outcome: Optional[str]
    summary: str
    external_id: Optional[str]
    raw_pointer: dict[str, Any]
    normalized_payload: dict[str, Any]
    artifact_bytes: bytes
    redaction_status: str


# The longest summary an event row keeps. Collectors build summaries from
# upstream text of any length; see normalise_ingested_fields.
MAX_SUMMARY_CHARS = 32_768


def kept_payload(payload: Any, limit: int = MAX_DECODED_VALUES) -> Any:
    """A collected record's payload as Keen keeps it as data.

    Every view of a record encodes it value by value on the API's event loop,
    so one of more values than Keen decodes outside JSON to is left to the
    record's artifact, as a webhook body of that many values is kept as text.
    """
    if json_depth(payload, limit, max_values=limit) is None:
        return {
            "payload_omitted": f"The record holds more than {limit} values; "
            "its artifact keeps it whole."
        }
    return payload


# A pointer locates a record: the collector's own keys hold single values,
# and no upstream value it copies needs more than this many.
POINTER_VALUES = 1_000
POINTER_OMITTED = "[too many values; the artifact keeps the record]"


def kept_pointer(
    pointer: dict[str, Any], limit: int = POINTER_VALUES
) -> dict[str, Any]:
    """A record's pointer as Keen keeps it, every view encoding it value by
    value on the API's event loop: a member copied from upstream that holds
    more than ``limit`` values is replaced, and the collector's own keys,
    which locate the record and select a source's events, are kept."""

    def kept(value: Any) -> Any:
        if json_depth(value, limit, max_values=limit) is None:
            return POINTER_OMITTED
        return value

    return {
        source: (
            {key: kept(value) for key, value in members.items()}
            if isinstance(members, dict)
            else kept(members)
        )
        for source, members in pointer.items()
    }


def normalise_ingested_fields(
    *,
    system: Optional[str],
    actor: Optional[str],
    action: Optional[str],
    outcome: Optional[str],
    summary: str | None,
    external_id: Optional[str] = None,
    raw_pointer: dict[str, Any],
    normalized_payload: dict[str, Any],
    artifact_bytes: bytes,
    artifact_content_type: str,
    payload_redaction: str | None = None,
) -> NormalisedFields:
    """Redact, optionally mask and make storable every persisted event field.

    Shared by event ingestion and in-place updates of automatic diary entries,
    so both apply the same secret redaction and event-data masking.
    """

    masking = (settings.event_data_masking or "false") == "true"
    if masking:
        # Masked before redaction too: redaction re-encodes a link's query
        # string, where an address percent-encoded no longer reads as one.
        system, actor, action, outcome, summary = (
            mask_event_data_str(value)
            for value in (system, actor, action, outcome, summary)
        )
        raw_pointer = mask_event_data_obj(raw_pointer) or {}
        normalized_payload = mask_event_data_obj(normalized_payload) or {}

    # --- hardening: redact secrets BEFORE persisting anything ---
    system, actor, action, outcome, summary = (
        redact_str(value) for value in (system, actor, action, outcome, summary)
    )
    summary = summary or ""
    raw_pointer = redact_obj(raw_pointer) or {}
    if payload_redaction is None:
        normalized_payload = redact_obj(normalized_payload) or {}
        artifact_bytes, redaction_status = redact_bytes(
            artifact_bytes, artifact_content_type
        )
    else:
        # The caller redacted the payload and artifact against a declared
        # schema (UEU envelopes and their catalogue), so typed measurements
        # whose names resemble secrets are kept and the result is recorded in
        # the evidence's custody record.
        redaction_status = payload_redaction

    # Optional privacy masking at ingestion time.  The "samples" mode is
    # intentionally not applied here; it is applied dynamically during evidence
    # PDF/ZIP export so the main Keen UI retains the original event data.
    if masking:
        system = mask_event_data_str(system)
        actor = mask_event_data_str(actor)
        action = mask_event_data_str(action)
        outcome = mask_event_data_str(outcome)
        summary = mask_event_data_str(summary) or ""
        raw_pointer = mask_event_data_obj(raw_pointer) or {}
        normalized_payload = mask_event_data_obj(normalized_payload) or {}
        artifact_bytes, masking_status = mask_event_data_bytes(
            artifact_bytes, artifact_content_type
        )
        redaction_status = combine_redaction_status(redaction_status, masking_status)

    system, actor, action, outcome, summary, external_id = (
        storable(value)
        for value in (system, actor, action, outcome, summary, external_id)
    )
    raw_pointer = kept_pointer(storable(raw_pointer))
    normalized_payload = kept_payload(storable(normalized_payload))

    # Upstream labels can exceed PostgreSQL's indexed column widths, and a value
    # the column refuses would fail its whole collection run. Apply bounds after
    # redaction/masking, which can expand the text. Keep full evidence in the
    # normalised payload/artifact and never truncate dedupe IDs.
    # SQLAlchemy types each column's type as TypeEngine; these columns are String(n).
    columns = Event.__table__.c
    system, actor, action, outcome = (
        None if value is None else value[: cast(String, column.type).length]
        for value, column in (
            (system, columns.system),
            (actor, columns.actor),
            (action, columns.action),
            (outcome, columns.outcome),
        )
    )
    # The summary is in the events table's full-text index, and PostgreSQL
    # refuses a row whose text vector passes about a megabyte, which a summary
    # of many distinct words reaches at a few hundred kilobytes. The whole
    # text stays in the payload and artifact.
    summary = summary[:MAX_SUMMARY_CHARS]
    return NormalisedFields(
        system,
        actor,
        action,
        outcome,
        summary,
        external_id,
        raw_pointer,
        normalized_payload,
        artifact_bytes,
        redaction_status,
    )


def store_event_with_artifact(
    db: Session,
    *,
    timestamp: datetime,
    source: str,
    system: Optional[str],
    actor: Optional[str],
    action: Optional[str],
    outcome: Optional[str],
    severity: Optional[int],
    summary: str,
    raw_pointer: dict[str, Any],
    normalized_payload: dict[str, Any],
    external_id: str,
    artifact_kind: str,
    artifact_bytes: bytes,
    artifact_content_type: str,
    artifact_key: str,
    captured_by: str,
    commit: bool = True,
    payload_redaction: str | None = None,
) -> dict[str, Any]:

    # A run past its task's deadline stores no further record.
    task_deadline.check()
    ingestion_pause.require_purge_receiving(db)

    external_id = ingest_connections.namespace(external_id)
    artifact_key = scoped_artifact_key(attempt_key(artifact_key))
    # Editors refuse a name that would make a longer source; this keeps a
    # name saved before they did from failing every event it names.
    source = source[: cast(String, Event.__table__.c.source.type).length]

    (
        system,
        actor,
        action,
        outcome,
        summary,
        stored_external_id,
        raw_pointer,
        normalized_payload,
        artifact_bytes,
        redaction_status,
    ) = normalise_ingested_fields(
        system=system,
        actor=actor,
        action=action,
        outcome=outcome,
        summary=summary,
        external_id=external_id,
        raw_pointer=raw_pointer,
        normalized_payload=normalized_payload,
        artifact_bytes=artifact_bytes,
        artifact_content_type=artifact_content_type,
        payload_redaction=payload_redaction,
    )
    # The external ID passed in is a str, so a str comes back.
    assert stored_external_id is not None
    external_id = stored_external_id

    # Fast de-dupe check (avoids triggering a rollback that would also undo
    # ingestion cursor updates that may be pending in the same session).
    existing = (
        db.query(Event.id)
        .filter(Event.source == source, Event.external_id == external_id)
        .one_or_none()
    )
    if existing:
        # A stored record ends its transaction as a new one does, so nothing
        # is left open while the collector's next request waits.
        if commit:
            db.commit()
        return {"ok": True, "deduped": True, "event_id": str(existing[0])}

    ev = Event(
        timestamp=timestamp,
        source=source,
        system=system,
        actor=actor,
        action=action,
        outcome=outcome,
        severity=severity,
        summary=summary,
        raw_pointer=raw_pointer,
        normalized_payload=normalized_payload,
        external_id=external_id,
        **identity(),
    )
    try:
        # Use a SAVEPOINT so an integrity error here doesn't force a full
        # transaction rollback (which would also undo cursor changes).
        with db.begin_nested():
            db.add(ev)
            db.flush()
    except IntegrityError:
        # Race: another worker inserted the same event.
        existing_id = (
            db.query(Event.id)
            .filter(Event.source == source, Event.external_id == external_id)
            .scalar()
        )
        if existing_id is None:
            raise
        if commit:
            db.commit()
        return {
            "ok": True,
            "deduped": True,
            "event_id": str(existing_id),
        }

    stored = put_bytes(
        key=artifact_key, data=artifact_bytes, content_type=artifact_content_type
    )
    track_unpublished_object(db, stored.uri)
    art = Artifact(
        event_id=ev.id,
        kind=artifact_kind,
        storage_uri=stored.uri,
        sha256=stored.sha256,
        content_type=artifact_content_type,
        size_bytes=stored.size_bytes,
        captured_by=captured_by,
        redaction_status=redaction_status,
    )
    db.add(art)
    db.flush()

    created_mappings = apply_rules(db, ev)
    if commit:
        db.commit()
    return {
        "ok": True,
        "event_id": str(ev.id),
        "artifact_uri": stored.uri,
        "sha256": stored.sha256,
        "mappings": created_mappings,
    }
