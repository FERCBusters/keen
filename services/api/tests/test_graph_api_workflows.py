"""Relationship graphs through the assembled application.

Each graph is checked for its permission rule, distinct-event counting,
date/source filters, crosswalk inheritance and the diary visibility rule.
"""

import uuid
from datetime import datetime
from types import SimpleNamespace

import pytest
from app.core.config import settings
from app.db.models import (
    ControlClauseLink,
    ControlItem,
    CrossFrameworkControlLink,
    Event,
    Framework,
    FrameworkClause,
    ManagedConfiguration,
    Mapping,
    PestleControlRelevance,
    PestleItem,
    PestleRelevanceLevel,
    Risk,
    RiskAsset,
    RiskAssetSubcategory,
    RiskCategory,
    RiskControlLink,
)

# Imported fixture: the assembled application with an in-memory session store.
from tests.test_assembled_authority_regressions import keen  # noqa: F401

HOSTILE = '<img src=x onerror="alert(1)">'


def _event(db, source, *controls, when=datetime(2026, 3, 1, 12, 0), **kw):
    row = Event(
        source=source,
        system=kw.pop("system", "ci"),
        action="deploy",
        outcome="success",
        severity=2,
        summary=kw.pop("summary", "Deploy"),
        timestamp=when,
        external_id=uuid.uuid4().hex,
        raw_pointer={},
        normalized_payload={},
        **kw,
    )
    db.add(row)
    db.flush()
    for control in controls:
        db.add(Mapping(event_id=row.id, control_item_id=control.id, method="rule"))
    db.flush()
    return row


@pytest.fixture
def graph(keen, monkeypatch):  # noqa: F811 - fixture imported above
    from app.core import source_meta

    monkeypatch.setattr(settings, "aggregate_cache_ttl_seconds", 0)
    monkeypatch.setattr(settings, "enabled_frameworks", "")
    # Configured source labels come from the operational configuration store.
    monkeypatch.setattr(
        source_meta,
        "_configured_source_meta",
        lambda _bucket: {"jenkins": {"label": "Jenkins CI", "color": "#336699"}},
    )
    db = keen.db
    db.add_all([Framework(slug="A"), Framework(slug="B")])
    db.flush()
    logging = ControlItem(
        framework_slug="A",
        ref="A.1",
        type="annex_control",
        title="Logging",
        meta={"upstream_url": "https://controls.example/A.1"},
    )
    change = ControlItem(
        framework_slug="A", ref="A.2", type="annex_control", title=HOSTILE
    )
    inherited = ControlItem(
        framework_slug="B", ref="B.1", type="annex_control", title="Monitoring"
    )
    db.add_all([logging, change, inherited])
    db.flush()
    db.add(
        CrossFrameworkControlLink(
            source_control_id=logging.id, target_control_id=inherited.id
        )
    )
    context = FrameworkClause(framework_slug="A", ref="4.1", title="Context")
    planning = FrameworkClause(framework_slug="A", ref="5.1", title="Leadership")
    db.add_all([context, planning])
    db.flush()
    db.add_all(
        [
            ControlClauseLink(
                control_item_id=logging.id,
                clause_id=context.id,
                applicability="applicable",
            ),
            ControlClauseLink(
                control_item_id=change.id,
                clause_id=context.id,
                applicability="partially_applicable",
            ),
            ControlClauseLink(
                control_item_id=change.id,
                clause_id=planning.id,
                applicability="applicable",
            ),
        ]
    )
    # e1 maps to both controls, so counts must not double-count it.
    _event(db, "jenkins", logging, change)
    _event(db, "jenkins", logging)
    _event(db, "github", change)
    _event(db, "diary", logging, summary="Private reflection")
    _event(db, "jenkins", logging, when=datetime(2025, 6, 1))
    _event(db, "jenkins")  # unmapped evidence is not part of any graph
    db.commit()
    return SimpleNamespace(
        keen=keen,
        db=db,
        logging=logging,
        change=change,
        inherited=inherited,
        context=context,
        planning=planning,
    )


def _nodes(payload):
    return {node["id"]: node for node in payload["nodes"]}


def _links(payload):
    return {
        (link["source"], link["target"]): link["value"] for link in payload["links"]
    }


