"""Requests to the language model the operator configured for Keen chat.

Any OpenAI-compatible chat completions API: Keen posts the conversation and
the tools it offers to ``KEEN_CHAT_BASE_URL``/chat/completions and reads one
answer, with no streaming. The model is a third party that may be careless or
hostile, so its answers are read like any upstream's: through the collectors'
HTTP boundary (``app.ingest.http``: HTTPS with verified certificates, the
destination resolved and pinned, loopback and link-local addresses refused, no
redirects, no proxy environment, no cookies kept, one deadline and a bounded
answer), decoded with ``decode_json``, and reduced to text and well-formed tool
calls. Errors name the failure without the provider's response body or the API
key.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from typing import Any

import httpx2 as httpx
from mosp.security.json_shape import MAX_DECODED_VALUES, decode_json, decodes_within
from mosp.security.redaction import storable, storable_text
from mosp.security.regex import scan_pattern
from mosp.services.errors import DomainError

from app.core.config import settings
from app.ingest.http import WALL_CLOCK, no_cookies
from app.ingest.http import client as ingestion_client

# A tool call's arguments, as the model sends them: room for a document's text.
MAX_ARGUMENTS_CHARS = 400_000
# All the calls of one answer together, read and decoded at once. Keen keeps
# at most store.KEPT_ARGUMENT_CHARS of each call's arguments once it has been
# answered, so only the answer being handled holds this much.
MAX_ANSWER_ARGUMENTS_CHARS = 800_000
_NAME = scan_pattern(r"[A-Za-z0-9_]{1,64}")
_CALL_ID = scan_pattern(r"[\x21-\x7e]{1,64}")
_UNEXPECTED = "The language model returned an answer Keen cannot read"


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    # As the model sent them, which history replays to it.
    raw_arguments: str
    arguments: dict[str, Any]
    # Why the call cannot be made, when it cannot.
    problem: str | None = None


@dataclass(frozen=True)
class Answer:
    content: str
    tool_calls: list[ToolCall]
    tokens: int


def _values(text: str | bytes) -> int:
    """The bound ``decodes_within`` uses: each value after the first follows a
    comma, and each array or object opens with a bracket."""
    if isinstance(text, bytes):
        return text.count(b",") + text.count(b"[") + text.count(b"{") + 1
    return text.count(",") + text.count("[") + text.count("{") + 1


def _call(item: Any, budget: list[int]) -> ToolCall:
    """One call of an answer. ``budget`` holds how many more values, and how
    many more characters, the answer's calls may decode together."""
    item = item if isinstance(item, dict) else {}
    function = item.get("function")
    function = function if isinstance(function, dict) else {}
    raw_id = item.get("id")
    call_id = (
        raw_id
        if isinstance(raw_id, str) and _CALL_ID.fullmatch(raw_id)
        else "call_" + uuid.uuid4().hex
    )
    name = function.get("name")
    raw = function.get("arguments")
    # Kept as PostgreSQL can hold it: no NUL or lone surrogate.
    raw = storable_text(raw) if isinstance(raw, str) else "{}"
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        return ToolCall(call_id, "invalid", "{}", {}, "No such tool")
    if len(raw) > MAX_ARGUMENTS_CHARS:
        return ToolCall(call_id, name, "{}", {}, "The arguments are too long")
    # Arguments are a JSON text written inside the answer, where escapes hide
    # their structure from the answer's own count, so they are counted again
    # before decoding: the calls of one answer together decode no more than
    # MAX_DECODED_VALUES values from no more than MAX_ANSWER_ARGUMENTS_CHARS.
    values = _values(raw)
    budget[1] -= len(raw)
    if budget[1] < 0:
        return ToolCall(
            call_id, name, "{}", {}, "The arguments of this answer's calls are too long"
        )
    if values > budget[0]:
        return ToolCall(
            call_id,
            name,
            "{}",
            {},
            "The arguments of this answer's calls hold too many values",
        )
    budget[0] -= values
    try:
        arguments = decode_json(raw) if raw.strip() else {}
    except ValueError:
        arguments = None
    if not isinstance(arguments, dict):
        return ToolCall(call_id, name, "{}", {}, "The arguments are not a JSON object")
    return ToolCall(call_id, name, raw, storable(arguments))


