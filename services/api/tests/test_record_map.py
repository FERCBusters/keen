"""The Map through the assembled application.

The graph is checked for what it relates, for showing each reader only the
records they can open, for following the features that are switched on, and
for the evidence it adds on request.
"""

import re
import uuid
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from app.core.config import settings
from app.db.models import (
    AffectedLink,
    Anomaly,
    AnomalyMember,
    Audit,
    AuditAttendee,
    AuditFinding,
    AuditScopedClause,
    AuditScopedControl,
    AuditScopedIsmsDocument,
    AuditSwotScope,
    BookStackSectionEvidence,
    ControlClauseLink,
    ControlItem,
    Event,
    Framework,
    FrameworkClause,
    Incident,
    IncidentClauseLink,
    IncidentControlLink,
    IncidentEvent,
    IncidentLink,
    IncidentPerson,
    IncidentStory,
    IsmsDocument,
    IsmsEffectivenessMeasure,
    IsmsEntityClauseLink,
    IsmsEntityControlLink,
    IsmsLegalItem,
    IsmsLegalItemLink,
    IsmsMeeting,
    IsmsMeetingAttendee,
    IsmsMeetingLink,
    IsmsMeetingPerson,
    IsmsObjective,
    IsmsOrgNode,
    IsmsPerson,
    IsmsPersonAsset,
    IsmsSwot,
    IsmsSwotLink,
    IsmsVendor,
    Mapping,
    PestleClauseRelevance,
    PestleControlRelevance,
    PestleItem,
    PestleRelevanceLevel,
    Quiz,
    QuizAudience,
    Risk,
    RiskAsset,
    RiskAssetSubcategory,
    RiskCategory,
    RiskClauseLink,
    RiskControlLink,
    Story,
    StoryClauseLink,
    StoryControlLink,
    StoryItem,
)
from mosp.services.errors import DomainError

from tests.test_assembled_authority_regressions import (
    keen,  # noqa: F401
    unsafe,
)

HOSTILE = '<img src=x onerror="alert(1)">'
EVERY_KIND = [
    "control",
    "clause",
    "risk",
    "pestle_item",
    "document",
    "objective",
    "asset",
    "person",
    "vendor",
    "swot",
    "legal_item",
    "effectiveness_measure",
    "meeting",
    "org_node",
    "story",
    "incident",
    "audit",
    "anomaly",
    "quiz",
    "source",
]
MAP_PAGE = Path(__file__).resolve().parents[3] / "services/ui/public/pages/map.js"


def _event(db, source, *controls):
    row = Event(
        source=source,
        system="ci",
        action="deploy",
        outcome="success",
        severity=2,
        summary="Deploy",
        timestamp=datetime(2026, 3, 1, 12, 0),
        external_id=uuid.uuid4().hex,
        raw_pointer={},
        normalized_payload={},
    )
    db.add(row)
    db.flush()
    for control in controls:
        db.add(Mapping(event_id=row.id, control_item_id=control.id, method="rule"))
    return row


