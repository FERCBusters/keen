"""Regression tests for the release security review; all upstreams are synthetic."""

import asyncio
import io
import socket
import ssl
import subprocess
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import app.services.artifacts as artifacts_operations
import httpx2 as httpx
import pytest
from app.core.config import settings
from app.ingest import bookstack, forgejo, gitea, gitea_compatible, http
from app.integrations import transport as custom
from app.services.isms.schemas import (
    DocumentPayload,
    EffectivenessMetricEntryPayload,
    MeetingLinkPayload,
)
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from mosp.security.request_limits import RequestBodyLimitMiddleware
from mosp.services.errors import DomainError
from pydantic import ValidationError
from starlette.requests import Request

from tests.timing import measured


def tls_certificate(tmp_path, hostname="feed.example"):
    """A self-signed certificate and key for a local TLS peer."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, hostname)])
    now = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(hostname)]), False)
        .sign(key, hashes.SHA256())
    )
    certfile = tmp_path / "cert.pem"
    keyfile = tmp_path / "key.pem"
    certfile.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    keyfile.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return certfile, keyfile


async def body_request(chunks, headers=(), path="/v1/agents/enroll"):
    seen = []
    sent = []
    messages = iter(
        [
            {"type": "http.request", "body": c, "more_body": i < len(chunks) - 1}
            for i, c in enumerate(chunks)
        ]
    )

    async def receive():
        return next(messages)

    async def send(message):
        sent.append(message)

    async def endpoint(scope, receive, send):
        while True:
            message = await receive()
            seen.append(message["body"])
            if not message["more_body"]:
                break
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    await RequestBodyLimitMiddleware(endpoint)(
        {"type": "http", "path": path, "headers": headers}, receive, send
    )
    return sent[0]["status"], b"".join(seen)


@pytest.mark.parametrize(
    "headers", [[], [(b"content-length", b"1")], [(b"transfer-encoding", b"chunked")]]
)
def test_limits_count_bytes_before_endpoint_can_write(headers):
    assert asyncio.run(body_request([b"a" * 8192, b"b" * 8193], headers)) == (413, b"")


@pytest.mark.parametrize(
    "length,status",
    [(b"-1", 400), (b"abc", 400), (b"999999999999999999999999999", 413)],
)
def test_invalid_or_excessive_length_rejected_without_reading(length, status):
    assert asyncio.run(body_request([], [(b"content-length", length)])) == (status, b"")


def test_streamed_body_and_empty_body_replayed_exactly():
    data = b"x" * (1024 * 1024 + 17)  # includes disk spool and multiple replay chunks
    assert asyncio.run(
        body_request([data[:17], data[17:]], path="/v1/isms/documents")
    ) == (200, data)
    assert asyncio.run(body_request([b""])) == (200, b"")


def dns(monkeypatch, addresses):
    monkeypatch.setattr(
        http.socket,
        "getaddrinfo",
        lambda *a, **kw: [
            (
                socket.AF_INET6 if ":" in ip else socket.AF_INET,
                socket.SOCK_STREAM,
                6,
                "",
                (ip, 443),
            )
            for ip in addresses
        ],
    )


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "169.254.169.254",
        "::1",
        "::ffff:127.0.0.1",
        "::ffff:169.254.169.254",
        "224.0.0.1",
        "0.0.0.0",
    ],
)
def test_transport_rejects_prohibited_addresses(monkeypatch, address):
    monkeypatch.setattr(settings, "ingestion_allowed_cidrs", "")
    dns(monkeypatch, [address])
    transport = http.IngestionTransport()
    with pytest.raises(
        ValueError, match="^Ingestion destination address is prohibited$"
    ):
        transport.handle_request(httpx.Request("GET", "https://feed.example/rss"))
    transport.close()


@pytest.mark.parametrize(
    "restriction,problem",
    [
        ("not-a-cidr", "'not-a-cidr' does not appear to be an IPv4 or IPv6 network"),
        ("10.2.0.0/16", "Ingestion destination is outside the approved networks"),
        ("", None),
    ],
)
def test_cidr_policy_is_fail_closed_and_mapped_addresses_normalised(
    monkeypatch, restriction, problem
):
    dns(monkeypatch, ["::ffff:10.1.2.3"])
    monkeypatch.setattr(settings, "ingestion_allowed_cidrs", restriction)
    if problem is None:
        assert http.destination("https://feed.example") == ["::ffff:10.1.2.3"]
    else:
        with pytest.raises(ValueError) as refused:
            http.destination("https://feed.example")
        assert str(refused.value) == problem


def test_transport_pins_address_and_preserves_tls_hostname(monkeypatch):
    dns(monkeypatch, ["8.8.8.8"])
    monkeypatch.setattr(settings, "ingestion_allowed_cidrs", "")
    transport = http.IngestionTransport()
    seen = []

    def handle(request):
        seen.append(request)
        return httpx.Response(200, stream=httpx.ByteStream(b"feed"))

    transport.transports[("feed.example", 8443)] = httpx.MockTransport(handle)
    with httpx.Client(transport=transport) as client:
        response = client.get(
            "https://feed.example:8443/rss?x=1", headers={"Accept-Encoding": "gzip"}
        )
    assert response.content == b"feed"
    request = seen[0]
    assert str(request.url) == "https://8.8.8.8:8443/rss?x=1"
    assert request.headers["host"] == "feed.example:8443"
    assert request.extensions["sni_hostname"] == "feed.example"
    assert request.headers["accept-encoding"] == "identity"


def test_a_client_keeps_no_cookie_an_endpoint_sets(monkeypatch):
    # A sign-in on one host of a domain (Bitwarden's identity endpoint, Mosyle's
    # sign-in) can set a cookie for every host of it. Every collector's client
    # comes from the boundary, which keeps none, so that state never reaches
    # another endpoint, however the collector builds its requests.
    dns(monkeypatch, ["8.8.8.8"])
    monkeypatch.setattr(settings, "ingestion_allowed_cidrs", "")
    seen = []

    def handle(request):
        seen.append(request)
        return httpx.Response(
            200,
            headers=[
                ("Set-Cookie", "session=identity; Domain=.vault.example; Path=/"),
                ("Set-Cookie", "host_only=identity; Path=/"),
            ],
            stream=httpx.ByteStream(b"{}"),
        )

    with http.client(cookies={"preset": "kept?"}) as client:
        for host in ("identity.vault.example", "api.vault.example"):
            client._transport.transports[(host, None)] = httpx.MockTransport(handle)
        client.post("https://identity.vault.example/connect/token")
        client.get("https://api.vault.example/events")
        client.get("https://identity.vault.example/again")
        assert list(client.cookies.jar) == []
    assert [request.headers.get("cookie") for request in seen] == [None, None, None]
    # A request may still name a cookie header of its own, as a forge's
    # browser-session feed does.
    with http.client(headers={"Cookie": "forge_session=configured"}) as client:
        client._transport.transports[("api.vault.example", None)] = httpx.MockTransport(
            handle
        )
        client.get("https://api.vault.example/feed.rss")
    assert seen[-1].headers["cookie"] == "forge_session=configured"


def test_response_limit_and_compression_rejection(monkeypatch):
    monkeypatch.setattr(http, "MAX_RESPONSE_BYTES", 8)
    with pytest.raises(
        ValueError, match="^Ingestion response exceeds 16 MiB; narrow the input$"
    ):
        b"".join(http.LimitedStream(httpx.ByteStream(b"123456789")))
    dns(monkeypatch, ["8.8.8.8"])
    monkeypatch.setattr(settings, "ingestion_allowed_cidrs", "")
    transport = http.IngestionTransport()
    transport.transports[("feed.example", None)] = httpx.MockTransport(
        lambda request: httpx.Response(
            200, headers={"content-encoding": "gzip"}, stream=httpx.ByteStream(b"bad")
        )
    )
    with httpx.Client(transport=transport) as client:
        with pytest.raises(
            ValueError, match="^Ingestion server must honour Accept-Encoding: identity$"
        ):
            client.get("https://feed.example/rss")


@pytest.mark.parametrize("module,name", [(forgejo, "forgejo"), (gitea, "gitea")])
@pytest.mark.parametrize(
    "feed,problem",
    [
        (
            "https://attacker.example/gitea/a/b.rss",
            "Feed credentials may only be sent within the connection endpoint",
        ),
        (
            "http://git.example/gitea/a/b.rss",
            "Use an HTTPS feed and connection endpoint",
        ),
        (
            "https://git.example:444/gitea/a/b.rss",
            "Feed credentials may only be sent within the connection endpoint",
        ),
        # The connection's base path bounds where its credentials go on its
        # origin, however the path is spelled.
        (
            "https://git.example/other-app/a/b.rss",
            "Feed credentials may only be sent within the connection endpoint",
        ),
        (
            "https://git.example/gitea-other/a/b.rss",
            "Feed credentials may only be sent within the connection endpoint",
        ),
        (
            "https://git.example/gitea/../other-app/b.rss",
            "Feed credentials may only be sent within the connection endpoint",
        ),
        (
            "https://git.example/gitea/%2e%2e/other-app/b.rss",
            "Feed credentials may only be sent within the connection endpoint",
        ),
        (
            "https://git.example/gitea/a%2F..%2F..%2Fother-app/b.rss",
            "Feed credentials may only be sent within the connection endpoint",
        ),
    ],
)
def test_git_feed_cannot_send_connection_credentials_elsewhere(
    monkeypatch, module, name, feed, problem
):
    monkeypatch.setattr(settings, name + "_base_url", "https://git.example/gitea/")
    monkeypatch.setattr(settings, name + "_token", "synthetic-secret")
    network = Mock()
    monkeypatch.setattr(gitea_compatible, "ingestion_client", network)
    with pytest.raises(ValueError) as refused:
        module.collector._fetch_rss(feed)
    assert str(refused.value) == problem
    network.assert_not_called()


@pytest.mark.parametrize(
    "model,field",
    [
        (DocumentPayload, "external_url"),
        (EffectivenessMetricEntryPayload, "source_url"),
        (MeetingLinkPayload, "url"),
    ],
)
@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "java\nscript:alert(1)",
        "data:text/html,test",
        "//attacker.example",
        "https://user:secret@example.org",
        "/\\attacker.example",
    ],
)
def test_untrusted_isms_links_reject_active_and_ambiguous_urls(model, field, url):
    with pytest.raises(ValidationError) as refused:
        model(**{field: url})
    assert [(e["type"], e["loc"], e["msg"]) for e in refused.value.errors()] == [
        (
            "value_error",
            (field,),
            "Value error, Use an HTTP or HTTPS URL without embedded credentials "
            "or control characters",
        )
    ]


@pytest.mark.parametrize(
    "model,field",
    [
        (DocumentPayload, "external_url"),
        (EffectivenessMetricEntryPayload, "source_url"),
        (MeetingLinkPayload, "url"),
    ],
)
def test_isms_links_keep_valid_urls_and_allow_clearing(model, field):
    assert (
        getattr(model(**{field: "https://example.org/policy#section"}), field)
        == "https://example.org/policy#section"
    )
    assert getattr(model(**{field: ""}), field) is None


def test_pdf_renderer_has_time_and_pixel_limits(contract_db, monkeypatch, tmp_path):
    from app.api.routes import artifacts
    from app.db.models import Artifact, Event

    event = Event(
        id=uuid.uuid4(),
        timestamp=datetime(2026, 1, 1),
        source="rss",
        summary="PDF",
        external_id="pdf",
        raw_pointer={},
        normalized_payload={},
    )
    contract_db.add(event)
    contract_db.flush()
    art = Artifact(
        id=uuid.uuid4(),
        event_id=event.id,
        kind="pdf",
        storage_uri="local://local/file.pdf",
        sha256="a" * 64,
        size_bytes=8,
        content_type="application/pdf",
        captured_by="test",
    )
    contract_db.add(art)
    contract_db.commit()
    monkeypatch.setattr(artifacts, "require_events_read", lambda *a: None)
    monkeypatch.setattr(
        artifacts_operations, "_PREVIEW_CACHE", __import__("collections").OrderedDict()
    )
    monkeypatch.setattr(
        artifacts_operations,
        "get_object_stream",
        lambda *a: {"Body": io.BytesIO(b"%PDF-1.7")},
    )

    def render(args, **kwargs):
        assert args[1:3] == ["-m", "app.render.pdf_preview"]
        assert kwargs["timeout"] == 15
        raise subprocess.TimeoutExpired(args, 15)

    monkeypatch.setattr(artifacts_operations.subprocess, "run", render)
    with pytest.raises(
        DomainError, match="^PDF preview exceeded the rendering time limit$"
    ) as exc:
        artifacts.preview_pdf_first_page(
            Request({"type": "http", "headers": []}), str(art.id), contract_db
        )
    assert exc.value.status_code == 422


def test_pdf_child_sets_os_limits_before_parser(monkeypatch):
    from app.render import pdf_preview

    limits = Mock()
    execute = Mock()
    monkeypatch.setattr(pdf_preview.resource, "setrlimit", limits)
    monkeypatch.setattr(pdf_preview.os, "execvp", execute)
    monkeypatch.setattr(pdf_preview.sys, "argv", ["pdf_preview", "input.pdf", "output"])
    pdf_preview.main()
    values = {call.args[0]: call.args[1] for call in limits.call_args_list}
    assert values[pdf_preview.resource.RLIMIT_AS] == (512 * 1024 * 1024,) * 2
    assert values[pdf_preview.resource.RLIMIT_CPU] == (10, 10)
    assert values[pdf_preview.resource.RLIMIT_FSIZE] == (16 * 1024 * 1024,) * 2
    arguments = execute.call_args.args[1]
    assert arguments[arguments.index("-scale-to") + 1] == "1600"
    assert arguments[-2:] == ["input.pdf", "output"]


def test_distinct_tls_origins_never_share_a_pinned_pool(monkeypatch):
    dns(monkeypatch, ["8.8.8.8"])
    monkeypatch.setattr(settings, "ingestion_allowed_cidrs", "")
    pools = []

    def factory(**kwargs):
        pool = httpx.MockTransport(
            lambda r: httpx.Response(200, stream=httpx.ByteStream(b"ok"))
        )
        pools.append(pool)
        return pool

    monkeypatch.setattr(http.httpx, "HTTPTransport", factory)
    with httpx.Client(transport=http.IngestionTransport()) as client:
        client.get("https://one.example/path")
        client.get("https://two.example/path")
        client.get("https://one.example/again")
    assert len(pools) == 2


@pytest.mark.parametrize(
    "header", ["User-Agent", "Content-Type", "X-Webhook-Timestamp"]
)
def test_named_webhook_secret_never_retained_as_header_metadata(monkeypatch, header):
    from app.ingest import webhooks
    from app.ingest.connections import Connection, connection_scope

    connection = Connection(
        "test",
        "webhooks",
        "Webhook",
        {"provider": "custom", "secret_header": header},
        {"secret": "synthetic-secret"},
        {"providers": {}},
        True,
    )
    monkeypatch.setattr(webhooks, "_check_replay_protection", lambda *a: False)
    store = Mock(return_value={"created": True})
    monkeypatch.setattr(webhooks, "store_event_with_artifact", store)
    with connection_scope(connection):
        headers = {header.lower(): "synthetic-secret"}
        assert webhooks.verify_secret("custom", headers)
        webhooks.ingest_webhook(None, "custom", "event", b"{}", headers)
    assert "synthetic-secret" not in str(store.call_args.kwargs["raw_pointer"])


def test_pinned_transport_verifies_original_tls_hostname(monkeypatch, tmp_path):
    """Local TLS peer verifies actual certificate handling, not just extensions."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    certfile, keyfile = tls_certificate(tmp_path)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"local fixture")

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(certfile, keyfile)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    original = httpx.HTTPTransport
    trusted = ssl.create_default_context(cafile=str(certfile))
    monkeypatch.setattr(
        http.httpx,
        "HTTPTransport",
        lambda **kw: original(verify=trusted, trust_env=False),
    )
    # The address policy is tested above; only this local fixture bypasses it.
    monkeypatch.setattr(http, "destination", lambda url: ["127.0.0.1"])
    try:
        with httpx.Client(
            transport=http.IngestionTransport(), trust_env=False
        ) as client:
            assert (
                client.get(f"https://feed.example:{server.server_port}/rss").content
                == b"local fixture"
            )
            with pytest.raises(
                httpx.ConnectError,
                match=r"^\[SSL: CERTIFICATE_VERIFY_FAILED\] certificate verify failed: Hostname mismatch, certificate is not valid for 'wrong\.example'\.",
            ):
                client.get(f"https://wrong.example:{server.server_port}/rss")
        # A matching hostname alone is insufficient: an untrusted chain fails.
        monkeypatch.setattr(http.httpx, "HTTPTransport", original)
        with httpx.Client(
            transport=http.IngestionTransport(), trust_env=False
        ) as client:
            with pytest.raises(
                httpx.ConnectError,
                match=r"^\[SSL: CERTIFICATE_VERIFY_FAILED\] certificate verify failed: self-signed certificate",
            ):
                client.get(f"https://feed.example:{server.server_port}/rss")
        # The custom API transport uses a separate TLS implementation.
        monkeypatch.setattr(custom.ssl, "create_default_context", lambda: trusted)
        for host, valid in [("feed.example", True), ("wrong.example", False)]:
            conn = custom.PinnedHTTPS(host, server.server_port, "127.0.0.1", 2)
            try:
                if valid:
                    conn.request("GET", "/rss")
                    assert conn.getresponse().read() == b"local fixture"
                else:
                    with pytest.raises(
                        ssl.SSLCertVerificationError,
                        match=r"^\[SSL: CERTIFICATE_VERIFY_FAILED\] certificate verify failed: Hostname mismatch, certificate is not valid for 'wrong\.example'\.",
                    ):
                        conn.request("GET", "/rss")
            finally:
                conn.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


