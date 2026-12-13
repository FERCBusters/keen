"""What a reader is shown of the records another record carries.

A record often carries others: a risk names the people, vendors and assets it
affects, an asset its vendor and licence, a meeting the documents it links and
the People records who attended. An account can read a record without
reading those others, by holding the record's own permission (a PESTLE(E)
reader, an ISMS reader who reads no risks) or by being named on it (a risk's
owner, an asset's owning role, a meeting's attendee).

Each answer that carries other records, or that an account reads by being
named on its record, has a ``Plan``: the kind of record it describes, every
field it holds, and the kinds of record (``record_types`` keys) each field
carries. ``shown`` gives each reader the fields whose kinds it reads and, for
the others, what the plan says such a reader sees, which is nothing unless the
plan names a narrower form. A field the plan does not name reaches only
readers of the record's whole register and of every kind the plan names, so a
field added to an answer without being classified is withheld from the readers
it could leak to, and ``tests/test_disclosure.py`` fails until it is
classified. A record's change
history follows the same rule through its entity type's history plan
(``changes_shown``, which every changelog page passes through), for history
recorded before a field was classified too.

Whether an account reads a kind of record is decided by the module that owns
that kind, which declares it here with ``reads_kinds``; ``Reader`` asks each
question once per answer. These are the same predicates the records' own
routes use, held in memory with the account's permission snapshot, so a
reader costs no queries of its own.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from app.db.models import User
from app.services import record_types

KindRule = Callable[[Session, User | None], bool]

# Whether an account reads each kind of record, declared by the kind's owner.
KIND_RULES: dict[str, KindRule] = {}
# Every answer's plan by name, and each entity type's history plan.
PLANS: dict[str, Plan] = {}
HISTORIES: dict[str, Plan] = {}


def reads_kinds(rule: KindRule, *kinds: str) -> KindRule:
    """Declare ``rule`` as whether an account reads each of ``kinds``."""
    for kind in kinds:
        if kind in KIND_RULES:
            raise ValueError(f"{kind} already has a reading rule")
        KIND_RULES[kind] = rule
    return rule


class Reader:
    """One account reading one answer, asked each kind's rule at most once.

    A kind with no declared rule is read by nobody.
    """

    __slots__ = ("_db", "_kinds", "_user")

    def __init__(self, db: Session, user: User | None) -> None:
        self._db = db
        self._user = user
        self._kinds: dict[str, bool] = {}

    def reads(self, *kinds: str) -> bool:
        return all(self._reads(kind) for kind in kinds)

    def _reads(self, kind: str) -> bool:
        if kind not in self._kinds:
            rule = KIND_RULES.get(kind)
            self._kinds[kind] = rule is not None and rule(self._db, self._user)
        return self._kinds[kind]


class _Everything(Reader):
    """A reader of every kind, for a record's own stored history: whoever
    later reads that history is given it through its history plan."""

    __slots__ = ()

    def __init__(self) -> None:
        """Asks no rule."""

    def reads(self, *kinds: str) -> bool:
        return True


EVERYTHING: Reader = _Everything()


def _nothing(value: Any) -> Any:
    """A withheld field: an empty list where the answer holds a list, so a
    page can still iterate it, and otherwise no value."""
    return [] if isinstance(value, list) else None


@dataclass(frozen=True)
class Plan:
    """Every field of one answer, and the kinds of record each field carries."""

    name: str
    # The kind of record the answer describes.
    kind: str
    own: frozenset[str]
    carries: Mapping[str, frozenset[str]]
    # What a reader without a field's kinds sees of it, where a narrower form
    # is a deliberate disclosure; otherwise it sees nothing.
    reduced: Mapping[str, Callable[[Any], Any]] = field(default_factory=dict)

    @property
    def fields(self) -> frozenset[str]:
        return self.own | frozenset(self.carries)

    @property
    def kinds(self) -> frozenset[str]:
        """The record's own kind and every kind its fields carry."""
        return frozenset({self.kind}).union(*self.carries.values())


def plan(
    name: str,
    *,
    kind: str,
    own: Iterable[str],
    carries: Mapping[str, Iterable[str]],
    reduced: Mapping[str, Callable[[Any], Any]] | None = None,
    history_of: str | None = None,
) -> Plan:
    """Declare an answer's plan; ``history_of`` names the record type, in
    either spelling, whose stored change history the plan classifies. The
    plan is kept under the entity type changelog entries are stored with."""
    own = frozenset(own)
    carried = {key: frozenset(kinds) for key, kinds in carries.items()}
    if own & frozenset(carried):
        raise ValueError(f"{name}: a field is both its own and carried")
    if any(not kinds for kinds in carried.values()):
        raise ValueError(f"{name}: a carried field names no kind")
    if set(reduced or {}) - set(carried):
        raise ValueError(f"{name}: only a carried field has a reduced form")
    declared = Plan(name, kind, own, carried, dict(reduced or {}))
    registry = PLANS if history_of is None else HISTORIES
    key = (
        name if history_of is None else record_types.record_type(history_of).entity_type
    )
    if key in registry:
        raise ValueError(f"{key} already has a plan")
    registry[key] = declared
    return declared


def shown(declared: Plan, out: dict[str, Any], reader: Reader) -> dict[str, Any]:
    """``out`` as ``reader`` may see it, changed in place and returned."""
    everything = reader.reads(*declared.kinds)
    for key in list(out):
        kinds = declared.carries.get(key)
        if kinds is None:
            if key not in declared.own and not everything:
                del out[key]
        elif not reader.reads(*kinds):
            out[key] = declared.reduced.get(key, _nothing)(out[key])
    return out


def changes_shown(
    entity_type: str, changes: list[dict[str, Any]], reader: Reader
) -> list[dict[str, Any]]:
    """The changes of one changelog entry that ``reader`` may see.

    A change to a field its entity type's history plan carries is kept only
    for readers of those kinds; one to a field the plan does not name, only
    for readers of every kind the plan names. An entity type with no history
    plan carries no other records.
    """
    declared = HISTORIES.get(entity_type)
    if declared is None:
        return changes
    everything = reader.reads(*declared.kinds)
    return [
        change
        for change in changes
        if (
            reader.reads(*declared.carries[change["field"]])
            if change["field"] in declared.carries
            else change["field"] in declared.own or everything
        )
    ]
