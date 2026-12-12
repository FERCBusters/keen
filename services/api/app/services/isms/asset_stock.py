"""Assets assigned to people, and the stock those assignments draw on.

A person holds a number of an asset's units, from a date, with a note such as
serial numbers; the person is a People record, whether or not they have a
Keen account, and holding an asset makes them its user, never its owner. An
asset counted in stock (its quantity is set) never has more units assigned,
through its own page or a person's, than it holds, and its quantity never
falls below the units assigned. Each change locks the asset's row, so two
assignments made together cannot pass its quantity between them.

KEEN's own link from a workstation to the person it is enrolled to
(``workstation_posture``) records use the agent observed and is never
refused; an asset counted in stock shows units assigned beyond its quantity
as over-allocated.

When an active asset's units left fall to its low-stock threshold, its owners
are told once; once its stock recovers, or it stops being counted, the
notification is withdrawn, so the next fall is told again.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from mosp.core.datetime_utils import utc_now_naive as _utcnow
from mosp.services.errors import DomainError
from sqlalchemy.orm import Session

from app.db.models import IsmsPerson, IsmsPersonAsset, RiskAsset, User
from app.services import inbox

from .asset_alerts import NOTIFYING, assigned_units, owner_accounts, stock


def lock_assets(db: Session, asset_ids: Iterable[uuid.UUID]) -> dict:
    """The assets named, each locked for a change to its stock, in one order
    so that changes to several assets never wait on each other in a cycle."""
    ids = sorted(set(asset_ids))
    if not ids:
        return {}
    return {
        row.id: row
        for row in db.query(RiskAsset)
        .filter(RiskAsset.id.in_(ids))
        .order_by(RiskAsset.id)
        .with_for_update()
    }


def require_units(db: Session, asset: RiskAsset, wanted: int, *, besides=None):
    """Refuse ``wanted`` more units of a counted asset than it has left.

    ``besides`` names a person whose own assignment is being replaced, and so
    is left out of the units already assigned. Call holding the asset's lock.
    """
    if asset.quantity is None:
        return
    query = db.query(IsmsPersonAsset.quantity).filter(
        IsmsPersonAsset.asset_id == asset.id
    )
    if besides is not None:
        query = query.filter(IsmsPersonAsset.person_id != besides)
    held = sum(quantity for (quantity,) in query)
    left = max(0, asset.quantity - held)
    if wanted > left:
        raise DomainError(
            400,
            f"{asset.name} has {left} of {asset.quantity} "
            f"unit{'' if asset.quantity == 1 else 's'} left to assign",
        )


def require_quantity(db: Session, asset: RiskAsset, quantity: int | None) -> None:
    """Refuse a quantity below the units already assigned. Call holding the
    asset's lock."""
    if quantity is None:
        return
    held = assigned_units(db, [asset.id]).get(asset.id, 0)
    if quantity < held:
        raise DomainError(
            400, f"The quantity cannot be less than the {held} units assigned"
        )


def review(db: Session, assets: Iterable[RiskAsset], *, actor: User | None) -> int:
    """Tell the owners of each active asset whose stock fell to its threshold,
    once, and withdraw that notification once its stock recovers. Call after
    the change is flushed, holding the assets' locks; returns how many were
    told."""
    rows = list(assets)
    assigned = assigned_units(db, [row.id for row in rows])
    told = 0
    for row in rows:
        level = stock(row, assigned.get(row.id, 0))
        low = level is not None and level.low and row.status in NOTIFYING
        if not low:
            if row.stock_alerted_at is not None:
                row.stock_alerted_at = None
                inbox.forget(db, inbox.ASSET_STOCK_LOW, row.id)
            continue
        if row.stock_alerted_at is None:
            owners = owner_accounts(db, [row])
            if owners:
                row.stock_alerted_at = _utcnow()
                told += inbox.asset_stock_low(db, row, owners, actor)
    return told


def replace_person_assets(
    db: Session, person: IsmsPerson, asset_ids: list[uuid.UUID], *, actor: User
) -> None:
    """Make ``asset_ids`` the assets a person holds from the People register.

    An asset newly listed is assigned one unit, within its stock; an asset
    the person keeps keeps its units, date and note.
    """
    wanted = set(asset_ids)
    current = {link.asset_id: link for link in person.assets}
    added = wanted - set(current)
    removed = set(current) - wanted
    locked = lock_assets(db, added | removed)
    for asset_id in sorted(added):
        require_units(db, locked[asset_id], 1)
    for asset_id in removed:
        person.assets.remove(current[asset_id])
    for asset_id in asset_ids:
        if asset_id in added:
            person.assets.append(IsmsPersonAsset(asset_id=asset_id))
    db.flush()
    review(db, locked.values(), actor=actor)


def release_person_assets(db: Session, person: IsmsPerson, *, actor: User) -> None:
    """Before a person is deleted: free the units they hold, and review the
    stock of the assets they held once the deletion is flushed."""
    locked = lock_assets(db, [link.asset_id for link in person.assets])
    db.delete(person)
    db.flush()
    review(db, locked.values(), actor=actor)
