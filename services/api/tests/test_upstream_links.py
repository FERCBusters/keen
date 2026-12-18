"""Each collected event links to the page upstream that shows it, where one exists.

A collector keeps the link as its pointer's ``url``, built by
``app.ingest.links.upstream_page``, which encodes each part and refuses a link
outside the upstream's own web address. The Events list's Links column and an
event's page read it back through ``presentation.extract_source_url``.

``test_pointer_links_are_built_by_the_shared_helper`` scans every collector
and refuses a pointer link written by hand.
"""

from __future__ import annotations

import ast
import json
import textwrap
from datetime import datetime
from pathlib import Path

import httpx2 as httpx
import pytest
from app.core.config import settings
from app.ingest import cloudwatch_logs as cw
from app.ingest import gitea_compatible as gc
from app.ingest import github, gitlab
from app.ingest import taiga as tg
from app.ingest.links import commit_id, record_number, upstream_page
from app.services.presentation import extract_source_url

from tests.source_tree import SOURCES, name_in

SHA_A = "a" * 40
SHA_B = "b" * 40
ZERO = "0" * 40


# --- The shared builder --------------------------------------------------------


@pytest.mark.parametrize(
    "base,path,options,expected",
    [
        (
            "https://forge.example/",
            ("team", "repo"),
            {},
            "https://forge.example/team/repo",
        ),
        # A run of segments keeps its slashes; everything else is encoded.
        (
            "https://forge.example",
            ("group/sub/app", "-", "tree", "release/1.2 #x?y"),
            {},
            "https://forge.example/group/sub/app/-/tree/release/1.2%20%23x%3Fy",
        ),
        (
            "https://forge.example/git",
            ("team", "repo", "issues", 12),
            {"fragment": "issuecomment-5"},
            "https://forge.example/git/team/repo/issues/12#issuecomment-5",
        ),
        # A character drawn as something else is drawn encoded.
        (
            "https://forge.example",
            ("team\u202e",),
            {},
            "https://forge.example/team%E2%80%AE",
        ),
        (
            "https://forge.example",
            ("audit",),
            {"query": {"q": "action:repo.create created:2026-12-17"}},
            "https://forge.example/audit?q=action%3Arepo.create+created%3A2026-12-17",
        ),
    ],
)
def test_pages_are_built_under_the_upstreams_address(base, path, options, expected):
    assert upstream_page(base, *path, **options) == expected


@pytest.mark.parametrize(
    "base,path",
    [
        # Parts that would leave the record's page, or make no segment.
        ("https://forge.example", ("team", "../admin")),
        ("https://forge.example", ("team", "..")),
        ("https://forge.example", ("",)),
        ("https://forge.example", ("/team",)),
        ("https://forge.example", ("team/",)),
        ("https://forge.example", ("team//repo",)),
        ("https://forge.example", (True,)),
        ("https://forge.example", (1.5,)),
        # Addresses a page may not draw, or no address at all.
        ("", ("team",)),
        ("javascript:alert(1)", ("team",)),
        ("https://user:secret@forge.example", ("team",)),
        ("https://forge.example?x=1", ("team",)),
        ("https://forge.example#top", ("team",)),
        ("https://[::1", ("team",)),
        ("https://forge.example", ("x" * 2100,)),
        ("https://forge.example/git", ("team/./repo",)),
    ],
)
def test_parts_that_make_no_safe_page_make_no_link(base, path):
    assert upstream_page(base, *path) is None


def test_commits_and_numbers_are_read_strictly():
    assert commit_id(SHA_A) == SHA_A
    assert commit_id("abc1234") == "abc1234"
    for value in (ZERO, "ABCDEF1", "abc", "a" * 65, 12, None, "../x"):
        assert commit_id(value) is None
    assert record_number(7) == 7
    for value in (0, -1, True, "7", 7.0, None):
        assert record_number(value) is None


