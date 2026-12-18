"""Gitea and Forgejo collector contracts against upstream REST and RSS fixtures."""

import contextlib
from datetime import datetime
from unittest.mock import MagicMock, patch

import httpx2 as httpx
import pytest
from app.ingest import forgejo as fg
from app.ingest import gitea as gt
from app.ingest import gitea_compatible as gc

pytestmark = pytest.mark.usefixtures("no_evidence_purge")

ACTIVITY = {
    "id": 9,
    "op_type": "commit_repo",
    "created": "2026-10-09T12:00:00Z",
    "act_user": {"login": "alice"},
    "title": "alice pushed",
    "content": "branch main",
}

RSS = (
    "<rss><channel>"
    "<item><title>alice pushed</title><pubDate>Tue, 08 Oct 2026 00:00:00 GMT"
    "</pubDate><author>alice</author><guid>g1</guid><link>https://host.example/1"
    "</link></item>"
    "<item><title>stale</title><pubDate>Mon, 01 Jan 2001 00:00:00 GMT</pubDate></item>"
    "<item><title>no timestamp</title></item>"
    "</channel></rss>"
)


# The fixtures carry absolute timestamps and the collectors keep a 14-day initial
# lookback, so pin the clock a day after the newest fixture item.
NOW = datetime(2026, 10, 10, 12, 0, 0)


@pytest.fixture(autouse=True)
def pinned_clock():
    with patch.object(gc, "utc_now_naive", return_value=NOW):
        yield


@pytest.fixture(params=[fg, gt], ids=["forgejo", "gitea"])
def collector(request):
    return request.param.collector


def prefix(collector):
    return collector.name + "_"


def source(collector):
    return prefix(collector).rstrip("_")


def feed_fn(collector):
    return collector.ingest_repo_feed


def all_fn(collector):
    return {"forgejo": fg.ingest_forgejo_all, "gitea": gt.ingest_gitea_all}[
        collector.name
    ]


@contextlib.contextmanager
def configured(collector, **values):
    with contextlib.ExitStack() as stack:
        for key, value in values.items():
            attribute = key if key == "demo_mode" else prefix(collector) + key
            stack.enter_context(patch.object(gc.settings, attribute, value))
        yield


@contextlib.contextmanager
def serving(collector, handler, safe=True):
    def fake_client(**kwargs):
        kwargs.pop("timeout", None)
        kwargs.pop("follow_redirects", None)
        return contextlib.nullcontext(
            httpx.Client(
                transport=httpx.MockTransport(handler),
                follow_redirects=False,
                **kwargs,
            )
        )

    with contextlib.ExitStack() as stack:
        stack.enter_context(patch.object(gc, "ingestion_client", fake_client))
        stack.enter_context(patch.object(gc, "is_safe_url", return_value=safe))
        yield


@contextlib.contextmanager
def connections_env(collector):
    from app.ingest.connections import Connection

    src = source(collector)
    connection = Connection(
        "env:" + src, src, "Environment default", {}, {}, None, True, "environment"
    )

    @contextlib.contextmanager
    def fake_run_lock(db, connection_id):
        yield True

    with (
        patch("app.ingest.connections.connections", return_value=[connection]),
        patch("app.ingest.connections.run_lock", fake_run_lock),
    ):
        yield


def test_auth_header_modes(collector):
    # Provenance note: an empty auth mode falls through to the token header
    # because the collector defaults it with `auth_mode or "token"`. This is
    # read from the code, not documented upstream; flag to the maintainer if
    # the intent was different.
    with configured(collector, auth_mode="none", token="t"):
        assert collector._auth_headers() == {}
    with configured(collector, auth_mode="", token=""):
        assert collector._auth_headers() == {}
    with configured(collector, auth_mode="token", token="t"):
        assert collector._auth_headers() == {"Authorization": "token t"}
    with configured(collector, auth_mode="bearer", token="t"):
        assert collector._auth_headers() == {"Authorization": "Bearer t"}
    with configured(collector, auth_mode="cookie", cookie="sf=1", token="t"):
        assert collector._auth_headers() == {"Cookie": "sf=1"}
    with configured(collector, auth_mode="cookie", cookie="", token="t"):
        assert collector._auth_headers() == {"Authorization": "token t"}
    with configured(collector, auth_mode="token", token="   "):
        assert collector._auth_headers() == {}


def test_basic_auth(collector):
    with configured(collector, username="alice", token="t"):
        assert collector._basic_auth() == ("alice", "t")
    with configured(collector, username=" ", token="t"):
        assert collector._basic_auth() is None
    with configured(collector, username="alice", token=""):
        assert collector._basic_auth() is None


def test_with_query_token(collector):
    url = "https://host.example/team/repo.rss?limit=1"
    with configured(collector, token="t"):
        rewritten = collector._with_query_token(url)
        assert rewritten == "https://host.example/team/repo.rss?limit=1&token=t"
    with configured(collector, token=""):
        assert collector._with_query_token(url) == url


