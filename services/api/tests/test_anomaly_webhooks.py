"""Anomaly notifications on outbound webhooks, and the detection task.

An anomaly's message carries its title, sources and counts and a link to
review it, never an event's content. Source names come from evidence and are
neutralised like any other untrusted text. The detection task runs only while
anomaly detection is switched on, and queues one delivery for each anomaly
that opened, became correlated or ended while open for review.
"""

import contextlib
import json
import uuid
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from app.core import source_meta
from app.db.models import Anomaly, AnomalyMember
from app.outbound import comment_webhooks as qw
from app.worker import tasks
from mosp.services import features
from sqlalchemy.orm import sessionmaker

from tests.test_comment_webhooks import build_client_handler, make_config

LINK = "https://keen.example/anomaly.html?id=a1"
ANOMALY = {
    "id": "a1",
    "title": "Spikes in Ci and <!channel|Web>",
    "started_at": "2026-10-10T09:00:00",
    "broad": False,
    "members": [
        {
            "source": "ci",
            "label": "Ci",
            "kind": "spike",
            "observed_events": 41,
            "expected_events": 1.4,
        },
        {"source": "web", "label": "[x](https://evil)", "kind": "collection_failing"},
    ],
}
OPENED = qw.build_anomaly_payload(
    event_type=qw.ANOMALY_OPENED, anomaly=ANOMALY, link=LINK
)


def test_an_anomaly_message_names_its_sources_and_counts():
    assert OPENED == {
        "type": "keen.anomaly.opened",
        "anomaly": ANOMALY,
        "links": {"record": LINK},
    }
    assert qw._text(OPENED).splitlines() == [
        "Anomaly detected: Spikes in Ci and <!channel|Web>",
        "Started: 2026-10-10T09:00:00 UTC",
        "Ci: 41 events, about 1 usual",
        "[x](https://evil): collection failing",
        f"Open: {LINK}",
    ]
    broad = {
        "type": qw.ANOMALY_CORRELATED,
        "anomaly": {"broad": True},
        "links": {},
    }
    assert qw._text(broad).splitlines() == [
        "Sources changed together: a source",
        "Most watched sources changed: check Keen's own collection first.",
    ]


def test_an_ended_anomaly_says_when_and_how_long_it_lasted():
    ended = qw.build_anomaly_payload(
        event_type=qw.ANOMALY_ENDED,
        anomaly={**ANOMALY, "status": "open", "ended_at": "2026-10-10T12:20:00"},
        link=LINK,
    )
    assert qw._text(ended).splitlines() == [
        "Anomaly ended: Spikes in Ci and <!channel|Web>",
        "Started: 2026-10-10T09:00:00 UTC",
        "Ended: 2026-10-10T12:20:00 UTC",
        "Lasted: 3 h 20 min",
        "Ci: 41 events, about 1 usual",
        "[x](https://evil): collection failing",
        "It is still open for review.",
        f"Open: {LINK}",
    ]
    assert qw.slack_payload(ended)["text"].startswith(":checkered_flag: Anomaly ended")
    assert qw.teams_payload(ended)["summary"] == "Keen anomaly"
    # Settled by the time it is sent, it is no longer said to await review; an
    # anomaly that opened already ended says so as it opens.
    settled = {**ended, "anomaly": {**ended["anomaly"], "status": "dismissed"}}
    assert "It is still open for review." not in qw._text(settled)
    opened = {**ended, "type": qw.ANOMALY_OPENED}
    assert qw._text(opened).splitlines()[:4] == [
        "Anomaly detected: Spikes in Ci and <!channel|Web>",
        "Started: 2026-10-10T09:00:00 UTC",
        "Ended: 2026-10-10T12:20:00 UTC",
        "Lasted: 3 h 20 min",
    ]
    # A time that cannot be read says when, not how long.
    odd = {"type": qw.ANOMALY_ENDED, "anomaly": {"ended_at": "soon"}, "links": {}}
    assert qw._text(odd).splitlines() == ["Anomaly ended: a source", "Ended: soon UTC"]


