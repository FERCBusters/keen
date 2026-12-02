"""What the identifiers in a change Keen chat proposes name.

A change names accounts, people and records by id, which the person approving
it cannot check: an id taken from content the model read can name another
account than the one the model's text describes. Keen therefore resolves every
id in a proposed change, with the approving person's own read access, adds what
each names to what they approve, and makes the change only while the ids still
name the same.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable, Iterator
from typing import Any

from sqlalchemy.orm import Session, selectinload

from app.db.models import (
    ControlItem,
    FrameworkClause,
    IsmsAccessControlMatrixEntry,
    IsmsDocument,
    IsmsDocumentFolder,
    IsmsEffectivenessMeasure,
    IsmsLegalCategory,
    IsmsLegalItem,
    IsmsLicense,
    IsmsMeeting,
    IsmsObjective,
    IsmsOrgNode,
    IsmsOrgNodeUser,
    IsmsPerson,
    IsmsSwot,
    IsmsVendor,
    PestleItem,
    Risk,
    RiskAsset,
    RiskAssetSubcategory,
    RiskCategory,
    RiskLibraryEntry,
    User,
)
from app.services.isms.access import can_read_isms
from app.services.pestle import can_read_pestle
from app.services.risks import can_read_risks, risk_display

# The most ids one change may name; a change naming more is not offered.
MAX_IDS = 1_000
_LABEL_CHARS = 200
UNKNOWN = "Not a record you can read"


def _anyone(db: Session, user: User) -> bool:
    return True


def _registers(db: Session, user: User) -> bool:
    """Who reads accounts and categories as the registers name them: the
    risk and ISMS readers whose changes name accounts, owners and categories."""
    return can_read_risks(db, user) or can_read_isms(db, user)


# How free text is put in a label: clipped to a size for the person to read,
# or whole, as it is stored, for what the approval is bound to.
Clip = Callable[[Any, int], str]


def _clipped(text: Any, size: int) -> str:
    shown = " ".join(str(text or "").split())
    return shown if len(shown) <= size else shown[: size - 1] + "…"


def _whole(text: Any, size: int) -> str:
    return str(text or "")


# Free text inside a label is quoted, so it cannot read as the parts Keen adds
# after it, and clipped on its own, so it cannot push them out of the label.
def _quoted(text: Any, clip: Clip) -> str:
    return json.dumps(clip(text, 80), ensure_ascii=False)


def _plain(text: Any, clip: Clip) -> str:
    return clip(text, _LABEL_CHARS) or "(untitled)"


def _account(user: User, clip: Clip) -> str:
    """An account by its username, which is unique, and when bound by its id."""
    return user.username if clip is _clipped else f"{user.username} {user.id}"


def _person(row: IsmsPerson, clip: Clip) -> str:
    """A person by name, and by the account linked to them: listing a person
    on a meeting gives that account the meeting."""
    if row.user is None:
        return f"{_quoted(row.name, clip)}; no Keen account"
    return f"{_quoted(row.name, clip)}; Keen account {_account(row.user, clip)}"


def _owned(text: Any, owner: User | None, clip: Clip) -> str:
    """A record by its text and its owner, who reads it."""
    holder = _account(owner, clip) if owner else "no one"
    return f"{_quoted(text, clip)}; owned by {holder}"


def _risk(row: Risk, clip: Clip) -> str:
    """A risk as Keen names it, with its asset, and by who owns it: owning a
    risk lets that account, or that role's holders, read it. Risks on several
    assets often share a threat, and so a title."""
    asset = row.asset.name
    if row.owner_role is not None:
        owner = f"role {_quoted(row.owner_role.name, clip)}"
    elif row.owner is not None:
        owner = f"account {_account(row.owner, clip)}"
    else:
        owner = "no one"
    return (
        f"{_quoted(risk_display(row), clip)} on asset {_quoted(asset, clip)}; "
        f"owned by {owner}"
    )


def _asset(row: RiskAsset, clip: Clip) -> str:
    return (
        f"{_quoted(row.name, clip)} ({_quoted(row.category.name, clip)} / "
        f"{_quoted(row.subcategory.name, clip)})"
    )


def _meeting(row: IsmsMeeting, clip: Clip) -> str:
    """A meeting by title and date: recurring meetings share a title, and
    each one's attendees read its minutes."""
    return f"{_quoted(row.title, clip)} on {row.date.isoformat()}"


