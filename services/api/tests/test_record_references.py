"""A record names another by reference, never by a copy of its text.

An answer that embeds each related record's own fields repeats that record's
text on every row that refers to it, and a changelog state that does so
stores the text again on every change. A cheap edit that adds a link then
costs every later reader, or every history entry, the related record's whole
text: the pattern behind several audit findings. Every answer and state
builder therefore names a related record through
``app.core.record_reference.reference``, which carries only short columns, or
through a builder made from it; this inventory refuses any other embedding
that has not been reviewed here.
"""

from __future__ import annotations

import ast
import datetime
import re
import textwrap
import uuid
from pathlib import PurePosixPath
from types import SimpleNamespace

import pytest
from app.core.record_reference import _short_column, reference
from app.db.models import Audit, ControlItem, IsmsDocument, User
from app.db.session import Base

from tests.source_tree import SOURCES, name_in

APP = SOURCES

# Functions that build an answer, a row or a stored state.
BUILDER = re.compile(
    r"^_?\w*_(out|summary|summaries|detail|view|state|option|snapshot|payload|history)$"
    r"|^(record_out|control_summary|clause_summary)$"
)
# Attribute names that hold prose, payloads or catalogue text in some table:
# every column a reference may not carry.
LONG = frozenset(
    attribute.key
    for mapper in Base.registry.mappers
    for attribute in mapper.column_attrs
    if not _short_column(mapper.class_, attribute.key)
)

# Builders that name a record by short fields without calling ``reference``
# (derived labels, defaults for a missing record, or text clipped short).
SMALL_BUILDERS = {
    "services/affected.py:person_option": "name and position",
    "services/affected.py:vendor_option": "name and a clipped line of description",
    "services/affected.py:asset_option": "name and category names",
    "services/affected.py:record_out": "one of the options above, with its page",
    "services/affected.py:affected_out": "one affected record, as record_out names it",
    "services/pestle.py:relevance_summary": "a relevance level's code and label",
    "services/risks.py:risk_owner_out": "the owner's name or role name",
    "services/isms/related_records.py:target_summary": (
        "kind, id, page and a title clipped to TITLE_CHARS"
    ),
}

# Embeddings of a related record's fuller output, each reviewed: the related
# record appears once in the answer (not once per row that refers to it), or
# the answer is that record's own page, or the rows are the answer's primary
# records rather than records they refer to.
REVIEWED_EMBEDS = {
    "services/assurance.py:_person_out -> _assurance_out": (
        "a person's own assurances, owned by that person"
    ),
    "services/audits/queries.py:split -> coverage_item_out": (
        "an audit scope's own controls, clauses and documents, each once"
    ),
    "services/anomalies/records.py:summary -> _member_out": (
        "an anomaly's own sources, short columns and counts"
    ),
    "services/chat/store.py:_view -> _message_out": "a conversation's own messages",
    "services/chat/store.py:_view -> _upload_out": "a conversation's own uploads",
    "services/isms/overview.py:isms_summary -> _objective_out": "section rows",
    "services/isms/overview.py:isms_summary -> _document_out": "section rows",
    "services/isms/overview.py:isms_summary -> _entity_out": "section rows",
    "services/isms/serializers.py:asset_list_out -> _asset_out": (
        "the assets listed are the answer's own rows"
    ),
    "services/isms/overview.py:isms_summary -> _access_control_matrix_out": (
        "section rows"
    ),
    "services/isms/overview.py:isms_summary -> _effectiveness_measure_out": (
        "section rows"
    ),
    "services/isms/overview.py:isms_summary -> _meeting_out": "section rows",
    "services/isms/assets.py:locations_out -> _location_out": (
        "the locations listed are the answer's own rows"
    ),
    "services/isms/licenses.py:licenses_out -> _license_out": (
        "the licences listed are the answer's own rows"
    ),
    "services/isms/serializers.py:_effectiveness_measure_out -> _metric_entry_out": (
        "a measure's own latest results, without their submitted payloads"
    ),
    "services/pestle.py:_factors_out -> _item_out": (
        "each item rated against a clause or control once, as its page shows it"
    ),
    "services/entity_changelog.py:control_changelog_state -> control_summary": (
        "the control's own state"
    ),
    "services/isms/effectiveness.py:_metric_entry_detail_out -> "
    "_effectiveness_measure_out": "an entry's own page names its measure once",
    "mosp/services/features.py:state -> compile_state": "feature switches, not a record",
    "mosp/services/features.py:update -> compile_state": "feature switches, not a record",
    "services/isms/metric_values.py:_apply_effectiveness_measure_payload -> "
    "_metric_key_from_payload": "reads a request, not a record",
    "services/isms/metric_values.py:_validate_effectiveness_measure_payload -> "
    "_metric_key_from_payload": "reads a request, not a record",
    "services/quizzes/authoring.py:quiz_out -> question_out": "a quiz's own questions",
    "services/quizzes/authoring.py:quiz_out -> round_out": "a quiz's own rounds",
    "services/quizzes/results.py:quiz_attempt_detail -> attempt_view": (
        "the attempt's own round, on the attempt's page"
    ),
    "services/risks.py:insert_risk -> risk_changelog_state": "the risk's own state",
}