def test_fetch_api_activities_pagination(collector):
    requests = []

    def handler(request):
        requests.append(request)
        if request.url.params["page"] == "1":
            return httpx.Response(200, json=[{"id": 1}, {"id": 2}, {"id": 3}])
        return httpx.Response(200, json=[{"id": 4}])

    with (
        configured(collector, auth_mode="token", token="fixture-secret"),
        serving(collector, handler),
    ):
        items = collector._fetch_api_activities(
            base_url="https://host.example",
            owner="team",
            repo="repo",
            max_pages=5,
            limit=3,
        )
    assert [i["id"] for i in items] == [1, 2, 3, 4]
    assert requests[0].url.path == "/api/v1/repos/team/repo/activities/feeds"
    assert requests[0].url.params["page"] == "1"
    assert requests[0].url.params["limit"] == "3"
    assert requests[1].url.params["page"] == "2"
    # Upstream documents the JSON activity feed informally; assert only the
    # loader forwards the Accept header and that auth never goes in the query.
    assert requests[0].headers.get("Accept") == "application/json"
    assert requests[0].headers["Authorization"] == "token fixture-secret"
    assert "token" not in str(requests[0].url)


def test_fetch_api_activities_stops_on_short_pages_and_non_list(collector):
    def handler(request):
        if int(request.url.params["page"]) < 2:
            return httpx.Response(200, json=[{"id": 1}, {"id": 2}])
        return httpx.Response(200, json={"not": "a list"})

    with serving(collector, handler):
        assert collector._fetch_api_activities(
            base_url="https://host.example",
            owner="team",
            repo="repo",
            max_pages=5,
            limit=50,
        ) == [{"id": 1}, {"id": 2}]


def test_fetch_api_activities_pagination_limit_raises(collector):
    with serving(collector, lambda request: httpx.Response(200, json=[{"id": 1}])):
        with pytest.raises(ValueError) as info:
            collector._fetch_api_activities(
                base_url="https://host.example",
                owner="team",
                repo="repo",
                max_pages=1,
                limit=1,
            )
    assert str(info.value) == (
        "Activity pagination limit reached; cursor retained for retry"
    )


def test_fetch_api_activities_status_error_hides_credentials(collector):
    with (
        configured(collector, auth_mode="token", token="fixture-secret"),
        serving(
            collector,
            lambda request: httpx.Response(
                302,
                headers={"location": "https://host.example/login?token=fixture-secret"},
            ),
        ),
    ):
        with pytest.raises(RuntimeError) as info:
            collector._fetch_api_activities(
                base_url="https://host.example", owner="team", repo="repo"
            )
    assert str(info.value) == "Collection failed: upstream returned HTTP 302"


def test_store_api_activity_items_sorts_deduplicates_and_updates_cursor(collector):
    db = MagicMock()
    cursor_last = datetime(2026, 10, 9, 10, 0, 0)
    cur = MagicMock(last_ts=cursor_last)
    items = [
        dict(
            ACTIVITY,
            id=1,
            act_user=None,
            user={"name": "carl"},
            title=None,
            content="detail " * 40,
        ),
        dict(
            ACTIVITY,
            id=2,
            act_user={"username": "beck"},
            created="2026-10-09T11:30:00Z",
        ),
        {"id": 3},
        dict(ACTIVITY, id=4, created="2020-01-01T00:00:00Z"),
        dict(ACTIVITY, id=5, created="2026-10-09T09:00:00Z"),
    ]
    with patch.object(
        gc,
        "store_event_with_artifact",
        side_effect=lambda db, **kw: {"deduped": False},
    ) as store:
        result = collector._store_api_activity_items(
            db,
            cur,
            all_items=items,
            cursor_name="cursor-name",
            feed_url="https://host.example/team/repo.rss",
            base_url="https://host.example",
            host="host.example",
            owner="team",
            repo="repo",
            label="Lab",
            since=datetime(2026, 10, 7),
            cursor_last=cursor_last,
            mode="api",
        )
    assert result["created_events"] == 2
    assert result["mode"] == "api"
    assert result["cursor_last_ts"] == "2026-10-09T12:00:00"
    calls = [c.kwargs for c in store.call_args_list]
    assert [c["actor"] for c in calls] == ["beck", "carl"]
    assert all(c["source"] == source(collector) for c in calls)
    assert all(c["artifact_kind"] == source(collector) + "_activity" for c in calls)
    assert calls[0]["summary"].startswith("[Lab] ")
    assert "by beck" in calls[0]["summary"]
    assert calls[1]["action"] == "commit_repo"
    assert "detail" in calls[1]["summary"]
    assert len(calls[1]["summary"]) < len("detail " * 40) + 60
    assert all(c["system"] == "Lab" for c in calls)
    assert all(c["captured_by"] == "keen:" + source(collector) for c in calls)
    assert calls[0]["raw_pointer"][source(collector)]["feed"].endswith("repo.rss")
    assert calls[0]["normalized_payload"]["activity"]["id"] == 2
    assert cur.last_ts == datetime(2026, 10, 9, 12, 0, 0)
    assert cur.updated_at is not None
    db.add.assert_called_once_with(cur)
    db.commit.assert_called_once_with()


