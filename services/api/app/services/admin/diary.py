"""Diary entries: listing them and changing one, its controls and its files."""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from datetime import datetime, timezone

from mosp.core.identifiers import try_uuid as _try_uuid
from mosp.services.context import ChangeContext
from mosp.services.errors import DomainError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.models import Artifact, ControlItem, Event, Mapping
from app.db.session import track_unpublished_object
from app.ingest.common import normalise_ingested_fields
from app.ingest.diary import add_diary_entry
from app.mapping.targets import resolve_targets
from app.services.presentation import (
    normalize_diary_details as _normalize_diary_details,
)
from app.services.presentation import normalize_diary_links as _normalize_diary_links
from app.services.presentation import parse_iso_dt as _parse_iso_dt
from app.storage.s3 import attempt_key, put_bytes


def _diary_controls(
    db: Session, framework: str, values: list[str]
) -> tuple[list[ControlItem], list[str]]:
    """Resolve diary control choices before anything is written.

    An id names the exact control or clause the user picked. A reference names
    the control with that reference, or the clause when no control has it; the
    references the catalogue lacks are returned so placeholders can be added.
    """
    ids = [uid for uid in map(_try_uuid, values) if uid]
    refs = sorted({v for v in values if not _try_uuid(v)})
    rows: list[ControlItem] = []
    if ids:
        by_id = {
            row.id: row
            for row in db.query(ControlItem)
            .filter(ControlItem.framework_slug == framework, ControlItem.id.in_(ids))
            .all()
        }
        if set(ids) - set(by_id):
            raise DomainError(
                status_code=400, detail=f"Unknown control or clause for {framework}"
            )
        rows.extend(by_id[uid] for uid in dict.fromkeys(ids))
    found, absent = resolve_targets(db, framework, [(ref, None) for ref in refs])
    for ref in refs:
        if (ref, None) in found:
            rows.append(found[(ref, None)])
        elif (ref, None) not in absent:
            raise DomainError(
                status_code=400,
                detail=(
                    f"More than one control in {framework} has the reference {ref}; "
                    "use the control id"
                ),
            )
    unique = list({row.id: row for row in rows}.values())
    return unique, [ref for ref, _ in absent]


def _diary_placeholder(db: Session, framework: str, ref: str) -> ControlItem:
    # A reference the catalogue lacks gets a stub so the entry can map to it.
    item_type = "annex_control" if ref.upper().startswith("A.") else "clause"
    item = ControlItem(framework_slug=framework, type=item_type, ref=ref, title=None)
    db.add(item)
    db.flush()
    return item


def admin_diary(
    *, db, author, summary, details_obj, links, controls, framework, ts, uploads
):
    if not summary:
        raise DomainError(status_code=400, detail="Missing summary")
    chosen, missing = _diary_controls(
        db, framework, sorted({c for c in controls or [] if c and len(c) < 128})
    )

    # Insert the diary entry event (also stores the JSON artifact)
    res = add_diary_entry(
        db,
        author=author,
        summary=summary,
        details=details_obj,
        links=links,
        timestamp=ts,
    )
    # The store returns the event, new or already recorded, in every case.
    eid = uuid.UUID(res["event_id"])

    # Manual control mappings (chosen explicitly in the UI)
    created_mappings = 0
    if chosen or missing:
        for ci in chosen + [_diary_placeholder(db, framework, r) for r in missing]:
            # Avoid duplicates (unique constraint on event_id + control_item_id)
            exists = (
                db.query(Mapping.id)
                .filter(Mapping.event_id == eid, Mapping.control_item_id == ci.id)
                .scalar()
            )
            if exists:
                continue

            mp = Mapping(
                event_id=eid,
                control_item_id=ci.id,
                confidence=1.0,
                method="manual",
                rationale="manual diary selection",
                mapped_by=author or "user",
            )
            db.add(mp)
            created_mappings += 1

    # Attach uploaded images as additional artifacts
    created_artifacts = 0
    if uploads:
        base_dt = ts or datetime.now(timezone.utc)
        date_part = base_dt.date().isoformat()
        # A repeated entry is the same event: a file it already holds is kept
        # once, and new files are numbered after the existing ones.
        held = {
            digest
            for (digest,) in db.query(Artifact.sha256).filter(
                Artifact.event_id == eid,
                Artifact.kind.in_(("diary_image", "diary_attachment")),
            )
        }
        number = len(held)
        for up in uploads[:10]:
            try:
                data = up.read()
            except Exception:
                continue
            if not data:
                continue
            digest = hashlib.sha256(data).hexdigest()
            if digest in held:
                continue
            held.add(digest)
            number += 1
            ctype_up = getattr(up, "content_type", None) or "application/octet-stream"
            kind = (
                "diary_image" if ctype_up.startswith("image/") else "diary_attachment"
            )
            filename = getattr(up, "filename", None) or "upload"
            ext = os.path.splitext(filename)[1]
            if ext and len(ext) > 12:
                ext = ext[:12]
            if not ext:
                ext = ".bin"
            key = attempt_key(f"diary/{date_part}/{eid}/attachment-{number}{ext}")
            stored = put_bytes(key=key, data=data, content_type=ctype_up)
            track_unpublished_object(db, stored.uri)
            art = Artifact(
                event_id=eid,
                kind=kind,
                storage_uri=stored.uri,
                sha256=stored.sha256,
                content_type=ctype_up,
                size_bytes=stored.size_bytes,
                captured_by="keen:diary",
            )
            db.add(art)
            created_artifacts += 1

    db.commit()
    res["manual_mappings_created"] = created_mappings
    res["attachments_created"] = created_artifacts
    return res


