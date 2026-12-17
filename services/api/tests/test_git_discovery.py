import json
import unittest
from datetime import datetime
from unittest.mock import MagicMock, Mock, patch

import pytest
from app.ingest import forgejo, gitea, gitea_compatible, gitlab
from app.mapping.collector import (
    collector_id,
    collector_pointer_filter,
    matches_collector,
)
from app.services.managed_configurations.connectors import (
    _collector_key,
    _editable_collector,
    _validate_connector,
)
from fastapi import HTTPException
from mosp.services.errors import DomainError

pytestmark = pytest.mark.usefixtures("no_evidence_purge", "no_competing_run")


def _reply(payload):
    """A 200 response whose body is the JSON for payload."""
    return Mock(status_code=200, content=json.dumps(payload).encode())


class GitDiscoveryTests(unittest.TestCase):
    def test_discovery_paginates_short_server_pages(self):
        for module in (forgejo, gitea):
            with (
                self.subTest(module=module.__name__),
                patch.object(gitea_compatible, "is_safe_url", return_value=True),
                patch.object(gitea_compatible, "ingestion_client") as factory,
            ):
                client = factory.return_value.__enter__.return_value
                client.get.side_effect = [
                    _reply([{"owner": {"login": "mig5"}, "name": "one"}]),
                    _reply([{"owner": {"login": "mig5"}, "name": "two"}]),
                    _reply([]),
                ]
                self.assertEqual(
                    len(
                        module.collector._discover_repositories(
                            "https://git.example.org", "users", "mig5"
                        )
                    ),
                    2,
                )
                self.assertEqual(
                    client.get.call_args_list[1].kwargs["params"]["page"], 2
                )
                self.assertIs(factory.call_args.kwargs["follow_redirects"], False)

    def test_repeated_page_fails(self):
        with (
            patch.object(gitea_compatible, "is_safe_url", return_value=True),
            patch.object(gitea_compatible, "ingestion_client") as factory,
        ):
            factory.return_value.__enter__.return_value.get.return_value = _reply(
                [{"owner": {"login": "mig5"}, "name": "one"}]
            )
            with self.assertRaisesRegex(ValueError, "repeated"):
                forgejo.collector._discover_repositories(
                    "https://git.example.org", "users", "mig5"
                )

    def test_discovery_does_not_follow_repository_url(self):
        with (
            patch.object(gitea_compatible, "is_safe_url", return_value=True),
            patch.object(gitea_compatible, "ingestion_client") as factory,
        ):
            client = factory.return_value.__enter__.return_value
            client.get.side_effect = [
                _reply(
                    [
                        {
                            "owner": {"login": "someone-else"},
                            "name": "one",
                            "html_url": "https://attacker.test",
                        },
                        {
                            "owner": {"login": "mig5"},
                            "name": "two",
                            "html_url": "https://attacker.test",
                        },
                    ]
                ),
                _reply([]),
            ]
            reader = gitea_compatible.RecordReader()
            repos = forgejo.collector._discover_repositories(
                "https://git.example.org", "users", "mig5", reader
            )
            # The listed URL is never used, and the repository outside the
            # requested owner is left out and counted.
            self.assertEqual(repos, [{"owner": {"login": "mig5"}, "name": "two"}])
            self.assertEqual(reader.invalid, 1)
            self.assertEqual(
                [call.args[0] for call in client.get.call_args_list],
                ["https://git.example.org/api/v1/users/mig5/repos"] * 2,
            )

    def test_scope_identity_matches_and_does_not_cross_sources(self):
        for source in ("forgejo", "gitea"):
            identity = collector_id(source, "users", "mig5")
            event = {
                "source": source,
                "raw_pointer": {
                    source: {
                        "owner": "mig5",
                        "feed": "https://example.org/mig5/one.rss",
                    }
                },
            }
            self.assertIs(matches_collector(identity, event), True)
            self.assertEqual(
                collector_pointer_filter(identity), {source: {"owner": "mig5"}}
            )
            self.assertIs(
                matches_collector(collector_id(source, "users", "other"), event), False
            )
        identity = collector_id("gitlab", "groups", "team/sub")
        self.assertIs(
            matches_collector(
                identity,
                {
                    "source": "gitlab",
                    "raw_pointer": {"gitlab": {"section": "groups", "key": "team/sub"}},
                },
            ),
            True,
        )

    def test_config_validation(self):
        for source in ("forgejo", "gitea"):
            _validate_connector(
                source,
                {"users": [{"user": "mig5"}], "organizations": [{"org": "team"}]},
            )
            self.assertEqual(_collector_key(source, "users", {"user": "mig5"}), "mig5")
            self.assertIs(_editable_collector(source, "users"), True)
            with self.assertRaises((HTTPException, DomainError)):
                _validate_connector(source, {"users": [{"user": "../bad"}]})
        _validate_connector(
            "gitlab", {"groups": [{"group": "team/sub"}], "users": [{"user": "mig5"}]}
        )

    def test_gitlab_pagination_and_error(self):
        client = Mock()
        client.get.side_effect = [
            _reply([{"id": 1}]),
            _reply([]),
        ]
        self.assertEqual(
            gitlab._pages(
                client,
                "https://gitlab.example.org",
                "groups/team/projects",
                keep=gitlab._project_reference,
            ),
            [{"id": 1}],
        )
        client.get.side_effect = None
        client.get.return_value = Mock(status_code=403)
        with self.assertRaisesRegex(RuntimeError, "403"):
            gitlab._pages(
                client,
                "https://gitlab.example.org",
                "groups/team/projects",
                keep=gitlab._project_reference,
            )

    def test_empty_configuration_is_explicit(self):
        with (
            patch.object(gitea_compatible.settings, "forgejo_enabled", True),
            patch("app.ingest.connections.deployment_document", return_value={}),
        ):
            self.assertEqual(forgejo.ingest_forgejo_all(None), [])

    def test_gitlab_group_discovery_and_storage(self):
        db = Mock()
        db.scalars.return_value.all.return_value = []
        db.query.return_value.filter_by.return_value.one_or_none.return_value = None
        events = [
            {
                "id": 2,
                "created_at": "2026-10-06T00:00:00Z",
                "action_name": "pushed",
                "author_username": "mig5",
            }
        ]
        with (
            patch.object(gitlab.settings, "gitlab_enabled", True),
            # The event is dated absolutely and the initial lookback is 14 days.
            patch.object(
                gitlab, "utc_now_naive", return_value=datetime(2026, 10, 7, 12, 0, 0)
            ),
            patch.object(gitlab, "is_safe_url", return_value=True),
            patch.object(
                gitlab,
                "load_document",
                return_value={"groups": [{"group": "team/sub"}]},
            ),
            patch.object(gitlab, "ingestion_client"),
            patch.object(
                gitlab,
                "_pages",
                return_value=[{"id": 3, "path_with_namespace": "team/sub/repo"}],
            ) as pages,
            patch.object(gitlab, "_page_rows", return_value=[events]),
            patch.object(
                gitlab, "store_event_with_artifact", return_value={"deduped": False}
            ) as store,
        ):
            result = gitlab.ingest_gitlab_all(db)
        self.assertIn("groups/team%2Fsub/projects", pages.call_args_list[0].args)
        self.assertEqual(pages.call_args_list[0].args[-1]["include_subgroups"], "true")
        self.assertEqual(result[-1]["created_events"], 1)
        event = store.call_args.kwargs
        self.assertEqual(event["source"], "gitlab")
        self.assertIs(
            matches_collector(collector_id("gitlab", "groups", "team/sub"), event), True
        )
        # The run's own reads end before the collector starts; the collector
        # commits once.
        self.assertEqual(db.commit.call_count, 2)

    def test_discovery_inputs_reach_runner(self):
        db = Mock()
        db.scalars.return_value.all.return_value = []
        with (
            patch.object(gitea_compatible.settings, "forgejo_enabled", True),
            patch.object(
                gitea_compatible.settings, "forgejo_base_url", "https://git.example.org"
            ),
            patch.object(
                forgejo.collector,
                "load_config",
                return_value={"users": [{"user": "mig5"}]},
            ),
            patch.object(
                forgejo.collector,
                "_discover_repositories",
                return_value=[{"owner": {"login": "mig5"}, "name": "repo"}],
            ),
            patch.object(
                forgejo.collector,
                "ingest_repo_feed",
                return_value={"created_events": 1},
            ) as ingest,
        ):
            result = forgejo.ingest_forgejo_all(db)
        self.assertEqual(
            ingest.call_args.kwargs["feed_url"], "https://git.example.org/mig5/repo.rss"
        )
        self.assertEqual(result[0]["discovered_repositories"], 1)