def _node(row: IsmsOrgNode, clip: Clip) -> str:
    """A node by its name and type, and by who holds it: owning a risk or an
    asset gives a role's members access to it. The person is shown how many
    hold it and the first five; the approval is bound to all of them."""
    members = sorted((link.user for link in row.users), key=lambda user: user.username)
    head = f"{_quoted(row.name, clip)} ({_quoted(row.node_type, clip)})"
    if not members:
        return f"{head}; held by no one"
    if clip is _whole:
        return f"{head}; held by {', '.join(_account(user, clip) for user in members)}"
    held = ", ".join(user.username for user in members[:5]) + (
        f" and {len(members) - 5} more" if len(members) > 5 else ""
    )
    return f"{head}; {len(members)} holding it: {held}"


def _ref(row: Any, clip: Clip) -> str:
    return _plain(f"{row.ref} {row.title}", clip)


def _field(name: str) -> Callable[[Any, Clip], str]:
    return lambda row, clip: _plain(getattr(row, name), clip)


# What each kind of record is called, how it is shown and who may read it.
_KINDS: tuple[tuple[str, Any, Callable[[Any, Clip], str], Callable[..., bool]], ...] = (
    ("Keen account", User, lambda row, clip: _account(row, clip), _registers),
    ("Control", ControlItem, _ref, _anyone),
    ("Clause", FrameworkClause, _ref, _anyone),
    ("Risk category", RiskCategory, _field("name"), _registers),
    ("Subcategory", RiskAssetSubcategory, _field("name"), _registers),
    ("Risk library entry", RiskLibraryEntry, _field("name"), can_read_risks),
    ("Risk", Risk, _risk, can_read_risks),
    ("PESTLE(E) item", PestleItem, _field("item"), can_read_pestle),
    ("Asset", RiskAsset, _asset, can_read_isms),
    ("Person", IsmsPerson, _person, can_read_isms),
    ("Vendor / 3rd party", IsmsVendor, _field("name"), can_read_isms),
    ("Organisation node", IsmsOrgNode, _node, can_read_isms),
    ("Meeting", IsmsMeeting, _meeting, can_read_isms),
    ("Document", IsmsDocument, _field("title"), can_read_isms),
    ("Document folder", IsmsDocumentFolder, _field("name"), can_read_isms),
    (
        "Objective",
        IsmsObjective,
        lambda row, clip: _owned(row.goal, row.owner, clip),
        can_read_isms,
    ),
    ("SWOT item", IsmsSwot, _field("title"), can_read_isms),
    (
        "Legal register item",
        IsmsLegalItem,
        lambda row, clip: _owned(row.title, row.owner, clip),
        can_read_isms,
    ),
    ("Legal category", IsmsLegalCategory, _field("name"), can_read_isms),
    ("Licence", IsmsLicense, _field("name"), can_read_isms),
    (
        "Effectiveness measure",
        IsmsEffectivenessMeasure,
        lambda row, clip: _owned(row.summary, row.owner, clip),
        can_read_isms,
    ),
    (
        "Access control matrix row",
        IsmsAccessControlMatrixEntry,
        _field("task_action"),
        can_read_isms,
    ),
)


def _strings(value: Any) -> Iterator[str]:
    """Every string in a decoded JSON value, keys included, walked without
    recursion."""
    stack = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            yield item
        elif isinstance(item, dict):
            stack.extend(item.keys())
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)


# The tools and routes read ids with pydantic, which takes 32 hexadecimal
# digits, the hyphenated form, braces and urn:uuid: alike. Python's uuid
# accepts all of those and a few more spellings, so reading every string of
# their lengths with it finds at least every id a change can act on.
_ID_LENGTHS = range(32, 48)


def _as_id(text: str) -> uuid.UUID | None:
    # Control and clause references are read with surrounding space stripped.
    text = text.strip()
    if len(text) not in _ID_LENGTHS:
        return None
    try:
        return uuid.UUID(text)
    except ValueError:
        return None


def _spellings(arguments: dict[str, Any], skip: frozenset[str]) -> dict[str, uuid.UUID]:
    """Each string in the arguments that spells an id, with the id it spells,
    outside the top-level keys in ``skip``."""
    found: dict[str, uuid.UUID] = {}
    for key, value in arguments.items():
        if key in skip:
            continue
        for text in _strings(value):
            parsed = _as_id(text)
            if parsed is not None:
                found[text] = parsed
    return found


def ids_in(arguments: dict[str, Any], skip: frozenset[str]) -> list[uuid.UUID]:
    """Every id the arguments hold, in any spelling, outside the top-level
    keys in ``skip``."""
    return sorted(set(_spellings(arguments, skip).values()))


