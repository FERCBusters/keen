"""No answer shows a record its reader cannot open.

tests/access_policy.py states who reads each kind of record by permission
(KIND_READERS), what an MCP connection reads with its scopes
(CONNECTION_KIND_READERS), and who reads a record by being named on it
(NAMED_READERS). Here an administrator creates records of every kind through
the API, related to each other in the ways the API offers, each text carrying
a marker that names the record: ``<label>-T-<tag>`` in names and titles,
``<label>-B-<tag>`` in descriptions, notes, bodies and addresses. A probe
account is named on records in each way NAMED_READERS lists, and holds no
permission. Then every read the API serves is sent:

- by the probe;
- by an account holding each permission alone, through the reads its rule
  admits;
- through the routes MCP tools use, by connections holding one read scope
  each, from an account holding every permission.

A marker of a record its reader does not read, found anywhere in an answer (a
field, a copy kept in another record, a change history), is a finding unless
DELIBERATE lists it with its reason. A copy of a record held elsewhere, as the
Keen Mitigator once kept the people, vendors and assets it suggested in a
risk's context, is found by its marker wherever it is served;
``test_a_copy_of_another_record_is_found`` shows the check finds that defect.

The fields each answer declares in app/services/disclosure.py are checked by
tests/test_disclosure.py; this sweep checks what reaches each reader whatever
an answer declares. A new kind of record joins LABELS, or NOT_SEEDED with its
reason, before this test passes.
"""

from __future__ import annotations

import re
import uuid
from collections import defaultdict
from dataclasses import dataclass

import pytest
from app.security.mcp_tokens import INNER_ROUTES
from app.services import record_types

from tests import access_policy
from tests.test_assembled_authority_regressions import keen as keen  # noqa: F401
from tests.test_assembled_authority_regressions import unsafe
from tests.test_mcp_access import inner
from tests.test_mcp_access import mcp as mcp  # noqa: F401 - fixture
from tests.test_route_access_enforcement import (
    Resolver,
    operations,
    request_kwargs,
)
from tests.test_route_access_enforcement import (
    shipped_configuration as shipped_configuration,  # noqa: F401 - fixture
)

TAG = uuid.uuid4().hex[:10]
MARKER = re.compile(r"([a-z_]+)-([TB])-" + TAG)


def title(label: str) -> str:
    return f"{label}-T-{TAG}"


def body(label: str) -> str:
    return f"{label}-B-{TAG}"


# Each seeded record's label and the kind of record it is.
LABELS = {
    "person": "person",
    "own_person": "person",
    "vendor": "vendor",
    "asset": "asset",
    "owned_asset": "asset",
    "license": "license",
    "document": "document",
    "swot": "swot",
    "role": "org_node",
    "parent_role": "org_node",
    "access_control_matrix": "access_control_matrix",
    "effectiveness_measure": "effectiveness_measure",
    "effectiveness_metric": "effectiveness_metric",
    "objective": "objective",
    "legal_item": "legal_item",
    "meeting": "meeting",
    "event": "event",
    "pestle_item": "pestle_item",
    "risk": "risk",
    "role_risk": "risk",
    # The assets the risks are recorded against, in the asset register.
    "risk_asset": "asset",
    "role_risk_asset": "asset",
    # Categories are one list, for risks and assets alike.
    "asset_category": "category",
    "owned_asset_category": "category",
    "risk_asset_category": "category",
    "role_risk_asset_category": "category",
    "story": "story",
    "incident": "incident",
    "audit": "audit",
    "quiz": "quiz",
}
# The categories of risks and assets are one list, read by readers of either.
CATEGORY_READERS = {"risk", "asset"}
# Text that belongs to another record, read wherever that record is: an
# asset's category, a record's comment threads, and the asset a risk is
# recorded against and the role that owns it, which are part of the risk
# (SECURITY.md).
PARTS_OF = {
    "asset_category": "asset",
    "owned_asset_category": "owned_asset",
    "risk_asset": "risk",
    "risk_asset_category": "risk",
    "role_risk_asset": "role_risk",
    "role_risk_asset_category": "role_risk",
    "role": "role_risk",
    "risk_comment": "risk",
    "event_comment": "event",
    "document_comment": "document",
}
# The records the probe is named on, and its own role and People record.
NAMED = {
    "risk",
    "role_risk",
    "meeting",
    "audit",
    "incident",
    "objective",
    "owned_asset",
    "legal_item",
    "quiz",
    "role",
    "own_person",
}
# Kinds of record the sweep does not create, and why.
NOT_SEEDED = {
    "control": "the catalogue, which every signed-in account reads",
    "clause": "the catalogue, which every signed-in account reads",
    "bookstack_section": "kept from a BookStack server, which the suite does not run",
    "anomaly": (
        "found by Keen in collected evidence; an anomaly names sources and "
        "counts, an accepted disclosure (SECURITY.md)"
    ),
    "quiz_round": "a quiz's round names no record but its quiz",
}
# The records sampled into the audit, by the entity type a sample stores.
SAMPLED = {
    "risk": "risk",
    "pestle_item": "pestle_item",
    "story": "story",
    "swot": "isms_swot",
    "objective": "isms_objective",
    "document": "isms_document",
    "role": "isms_org_node",
    "asset": "isms_asset",
    "access_control_matrix": "isms_access_control_matrix",
    "meeting": "isms_meeting",
    "legal_item": "isms_legal_item",
    "effectiveness_measure": "isms_effectiveness_measure",
    "effectiveness_metric": "isms_effectiveness_metric",
}
# The read scopes a connection can hold.
READ_SCOPES = sorted(
    {
        code
        for rule in access_policy.CONNECTION_KIND_READERS.values()
        for alternative in rule.alternatives
        for code in alternative
    }
)