class GitLabCollectionBoundaryTests(unittest.TestCase):
    """GitLab paging, activity validation and per-scope error isolation."""

    BASE = "https://gitlab.example.org"

    def _page(self, payload):
        return _reply(payload)

    def test_pages_refuse_a_body_that_is_no_list(self):
        client = Mock()
        client.get.return_value = self._page({"message": "401 Unauthorized"})
        with self.assertRaisesRegex(ValueError, "invalid list"):
            gitlab._pages(
                client,
                self.BASE,
                "groups/team/projects",
                keep=gitlab._project_reference,
            )

    def test_pages_stop_when_the_server_repeats_a_page(self):
        # A server that ignores the page parameter would otherwise be read
        # forever; the repeated page ends the collection with an error.
        client = Mock()
        client.get.return_value = self._page([{"id": 1}])
        with self.assertRaisesRegex(ValueError, "repeated a page"):
            gitlab._pages(
                client,
                self.BASE,
                "groups/team/projects",
                keep=gitlab._project_reference,
            )
        self.assertEqual(client.get.call_count, 2)

    def test_a_page_holding_more_items_than_requested_is_refused(self):
        # A page holds at most the 100 rows requested, so a listing holds at
        # most 100,000 rows across its 1,000 pages.
        client = Mock()
        client.get.side_effect = [self._page([{"id": n} for n in range(101)])]
        with self.assertRaisesRegex(ValueError, "more items than a page holds"):
            gitlab._pages(
                client, self.BASE, "users/mig5/projects", keep=gitlab._project_reference
            )

    def test_pages_stop_after_a_thousand_pages(self):
        client = Mock()
        client.get.side_effect = [self._page([{"id": n}]) for n in range(1000)]
        with self.assertRaisesRegex(ValueError, "exceeded 1000 pages"):
            gitlab._pages(
                client, self.BASE, "users/mig5/projects", keep=gitlab._project_reference
            )
        self.assertEqual(client.get.call_count, 1000)
        self.assertEqual(client.get.call_args.kwargs["params"]["page"], 1000)

    def _db(self):
        db = Mock()
        db.query.return_value.filter_by.return_value.one_or_none.return_value = None
        return db

    def test_activity_before_the_cursor_or_without_a_timestamp_is_skipped(self):
        # The date filter overlaps the cursor day, so rows older than the cursor
        # and rows without a parseable timestamp are left out of storage.
        db = self._db()
        events = [
            {"id": 1, "created_at": "2026-09-01T00:00:00Z", "action_name": "pushed"},
            {"id": 2, "created_at": "garbage", "action_name": "pushed"},
            {"id": 3, "created_at": "2026-10-06T00:00:00Z", "action_name": "pushed"},
        ]
        with (
            patch.object(
                gitlab, "utc_now_naive", return_value=datetime(2026, 10, 7, 12, 0, 0)
            ),
            patch.object(gitlab, "_page_rows", return_value=[events]),
            patch.object(
                gitlab, "store_event_with_artifact", return_value={"deduped": False}
            ) as store,
        ):
            result = gitlab._project_events(
                db, Mock(), self.BASE, "users", "mig5", {"id": 9}, None
            )
        self.assertEqual(
            result, {"project": 9, "created_events": 1, "invalid_records": 0}
        )
        self.assertEqual(store.call_count, 1)
        self.assertEqual(store.call_args.kwargs["system"], "9")
        cursor = db.add.call_args.args[0]
        self.assertEqual(cursor.last_ts, datetime(2026, 10, 6, 0, 0, 0))

    def test_activity_without_a_stable_id_is_counted_and_the_rest_stored(self):
        db = self._db()
        events = [
            {"created_at": "2026-10-06T00:00:00Z", "action_name": "pushed"},
            {"id": 4, "created_at": {"at": "now"}, "action_name": "pushed"},
            "not an activity",
            {"id": 5, "created_at": "2026-10-06T01:00:00Z", "action_name": "pushed"},
        ]
        with (
            patch.object(
                gitlab, "utc_now_naive", return_value=datetime(2026, 10, 7, 12, 0, 0)
            ),
            patch.object(gitlab, "_page_rows", return_value=[events]),
            patch.object(
                gitlab, "store_event_with_artifact", return_value={"deduped": False}
            ) as store,
        ):
            result = gitlab._project_events(
                db, Mock(), self.BASE, "users", "mig5", {"id": 9}, "label"
            )
        # The activity without an ID and the one that is not an object are
        # counted; one whose time is not text has no time and is passed over.
        self.assertEqual(result["invalid_records"], 2)
        self.assertEqual(store.call_count, 1)
        cursor = db.add.call_args.args[0]
        self.assertEqual(cursor.last_ts, datetime(2026, 10, 6, 1, 0, 0))

    def _run(self, db, config, pages, safe=True):
        # Discovery and project activity draw their replies in turn.
        paged = Mock(side_effect=pages)
        with (
            patch.object(gitlab.settings, "gitlab_enabled", True),
            patch.object(gitlab.settings, "gitlab_base_url", self.BASE + "/"),
            patch.object(gitlab, "is_safe_url", return_value=safe),
            patch.object(gitlab.settings, "gitlab_token", "synthetic-token"),
            patch.object(
                gitlab, "utc_now_naive", return_value=datetime(2026, 10, 7, 12, 0, 0)
            ),
            patch.object(gitlab, "load_document", return_value=config),
            patch.object(gitlab, "ingestion_client"),
            patch.object(gitlab, "_pages", side_effect=paged),
            # Project activity is read a page at a time; one page each here.
            patch.object(gitlab, "_page_rows", side_effect=lambda *a, **k: [paged()]),
            patch.object(
                gitlab, "store_event_with_artifact", return_value={"deduped": False}
            ),
        ):
            return gitlab.ingest_gitlab_all(db), paged

    def test_an_unsafe_base_url_stops_the_run_before_any_request(self):
        db = self._db()
        db.scalars.return_value.all.return_value = []
        results, paged = self._run(db, {"groups": [{"group": "team"}]}, [], safe=False)
        self.assertEqual(
            results[0]["error"], "Configure a safe HTTPS KEEN_GITLAB_BASE_URL"
        )
        paged.assert_not_called()

    def test_duplicate_projects_are_collected_once(self):
        # A project shared into a group as well as owned by it appears twice in
        # discovery; its activity is read once.
        db = self._db()
        db.scalars.return_value.all.return_value = []
        results, paged = self._run(
            db,
            {"groups": [{"group": "team"}]},
            [[{"id": 3, "path_with_namespace": "team/a"}, {"id": 3}], []],
        )
        self.assertEqual(results[0]["discovered_projects"], 2)
        self.assertEqual(
            [r for r in results if "project" in r],
            [
                {
                    "project": "team/a",
                    "created_events": 0,
                    "invalid_records": 0,
                    "connection_id": "env:gitlab",
                    "connection_name": "Environment default",
                }
            ],
        )
        self.assertEqual(paged.call_count, 2)

    def test_one_failing_project_is_reported_without_stopping_the_scope(self):
        db = self._db()
        db.scalars.return_value.all.return_value = []
        results, _ = self._run(
            db,
            {"users": [{"user": "mig5"}]},
            [
                [{"id": 1, "path_with_namespace": "mig5/one"}, {"id": 2}],
                RuntimeError("GitLab API HTTP 403; secret-DO-NOT-LEAK"),
                [],
            ],
        )
        failed = [r for r in results if r.get("project_id") == 1]
        self.assertEqual(len(failed), 1)
        self.assertEqual(
            failed[0]["error"],
            "Collection failed; check the input, credentials, upstream service and storage configuration",
        )
        self.assertNotIn("DO-NOT-LEAK", str(results))
        self.assertEqual(
            [r for r in results if r.get("project") == 2][0]["created_events"], 0
        )
        db.rollback.assert_called_once_with()

    def test_a_project_without_a_usable_id_fails_alone(self):
        # Discovery keeps each project's ID; one that is a list or an object
        # is reported, and the scope's other projects are still read.
        for bad in ([1], {"id": 1}):
            with self.subTest(bad=bad):
                db = self._db()
                db.scalars.return_value.all.return_value = []
                client = Mock()
                client.get.side_effect = [
                    self._page([{"id": bad}, {"id": 2, "path_with_namespace": "a/b"}]),
                    self._page([]),
                    # The second project's activity.
                    self._page([]),
                ]
                opened = MagicMock()
                opened.return_value.__enter__.return_value = client
                with (
                    patch.object(gitlab.settings, "gitlab_enabled", True),
                    patch.object(gitlab.settings, "gitlab_base_url", self.BASE),
                    patch.object(gitlab, "is_safe_url", return_value=True),
                    patch.object(gitlab.settings, "gitlab_token", "synthetic-token"),
                    patch.object(
                        gitlab, "load_document", return_value={"users": [{"user": "a"}]}
                    ),
                    patch.object(gitlab, "ingestion_client", opened),
                    patch.object(gitlab, "store_event_with_artifact"),
                ):
                    results = gitlab.ingest_gitlab_all(db)
                self.assertEqual(results[0]["discovered_projects"], 2)
                self.assertEqual(
                    [r["project_id"] for r in results if "project_id" in r], [None]
                )
                (read,) = [r for r in results if r.get("project") == "a/b"]
                self.assertEqual(read["created_events"], 0)
                self.assertEqual(client.get.call_count, 3)

    def test_a_discovered_project_other_than_an_object_fails_alone(self):
        client = Mock()
        client.get.side_effect = [
            self._page(["a/listed-as-text", {"id": 2, "path_with_namespace": "a/b"}]),
            self._page([]),
        ]
        projects = gitlab._pages(
            client, self.BASE, "users/a/projects", keep=gitlab._project_reference
        )
        # The entry keeps no ID, so reading its activity fails for it alone.
        self.assertEqual(
            projects, [{"id": None}, {"id": 2, "path_with_namespace": "a/b"}]
        )
        db = self._db()
        db.scalars.return_value.all.return_value = []
        results, _ = self._run(db, {"users": [{"user": "a"}]}, [projects, []])
        self.assertEqual(
            [(r["project_id"], r["error"]) for r in results if "project_id" in r],
            [
                (
                    None,
                    "Collection failed; check the input, credentials, upstream "
                    "service and storage configuration",
                )
            ],
        )
        self.assertEqual(
            [r["created_events"] for r in results if r.get("project") == "a/b"], [0]
        )

    def test_a_failing_scope_is_reported_and_the_next_scope_still_runs(self):
        db = self._db()
        db.scalars.return_value.all.return_value = []
        results, _ = self._run(
            db,
            {"groups": [{"group": "team"}], "users": [{"user": "mig5"}]},
            [ValueError("GitLab API returned an invalid list"), []],
        )
        self.assertEqual(results[0]["scope"], "groups")
        self.assertEqual(results[0]["account"], "team")
        self.assertTrue(results[0]["error"].startswith("Collection failed"))
        self.assertEqual(results[1]["scope"], "users")
        self.assertEqual(results[1]["discovered_projects"], 0)
        db.rollback.assert_called_once_with()

    def test_an_existing_cursor_sets_the_window_and_is_moved_forward(self):
        db = Mock()
        cursor = Mock(last_ts=datetime(2026, 10, 5, 0, 0, 0))
        db.query.return_value.filter_by.return_value.one_or_none.return_value = cursor
        events = [
            {"id": 1, "created_at": "2026-10-04T00:00:00Z", "action_name": "pushed"},
            {"id": 2, "created_at": "2026-10-06T00:00:00Z", "action_name": "pushed"},
        ]
        with (
            patch.object(
                gitlab, "utc_now_naive", return_value=datetime(2026, 10, 7, 12, 0, 0)
            ),
            patch.object(gitlab, "_page_rows", return_value=[events]) as paged,
            patch.object(
                gitlab, "store_event_with_artifact", return_value={"deduped": True}
            ) as store,
        ):
            result = gitlab._project_events(
                db, Mock(), self.BASE, "groups", "team", {"id": 9}, None
            )
        # The API filter overlaps the cursor by a day; the cursor still decides.
        self.assertEqual(paged.call_args.args[-1]["after"], "2026-10-04")
        self.assertEqual(store.call_count, 1)
        self.assertEqual(result["created_events"], 0)
        self.assertEqual(cursor.last_ts, datetime(2026, 10, 6, 0, 0, 0))
        db.add.assert_called_once_with(cursor)