@pytest.fixture
def world(keen, monkeypatch):  # noqa: F811 - fixture imported above
    """One record of every kind in framework A, related in every way."""
    monkeypatch.setattr(settings, "aggregate_cache_ttl_seconds", 0)
    monkeypatch.setattr(settings, "enabled_frameworks", "")
    db = keen.db
    owner = keen.user()
    db.add_all([Framework(slug="A"), Framework(slug="B")])
    db.flush()

    def add(row):
        db.add(row)
        db.flush()
        return row

    logging = add(
        ControlItem(framework_slug="A", ref="A.1", type="annex_control", title=HOSTILE)
    )
    change = add(
        ControlItem(framework_slug="A", ref="A.2", type="annex_control", title="Change")
    )
    unused = add(
        ControlItem(framework_slug="A", ref="A.3", type="annex_control", title="Unused")
    )
    elsewhere = add(
        ControlItem(framework_slug="B", ref="B.1", type="annex_control", title="Other")
    )
    context = add(FrameworkClause(framework_slug="A", ref="4.1", title="Context"))
    planning = add(FrameworkClause(framework_slug="A", ref="6.1", title="Planning"))
    lonely = add(FrameworkClause(framework_slug="A", ref="9.9", title="Lonely"))
    for control, clause in ((logging, context), (unused, lonely), (change, planning)):
        add(
            ControlClauseLink(
                control_item_id=control.id,
                clause_id=clause.id,
                applicability="applicable",
            )
        )

    category = add(RiskCategory(name="Category"))
    sub = add(RiskAssetSubcategory(name="Sub", category_id=category.id))
    vendor = add(IsmsVendor(name="Hosting Ltd"))
    team = add(IsmsOrgNode(name="Engineering", node_type="team"))
    role = add(IsmsOrgNode(name="SRE", node_type="role", parent_id=team.id))
    asset = add(
        RiskAsset(
            name="Payroll",
            category_id=category.id,
            subcategory_id=sub.id,
            vendor_id=vendor.id,
            owner_org_node_id=team.id,
        )
    )
    person = add(
        IsmsPerson(
            name="Ada", position="Engineer", org_node_id=role.id, user_id=owner.id
        )
    )
    add(IsmsPersonAsset(person_id=person.id, asset_id=asset.id))
    risk = add(
        Risk(asset_id=asset.id, threat_summary="Outage", risk_owner_user_id=owner.id)
    )
    unnamed = add(Risk(asset_id=asset.id, threat_summary=""))
    add(
        RiskControlLink(risk_id=risk.id, control_item_id=logging.id, framework_slug="A")
    )
    add(RiskClauseLink(risk_id=risk.id, clause_id=context.id, framework_slug="A"))
    add(
        RiskControlLink(
            risk_id=risk.id, control_item_id=elsewhere.id, framework_slug="B"
        )
    )
    add(AffectedLink(risk_id=risk.id, person_id=person.id))
    add(AffectedLink(risk_id=risk.id, vendor_id=vendor.id))

    levels = {
        code: add(PestleRelevanceLevel(code=code, label=code.title(), sort_order=n))
        for n, code in enumerate(("na", "high"))
    }
    factor = add(
        PestleItem(
            framework_slug="A",
            type="Legal",
            lens="External",
            item="New regulation",
            overall_relevance_id=levels["high"].id,
        )
    )
    add(
        PestleItem(
            framework_slug="B",
            type="Legal",
            lens="External",
            item="Another framework's factor",
            overall_relevance_id=levels["high"].id,
        )
    )
    add(
        PestleControlRelevance(
            pestle_item_id=factor.id,
            control_item_id=change.id,
            relevance_id=levels["high"].id,
        )
    )
    add(
        PestleControlRelevance(
            pestle_item_id=factor.id,
            control_item_id=unused.id,
            relevance_id=levels["na"].id,
        )
    )
    add(
        PestleClauseRelevance(
            pestle_item_id=factor.id,
            clause_id=planning.id,
            relevance_id=levels["high"].id,
        )
    )
    add(AffectedLink(pestle_item_id=factor.id, asset_id=asset.id))

    document = add(IsmsDocument(title="Backup policy", document_type="policy"))
    objective = add(IsmsObjective(requirement="Recover", goal=""))
    strength = add(IsmsSwot(title="Skilled team", kind="strength"))
    add(IsmsSwot(title="On-call rota", kind="strength", parent_id=strength.id))
    law = add(IsmsLegalItem(title="Privacy Act", jurisdiction="AU"))
    measure = add(
        IsmsEffectivenessMeasure(framework_slug="A", summary="", metric_key="uptime")
    )
    other_measure = add(
        IsmsEffectivenessMeasure(framework_slug="B", summary="Another framework's")
    )
    meeting = add(IsmsMeeting(title="", date=date(2026, 2, 3)))
    private = add(IsmsMeeting(title="Board", date=date(2026, 2, 4)))
    for kind, row in (
        ("document", document),
        ("objective", objective),
        ("swot", strength),
        ("legal_item", law),
        ("effectiveness_measure", measure),
        ("meeting", meeting),
        ("org_node", team),
        ("asset", asset),
        ("access_control_matrix", document),
    ):
        add(
            IsmsEntityControlLink(
                entity_type=kind,
                entity_id=row.id,
                framework_slug="A",
                control_item_id=logging.id,
            )
        )
    add(
        IsmsEntityClauseLink(
            entity_type="document",
            entity_id=document.id,
            framework_slug="A",
            clause_id=context.id,
        )
    )
    add(
        BookStackSectionEvidence(
            document_id=document.id,
            target_control_id=change.id,
            page_id=1,
            permalink="https://wiki.example/p",
            page_title="Backups",
            storage_uri="local://x",
            sha256="0" * 64,
        )
    )
    for kind, row in (("objective", objective), ("risk", risk), ("person", person)):
        add(IsmsSwotLink(swot_id=strength.id, target_type=kind, target_id=row.id))
    for kind, row in (("document", document), ("swot", strength)):
        add(IsmsLegalItemLink(item_id=law.id, target_type=kind, target_id=row.id))
    add(IsmsLegalItemLink(item_id=law.id, target_type="swot", target_id=uuid.uuid4()))
    add(
        IsmsMeetingLink(
            meeting_id=meeting.id, link_type="isms_document", document_id=document.id
        )
    )
    add(
        IsmsMeetingPerson(
            meeting_id=meeting.id,
            person_id=person.id,
            attendance_type="attendee",
            name="Ada",
        )
    )
    add(
        IsmsMeetingAttendee(
            meeting_id=meeting.id, user_id=owner.id, attendance_type="attendee"
        )
    )

    story = add(Story(title="Outage review", created_by_user_id=owner.id))
    add(StoryItem(story_id=story.id, kind="risk", entity_id=risk.id, label="Risk"))
    add(StoryItem(story_id=story.id, kind="note", label="A note"))
    add(
        StoryItem(
            story_id=story.id, kind="event", entity_id=uuid.uuid4(), label="Event"
        )
    )
    add(
        StoryControlLink(
            story_id=story.id, control_item_id=change.id, framework_slug="A"
        )
    )
    add(StoryClauseLink(story_id=story.id, clause_id=planning.id, framework_slug="A"))

    audit = add(Audit(title="Internal audit", framework_slug="A"))
    add(Audit(title="Another framework's audit", framework_slug="B"))
    closed = add(Audit(title="Closed-door audit", framework_slug="A"))
    add(AuditScopedControl(audit_id=audit.id, control_item_id=logging.id))
    add(AuditScopedClause(audit_id=audit.id, clause_id=context.id))
    add(AuditScopedIsmsDocument(audit_id=audit.id, document_id=document.id))
    add(AuditSwotScope(audit_id=audit.id, swot_id=strength.id))
    add(
        AuditFinding(
            audit_id=audit.id,
            kind="minor_nc",
            title="Gap",
            control_item_id=change.id,
        )
    )
    add(AuditAttendee(audit_id=audit.id, person_id=person.id, name="Ada"))
    add(AuditAttendee(audit_id=audit.id, name="A guest"))

    deploy = _event(db, "jenkins", logging, change)
    _event(db, "jenkins", logging)
    _event(db, "github", unused)

    # An incident relates to records, gathers a story and an event, which the
    # Map does not draw, and bears on controls and clauses of each framework.
    responder = keen.user()
    breach = add(Incident(title="Mailbox breach", status="in_progress"))
    hidden = add(Incident(title="Board-only incident", status="new"))
    add(IncidentPerson(incident_id=breach.id, user_id=responder.id, role="sme"))
    add(IncidentStory(incident_id=breach.id, story_id=story.id))
    add(IncidentEvent(incident_id=breach.id, event_id=deploy.id))
    for kind, row in (("document", document), ("risk", risk), ("asset", asset)):
        add(IncidentLink(incident_id=breach.id, target_type=kind, target_id=row.id))
    add(IncidentLink(incident_id=breach.id, target_type="risk", target_id=uuid.uuid4()))
    add(
        IncidentControlLink(
            incident_id=breach.id, control_item_id=logging.id, framework_slug="A"
        )
    )
    add(
        IncidentControlLink(
            incident_id=breach.id, control_item_id=elsewhere.id, framework_slug="B"
        )
    )
    add(
        IncidentClauseLink(
            incident_id=breach.id, clause_id=context.id, framework_slug="A"
        )
    )
    add(
        IncidentControlLink(
            incident_id=hidden.id, control_item_id=change.id, framework_slug="A"
        )
    )

    # A quiz records its results on its measure and is assigned to a person and
    # a role; another framework's quiz and its audience stay with it.
    quiz = add(
        Quiz(
            title="Phishing awareness",
            framework_slug="A",
            status="active",
            measure_id=measure.id,
        )
    )
    add(QuizAudience(quiz_id=quiz.id, person_id=person.id))
    add(QuizAudience(quiz_id=quiz.id, org_node_id=team.id))
    other_quiz = add(
        Quiz(
            title="Another framework's quiz",
            framework_slug="B",
            measure_id=other_measure.id,
        )
    )
    add(QuizAudience(quiz_id=other_quiz.id, person_id=person.id))

    # An anomaly made into the story and then the incident, one still open
    # over three sources (one of them supplying no evidence), and one whose
    # sources are not recorded.
    surge = add(
        Anomaly(
            direction="spike",
            status="promoted",
            started_at=datetime(2026, 3, 1, 11, 0),
            ended_at=datetime(2026, 3, 1, 14, 0),
            story_id=story.id,
            incident_id=breach.id,
        )
    )
    add(
        AnomalyMember(
            anomaly_id=surge.id,
            source="jenkins",
            kind="spike",
            started_at=datetime(2026, 3, 1, 11, 0),
            ended_at=datetime(2026, 3, 1, 14, 0),
        )
    )
    lull = add(
        Anomaly(direction="drop", status="open", started_at=datetime(2026, 3, 2, 9))
    )
    for minute, source in ((0, "github"), (10, "jenkins"), (20, "okta")):
        add(
            AnomalyMember(
                anomaly_id=lull.id,
                source=source,
                kind="quiet",
                started_at=datetime(2026, 3, 2, 9, minute),
            )
        )
    bare = add(
        Anomaly(
            direction="drop",
            status="dismissed",
            dismissal="false_positive",
            started_at=datetime(2026, 3, 3, 8),
        )
    )
    db.commit()
    return SimpleNamespace(
        keen=keen,
        db=db,
        owner=owner,
        admin=keen.client(keen.user(role="admin")),
        logging=logging,
        change=change,
        unused=unused,
        context=context,
        risk=risk,
        unnamed=unnamed,
        strength=strength,
        meeting=meeting,
        private=private,
        audit=audit,
        closed=closed,
        document=document,
        responder=responder,
        breach=breach,
        hidden=hidden,
        story=story,
        measure=measure,
        quiz=quiz,
        surge=surge,
        lull=lull,
        bare=bare,
    )


def read(client, query="", expect=200, path="/v1/map"):
    response = client.get(f"{path}?framework=A{query}")
    assert response.status_code == expect, response.text
    return response.json()


def labels(data, kind):
    return sorted(node["label"] for node in data["nodes"] if node["kind"] == kind)


def relations(data):
    """Each link as (source label, relation, target label, value)."""
    names = {node["id"]: node["label"] for node in data["nodes"]}
    return sorted(
        (names[link["source"]], link["relation"], names[link["target"]], link["value"])
        for link in data["links"]
        if link["source"] in names and link["target"] in names
    )


def switch(admin, **changes):
    version = admin.get("/v1/admin/features").json()["version"]
    response = admin.put(
        "/v1/admin/features",
        json={"version": version, "changes": changes},
        headers=unsafe(admin),
    )
    assert response.status_code == 200, response.text