def test_graphs_follow_their_permission_rules(graph):
    app = graph.keen
    anonymous = app.client()
    nobody = app.client(app.user())
    paths = {
        "/v1/graph/control_source": "events.read",
        "/v1/graph/clause_source": "events.read",
        "/v1/graph/risk_control": "risk.read",
    }
    for path, code in paths.items():
        refused = anonymous.get(path)
        assert (refused.status_code, refused.json()) == (
            401,
            {"detail": "Not authenticated"},
        )
        response = nobody.get(path, params={"framework": "A"})
        assert response.status_code == 403, path
        assert response.json()["detail"] == f"{code} permission required"
        allowed = app.client(app.user(code))
        assert allowed.get(path, params={"framework": "A"}).status_code == 200
    # The clause/control catalogue relationship is visible to any signed-in user.
    refused = anonymous.get("/v1/graph/clause_control")
    assert (refused.status_code, refused.json()) == (
        401,
        {"detail": "Not authenticated"},
    )
    assert (
        nobody.get("/v1/graph/clause_control", params={"framework": "A"}).status_code
        == 200
    )
    manager = app.client(app.user("risk.manage"))
    answer = manager.get("/v1/graph/risk_control", params={"framework": "A"})
    assert (answer.status_code, answer.json()) == (
        200,
        {
            "nodes": [],
            "links": [],
            "graph_kind": "risk_control_relationship",
            "includes_pestle_items": True,
        },
    )


def test_source_control_graph_counts_distinct_events(graph):
    client = graph.keen.client(graph.keen.user("events.read"))
    payload = client.get("/v1/graph/control_source", params={"framework": "A"}).json()
    assert payload["graph_kind"] == "source_control_events"
    nodes = _nodes(payload)
    logging = f"control:{graph.logging.id}"
    change = f"control:{graph.change.id}"
    assert {key: node["mapped_events"] for key, node in nodes.items()} == {
        "source:jenkins": 3,
        "source:github": 1,
        "source:diary": 1,
        logging: 4,
        change: 2,
    }
    assert _links(payload) == {
        ("source:jenkins", logging): 3,
        ("source:jenkins", change): 1,
        ("source:github", change): 1,
        ("source:diary", logging): 1,
    }
    assert nodes[logging]["upstream_url"] == "https://controls.example/A.1"
    assert nodes[change]["title"] == HOSTILE and nodes[change]["upstream_url"] is None
    assert nodes["source:jenkins"]["node_kind"] == "source"
    assert nodes["source:jenkins"]["label"] == "Jenkins CI"
    assert nodes["source:jenkins"]["color"] == "#336699"

    recent = client.get(
        "/v1/graph/control_source",
        params={"framework": "A", "start_date": "2026-01-01", "end_date": "2026-03-01"},
    ).json()
    assert _nodes(recent)["source:jenkins"]["mapped_events"] == 2
    assert _nodes(recent)[logging]["mapped_events"] == 3
    before = client.get(
        "/v1/graph/control_source",
        params={"framework": "A", "end_date": "2026-02-28"},
    ).json()
    assert _links(before) == {("source:jenkins", logging): 1}
    github = client.get(
        "/v1/graph/control_source", params={"framework": "A", "source": "github"}
    ).json()
    assert _links(github) == {("source:github", change): 1}
    # The graph follows the Events page filters: several sources, a control,
    # search text and a text condition.
    two = client.get(
        "/v1/graph/control_source", params={"framework": "A", "source": "github,diary"}
    ).json()
    assert _links(two) == {("source:github", change): 1, ("source:diary", logging): 1}
    scoped = client.get(
        "/v1/graph/control_source",
        params={
            "framework": "A",
            "control": "A.2",
            "f": "summary:not_contains:private",
        },
    ).json()
    assert _links(scoped) == {
        ("source:jenkins", logging): 1,
        ("source:jenkins", change): 1,
        ("source:github", change): 1,
    }
    assert _nodes(scoped)["source:jenkins"]["mapped_events"] == 1
    reflective = client.get(
        "/v1/graph/control_source", params={"framework": "A", "q": "reflection"}
    ).json()
    assert _links(reflective) == {("source:diary", logging): 1}
    refused = client.get(
        "/v1/graph/control_source", params={"framework": "A", "f": "actor:near:x"}
    )
    assert refused.status_code == 400
    answer = client.get("/v1/graph/control_source", params={"start_date": "not-a-date"})
    assert (answer.status_code, answer.json()) == (
        422,
        {
            "detail": [
                {
                    "type": "date_from_datetime_parsing",
                    "loc": ["query", "start_date"],
                    "msg": "Input should be a valid date or datetime, invalid character in year",
                }
            ]
        },
    )