@dataclass(frozen=True)
class Disclosure:
    reader_of: str  # the label whose readers it reaches
    reason: str


# Markers an answer shows on purpose, by route ("*" for any), label and part.
_MEETING_ROUTES = ("GET /v1/isms/meetings/{meeting_id}", "GET /v1/me/isms-meetings")
_AUDIT_ROUTES = ("GET /v1/audits/{audit_id}", "GET /v1/audits/{audit_id}/scope-map")
_AUDIT_ATTENDEES = ("GET /v1/audits/{audit_id}",)
# What a sample shows of the record sampled, by label: its title and its
# subtitle, a short line such as a risk's threat or a story's summary
# (app/services/audits/samples.py), with the parts of other records they
# name: the asset a risk is recorded against, an asset's category, an access
# control entry's service and the measure a metric belongs to.
SAMPLE_SHOWS = {
    "risk": ("B",),
    "risk_asset": ("T",),
    "pestle_item": ("T",),
    "story": ("T", "B"),
    "swot": ("T", "B"),
    "objective": ("T", "B"),
    "document": ("T",),
    "role": ("T",),
    "asset": ("T",),
    "asset_category": ("T", "B"),
    "access_control_matrix": ("T",),
    "meeting": ("T",),
    "legal_item": ("T", "B"),
    "effectiveness_measure": ("T", "B"),
}
DELIBERATE: dict[tuple[str, str, str], Disclosure] = {
    **{
        ("GET /v1/audits/{audit_id}", label, part): Disclosure(
            "audit",
            "an audit's readers see each sample's title, subtitle and supported "
            "controls (SECURITY.md, accepted risks)",
        )
        for label, parts in SAMPLE_SHOWS.items()
        for part in parts
    },
    **{
        (route, label, "T"): Disclosure(
            "meeting",
            "a meeting names the documents it links and its People records by "
            "title, without their content or addresses (design notes)",
        )
        for route in _MEETING_ROUTES
        for label in ("document", "person", "own_person")
    },
    **{
        (route, label, "T"): Disclosure(
            "audit",
            "an audit's readers see its scoped documents and SWOT items "
            "(SECURITY.md, accepted risks)",
        )
        for route in _AUDIT_ROUTES
        for label in ("document", "swot")
    },
    **{
        (route, "person", "T"): Disclosure(
            "audit",
            "an audit's readers see who attended it, a People record by name, "
            "without its address (SECURITY.md, accepted risks)",
        )
        for route in _AUDIT_ATTENDEES
    },
    **{
        (route, label, "T"): Disclosure(
            "quiz", "a quiz manager assigns people and roles by name"
        )
        for route in ("GET /v1/quizzes/assignees", "GET /v1/quizzes/{quiz_id}")
        for label in ("person", "own_person", "role", "parent_role")
    },
    ("GET /v1/me/isms-role", "parent_role", "T"): Disclosure(
        "role",
        "a role's members see the names of the roles above it, their place in "
        "the organisation chart (SECURITY.md, accepted risks)",
    ),
    ("*", "quiz", "T"): Disclosure(
        "effectiveness_measure",
        "a quiz keeps its rounds' averages in an effectiveness measure named "
        "after it, which ISMS readers read (design notes)",
    ),
}