# A hostile upstream sends its response one byte at a time, well inside the
# per-read timeout, for far longer than the request budget.
DRIP_SECONDS = 6.0
BUDGET = 1.0
READ_TIMEOUT = 1.0


@pytest.fixture
def dripping_peer(tmp_path):
    """A real local TLS server; ``drip`` chooses what it sends slowly."""
    certfile, keyfile = tls_certificate(tmp_path)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certfile, keyfile)
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(4)
    listener.settimeout(0.2)
    stop = threading.Event()
    peer = SimpleNamespace(
        port=listener.getsockname()[1], certfile=certfile, drip=None, served=0
    )
    body = b'{"ok": true}'

    def drip(conn):
        started = time.monotonic()
        while time.monotonic() - started < DRIP_SECONDS and not stop.is_set():
            conn.sendall(b"a")
            time.sleep(READ_TIMEOUT / 4)

    def respond(conn):
        if peer.drip == "headers":
            conn.sendall(b"HTTP/1.1 200 OK\r\nX-Drip: ")
            drip(conn)
            conn.sendall(b"\r\nContent-Type: application/json\r\n")
        if peer.drip == "body":
            conn.sendall(
                b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                b"Content-Length: 100000\r\nConnection: close\r\n\r\n"
            )
            drip(conn)
            return
        if peer.drip != "headers":
            conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n")
        conn.sendall(
            b"Content-Length: %d\r\nConnection: close\r\n\r\n" % len(body) + body
        )

    def serve():
        while not stop.is_set():
            try:
                raw, _ = listener.accept()
            except OSError:
                continue
            try:
                raw.settimeout(None)
                conn = context.wrap_socket(raw, server_side=True)
                request = b""
                while b"\r\n\r\n" not in request:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    request += chunk
                peer.served += 1
                respond(conn)
                conn.close()
            except (OSError, ssl.SSLError):
                raw.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        yield peer
    finally:
        stop.set()
        thread.join(5)
        listener.close()


