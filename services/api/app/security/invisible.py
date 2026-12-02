"""Characters that draw as nothing.

Unicode's default-ignorable code points (format characters, joiners,
variation selectors, tag characters, fillers) show as nothing by themselves,
yet a run of them can spell text a model reads, or pad a name so that what
follows it is pushed out of sight. Text Keen keeps from outside and shows to
people keeps only those that change how the visible text around them is
drawn: one variation selector right after a character, and one joiner
between two characters (as emoji and some scripts need). Everything else is
removed.
"""

from __future__ import annotations

import re

from mosp.security.regex import scan_pattern

# Default_Ignorable_Code_Point (Unicode DerivedCoreProperties).
_IGNORABLE = (
    "\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b-\u200f"
    "\u202a-\u202e\u2060-\u206f\u3164\ufe00-\ufe0f\ufeff\uffa0\ufff0-\ufff8"
    "\U0001bca0-\U0001bca3\U0001d173-\U0001d17a\U000e0000-\U000e0fff"
)
_RUN = scan_pattern(f"[{_IGNORABLE}]+")
_SELECTORS = frozenset(chr(code) for code in range(0xFE00, 0xFE10))
_JOINERS = frozenset("\u200c\u200d")
# Letters that draw as blank space; a name keeps them only as a space.
BLANKS = frozenset("\u115f\u1160\u3164\uffa0\u2800")


def _kept(run: re.Match[str]) -> str:
    text, start, end = run.string, run.start(), run.end()
    if start == 0:
        return ""
    kept = run.group()
    shown = ""
    if kept[0] in _SELECTORS:
        shown, kept = kept[0], kept[1:]
    if kept[:1] in _JOINERS and end < len(text):
        shown += kept[0]
    return shown


def drawn(text: str) -> str:
    """``text`` without the characters that draw as nothing, bar one variation
    selector right after a character and one joiner between two."""
    return _RUN.sub(_kept, text)