def test_store_api_activity_items_label_and_content_summary(collector):
    db = MagicMock()
    cur = MagicMock(last_ts=None)
    item = dict(
        ACTIVITY,
        id=1,
        act_user=None,
        user={"name": "carl"},
        title=None,
        content="detail " * 40,
    )
    assert item["user"] == {"name": "carl"}
    with patch.object(
        gc,
        "store_event_with_artifact",
        return_value={"deduped": True},
    ) as store:
        result = collector._store_api_activity_items(
            db,
            cur,
            all_items=[item],
            cursor_name="cursor-name",
            feed_url="https://host.example/team/repo.rss",
            base_url="https://host.example",
            host="host.example",
            owner="team",
            repo="repo",
            label="Lab",
            since=datetime(2026, 10, 7),
            cursor_last=None,
        )
    assert result["created_events"] == 0
    summary = store.call_args.kwargs["summary"]
    assert summary.startswith("[Lab] ")
    assert "detail" in summary
    assert len([b for b in summary.split() if b]) < 45
    assert cur.last_ts == datetime(2026, 10, 9, 12, 0, 0)


def test_repo_feed_api_success(collector):
    db = MagicMock()
    db.query.return_value.filter.return_value.one_or_none.return_value = None

    def handler(request):
        assert request.url.path == "/api/v1/repos/team/repo/activities/feeds"
        return httpx.Response(200, json=[ACTIVITY])

    with (
        configured(collector),
        serving(collector, handler),
        patch.object(
            gc, "store_event_with_artifact", return_value={"deduped": False}
        ) as store,
    ):
        result = feed_fn(collector)(
            db, feed_url="https://host.example/team/repo.rss?token=fixture-secret"
        )
    assert result["mode"] == "api"
    assert result["created_events"] == 1
    assert result["cursor_last_ts"] == "2026-10-09T12:00:00"
    assert b"fixture-secret" not in store.call_args.kwargs["artifact_bytes"]
    cursor_obj = db.add.call_args_list[0].args[0]
    assert cursor_obj.meta["url"] == "https://host.example/team/repo.rss?token=REDACTED"
    # A cursor the run creates is committed with the results it stores.
    db.commit.assert_called_once_with()


def test_repo_feed_rss_fallback(collector):
    db = MagicMock()
    db.query.return_value.filter.return_value.one_or_none.return_value = None

    def handler(request):
        if request.url.path.endswith("/activities/feeds"):
            return httpx.Response(403)
        assert request.url.path == "/team/repo.rss"
        return httpx.Response(
            200,
            headers={"content-type": "application/rss+xml; charset=utf-8"},
            text=RSS,
        )

    stored = []
    with (
        configured(collector),
        serving(collector, handler),
        patch.object(
            gc,
            "store_event_with_artifact",
            side_effect=lambda db, **kw: stored.append(kw) or {"deduped": False},
        ),
    ):
        result = feed_fn(collector)(db, feed_url="https://host.example/team/repo.rss")
    assert result["mode"] == "rss_fallback"
    assert (
        result["api_error"]
        == "Collection failed; check the input, credentials, upstream service and storage configuration"
    )
    assert result["created_events"] == 1
    assert stored[0]["source"] == source(collector)
    assert stored[0]["artifact_kind"] == source(collector) + "_rss"
    assert stored[0]["action"] == "push"
    assert stored[0]["outcome"] == "success"
    assert stored[0]["actor"] == "alice"
    assert stored[0]["raw_pointer"][source(collector)]["guid"] == "g1"
    assert stored[0]["system"] == "host.example/team/repo"
    db.rollback.assert_called_once_with()
    # A cursor the run creates is committed with the results it stores.
    db.commit.assert_called_once_with()


def test_repo_feed_failures_report_without_credentials(collector):
    db = MagicMock()
    db.query.return_value.filter.return_value.one_or_none.return_value = None

    def handler(request):
        return httpx.Response(403)

    with (
        configured(collector, token="fixture-secret", base_url="https://host.example"),
        serving(collector, handler),
    ):
        result = feed_fn(collector)(
            db, feed_url="https://host.example/team/repo.rss?token=fixture-secret"
        )
    assert result["mode"] == "failed"
    assert result["created_events"] == 0
    assert result["api_error"] and result["rss_error"]
    assert "fixture-secret" not in result["api_error"] + result["rss_error"]
    db.rollback.assert_called()


def test_repo_feed_cannot_infer_api_target(collector):
    db = MagicMock()
    with configured(collector), serving(collector, lambda request: httpx.Response(403)):
        result = feed_fn(collector)(db, feed_url="https://host.example/missing")
    assert result["mode"] == "failed"
    assert result["api_error"] == (
        "Could not infer base_url/owner/repo for API ingest. Provide "
        f"KEEN_{collector.name.upper()}_BASE_URL or use a standard /owner/repo.rss URL."
    )