# Values a path parameter naming a kind of record takes, so that every kind
# each such route serves is read.
EXPANSIONS = {
    "kind": sorted({*record_types.BY_KEY, "books"}),
    "entity_type": sorted({*record_types.BY_KEY, *record_types.BY_ENTITY_TYPE}),
    "target_type": sorted(record_types.BY_KEY),
}


def with_parts(labels: set[str]) -> set[str]:
    """The labels of records read, with the labels of their parts."""
    return labels | {part for part, whole in PARTS_OF.items() if whole in labels}


def readable_labels(kinds: frozenset[str] | set[str]) -> set[str]:
    """The labels of the records whose kinds are read, with their parts."""
    kinds = set(kinds) | ({"category"} if kinds & CATEGORY_READERS else set())
    return with_parts({label for label, kind in LABELS.items() if kind in kinds})


def findings_in(route: str, text: str, readable: set[str]) -> set[str]:
    """Each marker in ``text`` of a record the reader does not read."""
    found = set()
    for label, part in MARKER.findall(text):
        if label in readable:
            continue
        excused = DELIBERATE.get((route, label, part)) or DELIBERATE.get(
            ("*", label, part)
        )
        if excused and excused.reader_of in readable:
            continue
        found.add(f"{label}-{part}")
    return found


def test_a_copy_of_another_record_is_found():
    # A risk's owner reading the Mitigator's suggestions of a person and a
    # vendor kept in the risk's context, as risks saved before the fix hold.
    copied = (
        '{"title": "' + title("risk") + '", "mitigator_context": '
        '{"affected_suggestions": [{"label": "' + title("person") + '"}, '
        '{"label": "' + title("vendor") + '"}]}}'
    )
    owner = with_parts(NAMED)
    assert findings_in("GET /v1/risks/{risk_id}", copied, owner) == {
        "person-T",
        "vendor-T",
    }
    # An account holding risk.read reads those registers too.
    reader = readable_labels(access_policy.kinds_read({"risk.read"}))
    assert findings_in("GET /v1/risks/{risk_id}", copied, reader) == set()


def test_deliberate_disclosures_reach_only_readers_of_their_record():
    shown = title("document")
    attendee = with_parts({"meeting"})
    assert findings_in(_MEETING_ROUTES[0], shown, attendee) == set()
    # A document's content, another route, or a reader not on the meeting.
    assert findings_in(_MEETING_ROUTES[0], body("document"), attendee) == {"document-B"}
    assert findings_in("GET /v1/stories/{story_id}", shown, attendee) == {"document-T"}
    assert findings_in(_MEETING_ROUTES[0], shown, readable_labels(set())) == {
        "document-T"
    }
    # A sample's subtitle reaches the audit's readers on the audit alone, and
    # what a sample does not show, such as a PESTLE(E) item's rationale, not
    # even there.
    auditor = with_parts({"audit"})
    assert findings_in(_AUDIT_ROUTES[0], body("story"), auditor) == set()
    assert findings_in(_AUDIT_ROUTES[1], body("story"), auditor) == {"story-B"}
    assert findings_in(_AUDIT_ROUTES[0], body("pestle_item"), auditor) == {
        "pestle_item-B"
    }
    assert findings_in(_AUDIT_ROUTES[0], body("story"), readable_labels(set())) == {
        "story-B"
    }
    # A role's members read the names above it, not their descriptions.
    member = with_parts({"role"})
    assert findings_in("GET /v1/me/isms-role", title("parent_role"), member) == set()
    assert findings_in("GET /v1/me/isms-role", body("parent_role"), member) == {
        "parent_role-B"
    }
    # A record's parts reach the readers of the record.
    assert (
        findings_in("GET /v1/risks", title("risk_asset"), with_parts({"risk"})) == set()
    )
    assert findings_in("GET /v1/risks", title("risk_asset"), set()) == {"risk_asset-T"}