# Prose read through a related record, each reviewed: shown once per answer,
# clipped, or not a record's prose at all.
REVIEWED_PROSE = {
    "services/audits/samples.py:audit_sample_entity_reference: measure.summary": (
        "a sampled entry's measure, clipped to 160 characters"
    ),
    "services/comments/targets.py:_metric_names: measure.summary": (
        "a metric entry's measure, once as a thread starts, clipped to 512 characters"
    ),
    "services/audits/serializers.py:evidence_dict: ev.summary": (
        "each audit evidence row's own event"
    ),
    "services/graph.py:_load: item.item": "a PESTLE(E) node's label, once per node",
    "services/graph.py:graph_risk_control: item.item": (
        "a PESTLE(E) node's label, once per node"
    ),
    "services/mcp_oauth.py:authorization_code: grant.scopes": "a grant's scopes",
    "services/mcp_oauth.py:exchange_code: row.grant.scopes": "a grant's scopes",
    "services/mcp_oauth.py:grants_for: grant.client.info": (
        "a connection's client details, once per connection"
    ),
    "services/mfa_management.py:start_totp: qrcode.image.svg": "a QR code image",
    "mosp/services/features.py:enabled: self.catalogue.keys": (
        "the feature keys the application declares"
    ),
}

# The helpers that answer a control's catalogue text (justification,
# exclusion reason, guidance link), and each function that uses them, reviewed:
# the control's own answers and state, and lists of controls themselves, where
# each control appears once. Anywhere else a control is named by
# control_reference.
CATALOGUE_TEXT = frozenset(
    {
        "control_summary",
        "control_justification",
        "control_exclusion_reason",
        "control_upstream_url",
    }
)
CATALOGUE_TEXT_USES = {
    "services/clauses.py:clause_controls: control_exclusion_reason": (
        "the clause's own controls tab, each control once"
    ),
    "services/clauses.py:clause_controls: control_justification": (
        "the clause's own controls tab, each control once"
    ),
    "services/clauses.py:clause_controls: control_upstream_url": (
        "the clause's own controls tab, each control once"
    ),
    "services/clauses.py:clause_with_evidence: control_upstream_url": (
        "the clause's own page"
    ),
    "services/controls.py:_clause_link_out: control_upstream_url": (
        "the control's own page"
    ),
    "services/controls.py:get_control: control_summary": ("the control's own page"),
    "services/controls.py:list_controls: control_summary": ("the controls list"),
    "services/entity_changelog.py:clause_changelog_state: control_upstream_url": (
        "the clause's own state"
    ),
    "services/entity_changelog.py:control_changelog_state: control_summary": (
        "the control's own state"
    ),
    "services/events.py:get_event: control_upstream_url": (
        "an event's mapped controls, each once"
    ),
    "services/frameworks.py:_node: control_exclusion_reason": (
        "the framework editor's own nodes"
    ),
    "services/frameworks.py:_node: control_justification": (
        "the framework editor's own nodes"
    ),
    "services/graph.py:_load: control_upstream_url": (
        "a graph's control nodes, each once"
    ),
    "services/graph.py:add_control: control_upstream_url": (
        "a graph's control nodes, each once"
    ),
    "services/graph.py:graph_clause_control: control_upstream_url": (
        "a graph's control nodes, each once"
    ),
    "services/graph.py:graph_control_source: control_upstream_url": (
        "a graph's control nodes, each once"
    ),
    "services/graph.py:graph_risk_control: control_upstream_url": (
        "a graph's control nodes, each once"
    ),
    "services/pestle.py:control_pestle_relevance: control_summary": (
        "the control's own PESTLE(E) tab"
    ),
    "services/risk_mitigator.py:_control_doc: control_justification": (
        "the text a control is matched on, not an answer"
    ),
    "services/risk_mitigator.py:_control_doc: control_upstream_url": (
        "the text a control is matched on, not an answer"
    ),
    "services/risks.py:control_risks: control_summary": ("the control's own risks tab"),
    "services/soa.py:statement_of_applicability: control_summary": (
        "the SoA's control rows"
    ),
    "services/stats.py:_controls_without_evidence: control_exclusion_reason": (
        "the controls list itself"
    ),
    "services/stats.py:_controls_without_evidence: control_justification": (
        "the controls list itself"
    ),
    "services/stats.py:_controls_without_evidence: control_upstream_url": (
        "the controls list itself"
    ),
    "services/stats.py:_item: control_exclusion_reason": (
        "the controls statistics rows, each control once"
    ),
    "services/stats.py:_item: control_justification": (
        "the controls statistics rows, each control once"
    ),
    "services/stats.py:_item: control_upstream_url": (
        "the controls statistics rows, each control once"
    ),
    "services/stats.py:_load: control_exclusion_reason": (
        "the controls statistics rows, each control once"
    ),
    "services/stats.py:_load: control_justification": (
        "the controls statistics rows, each control once"
    ),
    "services/stats.py:_load: control_upstream_url": (
        "the controls statistics rows, each control once"
    ),
    "services/stats.py:_stats_controls: control_exclusion_reason": (
        "the controls statistics rows, each control once"
    ),
    "services/stats.py:_stats_controls: control_justification": (
        "the controls statistics rows, each control once"
    ),
    "services/stats.py:_stats_controls: control_upstream_url": (
        "the controls statistics rows, each control once"
    ),
}


