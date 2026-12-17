"""Administrators' changes to controls and clauses: the links between them,
their upstream URLs and the evidence links a clause names."""

from __future__ import annotations

import uuid

from mosp.core.datetime_utils import utc_now_naive
from mosp.core.identifiers import try_uuid as _try_uuid
from mosp.security.urls import checked_link
from mosp.services.context import ChangeContext
from mosp.services.errors import DomainError
from sqlalchemy.orm import Session

from app.core.cache import cache_delete_prefix
from app.db.models import ControlClauseLink, ControlItem, FrameworkClause
from app.schemas import (
    ClauseControlLinksPayload,
    ClauseEvidenceUrlsPayload,
    ControlClauseLinksPayload,
    UpstreamUrlPayload,
)
from app.services.control_refs import control_by_ref
from app.services.entity_changelog import (
    affected_clause_ids_for_control,
    affected_control_ids_for_clause,
    clause_changelog_state,
    control_changelog_state,
    record_change,
)
from app.services.frameworks import upstream_url


def _is_intermediate_clause_parent(db: Session, clause: FrameworkClause) -> bool:
    """Return True for clauses such as 7.5 that sit between a parent and children.

    These clauses are headings for more specific subclauses, not direct control
    applicability buckets. Direct control mappings should live on the leaf
    subclauses, while the top-level clause can still be inferred for reporting.
    """
    if not clause.parent_clause_id:
        return False
    return (
        db.query(FrameworkClause.id)
        .filter(FrameworkClause.parent_clause_id == clause.id)
        .first()
        is not None
    )


def _validate_clause_evidence_title(raw: str | None, fallback_url: str) -> str:
    # The request schema bounds the title's length.
    title = (raw or "").strip()
    return title or fallback_url


def _validate_clause_evidence_mappings(
    payload: ClauseEvidenceUrlsPayload,
) -> list[dict]:
    out: list[dict] = []
    seen: set[str] = set()

    rows = [
        {"title": item.title, "url": item.url} for item in payload.evidence_mappings
    ]
    for raw in rows:
        url = checked_link(
            raw.get("url"),
            refusal="Evidence URLs must start with http://, https://, or / for Keen pages",
            allow_relative=True,
        )
        if not url or url in seen:
            continue
        title = _validate_clause_evidence_title(raw.get("title"), url)
        seen.add(url)
        out.append({"title": title, "url": url})
        if len(out) > 50:
            raise DomainError(status_code=400, detail="Too many evidence mappings")
    return out


def _set_metadata_url(obj, upstream_url: str | None) -> None:
    meta = dict(getattr(obj, "meta", None) or {})
    if upstream_url:
        meta["upstream_url"] = upstream_url
    else:
        meta.pop("upstream_url", None)
    obj.meta = meta