def test_a_pointer_link_is_the_events_source_link():
    """The pointer's link comes before an API address in the payload."""
    link = "https://github.com/acme/app/pull/4"
    pointer = {"github": {"id": "1", "url": link}}
    payload = {"github_event": {"url": "https://api.github.com/repos/acme/app"}}
    assert extract_source_url(pointer, payload) == link
    # Without one, an event shows no link rather than an API address.
    assert extract_source_url({"github": {"url": None}}, {"github_event": {}}) is None


# --- GitHub ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "api,web",
    [
        ("https://api.github.com", "https://github.com"),
        ("https://api.github.com/", "https://github.com"),
        ("https://api.acme.ghe.com", "https://acme.ghe.com"),
        ("https://ghe.example/api/v3", "https://ghe.example"),
        ("https://example.org/ghe/api/v3/", "https://example.org/ghe"),
        # Any other API host is its own web address.
        ("https://api.example.com", "https://api.example.com"),
    ],
)
def test_githubs_web_address_follows_the_configured_api(monkeypatch, api, web):
    monkeypatch.setattr(settings, "github_base_url", api)
    assert github._web_root() == web


def _gh(kind, payload):
    return {"id": "1", "type": kind, "payload": payload}


@pytest.mark.parametrize(
    "event,expected",
    [
        (
            _gh(
                "PushEvent", {"ref": "refs/heads/main", "before": SHA_A, "head": SHA_B}
            ),
            f"/compare/{SHA_A}...{SHA_B}",
        ),
        (_gh("PushEvent", {"before": ZERO, "head": SHA_B}), f"/commit/{SHA_B}"),
        (_gh("PushEvent", {"ref": "refs/heads/main"}), ""),
        (_gh("PullRequestEvent", {"number": 4, "pull_request": {}}), "/pull/4"),
        (
            _gh(
                "PullRequestReviewEvent",
                {"pull_request": {"number": 4}, "review": {"id": 99}},
            ),
            "/pull/4#pullrequestreview-99",
        ),
        (
            _gh(
                "PullRequestReviewCommentEvent",
                {"pull_request": {"number": 4}, "comment": {"id": 98}},
            ),
            "/pull/4#discussion_r98",
        ),
        (_gh("IssuesEvent", {"issue": {"number": 7}}), "/issues/7"),
        (
            _gh("IssueCommentEvent", {"issue": {"number": 7}, "comment": {"id": 97}}),
            "/issues/7#issuecomment-97",
        ),
        (
            _gh("CommitCommentEvent", {"comment": {"commit_id": SHA_A, "id": 96}}),
            f"/commit/{SHA_A}#commitcomment-96",
        ),
        (_gh("ReleaseEvent", {"release": {"tag_name": "v1.2"}}), "/releases/tag/v1.2"),
        (
            _gh("CreateEvent", {"ref": "feature/x", "ref_type": "branch"}),
            "/tree/feature/x",
        ),
        (_gh("CreateEvent", {"ref": None, "ref_type": "repository"}), ""),
        (_gh("DeleteEvent", {"ref": "old", "ref_type": "branch"}), ""),
        (_gh("DiscussionEvent", {"discussion": {"number": 3}}), "/discussions/3"),
        (_gh("GollumEvent", {"pages": [{"page_name": "Home"}]}), "/wiki/Home"),
        (_gh("WatchEvent", {"action": "started"}), ""),
        # Upstream values of other shapes fall back to the repository.
        (_gh("IssuesEvent", {"issue": {"number": "7"}}), ""),
        (_gh("PullRequestEvent", "junk"), ""),
        (_gh("GollumEvent", {"pages": "junk"}), ""),
        (_gh("CommitCommentEvent", {"comment": {"commit_id": "../x", "id": 96}}), ""),
        (
            _gh("CommitCommentEvent", {"comment": {"commit_id": SHA_A}}),
            f"/commit/{SHA_A}",
        ),
        (_gh("ReleaseEvent", {"release": {"tag_name": ""}}), ""),
        (_gh("DiscussionEvent", {"discussion": {"number": None}}), ""),
    ],
)
def test_github_events_link_to_what_they_concern(monkeypatch, event, expected):
    monkeypatch.setattr(settings, "github_base_url", "https://api.github.com")
    assert github._event_link(event, "acme/app") == "https://github.com/acme/app" + (
        expected
    )


