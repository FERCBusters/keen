"""Hostile request values are refused cleanly by the assembled application.

An administrator sends every read hostile query and path parameter values,
other parameters naming real records; a few writes receive wrong JSON types,
boundary values and malformed bodies. Nothing may fail with a server error,
take long enough to suggest injected work, or reflect markup into an HTML
page. The values are chosen deterministically, so a failure repeats.
"""

from __future__ import annotations

import json
import random
import time

import pytest

from tests.test_assembled_authority_regressions import keen as keen  # noqa: F401
from tests.test_assembled_authority_regressions import unsafe
from tests.test_route_access_enforcement import (
    operations,
    request_kwargs,
)
from tests.test_route_access_enforcement import (
    seeded as seeded,  # noqa: F401
)
from tests.test_route_access_enforcement import (
    shipped_configuration as shipped_configuration,  # noqa: F401
)
from tests.timing import measured

# No route does work that takes this long on a test database; an injected
# pg_sleep below does.
SLOW_SECONDS = 10
VALUES = (
    "",
    " ",
    "0",
    "-1",
    "2147483648",
    "99999999999999999999999999",
    "1e309",
    "NaN",
    "true",
    "null",
    "[]",
    "{}",
    "'",
    '"',
    "' OR '1'='1",
    "1;SELECT pg_sleep(30)--",
    "' || pg_sleep(30) || '",
    "%",
    "%00",
    "\x00",
    "‮",
    "../../../../etc/passwd",
    "..%2f..%2f..%2fetc%2fpasswd",
    "%2e%2e%2f",
    "<script>",
    "{{7*7}}",
    "${7*7}",
    "a" * 5000,
    "\U0001f600" * 50,
    "0000-00-00",
    "9999-12-31",
    "0001-01-01",
    "1970-01-01T00:00:00Z",
    "2026-02-30",
    "00000000-0000-0000-0000-000000000000",
    "ffffffff-ffff-ffff-ffff-ffffffffffff",
)
# Values per parameter. Every value is still sent to some parameter of every
# kind, and the seed fixes which.
PER_PARAMETER = 8


def _outcome(response, elapsed, value):
    if response.status_code >= 500:
        return f"server error ({response.status_code})"
    if elapsed > SLOW_SECONDS:
        return f"slow ({elapsed:.1f}s)"
    if (
        response.status_code == 200
        and "html" in response.headers.get("content-type", "")
        and "<" in value
        and value in response.text
    ):
        return "markup reflected"
    return None


def _send(client, method, url, **kwargs):
    # Wall time, since injected work would wait in the database, not here.
    with measured(time.monotonic) as timing:
        response = client.request(method, url, **kwargs)
    return response, timing.seconds


def test_reads_refuse_hostile_parameters_cleanly(keen, seeded):  # noqa: F811
    from app import main

    admin, resolver = seeded
    schema = main.app.openapi()
    reads = {
        key: operation
        for key, operation in sorted(operations(schema).items())
        if key.startswith("GET ")
    }
    rng = random.Random(6)
    findings = []
    sent = 0
    for key, operation in reads.items():
        path = key.split(" ", 1)[1]
        base = request_kwargs(operation, schema).get("params", {})
        for parameter in operation.get("parameters", []):
            name, place = parameter["name"], parameter.get("in")
            if place not in ("query", "path"):
                continue
            # A path segment cannot be empty or hold a NUL byte.
            candidates = [
                v for v in VALUES if place == "query" or (v and "\x00" not in v)
            ]
            for value in rng.sample(candidates, PER_PARAMETER):
                if place == "query":
                    url, params = resolver.fill(path), {**base, name: value}
                else:
                    url, params = resolver.fill(path, **{name: value}), base
                response, elapsed = _send(admin, "GET", url, params=params)
                sent += 1
                outcome = _outcome(response, elapsed, value)
                if outcome:
                    findings.append(f"{key} {place} {name}={value[:24]!r}: {outcome}")
    assert not findings, f"{len(findings)} findings:\n" + "\n".join(findings)
    assert sent > len(reads)


def _nested(depth):
    return "[" * depth + "]" * depth


MALFORMED = (
    b"{",
    b'{"a":',
    b"\xff\xfe\x00",
    _nested(100000).encode(),
    ('{"x":' * 5000 + "1" + "}" * 5000).encode(),
    b'{"username":"' + b"a" * 20000 + b'"}',
    json.dumps({"username": ["list"], "password": {"dict": 1}}).encode(),
    b"1e999999",
    b"NaN",
    b"",
)


@pytest.mark.parametrize(
    "method,path",
    [
        ("PATCH", "/v1/me/preferences"),
        ("POST", "/v1/me/saved-searches"),
        ("POST", "/v1/auth/login"),
        ("POST", "/v1/risks"),
        ("POST", "/v1/comments/entities/risk/00000000-0000-0000-0000-000000000000"),
    ],
)
def test_malformed_json_bodies_are_refused_cleanly(keen, method, path):  # noqa: F811
    signed_in = keen.client(keen.user(role="admin"))
    client = keen.client() if path == "/v1/auth/login" else signed_in
    findings = []
    for index, body in enumerate(MALFORMED):
        headers = {"Content-Type": "application/json"}
        headers.update(
            {"Origin": "https://keen.example"}
            if client is not signed_in
            else unsafe(client)
        )
        response = client.request(method, path, content=body, headers=headers)
        if response.status_code >= 500:
            findings.append((index, response.status_code))
    assert not findings, (path, findings)


WRONG_TYPES = (
    None,
    0,
    -1,
    2**63,
    1e308,
    True,
    [],
    {},
    ["x"],
    {"$ne": 1},
    "x" * 300000,
    "\x00",
    "\U0001f600" * 1000,
)


def test_writes_refuse_wrong_types_and_boundary_values_cleanly(keen, seeded):  # noqa: F811
    admin, _ = seeded
    creates = {
        "/v1/pestle/items": {"type": "Political", "lens": "Internal", "item": "x"},
        "/v1/isms/objectives": {"requirement": "x", "goal": "x"},
        "/v1/audits": {"title": "x"},
        "/v1/isms/vendors": {"name": "x"},
        "/v1/stories": {"title": "x"},
        "/v1/isms/meetings": {"title": "x", "date": "2026-01-01"},
    }
    findings = []
    for path, base in creates.items():
        for field in [*base, "status", "framework", "controls", "items"]:
            for value in WRONG_TYPES:
                body = {**base, field: value}
                response = admin.post(path, json=body, headers=unsafe(admin))
                if response.status_code >= 500:
                    findings.append(
                        f"POST {path} {field}={value!r:.24}: "
                        f"server error ({response.status_code})"
                    )
    assert not findings, f"{len(findings)} findings:\n" + "\n".join(findings)