def test_the_map_relates_every_kind_of_record_without_events(world):
    data = read(world.admin)
    assert data["framework"] == "A"
    assert (data["truncated"], data["notes"]) == (False, [])
    assert [kind["key"] for kind in data["kinds"]] == EVERY_KIND
    counts = {kind["key"]: kind["count"] for kind in data["kinds"]}
    # The controls and clauses nothing refers to are left out, as are the
    # records of another framework, every event and the sources no anomaly
    # names.
    assert labels(data, "control") == ["A.1", "A.2"]
    assert labels(data, "clause") == ["4.1", "6.1"]
    assert (counts["control"], counts["source"], counts["audit"]) == (2, 3, 2)
    assert labels(data, "source") == ["GitHub", "Jenkins", "Okta"]
    assert labels(data, "quiz") == ["Phishing awareness"]
    # An anomaly is named by its direction and the sources that changed.
    assert labels(data, "anomaly") == [
        "Drop",
        "GitHub, Jenkins and Okta went quiet",
        "Spike in Jenkins",
    ]
    assert labels(data, "incident") == ["Board-only incident", "Mailbox breach"]
    assert labels(data, "pestle_item") == ["New regulation"]
    assert labels(data, "effectiveness_measure") == ["uptime"]
    # A record with no name of its own takes one from what it is.
    assert labels(data, "risk") == ["Outage", "Payroll"]
    assert labels(data, "objective") == ["Recover"]
    assert labels(data, "meeting") == ["Board", "Meeting minutes"]
    assert relations(data) == [
        ("4.1", "applies", "A.1", 1),
        ("6.1", "applies", "A.2", 1),
        ("Ada", "member", "SRE", 1),
        ("Ada", "uses", "Payroll", 1),
        ("Backup policy", "mapped", "4.1", 1),
        ("Backup policy", "mapped", "A.1", 1),
        ("Backup policy", "mapped", "A.2", 1),
        ("Board-only incident", "mapped", "A.2", 1),
        ("Engineering", "mapped", "A.1", 1),
        ("GitHub, Jenkins and Okta went quiet", "changed", "GitHub", 1),
        ("GitHub, Jenkins and Okta went quiet", "changed", "Jenkins", 1),
        ("GitHub, Jenkins and Okta went quiet", "changed", "Okta", 1),
        ("Internal audit", "attends", "Ada", 1),
        ("Internal audit", "finding", "A.2", 1),
        ("Internal audit", "scope", "4.1", 1),
        ("Internal audit", "scope", "A.1", 1),
        ("Internal audit", "scope", "Backup policy", 1),
        ("Internal audit", "scope", "Skilled team", 1),
        ("Mailbox breach", "incident", "Backup policy", 1),
        ("Mailbox breach", "incident", "Outage", 1),
        ("Mailbox breach", "incident", "Outage review", 1),
        ("Mailbox breach", "incident", "Payroll", 1),
        ("Mailbox breach", "mapped", "4.1", 1),
        ("Mailbox breach", "mapped", "A.1", 1),
        ("Meeting minutes", "attends", "Ada", 1),
        ("Meeting minutes", "mapped", "A.1", 1),
        ("Meeting minutes", "refers", "Backup policy", 1),
        ("New regulation", "affects", "Payroll", 1),
        ("New regulation", "relevant", "6.1", 1),
        ("New regulation", "relevant", "A.2", 1),
        ("On-call rota", "part", "Skilled team", 1),
        ("Outage", "affects", "Ada", 1),
        ("Outage", "affects", "Hosting Ltd", 1),
        ("Outage", "asset", "Payroll", 1),
        ("Outage", "mitigates", "4.1", 1),
        ("Outage", "mitigates", "A.1", 1),
        ("Outage review", "mapped", "6.1", 1),
        ("Outage review", "mapped", "A.2", 1),
        ("Outage review", "story", "Outage", 1),
        ("Payroll", "asset", "Payroll", 1),
        ("Payroll", "mapped", "A.1", 1),
        ("Payroll", "owned", "Engineering", 1),
        ("Payroll", "supplied", "Hosting Ltd", 1),
        ("Phishing awareness", "assigned", "Ada", 1),
        ("Phishing awareness", "assigned", "Engineering", 1),
        ("Phishing awareness", "results", "uptime", 1),
        ("Privacy Act", "mapped", "A.1", 1),
        ("Privacy Act", "related", "Backup policy", 1),
        ("Privacy Act", "related", "Skilled team", 1),
        ("Recover", "mapped", "A.1", 1),
        ("SRE", "part", "Engineering", 1),
        ("Skilled team", "mapped", "A.1", 1),
        ("Skilled team", "related", "Ada", 1),
        ("Skilled team", "related", "Outage", 1),
        ("Skilled team", "related", "Recover", 1),
        ("Spike in Jenkins", "changed", "Jenkins", 1),
        ("Spike in Jenkins", "promoted", "Mailbox breach", 1),
        ("Spike in Jenkins", "promoted", "Outage review", 1),
        ("uptime", "mapped", "A.1", 1),
    ]
    # A node names its record, says what it is and where it opens. Text is
    # data: the page writes it as text.
    by_label = {node["label"]: node for node in data["nodes"]}
    assert by_label["A.1"] == {
        "id": f"control:{world.logging.id}",
        "kind": "control",
        "label": "A.1",
        "detail": HOSTILE,
        "url": f"/control.html?id={world.logging.id}",
    }
    assert by_label["Engineering"]["url"] == "/isms.html?tab=org"
    assert by_label["Meeting minutes"]["detail"] == "2026-02-03"
    assert by_label["Mailbox breach"] == {
        "id": f"incident:{world.breach.id}",
        "kind": "incident",
        "label": "Mailbox breach",
        "detail": "In progress",
        "url": f"/incident.html?id={world.breach.id}",
    }
    assert by_label["Spike in Jenkins"] == {
        "id": f"anomaly:{world.surge.id}",
        "kind": "anomaly",
        "label": "Spike in Jenkins",
        "detail": "Made into a record · started 2026-03-01 11:00 UTC",
        "url": f"/anomaly.html?id={world.surge.id}",
    }
    assert by_label["Drop"]["detail"] == "Dismissed · started 2026-03-03 08:00 UTC"
    assert by_label["Phishing awareness"] == {
        "id": f"quiz:{world.quiz.id}",
        "kind": "quiz",
        "label": "Phishing awareness",
        "detail": "active",
        "url": f"/quiz.html?id={world.quiz.id}",
    }
    # A source an anomaly names opens its own page, without a count of events
    # until evidence is asked for.
    assert by_label["Okta"] == {
        "id": "source:okta",
        "kind": "source",
        "label": "Okta",
        "detail": "",
        "url": "/source.html?source=okta",
    }


def _page_keys(page: str, name: str) -> set[str]:
    """The keys of one of the Map page's tables, such as COLOURS."""
    block = re.search(rf"const {name} = \{{(.*?)\n\}};", page, re.S)
    assert block, name
    return set(re.findall(r"^  (\w+):", block.group(1), re.M))


def test_the_page_draws_every_kind_and_relation_the_map_serves(world):
    """Every kind of record has a colour on the page, and every relationship
    a phrase, so nothing the Map serves is drawn without them."""
    page = MAP_PAGE.read_text()
    data = read(world.admin, "&evidence=true")
    served = {kind["key"] for kind in data["kinds"]}
    relations_served = {link["relation"] for link in data["links"]}
    assert served == set(EVERY_KIND)
    assert served <= _page_keys(page, "COLOURS")
    assert relations_served <= _page_keys(page, "RELATIONS")
    # The check finds a kind or relationship the page leaves out.
    for name, line, key in (
        ("COLOURS", "  incident: '#ea580c',\n", "incident"),
        ("RELATIONS", "  incident: ['Includes', 'In incident'],\n", "incident"),
    ):
        assert line in page, line
        left_out = page.replace(line, "")
        assert key not in _page_keys(left_out, name)
        assert key in (served | relations_served) - _page_keys(left_out, name)


def test_a_long_name_is_shortened_and_a_large_map_keeps_its_hubs(world, monkeypatch):
    from app.services import record_map

    world.document.title = "Policy " + "x" * 200
    world.db.commit()
    data = read(world.admin)
    long = next(node for node in data["nodes"] if node["label"].startswith("Policy x"))
    assert (len(long["label"]), long["label"][-1]) == (80, "…")

    monkeypatch.setattr(record_map, "MAX_NODES", 3)
    data = read(world.admin)
    assert data["truncated"] is True
    # The best connected records stay, with the links between them.
    assert labels(data, "control") == ["A.1"]
    assert len(data["nodes"]) == 3
    kept = {node["id"] for node in data["nodes"]}
    assert data["links"]
    assert all(
        link["source"] in kept and link["target"] in kept for link in data["links"]
    )


