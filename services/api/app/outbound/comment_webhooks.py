from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterable
from urllib.parse import urlsplit

import httpx2 as httpx
from mosp.security.regex import scan_pattern

from app.core.config import settings
from app.ingest.http import client as secure_http_client
from app.outbound.signing import signature_headers

log = logging.getLogger(__name__)


_SPLIT_RE = scan_pattern(r"[\s,]+")


def _split_urls(raw: str | None) -> list[str]:
    if not raw:
        return []
    parts = [p.strip() for p in _SPLIT_RE.split(str(raw)) if p and p.strip()]
    # Preserve order but de-dupe.
    out: list[str] = []
    seen: set[str] = set()
    for p in parts:
        if p in seen:
            continue
        seen.add(p)
        out.append(p)
    return out


def _safe_url_hint(url: str) -> str:
    """Return a log-safe hint for a URL (no query/token leakage)."""
    try:
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            return "(url)"
        # hostname excludes userinfo, paths, query strings and fragments.
        return f"{parsed.scheme}://{parsed.hostname}"
    except Exception:
        return "(url)"


def _parse_json_headers(raw: str | None) -> dict[str, str]:
    if not raw:
        return {}
    try:
        obj = json.loads(raw)
        if not isinstance(obj, dict):
            return {}
        out: dict[str, str] = {}
        for k, v in obj.items():
            if k is None or v is None:
                continue
            key_str = str(k)
            if not key_str or not scan_pattern(r"^[a-zA-Z0-9_-]+$").match(key_str):
                continue
            out[key_str] = str(v)
        return out
    except Exception:
        return {}


def _abs_url(path: str) -> str:
    return settings.public_base_url + path


def build_comment_links(record_path: str) -> dict[str, str]:
    """Absolute links to the thread on its record and to the comments list.

    ``record_path`` is the Keen path ``targets.Target.url`` builds.
    """
    return {
        "record": _abs_url(record_path),
        "comments": _abs_url("/comments.html"),
    }


@dataclass(frozen=True)
class OutboundWebhookConfig:
    slack_urls: list[str]
    teams_urls: list[str]
    google_chat_urls: list[str]
    generic_urls: list[str]
    generic_headers: dict[str, str]
    generic_signing_secret: str
    timeout_seconds: float

    @classmethod
    def from_settings(cls, *, event: str = "created") -> "OutboundWebhookConfig":
        """Build a config from env.

        event: "created" (new thread), "reply" (new post on existing thread)
        or "anomaly" (an anomaly opened, sources joined one, or it ended).
        Every event shares the generic headers, signing secret and timeout.
        """

        # Anything other than a reply or an anomaly reads the comment URLs.
        ev = (event or "created").strip().lower()
        if ev == "anomaly":
            slack_raw = settings.anomaly_webhook_slack_urls
            teams_raw = settings.anomaly_webhook_teams_urls
            gchat_raw = settings.anomaly_webhook_google_chat_urls
            generic_raw = settings.anomaly_webhook_generic_urls
        elif ev == "reply":
            use_fallback = settings.comment_reply_webhook_use_comment_urls_if_empty

            slack_raw = settings.comment_reply_webhook_slack_urls or (
                settings.comment_webhook_slack_urls if use_fallback else ""
            )
            teams_raw = settings.comment_reply_webhook_teams_urls or (
                settings.comment_webhook_teams_urls if use_fallback else ""
            )
            gchat_raw = settings.comment_reply_webhook_google_chat_urls or (
                settings.comment_webhook_google_chat_urls if use_fallback else ""
            )
            generic_raw = settings.comment_reply_webhook_generic_urls or (
                settings.comment_webhook_generic_urls if use_fallback else ""
            )
        else:
            slack_raw = settings.comment_webhook_slack_urls
            teams_raw = settings.comment_webhook_teams_urls
            gchat_raw = settings.comment_webhook_google_chat_urls
            generic_raw = settings.comment_webhook_generic_urls

        return cls(
            slack_urls=_split_urls(slack_raw),
            teams_urls=_split_urls(teams_raw),
            google_chat_urls=_split_urls(gchat_raw),
            generic_urls=_split_urls(generic_raw),
            generic_headers=_parse_json_headers(
                settings.comment_webhook_generic_headers_json
            ),
            generic_signing_secret=str(
                settings.comment_webhook_signing_secret or ""
            ).strip(),
            timeout_seconds=float(settings.comment_webhook_timeout_seconds or 6.0),
        )

    def any_enabled(self) -> bool:
        return bool(
            self.slack_urls
            or self.teams_urls
            or self.google_chat_urls
            or self.generic_urls
        )