def admin_update_diary(
    *, event_id: str, context: ChangeContext, user, db: Session, body
):
    """Edit an existing diary entry (admin-only).

    Supports JSON PATCH-like semantics (only fields present are updated).

    Payload supports:
      - summary: str
      - details: str | dict
      - links: list[{url,text}] | JSON string
      - timestamp: ISO8601 string
      - controls: list[str] | comma-separated string

    Note: This endpoint is intentionally restricted to events where source=="diary".
    """

    eid = _try_uuid(event_id)
    if not eid:
        raise DomainError(status_code=400, detail="event_id must be a UUID")

    e = db.query(Event).filter(Event.id == eid).one_or_none()
    if not e:
        raise DomainError(status_code=404, detail="Event not found")
    if (e.source or "") != "diary":
        raise DomainError(status_code=400, detail="Only diary events can be edited")

    editor = getattr(context.actor, "username", None)

    # Resolve control choices first, so a refused choice changes nothing.
    chosen: list[ControlItem] | None = None
    missing: list[str] = []
    if "controls" in body or "control_refs" in body:
        framework = (
            str(body.get("framework") or "").strip() or settings.default_framework_slug
        )
        raw_controls = body.get("controls") or body.get("control_refs") or []
        controls: list[str] = []
        if isinstance(raw_controls, str):
            controls = [c.strip() for c in raw_controls.split(",") if c.strip()]
        elif isinstance(raw_controls, list):
            controls = [str(c).strip() for c in raw_controls if str(c).strip()]
        chosen, missing = _diary_controls(
            db, framework, sorted({c for c in controls if c and len(c) < 128})
        )

    # Start from current normalized payload
    np = dict(e.normalized_payload or {})

    # Summary
    summary_text = e.summary
    if "summary" in body:
        summary = str(body.get("summary") or "").strip()
        if not summary:
            raise DomainError(status_code=400, detail="Missing summary")
        np["summary"] = summary
        summary_text = f"diary: {summary}"

    # Details
    if "details" in body:
        details_obj = _normalize_diary_details(body.get("details"))
        np["details"] = details_obj or {}

    # Links
    if "links" in body or "link" in body:
        raw_links = body.get("links") if "links" in body else body.get("link")
        links = _normalize_diary_links(raw_links)
        if links:
            np["links"] = links
        else:
            np.pop("links", None)

    # Timestamp
    if "timestamp" in body:
        ts = _parse_iso_dt(body.get("timestamp"))
        if not ts:
            raise DomainError(status_code=400, detail="Invalid timestamp")
        e.timestamp = ts

    # The edited text passes through the same redaction and masking as a new
    # entry's, in its summary, payload and history artifact alike.
    payload = {
        "summary": np.get("summary"),
        "details": np.get("details") or {},
        "author": np.get("author") or e.actor,
    }
    if np.get("links"):
        payload["links"] = np.get("links")
    fields = normalise_ingested_fields(
        system=e.system,
        actor=e.actor,
        action=e.action,
        outcome=e.outcome,
        summary=summary_text,
        raw_pointer={},
        normalized_payload=np,
        artifact_bytes=json.dumps(
            payload, sort_keys=True, separators=(",", ":")
        ).encode("utf-8"),
        artifact_content_type="application/json",
    )
    e.summary = fields.summary
    e.normalized_payload = fields.normalized_payload

    # Record an updated diary payload as an additional artifact (keeps history)
    try:
        payload_bytes = fields.artifact_bytes

        base_dt = e.timestamp
        if base_dt.tzinfo is None:
            base_dt = base_dt.replace(tzinfo=timezone.utc)
        date_part = base_dt.date().isoformat()
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        key = attempt_key(f"diary/{date_part}/{e.id}/edit-{stamp}.json")
        stored = put_bytes(key=key, data=payload_bytes, content_type="application/json")
        track_unpublished_object(db, stored.uri)
        art = Artifact(
            event_id=eid,
            kind="diary_entry_edit",
            storage_uri=stored.uri,
            sha256=stored.sha256,
            content_type="application/json",
            size_bytes=stored.size_bytes,
            captured_by="keen:diary",
            redaction_status=fields.redaction_status,
            meta={"edited_by": editor or "user"},
        )
        db.add(art)
        artifact_created = True
    except Exception:
        artifact_created = False

    # Control mappings (replace semantics when provided)
    mappings_set = None
    if chosen is not None:
        # For diary entries we treat mappings as fully user-managed.
        db.query(Mapping).filter(Mapping.event_id == eid).delete(
            synchronize_session=False
        )

        created = 0
        for ci in chosen + [_diary_placeholder(db, framework, r) for r in missing]:
            mp = Mapping(
                event_id=eid,
                control_item_id=ci.id,
                confidence=1.0,
                method="manual",
                rationale="manual diary selection (edit)",
                mapped_by=editor or "user",
            )
            db.add(mp)
            created += 1

        mappings_set = created

    db.commit()
    return {
        "event_id": str(eid),
        "updated": True,
        "artifact_created": artifact_created,
        "manual_mappings_set": mappings_set,
    }