def test_a_breakdown_splits_each_source_into_its_sub_elements(graph):
    """One RSS connection with several feeds is one source; a breakdown by
    system shows the feeds, by connection the named connections."""

    db = graph.db
    _event(db, "rss", graph.logging, system="NVD", connection_name="Security feeds")
    _event(db, "rss", graph.logging, system="NVD", connection_name="Security feeds")
    _event(db, "rss", graph.change, system="CISA", connection_name="Security feeds")
    _event(db, "rss", graph.change, system=None, connection_name=None)
    db.commit()
    client = graph.keen.client(graph.keen.user("events.read"))
    logging = f"control:{graph.logging.id}"
    change = f"control:{graph.change.id}"

    plain = client.get(
        "/v1/graph/control_source", params={"framework": "A", "source": "rss"}
    ).json()
    assert _nodes(plain)["source:rss"]["mapped_events"] == 4
    assert "breakdown" not in _nodes(plain)["source:rss"]

    by_system = client.get(
        "/v1/graph/control_source",
        params={"framework": "A", "source": "rss", "breakdown": "system"},
    ).json()
    nodes = _nodes(by_system)
    assert _links(by_system) == {
        ("source:rss|system:NVD", logging): 2,
        ("source:rss|system:CISA", change): 1,
        ("source:rss|system:", change): 1,
    }
    nvd = nodes["source:rss|system:NVD"]
    assert (nvd["source"], nvd["label"], nvd["mapped_events"]) == (
        "rss",
        "RSS · NVD",
        2,
    )
    assert nvd["breakdown"] == {"field": "system", "value": "NVD"}
    # Each sub-element names the Events text filter that selects its events;
    # an empty field is the events whose field is not recorded.
    assert nvd["events_filter"] == "system:equals:NVD"
    blank = nodes["source:rss|system:"]
    assert blank["label"] == "RSS · Not recorded"
    assert blank["events_filter"] == "system:not_regex:."
    assert nodes[logging]["mapped_events"] == 2 and nodes[change]["mapped_events"] == 2

    by_connection = client.get(
        "/v1/graph/control_source",
        params={"framework": "A", "source": "rss", "breakdown": "Connection"},
    ).json()
    assert {
        n["id"]: n["mapped_events"]
        for n in by_connection["nodes"]
        if n["type"] == "source"
    } == {
        "source:rss|connection:Security feeds": 3,
        "source:rss|connection:": 1,
    }
    assert (
        _nodes(by_connection)["source:rss|connection:Security feeds"]["events_filter"]
        == "connection:equals:Security feeds"
    )

    # The source × clause graph takes the same breakdown.
    clauses = client.get(
        "/v1/graph/clause_source",
        params={"framework": "A", "source": "rss", "breakdown": "system"},
    ).json()
    assert {
        (s, t): v
        for (s, t), v in _links(clauses).items()
        if s == "source:rss|system:NVD"
    } == {("source:rss|system:NVD", f"clause:{graph.context.id}"): 2}

    # Only the listed event fields split a source; a column name is refused.
    for path in ("/v1/graph/control_source", "/v1/graph/clause_source"):
        refused = client.get(path, params={"framework": "A", "breakdown": "summary"})
        assert refused.status_code == 400
        assert refused.json()["detail"] == (
            "A source breakdown is one of connection, system, actor, action, outcome"
        )
    # Sub-element text filters are accepted by the Events page.
    events = client.get(
        "/v1/events",
        params={"framework": "A", "source": "rss", "f": "system:equals:NVD"},
    )
    assert events.status_code == 200 and events.json()["total"] == 2
    blank_events = client.get(
        "/v1/events",
        params={"framework": "A", "source": "rss", "f": "system:not_regex:."},
    )
    assert blank_events.status_code == 200 and blank_events.json()["total"] == 1


