"""Outbound comment webhooks: payload builders, fanout and signing."""

import contextlib
import hashlib
import hmac
import json
from unittest.mock import MagicMock, patch

import httpx2 as httpx
import pytest
from app.outbound import comment_webhooks as qw
from app.outbound.signing import signature_headers
from app.security.signed_webhooks import matches, presented

LINK = "https://keen.example/event.html?id=e1&tab=comments&thread=t1"
PAYLOAD = {
    "type": "keen.comment.created",
    "record": {"type": "event", "label": "Evidence: Suspicious login"},
    "event": {
        "summary": "Suspicious login",
        "source": "taiga",
        "timestamp": "2026-10-09T12:00:00",
    },
    "thread": {"created_by_username": "alice"},
    "post": {"body": "Why did this event fire twice?"},
    "controls": [{"ref": "A.9.1"}, {"ref": "A.5.3"}, None],
    "links": {"record": LINK, "comments": "https://keen.example/comments.html"},
}
RISK_PAYLOAD = {
    "type": "keen.comment.created",
    "record": {"type": "risk", "label": "Risk R-7: Supplier outage"},
    "thread": {"created_by_username": "carol"},
    "post": {"body": "Is the treatment date still right?"},
    "links": {"record": "https://keen.example/risk.html?id=r1&tab=comments"},
}


def test_split_urls():
    assert qw._split_urls("a\nb,  c\t d") == ["a", "b", "c", "d"]
    assert qw._split_urls("a, b ,a, c,x x") == ["a", "b", "c", "x"]
    assert qw._split_urls("") == []
    assert qw._split_urls(None) == []
    assert qw._split_urls("   ") == []


def test_safe_url_hint_keeps_secret_paths_out():
    assert qw._safe_url_hint("https://hooks.example/TOKEN/secret") == (
        "https://hooks.example"
    )
    assert qw._safe_url_hint("http://user:pass@bad.example/x?token=t") == (
        "http://bad.example"
    )
    assert qw._safe_url_hint("ftp://x") == "(url)"
    assert qw._safe_url_hint("not-a-url") == "(url)"
    assert qw._safe_url_hint("") == "(url)"
    assert qw._safe_url_hint("https://[::1/hook") == "(url)"


def test_parse_json_headers():
    assert qw._parse_json_headers('{"X-Token": "abc", "bad key": "x"}') == {
        "X-Token": "abc"
    }
    assert qw._parse_json_headers('{"n": 3, "none": null}') == {"n": "3"}
    assert qw._parse_json_headers('"junk"') == {}
    assert qw._parse_json_headers("{") == {}
    assert qw._parse_json_headers("") == {}
    assert qw._parse_json_headers(None) == {}


def test_deliveries_are_signed_over_their_timestamp_and_body():
    headers = signature_headers("secret", b'{"a":1}', now=1_700_000_000)
    assert headers == {
        "X-Keen-Timestamp": "1700000000",
        "X-Keen-Signature": "v1="
        + hmac.new(b"secret", b'1700000000.{"a":1}', hashlib.sha256).hexdigest(),
    }
    # A receiver checks them exactly as Keen checks signed submissions.
    timestamp, signature = presented(
        [headers["X-Keen-Timestamp"]],
        [headers["X-Keen-Signature"]],
        now=1_700_000_060,
    )
    assert matches("secret", timestamp, b'{"a":1}', signature)
    assert not matches("secret", timestamp, b'{"a":2}', signature)
    assert not matches("secret", "1700000001", b'{"a":1}', signature)


def test_comment_links_point_at_the_record_and_the_comments_page():
    with patch.object(qw.settings, "public_base_url", "https://keen.example"):
        links = qw.build_comment_links("/risk.html?id=r1&tab=comments&thread=t-1")
    assert links == {
        "record": "https://keen.example/risk.html?id=r1&tab=comments&thread=t-1",
        "comments": "https://keen.example/comments.html",
    }


