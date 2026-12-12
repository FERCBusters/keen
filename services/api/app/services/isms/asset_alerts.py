"""What the asset register warns about, and whom it tells.

A licence warns as its end date nears: from ``renewal_notice_days`` before
it, the licence is due, and after it, expired. A licence that renews itself
is due for renewal rather than expiring. An asset's warranty warns the same
way, thirty days ahead. An asset counted in stock warns when the units left
unassigned fall to its low-stock threshold, and shows units assigned beyond
its quantity as over-allocated.

Only active assets raise notifications. The people told are the asset's
owners: the Keen accounts holding the organisation chart role that owns it,
as My assets lists them.

An asset in use (active or in maintenance) needs attention while any of these
warns: its stock is low or over-allocated, or its licence or warranty is due
or past its end. The register's "Needs attention" filter and the ISMS
overview list those assets, each with its reasons.

Dates are read in Keen's configured timezone (``today_for_schedule``).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import func, or_
from sqlalchemy.orm import Session, joinedload

from app.core.record_reference import reference
from app.db.models import IsmsLicense, IsmsOrgNodeUser, IsmsPersonAsset, RiskAsset

# Statuses whose assets raise notifications.
NOTIFYING = ("active",)
# How many days before a warranty ends it is shown as due.
WARRANTY_NOTICE_DAYS = 30
# Statuses whose assets are shown as needing attention.
IN_USE = ("active", "maintenance")
# How many assets needing attention the ISMS overview names.
ATTENTION_SHOWN = 10


def term(
    ends_on: date | None, notice_days: int, today: date, *, renews: bool = False
) -> dict[str, Any] | None:
    """Where a dated term stands: ``current``, ``due`` within its notice or
    ``expired`` past its end, with the days to its end (negative after it)
    and a label. None for a term without an end."""
    if ends_on is None:
        return None
    days = (ends_on - today).days
    if days < 0:
        status = "expired"
        label = "Renewal date passed" if renews else "Expired"
    elif days <= notice_days:
        status = "due"
        verb = "Renews" if renews else "Expires"
        label = (
            f"{verb} today"
            if days == 0
            else f"{verb} in {days} day{'' if days == 1 else 's'}"
        )
    else:
        status, label = "current", "Current"
    return {"status": status, "days": days, "label": label}


def license_term(row: IsmsLicense, today: date) -> dict[str, Any] | None:
    return term(row.ends_on, row.renewal_notice_days, today, renews=row.auto_renews)


def warranty_term(row: RiskAsset, today: date) -> dict[str, Any] | None:
    return term(row.warranty_expires_on, WARRANTY_NOTICE_DAYS, today)


def assigned_units(db: Session, asset_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, int]:
    """The units assigned to people, for each of the assets named."""
    ids = list(set(asset_ids))
    if not ids:
        return {}
    return {
        asset_id: int(total)
        for asset_id, total in db.query(
            IsmsPersonAsset.asset_id, func.sum(IsmsPersonAsset.quantity)
        )
        .filter(IsmsPersonAsset.asset_id.in_(ids))
        .group_by(IsmsPersonAsset.asset_id)
    }


@dataclass(frozen=True)
class Stock:
    """An asset's units: held, assigned and left, against its threshold."""

    quantity: int
    assigned: int
    threshold: int | None

    @property
    def available(self) -> int:
        return max(0, self.quantity - self.assigned)

    @property
    def low(self) -> bool:
        return self.threshold is not None and self.available <= self.threshold

    @property
    def over(self) -> bool:
        return self.assigned > self.quantity

    def out(self) -> dict[str, Any]:
        return {
            "quantity": self.quantity,
            "assigned": self.assigned,
            "available": self.available,
            "threshold": self.threshold,
            "low": self.low,
            "over_allocated": self.over,
        }


def stock(row: RiskAsset, assigned: int) -> Stock | None:
    """The asset's stock, or None for an asset not counted in stock."""
    if row.quantity is None:
        return None
    return Stock(row.quantity, assigned, row.low_stock_threshold)


def owner_accounts(db: Session, assets: Iterable[RiskAsset]) -> set[uuid.UUID]:
    """The accounts holding the roles that own the active assets named."""
    roles = {
        row.owner_org_node_id
        for row in assets
        if row.status in NOTIFYING and row.owner_org_node_id is not None
    }
    if not roles:
        return set()
    return {
        user_id
        for (user_id,) in db.query(IsmsOrgNodeUser.user_id).filter(
            IsmsOrgNodeUser.org_node_id.in_(roles)
        )
    }


def _reason(kind: str, tone: str, label: str) -> dict[str, str]:
    return {"kind": kind, "tone": tone, "label": label}


def _dated(kind: str, noun: str, when: dict[str, Any] | None) -> dict[str, str] | None:
    if when is None or when["status"] == "current":
        return None
    label = when["label"]
    return _reason(
        kind,
        "danger" if when["status"] == "expired" else "warning",
        f"{noun} {label[0].lower()}{label[1:]}",
    )


def attention(
    status: str,
    level: Stock | None,
    licence: dict[str, Any] | None,
    warranty: dict[str, Any] | None,
) -> list[dict[str, str]]:
    """Why an asset in use needs attention, most pressing kind first: its
    stock, its licence's term and its warranty's. Each reason has a ``kind``
    (stock, license or warranty), a ``tone`` (danger or warning) and a
    label. None for an asset retired or disposed of."""
    if status not in IN_USE:
        return []
    reasons: list[dict[str, str]] = []
    if level is not None and level.over:
        reasons.append(_reason("stock", "danger", "Over-allocated"))
    elif level is not None and level.low:
        reasons.append(
            _reason(
                "stock",
                "warning",
                f"Low stock, {level.available} of {level.quantity} left",
            )
        )
    for reason in (
        _dated("license", "Licence", licence),
        _dated("warranty", "Warranty", warranty),
    ):
        if reason:
            reasons.append(reason)
    return reasons


def needing_attention(db: Session, today: date) -> dict[str, Any]:
    """The assets in use that need attention, as the ISMS overview lists them:
    those with a warning of danger first, then by name, at most
    ``ATTENTION_SHOWN`` of them, and how many there are in all."""
    rows = (
        db.query(RiskAsset)
        .options(
            joinedload(RiskAsset.license_entity), joinedload(RiskAsset.owner_org_node)
        )
        .filter(
            RiskAsset.status.in_(IN_USE),
            or_(
                RiskAsset.license_id.isnot(None),
                RiskAsset.warranty_expires_on.isnot(None),
                RiskAsset.quantity.isnot(None),
            ),
        )
        .all()
    )
    assigned = assigned_units(db, [row.id for row in rows if row.quantity is not None])
    found = []
    for row in rows:
        reasons = attention(
            row.status,
            stock(row, assigned.get(row.id, 0)),
            license_term(row.license_entity, today) if row.license_entity else None,
            warranty_term(row, today),
        )
        if reasons:
            found.append((row, reasons))
    found.sort(
        key=lambda item: (
            not any(reason["tone"] == "danger" for reason in item[1]),
            item[0].name.lower(),
            str(item[0].id),
        )
    )
    return {
        "total": len(found),
        "items": [
            {
                **reference(row, "name"),
                "owner_org_node": reference(row.owner_org_node, "name"),
                "reasons": reasons,
            }
            for row, reasons in found[:ATTENTION_SHOWN]
        ],
    }