def test_source_control_graph_includes_crosswalk_evidence(graph):
    client = graph.keen.client(graph.keen.user("events.read"))
    payload = client.get("/v1/graph/control_source", params={"framework": "B"}).json()
    inherited = f"control:{graph.inherited.id}"
    # B.1 inherits the four events mapped to A.1 through the explicit crosswalk.
    assert _links(payload) == {
        ("source:jenkins", inherited): 3,
        ("source:diary", inherited): 1,
    }
    assert _nodes(payload)[inherited]["mapped_events"] == 4

    # A crosswalk from a framework the organisation has disabled adds nothing.
    graph.db.add(
        ManagedConfiguration(
            name="organisation-frameworks",
            version=1,
            document={"enabled": ["B"], "default": "B"},
        )
    )
    graph.db.commit()
    disabled = client.get("/v1/graph/control_source", params={"framework": "B"}).json()
    assert disabled["links"] == [] and disabled["nodes"] == []


def test_evidence_reaching_a_control_twice_counts_once(graph):
    # Mapped to B.1 itself and to A.1, whose evidence B.1 inherits.
    _event(graph.db, "jenkins", graph.logging, graph.inherited)
    graph.db.commit()
    client = graph.keen.client(graph.keen.user("events.read"))
    payload = client.get("/v1/graph/control_source", params={"framework": "B"}).json()
    inherited = f"control:{graph.inherited.id}"
    assert _links(payload) == {
        ("source:jenkins", inherited): 4,
        ("source:diary", inherited): 1,
    }
    nodes = _nodes(payload)
    assert nodes[inherited]["mapped_events"] == 5
    assert nodes["source:jenkins"]["mapped_events"] == 4


def test_source_colours_follow_the_viewers_preferences(graph):
    user = graph.keen.user("events.read")
    user.pref_source_colors = {"jenkins": "#123456", "github": "not-a-colour"}
    graph.db.commit()
    payload = (
        graph.keen.client(user)
        .get("/v1/graph/control_source", params={"framework": "A"})
        .json()
    )
    nodes = _nodes(payload)
    assert nodes["source:jenkins"]["color"] == "#123456"
    default = graph.keen.client(graph.keen.user("events.read"))
    defaults = _nodes(
        default.get("/v1/graph/control_source", params={"framework": "A"}).json()
    )
    assert nodes["source:github"]["color"] == defaults["source:github"]["color"]
    assert defaults["source:jenkins"]["color"] != "#123456"


def test_source_clause_graph_fans_events_out_through_clause_links(graph):
    client = graph.keen.client(graph.keen.user("events.read"))
    payload = client.get("/v1/graph/clause_source", params={"framework": "A"}).json()
    assert payload["graph_kind"] == "source_clause_events"
    context = f"clause:{graph.context.id}"
    planning = f"clause:{graph.planning.id}"
    assert _links(payload) == {
        ("source:jenkins", context): 3,
        ("source:jenkins", planning): 1,
        ("source:github", context): 1,
        ("source:github", planning): 1,
        ("source:diary", context): 1,
    }
    nodes = _nodes(payload)
    assert nodes[context]["mapped_events"] == 5
    assert nodes[planning]["mapped_events"] == 2
    assert nodes["source:jenkins"]["mapped_events"] == 3
    assert nodes[context]["node_kind"] == "clause"
    assert nodes[context]["color"] == nodes[context]["color"].lower()

    recent = client.get(
        "/v1/graph/clause_source",
        params={"framework": "A", "start_date": "2026-01-01"},
    ).json()
    assert _links(recent)[("source:jenkins", context)] == 2
    # Framework B has no clauses, so no clause evidence is drawn.
    assert client.get("/v1/graph/clause_source", params={"framework": "B"}).json() == {
        "nodes": [],
        "links": [],
        "graph_kind": "source_clause_events",
    }