def _functions(tree: ast.AST):
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield node


def _callee(call: ast.Call) -> str | None:
    if isinstance(call.func, ast.Name):
        return call.func.id
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return None


def _returns(function: ast.FunctionDef | ast.AsyncFunctionDef):
    for node in ast.walk(function):
        if isinstance(node, ast.Return) and node.value is not None:
            yield node.value


def _aliases(function) -> set[str]:
    """Names assigned a record reached from another (``asset = risk.asset``)."""
    names = set()
    for node in ast.walk(function):
        if isinstance(node, (ast.Assign, ast.NamedExpr)) and isinstance(
            node.value, ast.Attribute
        ):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names |= {t.id for t in targets if isinstance(t, ast.Name)}
    return names


def _long_reads(node: ast.AST, aliases: frozenset[str] = frozenset()) -> list[str]:
    """Prose read through a related record: ``row.asset.description``, or
    ``asset.description`` where ``asset`` was read from another record (a
    table's ``.c`` columns in a query are not records)."""
    return [
        ast.unparse(n)
        for n in ast.walk(node)
        if isinstance(n, ast.Attribute)
        and n.attr in LONG
        and isinstance(n.ctx, ast.Load)
        and (
            (isinstance(n.value, ast.Attribute) and n.value.attr != "c")
            or (isinstance(n.value, ast.Name) and n.value.id in aliases)
        )
    ]


def _is_reference_builder(function, names: set[str]) -> bool:
    """A builder whose answers are made from ``reference`` (or other such
    builders) and carry no prose read through a related record."""
    values = list(_returns(function))
    calls = {_callee(c) for v in values for c in ast.walk(v) if isinstance(c, ast.Call)}
    prose = [
        n
        for v in values
        for n in ast.walk(v)
        if isinstance(n, ast.Attribute) and n.attr in LONG
    ]
    return (
        "reference" in calls
        and calls <= {"reference", "str", "getattr", *names}
        and not prose
    )


def _related(call: ast.Call, loop_targets: set[str]) -> bool:
    """Whether a call is given a record reached from another (``row.owner``,
    a loop over a record's links, ``x.parent if x else None``)."""
    for arg in call.args:
        if isinstance(arg, (ast.Attribute, ast.IfExp)):
            return True
        if isinstance(arg, ast.Name) and arg.id in loop_targets:
            return True
    return False