def test_repo_feed_uses_cursor_and_skips_seen_items(collector):
    db = MagicMock()
    existing = MagicMock(last_ts=datetime(2026, 10, 9, 12, 0, 0), meta={})
    db.query.return_value.filter.return_value.one_or_none.return_value = existing

    def handler(request):
        assert request.url.path == "/api/v1/repos/team/repo/activities/feeds"
        return httpx.Response(200, json=[ACTIVITY])

    with (
        configured(collector),
        serving(collector, handler),
        patch.object(gc, "store_event_with_artifact") as store,
    ):
        result = feed_fn(collector)(db, feed_url="https://host.example/team/repo.rss")
    assert result["created_events"] == 0
    assert result["cursor_last_ts"] == "2026-10-09T12:00:00"
    store.assert_not_called()
    db.add.assert_called_once_with(existing)
    # One commit before the request, one once the results are stored.
    assert db.commit.call_count == 2
    assert existing.meta.get("url") is None


def test_discover_repositories(collector):
    repos = [
        {"name": "repo-1", "owner": {"login": "Team"}},
        {"name": "repo_2", "owner": {"login": "TEAM"}},
    ]

    def handler(request):
        if request.url.params["page"] == "1":
            return httpx.Response(200, json=repos)
        return httpx.Response(200, json=[])

    with (
        configured(collector, auth_mode="basic", username="u", token="t"),
        serving(collector, handler),
    ):
        assert (
            collector._discover_repositories(
                "https://host.example", "organizations", "team"
            )
            == repos
        )
        assert (
            collector._discover_repositories("https://host.example", "users", "team")
            == repos
        )


def test_discover_repositories_rejects_hostile_accounts(collector):
    with serving(collector, lambda request: httpx.Response(200, json=[])):
        for section, name in [
            ("accounts", "team"),
            ("organizations", "../etc/passwd"),
            ("users", "."),
            ("users", ".."),
            ("users", "a" * 101),
        ]:
            with pytest.raises(
                ValueError, match=f"^Invalid {collector.label} account$"
            ):
                collector._discover_repositories("https://host.example", section, name)


def test_discover_repositories_requires_safe_base_url(collector):
    variable = "KEEN_" + collector.name.upper() + "_BASE_URL"
    with patch.object(gc, "is_safe_url", return_value=False):
        with pytest.raises(
            ValueError, match=f"^Set {variable} to a safe HTTPS instance URL$"
        ):
            collector._discover_repositories("http://host.example", "users", "team")


def test_discover_repositories_response_validation(collector):
    label = collector.label

    # A row Keen cannot use is left out and counted, and the repositories
    # after it are still discovered. A repository listed under another owner
    # is never collected under this account.
    def unusable_rows(request):
        if request.url.params["page"] != "1":
            return httpx.Response(200, json=[])
        return httpx.Response(
            200,
            json=[
                "not-a-dict",
                {"name": "repo", "owner": {"login": "someone-else"}},
                {"name": "../escape", "owner": {"login": "team"}},
                {"name": 5, "owner": {"login": "team"}},
                {"name": "repo-1", "owner": {"login": "team"}},
            ],
        )

    reader = gc.RecordReader()
    with serving(collector, unusable_rows):
        assert collector._discover_repositories(
            "https://host.example", "users", "team", reader
        ) == [{"owner": {"login": "team"}, "name": "repo-1"}]
    assert reader.invalid == 4

    def repeats_refused_rows(request):
        return httpx.Response(
            200, json=[{"name": "repo", "owner": {"login": "someone-else"}}]
        )

    with serving(collector, repeats_refused_rows):
        with pytest.raises(
            ValueError, match=f"^{label} repeated a repository page; discovery stopped$"
        ):
            collector._discover_repositories("https://host.example", "users", "team")

    def repeats_page(request):
        return httpx.Response(
            200, json=[{"name": "repo-1", "owner": {"login": "team"}}]
        )

    with serving(collector, repeats_page):
        with pytest.raises(
            ValueError, match=f"^{label} repeated a repository page; discovery stopped$"
        ):
            collector._discover_repositories("https://host.example", "users", "team")

    def not_a_list(request):
        return httpx.Response(200, json={"repos": []})

    with serving(collector, not_a_list):
        with pytest.raises(
            ValueError, match=f"^{label} repository response must be a list$"
        ):
            collector._discover_repositories("https://host.example", "users", "team")

    def empty_page(request):
        return httpx.Response(200, json=[])

    with serving(collector, empty_page):
        assert (
            collector._discover_repositories("https://host.example", "users", "team")
            == []
        )

    def status_error(request):
        return httpx.Response(403)

    with serving(collector, status_error):
        with pytest.raises(
            RuntimeError, match="^Collection failed: upstream returned HTTP 403$"
        ):
            collector._discover_repositories("https://host.example", "users", "team")


