"""Links people store, as Keen checks them (no network request)."""

from __future__ import annotations

import unicodedata

from mosp.security.urls import external_url as _external_url

from app.security.invisible import drawn

_MESSAGE = "Use an HTTP or HTTPS URL without embedded credentials or control characters"


def external_url(value: str | None, *, allow_relative: bool = False) -> str | None:
    """mosp's check of a stored link (HTTP or HTTPS, no credentials, no
    backslash or ASCII control), which also refuses every other character that
    is shown as something it is not: C1 controls, format characters such as
    the right-to-left override, line and paragraph separators, spaces other
    than the ASCII one, and characters that draw as nothing."""
    text = (value or "").strip()
    if drawn(text) != text or any(
        unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp")
        or (unicodedata.category(c) == "Zs" and c != " ")
        for c in text
    ):
        raise ValueError(_MESSAGE)
    return _external_url(value, allow_relative=allow_relative)
