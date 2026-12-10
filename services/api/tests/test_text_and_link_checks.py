"""Request text, rich text, framework slugs and stored links have one check each.

mosp's clean_text trims and bounds a request value, services/rich_text
clean_rich_text sanitises rich text, core/references FRAMEWORK_SLUG is the
form of a framework slug, and security/links checked_link and shown_link check
every link Keen stores or draws. The sweeps below refuse a second copy of each
and prove they would catch one; the contracts below hold every stored-link
check to the same refusals.
"""

import ast

import pytest
from app.schemas import ClauseEvidenceUrlsPayload
from app.security import links
from app.services import admin, frameworks, presentation
from app.services.audits.validation import clean_url
from app.services.rich_text import clean_rich_text
from mosp.services.errors import DomainError

from tests.source_tree import API

APP = API / "app"

# Refusals of a value Keen has written out again, so not the value as sent: a
# sanitised rich text, a link re-encoded without its blank values, and a
# source name matched as it is given.
REWRITTEN = {
    ("services/rich_text.py", "clean_rich_text"),
    ("services/presentation.py", "local_link"),
    ("services/managed_configurations.py", "export_rules"),
}
# Metric keys share the slug's characters, with a longer limit.
SLUG_LIKE = {"core/references.py", "services/isms/metric_values.py"}
# Document text is checked by its request schema and compared with the stored
# text to decide whether it makes a new revision, so it is sanitised as sent.
SANITISED = {"services/rich_text.py", "services/isms/documents.py"}


def _message(node: ast.Call) -> str:
    """The text of a refusal's message, or its fixed ending."""
    for arg in (*node.args, *(k.value for k in node.keywords if k.arg == "detail")):
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            return arg.value
        if isinstance(arg, ast.JoinedStr) and arg.values:
            last = arg.values[-1]
            if isinstance(last, ast.Constant):
                return str(last.value)
    return ""


def _named(node: ast.Call) -> str:
    callee = node.func
    if isinstance(callee, ast.Name):
        return callee.id
    if isinstance(callee, ast.Attribute):
        return callee.attr
    return ""


def _too_long(source: str) -> list[str]:
    """The functions that refuse a value as too long by hand."""
    found = []
    for function in ast.walk(ast.parse(source)):
        if isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
            found.extend(
                function.name
                for node in ast.walk(function)
                if isinstance(node, ast.Call)
                and _named(node) == "DomainError"
                and _message(node).endswith("too long")
            )
    return found


def _slug_patterns(source: str) -> int:
    return sum(
        isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and "A-Za-z0-9._:-" in node.value
        for node in ast.walk(ast.parse(source))
    )


def _sanitises(source: str) -> bool:
    return any(
        isinstance(node, ast.Call) and _named(node) == "sanitize_rich_text_html"
        for node in ast.walk(ast.parse(source))
    )


def _modules():
    for path in sorted(APP.rglob("*.py")):
        yield str(path.relative_to(APP)), path.read_text(encoding="utf-8")


def test_values_are_refused_as_too_long_only_by_the_shared_check():
    found = {
        (name, function)
        for name, source in _modules()
        for function in _too_long(source)
    }
    assert found == REWRITTEN


def test_the_slug_pattern_and_the_sanitiser_are_each_used_in_one_place():
    modules = dict(_modules())
    assert {name for name, src in modules.items() if _slug_patterns(src)} == SLUG_LIKE
    assert {name for name, src in modules.items() if _sanitises(src)} == SANITISED


def test_the_sweeps_find_a_check_written_by_hand():
    source = """
def save(payload):
    title = payload.title.strip()
    if len(title) > 256:
        raise DomainError(400, f"{label} is too long")
    if len(title) > 512:
        raise DomainError(status_code=400, detail="title is too long")
    if stale:
        raise DomainError(409, "Proposed too long ago; ask again")
    body = sanitize_rich_text_html(payload.body)
    if not scan_pattern(r"^[A-Za-z0-9._:-]+$").match(payload.framework):
        raise DomainError(400, "Invalid framework")
"""
    assert _too_long(source) == ["save", "save"]
    assert _slug_patterns(source) == 1
    assert _sanitises(source)


