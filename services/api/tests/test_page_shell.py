"""The page shell and the page checks nginx makes, through the assembled app."""

import pytest
from app.core.config import settings
from app.db.models import Framework, ManagedConfiguration, Permission
from app.security import demo
from app.services import shell
from mosp.security.permissions import bump_authz_versions

from tests.test_assembled_authority_regressions import (
    keen,  # noqa: F401
    unsafe,
)

PARTS = {
    "me": "/v1/me",
    "frameworks": "/v1/frameworks",
    "saved_searches": "/v1/me/saved-searches",
}


@pytest.fixture
def world(keen):  # noqa: F811 - fixture imported above
    keen.db.add_all([Framework(slug="A"), Framework(slug="B")])
    keen.db.commit()
    return keen


def _features(admin, **changes):
    current = admin.get("/v1/admin/features").json()["version"]
    response = admin.put(
        "/v1/admin/features",
        json={"version": current, "changes": changes},
        headers=unsafe(admin),
    )
    assert response.status_code == 200, response.text


def _version(client, path="/v1/auth/page"):
    response = client.get(path)
    assert response.status_code == 204, response.text
    return response.headers["X-Keen-Shell"]


@pytest.mark.parametrize("role", ["normal", "admin"])
def test_the_shell_answers_as_each_request_does_alone(world, role):
    client = world.client(world.user("risk.read", role=role))
    unsafe_headers = unsafe(client)
    client.post(
        "/v1/me/saved-searches",
        json={"name": "Deploys", "url": "/events.html?q=deploy"},
        headers=unsafe_headers,
    )
    page = client.get("/v1/me/shell").json()
    for part, path in PARTS.items():
        assert page[part] == client.get(path).json(), part
    bell = {
        "/api/v1/me/inbox/summary",
        "/api/v1/comments/summary",
        *(["/api/v1/admin/rule-suggestions/summary"] if role == "admin" else []),
    }
    assert set(page["bell"]) == bell
    for path, counts in page["bell"].items():
        assert counts == client.get(path.removeprefix("/api")).json(), path
    assert page["version"] == _version(client)


def test_the_bell_leaves_out_what_a_switched_off_feature_refuses(world):
    admin = world.client(world.user(role="admin"))
    _features(admin, comments=False, evidence=False)
    page = admin.get("/v1/me/shell").json()
    assert set(page["bell"]) == {"/api/v1/me/inbox/summary"}
    assert admin.get("/v1/comments/summary").status_code in (403, 404)


def test_the_navigation_version_changes_with_what_the_navigation_shows(world):
    admin_user = world.user(role="admin")
    admin = world.client(admin_user)
    person = world.user("risk.read")
    client = world.client(person)
    first = _version(client)
    # Counts and saved searches are not drawn from: they leave it alone.
    client.post(
        "/v1/me/saved-searches",
        json={"name": "Deploys", "url": "/events.html?q=deploy"},
        headers=unsafe(client),
    )
    assert _version(client) == first

    _features(admin, comments=False)
    switched_off = _version(client)
    assert switched_off != first

    # A permission granted as administration grants it: the account's
    # sessions take up the change with their next request.
    person.permissions.append(
        world.db.query(Permission).filter_by(code="incident.read").one_or_none()
        or Permission(code="incident.read", description="incident.read")
    )
    bump_authz_versions(world.db, [person.id])
    world.db.commit()
    granted = _version(client)
    assert granted not in (first, switched_off)

    world.db.add(
        ManagedConfiguration(
            name="organisation-frameworks",
            version=1,
            document={"enabled": ["A"], "default": "A"},
        )
    )
    world.db.commit()
    assert _version(client) not in (first, switched_off, granted)
    # Each account's navigation has its own version.
    assert _version(admin, "/v1/auth/page-admin") != _version(client)


def test_the_page_checks_refuse_as_the_auth_checks_do(world, monkeypatch):
    anonymous = world.client()
    person = world.client(world.user())
    admin = world.client(world.user(role="admin"))
    for path in ("/v1/auth/page", "/v1/auth/page-admin"):
        assert anonymous.get(path).status_code == 401
    assert person.get("/v1/auth/page-admin").status_code == 403
    assert _version(person) and _version(admin, "/v1/auth/page-admin")
    assert anonymous.get("/v1/me/shell").status_code == 401

    # An ended demonstration sends the browser to sign in from every page check.
    monkeypatch.setattr(settings, "demo_mode", True)
    monkeypatch.setattr(demo, "demo_expired", lambda: True)
    for path in demo.PAGE_CHECKS:
        assert person.get(path).status_code == 401, path
    assert person.get("/v1/me/shell").status_code == 410


def test_a_version_is_a_digest_of_what_it_is_drawn_from():
    drawn = {"me": {"user": "ada", "is_admin": False}, "frameworks": {"items": []}}
    assert shell.version(drawn) == shell.version(
        {"frameworks": {"items": []}, "me": {"is_admin": False, "user": "ada"}}
    )
    assert shell.version(drawn) != shell.version({**drawn, "me": {"user": "ada"}})
    assert len(shell.version(drawn)) == 32