def test_github_forks_link_to_the_fork(monkeypatch):
    monkeypatch.setattr(settings, "github_base_url", "https://api.github.com")
    fork = _gh("ForkEvent", {"forkee": {"full_name": "bob/app"}})
    assert github._event_link(fork, "acme/app") == "https://github.com/bob/app"
    hostile = _gh("ForkEvent", {"forkee": {"full_name": "../../evil"}})
    assert github._event_link(hostile, "acme/app") == "https://github.com/acme/app"


@pytest.mark.parametrize(
    "repo", [None, "", "acme", "acme/app/extra", "../x", "acme/..", "-acme/app", 7]
)
def test_github_events_without_a_usable_repository_have_no_link(monkeypatch, repo):
    monkeypatch.setattr(settings, "github_base_url", "https://api.github.com")
    assert github._event_link(_gh("WatchEvent", {}), repo) is None


def test_enterprise_events_link_to_the_enterprise_site(monkeypatch):
    monkeypatch.setattr(settings, "github_base_url", "https://ghe.example/api/v3")
    event = _gh("IssuesEvent", {"issue": {"number": 7}})
    assert github._event_link(event, "acme/app") == (
        "https://ghe.example/acme/app/issues/7"
    )


def test_audit_entries_link_to_the_audit_log_searched_for_them(monkeypatch):
    monkeypatch.setattr(settings, "github_base_url", "https://api.github.com")
    entry = {"action": "repo.create", "actor": "dependabot[bot]", "repo": "acme/app"}
    link = github._audit_link("acme", entry, datetime(2026, 12, 17, 23, 59))
    url = httpx.URL(link)
    assert (url.host, url.path) == (
        "github.com",
        "/organizations/acme/settings/audit-log",
    )
    assert url.params["q"] == (
        "action:repo.create actor:dependabot[bot] repo:acme/app created:2026-12-17"
    )
    # A value that could change the search is left out of it.
    hostile = {"action": "x created:2020-01-01", "actor": "a b", "repo": "../x"}
    link = github._audit_link("acme", hostile, datetime(2026, 12, 17))
    assert httpx.URL(link).params["q"] == "created:2026-12-17"


# --- GitLab ----------------------------------------------------------------------

PROJECT = {"id": 5, "path_with_namespace": "group/sub/app"}


@pytest.mark.parametrize(
    "event,expected",
    [
        ({"target_type": "Issue", "target_iid": 3}, "/-/issues/3"),
        ({"target_type": "MergeRequest", "target_iid": 3}, "/-/merge_requests/3"),
        ({"target_type": "Milestone", "target_iid": 2}, "/-/milestones/2"),
        ({"target_type": "WorkItem", "target_iid": 9}, "/-/work_items/9"),
        (
            {
                "target_type": "DiffNote",
                "target_iid": 41,
                "note": {"id": 41, "noteable_type": "MergeRequest", "noteable_iid": 3},
            },
            "/-/merge_requests/3#note_41",
        ),
        (
            {
                "target_type": "Note",
                "note": {"id": 42, "noteable_type": "Commit", "commit_id": SHA_A},
            },
            f"/-/commit/{SHA_A}#note_42",
        ),
        (
            {
                "target_type": "Note",
                "note": {"id": 43, "noteable_type": "Snippet", "noteable_id": 8},
            },
            "/-/snippets/8#note_43",
        ),
        ({"target_type": "Snippet", "target_id": 8}, "/-/snippets/8"),
        (
            {"target_type": "WikiPage::Meta", "wiki_page": {"slug": "ops/runbook"}},
            "/-/wikis/ops/runbook",
        ),
        (
            {"push_data": {"commit_from": SHA_A, "commit_to": SHA_B, "ref": "main"}},
            f"/-/compare/{SHA_A}...{SHA_B}",
        ),
        (
            {"push_data": {"commit_from": None, "commit_to": SHA_B, "ref": "main"}},
            f"/-/commit/{SHA_B}",
        ),
        (
            {"push_data": {"ref": "v1", "ref_type": "tag", "action": "created"}},
            "/-/tags/v1",
        ),
        (
            {"push_data": {"ref": "old", "ref_type": "branch", "action": "removed"}},
            "",
        ),
        ({"action_name": "joined"}, ""),
        ({"target_type": "Issue", "target_iid": "3"}, ""),
        # A comment on something without a page of its own, such as a design,
        # links to the project.
        (
            {
                "target_type": "DiffNote",
                "note": {
                    "id": 44,
                    "noteable_type": "DesignManagement::Design",
                    "noteable_id": 6,
                },
            },
            "",
        ),
    ],
)
def test_gitlab_activity_links_to_what_it_concerns(event, expected):
    assert gitlab._activity_link("https://gitlab.example", PROJECT, event) == (
        "https://gitlab.example/group/sub/app" + expected
    )


