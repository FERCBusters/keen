"""Every operation enforces its access rule through the assembled application.

tests/access_policy.py states who may call each operation, and
test_access_policy_inventory.py holds it to the routes. Here one account, whose
permissions change between groups of requests, sends every operation through
the production middleware, real sign-in, CSRF, session storage and permission
resolution:

- reads are sent with each permission set that should be allowed, and must not
  be refused or fail;
- reads and writes are sent with the largest permission sets that should be
  refused, and must be refused (401, 403 or 404);
- writes are never sent with a permission set that should be allowed;
- an account without permissions sees no seeded record anywhere.

Each request names real records where the installation has them, and carries
a minimal valid body, so it reaches the permission check rather than stopping
at validation or a missing record. Operations with rules beyond permissions
(ownership, object visibility) are listed in access_policy.OBJECT_RULES; this
covers only their permission gate, and other tests cover the object rules.
"""

from __future__ import annotations

import itertools
import uuid
from collections import defaultdict
from pathlib import Path

import pytest

from tests import access_policy

# Imported fixtures are discovered by pytest by name.
from tests.test_assembled_authority_regressions import keen as keen  # noqa: F401
from tests.test_assembled_authority_regressions import unsafe

DENIED = {401, 403, 404}
REFUSED = {401, 403}
METHODS = {"get", "post", "put", "patch", "delete"}
# Every seeded text carries this, so a page that shows a seeded record shows it.
MARKER = "keen-access-marker-" + uuid.uuid4().hex[:8]

ID_KEYS = ("id", "ref", "key", "name", "slug", "framework_slug", "control_ref")
# Bodies the schema does not describe fully: these fields are optional in the
# schema but the service requires them before it looks at the record.
BODIES = {
    "POST /v1/comments/entities/{entity_type}/{entity_id}": {"body": "keen-probe"},
}
# Path parameters whose value names a kind of record rather than identifying one.
FIXED_VALUES = {
    "entity_type": "risk",
    "target_type": "risk",
    "version": "1",
    "kind": "books",
}


def operations(schema):
    return {
        f"{method.upper()} {path}": operation
        for path, item in schema["paths"].items()
        for method, operation in item.items()
        if method in METHODS
    }


def _first_identifier(body):
    items = body
    if isinstance(body, dict):
        for key in (
            "items",
            "results",
            "data",
            "controls",
            "clauses",
            "frameworks",
            "groups",
        ):
            if isinstance(body.get(key), list):
                items = body[key]
                break
        else:
            items = [body]
    if not isinstance(items, list):
        return None
    for item in items:
        if not isinstance(item, dict):
            continue
        for key in ID_KEYS:
            value = item.get(key)
            if isinstance(value, (str, int)) and str(value):
                return str(value)
    return None


class Resolver:
    """A real identifier for each path parameter, found by listing its
    collection as an administrator."""

    def __init__(self, admin, known):
        self.admin = admin
        self.known = dict(known)
        self.cache = {}

    def collection_value(self, prefix):
        if prefix not in self.cache:
            response = self.admin.get(prefix)
            self.cache[prefix] = (
                _first_identifier(response.json())
                if response.status_code == 200
                and response.headers.get("content-type", "").startswith(
                    "application/json"
                )
                else None
            )
        return self.cache[prefix]

    def fill(self, path, **given):
        """The path with each parameter named: by ``given``, where it names
        one, otherwise by a real record."""
        out = []
        for part in path.split("/"):
            if not (part.startswith("{") and part.endswith("}")):
                out.append(part)
                continue
            name = part[1:-1]
            if name in given:
                out.append(given[name])
                continue
            prefix = "/".join(out)
            value = (
                self.known.get(prefix)
                or FIXED_VALUES.get(name)
                or (
                    self.known["entity"] if name in ("entity_id", "target_id") else None
                )
                or self.collection_value(prefix)
            )
            if value is None:
                value = str(uuid.uuid4()) if name.endswith("id") else "keen-probe"
            out.append(str(value))
        return "/".join(out)


def _resolve(schema, root):
    seen = 0
    while isinstance(schema, dict) and "$ref" in schema and seen < 20:
        schema = root["components"]["schemas"][schema["$ref"].split("/")[-1]]
        seen += 1
    return schema or {}


def minimal_value(schema, root, depth=0):
    """A value that satisfies a JSON schema's required structure."""
    schema = _resolve(schema, root)
    if depth > 6:
        return None
    for key in ("anyOf", "oneOf", "allOf"):
        if key in schema:
            options = [
                o for o in schema[key] if _resolve(o, root).get("type") != "null"
            ]
            return minimal_value((options or schema[key])[0], root, depth + 1)
    if "enum" in schema:
        return schema["enum"][0]
    kind = schema.get("type")
    if kind == "object" or "properties" in schema:
        return {
            name: minimal_value(value, root, depth + 1)
            for name, value in schema.get("properties", {}).items()
            if name in schema.get("required", [])
        }
    if kind == "array":
        return [
            minimal_value(schema.get("items", {}), root, depth + 1)
            for _ in range(schema.get("minItems", 0))
        ]
    if kind in ("integer", "number"):
        return max(1, schema.get("minimum", 1))
    if kind == "boolean":
        return False
    text = {
        "uuid": str(uuid.uuid4()),
        "date": "2026-01-01",
        "date-time": "2026-01-01T00:00:00Z",
        "email": "keen-probe@example.org",
        "uri": "https://example.org/",
    }.get(schema.get("format"), "keen-probe")
    return text.ljust(schema.get("minLength", 0), "x")