def test_every_kind_of_record_is_seeded_or_explained():
    seeded = set(LABELS.values()) - {"category"}
    assert seeded | set(NOT_SEEDED) == set(record_types.BY_KEY)
    assert not seeded & set(NOT_SEEDED)
    assert set(PARTS_OF.values()) <= set(LABELS)
    assert NAMED <= set(LABELS)
    assert {
        access_policy.NAMED_READERS[way] for way in access_policy.NAMED_READERS
    } <= {LABELS[label] for label in NAMED}


class World:
    """The seeded records, the probe, and the addresses of every read."""

    def __init__(self, keen, schema):  # noqa: F811
        self.keen = keen
        self.schema = schema
        self.served = operations(schema)
        self.admin = keen.client(keen.user(role="admin"))
        self.probe = keen.user()
        self.ids: dict[str, str] = {}
        self.named: set[str] = set()

    def send(self, path, payload, method="post"):
        response = self.admin.request(
            method, path, json=payload, headers=unsafe(self.admin)
        )
        assert response.status_code in (200, 201), (path, response.text)
        return response.json()

    def create(self, label, path, payload):
        data = self.send(path, payload)
        for key in ("id", "risk_id", "audit_id", "item_id", "event_id"):
            if data.get(key):
                self.ids[label] = str(data[key])
                return
        for key in ("item", "objective", "document", "meeting", "incident", "story"):
            if isinstance(data.get(key), dict):
                self.ids[label] = str(data[key]["id"])
                return
        raise AssertionError((path, data))

    def seed(self):
        ids, probe = self.ids, str(self.probe.id)
        self.create(
            "parent_role",
            "/v1/isms/org-nodes",
            {
                "name": title("parent_role"),
                "node_type": "team",
                "description": body("parent_role"),
            },
        )
        self.create(
            "role",
            "/v1/isms/org-nodes",
            {
                "name": title("role"),
                "node_type": "role",
                "description": body("role"),
                "parent_id": ids["parent_role"],
                "user_ids": [probe],
            },
        )
        self.create(
            "person",
            "/v1/isms/people",
            {
                "name": title("person"),
                "position": body("person"),
                "notes": body("person"),
                "email": body("person") + "@example.org",
            },
        )
        self.create(
            "own_person",
            "/v1/isms/people",
            {
                "name": title("own_person"),
                "email": body("own_person") + "@example.org",
                "user_id": probe,
            },
        )
        self.create(
            "vendor",
            "/v1/isms/vendors",
            {"name": title("vendor"), "description": body("vendor")},
        )
        self.create(
            "license",
            "/v1/isms/licenses",
            {"name": title("license"), "description": body("license")},
        )
        self.create(
            "asset",
            "/v1/isms/assets",
            {
                "asset": title("asset"),
                "description": body("asset"),
                "category_name": title("asset_category"),
                "subcategory_name": body("asset_category"),
            },
        )
        self.create(
            "owned_asset",
            "/v1/isms/assets",
            {
                "asset": title("owned_asset"),
                "description": body("owned_asset"),
                "category_name": title("owned_asset_category"),
                "subcategory_name": body("owned_asset_category"),
                "owner_org_node_id": ids["role"],
                "vendor_id": ids["vendor"],
                "license_id": ids["license"],
                "quantity": 5,
            },
        )
        self.named.add("member of an asset's owning role")
        self.send(
            f"/v1/isms/people/{ids['person']}",
            {
                "name": title("person"),
                "position": body("person"),
                "notes": body("person"),
                "email": body("person") + "@example.org",
                "asset_ids": [ids["owned_asset"]],
            },
            method="patch",
        )
        # The probe owns the document, whose review is overdue, so it holds a
        # notification of a document it cannot open.
        self.create(
            "document",
            "/v1/isms/documents",
            {
                "title": title("document"),
                "description": body("document"),
                "content_html": body("document"),
                "owner_user_id": probe,
                "review_due_on": "2020-01-01",
            },
        )
        self.create(
            "swot",
            "/v1/isms/swot",
            {"title": title("swot"), "description": body("swot"), "kind": "strength"},
        )
        self.create(
            "access_control_matrix",
            "/v1/isms/access-control-matrix",
            {
                "task_action": title("access_control_matrix"),
                "notes": body("access_control_matrix"),
                "service_asset_id": ids["asset"],
                "role_org_node_ids": [ids["role"]],
            },
        )
        self.create(
            "effectiveness_measure",
            "/v1/isms/effectiveness-measures",
            {
                "metric_key": "m" + TAG,
                "summary": title("effectiveness_measure"),
                "description": body("effectiveness_measure"),
                "owner_user_id": probe,
            },
        )
        self.create(
            "effectiveness_metric",
            f"/v1/isms/effectiveness-measures/{ids['effectiveness_measure']}/metrics",
            {
                "metric_value": 1,
                "source_title": title("effectiveness_metric"),
                "notes": body("effectiveness_metric"),
            },
        )
        self.create(
            "event",
            "/v1/admin/diary",
            {"summary": title("event"), "details": {"note": body("event")}},
        )
        affected = [
            {"person_id": ids["person"]},
            {"vendor_id": ids["vendor"]},
            {"asset_id": ids["asset"]},
        ]
        self.create(
            "pestle_item",
            "/v1/pestle/items",
            {
                "type": "Political",
                "lens": "Internal",
                "item": title("pestle_item"),
                "rationale": body("pestle_item"),
                "affected": affected,
            },
        )
        # A context naming other records, as the Mitigator once kept them.
        copied = {
            "source": "keen_mitigator",
            "affected_suggestions": [
                {"kind": "person", "id": ids["person"], "label": title("person")},
                {"kind": "vendor", "id": ids["vendor"], "label": title("vendor")},
            ],
        }
        self.create(
            "risk",
            "/v1/risks",
            {
                "asset_name": title("risk_asset"),
                "category_name": title("risk_asset_category"),
                "subcategory_name": body("risk_asset_category"),
                "title": title("risk"),
                "threat_summary": body("risk"),
                "note": body("risk"),
                "risk_owner_user_id": probe,
                "affected": affected,
                "mitigator_context": copied,
            },
        )
        self.named.add("risk owner")
        # Its history records changes to what it affects.
        self.send(
            f"/v1/risks/{ids['risk']}",
            {"affected": affected[:1], "mitigator_context": copied},
            method="patch",
        )
        self.create(
            "role_risk",
            "/v1/risks",
            {
                "asset_name": title("role_risk_asset"),
                "category_name": title("role_risk_asset_category"),
                "subcategory_name": body("role_risk_asset_category"),
                "title": title("role_risk"),
                "threat_summary": body("role_risk"),
                "risk_owner_role_id": ids["role"],
                "affected": affected,
            },
        )
        self.named.add("member of a role that owns a risk")
        self.create(
            "objective",
            "/v1/isms/objectives",
            {
                "requirement": title("objective"),
                "goal": body("objective"),
                "owner_user_id": probe,
                "status": "not_started",
            },
        )
        self.named.add("objective owner")
        self.create(
            "legal_item",
            "/v1/isms/legal-register",
            {
                "title": title("legal_item"),
                "requirement": body("legal_item"),
                "owner_user_id": probe,
                # Overdue, so the probe holds a notification of it too.
                "next_assessment_date": "2020-01-01",
                "links": [
                    {"target_type": kind, "target_id": ids[kind]}
                    for kind in ("document", "asset", "risk", "swot")
                ],
            },
        )
        self.named.add("legal item owner")
        self.send(
            f"/v1/isms/swot/{ids['swot']}",
            {
                "expected_version": 1,
                "links": [
                    {"target_type": "risk", "target_id": ids["risk"]},
                    {"target_type": "person", "target_id": ids["person"]},
                ],
            },
            method="patch",
        )
        # A meeting keeps the name and address of a People record deleted
        # after it was put on the meeting.
        gone = self.send(
            "/v1/isms/people",
            {"name": title("person"), "email": body("person") + "-gone@example.org"},
        )["id"]
        self.create(
            "meeting",
            "/v1/isms/meetings",
            {
                "title": title("meeting"),
                "date": "2026-01-01",
                "agenda_minutes_notes": body("meeting"),
                "attendee_user_ids": [probe],
                "attendee_person_ids": [ids["person"], gone],
                "links": [
                    {"link_type": "isms_document", "document_id": ids["document"]}
                ],
            },
        )
        deleted = self.admin.delete(
            f"/v1/isms/people/{gone}", headers=unsafe(self.admin)
        )
        assert deleted.status_code == 204, deleted.text
        self.named.add("meeting attendee")
        self.send(
            "/v1/isms/meetings",
            {
                "title": title("meeting"),
                "date": "2026-01-02",
                "agenda_minutes_notes": body("meeting"),
                "apology_person_ids": [ids["own_person"], ids["person"]],
            },
        )
        self.named.add("meeting attendee through a People record")
        self.create(
            "story",
            "/v1/stories",
            {
                "title": title("story"),
                "summary": body("story"),
                "items": [
                    {"kind": "risk", "entity_id": ids["risk"], "note": body("story")},
                    {"kind": "document", "entity_id": ids["document"]},
                    {"kind": "event", "entity_id": ids["event"]},
                    {"kind": "person", "entity_id": ids["person"]},
                    {"kind": "legal_item", "entity_id": ids["legal_item"]},
                ],
            },
        )
        self.create(
            "incident",
            "/v1/incidents",
            {
                "title": title("incident"),
                "notes": body("incident"),
                "sme_user_ids": [probe],
                "relationships": [
                    {"target_type": kind, "target_id": ids[kind]}
                    for kind in ("document", "asset", "risk")
                ],
                "story_ids": [ids["story"]],
                "event_ids": [ids["event"]],
            },
        )
        self.named.add("incident coordinator, expert or participant")
        self.create(
            "audit",
            "/v1/audits",
            {
                "title": title("audit"),
                "notes": body("audit"),
                "attendees": [{"user_id": probe}, {"person_id": ids["person"]}],
                "documents": [ids["document"]],
                "swot_ids": [ids["swot"]],
            },
        )
        self.named.add("audit attendee")
        for label, entity_type in SAMPLED.items():
            self.send(
                f"/v1/audits/{ids['audit']}/evidence",
                {"entity_type": entity_type, "entity_id": ids[label]},
            )
        self.create(
            "quiz", "/v1/quizzes", {"title": title("quiz"), "description": body("quiz")}
        )
        self.send(
            f"/v1/quizzes/{ids['quiz']}/audience", {"user_ids": [probe]}, method="put"
        )
        self.named.add("quiz participant")
        threads = {
            label: self.send(
                f"/v1/comments/entities/{kind}/{ids[label.removesuffix('_comment')]}",
                {"body": body(label)},
            )["thread_id"]
            for label, kind in (
                ("risk_comment", "risk"),
                ("event_comment", "event"),
                ("document_comment", "isms_document"),
            )
        }
        self.resolver = Resolver(
            self.admin,
            {
                "/v1/risks": ids["risk"],
                "/v1/pestle/items": ids["pestle_item"],
                "/v1/isms/objectives": ids["objective"],
                "/v1/isms/documents": ids["document"],
                "/v1/isms/meetings": ids["meeting"],
                "/v1/isms/vendors": ids["vendor"],
                "/v1/isms/people": ids["person"],
                "/v1/isms/assets": ids["owned_asset"],
                "/v1/isms/licenses": ids["license"],
                "/v1/isms/swot": ids["swot"],
                "/v1/isms/legal-register": ids["legal_item"],
                "/v1/isms/effectiveness-measures": ids["effectiveness_measure"],
                "/v1/isms/effectiveness-metrics": ids["effectiveness_metric"],
                "/v1/isms/access-control-matrix": ids["access_control_matrix"],
                "/v1/stories": ids["story"],
                "/v1/audits": ids["audit"],
                "/v1/events": ids["event"],
                "/v1/incidents": ids["incident"],
                "/v1/quizzes": ids["quiz"],
                "/v1/comments": threads["risk_comment"],
                "entity": ids["risk"],
            },
        )

    def urls(self, path: str):
        """Each address to read for a route pattern, every kind a kind
        parameter takes included, with the seeded record of that kind."""
        names = re.findall(r"{([a-z_]+)}", path)
        expand = [name for name in names if name in EXPANSIONS]
        if not expand:
            yield self.resolver.fill(path)
            return
        for value in EXPANSIONS[expand[0]]:
            given = {expand[0]: value}
            kind = record_types.BY_KEY.get(value) or record_types.BY_ENTITY_TYPE.get(
                value
            )
            label = next(
                (seeded for seeded, k in LABELS.items() if kind and k == kind.key), None
            )
            for name in names:
                if name in ("entity_id", "target_id") and label in self.ids:
                    given[name] = self.ids[label]
            yield self.resolver.fill(path, **given)

    def params(self, route: str):
        return request_kwargs(self.served[route], self.schema, route).get("params")