# What each kind's label reads from other rows, loaded with the rows a change
# names rather than one row at a time.
_LOADED: dict[Any, tuple[Any, ...]] = {
    Risk: (
        selectinload(Risk.asset),
        selectinload(Risk.owner),
        selectinload(Risk.owner_role),
    ),
    RiskAsset: (selectinload(RiskAsset.category), selectinload(RiskAsset.subcategory)),
    IsmsPerson: (selectinload(IsmsPerson.user),),
    IsmsOrgNode: (selectinload(IsmsOrgNode.users).selectinload(IsmsOrgNodeUser.user),),
    IsmsObjective: (selectinload(IsmsObjective.owner),),
    IsmsLegalItem: (selectinload(IsmsLegalItem.owner),),
    IsmsEffectivenessMeasure: (selectinload(IsmsEffectivenessMeasure.owner),),
}

# The fields a kind's label is read from. Two records can still share them (a
# risk's title, asset and owner; a recurring meeting's title and date), so a
# label another record of its kind also has says so: the person is never shown
# two records as one. The first field is never empty.
_SHARED: dict[Any, tuple[str, ...]] = {
    Risk: (
        "threat_summary",
        "title",
        "asset_id",
        "risk_owner_user_id",
        "risk_owner_role_id",
    ),
    RiskAsset: ("name", "category_id", "subcategory_id"),
    IsmsPerson: ("name", "user_id"),
    IsmsVendor: ("name",),
    IsmsOrgNode: ("name", "node_type"),
    IsmsMeeting: ("title", "date"),
    IsmsDocument: ("title",),
    IsmsDocumentFolder: ("name",),
    IsmsObjective: ("goal", "owner_user_id"),
    IsmsSwot: ("title",),
    IsmsLegalItem: ("title", "owner_user_id"),
    IsmsEffectivenessMeasure: ("summary", "owner_user_id"),
    IsmsAccessControlMatrixEntry: ("task_action",),
    PestleItem: ("item",),
    RiskLibraryEntry: ("name",),
}


def _shared(db: Session, model: Any, rows: list[Any]) -> set[Any]:
    """The ids of ``rows`` whose label fields another row of the kind shares."""
    fields = _SHARED.get(model)
    if not fields or not rows:
        return set()
    columns = [getattr(model, field) for field in fields]
    keys = {row.id: tuple(getattr(row, field) for field in fields) for row in rows}
    seen: dict[tuple[Any, ...], int] = {}
    others = db.query(*columns).filter(
        columns[0].in_({key[0] for key in keys.values()})
    )
    for found in others:
        seen[tuple(found)] = seen.get(tuple(found), 0) + 1
    return {id_ for id_, key in keys.items() if seen.get(key, 0) > 1}


def checked(
    db: Session, *, user_id: str, arguments: dict[str, Any], skip: frozenset[str]
) -> tuple[dict[str, str], str]:
    """What each id in ``arguments`` names, as the person reads it, and a
    digest of everything those labels stand for, whole as it is stored (names
    unclipped, every holder of a role, each account by id), which the change is
    bound to: a label is clipped for reading, so two records can share one.

    An id they cannot read, or that names nothing, is shown as such. An id is
    shown under the canonical spelling and under any other spelling the
    arguments use, so the person can match it to what they read. ValueError
    when the arguments name more ids than a person can be asked to check."""
    spellings = _spellings(arguments, skip)
    ids = sorted(set(spellings.values()))
    # Each spelling is shown, so spellings count as well as the ids they spell.
    if len(spellings) > MAX_IDS:
        raise ValueError(
            f"This change names more than {MAX_IDS} records; propose it in parts."
        )
    user = db.get(User, uuid.UUID(str(user_id)))
    shown: dict[str, str] = {}
    whole: dict[str, str] = {}
    left = set(ids)
    for kind, model, text, readable in _KINDS:
        if not left:
            break
        if user is None or not readable(db, user):
            continue
        rows = (
            db.query(model)
            .options(*_LOADED.get(model, ()))
            .filter(model.id.in_(left))
            .all()
        )
        alike = _shared(db, model, rows)
        for row in rows:
            note = (
                f" (another {kind.lower()} reads the same)" if row.id in alike else ""
            )
            shown[str(row.id)] = f"{kind}: {text(row, _clipped)}{note}"
            whole[str(row.id)] = f"{kind}: {text(row, _whole)}{note}"
            left.discard(row.id)
    for missing in left:
        shown[str(missing)] = whole[str(missing)] = UNKNOWN
    for spelled, id_ in spellings.items():
        shown.setdefault(spelled, shown[str(id_)])
    digest = hashlib.sha256(
        json.dumps(sorted(whole.items()), ensure_ascii=False).encode()
    ).hexdigest()
    return dict(sorted(shown.items())), digest


def named(
    db: Session, *, user_id: str, arguments: dict[str, Any], skip: frozenset[str]
) -> dict[str, str]:
    """What each id in ``arguments`` names, as the person reads it."""
    return checked(db, user_id=user_id, arguments=arguments, skip=skip)[0]