def admin_update_control_clauses(
    *,
    control_id: str,
    payload: ControlClauseLinksPayload,
    user,
    db: Session,
    context: ChangeContext | None,
):
    cid = _try_uuid(control_id)
    if not cid:
        raise DomainError(status_code=400, detail="control_id must be a UUID")

    control = db.query(ControlItem).filter(ControlItem.id == cid).one_or_none()
    if not control:
        raise DomainError(status_code=404, detail="Control not found")

    seen: set[uuid.UUID] = set()
    selected: list[tuple[uuid.UUID, str]] = []
    for item in payload.clauses or []:
        applicability = (item.applicability or "").strip()
        if applicability not in {"applicable", "partially_applicable"}:
            raise DomainError(
                status_code=400,
                detail="applicability must be 'applicable' or 'partially_applicable'",
            )

        clause = None
        if item.clause_id:
            clause = (
                db.query(FrameworkClause)
                .filter(
                    FrameworkClause.id == item.clause_id,
                    FrameworkClause.framework_slug == control.framework_slug,
                )
                .one_or_none()
            )
        elif item.ref:
            clause = (
                db.query(FrameworkClause)
                .filter(
                    FrameworkClause.framework_slug == control.framework_slug,
                    FrameworkClause.ref == item.ref.strip(),
                )
                .one_or_none()
            )
        if not clause:
            raise DomainError(status_code=400, detail="Unknown clause for framework")
        if _is_intermediate_clause_parent(db, clause):
            # Do not persist direct mappings to intermediary clauses such as 7.5
            # when more specific child clauses such as 7.5.1 exist.
            continue
        if clause.id in seen:
            continue
        seen.add(clause.id)
        selected.append((clause.id, applicability))

    before_control = control_changelog_state(db, control)
    affected_clause_ids = affected_clause_ids_for_control(
        db, control.id, [clause_id for clause_id, _ in selected]
    )
    before_clause_states = {
        clause_id: clause_changelog_state(db, clause_id)
        for clause_id in affected_clause_ids
    }

    db.query(ControlClauseLink).filter(
        ControlClauseLink.control_item_id == control.id
    ).delete()
    now = utc_now_naive()
    for clause_id, applicability in selected:
        db.add(
            ControlClauseLink(
                control_item_id=control.id,
                clause_id=clause_id,
                applicability=applicability,
                created_at=now,
                updated_at=now,
            )
        )
    db.flush()
    record_change(
        db,
        "control",
        control.id,
        "updated",
        before_control,
        control_changelog_state(db, control.id),
        user,
        context,
    )
    for affected_clause_id, before_clause in before_clause_states.items():
        record_change(
            db,
            "clause",
            affected_clause_id,
            "updated",
            before_clause,
            clause_changelog_state(db, affected_clause_id),
            user,
            context,
        )
    db.commit()
    cache_delete_prefix()
    return {"ok": True, "count": len(selected)}


def admin_update_control_upstream_url(
    *,
    control_id: str,
    payload: UpstreamUrlPayload,
    user,
    db: Session,
    context: ChangeContext | None,
):
    cid = _try_uuid(control_id)
    if not cid:
        raise DomainError(status_code=400, detail="control_id must be a UUID")
    control = db.query(ControlItem).filter(ControlItem.id == cid).one_or_none()
    if not control:
        raise DomainError(status_code=404, detail="Control not found")
    before_control = control_changelog_state(db, control)
    url = upstream_url(payload.upstream_url)
    _set_metadata_url(control, url)
    db.add(control)
    db.flush()
    record_change(
        db,
        "control",
        control.id,
        "updated",
        before_control,
        control_changelog_state(db, control.id),
        user,
        context,
    )
    db.commit()
    return {"ok": True, "upstream_url": url}


def admin_update_clause_upstream_url(
    *,
    clause_id: str,
    payload: UpstreamUrlPayload,
    user,
    db: Session,
    context: ChangeContext | None,
):
    cid = _try_uuid(clause_id)
    if not cid:
        raise DomainError(status_code=400, detail="clause_id must be a UUID")
    clause = db.query(FrameworkClause).filter(FrameworkClause.id == cid).one_or_none()
    if not clause:
        raise DomainError(status_code=404, detail="Clause not found")
    before_clause = clause_changelog_state(db, clause)
    url = upstream_url(payload.upstream_url)
    _set_metadata_url(clause, url)
    db.add(clause)
    db.flush()
    record_change(
        db,
        "clause",
        clause.id,
        "updated",
        before_clause,
        clause_changelog_state(db, clause.id),
        user,
        context,
    )
    db.commit()
    return {"ok": True, "upstream_url": url}


def admin_update_clause_evidence_urls(
    *,
    clause_id: str,
    payload: ClauseEvidenceUrlsPayload,
    user,
    db: Session,
    context: ChangeContext | None,
):
    cid = _try_uuid(clause_id)
    if not cid:
        raise DomainError(status_code=400, detail="clause_id must be a UUID")
    clause = db.query(FrameworkClause).filter(FrameworkClause.id == cid).one_or_none()
    if not clause:
        raise DomainError(status_code=404, detail="Clause not found")

    before_clause = clause_changelog_state(db, clause)
    mappings = _validate_clause_evidence_mappings(payload)
    meta = dict(clause.meta or {})
    if mappings:
        meta["evidence_mappings"] = mappings
    else:
        meta.pop("evidence_mappings", None)
    clause.meta = meta
    db.add(clause)
    db.flush()
    record_change(
        db,
        "clause",
        clause.id,
        "updated",
        before_clause,
        clause_changelog_state(db, clause.id),
        user,
        context,
    )
    db.commit()
    return {
        "ok": True,
        "evidence_mappings": mappings,
        "evidence_count": len(mappings),
    }