CREATED = "keen.comment.created"
REPLIED = "keen.comment.replied"
ANOMALY_OPENED = "keen.anomaly.opened"
ANOMALY_CORRELATED = "keen.anomaly.correlated"
ANOMALY_ENDED = "keen.anomaly.ended"
ANOMALY_TYPES = (ANOMALY_OPENED, ANOMALY_CORRELATED, ANOMALY_ENDED)
# Each announcement detection makes, and the payload type it sends.
ANOMALY_EVENTS = {
    "opened": ANOMALY_OPENED,
    "correlated": ANOMALY_CORRELATED,
    "ended": ANOMALY_ENDED,
}
_ANOMALY_HEADS = {
    ANOMALY_OPENED: "Anomaly detected",
    ANOMALY_CORRELATED: "Sources changed together",
    ANOMALY_ENDED: "Anomaly ended",
}


def build_anomaly_payload(
    *, event_type: str, anomaly: dict[str, Any], link: str
) -> dict[str, Any]:
    """The canonical JSON an anomaly sends: what changed and where to review
    it. It carries counts and source names, never an event's content."""
    return {"type": event_type, "anomaly": anomaly, "links": {"record": link}}


def build_generic_payload(
    *,
    record: dict[str, Any],
    thread: dict[str, Any],
    post: dict[str, Any],
    links: dict[str, str],
    event: dict[str, Any] | None = None,
    controls: list[dict[str, Any]] | None = None,
    event_type: str = CREATED,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the canonical JSON payload sent to generic webhooks.

    event_type is keen.comment.created or keen.comment.replied. ``event`` and
    ``controls`` describe an evidence event and its mapped controls, for a
    thread on an event.
    """

    payload: dict[str, Any] = {
        "type": event_type,
        "record": record,
        "thread": thread,
        "post": post,
        "links": links,
    }
    if event is not None:
        payload["event"] = event
        payload["controls"] = controls or []
    if extra:
        payload.update(extra)
    return payload


# Comment text, usernames, record titles and event summaries (which come from
# evidence sources) are untrusted. Each chat service reads its own syntax in message text:
# <url|label> links and <!channel> or <users/all> mentions in Slack and Google
# Chat, [label](url) links in Teams. Slack documents entity escapes for its
# syntax; Google Chat documents none, so its brackets become lookalikes, as do
# Teams' link brackets. Untrusted text then forms no labelled links or
# mentions, though a bare URL in it can still show as a link.
_SLACK_TEXT = str.maketrans({"&": "&amp;", "<": "&lt;", ">": "&gt;"})
_CHAT_TEXT = str.maketrans({"<": "\u2039", ">": "\u203a"})
_TEAMS_TEXT = str.maketrans(
    {"<": "\u2039", ">": "\u203a", "[": "\uff3b", "]": "\uff3d"}
)


def _plain(value: Any, table: dict[int, str] | None) -> str:
    text = str(value)
    return text.translate(table) if table else text


def _compact_text(payload: dict[str, Any], table: dict[int, str] | None = None) -> str:
    """Build a friendly plain-text summary used for Slack/Teams/Chat.

    ``table`` neutralises the chat service's markup in untrusted values.
    """

    record = payload.get("record") or {}
    ev = payload.get("event")
    post = payload.get("post") or {}
    thread = payload.get("thread") or {}
    links = payload.get("links") or {}
    reply = payload.get("type") == REPLIED

    label = _plain(record.get("label") or "a record", table)
    thread_author = _plain(
        thread.get("created_by_username") or thread.get("created_by_user_id") or "",
        table,
    )
    post_author = _plain(
        post.get("author_username") or post.get("author_user_id") or "", table
    )
    body = _plain(post.get("body") or "", table)

    lines = [f"New reply on {label}" if reply else f"New comment on {label}"]
    if ev:
        source = _plain(ev.get("source") or "", table)
        when = _plain(ev.get("timestamp") or "", table)
        lines.append(f"Source: {source}{(' · ' + when) if when else ''}")
    if reply:
        as_role = _plain((payload.get("reply") or {}).get("as") or "", table).strip()
        if thread_author:
            lines.append(f"Thread started by: {thread_author}")
        if post_author:
            lines.append(
                f"Replied by: {post_author} ({as_role})"
                if as_role
                else f"Replied by: {post_author}"
            )
    elif thread_author:
        lines.append(f"Comment by: {thread_author}")

    ctrl_refs = [
        _plain(ref, table)
        for c in payload.get("controls") or []
        if (ref := str((c or {}).get("ref") or "").strip())
    ]
    ctrl_part = f"\nControls: {', '.join(ctrl_refs[:12])}" if ctrl_refs else ""
    if len(ctrl_refs) > 12:
        ctrl_part += f" (+{len(ctrl_refs) - 12} more)"

    link = str(links.get("record") or "")
    link_part = f"\nOpen: {link}" if link else ""

    head = "\n".join(line for line in lines if line.strip())
    return f"{head}\n\n{body}".strip() + ctrl_part + link_part


def _duration(seconds: float) -> str:
    """How long a change lasted, to the minute below a day and to the hour
    above."""
    minutes = int(seconds // 60)
    if minutes < 1:
        return "under a minute"
    hours, minutes = divmod(minutes, 60)
    if not hours:
        return f"{minutes} min"
    days, hours = divmod(hours, 24)
    if days:
        return f"{days} d {hours} h" if hours else f"{days} d"
    return f"{hours} h {minutes} min" if minutes else f"{hours} h"


def _lasted(anomaly: dict[str, Any]) -> str | None:
    try:
        started = datetime.fromisoformat(str(anomaly["started_at"]))
        ended = datetime.fromisoformat(str(anomaly["ended_at"]))
    except (KeyError, TypeError, ValueError):
        return None
    return _duration((ended - started).total_seconds())


def _anomaly_text(payload: dict[str, Any], table: dict[int, str] | None = None) -> str:
    """A plain-text summary of an anomaly; source names come from evidence
    sources and are neutralised like any other untrusted text. One that has
    ended says when, and how long it lasted."""
    anomaly = payload.get("anomaly") or {}
    event = str(payload.get("type"))
    head = _ANOMALY_HEADS.get(event, _ANOMALY_HEADS[ANOMALY_OPENED])
    lines = [f"{head}: {_plain(anomaly.get('title') or 'a source', table)}"]
    if anomaly.get("started_at"):
        lines.append(f"Started: {_plain(anomaly['started_at'], table)} UTC")
    if anomaly.get("ended_at"):
        lines.append(f"Ended: {_plain(anomaly['ended_at'], table)} UTC")
        lasted = _lasted(anomaly)
        if lasted:
            lines.append(f"Lasted: {lasted}")
    for member in (anomaly.get("members") or [])[:12]:
        kind = str(member.get("kind") or "")
        name = _plain(member.get("label") or member.get("source") or "", table)
        if kind == "spike":
            lines.append(
                f"{name}: {int(member.get('observed_events') or 0)} events, about "
                f"{round(float(member.get('expected_events') or 0))} usual"
            )
        else:
            lines.append(f"{name}: {kind.replace('_', ' ')}")
    if anomaly.get("broad"):
        lines.append("Most watched sources changed: check Keen's own collection first.")
    if event == ANOMALY_ENDED and anomaly.get("status") == "open":
        lines.append("It is still open for review.")
    link = str((payload.get("links") or {}).get("record") or "")
    if link:
        lines.append(f"Open: {link}")
    return "\n".join(lines)


def _text(payload: dict[str, Any], table: dict[int, str] | None = None) -> str:
    if payload.get("type") in ANOMALY_TYPES:
        return _anomaly_text(payload, table)
    return _compact_text(payload, table)


_EMOJI = {
    REPLIED: ":speech_balloon:",
    ANOMALY_OPENED: ":warning:",
    ANOMALY_CORRELATED: ":link:",
    ANOMALY_ENDED: ":checkered_flag:",
}


def slack_payload(payload: dict[str, Any]) -> dict[str, Any]:
    links = payload.get("links") or {}
    link = str(links.get("record") or "")
    text = _text(payload, _SLACK_TEXT)

    # Slack supports mrkdwn and <url|label>.
    if link:
        text = text.replace(f"Open: {link}", f"Open: <{link}|View in Keen>")

    emoji = _EMOJI.get(str(payload.get("type")), ":memo:")
    return {"text": f"{emoji} {text}"}


def google_chat_payload(payload: dict[str, Any]) -> dict[str, Any]:
    return {"text": _text(payload, _CHAT_TEXT)}


def teams_payload(payload: dict[str, Any]) -> dict[str, Any]:
    links = payload.get("links") or {}
    link = str(links.get("record") or "")
    is_reply = payload.get("type") == REPLIED

    # Microsoft Teams Incoming Webhook (MessageCard)
    if payload.get("type") in ANOMALY_TYPES:
        title = _plain(
            (payload.get("anomaly") or {}).get("title") or "Anomaly", _TEAMS_TEXT
        )
        summary = "Keen anomaly"
    else:
        record = payload.get("record") or {}
        title = _plain(
            record.get("label") or ("New reply" if is_reply else "New comment"),
            _TEAMS_TEXT,
        )
        summary = "Keen comment reply" if is_reply else "Keen comment"
    txt = _text(payload, _TEAMS_TEXT)
    if link:
        # MessageCard supports basic markdown links.
        txt += f"\n\n[View in Keen]({link})"
    return {
        "@type": "MessageCard",
        "@context": "https://schema.org/extensions",
        "summary": summary,
        "title": f"Keen: {title}",
        "text": txt,
    }


class _TemporarySendError(RuntimeError):
    pass


def _post_json(
    client: httpx.Client,
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str] | None = None,
) -> int:
    with client.stream("POST", url, json=payload, headers=headers or {}) as response:
        return int(response.status_code)


def _send_many(
    *,
    client: httpx.Client,
    urls: Iterable[str],
    mk_payload,
    base_payload: dict[str, Any],
    extra_headers: dict[str, str] | None = None,
    log_prefix: str,
    retry_on_status: set[int] | None = None,
) -> tuple[int, int]:
    sent = 0
    failed = 0
    retry_on_status = retry_on_status or set()

    for url in urls:
        try:
            p = mk_payload(base_payload)
            code = _post_json(client, url, p, headers=extra_headers)
            if 200 <= code < 300:
                sent += 1
                continue
            failed += 1
            if code in retry_on_status or code >= 500:
                raise _TemporarySendError(
                    f"{log_prefix} temporary failure: HTTP {code}"
                )
            # 4xx is typically a configuration error; don't retry.
            log.warning(
                "%s webhook returned HTTP %s (%s)",
                log_prefix,
                code,
                _safe_url_hint(url),
            )
        except _TemporarySendError:
            raise
        except Exception:
            failed += 1
            # Network/DNS/etc. -> retry.
            raise _TemporarySendError(
                f"{log_prefix} delivery failed; check connectivity and configuration"
            ) from None

    return sent, failed


def send_comment_created_webhooks(
    config: OutboundWebhookConfig, generic_payload: dict[str, Any]
) -> dict[str, Any]:
    """Send the 'comment created' webhook fanout."""
    return _fan_out(config, generic_payload)


def send_anomaly_webhooks(
    config: OutboundWebhookConfig, generic_payload: dict[str, Any]
) -> dict[str, Any]:
    """Send an anomaly's webhook fanout; its payload's ``type`` is one of
    ANOMALY_TYPES."""
    return _fan_out(config, generic_payload)


def _fan_out(
    config: OutboundWebhookConfig, generic_payload: dict[str, Any]
) -> dict[str, Any]:
    """Send one payload to every configured destination.

    Returns a dict with counts by channel (best-effort).
    Raises _TemporarySendError for retry-worthy errors.
    """

    if not config.any_enabled():
        return {"enabled": False}

    # Keep a short connect timeout; most endpoints are public.
    timeout = httpx.Timeout(
        config.timeout_seconds, connect=min(config.timeout_seconds, 3.0)
    )

    out: dict[str, Any] = {"enabled": True}

    with secure_http_client(
        timeout=timeout, follow_redirects=False, verify=True, trust_env=False
    ) as client:
        # Chat services; a temporary failure stops the fan-out for a retry.
        for name, urls, mk_payload in (
            ("slack", config.slack_urls, slack_payload),
            ("teams", config.teams_urls, teams_payload),
            ("google_chat", config.google_chat_urls, google_chat_payload),
        ):
            out[f"{name}_sent"], out[f"{name}_failed"] = _send_many(
                client=client,
                urls=urls,
                mk_payload=mk_payload,
                base_payload=generic_payload,
                log_prefix=name,
                retry_on_status={429},
            )

        # Generic (send canonical JSON so optional signature can be verified)
        generic_headers = dict(config.generic_headers or {})
        body = json.dumps(
            generic_payload, separators=(",", ":"), sort_keys=True
        ).encode("utf-8")
        generic_headers.setdefault("Content-Type", "application/json")

        g_sent = 0
        g_failed = 0
        for url in config.generic_urls:
            headers = dict(generic_headers)
            if config.generic_signing_secret:
                # Signed as each delivery is sent, so its timestamp is current.
                headers.update(signature_headers(config.generic_signing_secret, body))
            try:
                with client.stream(
                    "POST", url, content=body, headers=headers
                ) as response:
                    code = int(response.status_code)
                if 200 <= code < 300:
                    g_sent += 1
                else:
                    g_failed += 1
                    if code == 429 or code >= 500:
                        raise _TemporarySendError(
                            f"generic temporary failure: HTTP {code}"
                        )
                    log.warning(
                        "generic webhook returned HTTP %s (%s)",
                        code,
                        _safe_url_hint(url),
                    )
            except _TemporarySendError:
                raise
            except Exception:
                g_failed += 1
                raise _TemporarySendError(
                    "Generic webhook delivery failed; check connectivity and configuration"
                ) from None

        out["generic_sent"], out["generic_failed"] = g_sent, g_failed

    return out


def send_comment_reply_webhooks(
    config: OutboundWebhookConfig, generic_payload: dict[str, Any]
) -> dict[str, Any]:
    """Send the 'comment replied' webhook fanout.

    This reuses the same fanout implementation as a new thread; the payload's
    `type` should be `keen.comment.replied`.
    """

    return _fan_out(config, generic_payload)
