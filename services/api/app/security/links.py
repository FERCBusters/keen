"""Links people store, as Keen checks them (no network request)."""

from __future__ import annotations

import unicodedata
from urllib.parse import urlsplit

from mosp.security.urls import external_url as _external_url

from app.security.invisible import BLANKS

# Controls, format characters, unassigned, private-use and surrogate code
# points, separators and marks (variation selectors and the combining
# grapheme joiner among them): none is drawn as what it is.
_HIDDEN = frozenset({"Cc", "Cf", "Cn", "Co", "Cs", "Zl", "Zp", "Mn", "Me"})
_MESSAGE = "Use an HTTP or HTTPS URL without embedded credentials or control characters"


def misleading(text: str) -> bool:
    """Whether a link holds a character that is shown as something it is not:
    a control (C1 included), a format character such as the right-to-left
    override, a line or paragraph separator, a space other than the ASCII
    one, a blank letter, a combining mark or variation selector, or any other
    character that draws as nothing; or, in its host, any character outside
    ASCII that is not a letter or digit (a division slash drawn like "/")."""
    if any(
        c in BLANKS
        or unicodedata.category(c) in _HIDDEN
        or (unicodedata.category(c) == "Zs" and c != " ")
        for c in text
    ):
        return True
    try:
        host = urlsplit(text).hostname or ""
    except ValueError:
        return False
    return any(not c.isascii() and not c.isalnum() for c in host)


def external_url(value: str | None, *, allow_relative: bool = False) -> str | None:
    """mosp's check of a stored link (HTTP or HTTPS, no credentials, no
    backslash or ASCII control), which also refuses every misleading
    character (see ``misleading``)."""
    if misleading((value or "").strip()):
        raise ValueError(_MESSAGE)
    return _external_url(value, allow_relative=allow_relative)
