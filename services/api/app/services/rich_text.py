"""Rich text people store, kept to the formatting Keen allows."""

from __future__ import annotations

from mosp.security.rich_text import sanitize_rich_text_html
from mosp.services.errors import DomainError
from mosp.services.text import clean_text


def clean_rich_text(raw: str | None, *, max_len: int, label: str) -> str:
    """Trim, length-check and allowlist-sanitise a rich-text HTML field.

    The UI renders these fields as HTML. The backend is the authoritative
    sanitiser (the browser's is defence in depth), so every stored rich-text
    value passes through mosp's allowlist here. Sanitising can lengthen a value
    by escaping it, so the limit holds before and after.
    """
    value = clean_text(raw, max_len=max_len, label=label)
    cleaned = sanitize_rich_text_html(value)
    if len(cleaned) > max_len:
        raise DomainError(status_code=400, detail=f"{label} is too long")
    return cleaned