def test_a_node_reads_only_the_start_of_its_text(world, monkeypatch):
    # Whatever a writer or an imported feed stored, a request reads only as
    # much of each text as a label needs.
    from sqlalchemy import event
    from sqlalchemy.engine import Engine

    world.db.query(Risk).filter(Risk.threat_summary == "Outage").update(
        {Risk.threat_summary: "Outage " + "x" * 100_000}
    )
    world.document.title = "Policy\n" + "y" * 240
    world.db.commit()
    statements = []
    record = lambda *args: statements.append(args[2])  # noqa: E731
    event.listen(Engine, "before_cursor_execute", record)
    try:
        data = read(world.admin)
    finally:
        event.remove(Engine, "before_cursor_execute", record)

    assert "Outage " + "x" * 72 + "…" in labels(data, "risk")
    assert "Policy " + "y" * 72 + "…" in labels(data, "document")
    risks = [s for s in statements if "FROM risks" in s and "threat_summary" in s]
    assert risks and all("substr(risks.threat_summary" in s for s in risks)


def test_each_reader_sees_the_records_they_can_open(world):
    keen = world.keen  # noqa: F811
    # Without a permission a person sees what is theirs: the risk they own and
    # the meeting and audit they attend, with the controls those refer to.
    owner = read(keen.client(world.owner))
    assert [kind["key"] for kind in owner["kinds"]] == [
        "control",
        "clause",
        "risk",
        "meeting",
        "incident",
        "audit",
    ]
    assert labels(owner, "incident") == []
    assert labels(owner, "risk") == ["Outage"]
    assert labels(owner, "meeting") == ["Meeting minutes"]
    assert labels(owner, "audit") == ["Internal audit"]
    assert relations(owner) == [
        ("4.1", "applies", "A.1", 1),
        ("Internal audit", "finding", "A.2", 1),
        ("Internal audit", "scope", "4.1", 1),
        ("Internal audit", "scope", "A.1", 1),
        ("Meeting minutes", "mapped", "A.1", 1),
        ("Outage", "mitigates", "4.1", 1),
        ("Outage", "mitigates", "A.1", 1),
    ]
    # Someone with nothing of their own sees no records, and so no catalogue.
    stranger = read(keen.client(keen.user()))
    assert (stranger["nodes"], stranger["links"]) == ([], [])

    # Each permission adds its own records.
    isms = read(keen.client(keen.user("isms.read")))
    assert labels(isms, "meeting") == ["Board", "Meeting minutes"]
    assert labels(isms, "risk") == [] and labels(isms, "story") == []
    assert ("Privacy Act", "related", "Skilled team", 1) in relations(isms)
    assert not any("Outage" in row for row in relations(isms))
    risks = read(keen.client(keen.user("risk.read")))
    assert labels(risks, "risk") == ["Outage", "Payroll"]
    assert labels(risks, "pestle_item") == ["New regulation"]
    assert labels(risks, "audit") == []
    pestle = read(keen.client(keen.user("pestle.read")))
    assert labels(pestle, "pestle_item") == ["New regulation"]
    assert labels(pestle, "risk") == [] and labels(pestle, "asset") == []
    stories = read(keen.client(keen.user("stories.read")))
    assert relations(stories) == [
        ("6.1", "applies", "A.2", 1),
        ("Outage review", "mapped", "6.1", 1),
        ("Outage review", "mapped", "A.2", 1),
    ]
    audits = read(keen.client(keen.user("audits.read")))
    assert labels(audits, "audit") == ["Closed-door audit", "Internal audit"]
    assert labels(audits, "document") == []

    # The people named on an incident see it, with the catalogue it bears on
    # and none of the records it relates to that they cannot open.
    responder = read(keen.client(world.responder))
    assert labels(responder, "incident") == ["Mailbox breach"]
    assert relations(responder) == [
        ("4.1", "applies", "A.1", 1),
        ("Mailbox breach", "mapped", "4.1", 1),
        ("Mailbox breach", "mapped", "A.1", 1),
    ]
    # An incident reader sees every incident, and of the records each relates
    # to those their other permissions open.
    incidents = read(keen.client(keen.user("incident.read", "stories.read")))
    assert labels(incidents, "incident") == ["Board-only incident", "Mailbox breach"]
    assert [row for row in relations(incidents) if row[1] == "incident"] == [
        ("Mailbox breach", "incident", "Outage review", 1)
    ]
    # A risk reader reads the ISMS registers too.
    managers = read(keen.client(keen.user("incident.manage", "risk.read")))
    assert [row for row in relations(managers) if row[1] == "incident"] == [
        ("Mailbox breach", "incident", "Backup policy", 1),
        ("Mailbox breach", "incident", "Outage", 1),
        ("Mailbox breach", "incident", "Payroll", 1),
    ]
    # Deleting incidents alone reads none.
    assert labels(read(keen.client(keen.user("incident.delete"))), "incident") == []

    anonymous = keen.client().get("/v1/map")
    assert (anonymous.status_code, anonymous.json()) == (
        401,
        {"detail": "Not authenticated"},
    )


def test_the_map_follows_the_features_that_are_switched_on(world):
    switch(world.admin, swot=False, controls=False, audits=False, incidents=False)
    data = read(world.admin)
    keys = [kind["key"] for kind in data["kinds"]]
    assert not {"swot", "control", "audit", "incident"} & set(keys)
    assert "legal_item" in keys
    assert not any(
        "Skilled team" in row
        or "A.1" in row
        or "Internal audit" in row
        or "Mailbox breach" in row
        for row in relations(data)
    )
    refused = world.admin.get(
        f"/v1/map/neighbours?framework=A&node=incident:{world.breach.id}"
    )
    assert (refused.status_code, refused.json()) == (
        404,
        {"detail": "Record not available"},
    )
    assert ("Outage", "mitigates", "4.1", 1) in relations(data)

    switch(world.admin, map=False)
    for path in ("/v1/map", "/v1/map/neighbours"):
        refused = world.admin.get(f"{path}?node=risk:{world.risk.id}")
        assert (refused.status_code, refused.json()) == (
            404,
            {"detail": "This feature is disabled by an administrator."},
        )


def test_evidence_sources_join_the_map_weighted_by_their_events(world, monkeypatch):
    from app.services import record_map

    data = read(world.admin, "&evidence=true")
    # A source an anomaly names stays on the map though it supplies no
    # evidence, and is linked to the anomalies as before.
    assert labels(data, "source") == ["GitHub", "Jenkins", "Okta"]
    assert ("Spike in Jenkins", "changed", "Jenkins", 1) in relations(data)
    # A control with evidence joins the map though no record refers to it.
    assert labels(data, "control") == ["A.1", "A.2", "A.3"]
    assert [row for row in relations(data) if row[1] == "evidence"] == [
        ("GitHub", "evidence", "A.3", 1),
        ("Jenkins", "evidence", "A.1", 2),
        ("Jenkins", "evidence", "A.2", 1),
    ]
    source = next(node for node in data["nodes"] if node["label"] == "Jenkins")
    assert source == {
        "id": "source:jenkins",
        "kind": "source",
        "label": "Jenkins",
        "detail": "2 mapped events",
        "url": "/source.html?source=jenkins",
    }

    # Evidence needs events.read, and both of its features.
    reader = world.keen.client(world.keen.user("isms.read"))
    assert labels(read(reader, "&evidence=true"), "source") == []
    switch(world.admin, sources=False)
    off = read(world.admin, "&evidence=true")
    assert "source" not in [kind["key"] for kind in off["kinds"]]
    assert labels(off, "source") == []
    switch(world.admin, sources=True)

    # A count that cannot be made is said, and the rest of the map stands.
    def refused(**kwargs):
        raise DomainError(400, "The pattern took too long")

    monkeypatch.setattr(record_map, "graph_control_source", refused)
    data = read(world.admin, "&evidence=true")
    assert data["notes"] == [
        "Evidence sources are not shown: The pattern took too long"
    ]
    assert labels(data, "risk") == ["Outage", "Payroll"]
    # The sources anomalies name stand too, without evidence or counts.
    assert labels(data, "source") == ["GitHub", "Jenkins", "Okta"]
    assert [link for link in data["links"] if link["relation"] == "evidence"] == []
    assert {node["detail"] for node in data["nodes"] if node["kind"] == "source"} == {
        ""
    }


