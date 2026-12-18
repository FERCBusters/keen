"""The page upstream that shows a collected record.

A collector that can name the web page where its upstream shows a record
builds the link with ``upstream_page`` and keeps it as its pointer's ``url``.
The Events list offers that link in its Links column, and an event's page
opens it. ``presentation.extract_source_url`` reads it back.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

from mosp.security.regex import scan_pattern
from mosp.security.urls import shown_link

from app.ingest.http import within

_COMMIT = scan_pattern(r"[0-9a-f]{7,64}")


def commit_id(value: Any) -> str | None:
    """A commit's SHA an upstream gave, or None for anything else, the zero
    SHA of a branch that did not exist yet among them."""
    if isinstance(value, str) and _COMMIT.fullmatch(value) and value.strip("0"):
        return value
    return None


def record_number(value: Any) -> int | None:
    """A positive whole number an upstream gave, such as an issue's or a
    comment's, or None for anything else."""
    return value if type(value) is int and value > 0 else None


def upstream_page(
    base: str,
    *path: str | int,
    query: Mapping[str, str] | None = None,
    fragment: str = "",
) -> str | None:
    """The link to a page under ``base``, the upstream's web address, or None
    when the parts make no link a page may draw.

    Each part of ``path`` is one segment or a run of them, such as a GitLab
    project's ``group/subgroup/name`` or a branch named ``release/1.2``, and
    is percent-encoded. A part holding an empty segment or a dot segment
    (``.`` or ``..``) makes no link, so a part an upstream chose cannot lead
    away from the record's page. ``query`` is encoded as a query string.
    ``fragment`` is sent as written, so a collector builds it only from values
    it has checked. A link outside ``base``, or one a page may not draw,
    makes no link.
    """
    root = base.rstrip("/")
    try:
        parts = urlsplit(root)
    except ValueError:
        return None
    if parts.query or parts.fragment:
        return None
    segments = []
    for part in path:
        if isinstance(part, bool) or not isinstance(part, (str, int)):
            return None
        text = str(part)
        if any(segment in ("", ".", "..") for segment in text.split("/")):
            return None
        segments.append(quote(text, safe="/"))
    link = "/".join([root, *segments])
    if query:
        link += "?" + urlencode(query)
    if fragment:
        link += "#" + fragment
    return link if shown_link(link) == link and within(link, root) else None