def test_from_settings_created_uses_primary_urls():
    with contextlib.ExitStack() as stack:
        for attr, value in {
            "comment_webhook_slack_urls": "https://a.slack \n https://b.slack",
            "comment_webhook_teams_urls": "https://teams.example/one , https://teams.example/one",
            "comment_webhook_google_chat_urls": "https://chat.example",
            "comment_webhook_generic_urls": "https://gw.example",
            "comment_webhook_generic_headers_json": '{"X-Env": "yes"}',
            "comment_webhook_signing_secret": "  fixture-secret  ",
            "comment_webhook_timeout_seconds": "4",
        }.items():
            stack.enter_context(patch.object(qw.settings, attr, value))
        config = qw.OutboundWebhookConfig.from_settings()
    assert config.slack_urls == ["https://a.slack", "https://b.slack"]
    assert config.teams_urls == ["https://teams.example/one"]
    assert config.google_chat_urls == ["https://chat.example"]
    assert config.generic_urls == ["https://gw.example"]
    assert config.generic_headers == {"X-Env": "yes"}
    assert config.generic_signing_secret == "fixture-secret"
    assert config.timeout_seconds == 4.0
    assert config.any_enabled() is True


def test_from_settings_reply_fallback():
    base = {
        "comment_webhook_slack_urls": "https://primary.slack",
        "comment_webhook_teams_urls": "https://primary.teams",
        "comment_webhook_google_chat_urls": "https://primary.chat",
        "comment_webhook_generic_urls": "https://primary.generic",
        "comment_webhook_signing_secret": "",
    }
    with contextlib.ExitStack() as stack:
        for attr, value in base.items():
            stack.enter_context(patch.object(qw.settings, attr, value))
        stack.enter_context(
            patch.object(
                qw.settings, "comment_reply_webhook_use_comment_urls_if_empty", True
            )
        )
        for attr in (
            "comment_reply_webhook_slack_urls",
            "comment_reply_webhook_teams_urls",
            "comment_reply_webhook_google_chat_urls",
            "comment_reply_webhook_generic_urls",
        ):
            stack.enter_context(patch.object(qw.settings, attr, None))
        config = qw.OutboundWebhookConfig.from_settings(event="reply")
    assert config.slack_urls == ["https://primary.slack"]
    assert config.timeout_seconds == float(
        qw.settings.comment_webhook_timeout_seconds or 6.0
    )

    # Without the fallback flag, empty reply URLs stay empty.
    with contextlib.ExitStack() as stack:
        for attr, value in base.items():
            stack.enter_context(patch.object(qw.settings, attr, value))
        stack.enter_context(
            patch.object(
                qw.settings, "comment_reply_webhook_use_comment_urls_if_empty", False
            )
        )
        for attr in (
            "comment_reply_webhook_slack_urls",
            "comment_reply_webhook_teams_urls",
            "comment_reply_webhook_google_chat_urls",
            "comment_reply_webhook_generic_urls",
        ):
            stack.enter_context(patch.object(qw.settings, attr, None))
        config = qw.OutboundWebhookConfig.from_settings(event="reply")
        assert config.any_enabled() is False


def test_build_generic_payload_extra_merge():
    payload = qw.build_generic_payload(
        record={"type": "event"},
        event={"id": "e1"},
        thread={"id": "t1"},
        post={"body": "x"},
        controls=None,
        links={"record": "/e"},
        extra={"actor_timezone": "UTC"},
    )
    assert payload["type"] == "keen.comment.created"
    assert payload["controls"] == []
    assert payload["actor_timezone"] == "UTC"


def test_a_payload_for_a_record_other_than_evidence_carries_no_event():
    payload = qw.build_generic_payload(
        record={"type": "risk"},
        thread={"id": "t1"},
        post={"body": "x"},
        links={"record": "/r"},
        event_type=qw.REPLIED,
    )
    assert payload == {
        "type": "keen.comment.replied",
        "record": {"type": "risk"},
        "thread": {"id": "t1"},
        "post": {"body": "x"},
        "links": {"record": "/r"},
    }


def test_compact_text_created_and_replied():
    assert qw._compact_text({}) == "New comment on a record"
    created = qw._compact_text(PAYLOAD)
    assert created.splitlines() == [
        "New comment on Evidence: Suspicious login",
        "Source: taiga · 2026-10-09T12:00:00",
        "Comment by: alice",
        "",
        "Why did this event fire twice?",
        "Controls: A.9.1, A.5.3",
        f"Open: {LINK}",
    ]

    replied_payload = dict(PAYLOAD, type="keen.comment.replied")
    replied_payload["reply"] = {"as": "responder"}
    replied_payload["post"] = dict(PAYLOAD["post"], author_username="bob")
    replied = qw._compact_text(replied_payload)
    assert replied.startswith("New reply on Evidence: Suspicious login")
    assert "Thread started by: alice" in replied
    assert "Replied by: bob (responder)" in replied
    assert "Comment by" not in replied

    risk = qw._compact_text(RISK_PAYLOAD)
    assert risk.splitlines() == [
        "New comment on Risk R-7: Supplier outage",
        "Comment by: carol",
        "",
        "Is the treatment date still right?",
        "Open: https://keen.example/risk.html?id=r1&tab=comments",
    ]

    # >12 controls are summarised with an overflow count.
    many = dict(PAYLOAD, controls=[{"ref": f"A.{i}"} for i in range(15)])
    overflow = qw._compact_text(many)
    assert "(+3 more)" in overflow


