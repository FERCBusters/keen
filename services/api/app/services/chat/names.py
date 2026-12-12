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
    Event,
    FrameworkClause,
    Incident,
    IsmsAccessControlMatrixEntry,
    IsmsAssetLocation,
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
    Story,
    User,
)
from app.services import incidents
from app.services.client_names import fold
from app.services.isms.access import can_read_isms
from app.services.pestle import can_read_pestle
from app.services.risks import can_read_risks, risk_display
from app.services.stories import can_read_stories, readable_events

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


def _accounts(db: Session, user: User) -> bool:
    """Who reads Keen accounts by name: the registers' readers, and the
    incident managers whose changes name the people on an incident, as the
    incident form lists them."""
    return _registers(db, user) or incidents.can_manage(db, user)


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
    whole = clip is _whole
    # Bound whole, the asset by id too, and an owning role by its id: checked()
    # binds that role's every holder, each by id, once per change.
    asset = f"{row.asset.name} [{row.asset_id}]" if whole else row.asset.name
    if row.owner_role is not None:
        owner = f"role {_quoted(row.owner_role.name, clip)}" + (
            f" [{row.risk_owner_role_id}]" if whole else ""
        )
    elif row.owner is not None:
        owner = f"account {_account(row.owner, clip)}"
    else:
        owner = "no one"
    name = risk_display(row) if not whole else f"{row.title}\n{row.threat_summary}"
    return f"{_quoted(name, clip)} on asset {_quoted(asset, clip)}; owned by {owner}"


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
    """A control or clause by its reference and title, and its framework: the
    same reference is used by several frameworks."""
    return f"{_plain(f'{row.ref} {row.title}', clip)} ({row.framework_slug})"


def _field(name: str) -> Callable[[Any, Clip], str]:
    return lambda row, clip: _plain(getattr(row, name), clip)


def _titled(row: Incident | Story, clip: Clip) -> str:
    """An incident or story by its title and status: titles repeat."""
    return f"{_quoted(row.title, clip)} ({row.status})"


def _event(row: Event, clip: Clip) -> str:
    """An event by its summary, source and time. The summary came from the
    system that reported it, so it is quoted like any free text."""
    return (
        f"{_quoted(row.summary, clip)} from {_quoted(row.source, clip)} "
        f"at {row.timestamp.isoformat()}"
    )


# What each kind of record is called, how it is shown and who may read it.
_KINDS: tuple[tuple[str, Any, Callable[[Any, Clip], str], Callable[..., bool]], ...] = (
    ("Keen account", User, lambda row, clip: _account(row, clip), _accounts),
    ("Control", ControlItem, _ref, _anyone),
    ("Clause", FrameworkClause, _ref, _anyone),
    ("Risk category", RiskCategory, _field("name"), _registers),
    ("Subcategory", RiskAssetSubcategory, _field("name"), _registers),
    ("Risk library entry", RiskLibraryEntry, _field("name"), can_read_risks),
    ("Risk", Risk, _risk, can_read_risks),
    ("PESTLE(E) item", PestleItem, _field("item"), can_read_pestle),
    ("Asset", RiskAsset, _asset, can_read_isms),
    ("Asset location", IsmsAssetLocation, _field("name"), can_read_isms),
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
    ("Incident", Incident, _titled, incidents.can_read_all),
    ("Story", Story, _titled, can_read_stories),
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


def _usernames(arguments: dict[str, Any], skip: frozenset[str]) -> list[str]:
    """Each account the arguments name by username, under a key that says so
    (``risk_owner_username``, a row's ``username``), outside the top-level
    keys in ``skip``. A route reads such a name with surrounding space
    stripped."""
    found: set[str] = set()
    stack: list[Any] = [{k: v for k, v in arguments.items() if k not in skip}]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            for key, value in item.items():
                if (
                    isinstance(key, str)
                    and key.endswith("username")
                    and isinstance(value, str)
                    and value.strip()
                ):
                    found.add(value.strip())
                stack.append(value)
        elif isinstance(item, list):
            stack.extend(item)
    return sorted(found)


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

# Rows of a kind labelled at once when comparing labels.
_PAGE = 500


def _alike(
    db: Session, model: Any, text: Callable[[Any, Clip], str], rows: list[Any]
) -> set[Any]:
    """The ids of ``rows`` whose label another record of the kind reads the
    same as: the same text once clipped, or text that may be read the same
    (letters of other scripts drawn alike, accents, case, characters that draw
    as nothing). Every record of the kind is labelled to compare, as a person
    reads labels, not the fields behind them; a kind holds what an
    organisation records, and this runs once a change is proposed and once it
    is approved."""
    if not rows:
        return set()
    wanted = {fold(text(row, _clipped)) for row in rows}
    seen: dict[str, int] = {}
    after = None
    while True:
        # In pages by id, since eager loads cannot be streamed.
        page = db.query(model).options(*_LOADED.get(model, ())).order_by(model.id)
        if after is not None:
            page = page.filter(model.id > after)
        others = page.limit(_PAGE).all()
        for other in others:
            key = fold(text(other, _clipped))
            if key in wanted:
                seen[key] = seen.get(key, 0) + 1
        if len(others) < _PAGE:
            break
        after = others[-1].id
    return {row.id for row in rows if seen.get(fold(text(row, _clipped)), 0) > 1}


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
    usernames = _usernames(arguments, skip)
    # Each spelling is shown, so spellings count as well as the ids they spell.
    if len(spellings) + len(usernames) > MAX_IDS:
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
        alike = _alike(db, model, text, rows)
        for row in rows:
            note = (
                f" (another {kind.lower()} reads the same)" if row.id in alike else ""
            )
            shown[str(row.id)] = f"{kind}: {text(row, _clipped)}{note}"
            whole[str(row.id)] = f"{kind}: {text(row, _whole)}{note}"
            if model is Risk and row.owner_role is not None:
                # A role's holders are bound once, however many named risks
                # it owns, so the cost follows the ids and holders, not both.
                holders = f"holders of role {row.risk_owner_role_id}"
                if holders not in whole:
                    whole[holders] = _node(row.owner_role, _whole)
            left.discard(row.id)
    if left and user is not None:
        # Each event as its reader may read it, a diary entry by its own
        # visibility; events are many, so no label is compared with every other.
        for event in readable_events(db, user, left):
            shown[str(event.id)] = f"Event: {_event(event, _clipped)}"
            whole[str(event.id)] = f"Event: {_event(event, _whole)}"
            left.discard(event.id)
    for missing in left:
        shown[str(missing)] = whole[str(missing)] = UNKNOWN
    if usernames:
        # The card shows each username as the change gives it; the change is
        # bound to the account that holds it now, by id, so an account that
        # takes the name before approval is not the one the change reaches.
        held = {
            account.username: account
            for account in db.query(User).filter(User.username.in_(usernames))
        }
        for name in usernames:
            account = held.get(name)
            whole["account named " + json.dumps(name, ensure_ascii=False)] = (
                f"Keen account: {_account(account, _whole)}" if account else UNKNOWN
            )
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