def request_kwargs(operation, root, key=None):
    if key in BODIES:
        return {"json": BODIES[key]}
    kwargs = {}
    query = {
        p["name"]: minimal_value(p.get("schema", {}), root)
        for p in operation.get("parameters", [])
        if p.get("in") == "query" and p.get("required")
    }
    if query:
        kwargs["params"] = query
    content = operation.get("requestBody", {}).get("content", {})
    if "application/json" in content:
        kwargs["json"] = minimal_value(
            content["application/json"].get("schema", {}), root
        )
    elif "multipart/form-data" in content:
        form = _resolve(content["multipart/form-data"].get("schema", {}), root)
        files, data = {}, {}
        for name, field in form.get("properties", {}).items():
            field = _resolve(field, root)
            if field.get("format") == "binary" or field.get("contentMediaType"):
                files[name] = ("keen-probe.txt", b"keen-probe", "text/plain")
            elif name in form.get("required", []):
                data[name] = str(minimal_value(field, root))
        if files:
            kwargs["files"] = files
        if data:
            kwargs["data"] = data
    return kwargs


def denied_sets(alternatives, every):
    """The largest permission sets that satisfy none of the alternatives.

    Each alternative is a set of permissions that together grant access.
    Removing one permission from every alternative leaves a set that must be
    refused; testing the largest such sets checks every other permission too.
    """
    if not alternatives:
        return [frozenset(every)]
    return sorted(
        {
            frozenset(every) - set(removal)
            for removal in itertools.product(*[sorted(a) for a in alternatives])
        },
        key=sorted,
    )


def plan(served):
    """The requests to send, grouped by the permission set they are sent with."""
    every = frozenset(access_policy.PERMISSIONS)
    grouped = defaultdict(list)  # permission set -> [(operation, expectation)]
    for key, rule in access_policy.POLICY.items():
        if rule.kind in ("public", "outside") or key not in served:
            continue
        method = key.split(" ", 1)[0]
        if rule.kind == "signed-in":
            if method == "GET":
                grouped[frozenset()].append((key, "allowed"))
            continue
        if method == "GET":
            for alternative in rule.alternatives:
                grouped[frozenset(alternative)].append((key, "allowed"))
        refused = denied_sets(rule.alternatives, every)
        for codes in refused:
            grouped[codes].append((key, "denied"))
        if frozenset() not in refused:
            grouped[frozenset()].append((key, "denied"))
    return grouped


def test_the_plan_sends_reads_where_allowed_and_everything_where_refused():
    every = sorted(access_policy.PERMISSIONS)
    rule = access_policy.either({"a", "b"}, {"c"})
    # Every way of breaking both alternatives, and nothing narrower.
    assert denied_sets(rule.alternatives, every + ["a", "b", "c"]) == [
        frozenset(every) | {"a"},
        frozenset(every) | {"b"},
    ]
    assert denied_sets((), every) == [frozenset(every)]
    served = {
        "GET /v1/risks": {},
        "POST /v1/risks": {},
        "GET /v1/me": {},
        "POST /v1/auth/login": {},
        "GET /v1/admin/groups": {},
    }
    grouped = plan(served)
    sent = {
        (key, expect, codes) for codes, rows in grouped.items() for key, expect in rows
    }
    # Reads go out with each set that grants them; writes never do.
    assert ("GET /v1/risks", "allowed", frozenset({"risk.read"})) in sent
    assert not any(k == "POST /v1/risks" and e == "allowed" for k, e, _ in sent)
    assert ("POST /v1/risks", "denied", frozenset()) in sent
    assert ("GET /v1/me", "allowed", frozenset()) in sent
    # Administrator routes are refused with every permission held.
    assert ("GET /v1/admin/groups", "denied", frozenset(every)) in sent
    # Public routes and operations the server does not serve are not sent.
    assert not any(k in ("POST /v1/auth/login", "GET /v1/audits") for k, _, _ in sent)


@pytest.fixture
def shipped_configuration(monkeypatch):
    """The configuration files Keen ships, where its image keeps them."""
    from app.core.config import settings

    shipped = Path(__file__).resolve().parents[3] / "config"
    for name, value in settings.model_dump().items():
        if isinstance(value, str) and value.startswith("/app/config/"):
            monkeypatch.setattr(
                settings, name, str(shipped / value.removeprefix("/app/config/"))
            )