@pytest.mark.parametrize(
    "project",
    [{"id": 5}, {"path_with_namespace": "../admin"}, {"path_with_namespace": 7}],
)
def test_gitlab_projects_without_a_usable_path_have_no_link(project):
    assert gitlab._activity_link("https://gitlab.example", project, {}) is None


# --- Gitea and Forgejo -------------------------------------------------------------


def _push(**content):
    return {"op_type": "commit_repo", "ref_name": "refs/heads/main", "content": content}


@pytest.mark.parametrize(
    "activity,expected",
    [
        ({"op_type": "create_issue", "content": "12|Broken"}, "/issues/12"),
        (
            {"op_type": "comment_issue", "content": "12|Looks fine", "comment_id": 70},
            "/issues/12#issuecomment-70",
        ),
        ({"op_type": "merge_pull_request", "content": "4|Fix"}, "/pulls/4"),
        (
            {"op_type": "approve_pull_request", "content": "4|", "comment_id": 71},
            "/pulls/4#issuecomment-71",
        ),
        (
            dict(
                _push(),
                content=json.dumps(
                    {"CompareURL": f"team/repo/compare/{SHA_A}...{SHA_B}"}
                ),
            ),
            f"/compare/{SHA_A}...{SHA_B}",
        ),
        (
            dict(_push(), content=json.dumps({"HeadCommit": {"Sha1": SHA_B}})),
            f"/commit/{SHA_B}",
        ),
        (dict(_push(), content="not json"), "/src/branch/main"),
        (dict(_push(), content="x" * 70000), "/src/branch/main"),
        (
            dict(_push(), content=json.dumps({"CompareURL": "elsewhere/../x"})),
            "/src/branch/main",
        ),
        ({"op_type": "push_tag", "ref_name": "refs/tags/v1.0"}, "/releases/tag/v1.0"),
        ({"op_type": "publish_release", "ref_name": "v1.0"}, "/releases/tag/v1.0"),
        ({"op_type": "delete_branch", "ref_name": "refs/heads/old"}, ""),
        ({"op_type": "create_issue", "content": "Broken"}, ""),
        ({"op_type": "star_repo"}, ""),
    ],
)
def test_forge_activity_links_to_what_it_concerns(activity, expected):
    assert gc._activity_link("https://git.example/", "team", "repo", activity) == (
        "https://git.example/team/repo" + expected
    )


# --- CloudWatch Logs -----------------------------------------------------------------


def test_log_events_link_to_their_stream_in_the_console():
    link = cw._console_link(
        "ap-southeast-2", "/aws/lambda/fn", "2026/12/17/[$LATEST]abc", 1766000000123
    )
    assert link == (
        "https://ap-southeast-2.console.aws.amazon.com/cloudwatch/home"
        "?region=ap-southeast-2#logsV2:log-groups/log-group/"
        "$252Faws$252Flambda$252Ffn/log-events/"
        "2026$252F12$252F17$252F$255B$2524LATEST$255Dabc"
        "$3Fstart$3D1766000000123$26end$3D1766000001123"
    )


