"""Remove the copies of people, vendors and assets the Keen Mitigator kept.

The Mitigator suggested people, vendors and assets an issue might affect,
and kept the suggestions in the drafted risk's context and as a "Possibly
affected:" line of the note it drafted, which a PESTLE(E) item drafted the
same way carries in its rationale. Every reader of a risk or item sees its
note, rationale and context, its owners and PESTLE(E)-only readers included,
while the records themselves are shown only to readers of People, Vendors
and Assets. The suggestions leave the stored contexts, notes and rationales
and the change histories that recorded them; the records a person chose stay
as the risk's or item's affected links. A change left recording no difference
is removed from its entry.

The drafted line is the one the Mitigator put after its header and its
weighting and PESTLE(E) lines; a line of a person's own that begins the same
way elsewhere is kept. A record's name can hold a line break, so the line
ends where the Mitigator's next drafted line (selected impacts or suggested
controls) begins, and, where it drafted none, after the names the line lists:
every person's, vendor's and asset's name, now or as their history and the
history of the records they affected kept it, and every name the Mitigator
suggested as its contexts and their history keep them, each also as the
note's text box saved it (carriage returns as line feeds, trimmed), each
matched only where a listed name can end; a name Keen does not know ends at
the next separator or line break.

Downgrading restores nothing: the copies were Keen's, and the records they
named are where they always were.

Revision ID: 0077_mitigator_copies
Revises: 0076_licence_records
"""

import json

import sqlalchemy as sa
from alembic import op

revision = "0077_mitigator_copies"
down_revision = "0076_licence_records"
branch_labels = None
depends_on = None

HEADER = "Created from Keen Mitigator questionnaire."
SUGGESTIONS = "affected_suggestions"
# The line the Mitigator drafted, which never came first: the drafted text
# opens with HEADER. It joined up to six records' names with ", ".
PREFIX = "\nPossibly affected: "
SEPARATOR = ", "
# The lines the Mitigator drafted between HEADER and this line, and the
# lines it drafted after it when there were any.
DRAFTED_BEFORE = ("Dominant risk weighting: ", "Detected PESTLE(E) types: ")
DRAFTED_AFTER = ("\nSelected impacts: ", "\nSuggested controls: ")
# A name as the change history of an affected record keeps it.
KIND_SUFFIXES = (" (person)", " (vendor / 3rd party)", " (asset)")
# The drafted text in each record, and its field in the record's history.
TEXTS = {"risk": "note", "pestle_item": "rationale"}
# The names the line can hold: every person's, vendor's and asset's name, and
# every name the Mitigator suggested as kept in a context or its history. A
# name can hold a line break, so the line ends where its names do.
LABELS: list[str] = []


def _names(value):
    """Each name the Mitigator suggested, as a context holds them."""
    if isinstance(value, dict):
        for item in value.get(SUGGESTIONS) or []:
            if isinstance(item, dict) and isinstance(item.get("label"), str):
                yield item["label"]


def _ends(value, at):
    """Whether a name that ends at ``at`` ends where a listed name can."""
    return at == len(value) or value.startswith((SEPARATOR, "\n"), at)


def _line_end(value, start):
    """Where the drafted line that starts at ``start`` ends.

    Where the Mitigator drafted a line after it, at that line: everything
    between is the names it listed, whatever they hold. Otherwise after each
    name the line lists: the longest known name that ends where a listed name
    can, or, for a name Keen does not know, the next separator or line break,
    or the end of the text."""
    at = start + len(PREFIX)
    after = [i for i in (value.find(line, at) for line in DRAFTED_AFTER) if i >= 0]
    if after:
        return min(after)
    for _ in range(64):
        known = next(
            (
                name
                for name in LABELS
                if value.startswith(name, at) and _ends(value, at + len(name))
            ),
            None,
        )
        if known:
            at += len(known)
        else:
            ends = [
                i for i in (value.find(SEPARATOR, at), value.find("\n", at)) if i >= 0
            ]
            at = min(ends) if ends else len(value)
        if not value.startswith(SEPARATOR, at):
            break
        at += len(SEPARATOR)
    return at


def _drafted_line(value):
    """Where the drafted line starts in ``value``, or -1. The Mitigator always
    wrote HEADER, a "Dominant risk weighting:" line, perhaps a "Detected
    PESTLE(E) types:" line, and then this line; a line of a person's own that
    begins the same way, anywhere else, is theirs."""
    lines = value.split("\n")
    if HEADER not in lines:
        return -1
    at = lines.index(HEADER)
    offset = sum(len(line) + 1 for line in lines[: at + 1])
    for line in lines[at + 1 :]:
        if line.startswith(PREFIX[1:]):
            return offset - 1
        if not line.startswith(DRAFTED_BEFORE):
            return -1
        offset += len(line) + 1
    return -1


def _text(value):
    """``value`` without the drafted line, where Keen drafted it."""
    if not isinstance(value, str):
        return value
    start = _drafted_line(value)
    if start < 0:
        return value
    return value[:start] + value[_line_end(value, start) :]