def test_ingest_all_discovers_and_deduplicates_feeds(collector):
    db = MagicMock()
    feeds = []

    def handler(request):
        if request.url.params["page"] == "1":
            return httpx.Response(
                200, json=[{"name": "repo-a", "owner": {"login": "team"}}]
            )
        return httpx.Response(200, json=[])

    def feed(db, *, feed_url, label=None):
        feeds.append((feed_url, label))
        return {"feed": feed_url, "created_events": 0}

    feed_name = feed_fn(collector).__name__
    with (
        configured(
            collector,
            enabled=True,
            base_url="https://host.example",
            config_path="fixture.yml",
            demo_mode=True,
        ),
        connections_env(collector),
        patch.object(
            gc,
            "load_document",
            return_value={
                "organizations": [{"org": "team", "label": "Team label"}],
                "feeds": [{"url": "https://other.example/dup.rss"}],
            },
        ),
        patch.object(collector, feed_name, side_effect=feed),
        serving(collector, handler),
    ):
        results = all_fn(collector)(db)
    assert any(
        r.get("scope") == "organizations" and r.get("discovered_repositories") == 1
        for r in results
    )
    assert feeds == [
        ("https://other.example/dup.rss", None),
        ("https://host.example/team/repo-a.rss", "Team label"),
    ]
    assert feeds == [
        ("https://other.example/dup.rss", None),
        ("https://host.example/team/repo-a.rss", "Team label"),
    ]
    assert len(feeds) == 2


def test_ingest_all_handles_discovery_and_feed_failures(collector):
    db = MagicMock()
    feed_name = feed_fn(collector).__name__
    with (
        configured(
            collector,
            enabled=True,
            base_url="https://host.example",
            config_path="fixture.yml",
            demo_mode=True,
        ),
        connections_env(collector),
        patch.object(
            gc,
            "load_document",
            return_value={"feeds": [{"url": "https://h.example/a.rss", "label": "A"}]},
        ),
        patch.object(
            collector,
            feed_name,
            side_effect=RuntimeError("Collection failed: upstream HTTP 503"),
        ),
        patch.object(
            collector, "_discover_repositories", side_effect=ValueError("bad account")
        ),
    ):
        results = all_fn(collector)(db)
    assert any(r.get("error") for r in results)
    assert not [r for r in results if r.get("discovered_repositories")]
    db.rollback.assert_called()


def test_ingest_all_skips_and_empty_configuration(collector):
    db = MagicMock()
    with patch.object(gc.settings, prefix(collector) + "enabled", False):
        result = all_fn(collector)(db)
        assert result[0]["skipped"] is True
        assert result[0]["reason"] == "Source type is disabled"
    with (
        configured(collector, enabled=True, config_path="fixture.yml", demo_mode=True),
        connections_env(collector),
        patch.object(gc, "load_document", return_value={}),
    ):
        results = all_fn(collector)(db)
    assert [(r["skipped"], r["reason"]) for r in results] == [
        (
            True,
            f"No {collector.label} inputs configured. Open Sources & evidence "
            "mapping, select this source and choose Add input. Choose User, "
            "Organisation or Feed, enter the account name or repository feed URL, "
            "and save.",
        )
    ]


def test_load_config(collector):
    with patch.object(gc, "load_document", return_value={"feeds": [1]}) as doc:
        assert collector.load_config("fixture.yml") == {"feeds": [1]}
    doc.assert_called_once_with(source(collector), "fixture.yml")


def test_fetch_rss_refuses_unsafe_urls_and_non_feed_bodies(collector):
    # An unsafe feed address is refused before any request, and an HTML login
    # page in place of a feed is reported as such.
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, text="<html><body>Sign in</body></html>")

    with (
        configured(collector, token="", auth_mode=""),
        serving(collector, handler, safe=False),
    ):
        with pytest.raises(ValueError, match="unsafe"):
            collector._fetch_rss("https://host.example/team/repo.rss")
    assert requests == []
    with configured(collector, token="", auth_mode=""), serving(collector, handler):
        with pytest.raises(RuntimeError, match="did not look like RSS"):
            collector._fetch_rss("https://host.example/team/repo.rss")
    assert len(requests) == 1


def test_fetch_api_activities_refuses_unsafe_base_and_ends_on_invalid_pages(
    collector,
):
    pages = []

    def handler(request):
        pages.append(request.url.params["page"])
        if request.url.params["page"] == "1":
            return httpx.Response(200, json=[{"id": 1}, {"id": 2}])
        return httpx.Response(200, json={"message": "unexpected"})

    with serving(collector, handler, safe=False):
        with pytest.raises(ValueError, match="unsafe"):
            collector._fetch_api_activities(
                base_url="https://host.example", owner="team", repo="repo"
            )
    assert pages == []
    with serving(collector, handler):
        # A full first page is followed by a body that is no list; what was
        # read so far is kept and pagination stops.
        items = collector._fetch_api_activities(
            base_url="https://host.example", owner="team", repo="repo", limit=2
        )
    assert items == [{"id": 1}, {"id": 2}]
    assert pages == ["1", "2"]