def _distinct(calls: list[ToolCall]) -> list[ToolCall]:
    """Calls with an id each their own: a repeated id would tie two results
    to one call when the conversation is replayed."""
    seen: set[str] = set()
    out = []
    for call in calls:
        if call.id in seen:
            call = replace(call, id="call_" + uuid.uuid4().hex)
        seen.add(call.id)
        out.append(call)
    return out


def read_answer(data: Any, *, max_calls: int, decoded: int = 0) -> Answer:
    """The text and tool calls of a chat completions answer, of which
    ``decoded`` values were decoded already."""
    choices = data.get("choices") if isinstance(data, dict) else None
    choice = choices[0] if isinstance(choices, list) and choices else None
    message = choice.get("message") if isinstance(choice, dict) else None
    if not isinstance(message, dict):
        raise DomainError(502, _UNEXPECTED)
    content = message.get("content")
    calls = message.get("tool_calls")
    calls = calls if isinstance(calls, list) else []
    usage = data.get("usage")
    tokens = usage.get("total_tokens") if isinstance(usage, dict) else None
    budget = [MAX_DECODED_VALUES - decoded, MAX_ANSWER_ARGUMENTS_CHARS]
    return Answer(
        content=content if isinstance(content, str) else "",
        # Calls past the most one answer may make are not made, nor replayed.
        tool_calls=_distinct([_call(item, budget) for item in calls[:max_calls]]),
        # bool is an int; a count is not.
        tokens=tokens if type(tokens) is int and tokens > 0 else 0,
    )


def complete(
    messages: list[dict], tools: list[dict], *, timeout: float, max_calls: int
) -> Answer:
    """Ask the model for its next answer to ``messages``."""
    headers = {"Accept": "application/json"}
    if settings.chat_api_key:
        headers["Authorization"] = f"Bearer {settings.chat_api_key}"
    body = {
        "model": settings.chat_model,
        "messages": messages,
        "tools": tools,
        "tool_choice": "auto",
        "max_tokens": settings.chat_max_output_tokens,
        "stream": False,
    }
    if settings.chat_temperature is not None:
        body["temperature"] = settings.chat_temperature
    try:
        with ingestion_client(
            base_url=settings.chat_base_url,
            headers=headers,
            timeout=timeout,
            cookies=no_cookies(),
        ) as client:
            # The whole request, however slowly the answer arrives, ends
            # within ``timeout``.
            response = client.post(
                "/chat/completions", json=body, extensions={WALL_CLOCK: timeout}
            )
            status = response.status_code
            if status in (401, 403):
                raise DomainError(
                    502,
                    "The language model refused Keen's API key. Ask an "
                    "administrator to check Keen's chat settings.",
                )
            if status == 429:
                raise DomainError(
                    503,
                    "The language model is busy or over its quota; try again shortly",
                )
            if status != 200:
                raise DomainError(
                    502, f"The language model answered with status {status}"
                )
            # A parsed answer costs many times its size, and up to
            # agent.MODEL_REQUESTS of them are read at once in an API process
            # with no memory limit of its own: an answer is decoded only if it
            # holds no more values than any real completion needs.
            if not decodes_within(response.content):
                raise DomainError(
                    502, "The language model's answer was not one Keen can read"
                )
            decoded = _values(response.content)
            data = decode_json(response.content)
    except (ValueError, OSError, httpx.HTTPError) as exc:
        raise DomainError(502, "Keen could not reach the language model") from exc
    return read_answer(data, max_calls=max_calls, decoded=decoded)