@pytest.mark.parametrize(
    "region,group,stream",
    [
        (None, "/g", "s"),
        ("cn-north-1", "/g", "s"),
        ("us-gov-west-1", "/g", "s"),
        ("us-isob-east-1", "/g", "s"),
        ("evil.example/x", "/g", "s"),
        ("ap-southeast-2", "", "s"),
        ("ap-southeast-2", "/g", ""),
        # A name the console address cannot hold within a drawn link's length.
        ("ap-southeast-2", "/" + "#" * 500, "s"),
    ],
)
def test_log_events_outside_the_commercial_console_have_no_link(region, group, stream):
    assert cw._console_link(region, group, stream, 1) is None


# --- Taiga ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "data,expected",
    [
        ({"milestone": {"id": 7, "slug": "sprint-4"}}, "/taskboard/sprint-4"),
        ({"wikipage": {"id": 7, "slug": "runbook"}}, "/wiki/runbook"),
        ({"userstory": {"ref": 34}}, "/us/34"),
    ],
)
def test_taiga_entries_link_to_sprints_and_wiki_pages(data, expected):
    link = tg._taiga_ui_url(
        "https://taiga.example", {"project": {"slug": "sec"}, **data}
    )
    assert link == "https://taiga.example/project/sec" + expected


def test_taiga_slugs_cannot_leave_the_project():
    data = {"project": {"slug": "../admin"}, "userstory": {"ref": 34}}
    assert tg._taiga_ui_url("https://taiga.example", data) is None


# --- Collected events keep the link through storage ----------------------------------


@pytest.fixture
def stored_github(contract_db, monkeypatch, tmp_path):
    for name, value in {
        "github_base_url": "https://api.github.com",
        "github_token": "",
        "github_username": "",
        "artifact_storage_backend": "local",
        "artifact_local_dir": str(tmp_path),
    }.items():
        monkeypatch.setattr(settings, name, value)
    events = [
        {
            "id": "11",
            "type": "IssuesEvent",
            "created_at": "2026-12-17T09:00:00Z",
            "actor": {"login": "alice"},
            "repo": {"name": "acme/app"},
            "payload": {"action": "opened", "issue": {"number": 7}},
        }
    ]
    monkeypatch.setattr(
        github,
        "ingestion_client",
        lambda **kwargs: httpx.Client(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, json=events)
            ),
            **kwargs,
        ),
    )
    return contract_db


@pytest.mark.parametrize("masking", ["false", "true"])
def test_a_collected_event_shows_its_upstream_link(stored_github, monkeypatch, masking):
    from app.db.models import Event

    monkeypatch.setattr(settings, "event_data_masking", masking)
    github.ingest_github_repo(stored_github, "acme", "app")

    (event,) = stored_github.query(Event).filter(Event.source == "github").all()
    link = "https://github.com/acme/app/issues/7"
    assert event.raw_pointer["github"]["url"] == link
    assert extract_source_url(event.raw_pointer, event.normalized_payload) == link


# --- The contract --------------------------------------------------------------------

# A link written by hand: an f-string, concatenation, %-formatting or format().
_HAND_BUILT = "a link built by hand; build it with app.ingest.links.upstream_page"


def _hand_built(node: ast.expr) -> bool:
    if isinstance(node, ast.JoinedStr):
        return True
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Mod)):
        return True
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "format"
    )


def _pointer_dicts(tree: ast.Module) -> list[ast.Dict]:
    """Every dict an event's pointer is written with: a ``raw_pointer``
    argument or a name holding a pointer, and the dicts within them."""
    roots: list[ast.expr] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword) and node.arg == "raw_pointer":
            roots.append(node.value)
        elif isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and "pointer" in t.id for t in node.targets
        ):
            roots.append(node.value)
    return [n for root in roots for n in ast.walk(root) if isinstance(n, ast.Dict)]