def _loop_targets(function) -> set[str]:
    """Names bound to records reached from others: loop targets, and names
    assigned a record's attribute (``asset = risk.asset``)."""
    names = set()
    for node in ast.walk(function):
        if isinstance(node, (ast.comprehension, ast.For)):
            names |= {n.id for n in ast.walk(node.target) if isinstance(n, ast.Name)}
        if isinstance(node, (ast.Assign, ast.NamedExpr)) and isinstance(
            node.value, (ast.Attribute, ast.IfExp)
        ):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names |= {t.id for t in targets if isinstance(t, ast.Name)}
    return names


def inventory(sources: dict[str, str]) -> tuple[set[str], set[str]]:
    """(embeddings of related records outside reference builders, prose read
    through a related record), across ``sources`` (path -> text)."""
    trees = {path: ast.parse(text) for path, text in sources.items()}
    # A name counts as a reference builder only if every function of that
    # name, in any module, is one: calls are matched by name.
    definitions: dict[str, list] = {}
    for tree in trees.values():
        for function in _functions(tree):
            definitions.setdefault(function.name, []).append(function)
    builders: set[str] = set()
    for _ in range(3):  # builders made from builders
        builders = {
            name
            for name, functions in definitions.items()
            if all(_is_reference_builder(f, builders) for f in functions)
        }
    small = {key.rsplit(":", 1)[1] for key in SMALL_BUILDERS}
    # Builders and every helper they call (by name), such as the helper that
    # lists a record's linked controls for its answer.
    calls: dict[str, set[str]] = {}
    for tree in trees.values():
        for function in _functions(tree):
            calls.setdefault(function.name, set()).update(
                _callee(c) or "" for c in ast.walk(function) if isinstance(c, ast.Call)
            )
    checked = {name for name in calls if BUILDER.match(name)}
    pending = list(checked)
    while pending:
        for callee in calls.get(pending.pop(), ()):
            if callee in calls and callee not in checked | builders | small:
                checked.add(callee)
                pending.append(callee)
    embeds, prose = set(), set()
    for path, tree in trees.items():
        for function in _functions(tree):
            if function.name not in checked:
                continue
            targets = _loop_targets(function)
            for call in ast.walk(function):
                if not isinstance(call, ast.Call):
                    continue
                name = _callee(call)
                if (
                    name
                    and name != function.name
                    and BUILDER.match(name)
                    and name not in builders | small
                    and _related(call, targets)
                ):
                    embeds.add(f"{path}:{function.name} -> {name}")
        # Prose read through a related record, in any function.
        for function in _functions(tree):
            for read in _long_reads(function, frozenset(_aliases(function))):
                prose.add(f"{path}:{function.name}: {read}")
    return embeds, prose


def _package_part(name: PurePosixPath) -> str:
    """The first directory of ``name`` within its package: ``services`` for
    ``services/features.py`` and ``mosp/services/features.py`` alike."""
    parts = name.parts[1:] if name.parts[0] == "mosp" else name.parts
    return parts[0]


def _app_sources() -> dict[str, str]:
    return {
        name.as_posix(): path.read_text()
        for path in sorted(APP.rglob("*.py"))
        if _package_part(name := name_in(path, APP)) in ("services", "api", "core")
    }


def test_every_related_record_is_named_by_reference_or_reviewed():
    embeds, prose = inventory(_app_sources())
    assert embeds == set(REVIEWED_EMBEDS)
    assert prose == set(REVIEWED_PROSE)


def catalogue_text_uses(sources: dict[str, str]) -> set[str]:
    """Where a control's catalogue text is answered: each use of the helpers
    that carry it, however imported (``as`` aliases, module attributes)."""
    uses = set()
    for path, text in sources.items():
        tree = ast.parse(text)
        names = {name: name for name in CATALOGUE_TEXT}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    if alias.name in CATALOGUE_TEXT:
                        names[alias.asname or alias.name] = alias.name
        for function in _functions(tree):
            for node in ast.walk(function):
                used = (
                    node.id
                    if isinstance(node, ast.Name)
                    else node.attr
                    if isinstance(node, ast.Attribute)
                    else None
                )
                if used in names and function.name not in CATALOGUE_TEXT:
                    uses.add(f"{path}:{function.name}: {names[used]}")
    return uses