def sweep(world, send, routes, readable):
    """Send every read; the markers of records ``readable`` leaves out, by route."""
    found = defaultdict(set)
    sent = 0
    for route in routes:
        for url in world.urls(route.split(" ", 1)[1]):
            response = send(url, world.params(route))
            sent += 1
            if response.status_code >= 500:
                found[route].add(f"server error {response.status_code} at {url}")
            found[route] |= findings_in(route, response.text, readable)
    return {route: kinds for route, kinds in found.items() if kinds}, sent


def _report(findings):
    return "\n".join(
        f"{who}: {route} shows {sorted(kinds)}"
        for who, routes in findings.items()
        for route, kinds in sorted(routes.items())
    )


@pytest.fixture
def world(keen, mcp, shipped_configuration):  # noqa: F811
    from app import main

    seeded = World(keen, main.app.openapi())
    seeded.seed()
    return seeded


def test_no_answer_shows_a_record_its_reader_cannot_open(world, mcp, keen):  # noqa: F811
    assert world.named == set(access_policy.NAMED_READERS)
    reads = [
        route
        for route, rule in access_policy.POLICY.items()
        if route.startswith("GET ")
        and route in world.served
        and rule.kind not in ("public", "outside", "admin")
    ]
    findings = {}
    total = 0

    def by(client):
        return lambda url, params: client.get(url, params=params)

    # The probe holds no permission and reads what it is named on.
    found, sent = sweep(world, by(keen.client(world.probe)), reads, with_parts(NAMED))
    findings["named on records"] = found
    total += sent

    # Each permission alone, through the reads its rule admits, by one account
    # whose permissions change between them. Creating it with every
    # permission records each, as an installation's migrations do.
    holder = keen.user(*access_policy.PERMISSIONS)
    client = keen.client(holder)
    for code in access_policy.PERMISSIONS:
        granted = world.admin.put(
            f"/v1/users/{holder.id}/access",
            json={"explicit_permission_codes": [code]},
            headers=unsafe(world.admin),
        )
        assert granted.status_code == 200, granted.text
        admitted = [
            route
            for route in reads
            if access_policy.POLICY[route].kind == "signed-in"
            or any(
                alternative <= {code}
                for alternative in access_policy.POLICY[route].alternatives
            )
        ]
        found, sent = sweep(
            world,
            by(client),
            admitted,
            readable_labels(access_policy.kinds_read({code})),
        )
        findings[code] = found
        total += sent

    # Connections holding one read scope each, from an account holding every
    # permission, through the routes the tools read: a scope reads its domain.
    granted = world.admin.put(
        f"/v1/users/{holder.id}/access",
        json={"explicit_permission_codes": list(access_policy.PERMISSIONS)},
        headers=unsafe(world.admin),
    )
    assert granted.status_code == 200, granted.text
    tool_reads = []
    for (method, path), scope in INNER_ROUTES.items():
        route = "GET " + path.replace(":uuid}", "}")
        if method == "GET" and scope is None:
            tool_reads.append(route)
    for scope in READ_SCOPES:
        token = mcp.connect(holder, [scope]).access_token
        found, sent = sweep(
            world,
            lambda url, params, token=token: inner(url, token, params=params),
            tool_reads,
            readable_labels(
                access_policy.kinds_read({scope}, access_policy.CONNECTION_KIND_READERS)
            ),
        )
        findings[f"connection with {scope}"] = found
        total += sent

    findings = {who: routes for who, routes in findings.items() if routes}
    assert not findings, _report(findings)
    # Every read was sent: a schema or policy change that emptied the plan
    # would otherwise pass.
    assert total > len(reads) + len(tool_reads) * len(READ_SCOPES)