def test_rss_fallback_honours_the_cursor_and_labels_summaries(collector):
    db = MagicMock()
    existing = MagicMock(last_ts=datetime(2026, 10, 8, 0, 0, 0), meta={})
    db.query.return_value.filter.return_value.one_or_none.return_value = existing
    feed = (
        "<rss><channel>"
        "<item><title>alice pushed</title><pubDate>Thu, 08 Oct 2026 00:00:00 GMT"
        "</pubDate><guid>g1</guid></item>"
        "<item><title>bob merged pull request #2</title>"
        "<pubDate>Fri, 09 Oct 2026 06:00:00 GMT</pubDate><guid>g2</guid></item>"
        "</channel></rss>"
    )

    def handler(request):
        if request.url.path.endswith("/activities/feeds"):
            return httpx.Response(403)
        return httpx.Response(
            200, headers={"content-type": "application/rss+xml"}, text=feed
        )

    stored = []
    with (
        configured(collector, token="", auth_mode=""),
        serving(collector, handler),
        patch.object(
            gc,
            "store_event_with_artifact",
            side_effect=lambda db, **kw: stored.append(kw) or {"deduped": False},
        ),
    ):
        result = feed_fn(collector)(
            db, feed_url="https://host.example/team/repo.rss", label="Core"
        )
    # The item at the cursor timestamp was seen already; only the newer one
    # is stored, with the label leading its summary and naming its system.
    assert result["mode"] == "rss_fallback" and result["created_events"] == 1
    (event,) = stored
    assert event["summary"] == (
        f"[Core] {source(collector)} host.example: bob merged pull request #2"
    )
    assert event["system"] == "Core"
    assert event["action"] == "pull_merged"
    assert existing.last_ts == datetime(2026, 10, 9, 6, 0, 0)


def test_discover_repositories_stops_after_a_thousand_pages(collector):
    def handler(request):
        page = int(request.url.params["page"])
        return httpx.Response(
            200, json=[{"name": f"repo-{page}", "owner": {"login": "team"}}]
        )

    with configured(collector, auth_mode=""), serving(collector, handler):
        with pytest.raises(ValueError, match="exceeded 1000 pages"):
            collector._discover_repositories(
                "https://host.example", "organizations", "team"
            )


def test_ingest_all_reports_failed_discovery_and_skips_unusable_feeds(collector):
    # A failing account is reported under its scope while the remaining feeds
    # still run; feeds without an address, or repeated ones, run once at most.
    db = MagicMock()
    feeds = []
    feed_name = feed_fn(collector).__name__

    def feed(db, *, feed_url, label=None):
        feeds.append((feed_url, label))
        return {"feed": feed_url, "created_events": 0}

    with (
        configured(
            collector,
            enabled=True,
            base_url="https://host.example",
            config_path="fixture.yml",
            demo_mode=True,
        ),
        connections_env(collector),
        patch.object(
            gc,
            "load_document",
            return_value={
                "organizations": [{"org": "team"}],
                "users": [{"user": "alice"}],
                "feeds": [
                    {"label": "no address"},
                    {"feed": "https://host.example/a/b.rss", "label": "A"},
                    {"url": "https://host.example/a/b.rss", "label": "dup"},
                ],
            },
        ),
        patch.object(collector, feed_name, side_effect=feed),
        patch.object(
            collector,
            "_discover_repositories",
            side_effect=[
                RuntimeError("Collection failed: upstream returned HTTP 404"),
                [{"name": "tool", "owner": {"login": "alice"}}],
            ],
        ),
    ):
        results = all_fn(collector)(db)
    errors = [r for r in results if r.get("error")]
    assert [(r["scope"], r["account"]) for r in errors] == [("organizations", "team")]
    assert (
        errors[0]["error"]
        == "Collection failed; check the input, credentials, upstream service and storage configuration"
    )
    assert feeds == [
        ("https://host.example/a/b.rss", "A"),
        ("https://host.example/alice/tool.rss", None),
    ]


def test_store_api_activity_items_without_actor_or_text_and_deduplicated(collector):
    # An activity whose user is no object and that carries neither title nor
    # content still stores with a bare summary; a deduplicated row counts for
    # nothing and never moves the cursor beyond newer rows already seen.
    db = MagicMock()
    cur = MagicMock(last_ts=None)
    items = [
        dict(ACTIVITY, id=9),
        dict(ACTIVITY, id=8),
        dict(
            ACTIVITY,
            id=7,
            created="2026-10-09T11:00:00Z",
            act_user="alice",
            title=None,
            content=None,
        ),
    ]
    with patch.object(
        gc,
        "store_event_with_artifact",
        side_effect=[{"deduped": True}, {"deduped": False}, {"deduped": False}],
    ) as store:
        result = collector._store_api_activity_items(
            db,
            cur,
            all_items=items,
            cursor_name="cursor-name",
            feed_url="https://host.example/team/repo.rss",
            base_url="https://host.example",
            host="host.example",
            owner="team",
            repo="repo",
            label=None,
            since=datetime(2026, 10, 7),
            cursor_last=None,
            mode="api",
        )
    assert result["created_events"] == 2
    older, newer, _same_time = (c.kwargs for c in store.call_args_list)
    assert older["actor"] is None
    assert older["summary"] == f"{source(collector)} host.example team/repo commit_repo"
    assert newer["summary"].endswith("by alice alice pushed")
    assert cur.last_ts == datetime(2026, 10, 9, 12, 0, 0)


