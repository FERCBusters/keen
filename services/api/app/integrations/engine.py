"""Bounded extraction; identical normalization is used by preview and collection."""

import hashlib
import json
import math
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote, urljoin, urlsplit

from mosp.security.regex import scan_pattern
from mosp.security.urls import external_url

from .errors import IntegrationError, UnusableRecord
from .schema import Definition, has_dot_segment, pointer
from .transport import request

INVALID_VALUE = (
    "A record has an invalid timestamp or field value. "
    "Check mappings with a sample response."
)
# The skipped-record summary names at most this many distinct reasons.
SKIPPED_REASONS = 5
# A placeholder holds no brace, so each "{" starts at most one attempt and a
# detail path is filled in time linear in its length.
_DETAIL_FIELD = scan_pattern(r"\{([^{}]+)\}")


def timestamp(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return datetime.fromtimestamp(value, timezone.utc)
    result = datetime.fromisoformat(str(value))
    if result.tzinfo is None:
        raise IntegrationError(
            "Timestamp must include a timezone (or use Unix seconds)"
        )
    return result.astimezone(timezone.utc)


# The width of the column a measurement's source link is stored in.
MAX_LINK_CHARS = 2048


def normalize(record, definition):
    if not isinstance(record, dict):
        raise IntegrationError("Each record must be a JSON object")
    fields = {}
    for name, mapping in definition.fields.items():
        value = (
            mapping.value
            if mapping.value is not None
            else pointer(record, mapping.path)
        )
        if value is None:
            if name in {
                "id",
                "timestamp",
                "summary",
                "value",
                "period_start",
                "period_end",
            }:
                raise IntegrationError(
                    f"Required field {name} is missing at {mapping.path}"
                )
            continue
        value = mapping.values.get(str(value), value)
        if mapping.transform == "unix_ms":
            value = float(value) / 1000
        elif mapping.transform == "number":
            value = float(value)
            if not math.isfinite(value):
                raise IntegrationError("Numeric fields must be finite")
        elif mapping.transform == "boolean":
            if str(value).lower() not in ("true", "false", "0", "1"):
                raise IntegrationError(f"{name} is not a boolean")
            value = str(value).lower() in ("true", "1")
        elif mapping.transform == "json":
            value = json.dumps(value, sort_keys=True)
        else:
            value = str(value)
            if mapping.transform in ("lower", "upper"):
                value = getattr(value, mapping.transform)()
        fields[name] = value
    if not fields["id"] or not fields["summary"]:
        raise IntegrationError("Record identifier and summary must not be empty")
    fields["timestamp"] = timestamp(fields["timestamp"]).isoformat()
    if "severity" in fields:
        fields["severity"] = int(fields["severity"])
        if not 0 <= fields["severity"] <= 10:
            raise IntegrationError("Severity must be between 0 and 10")
    if definition.output == "measurement":
        fields["value"] = float(fields["value"])
        if not math.isfinite(fields["value"]):
            raise IntegrationError("Measurement must be finite")
        for name in ("period_start", "period_end"):
            fields[name] = date.fromisoformat(fields[name]).isoformat()
        if fields["period_start"] > fields["period_end"]:
            raise IntegrationError("Measurement period ends before it starts")
    if fields.get("url"):
        # A mapped number is no link; its text is refused as one.
        link = str(fields["url"])
        if len(link) > MAX_LINK_CHARS:
            # A measurement stores its link in a column of this width; a longer
            # one would be refused by the database and fail the whole run.
            raise IntegrationError("Source link is too long")
        # Checked as every stored link is.
        try:
            external_url(link)
        except ValueError:
            raise IntegrationError("Source link must be HTTP or HTTPS") from None
    return fields


def skipped_summary(reasons):
    """The records a run left out: how many, and the commonest reasons."""
    ordered = sorted(reasons.items(), key=lambda item: (-item[1], item[0]))
    return {
        "count": sum(reasons.values()),
        "reasons": [
            {"reason": reason, "count": count}
            for reason, count in ordered[:SKIPPED_REASONS]
        ],
    }


def collect(definition, base_url, auth, cursor=None, preview=False, fetch=request):
    """Collect a definition's records, leaving out any record it cannot use.

    One upstream record must not stop a run: a record whose values the
    definition cannot use (a missing or empty field, an unreadable or future
    timestamp, a link that is not HTTP(S), a detail path its values would
    steer) is counted under its reason and the run continues. The cursor moves
    only past records collected, so a future-dated record is read again once
    its time arrives. Request, time, size and pagination limits, and upstream
    failures, still end the run.
    """
    d = (
        definition
        if isinstance(definition, Definition)
        else Definition.model_validate(definition)
    )
    start = time.monotonic()
    url = base_url.rstrip("/") + d.path
    initial = (
        timestamp(cursor)
        if cursor
        else datetime.now(timezone.utc) - timedelta(days=d.initial_days)
    )
    since = (initial - timedelta(seconds=d.overlap_seconds)).isoformat()
    query, body = dict(d.query), dict(d.body) if d.body is not None else None
    if d.since_parameter:
        query[d.since_parameter] = since
    p = d.pagination
    if p.location == "query":
        target = query
    elif d.method != "POST" or body is None:
        raise IntegrationError("Body pagination requires POST and a JSON body")
    else:
        target = body
    number, seen = p.start, set()
    records: list[dict[str, Any]] = []
    pages, watermark = 0, initial
    skipped: dict[str, int] = {}
    total_bytes = 0
    requests = 0
    complete = False

    def prepare(item):
        """The record's fields and enriched copy, or UnusableRecord."""
        nonlocal requests, total_bytes
        if d.enrichments:
            if not isinstance(item, dict) or "_related" in item:
                raise UnusableRecord(
                    "Detail enrichment requires objects without a reserved _related key"
                )
            item = dict(item)
            item["_related"] = {}
            for detail in d.enrichments:
                if requests >= 100 or time.monotonic() - start > 110:
                    raise IntegrationError(
                        "Detail requests exceeded the request/time budget"
                    )

                def substitute(match):
                    value = pointer(item, match.group(1))
                    if value is None or isinstance(value, (dict, list)):
                        raise UnusableRecord(
                            "Detail path references a missing/non-scalar field"
                        )
                    return quote(str(value), safe="", errors="replace")

                path = _DETAIL_FIELD.sub(substitute, detail.path)
                if has_dot_segment(path):
                    raise UnusableRecord(
                        "A detail request value forms a . or .. path segment"
                    )
                related, _ = fetch(base_url.rstrip("/") + path, auth=auth, timeout=20)
                requests += 1
                total_bytes += len(json.dumps(related).encode())
                if total_bytes > 16 * 1024 * 1024:
                    raise IntegrationError("Run responses exceeded 16 MiB")
                item["_related"][detail.name] = related
        try:
            fields = normalize(item, d)
        except IntegrationError as refused:
            # Everything normalize refuses concerns this record's values.
            raise UnusableRecord(str(refused)) from None
        except (ValueError, TypeError, OverflowError):
            raise UnusableRecord(INVALID_VALUE) from None
        ts = timestamp(fields["timestamp"])
        if ts > datetime.now(timezone.utc) + timedelta(minutes=5):
            raise UnusableRecord("Record timestamp is in the future")
        return fields, item, ts

    while pages < (1 if preview else d.max_pages):
        if requests >= 100:
            raise IntegrationError("Run exceeded 100 requests; narrow the query")
        if time.monotonic() - start > 110:
            raise IntegrationError("Run exceeded its time budget; narrow the query")
        if p.mode in ("page", "offset"):
            target[p.parameter] = number
            if p.size_parameter:
                target[p.size_parameter] = p.size
        signature = json.dumps([url, query, body], sort_keys=True)
        if signature in seen:
            raise IntegrationError(
                "Pagination repeated a request; cursor was not advanced"
            )
        seen.add(signature)
        payload, headers = fetch(
            url,
            method=d.method,
            query=query,
            body=body,
            headers=d.headers,
            auth=auth,
            timeout=20,
        )
        requests += 1
        pages += 1
        total_bytes += len(json.dumps(payload).encode())
        if total_bytes > 16 * 1024 * 1024:
            raise IntegrationError("Run responses exceeded 16 MiB; narrow the query")
        items = pointer(payload, d.records_path)
        if not isinstance(items, list):
            raise IntegrationError("Records path must select a JSON array")
        for item in items:
            if len(records) >= (10 if preview else d.max_records):
                if preview:
                    break
                raise IntegrationError(
                    "Record limit reached; narrow the query or raise the bounded limit"
                )
            try:
                fields, item, ts = prepare(item)
            except UnusableRecord as refused:
                skipped[str(refused)] = skipped.get(str(refused), 0) + 1
                continue
            watermark = max(watermark, ts)
            records.append({"fields": fields, "record": item})
        if preview or p.mode == "none" or not items:
            complete = True
            break
        if p.mode in ("page", "offset"):
            if len(items) < p.size:
                complete = True
                break
            number += 1 if p.mode == "page" else p.size
        else:
            nxt = pointer(payload, p.next_path)
            if p.mode == "link":
                nxt = next_link(headers)
            if nxt is None or nxt == "":
                complete = True
                break
            if p.mode == "cursor":
                target[p.parameter] = str(nxt)
            else:
                new_url = urljoin(url, str(nxt))
                before, after = urlsplit(base_url), urlsplit(new_url)
                if (before.scheme, before.hostname, before.port or 443) != (
                    after.scheme,
                    after.hostname,
                    after.port or 443,
                ):
                    raise IntegrationError(
                        "Pagination cannot leave the connection origin"
                    )
                url, query = new_url, {}
    if not complete:
        raise IntegrationError(
            "Page limit reached; cursor was not advanced. Narrow the query or raise the bounded limit"
        )
    return records, watermark.isoformat(), pages, skipped_summary(skipped)


def next_link(headers) -> str | None:
    """The target of a Link header's rel="next" entry, if there is one.

    A target holds no "<", so each "<" starts at most one attempt and the
    search takes time linear in the header's length.
    """
    link = next((v for k, v in headers.items() if k.lower() == "link"), "")
    match = scan_pattern(r'<([^<>]+)>\s*;\s*rel="?next"?').search(link)
    return match.group(1) if match else None


def external_id(collector_id, record_id):
    # An upstream identifier can hold a lone surrogate, which has no UTF-8 form.
    return hashlib.sha256(
        (collector_id + "\0" + str(record_id)).encode("utf-8", "surrogatepass")
    ).hexdigest()