@pytest.mark.parametrize("drip", ["headers", "body"])
def test_builtin_collection_budget_ends_a_dripping_response(
    dripping_peer, monkeypatch, drip
):
    # Production transport construction; only its trust anchor and the address
    # check (tested above) are substituted for the local peer.
    monkeypatch.setattr(
        http.httpx,
        "create_ssl_context",
        lambda **kw: ssl.create_default_context(cafile=str(dripping_peer.certfile)),
    )
    monkeypatch.setattr(http, "destination", lambda url: ["127.0.0.1"])
    monkeypatch.setattr(http, "MAX_RESPONSE_SECONDS", BUDGET)
    url = f"https://feed.example:{dripping_peer.port}/feed.xml"
    with http.client(timeout=READ_TIMEOUT) as client:
        # The same budgeted TLS path accepts an ordinary response and still
        # verifies the original hostname.
        assert client.get(url).json() == {"ok": True}
        with pytest.raises(
            httpx.ConnectError,
            match=r"^\[SSL: CERTIFICATE_VERIFY_FAILED\] certificate verify failed: Hostname mismatch, certificate is not valid for 'wrong\.example'\.",
        ):
            client.get(f"https://wrong.example:{dripping_peer.port}/feed.xml")
        dripping_peer.drip = drip
        with (
            measured(time.monotonic) as timing,
            pytest.raises(
                (httpx.TimeoutException, TimeoutError),
                match="^The read operation timed out$",
            ),
        ):
            client.get(url)
    assert timing.seconds < BUDGET + 1.0
    assert dripping_peer.served == 2