def admin_update_clause_controls(
    *,
    clause_id: str,
    payload: ClauseControlLinksPayload,
    user,
    db: Session,
    context: ChangeContext | None,
):
    cid = _try_uuid(clause_id)
    if not cid:
        raise DomainError(status_code=400, detail="clause_id must be a UUID")

    clause = db.query(FrameworkClause).filter(FrameworkClause.id == cid).one_or_none()
    if not clause:
        raise DomainError(status_code=404, detail="Clause not found")

    if _is_intermediate_clause_parent(db, clause):
        before_clause = clause_changelog_state(db, clause)
        affected_control_ids = affected_control_ids_for_clause(db, clause.id, [])
        before_control_states = {
            control_id: control_changelog_state(db, control_id)
            for control_id in affected_control_ids
        }
        deleted = (
            db.query(ControlClauseLink)
            .filter(ControlClauseLink.clause_id == clause.id)
            .delete(synchronize_session=False)
        )
        db.flush()
        if deleted:
            record_change(
                db,
                "clause",
                clause.id,
                "updated",
                before_clause,
                clause_changelog_state(db, clause.id),
                user,
                context,
            )
            for affected_control_id, before_control in before_control_states.items():
                record_change(
                    db,
                    "control",
                    affected_control_id,
                    "updated",
                    before_control,
                    control_changelog_state(db, affected_control_id),
                    user,
                    context,
                )
        db.commit()
        if deleted:
            cache_delete_prefix()
        return {
            "ok": True,
            "count": 0,
            "skipped_intermediate_parent": True,
            "detail": "Intermediate parent clauses are inferred from their child clauses.",
        }

    seen: set[uuid.UUID] = set()
    selected: list[tuple[uuid.UUID, str]] = []
    for item in payload.controls or []:
        applicability = (item.applicability or "").strip()
        if applicability not in {"applicable", "partially_applicable"}:
            raise DomainError(
                status_code=400,
                detail="applicability must be 'applicable' or 'partially_applicable'",
            )

        control = None
        if item.control_id:
            control = (
                db.query(ControlItem)
                .filter(
                    ControlItem.id == item.control_id,
                    ControlItem.framework_slug == clause.framework_slug,
                )
                .one_or_none()
            )
        else:
            # Without a reference this finds no control, and the item is refused.
            control = control_by_ref(db, clause.framework_slug, item.ref)
        if not control:
            raise DomainError(status_code=400, detail="Unknown control for framework")
        if control.id in seen:
            continue
        seen.add(control.id)
        selected.append((control.id, applicability))

    before_clause = clause_changelog_state(db, clause)
    affected_control_ids = affected_control_ids_for_clause(
        db, clause.id, [control_id for control_id, _ in selected]
    )
    before_control_states = {
        control_id: control_changelog_state(db, control_id)
        for control_id in affected_control_ids
    }

    db.query(ControlClauseLink).filter(
        ControlClauseLink.clause_id == clause.id
    ).delete()
    now = utc_now_naive()
    for control_id, applicability in selected:
        db.add(
            ControlClauseLink(
                control_item_id=control_id,
                clause_id=clause.id,
                applicability=applicability,
                created_at=now,
                updated_at=now,
            )
        )
    db.flush()
    record_change(
        db,
        "clause",
        clause.id,
        "updated",
        before_clause,
        clause_changelog_state(db, clause.id),
        user,
        context,
    )
    for affected_control_id, before_control in before_control_states.items():
        record_change(
            db,
            "control",
            affected_control_id,
            "updated",
            before_control,
            control_changelog_state(db, affected_control_id),
            user,
            context,
        )
    db.commit()
    cache_delete_prefix()
    return {"ok": True, "count": len(selected)}