def test_rss_fallback_counts_only_new_rows_and_keeps_the_newest_time(collector):
    db = MagicMock()
    db.query.return_value.filter.return_value.one_or_none.return_value = None
    feed = (
        "<rss><channel>"
        "<item><title>newest</title><pubDate>Fri, 09 Oct 2026 06:00:00 GMT"
        "</pubDate><guid>g2</guid></item>"
        "<item><title>older</title><pubDate>Thu, 08 Oct 2026 00:00:00 GMT"
        "</pubDate><guid>g1</guid></item>"
        "</channel></rss>"
    )

    def handler(request):
        if request.url.path.endswith("/activities/feeds"):
            return httpx.Response(403)
        return httpx.Response(
            200, headers={"content-type": "application/rss+xml"}, text=feed
        )

    with (
        configured(collector, token="", auth_mode=""),
        serving(collector, handler),
        patch.object(
            gc,
            "store_event_with_artifact",
            side_effect=[{"deduped": False}, {"deduped": True}],
        ),
    ):
        result = feed_fn(collector)(db, feed_url="https://host.example/team/repo.rss")
    assert result["created_events"] == 1
    assert result["cursor_last_ts"] == "2026-10-09T06:00:00"


def _refusal(incomplete):
    from app.ingest.http import ListingTooLarge

    if incomplete == "too_large":
        return ListingTooLarge("listing too large")
    return gc.ActivityListingIncomplete("page limit")


def _activity(n, when):
    return {"id": n, "op_type": "commit_repo", "created": when.isoformat() + "Z"}


@pytest.mark.parametrize("incomplete", ["too_large", "page_limit"])
def test_a_backlog_larger_than_one_listing_is_collected_a_day_at_a_time(
    collector, incomplete
):
    # RSS lists only the newest items, and would move the cursor past the
    # rest; the API is read again one day at a time, oldest first.
    db = MagicMock()
    cursor = gc.IngestionCursor(name="c", last_ts=datetime(2026, 10, 7, 12), meta={})
    db.query.return_value.filter.return_value.one_or_none.return_value = cursor
    days = {
        "2026-10-07": [
            _activity(2, datetime(2026, 10, 7, 13)),
            _activity(1, datetime(2026, 10, 7, 9)),
        ],
        "2026-10-08": [
            _activity(4, datetime(2026, 10, 8, 18)),
            _activity(3, datetime(2026, 10, 8, 1)),
        ],
        "2026-10-10": [_activity(5, datetime(2026, 10, 10, 8))],
    }
    listed = []
    committed = []

    def fetch(*, day=None, **kwargs):
        if day is None:
            raise _refusal(incomplete)
        listed.append(day.isoformat())
        return days.get(day.isoformat(), [])

    db.commit.side_effect = lambda: committed.append(cursor.last_ts)
    with (
        configured(collector),
        patch.object(collector, "_fetch_api_activities", side_effect=fetch),
        patch.object(collector, "_fetch_rss") as rss,
        patch.object(
            gc, "store_event_with_artifact", return_value={"deduped": False}
        ) as store,
    ):
        result = feed_fn(collector)(db, feed_url="https://host.example/team/repo.rss")
    rss.assert_not_called()
    # From the day before the cursor to the day after today, in order.
    assert listed == [f"2026-10-{d:02d}" for d in range(6, 12)]
    stored = [c.kwargs["timestamp"] for c in store.call_args_list]
    assert stored == [
        datetime(2026, 10, 7, 13),
        datetime(2026, 10, 8, 1),
        datetime(2026, 10, 8, 18),
        datetime(2026, 10, 10, 8),
    ]
    # Each day commits the cursor before the next is read.
    assert datetime(2026, 10, 7, 13) in committed
    assert datetime(2026, 10, 8, 18) in committed
    assert result["mode"] == "api"
    assert result["created_events"] == 4
    assert result["cursor_last_ts"] == "2026-10-10T08:00:00"