def test_a_records_neighbours_reach_the_catalogue_and_its_evidence(world):
    def near(node, client=world.admin, expect=200):
        return read(client, f"&node={node}", expect, "/v1/map/neighbours")

    # A control's neighbours are its clauses, records and evidence sources.
    data = near(f"control:{world.unused.id}")
    assert relations(data) == [
        ("9.9", "applies", "A.3", 1),
        ("GitHub", "evidence", "A.3", 1),
    ]
    data = near(f"control:{world.logging.id}")
    assert ("Jenkins", "evidence", "A.1", 2) in relations(data)
    assert ("Outage", "mitigates", "A.1", 1) in relations(data)
    # The neighbours are the records one link away. Their own links come too,
    # so the page can join them to what it already shows, but not their
    # neighbours, and a source's count is the control's own.
    assert "A.2" not in labels(data, "control")
    shown = {node["id"] for node in data["nodes"]}
    beyond = [
        link for link in data["links"] if not {link["source"], link["target"]} <= shown
    ]
    assert f"control:{world.change.id}" in {link["target"] for link in beyond}
    assert all({link["source"], link["target"]} & shown for link in data["links"])
    assert not any(
        link["relation"] == "evidence" and link in beyond for link in data["links"]
    )
    # A source's neighbours are the controls it supplies and the anomalies
    # that name it.
    assert relations(near("source:jenkins")) == [
        ("GitHub, Jenkins and Okta went quiet", "changed", "Jenkins", 1),
        ("Jenkins", "evidence", "A.1", 2),
        ("Jenkins", "evidence", "A.2", 1),
        ("Spike in Jenkins", "changed", "Jenkins", 1),
    ]
    # A record with nothing related is returned alone.
    alone = near(f"risk:{world.unnamed.id}")
    assert [node["label"] for node in alone["nodes"]] == ["Payroll", "Payroll"]
    assert relations(alone) == [("Payroll", "asset", "Payroll", 1)]
    lonely = near(f"meeting:{world.private.id}")
    assert ([node["label"] for node in lonely["nodes"]], lonely["links"]) == (
        ["Board"],
        [],
    )
    # An incident's neighbours are the records it relates to and gathers,
    # and the controls and clauses it bears on; a story reaches its incidents.
    breach = near(f"incident:{world.breach.id}")
    assert sorted(
        (row[1], row[2]) for row in relations(breach) if row[0] == "Mailbox breach"
    ) == [
        ("incident", "Backup policy"),
        ("incident", "Outage"),
        ("incident", "Outage review"),
        ("incident", "Payroll"),
        ("mapped", "4.1"),
        ("mapped", "A.1"),
    ]
    story = near(f"story:{next(iter(world.db.query(Story.id)))[0]}")
    assert ("Mailbox breach", "incident", "Outage review", 1) in relations(story)

    # A record the reader cannot open is not available, as an unknown one.
    owner = world.keen.client(world.owner)
    assert labels(near(f"risk:{world.risk.id}", owner), "risk") == ["Outage"]
    responder = world.keen.client(world.responder)
    assert labels(near(f"incident:{world.breach.id}", responder), "incident") == [
        "Mailbox breach"
    ]
    for node, client in (
        (f"risk:{world.unnamed.id}", owner),
        (f"meeting:{world.private.id}", owner),
        (f"audit:{world.closed.id}", owner),
        (f"incident:{world.breach.id}", owner),
        (f"incident:{world.hidden.id}", responder),
        (f"incident:{uuid.uuid4()}", world.admin),
        (f"control:{uuid.uuid4()}", world.admin),
        ("source:nothing", world.admin),
        ("source:jenkins", owner),
    ):
        assert near(node, client, 404) == {"detail": "Record not available"}
    for node in ("event:" + str(uuid.uuid4()), "risk:", "risk:not-a-uuid", "nonsense"):
        assert near(node, expect=400) == {
            "detail": "node names a kind of record and its id"
        }
    missing = world.admin.get("/v1/map/neighbours")
    assert missing.status_code == 422


def test_the_map_selects_incidents_by_the_rule_their_pages_apply(world):
    """The SQL condition the Map and the Incidents list select by admits
    exactly the incidents ``can_read`` admits one at a time, for each kind of
    reader, connections included."""
    from app.services import incidents

    def connection(*scopes):
        """An account named on the hidden incident, acting as a connection."""
        user = world.keen.user()
        world.db.add(
            IncidentPerson(incident_id=world.hidden.id, user_id=user.id, role="other")
        )
        world.db.commit()
        user.scope_limited = True
        user.effective_permission_codes = set(scopes)
        return user

    readers = {
        "admin": (world.keen.user(role="admin"), {world.breach.id, world.hidden.id}),
        "reader": (
            world.keen.user("incident.read"),
            {world.breach.id, world.hidden.id},
        ),
        "manager": (
            world.keen.user("incident.manage"),
            {world.breach.id, world.hidden.id},
        ),
        "named": (world.db.merge(world.responder), {world.breach.id}),
        "stranger": (world.keen.user("incident.delete"), set()),
        # A connection reads incidents with its scope, never by being named.
        "scoped connection": (
            connection("incident.read"),
            {world.breach.id, world.hidden.id},
        ),
        "named connection": (connection(), set()),
    }
    every = world.db.query(Incident).all()
    for name, (user, expected) in readers.items():
        selected = {
            row.id
            for row in world.db.query(Incident).filter(
                incidents.readable_condition(world.db, user)
            )
        }
        one_by_one = {
            row.id for row in every if incidents.can_read(world.db, user, row)
        }
        assert selected == one_by_one == expected, name

    # On a table that refers to incidents, the condition is tied to that
    # table's column: the named reader is admitted to their incident's rows
    # alone. Left on the incident's own id, it would admit every row to anyone
    # named on any incident, which is why each caller names its column.
    named = readers["named"][0]

    def rows(condition):
        return {
            row.incident_id
            for row in world.db.query(IncidentControlLink).filter(condition)
        }

    assert rows(
        incidents.readable_condition(world.db, named, IncidentControlLink.incident_id)
    ) == {world.breach.id}
    assert rows(incidents.readable_condition(world.db, named)) == {
        world.breach.id,
        world.hidden.id,
    }


def test_a_role_makes_its_members_owners_and_a_connection_owns_nothing(world):
    # A risk is a person's own when a role they hold owns it, as when they
    # own it themselves; the Map reads those and no others for them.
    from app.db.models import IsmsOrgNode, IsmsOrgNodeUser
    from app.services import record_map
    from mosp.services.context import ChangeContext

    member = world.keen.user()
    role = IsmsOrgNode(name="Risk owners", node_type="role")
    world.db.add(role)
    world.db.flush()
    world.db.add(IsmsOrgNodeUser(org_node_id=role.id, user_id=member.id))
    world.unnamed.risk_owner_role_id = role.id
    world.db.commit()
    assert labels(read(world.keen.client(member)), "risk") == ["Payroll"]

    # A connection acts with its scopes: ownership shows it no risk.
    owner = world.db.merge(world.owner)
    owner.scope_limited = True
    owner.effective_permission_codes = set()
    data = record_map.overview(
        context=ChangeContext(actor=owner), framework="A", db=world.db
    )
    assert [node for node in data["nodes"] if node["kind"] == "risk"] == []
    # Nor does being named on an incident show it one.
    responder = world.db.merge(world.responder)
    assert labels(read(world.keen.client(responder)), "incident") == ["Mailbox breach"]
    responder.scope_limited = True
    responder.effective_permission_codes = set()
    data = record_map.overview(
        context=ChangeContext(actor=responder), framework="A", db=world.db
    )
    assert labels(data, "incident") == []