def test_slack_and_teams_google_payloads():
    slack = qw.slack_payload(PAYLOAD)
    assert slack["text"].startswith(":memo: New comment on Evidence")
    # Slack's own escapes keep the link's ampersands as entities.
    assert (
        "<https://keen.example/event.html?id=e1&amp;tab=comments&amp;thread=t1"
        not in slack["text"]
    )
    assert f"<{LINK}|View in Keen>" in slack["text"]

    chat = qw.google_chat_payload(PAYLOAD)
    assert chat["text"].startswith("New comment on Evidence: Suspicious login")

    teams = qw.teams_payload(PAYLOAD)
    assert teams["@type"] == "MessageCard"
    assert teams["summary"] == "Keen comment"
    assert teams["title"] == "Keen: Evidence: Suspicious login"
    assert teams["text"].endswith(f"[View in Keen]({LINK})")

    replied_payload = dict(PAYLOAD, type="keen.comment.replied")
    assert qw.slack_payload(replied_payload)["text"].startswith(":speech_balloon:")
    teams_replied = qw.teams_payload(replied_payload)
    assert teams_replied["summary"] == "Keen comment reply"
    assert teams_replied["title"] == "Keen: Evidence: Suspicious login"

    unlabelled = {"type": "keen.comment.replied", "post": {"body": "x"}}
    assert qw.teams_payload(unlabelled)["title"] == "Keen: New reply"
    assert qw.teams_payload(dict(unlabelled, type=qw.CREATED))["title"] == (
        "Keen: New comment"
    )


def build_client_handler(api: dict):
    """Return a fake secure_http_client fanout recorder."""
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = request.read()
        seen.append(
            {
                "url": str(request.url),
                "headers": dict(request.headers),
                "body": body,
            }
        )
        if request.url.path.endswith("/503"):
            return httpx.Response(503)
        if request.url.path.endswith("/429"):
            return httpx.Response(429)
        if request.url.path.endswith("/404"):
            return httpx.Response(404)
        return httpx.Response(200, json={"ok": True})

    def fake_secure_client(**kwargs):
        client = httpx.Client(transport=httpx.MockTransport(handler))
        returned_kw = dict(kwargs)
        seen.append({"client_kwargs": returned_kw})
        return contextlib.nullcontext(client)

    return fake_secure_client, seen


def make_config(**overrides):
    values = {
        "slack_urls": [],
        "teams_urls": [],
        "google_chat_urls": [],
        "generic_urls": [],
        "generic_headers": {},
        "generic_signing_secret": "",
        "timeout_seconds": 2.0,
    }
    values.update(overrides)
    return qw.OutboundWebhookConfig(**values)


def test_send_created_webhooks_disabled():
    assert qw.send_comment_created_webhooks(make_config(), PAYLOAD) == {
        "enabled": False
    }


def test_send_created_webhooks_success_and_signature():
    fake_client, seen = build_client_handler({})
    config = make_config(
        slack_urls=["https://hooks.slack.example/x"],
        teams_urls=["https://teams.example/one"],
        google_chat_urls=["https://chat.example/x"],
        generic_urls=["https://gw.example/one"],
        generic_headers={"X-Instance": "corp"},
        generic_signing_secret="fixture-secret",
    )
    with patch.object(qw, "secure_http_client", fake_client):
        out = qw.send_comment_created_webhooks(config, PAYLOAD)
    assert out == {
        "enabled": True,
        "slack_sent": 1,
        "slack_failed": 0,
        "teams_sent": 1,
        "teams_failed": 0,
        "google_chat_sent": 1,
        "google_chat_failed": 0,
        "generic_sent": 1,
        "generic_failed": 0,
    }
    client_kwargs = seen[0]["client_kwargs"]
    # The outbound boundary must be pinned: no redirects, no proxy env trust.
    assert client_kwargs["follow_redirects"] is False
    assert client_kwargs["verify"] is True
    assert client_kwargs["trust_env"] is False
    slack_post = next(
        entry for entry in seen if "hooks.slack.example" in entry.get("url", "")
    )
    assert slack_post["body"].startswith(b'{"text":')
    teams_post = next(
        entry for entry in seen if "teams.example" in entry.get("url", "")
    )
    assert teams_post["body"].startswith(b'{"@type":"MessageCard"')
    generic_post = next(entry for entry in seen if "gw.example" in entry.get("url", ""))
    assert generic_post["headers"]["content-type"] == "application/json"
    assert generic_post["headers"]["x-instance"] == "corp"
    sent = generic_post["headers"]
    timestamp, signature = presented(
        [sent["x-keen-timestamp"]], [sent["x-keen-signature"]]
    )
    assert matches("fixture-secret", timestamp, generic_post["body"], signature)
    assert not any(value.startswith("sha256=") for value in sent.values())
    expected_body = json.dumps(PAYLOAD, separators=(",", ":"), sort_keys=True).encode()
    assert generic_post["body"] == expected_body


