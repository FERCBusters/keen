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

Dates are read in Keen's configured timezone (``today_for_schedule``).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.db.models import IsmsLicense, IsmsOrgNodeUser, IsmsPersonAsset, RiskAsset

# Statuses whose assets raise notifications.
NOTIFYING = ("active",)
# How many days before a warranty ends it is shown as due.
WARRANTY_NOTICE_DAYS = 30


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