def test_the_map_reads_a_bounded_number_of_rows(world, monkeypatch):
    from app.services import record_map

    # No more records of a kind are read than the Map shows, and the answer
    # says it is not the whole.
    monkeypatch.setattr(record_map, "MAX_NODES", 1)
    data = read(world.admin)
    counts = {kind["key"]: kind["count"] for kind in data["kinds"]}
    assert data["truncated"] is True
    assert max(counts.values()) <= 1 and len(data["nodes"]) <= 1
    monkeypatch.setattr(record_map, "MAX_NODES", 2000)
    # Nor more rows of one relationship table.
    whole = len(read(world.admin)["links"])
    monkeypatch.setattr(record_map, "MAX_LINK_ROWS", 1)
    data = read(world.admin)
    assert data["truncated"] is True
    assert 0 < len(data["links"]) < whole
    # The sources that name an anomaly are relationships too: past the limit
    # an anomaly is named by its direction alone.
    assert labels(data, "anomaly") == ["Drop", "Drop", "Spike in Jenkins"]
    monkeypatch.setattr(record_map, "MAX_LINK_ROWS", 20000)
    assert read(world.admin)["truncated"] is False

    # A record that is not the reader's is refused before any relationship
    # is read.
    def unread(self):
        raise AssertionError("relationships were read for a refused record")

    load_links = record_map._Graph.load_links
    monkeypatch.setattr(record_map._Graph, "load_links", unread)
    refused = world.admin.get(
        f"/v1/map/neighbours?framework=A&node=risk:{uuid.uuid4()}"
    )
    assert (refused.status_code, refused.json()) == (
        404,
        {"detail": "Record not available"},
    )
    monkeypatch.setattr(record_map._Graph, "load_links", load_links)


def test_a_request_reads_a_bounded_number_of_relationships_in_all(world, monkeypatch):
    from app.services import record_map
    from app.services.graph import graph_control_source
    from mosp.services.context import ChangeContext
    from sqlalchemy import event as sql_event

    # Beside each table's own limit, every relationship a request reads counts
    # against one allowance, so many full tables cost no more than one.
    whole = read(world.admin, "&evidence=true")
    assert whole["truncated"] is False
    monkeypatch.setattr(record_map, "MAX_REQUEST_ROWS", 3)
    data = read(world.admin, "&evidence=true")
    assert data["truncated"] is True
    assert len(data["links"]) <= 3 < len(whole["links"])
    # Evidence shares it: with the allowance spent, none is added.
    assert [link for link in data["links"] if link["relation"] == "evidence"] == []
    assert read(world.admin)["truncated"] is True
    monkeypatch.setattr(record_map, "MAX_REQUEST_ROWS", 60000)

    admin = world.keen.user(role="admin")
    context = ChangeContext(actor=admin)

    def evidence(left):
        graph = record_map._Graph(world.db, context, "A")
        graph.load_records()
        graph.rows_left = left
        graph.load_evidence()
        return graph, sorted(
            (link["source"], link["value"]) for link in graph.links.values()
        )

    # All of it fits in what is left, and is counted.
    graph, links = evidence(10)
    assert links == [("source:github", 1), ("source:jenkins", 1), ("source:jenkins", 2)]
    assert (graph.rows_left, graph.truncated) == (7, False)
    # When it does not, the heaviest evidence is what is kept, and the answer
    # is marked as partial.
    graph, links = evidence(1)
    assert links == [("source:jenkins", 2)]
    assert (graph.rows_left, graph.truncated) == (0, True)
    graph, links = evidence(0)
    assert (links, graph.rows_left, graph.truncated) == ([], 0, True)

    # A control's own evidence is chosen before the allowance is applied: the
    # heavier evidence of the other controls its events map to does not take
    # its place.
    def of(control, left):
        graph = record_map._Graph(world.db, context, "A")
        graph.load_records()
        graph.rows_left = left
        graph.load_evidence(control=str(control.id))
        return graph, [
            (link["source"], link["target"], link["value"])
            for link in graph.links.values()
        ]

    graph, links = of(world.change, 1)
    assert links == [("source:jenkins", f"control:{world.change.id}", 1)]
    assert (graph.rows_left, graph.truncated) == (0, False)
    # The database is asked for that control's pairs alone, so its limit too
    # is applied to them and not to the other controls' heavier ones.
    monkeypatch.setattr(record_map, "MAX_LINK_ROWS", 1)
    graph, links = of(world.change, 10)
    assert links == [("source:jenkins", f"control:{world.change.id}", 1)]
    assert graph.truncated is False
    monkeypatch.setattr(record_map, "MAX_LINK_ROWS", 20000)
    own = graph_control_source(
        context=context, framework="A", only_control=world.change.id, db=world.db
    )
    assert [(link["target"], link["value"]) for link in own["links"]] == [
        (f"control:{world.change.id}", 1)
    ]

    # Evidence for a control the Map does not hold, as when a framework has
    # more controls than the Map reads, cannot be drawn and spends nothing.
    graph = record_map._Graph(world.db, context, "A")
    graph.load_records()
    del graph.nodes[f"control:{world.logging.id}"]
    graph.rows_left = 2
    graph.load_evidence()
    assert sorted(link["source"] for link in graph.links.values()) == [
        "source:github",
        "source:jenkins",
    ]
    assert (graph.rows_left, graph.truncated) == (0, False)

    # The count reads no control whole: only what names its guidance link.
    reads = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        reads.append(statement)

    sql_event.listen(world.db.get_bind(), "before_cursor_execute", capture)
    try:
        graph_control_source(context=context, framework="A", db=world.db)
    finally:
        sql_event.remove(world.db.get_bind(), "before_cursor_execute", capture)
    controls = [text for text in reads if "FROM control_items" in text]
    assert controls and not [text for text in controls if "tags" in text]

    # The database returns no more evidence than one table's limit, the
    # heaviest first, and says when there was more.
    monkeypatch.setattr(record_map, "MAX_LINK_ROWS", 1)
    graph, links = evidence(10)
    assert links == [("source:jenkins", 2)]
    assert (graph.rows_left, graph.truncated) == (9, True)
    monkeypatch.setattr(record_map, "MAX_LINK_ROWS", 20000)
    bounded = graph_control_source(
        context=context, framework="A", max_links=1, db=world.db
    )
    assert [(link["source"], link["value"]) for link in bounded["links"]] == [
        ("source:jenkins", 2)
    ]
    assert bounded["truncated"] is True
    fitting = graph_control_source(
        context=context, framework="A", max_links=3, db=world.db
    )
    assert (len(fitting["links"]), fitting["truncated"]) == (3, False)
    # The Visualisations page's own answer is as it was.
    unbounded = graph_control_source(context=context, framework="A", db=world.db)
    assert len(unbounded["links"]) == 3 and "truncated" not in unbounded

    # The count behind the evidence is given a fixed time by the database; the
    # Visualisations page's own count is timed as it was, by its filters.
    def statements(call):
        found = []

        def capture(conn, cursor, statement, parameters, context, executemany):
            found.append(statement)

        sql_event.listen(world.db.get_bind(), "before_cursor_execute", capture)
        try:
            call()
        finally:
            sql_event.remove(world.db.get_bind(), "before_cursor_execute", capture)
        return [text for text in found if "statement_timeout" in text]

    assert record_map.EVIDENCE_BUDGET_MS == 20000
    assert statements(lambda: evidence(10)) == ["SET LOCAL statement_timeout = 20000"]
    world.db.rollback()
    # The Map draws controls of its own, so the count does not read them
    # again for their guidance links.
    reads = []

    def capture_reads(conn, cursor, statement, parameters, context, executemany):
        reads.append(statement)

    sql_event.listen(world.db.get_bind(), "before_cursor_execute", capture_reads)
    try:
        graph = record_map._Graph(world.db, context, "A")
        graph.load_evidence()
    finally:
        sql_event.remove(world.db.get_bind(), "before_cursor_execute", capture_reads)
    assert reads and not [text for text in reads if "control_items.meta" in text]
    world.db.rollback()
    assert (
        statements(
            lambda: graph_control_source(context=context, framework="A", db=world.db)
        )
        == []
    )