def test_a_controls_catalogue_text_is_answered_only_where_reviewed():
    assert catalogue_text_uses(_app_sources()) == set(CATALOGUE_TEXT_USES)
    # An aliased import, a module attribute and the text re-added beside a
    # reference are all found.
    source = textwrap.dedent(
        """
        from app.services.control_refs import control_summary as _summary
        from app.core.references import control_justification as _why

        def _a_out(c):
            return _summary(c)

        def _b_out(c):
            return control_refs.control_summary(c)

        def _c_out(c):
            return {**control_reference(c), "justification": _why(c)}
        """
    )
    assert catalogue_text_uses({"services/example.py": source}) == {
        "services/example.py:_a_out: control_summary",
        "services/example.py:_b_out: control_summary",
        "services/example.py:_c_out: control_justification",
    }


def test_the_small_builders_still_exist():
    sources = _app_sources()
    for key in SMALL_BUILDERS:
        path, name = key.split(":")
        assert f"def {name}(" in sources[path], key


def test_the_inventory_finds_a_related_records_text_on_every_row():
    # The shapes behind the findings: a list row embedding a related record's
    # full output, and a state copying a related record's prose.
    source = textwrap.dedent(
        """
        def _licence_out(row):
            return {"id": str(row.id), "name": row.name, "description": row.description}

        def _asset_out(row):
            return {"id": str(row.id), "licence": _licence_out(row.licence)}

        def _risk_out(row):
            asset = row.asset
            return {"asset": _asset_out(asset)}

        def _linked(rows):
            return [_licence_out(r) for r in rows]

        def _entry_out(row):
            return {"licences": _linked(row.licences)}

        def chart(links):
            return [link.asset.description for link in links]

        def _named_out(row):
            return {"licence": _licence_ref(row.licence)}

        def _licence_ref(row):
            return reference(row, "name")

        def _document_summary(row):
            return {**reference(row, "title"), "description": row.description}

        def _meeting_out(row):
            return {"document": _document_summary(row.document)}

        def _owner_out(row):
            owner = row.owner
            return {"about": owner.notes}

        def _category_out(row):
            return reference(row, "name")

        def _vendor_out(row):
            return {"category": _category_out(row.category)}
        """
    )
    # Another module's function of the same name carries prose, and calls
    # are matched by name, so neither counts as a reference.
    other = textwrap.dedent(
        """
        def _category_out(row):
            return {"id": str(row.id), "description": row.description}
        """
    )
    embeds, prose = inventory(
        {"services/example.py": source, "services/other.py": other}
    )
    assert embeds == {
        "services/example.py:_asset_out -> _licence_out",
        "services/example.py:_risk_out -> _asset_out",
        "services/example.py:_linked -> _licence_out",
        "services/example.py:_meeting_out -> _document_summary",
        "services/example.py:_vendor_out -> _category_out",
    }
    assert prose == {
        "services/example.py:chart: link.asset.description",
        "services/example.py:_owner_out: owner.notes",
    }


def test_a_reference_carries_only_short_columns():
    control = ControlItem(
        id=uuid.uuid4(), framework_slug="A", type="control", ref="A.1", title="Access"
    )
    assert reference(control, "ref", "title", framework="framework_slug") == {
        "id": str(control.id),
        "ref": "A.1",
        "title": "Access",
        "framework": "A",
    }
    assert reference(None, "ref") is None
    # Dates and times are named as ISO text, as answers give them.
    audit = Audit(id=uuid.uuid4(), start_date=datetime.date(2026, 12, 4))
    assert reference(audit, "start_date")["start_date"] == "2026-12-04"
    document = IsmsDocument(id=uuid.uuid4(), title="Policy")
    with pytest.raises(TypeError, match="IsmsDocument.content_html"):
        reference(document, "content_html")
    with pytest.raises(TypeError, match="ControlItem.meta"):
        reference(control, "meta")
    # A name that is not a column (a relationship, a property) is refused too.
    user = User(id=uuid.uuid4(), username="ada")
    with pytest.raises(TypeError, match="User.roles"):
        reference(user, "roles")
    with pytest.raises(TypeError):
        reference(SimpleNamespace(id=1, name="x"), "name")
