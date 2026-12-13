"""Every served route has a declared access rule.

tests/access_policy.py states who may call each operation, and
test_route_access_enforcement.py checks the assembled application against it.
This test fails as soon as a route is added, removed or made public without
updating that file, so the decision is made when the route is written.
"""

import re

from fastapi.routing import APIRoute, APIWebSocketRoute

from tests import access_policy
from tests.source_tree import SOURCES


def _policy():
    return access_policy


def _pattern(path):
    # The schema writes {ref:path} as {ref}; the policy uses the schema's form.
    return re.sub(r"\{(\w+):[^}]+\}", r"{\1}", path)


def _served(routes, prefix=""):
    for route in routes:
        if isinstance(route, APIRoute):
            for method in route.methods:
                yield f"{method} {_pattern(prefix + route.path)}"
        elif isinstance(route, APIWebSocketRoute):
            yield f"WEBSOCKET {_pattern(prefix + route.path)}"
        elif hasattr(route, "original_router"):
            context = getattr(route, "include_context", None)
            yield from _served(
                route.original_router.routes,
                prefix + (getattr(context, "prefix", "") or ""),
            )
        elif hasattr(route, "routes"):
            yield from _served(route.routes, prefix + getattr(route, "path", ""))
        else:
            raise AssertionError(f"Unrecognised route type {type(route).__name__}")


def test_every_served_route_has_an_access_rule():
    from app import main

    policy = _policy()
    served = set(_served(main.app.routes))
    assert len(served) > 300  # the walk reached the included routers
    missing = sorted(served - set(policy.POLICY))
    stale = sorted(set(policy.POLICY) - served)
    assert missing == [], f"Give these routes a rule in access_policy.py: {missing}"
    assert stale == [], f"Remove rules for routes that no longer exist: {stale}"


def test_public_rules_match_the_route_policy():
    from mosp.security.route_policy import policy as route_policy

    policy = _policy()
    public = {
        f"{m} {p}" for m, paths in route_policy().public.routes.items() for p in paths
    }
    declared = {k for k, rule in policy.POLICY.items() if rule.kind == "public"}
    assert declared == public


def test_rules_cover_every_permission_the_application_checks():
    policy = _policy()
    known = set(policy.PERMISSIONS)
    for key, rule in policy.POLICY.items():
        for alternative in rule.alternatives:
            assert alternative <= known, (key, sorted(alternative - known))
    # A permission code the application checks but the policy does not know
    # would never be granted to the probe account, so its gate would go untested.
    pattern = re.compile(r"[\"']([a-z_]+\.(?:read|manage|admin|create|delete))[\"']")
    app_dir = SOURCES
    used = {
        match
        for path in app_dir.rglob("*.py")
        for match in pattern.findall(path.read_text())
    }
    assert used <= known, sorted(used - known)


def test_policy_implications_match_permission_resolution():
    from app.security.permissions import PERMISSION_IMPLICATIONS

    policy = _policy()
    assert policy.IMPLIED_PERMISSIONS == PERMISSION_IMPLICATIONS
    # A rule admits the holders of a permission that implies the one it names.
    events = set(policy.POLICY["GET /v1/events"].alternatives)
    assert events == {
        frozenset({code}) for code in ("events.read", *PERMISSION_IMPLICATIONS)
    }
    sampling = policy.POLICY["POST /v1/audits/{audit_id}/evidence"].alternatives
    assert sampling == (frozenset({"audits.admin"}),)
    assert policy.POLICY["GET /v1/admin/entity-changelog"].kind == "admin"
    assert policy.POLICY["GET /v1/auth/check-admin"].kind == "admin"