def _scope_of(tree: ast.Module, target: ast.AST) -> ast.AST:
    """The innermost function holding ``target``, or the module."""
    found: ast.AST = tree
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(
            child is target for child in ast.walk(node)
        ):
            if found is tree or any(child is node for child in ast.walk(found)):
                found = node
    return found


def _built_by_hand(tree: ast.Module, value: ast.expr, scope: ast.AST, depth=0) -> bool:
    """Whether ``value`` writes a link by hand: directly, through a name its
    scope assigns, or through a function of the module that returns one."""
    if depth > 3:
        return False
    if _hand_built(value):
        return True
    if isinstance(value, ast.BoolOp):
        return any(_built_by_hand(tree, v, scope, depth) for v in value.values)
    if isinstance(value, ast.IfExp):
        return any(
            _built_by_hand(tree, v, scope, depth) for v in (value.body, value.orelse)
        )
    if isinstance(value, ast.Name):
        for node in ast.walk(scope):
            if isinstance(node, ast.AugAssign) and (
                getattr(node.target, "id", None) == value.id
            ):
                return True
            if isinstance(node, ast.Assign) and any(
                getattr(target, "id", None) == value.id for target in node.targets
            ):
                if _built_by_hand(tree, node.value, scope, depth + 1):
                    return True
        return False
    if isinstance(value, ast.Call) and isinstance(value.func, ast.Name):
        return any(
            isinstance(ret, ast.Return)
            and ret.value is not None
            and _built_by_hand(tree, ret.value, function, depth + 1)
            for function in ast.walk(tree)
            if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef))
            and function.name == value.func.id
            for ret in ast.walk(function)
        )
    return False


def hand_built_pointer_links(source: str) -> list[int]:
    """The lines where a pointer's ``url`` is written by hand."""
    tree = ast.parse(source)
    lines = []
    for mapping in _pointer_dicts(tree):
        for key, value in zip(mapping.keys, mapping.values):
            if isinstance(key, ast.Constant) and key.value == "url":
                if _built_by_hand(tree, value, _scope_of(tree, value)):
                    lines.append(value.lineno)
    return lines


COLLECTORS = [
    *(SOURCES / "ingest").rglob("*.py"),
    *(SOURCES / "integrations").rglob("*.py"),
]


@pytest.mark.parametrize(
    "path", COLLECTORS, ids=lambda path: str(name_in(path, SOURCES))
)
def test_pointer_links_are_built_by_the_shared_helper(path: Path):
    assert hand_built_pointer_links(path.read_text()) == [], _HAND_BUILT


@pytest.mark.parametrize(
    "source",
    [
        """
        def read(base, n):
            return dict(raw_pointer={"forge": {"url": f"{base}/issues/{n}"}})
        """,
        """
        def read(base, n):
            url = base + "/issues/" + str(n)
            return dict(raw_pointer={"forge": {"url": url}})
        """,
        """
        def read(base, n, journal):
            url = upstream_page(base, "issues", n)
            if journal:
                url += "#change"
            return dict(raw_pointer={"forge": {"url": url}})
        """,
        """
        def _link(base, n):
            return "{}/issues/{}".format(base, n)

        def read(base, n):
            pointer = {"forge": {"url": _link(base, n) or None}}
            return dict(raw_pointer=pointer)
        """,
    ],
    ids=["f-string", "concatenation", "appended", "helper"],
)
def test_the_contract_finds_a_hand_built_pointer_link(source):
    assert hand_built_pointer_links(textwrap.dedent(source))


def test_the_contract_accepts_the_shared_helper_and_upstream_links():
    source = """
    def _link(base, n):
        return upstream_page(base, "issues", n)

    def read(base, n, item):
        primary = _link(base, n) or upstream_page(base, "link", n)
        return dict(
            raw_pointer={
                "forge": {"url": primary, "feed": f"{base}/feed"},
                "upstream": {"url": item.get("url")},
            }
        )
    """
    assert hand_built_pointer_links(textwrap.dedent(source)) == []