def test_send_created_webhooks_no_signing_secret_no_header():
    fake_client, seen = build_client_handler({})
    config = make_config(generic_urls=["https://gw.example/one"])
    with patch.object(qw, "secure_http_client", fake_client):
        out = qw.send_comment_created_webhooks(config, PAYLOAD)
    generic_post = next(entry for entry in seen if "gw.example" in entry.get("url", ""))
    assert "x-keen-signature" not in generic_post["headers"]
    assert "x-keen-timestamp" not in generic_post["headers"]
    assert out["generic_sent"] == 1


def test_send_created_webhooks_retry_on_429_and_5xx():
    fake_client, _seen = build_client_handler({})
    config = make_config(slack_urls=["https://hooks.slack.example/429"])
    with (
        patch.object(qw, "secure_http_client", fake_client),
        pytest.raises(
            qw._TemporarySendError, match="^slack temporary failure: HTTP 429$"
        ) as info,
    ):
        qw.send_comment_created_webhooks(config, PAYLOAD)
    assert "temporary failure" in str(info.value) and "429" in str(info.value)

    fake_client, _seen = build_client_handler({})
    config = make_config(generic_urls=["https://gw.example/503"])
    with (
        patch.object(qw, "secure_http_client", fake_client),
        pytest.raises(
            qw._TemporarySendError, match="^generic temporary failure: HTTP 503$"
        ),
    ):
        qw.send_comment_created_webhooks(config, PAYLOAD)


def test_send_created_webhooks_4xx_logs_but_does_not_retry():
    fake_client, seen = build_client_handler({})
    config = make_config(slack_urls=["https://hooks.slack.example/404"])
    with patch.object(qw, "secure_http_client", fake_client):
        out = qw.send_comment_created_webhooks(config, PAYLOAD)
    assert out == {
        "enabled": True,
        "slack_sent": 0,
        "slack_failed": 1,
        "teams_sent": 0,
        "teams_failed": 0,
        "google_chat_sent": 0,
        "google_chat_failed": 0,
        "generic_sent": 0,
        "generic_failed": 0,
    }


def test_send_created_webhooks_network_failures_raise():
    def failing_client(**kwargs):
        client = MagicMock()
        stream = MagicMock(
            __enter__=MagicMock(side_effect=OSError("connection refused")),
            __exit__=MagicMock(return_value=False),
        )
        client.stream.return_value = stream
        return contextlib.nullcontext(client)

    with pytest.raises(
        qw._TemporarySendError,
        match="^slack delivery failed; check connectivity and configuration$",
    ):
        config = make_config(slack_urls=["https://hooks.slack.example/x"])
        with patch.object(qw, "secure_http_client", failing_client):
            qw.send_comment_created_webhooks(config, PAYLOAD)

    with pytest.raises(
        qw._TemporarySendError,
        match="^Generic webhook delivery failed; check connectivity and configuration$",
    ):
        config = make_config(generic_urls=["https://gw.example/x"])
        with patch.object(qw, "secure_http_client", failing_client):
            qw.send_comment_created_webhooks(config, PAYLOAD)


def test_send_created_webhooks_timeout_configuration():
    captured = {}

    def capturing_client(**kwargs):
        captured.update(kwargs)
        return contextlib.nullcontext(
            httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200)))
        )

    config = make_config(
        slack_urls=["https://hooks.slack.example/x"], timeout_seconds=6.0
    )
    with patch.object(qw, "secure_http_client", capturing_client):
        qw.send_comment_created_webhooks(config, PAYLOAD)
    timeout = captured["timeout"]
    # Connecting is bounded more tightly than the whole delivery.
    assert (timeout.connect, timeout.read, timeout.write) == (3.0, 6.0, 6.0)
    with patch.object(qw, "secure_http_client", capturing_client):
        qw.send_comment_created_webhooks(
            make_config(slack_urls=["https://a.example/x"]), PAYLOAD
        )
    assert captured["timeout"].connect == 2.0