@pytest.fixture
def seeded(keen, shipped_configuration):  # noqa: F811
    """One record of each kind, every text carrying MARKER, created by an
    administrator through the API."""
    admin_user = keen.user(role="admin")
    admin = keen.client(admin_user)
    short = f"Probe {MARKER}"
    text = f"Probe text {MARKER}"
    ids = {}

    def create(label, path, body):
        response = admin.post(path, json=body, headers=unsafe(admin))
        assert response.status_code in (200, 201), (path, response.text)
        created = response.json()
        for key in ("id", "risk_id", "audit_id", "item_id", "event_id"):
            if created.get(key):
                ids[label] = str(created[key])
                return
        for key in ("risk", "audit", "item", "objective", "document", "meeting"):
            if isinstance(created.get(key), dict):
                ids[label] = str(created[key]["id"])
                return
        raise AssertionError(f"{path} returned no id")

    create(
        "org_role",
        "/v1/isms/org-nodes",
        {"name": short, "node_type": "role", "description": text},
    )
    create("vendor", "/v1/isms/vendors", {"name": short, "description": text})
    create(
        "risk",
        "/v1/risks",
        {
            "asset_name": short,
            "category_name": short,
            "subcategory_name": short,
            "title": short,
            "risk_types": ["confidentiality"],
            "threat_summary": text,
            "treatment_plan": text,
            "risk_owner_role_id": ids["org_role"],
            "affected": [{"vendor_id": ids["vendor"]}],
        },
    )
    create(
        "pestle",
        "/v1/pestle/items",
        {"type": "Political", "lens": "Internal", "item": text, "rationale": text},
    )
    create(
        "objective",
        "/v1/isms/objectives",
        {"requirement": text, "goal": text, "metric": text, "status": "not_started"},
    )
    create(
        "document",
        "/v1/isms/documents",
        {"title": short, "description": text, "content_html": text},
    )
    create(
        "meeting",
        "/v1/isms/meetings",
        {"title": short, "date": "2026-01-01", "agenda_minutes_notes": text},
    )
    create(
        "story",
        "/v1/stories",
        {
            "title": short,
            "summary": text,
            "items": [{"kind": "risk", "entity_id": ids["risk"], "note": text}],
        },
    )
    create("audit", "/v1/audits", {"title": short, "notes": text})
    create("event", "/v1/admin/diary", {"summary": text, "details": {"note": text}})
    thread = admin.post(
        f"/v1/comments/entities/event/{ids['event']}",
        json={"body": text},
        headers=unsafe(admin),
    )
    assert thread.status_code in (200, 201), thread.text
    known = {
        "/v1/risks": ids["risk"],
        "/v1/pestle/items": ids["pestle"],
        "/v1/isms/objectives": ids["objective"],
        "/v1/isms/documents": ids["document"],
        "/v1/isms/meetings": ids["meeting"],
        "/v1/isms/org-nodes": ids["org_role"],
        "/v1/isms/vendors": ids["vendor"],
        "/v1/stories": ids["story"],
        "/v1/audits": ids["audit"],
        "/v1/events": ids["event"],
        "/v1/comments": thread.json()["thread_id"],
        "entity": ids["risk"],
    }
    return admin, Resolver(admin, known)


def test_the_assembled_application_enforces_every_access_rule(keen, seeded):  # noqa: F811
    from app import main

    admin, resolver = seeded
    schema = main.app.openapi()
    served = operations(schema)
    # Every permission can be granted, as on an installation that has run the
    # migrations and its first sign-in.
    probe = keen.user(*access_policy.PERMISSIONS)
    session = keen.client(probe)

    def grant(codes):
        response = admin.put(
            f"/v1/users/{probe.id}/access",
            json={"explicit_permission_codes": sorted(codes)},
            headers=unsafe(admin),
        )
        assert response.status_code == 200, response.text

    findings = []
    sent = 0
    ordered = sorted(
        plan(served).items(), key=lambda item: (len(item[0]), sorted(item[0]))
    )
    # Writes that should be refused go last, so a wrongly accepted change
    # cannot alter the records later reads depend on.
    for phase in ("GET", "write"):
        for codes, checks in ordered:
            selected = [
                (key, expect)
                for key, expect in checks
                if key.startswith("GET ") == (phase == "GET")
            ]
            if not selected:
                continue
            grant(codes)
            label = ", ".join(sorted(codes)) or "no permissions"
            for key, expect in selected:
                method, path = key.split(" ", 1)
                response = session.request(
                    method,
                    resolver.fill(path),
                    headers=unsafe(session),
                    **request_kwargs(served[key], schema, key),
                )
                sent += 1
                status = response.status_code
                if expect == "allowed" and (status in REFUSED or status >= 500):
                    outcome = "server error" if status >= 500 else "refused"
                    findings.append(f"{key} with {label}: {outcome} ({status})")
                elif expect == "denied" and status not in DENIED:
                    outcome = "server error" if status >= 500 else "accepted"
                    findings.append(f"{key} with {label}: {outcome} ({status})")
                elif expect == "allowed" and not codes and MARKER in response.text:
                    findings.append(f"{key} with {label}: shows a seeded record")
    assert not findings, f"{len(findings)} access findings:\n" + "\n".join(findings)
    # Every rule was sent at least once: a schema or policy change that made
    # the plan empty would otherwise pass.
    assert sent > len(served)