def test_clause_control_graph_counts_relationships(graph):
    client = graph.keen.client(graph.keen.user())
    payload = client.get("/v1/graph/clause_control", params={"framework": "A"}).json()
    assert payload["graph_kind"] == "clause_control_relationship"
    nodes = _nodes(payload)
    context = f"clause:{graph.context.id}"
    planning = f"clause:{graph.planning.id}"
    logging = f"control:{graph.logging.id}"
    change = f"control:{graph.change.id}"
    assert {key: node["link_count"] for key, node in nodes.items()} == {
        context: 2,
        planning: 1,
        logging: 1,
        change: 2,
    }
    applicability = {
        (link["source"], link["target"]): link["applicability"]
        for link in payload["links"]
    }
    assert applicability == {
        (context, logging): "applicable",
        (context, change): "partially_applicable",
        (planning, change): "applicable",
    }
    assert nodes[change]["title"] == HOSTILE
    assert nodes[logging]["upstream_url"] == "https://controls.example/A.1"
    assert (
        client.get("/v1/graph/clause_control", params={"framework": "B"}).json()[
            "nodes"
        ]
        == []
    )


def test_risk_control_graph_weights_links_by_risk_score(graph):
    db = graph.db
    category = RiskCategory(name="Data")
    db.add(category)
    db.flush()
    subcategory = RiskAssetSubcategory(category_id=category.id, name="Databases")
    db.add(subcategory)
    db.flush()
    asset = RiskAsset(
        name="Payroll", category_id=category.id, subcategory_id=subcategory.id
    )
    db.add(asset)
    db.flush()
    severe = Risk(
        asset_id=asset.id,
        risk_types=["Confidentiality"],
        threat_summary=f"  {HOSTILE}  ",
        risk_score=20,
        residual_risk_score=4,
    )
    unrated = Risk(asset_id=asset.id, risk_types=["Integrity"], risk_score=0)
    unlinked = Risk(asset_id=asset.id, risk_types=["Availability"], risk_score=9)
    db.add_all([severe, unrated, unlinked])
    db.flush()
    db.add_all(
        [
            RiskControlLink(
                risk_id=severe.id, framework_slug="A", control_item_id=graph.logging.id
            ),
            RiskControlLink(
                risk_id=severe.id, framework_slug="A", control_item_id=graph.change.id
            ),
            RiskControlLink(
                risk_id=unrated.id, framework_slug="A", control_item_id=graph.change.id
            ),
            RiskControlLink(
                risk_id=unlinked.id,
                framework_slug="B",
                control_item_id=graph.inherited.id,
            ),
        ]
    )
    db.commit()

    client = graph.keen.client(graph.keen.user("risk.read"))
    payload = client.get("/v1/graph/risk_control", params={"framework": "A"}).json()
    assert payload["graph_kind"] == "risk_control_relationship"
    nodes = _nodes(payload)
    severe_id = f"risk:{severe.id}"
    unrated_id = f"risk:{unrated.id}"
    logging = f"control:{graph.logging.id}"
    change = f"control:{graph.change.id}"
    assert set(nodes) == {severe_id, unrated_id, logging, change}
    assert nodes[severe_id]["label"] == f"Payroll - {HOSTILE}"
    assert nodes[unrated_id]["label"] == "Payroll"
    assert (
        nodes[severe_id]["risk_score"],
        nodes[severe_id]["residual_risk_score"],
    ) == (20, 4)
    assert nodes[severe_id]["category"] == "Data"
    assert (nodes[severe_id]["method"], nodes[severe_id]["risk_types"]) == (
        "cia",
        ["Confidentiality"],
    )
    assert nodes[severe_id]["subcategory"] == "Databases"
    assert (nodes[severe_id]["link_count"], nodes[change]["link_count"]) == (2, 2)
    assert nodes[severe_id]["color"] == nodes[severe_id]["color"].lower()
    # Edges carry the risk score; unrated risks still draw with weight one.
    assert _links(payload) == {
        (severe_id, logging): 20,
        (severe_id, change): 20,
        (unrated_id, change): 1,
    }
    other = client.get("/v1/graph/risk_control", params={"framework": "B"}).json()
    assert set(_nodes(other)) == {
        f"risk:{unlinked.id}",
        f"control:{graph.inherited.id}",
    }