def _context(value):
    if isinstance(value, dict) and SUGGESTIONS in value:
        return {key: kept for key, kept in value.items() if key != SUGGESTIONS}
    return value


def _state(state, field):
    if not isinstance(state, dict):
        return state
    kept = dict(state)
    if field in kept:
        kept[field] = _text(kept[field])
    if "mitigator_context" in kept:
        kept["mitigator_context"] = _context(kept["mitigator_context"])
    return kept


def _changes(changes, field):
    kept = []
    for change in changes:
        if change.get("field") == field:
            clean = _text
        elif change.get("field") == "mitigator_context":
            clean = _context
        else:
            kept.append(change)
            continue
        change = {
            **change,
            "before": clean(change.get("before")),
            "after": clean(change.get("after")),
        }
        if change["before"] != change["after"]:
            kept.append(change)
    return kept


def _labels(conn, entries):
    names = set(
        conn.execute(
            sa.text(
                "SELECT name FROM isms_people UNION SELECT name FROM isms_vendors"
                " UNION SELECT name FROM risk_assets"
            )
        ).scalars()
    )
    for (context,) in conn.execute(
        sa.text("SELECT mitigator_context FROM risks WHERE mitigator_context ? :key"),
        {"key": SUGGESTIONS},
    ):
        names.update(_names(context))
    for _, _, before, after, changes in entries:
        for state in (before, after):
            if isinstance(state, dict):
                names.update(_names(state.get("mitigator_context")))
        for change in changes if isinstance(changes, list) else []:
            if isinstance(change, dict) and change.get("field") == "mitigator_context":
                names.update(_names(change.get("before")))
                names.update(_names(change.get("after")))
    # Names records had before they were renamed or deleted: as their own
    # history kept them, and as the records they affected kept them.
    for entity_type, before, after, changes in conn.execute(
        sa.text(
            "SELECT entity_type, before_state, after_state, changes"
            " FROM entity_changelogs WHERE entity_type IN"
            " ('isms_person', 'isms_vendor', 'isms_asset', 'risk', 'pestle_item')"
        )
    ):
        field = "affected" if entity_type in TEXTS else "name"
        values = [
            state.get(field) for state in (before, after) if isinstance(state, dict)
        ]
        for change in changes if isinstance(changes, list) else []:
            if isinstance(change, dict) and change.get("field") == field:
                values += [change.get("before"), change.get("after")]
        for value in values:
            for name in value if isinstance(value, list) else [value]:
                if not isinstance(name, str):
                    continue
                if field == "affected":
                    suffix = next((s for s in KIND_SUFFIXES if name.endswith(s)), "")
                    name = name[: len(name) - len(suffix)]
                names.add(name)
    # A drafted note was saved from a text box, which turns each carriage
    # return into a line feed, and trimmed: each name is also known so.
    for name in list(names):
        fed = name.replace("\r\n", "\n").replace("\r", "\n")
        names.update({fed, fed.strip(), fed.strip().strip("\ufeff").strip()})
    # Longest first, so a name that begins another is not taken for it.
    LABELS[:] = sorted((name for name in names if name), key=len, reverse=True)


def upgrade():
    conn = op.get_bind()
    entries = conn.execute(
        sa.text(
            "SELECT id, entity_type, before_state, after_state, changes"
            " FROM entity_changelogs WHERE entity_type IN ('risk', 'pestle_item')"
            " AND (changes::text LIKE :line OR changes::text LIKE :key"
            " OR before_state::text LIKE :line OR before_state::text LIKE :key"
            " OR after_state::text LIKE :line OR after_state::text LIKE :key)"
        ),
        {"line": "%Possibly affected: %", "key": f"%{SUGGESTIONS}%"},
    ).all()
    _labels(conn, entries)
    conn.execute(
        sa.text(
            "UPDATE risks SET mitigator_context = mitigator_context - :key"
            " WHERE mitigator_context ? :key"
        ),
        {"key": SUGGESTIONS},
    )
    for table, column in (("risks", "note"), ("pestle_items", "rationale")):
        rows = conn.execute(
            sa.text(
                f"SELECT id, {column} FROM {table}"  # noqa: S608 - fixed names
                f" WHERE {column} LIKE :header"
            ),
            {"header": f"%{HEADER}%"},
        ).all()
        for ident, value in rows:
            if _text(value) != value:
                conn.execute(
                    sa.text(
                        f"UPDATE {table} SET {column} = :value"  # noqa: S608
                        " WHERE id = :id"
                    ),
                    {"id": ident, "value": _text(value)},
                )
    for ident, entity_type, before, after, changes in entries:
        field = TEXTS[entity_type]
        conn.execute(
            sa.text(
                "UPDATE entity_changelogs SET before_state = CAST(:before AS jsonb),"
                " after_state = CAST(:after AS jsonb), changes = CAST(:changes AS jsonb)"
                " WHERE id = :id"
            ),
            {
                "id": ident,
                "before": json.dumps(_state(before, field)),
                "after": json.dumps(_state(after, field)),
                "changes": json.dumps(
                    _changes(changes if isinstance(changes, list) else [], field)
                ),
            },
        )


def downgrade():
    """The copies are not restored."""