@pytest.mark.parametrize(
    ("seconds", "text"),
    [
        (59, "under a minute"),
        (60, "1 min"),
        (3600, "1 h"),
        (3600 + 25 * 60, "1 h 25 min"),
        (86400, "1 d"),
        (2 * 86400 + 5 * 3600 + 59, "2 d 5 h"),
    ],
)
def test_a_change_lasts_minutes_below_a_day_and_hours_above(seconds, text):
    assert qw._duration(seconds) == text


def test_each_chat_service_reads_untrusted_names_as_text():
    slack = qw.slack_payload(OPENED)["text"]
    assert slack.startswith(":warning: Anomaly detected")
    assert "<!channel" not in slack and "&lt;!channel|Web&gt;" in slack
    assert slack.endswith("Open: <" + LINK + "|View in Keen>")
    correlated = {**OPENED, "type": qw.ANOMALY_CORRELATED}
    assert qw.slack_payload(correlated)["text"].startswith(":link: Sources changed")
    chat = qw.google_chat_payload(OPENED)["text"]
    assert "<!channel" not in chat
    teams = qw.teams_payload(OPENED)
    assert teams["summary"] == "Keen anomaly"
    assert teams["title"] == "Keen: Spikes in Ci and ‹!channel|Web›"
    assert "[x]" not in teams["text"] and "［x］" in teams["text"]
    assert teams["text"].endswith(f"[View in Keen]({LINK})")
    assert qw.teams_payload({"type": qw.ANOMALY_OPENED})["title"] == "Keen: Anomaly"


def test_anomaly_webhooks_have_their_own_urls_and_share_the_generic_settings():
    with contextlib.ExitStack() as stack:
        for attr, value in {
            "anomaly_webhook_slack_urls": "https://ops.slack",
            "anomaly_webhook_teams_urls": "https://ops.teams",
            "anomaly_webhook_google_chat_urls": "https://ops.chat",
            "anomaly_webhook_generic_urls": "https://ops.generic",
            "comment_webhook_slack_urls": "https://comments.slack",
            "comment_webhook_signing_secret": "fixture-secret",
        }.items():
            stack.enter_context(patch.object(qw.settings, attr, value))
        config = qw.OutboundWebhookConfig.from_settings(event="anomaly")
    assert (
        config.slack_urls,
        config.teams_urls,
        config.google_chat_urls,
        config.generic_urls,
    ) == (
        ["https://ops.slack"],
        ["https://ops.teams"],
        ["https://ops.chat"],
        ["https://ops.generic"],
    )
    assert config.generic_signing_secret == "fixture-secret"


def test_an_anomaly_is_sent_to_every_destination():
    fake_client, seen = build_client_handler({})
    config = make_config(
        slack_urls=["https://hooks.slack.example/x"],
        generic_urls=["https://gw.example/one"],
    )
    with patch.object(qw, "secure_http_client", fake_client):
        out = qw.send_anomaly_webhooks(config, OPENED)
    assert out["slack_sent"] == 1 and out["generic_sent"] == 1
    generic = next(entry for entry in seen if "gw.example" in entry.get("url", ""))
    assert json.loads(generic["body"])["type"] == "keen.anomaly.opened"


@pytest.fixture
def sent(contract_db, monkeypatch):
    # Source labels come from the shipped defaults, not a database.
    monkeypatch.setattr(source_meta, "_configured_source_meta", lambda bucket: {})
    factory = sessionmaker(
        bind=contract_db.get_bind(), join_transaction_mode="create_savepoint"
    )
    monkeypatch.setattr(tasks, "SessionLocal", factory)
    config = make_config(generic_urls=["https://hooks.example/keen"])
    monkeypatch.setattr(
        tasks.OutboundWebhookConfig,
        "from_settings",
        classmethod(lambda cls, **kwargs: config),
    )
    delivered = []

    def send(cfg, payload):
        delivered.append(payload)
        return {"enabled": True}

    monkeypatch.setattr(tasks, "send_anomaly_webhooks", send)
    anomaly = Anomaly(
        direction="spike",
        status="open",
        started_at=datetime(2026, 10, 10, 9),
        detected_at=datetime(2026, 10, 10, 11),
        updated_at=datetime(2026, 10, 10, 11),
    )
    contract_db.add(anomaly)
    contract_db.flush()
    contract_db.add(
        AnomalyMember(
            anomaly_id=anomaly.id,
            source="ci",
            kind="spike",
            started_at=anomaly.started_at,
            observed_events=41,
            expected_events=1,
        )
    )
    contract_db.commit()
    return SimpleNamespace(
        db=contract_db, delivered=delivered, anomaly=anomaly, config=config
    )