def test_risk_control_graph_draws_every_kind_of_risk(graph):
    """Simple risks, CIA risks and PESTLE(E) items share the graph, each named."""
    from app.services.pestle import _relevance_levels

    db = graph.db
    category = RiskCategory(name="Data")
    db.add(category)
    db.flush()
    subcategory = RiskAssetSubcategory(category_id=category.id, name="Databases")
    db.add(subcategory)
    db.flush()
    asset = RiskAsset(
        name="Payroll", category_id=category.id, subcategory_id=subcategory.id
    )
    db.add(asset)
    db.flush()
    simple = Risk(asset_id=asset.id, risk_types=[], risk_score=6)
    cia = Risk(asset_id=asset.id, risk_types=["Integrity"], risk_score=12)
    db.add_all([simple, cia])
    db.flush()
    level = {row.code: row for row in _relevance_levels(db)}
    assert set(level) == {"na", "high", "medium", "low"}
    assert db.query(PestleRelevanceLevel).count() == 4
    factor = PestleItem(
        framework_slug="A",
        type="Legal",
        lens="External",
        item=HOSTILE,
        overall_relevance_id=level["high"].id,
    )
    unrated = PestleItem(
        framework_slug="A",
        type="Social",
        lens="Internal",
        item="Rated N/A for its only control",
        overall_relevance_id=level["low"].id,
    )
    elsewhere = PestleItem(
        framework_slug="B",
        type="Legal",
        lens="External",
        item="Another framework's factor",
        overall_relevance_id=level["high"].id,
    )
    db.add_all([factor, unrated, elsewhere])
    db.flush()
    db.add_all(
        [
            RiskControlLink(
                risk_id=simple.id, framework_slug="A", control_item_id=graph.logging.id
            ),
            RiskControlLink(
                risk_id=cia.id, framework_slug="A", control_item_id=graph.logging.id
            ),
            PestleControlRelevance(
                pestle_item_id=factor.id,
                control_item_id=graph.logging.id,
                relevance_id=level["medium"].id,
            ),
            PestleControlRelevance(
                pestle_item_id=factor.id,
                control_item_id=graph.change.id,
                relevance_id=level["high"].id,
            ),
            PestleControlRelevance(
                pestle_item_id=unrated.id,
                control_item_id=graph.change.id,
                relevance_id=level["na"].id,
            ),
            PestleControlRelevance(
                pestle_item_id=elsewhere.id,
                control_item_id=graph.inherited.id,
                relevance_id=level["high"].id,
            ),
        ]
    )
    db.commit()

    client = graph.keen.client(graph.keen.user("risk.read"))
    payload = client.get("/v1/graph/risk_control", params={"framework": "A"}).json()
    assert payload["includes_pestle_items"] is True
    nodes = _nodes(payload)
    factor_id = f"pestle:{factor.id}"
    logging = f"control:{graph.logging.id}"
    change = f"control:{graph.change.id}"
    assert {nid: node["method"] for nid, node in nodes.items() if "method" in node} == {
        f"risk:{simple.id}": "general",
        f"risk:{cia.id}": "cia",
        factor_id: "pestle",
    }
    # A factor is a node on the risk side, reached only through a control it
    # is rated above N/A for; one control is in the graph for the factor alone.
    assert set(nodes) == {
        f"risk:{simple.id}",
        f"risk:{cia.id}",
        factor_id,
        logging,
        change,
    }
    shown = nodes[factor_id]
    assert (shown["node_kind"], shown["label"], shown["pestle_item_id"]) == (
        "risk",
        HOSTILE,
        str(factor.id),
    )
    assert (shown["pestle_type"], shown["lens"], shown["link_count"]) == (
        "Legal",
        "External",
        2,
    )
    assert shown["overall_relevance"]["code"] == "high"
    assert (nodes[logging]["link_count"], nodes[change]["link_count"]) == (3, 1)
    # A factor's links carry its relevance to the control instead of a score.
    relevance = {
        link["target"]: link["relevance"]["code"]
        for link in payload["links"]
        if link["source"] == factor_id
    }
    assert relevance == {logging: "medium", change: "high"}
    assert all(
        "risk_score" not in link
        for link in payload["links"]
        if link["source"] == factor_id
    )

    # With PESTLE(E) switched off the graph holds register risks alone.
    db.add(ManagedConfiguration(name="features", version=1, document={"pestle": False}))
    db.commit()
    without = client.get("/v1/graph/risk_control", params={"framework": "A"}).json()
    assert without["includes_pestle_items"] is False
    assert set(_nodes(without)) == {f"risk:{simple.id}", f"risk:{cia.id}", logging}