@pytest.mark.parametrize("drip", ["headers", "body"])
def test_custom_api_budget_ends_a_dripping_response(dripping_peer, monkeypatch, drip):
    trusted = ssl.create_default_context(cafile=str(dripping_peer.certfile))
    monkeypatch.setattr(custom.ssl, "create_default_context", lambda: trusted)
    monkeypatch.setattr(
        custom, "destination", lambda url: (custom.urlsplit(url), ["127.0.0.1"])
    )
    url = f"https://feed.example:{dripping_peer.port}/records"
    assert custom.request(url, timeout=BUDGET) == (
        {"ok": True},
        {
            "Content-Type": "application/json",
            "Content-Length": "12",
            "Connection": "close",
        },
    )
    dripping_peer.drip = drip
    with (
        measured(time.monotonic) as timing,
        pytest.raises(TimeoutError, match="^The read operation timed out$"),
    ):
        custom.request(url, timeout=BUDGET)
    assert timing.seconds < BUDGET + 1.0


def test_api_bookstack_lookups_use_the_budgeted_collection_transport(monkeypatch):
    # Catalogue and page-snapshot lookups run inside API requests.
    dns(monkeypatch, ["8.8.8.8"])
    monkeypatch.setattr(settings, "ingestion_allowed_cidrs", "")
    monkeypatch.setattr(settings, "bookstack_base_url", "https://docs.example")
    monkeypatch.setattr(settings, "bookstack_token_id", "synthetic-id")
    monkeypatch.setattr(settings, "bookstack_token_secret", "synthetic-secret")
    with bookstack._client() as client:
        assert isinstance(client._transport, http.IngestionTransport)