@pytest.mark.parametrize("incomplete", ["too_large", "page_limit"])
def test_a_day_larger_than_one_listing_keeps_the_days_before_it(collector, incomplete):
    db = MagicMock()
    cursor = gc.IngestionCursor(name="c", last_ts=datetime(2026, 10, 7, 12), meta={})
    db.query.return_value.filter.return_value.one_or_none.return_value = cursor

    def fetch(*, day=None, **kwargs):
        if day is None or day.isoformat() == "2026-10-09":
            raise _refusal(incomplete)
        if day.isoformat() == "2026-10-08":
            return [_activity(3, datetime(2026, 10, 8, 1))]
        return []

    with (
        configured(collector),
        patch.object(collector, "_fetch_api_activities", side_effect=fetch),
        patch.object(collector, "_fetch_rss") as rss,
        patch.object(gc, "store_event_with_artifact", return_value={"deduped": False}),
    ):
        result = feed_fn(collector)(db, feed_url="https://host.example/team/repo.rss")
    rss.assert_not_called()
    assert result["mode"] == "failed"
    assert result["created_events"] == 1
    assert result["cursor_last_ts"] == "2026-10-08T01:00:00"
    assert result["error"] == (
        f"{collector.label} activity on 2026-10-09 is larger than one collection "
        "reads; activity before that day is collected and the cursor resumes from there"
    )


def test_a_days_activity_is_listed_with_the_feeds_date_parameter(collector):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json=[{"id": 1}])

    with configured(collector), serving(collector, handler):
        collector._fetch_api_activities(
            base_url="https://host.example",
            owner="team",
            repo="repo",
            day=datetime(2026, 10, 8).date(),
        )
    assert requests[0].url.params["date"] == "2026-10-08"


def _api_then_rss(activities, feed):
    def handler(request):
        if request.url.path.endswith("/activities/feeds"):
            return httpx.Response(200, json=activities)
        return httpx.Response(
            200, headers={"content-type": "application/rss+xml"}, text=feed
        )

    return handler


def test_activity_entries_other_than_objects_are_passed_over(collector):
    db = MagicMock()
    db.query.return_value.filter.return_value.one_or_none.return_value = None
    stored = []
    with (
        configured(collector),
        serving(collector, _api_then_rss([ACTIVITY, "unexpected", 7], RSS)),
        patch.object(
            gc,
            "store_event_with_artifact",
            side_effect=lambda db, **kw: stored.append(kw) or {"deduped": False},
        ),
    ):
        result = feed_fn(collector)(db, feed_url="https://host.example/team/repo.rss")

    assert (result["mode"], result["created_events"]) == ("api", 1)
    assert [kw["normalized_payload"]["activity"]["id"] for kw in stored] == [9]
    assert result["cursor_last_ts"] == "2026-10-09T12:00:00"


def test_an_activity_page_larger_than_requested_falls_back_to_the_feed(collector):
    db = MagicMock()
    db.query.return_value.filter.return_value.one_or_none.return_value = None
    oversized = [dict(ACTIVITY, id=n) for n in range(51)]
    stored = []
    with (
        configured(collector),
        serving(collector, _api_then_rss(oversized, RSS)),
        patch.object(
            gc,
            "store_event_with_artifact",
            side_effect=lambda db, **kw: stored.append(kw) or {"deduped": False},
        ),
    ):
        result = feed_fn(collector)(db, feed_url="https://host.example/team/repo.rss")

    # Nothing from the over-full page is kept; the feed is read in its place.
    assert result["mode"] == "rss_fallback"
    assert result["api_error"] == (
        "Collection failed; check the input, credentials, upstream service and "
        "storage configuration"
    )
    assert [kw["artifact_kind"] for kw in stored] == [source(collector) + "_rss"]
    db.rollback.assert_called_once_with()


def test_feed_items_out_of_order_leave_the_cursor_at_the_newest(collector):
    db = MagicMock()
    db.query.return_value.filter.return_value.one_or_none.return_value = None
    feed = (
        "<rss><channel>"
        "<item><title>first</title><pubDate>Thu, 08 Oct 2026 00:00:00 GMT"
        "</pubDate><guid>g1</guid></item>"
        "<item><title>newest</title><pubDate>Fri, 09 Oct 2026 06:00:00 GMT"
        "</pubDate><guid>g3</guid></item>"
        "<item><title>middle</title><pubDate>Thu, 08 Oct 2026 12:00:00 GMT"
        "</pubDate><guid>g2</guid></item>"
        "</channel></rss>"
    )

    def handler(request):
        if request.url.path.endswith("/activities/feeds"):
            return httpx.Response(403)
        return httpx.Response(
            200, headers={"content-type": "application/rss+xml"}, text=feed
        )

    stored = []
    with (
        configured(collector),
        serving(collector, handler),
        patch.object(
            gc,
            "store_event_with_artifact",
            side_effect=lambda db, **kw: stored.append(kw) or {"deduped": False},
        ),
    ):
        result = feed_fn(collector)(db, feed_url="https://host.example/team/repo.rss")

    # Every item is stored; an older item read last never moves the cursor back.
    assert [kw["raw_pointer"][source(collector)]["guid"] for kw in stored] == [
        "g2",
        "g3",
        "g1",
    ]
    assert result["cursor_last_ts"] == "2026-10-09T06:00:00"