def test_rich_text_is_sanitised_and_bounded_before_and_after():
    assert clean_rich_text(
        "  <p>a</p><script>x</script> ", max_len=100, label="notes"
    ) == ("<p>a</p>x")
    assert clean_rich_text(None, max_len=10, label="notes") == ""
    # Escaping lengthens "&" to "&amp;", past the limit the value met as sent.
    for value in ("x" * 11, "<p>a & b</p>"):
        with pytest.raises(DomainError) as refused:
            clean_rich_text(value, max_len=12 if "&" in value else 10, label="notes")
        assert refused.value.detail == "notes is too long"


def test_a_local_link_drops_blank_values_and_the_offset():
    assert (
        presentation.local_link("/events.html", "q=ssh&offset=50&tag=&x=1", label="L")
        == "/events.html?q=ssh&x=1"
    )
    assert presentation.local_link("/", "", label="L") == "/"
    with pytest.raises(DomainError) as refused:
        presentation.local_link("/events.html", "q=" + "x" * 2048, label="L")
    assert refused.value.detail == "L is too long"


def _clause_evidence(url):
    payload = ClauseEvidenceUrlsPayload(evidence_mappings=[{"url": url}])
    (kept,) = admin._validate_clause_evidence_mappings(payload)
    return kept["url"]


# Every check of a link someone stores, and whether it takes a Keen page.
STORED = {
    "audit evidence": (clean_url, True),
    "clause evidence": (_clause_evidence, True),
    "upstream guidance": (frameworks.upstream_url, False),
    "diary link": (presentation.validate_diary_link_url, False),
    "any stored link": (links.checked_link, False),
}
# Links that would lead somewhere other than they appear to.
HOSTILE = [
    "javascript:alert(1)",
    "ftp://files.example/x",
    "//outside.example/x",
    "/\\outside.example/x",
    "https://trusted.example\\@outside.example/",
    "https://user:secret@trusted.example/",
    "https://trusted.example/‮x",
    "https://trusted.example/\tx",
]


@pytest.mark.parametrize("url", HOSTILE)
@pytest.mark.parametrize("name", sorted(STORED))
def test_every_stored_link_refuses_one_that_misleads(name, url):
    check, _ = STORED[name]
    with pytest.raises(DomainError) as refused:
        check(url)
    assert refused.value.status_code == 400


@pytest.mark.parametrize("url", [*HOSTILE, "/.//outside.example", "/event.html"])
def test_a_link_drawn_from_unchecked_text_is_left_out_when_it_misleads(url):
    assert links.shown_link(url) is None
    assert presentation._validate_event_source_url(url) is None


@pytest.mark.parametrize("name", sorted(STORED))
def test_every_stored_link_keeps_an_ordinary_one(name):
    check, local = STORED[name]
    assert check("  https://trusted.example/a?b=1 ") == "https://trusted.example/a?b=1"
    if local:
        assert check("/event.html?id=1") == "/event.html?id=1"
        with pytest.raises(DomainError):
            check("/.//outside.example")
    else:
        with pytest.raises(DomainError):
            check("/event.html?id=1")
    assert (
        links.shown_link(" https://trusted.example/a ") == "https://trusted.example/a"
    )
    assert links.shown_link(7) is None


def test_a_diary_link_may_be_an_address_drawn_as_it_is():
    mail = "mailto:security@trusted.example"
    assert presentation.validate_diary_link_url(mail) == mail
    for url, detail in (
        ("mailto:", "mailto: URL must include an address"),
        (
            "mailto:security@trusted.example\u202e",
            "Link URL must not contain hidden or look-alike characters",
        ),
    ):
        with pytest.raises(DomainError) as refused:
            presentation.validate_diary_link_url(url)
        assert refused.value.detail == detail