def test_the_task_sends_an_anomaly_with_its_link(sent, monkeypatch):
    result = tasks.send_anomaly_webhooks_task(str(sent.anomaly.id), "correlated")
    assert result == {"enabled": True}
    [payload] = sent.delivered
    assert payload["type"] == "keen.anomaly.correlated"
    assert payload["anomaly"]["title"] == "Spike in Ci"
    assert payload["links"]["record"].endswith(f"/anomaly.html?id={sent.anomaly.id}")
    tasks.send_anomaly_webhooks_task(str(sent.anomaly.id), "opened")
    assert sent.delivered[-1]["type"] == "keen.anomaly.opened"
    sent.anomaly.ended_at = datetime(2026, 10, 10, 12)
    sent.db.commit()
    tasks.send_anomaly_webhooks_task(str(sent.anomaly.id), "ended")
    assert sent.delivered[-1]["type"] == "keen.anomaly.ended"
    assert sent.delivered[-1]["anomaly"]["ended_at"]
    # A removed anomaly sends nothing.
    assert tasks.send_anomaly_webhooks_task(str(uuid.uuid4()), "opened") == {
        "enabled": False,
        "error": "anomaly not found",
    }

    # A failed delivery is reported, never raised.
    def broken(cfg, payload):
        raise RuntimeError("https://hooks.example/secret-token refused")

    monkeypatch.setattr(tasks, "send_anomaly_webhooks", broken)
    assert tasks.send_anomaly_webhooks_task(str(sent.anomaly.id), "opened") == {
        "enabled": True,
        "error": "Webhook delivery failed; check connectivity and configuration",
    }


def test_a_delivery_queued_before_the_anomaly_changed_sends_nothing(sent):
    # Its end was announced, then a source rejoined before the worker ran:
    # the anomaly is going again.
    changed = {"enabled": False, "error": "anomaly changed since announced"}
    assert tasks.send_anomaly_webhooks_task(str(sent.anomaly.id), "ended") == changed
    # Settled by a person before the worker ran: no announcement is true now.
    sent.anomaly.ended_at = datetime(2026, 10, 10, 12)
    for status in ("dismissed", "promoted"):
        sent.anomaly.status = status
        sent.db.commit()
        for event in ("opened", "correlated", "ended"):
            assert tasks.send_anomaly_webhooks_task(str(sent.anomaly.id), event) == (
                changed
            )
    assert sent.delivered == []


def test_nothing_is_sent_without_destinations_or_while_switched_off(sent, monkeypatch):
    features.update(
        sent.db, SimpleNamespace(id=None, username="t"), 0, {"anomalies": False}
    )
    assert tasks.send_anomaly_webhooks_task(str(sent.anomaly.id), "opened") == {
        "enabled": False
    }
    assert tasks.detect_anomalies_task.run() == {
        "skipped": True,
        "opened": [],
        "correlated": [],
        "ended": [],
    }
    monkeypatch.setattr(
        tasks.OutboundWebhookConfig,
        "from_settings",
        classmethod(lambda cls, **kwargs: make_config()),
    )
    assert tasks.send_anomaly_webhooks_task(str(sent.anomaly.id), "opened") == {
        "enabled": False
    }
    assert sent.delivered == []


def test_the_detection_task_queues_a_delivery_for_each_announcement(sent, monkeypatch):
    def detect(db, *, announced):
        announced(["a", "b"], [], [])
        announced([], ["c"], ["d"])
        return {"skipped": False, "opened": ["a", "b"], "correlated": ["c"]}

    monkeypatch.setattr(tasks, "detect_anomalies", detect)
    queued = []
    monkeypatch.setattr(
        tasks.send_anomaly_webhooks_task,
        "delay",
        lambda anomaly_id, event: queued.append((anomaly_id, event)),
    )
    result = tasks.detect_anomalies_task.run()
    assert result["opened"] == ["a", "b"]
    assert queued == [
        ("a", "opened"),
        ("b", "opened"),
        ("c", "correlated"),
        ("d", "ended"),
    ]