def test_reply_webhooks_delegate_to_fanout():
    fake_client, seen = build_client_handler({})
    replied = dict(PAYLOAD, type="keen.comment.replied")
    config = make_config(slack_urls=["https://hooks.slack.example/x"])
    with patch.object(qw, "secure_http_client", fake_client):
        out = qw.send_comment_reply_webhooks(config, replied)
    assert out["slack_sent"] == 1
    slack_post = next(
        entry for entry in seen if "hooks.slack.example" in entry.get("url", "")
    )
    assert b":speech_balloon:" in slack_post["body"]


@pytest.mark.parametrize(
    "event,expected",
    [
        ("created", "https://created.slack"),
        (" Reply ", "https://reply.slack"),
        ("deleted", "https://created.slack"),
        ("", "https://created.slack"),
    ],
)
def test_from_settings_reads_comment_urls_for_anything_but_a_reply(event, expected):
    with contextlib.ExitStack() as stack:
        for attr, value in {
            "comment_webhook_slack_urls": "https://created.slack",
            "comment_reply_webhook_slack_urls": "https://reply.slack",
        }.items():
            stack.enter_context(patch.object(qw.settings, attr, value))
        config = qw.OutboundWebhookConfig.from_settings(event=event)
    assert config.slack_urls == [expected]


def test_a_reply_without_its_thread_author_or_role_leaves_those_lines_out():
    reply = {
        "type": "keen.comment.replied",
        "record": PAYLOAD["record"],
        "event": {"source": "taiga"},
        "thread": {},
        "post": {"author_username": "bob", "body": "Fixed in the next build."},
        "reply": {},
    }
    text = qw._compact_text(reply)
    assert text.splitlines() == [
        "New reply on Evidence: Suspicious login",
        "Source: taiga",
        "Replied by: bob",
        "",
        "Fixed in the next build.",
    ]
    anonymous = dict(reply, post={"body": "x"})
    assert qw._compact_text(anonymous).splitlines()[2:] == ["", "x"]


def test_untrusted_text_forms_no_links_or_mentions_in_chat_messages():
    hostile = dict(
        RISK_PAYLOAD,
        record={"label": "Risk <!channel> [x](https://evil.example)"},
        post={"body": "<https://evil.example|click> & more"},
        links={},
    )
    slack = qw.slack_payload(hostile)["text"]
    assert "<!channel>" not in slack and "&lt;!channel&gt;" in slack
    assert "&lt;https://evil.example|click&gt; &amp; more" in slack
    chat = qw.google_chat_payload(hostile)["text"]
    assert "<" not in chat and "\u2039!channel\u203a" in chat
    teams = qw.teams_payload(hostile)
    assert "[x]" not in teams["title"] and "\uff3bx\uff3d" in teams["title"]
    assert "[x]" not in teams["text"]


def test_chat_messages_without_a_record_link_carry_no_link():
    # The comment's own text may hold what a link line would.
    body = "Open: the shared drive, then the audit folder"
    unlinked = dict(PAYLOAD, links={}, post={"body": body})
    slack = qw.slack_payload(unlinked)["text"]
    teams = qw.teams_payload(unlinked)["text"]
    for text in (slack, teams):
        assert body in text and "View in Keen" not in text
        assert text.endswith("Controls: A.9.1, A.5.3")


def test_a_generic_receiver_refusing_a_delivery_is_logged_by_host_alone(caplog):
    fake_client, seen = build_client_handler({})
    config = make_config(generic_urls=["https://gw.example/synthetic-token/404"])
    with (
        patch.object(qw, "secure_http_client", fake_client),
        caplog.at_level("WARNING", logger=qw.log.name),
    ):
        out = qw.send_comment_created_webhooks(config, PAYLOAD)
    assert (out["generic_sent"], out["generic_failed"]) == (0, 1)
    # A refused delivery is not retried.
    assert [entry["url"] for entry in seen if "url" in entry] == [
        "https://gw.example/synthetic-token/404"
    ]
    assert [r.getMessage() for r in caplog.records] == [
        "generic webhook returned HTTP 404 (https://gw.example)"
    ]
    assert "synthetic-token" not in caplog.text