def test_a_reader_spends_the_allowance_only_on_what_they_can_see(world, monkeypatch):
    from app.services import record_map
    from mosp.services.context import ChangeContext
    from sqlalchemy import event as sql_event

    def read_all(user, left=None):
        found = []

        def capture(conn, cursor, statement, parameters, context, executemany):
            found.append(statement)

        graph = record_map._Graph(world.db, ChangeContext(actor=user), "A")
        if left is not None:
            graph.rows_left = left
        sql_event.listen(world.db.get_bind(), "before_cursor_execute", capture)
        try:
            graph.load_records()
            graph.load_links()
        finally:
            sql_event.remove(world.db.get_bind(), "before_cursor_execute", capture)
        return graph, "\n".join(found)

    # Only the columns a node shows are read: no document's body, no minutes.
    admin = world.keen.user(role="admin")
    everything, statements = read_all(admin)
    for column in ("content_html", "agenda_minutes_notes", "story_items.note"):
        assert column not in statements, column
    spent_by_admin = record_map.MAX_REQUEST_ROWS - everything.rows_left

    # A reader of the catalogue alone: the tables that join kinds they do not
    # see are not read, and rows naming such kinds are not asked for.
    reader = world.keen.user()
    graph, statements = read_all(reader)
    assert graph.allowed == {
        "control",
        "clause",
        "risk",
        "meeting",
        "incident",
        "audit",
    }
    for table in (
        "isms_swot_links",
        "isms_legal_item_links",
        "story_items",
        "story_control_links",
        "pestle_control_relevance",
        "pestle_clause_relevance",
        "affected_links",
        "isms_person_assets",
        "bookstack_section_evidence",
        "anomalies",
        "anomaly_members",
        "quizzes",
        "quiz_audience",
    ):
        assert f"FROM {table}" not in statements, table
    assert "FROM control_clause_links" in statements
    spent = record_map.MAX_REQUEST_ROWS - graph.rows_left
    assert 0 < spent < spent_by_admin
    assert graph.truncated is False
    # So an allowance no larger than what they can see still shows them all of
    # it; one row fewer and the answer says it is partial.
    exact, _ = read_all(reader, left=spent)
    assert (exact.truncated, sorted(exact.links)) == (False, sorted(graph.links))
    short, _ = read_all(reader, left=spent - 1)
    assert short.truncated is True

    # The tables read whole are read last, so they cannot leave the catalogue
    # and risk relationships short.
    _, statements = read_all(admin)
    order = [
        statements.index(f"FROM {table}")
        for table in (
            "control_clause_links",
            "risk_control_links",
            "story_items",
            "pestle_control_relevance",
            "affected_links",
        )
    ]
    assert order == sorted(order)
    # Relationships between the catalogue of another framework are not read.
    other = record_map._Graph(world.db, ChangeContext(actor=admin), "B")
    other.load_records()
    other.load_links()
    assert other.rows_left > everything.rows_left


def test_what_records_affect_is_read_by_each_links_owner(world, monkeypatch):
    # An uncorrelated IN under OR makes PostgreSQL hash, or past its memory
    # rescan, the whole risk register for every link; each link's risk and
    # PESTLE(E) item is instead an EXISTS keyed on the link.
    from app.services import record_map
    from mosp.services.context import ChangeContext

    graph = record_map._Graph(
        world.db, ChangeContext(actor=world.keen.user("isms.read", "risk.read")), "A"
    )
    read_rows = graph._link_rows
    statements = []

    def seen(query):
        if query.column_descriptions[0]["entity"] is AffectedLink:
            statements.append(
                str(query.statement.compile(compile_kwargs={"literal_binds": True}))
            )
        return read_rows(query)

    monkeypatch.setattr(graph, "_link_rows", seen)
    graph.load_records()
    graph.load_links()
    (sql,) = statements
    assert sql.count("EXISTS") == 2
    assert "= affected_links.risk_id" in sql
    assert "= affected_links.pestle_item_id" in sql
    assert "affected_links.risk_id IN" not in sql
    assert "affected_links.pestle_item_id IN" not in sql


def test_relationships_are_read_only_for_the_audits_and_risks_a_reader_sees(
    world, monkeypatch
):
    from app.services import record_map
    from mosp.services.context import ChangeContext

    def rows_read(user):
        """How many rows of each relationship table one reader's Map read."""
        graph = record_map._Graph(world.db, ChangeContext(actor=user), "A")
        read_rows = graph._link_rows
        found: dict[str, int] = {}

        def counted(query):
            rows = read_rows(query)
            table = query.column_descriptions[0]["entity"].__tablename__
            found[table] = found.get(table, 0) + len(rows)
            return rows

        monkeypatch.setattr(graph, "_link_rows", counted)
        graph.load_records()
        graph.load_links()
        return found

    audit_tables = {
        "audit_scoped_controls",
        "audit_scoped_clauses",
        "audit_findings",
        "audit_attendees",
    }
    incident_tables = {
        "incident_control_links",
        "incident_clause_links",
        "incident_links",
    }
    everything = rows_read(world.keen.user(role="admin"))
    assert all(everything[table] > 0 for table in audit_tables)
    assert everything["affected_links"] == 3

    # An account that attends an audit reads that audit's relationships; one
    # that attends none reads no audit's, though the tables hold them.
    attending = rows_read(world.db.merge(world.owner))
    assert attending["audit_scoped_controls"] > 0 and attending["audit_findings"] > 0
    stranger = rows_read(world.keen.user())
    assert {table: stranger.get(table, 0) for table in audit_tables} == dict.fromkeys(
        audit_tables, 0
    )
    # Likewise for incidents: a reader of every incident reads each one's
    # relationships, a person named on one that one's, and anyone else none.
    assert {table: everything[table] for table in incident_tables} == {
        "incident_control_links": 2,
        "incident_clause_links": 1,
        "incident_links": 4,
    }
    # Links to kinds the reader does not see (here documents and assets) are
    # not read either.
    named = rows_read(world.db.merge(world.responder))
    assert {table: named.get(table, 0) for table in incident_tables} == {
        "incident_control_links": 1,
        "incident_clause_links": 1,
        "incident_links": 2,
    }
    assert {
        table: stranger.get(table, 0) for table in incident_tables
    } == dict.fromkeys(incident_tables, 0)

    # What a risk or a PESTLE(E) item affects is read for those the reader
    # sees: a reader of the ISMS alone sees people and assets, but no risk of
    # theirs and no PESTLE(E) item, and so reads none of it.
    isms = rows_read(world.keen.user("isms.read"))
    assert isms["affected_links"] == 0
    # A reader of risks reads what the risks affect, and with them the
    # PESTLE(E) items a risk reader may open; a reader of PESTLE(E) alone
    # reads what those items affect and nothing of the risks.
    risks = rows_read(world.keen.user("isms.read", "risk.read"))
    pestle = rows_read(world.keen.user("isms.read", "pestle.read"))
    assert (risks["affected_links"], pestle["affected_links"]) == (3, 1)


