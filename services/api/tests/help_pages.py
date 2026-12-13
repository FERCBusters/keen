"""Read Help pages' own words, as tests that hold Help to the code need them.

A Help page keeps its own words between its content markers, and the build
frames them from contents.json, so a topic can span a chapter's pages.
"""

from pathlib import Path

HELP = Path(__file__).resolve().parents[3] / "services/ui/public/help"


def help_words(*names):
    """The words of the named Help pages, joined, without their frames."""
    parts = []
    for name in names:
        text = (HELP / name).read_text(encoding="utf-8")
        parts.append(
            text[text.index("<!-- content -->") : text.index("<!-- /content -->")]
        )
    return "\n".join(parts)