def test_quizzes_and_anomalies_are_shown_by_the_rules_their_pages_apply(world):
    keen = world.keen  # noqa: F811

    def kinds(data):
        return {kind["key"] for kind in data["kinds"]}

    # quiz.read reads quizzes and the measure each records its results on, but
    # not who a quiz is assigned to, which only quiz managers are told.
    reader = read(keen.client(keen.user("quiz.read", "isms.read")))
    assert labels(reader, "quiz") == ["Phishing awareness"]
    assert [row for row in relations(reader) if row[0] == "Phishing awareness"] == [
        ("Phishing awareness", "results", "uptime", 1)
    ]
    # Without the ISMS, the quiz stands alone.
    alone = read(keen.client(keen.user("quiz.read")))
    assert labels(alone, "quiz") == ["Phishing awareness"]
    assert alone["links"] == []
    manager = read(keen.client(keen.user("quiz.manage", "isms.read")))
    assert [row for row in relations(manager) if row[0] == "Phishing awareness"] == [
        ("Phishing awareness", "assigned", "Ada", 1),
        ("Phishing awareness", "assigned", "Engineering", 1),
        ("Phishing awareness", "results", "uptime", 1),
    ]
    assert "quiz" not in kinds(read(keen.client(keen.user("isms.manage"))))

    # anomaly.read reads anomalies named by the sources that changed, as their
    # own pages name them; the sources join as records only with events.read,
    # and the story and incident made from one only for their readers.
    anomalies = read(keen.client(keen.user("anomaly.read")))
    assert labels(anomalies, "anomaly") == [
        "Drop",
        "GitHub, Jenkins and Okta went quiet",
        "Spike in Jenkins",
    ]
    assert "source" not in kinds(anomalies)
    assert anomalies["links"] == []
    sources = read(keen.client(keen.user("anomaly.read", "events.read")))
    assert relations(sources) == [
        ("GitHub, Jenkins and Okta went quiet", "changed", "GitHub", 1),
        ("GitHub, Jenkins and Okta went quiet", "changed", "Jenkins", 1),
        ("GitHub, Jenkins and Okta went quiet", "changed", "Okta", 1),
        ("Spike in Jenkins", "changed", "Jenkins", 1),
    ]
    # Reading events alone shows no anomaly, and so none of their sources.
    events = read(keen.client(keen.user("events.read")))
    assert "anomaly" not in kinds(events) and events["nodes"] == []
    stories = read(keen.client(keen.user("anomaly.read", "stories.read")))
    assert [row for row in relations(stories) if row[1] == "promoted"] == [
        ("Spike in Jenkins", "promoted", "Outage review", 1)
    ]
    incidents = read(keen.client(keen.user("anomaly.read", "incident.read")))
    assert [row for row in relations(incidents) if row[1] == "promoted"] == [
        ("Spike in Jenkins", "promoted", "Mailbox breach", 1)
    ]
    # Someone named on an incident sees it made from its anomaly; someone
    # named on another incident does not.
    named, other = keen.user("anomaly.read"), keen.user("anomaly.read")
    world.db.add_all(
        [
            IncidentPerson(incident_id=world.breach.id, user_id=named.id, role="sme"),
            IncidentPerson(incident_id=world.hidden.id, user_id=other.id, role="sme"),
        ]
    )
    world.db.commit()
    assert [
        row for row in relations(read(keen.client(named))) if row[1] == "promoted"
    ] == [("Spike in Jenkins", "promoted", "Mailbox breach", 1)]
    assert [
        row for row in relations(read(keen.client(other))) if row[1] == "promoted"
    ] == []
    assert "anomaly" not in kinds(read(keen.client(keen.user("isms.read"))))


def test_a_connection_reads_no_anomaly_and_only_managers_read_an_audience(
    world, monkeypatch
):
    from app.services import record_map
    from mosp.services.context import ChangeContext
    from sqlalchemy import event as sql_event

    # An MCP connection reads no anomaly, whatever its scopes, as no route of
    # theirs serves one to it.
    connection = world.keen.user()
    connection.scope_limited = True
    connection.effective_permission_codes = {"anomaly.read", "events.read"}
    data = record_map.overview(
        context=ChangeContext(actor=connection), framework="A", db=world.db
    )
    assert labels(data, "anomaly") == [] and labels(data, "source") == []

    def statements(user):
        found = []

        def capture(conn, cursor, statement, parameters, context, executemany):
            found.append(statement)

        sql_event.listen(world.db.get_bind(), "before_cursor_execute", capture)
        try:
            graph = record_map._Graph(world.db, ChangeContext(actor=user), "A")
            graph.load_records()
            graph.load_links()
        finally:
            sql_event.remove(world.db.get_bind(), "before_cursor_execute", capture)
        return graph, "\n".join(found)

    # A quiz reader's map does not read who quizzes are assigned to.
    graph, read_sql = statements(world.keen.user("quiz.read", "isms.read"))
    assert "quiz" in graph.allowed and graph.reads_audience is False
    assert "FROM quiz_audience" not in read_sql
    # A manager's reads only the selected framework's quizzes' audience.
    manager = world.keen.user("quiz.manage", "isms.read")
    graph = record_map._Graph(world.db, ChangeContext(actor=manager), "A")
    read_rows = graph._link_rows
    audience = []

    def counted(query):
        rows = read_rows(query)
        if query.column_descriptions[0]["entity"] is QuizAudience:
            audience.extend(rows)
        return rows

    monkeypatch.setattr(graph, "_link_rows", counted)
    graph.load_records()
    graph.load_links()
    assert graph.reads_audience is True
    assert {row.quiz_id for row in audience} == {world.quiz.id}
    assert len(audience) == 2


def test_quizzes_and_anomalies_follow_their_features(world):
    switch(world.admin, quizzes=False, anomalies=False)
    data = read(world.admin)
    keys = [kind["key"] for kind in data["kinds"]]
    assert not {"quiz", "anomaly"} & set(keys)
    # With no anomaly to name them, the sources wait for evidence.
    assert labels(data, "source") == []
    assert not {"results", "assigned", "promoted", "changed"} & {
        link["relation"] for link in data["links"]
    }
    for node in (f"quiz:{world.quiz.id}", f"anomaly:{world.surge.id}"):
        refused = world.admin.get(f"/v1/map/neighbours?framework=A&node={node}")
        assert (refused.status_code, refused.json()) == (
            404,
            {"detail": "Record not available"},
        )
    # Anomaly detection needs the Sources workspace.
    switch(world.admin, anomalies=True, sources=False)
    assert "anomaly" not in [kind["key"] for kind in read(world.admin)["kinds"]]


def test_a_quizs_and_an_anomalys_neighbours(world, monkeypatch):
    from app.services import record_map
    from app.services.graph import graph_control_source

    counted = []

    def counting(**kwargs):
        counted.append(kwargs["scope"].sources)
        return graph_control_source(**kwargs)

    monkeypatch.setattr(record_map, "graph_control_source", counting)

    def near(node, client=world.admin, expect=200):
        return read(client, f"&node={node}", expect, "/v1/map/neighbours")

    # An anomaly's neighbours are the sources that changed, with the evidence
    # each supplies counted for those sources alone, and the records made
    # from it.
    lull = near(f"anomaly:{world.lull.id}")
    assert counted == [("github", "jenkins", "okta")]
    assert relations(lull) == [
        ("GitHub, Jenkins and Okta went quiet", "changed", "GitHub", 1),
        ("GitHub, Jenkins and Okta went quiet", "changed", "Jenkins", 1),
        ("GitHub, Jenkins and Okta went quiet", "changed", "Okta", 1),
    ]
    details = {
        node["label"]: node["detail"]
        for node in lull["nodes"]
        if node["kind"] == "source"
    }
    assert details == {
        "GitHub": "1 mapped events",
        "Jenkins": "2 mapped events",
        "Okta": "",
    }
    # Their evidence comes too, so the page can join them to the controls.
    assert {
        (link["source"], link["value"])
        for link in lull["links"]
        if link["relation"] == "evidence"
    } == {("source:github", 1), ("source:jenkins", 2), ("source:jenkins", 1)}
    surge = near(f"anomaly:{world.surge.id}")
    assert [row for row in relations(surge) if row[0] == "Spike in Jenkins"] == [
        ("Spike in Jenkins", "changed", "Jenkins", 1),
        ("Spike in Jenkins", "promoted", "Mailbox breach", 1),
        ("Spike in Jenkins", "promoted", "Outage review", 1),
    ]
    # One that names no source is returned alone, and counts no evidence:
    # naming none would count every source's.
    counted.clear()
    bare = near(f"anomaly:{world.bare.id}")
    assert ([node["label"] for node in bare["nodes"]], bare["links"]) == (
        ["Drop"],
        [],
    )
    assert counted == []
    # A source that supplies no evidence is there when an anomaly names it.
    assert relations(near("source:okta")) == [
        ("GitHub, Jenkins and Okta went quiet", "changed", "Okta", 1)
    ]

    # A quiz's neighbours are its measure and, for a manager, its audience; a
    # measure reaches its quiz.
    assert relations(near(f"quiz:{world.quiz.id}")) == [
        ("Phishing awareness", "assigned", "Ada", 1),
        ("Phishing awareness", "assigned", "Engineering", 1),
        ("Phishing awareness", "results", "uptime", 1),
    ]
    measure = near(f"effectiveness_measure:{world.measure.id}")
    assert ("Phishing awareness", "results", "uptime", 1) in relations(measure)

    # What the reader cannot open is not available.
    events = world.keen.client(world.keen.user("events.read"))
    isms = world.keen.client(world.keen.user("isms.read"))
    for node, client in (
        ("source:okta", events),
        (f"anomaly:{world.lull.id}", isms),
        (f"quiz:{world.quiz.id}", isms),
        (f"anomaly:{uuid.uuid4()}", world.admin),
    ):
        assert near(node, client, 404) == {"detail": "Record not available"}
