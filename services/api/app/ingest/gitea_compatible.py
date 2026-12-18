"""Repository activity collection for Gitea and Gitea-compatible forges.

Forgejo and Gitea expose the same REST and RSS routes, so one collector serves
both; each product keeps its own source name, settings, cursors and evidence.

* Preferred: call the authenticated REST API endpoint
  `/api/v1/repos/{owner}/{repo}/activities/feeds` (works with PATs).
* Fallback: try to fetch the `.rss` feed URL directly and parse RSS 2.0.

Some instances require a browser session cookie for private RSS feeds and
redirect PAT-authenticated RSS requests to `/user/login`. Using the REST API
avoids that and is typically the most reliable for private repos.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import parse_qsl, quote, urlencode, urlparse, urlunparse

from mosp.core.datetime_utils import iso_or_none, to_utc_naive, utc_now_naive
from mosp.security.errors import collection_error
from mosp.security.json_shape import decode_json
from mosp.security.redaction import redact_url
from mosp.security.regex import scan_pattern
from sqlalchemy.orm import Session

from app.db.models import IngestionCursor
from app.ingest.common import (
    RecordReader,
    UnusableRecord,
    fingerprint,
    is_safe_url,
    store_event_with_artifact,
)
from app.ingest.connections import load_document, namespace, settings
from app.ingest.event_api import member
from app.ingest.git_activity import (
    _classify_from_title,
    _infer_owner_repo_from_feed_url,
    _is_probably_rss,
    _parse_iso_ts,
    _parse_rfc822_ts,
    _parse_rss_items,
    _response_status_error,
)
from app.ingest.http import ListingTooLarge, require_within, retained_listing
from app.ingest.http import client as ingestion_client
from app.ingest.links import commit_id, record_number, upstream_page

_ACCOUNT_NAME = scan_pattern(r"[A-Za-z0-9_.-]{1,100}")


class ActivityListingIncomplete(ValueError):
    """Repository activity reached the page limit before the cursor."""


def _activity_time(item) -> datetime | None:
    if not isinstance(item, dict):
        return None
    return (
        _parse_iso_ts(item.get("created"))
        or _parse_iso_ts(item.get("created_at"))
        or _parse_iso_ts(item.get("updated"))
        or _parse_iso_ts(item.get("updated_at"))
    )


def _reaches(item, stop_at: datetime | None) -> bool:
    """Whether a newest-first listing has passed ``stop_at`` at ``item``."""
    ts = _activity_time(item)
    return stop_at is not None and ts is not None and ts < stop_at


# Activities about an issue or a pull request begin their content with its
# number, as "12|title".
_ISSUE_OPS = frozenset({"create_issue", "close_issue", "reopen_issue", "comment_issue"})
_PULL_OPS = frozenset(
    {
        "create_pull_request",
        "close_pull_request",
        "reopen_pull_request",
        "merge_pull_request",
        "auto_merge_pull_request",
        "approve_pull_request",
        "reject_pull_request",
        "comment_pull",
        "pull_review_dismissed",
        "pull_request_ready_for_review",
    }
)
_PUSH_OPS = frozenset({"commit_repo", "mirror_sync_push"})
_TAG_OPS = frozenset({"push_tag", "publish_release"})
_INDEX = scan_pattern(r"([0-9]{1,18})\|")
_COMPARE = scan_pattern(r"([0-9a-f]{7,64})\.\.\.([0-9a-f]{7,64})")
# A push's content lists a few commits; one longer than this is not read.
_PUSH_CONTENT_CHARS = 65536


def _push_link(page, content: Any, ref: str | None) -> str | None:
    """A push's comparison, its head commit, or its branch.

    The push's content is JSON the forge wrote; content that is not, or is
    longer than a push's, leaves the branch.
    """
    push = None
    if isinstance(content, str) and 0 < len(content) <= _PUSH_CONTENT_CHARS:
        try:
            push = decode_json(content)
        except ValueError:
            push = None
    push = push if isinstance(push, dict) else {}
    compare = push.get("CompareURL")
    found = (
        _COMPARE.fullmatch(compare.rsplit("/compare/", 1)[-1])
        if isinstance(compare, str) and "/compare/" in compare
        else None
    )
    if found and commit_id(found[1]) and commit_id(found[2]):
        return page("compare", found[0])
    head = commit_id(member(push, "HeadCommit").get("Sha1"))
    if head:
        return page("commit", head)
    if ref:
        return page("src", "branch", ref)
    return None


def _activity_link(
    base_url: str, owner: str, repo: str, a: dict[str, Any]
) -> str | None:
    """The page on the forge that shows a repository activity: its issue,
    pull request, comment, push, tag or release, and the repository's own
    page for an activity without one."""

    def page(*path: str | int, fragment: str = "") -> str | None:
        return upstream_page(base_url, owner, repo, *path, fragment=fragment)

    op = a.get("op_type")
    content = a.get("content")
    raw_ref = a.get("ref_name")
    ref = (
        raw_ref.removeprefix("refs/heads/").removeprefix("refs/tags/") or None
        if isinstance(raw_ref, str)
        else None
    )
    if op in _ISSUE_OPS or op in _PULL_OPS:
        found = _INDEX.match(content) if isinstance(content, str) else None
        comment = record_number(a.get("comment_id"))
        if found:
            return page(
                "pulls" if op in _PULL_OPS else "issues",
                int(found[1]),
                fragment=f"issuecomment-{comment}" if comment else "",
            )
    elif op in _PUSH_OPS:
        link = _push_link(page, content, ref)
        if link:
            return link
    elif op in _TAG_OPS and ref:
        return page("releases", "tag", ref)
    return page()


class GiteaCompatibleCollector:
    """Collector for one forge product, named by its source key (e.g. ``gitea``)."""

    def __init__(self, name: str, label: str):
        self.name = name
        self.label = label

    def _setting(self, key: str):
        # Read through the connection-scoped settings, e.g. ``forgejo_token``.
        return getattr(settings, f"{self.name}_{key}")

    def load_config(self, path: str) -> dict[str, Any]:
        return load_document(self.name, path)

    def _auth_headers(self) -> dict[str, str]:
        """Build headers for API authentication.

        Forgejo and Gitea accept `Authorization: token <PAT>` and
        `Authorization: Bearer <PAT>` for API routes. For non-API routes (like
        RSS), instances may or may not accept these; we still try.
        """

        h: dict[str, str] = {}
        mode = (self._setting("auth_mode") or "token").lower()
        token = (self._setting("token") or "").strip()
        if mode in ("none", ""):
            return h
        if mode == "cookie" and self._setting("cookie"):
            h["Cookie"] = self._setting("cookie")
            return h
        if token:
            if mode == "bearer":
                h["Authorization"] = f"Bearer {token}"
            else:
                h["Authorization"] = f"token {token}"
        return h

    def _basic_auth(self) -> tuple[str, str] | None:
        username = (self._setting("username") or "").strip()
        token = (self._setting("token") or "").strip()
        if username and token:
            return (username, token)
        return None

    def _with_query_token(self, url: str) -> str:
        token = (self._setting("token") or "").strip()
        if not token:
            return url
        u = urlparse(url)
        qs = dict(parse_qsl(u.query, keep_blank_values=True))
        qs.setdefault("token", token)
        return urlunparse(u._replace(query=urlencode(qs)))

    def _auth_mode(self) -> str:
        return (self._setting("auth_mode") or "").lower()

    def _fetch_rss(self, feed_url: str) -> str:
        if self._auth_headers() or self._basic_auth() or self._setting("token"):
            require_within(feed_url, self._setting("base_url"))
        if not is_safe_url(feed_url):
            raise ValueError(f"Invalid or unsafe {self.label} feed URL")

        headers = {"Accept": "application/rss+xml, application/xml;q=0.9, */*;q=0.1"}
        headers.update(self._auth_headers())

        auth = self._basic_auth() if self._auth_mode() == "basic" else None
        url = (
            self._with_query_token(feed_url)
            if self._auth_mode() == "query"
            else feed_url
        )

        with ingestion_client(
            timeout=30.0,
            follow_redirects=False,
            verify=True,
            headers=headers,
            auth=auth,
        ) as c:
            r = c.get(url)
            status_error = _response_status_error(r)
            if status_error:
                raise RuntimeError(status_error)
            if not _is_probably_rss(r):
                raise RuntimeError(
                    f"{self.label} feed did not look like RSS/XML "
                    "(may have redirected to login)."
                )
            return r.text

    def _fetch_api_activities(
        self,
        *,
        base_url: str,
        owner: str,
        repo: str,
        max_pages: int = 1000,
        limit: int = 50,
        stop_at: datetime | None = None,
        day: date | None = None,
    ) -> list[dict[str, Any]]:
        """Fetch repository activity from the authenticated REST API.

        The API lists newest first, so paging stops after the first page that
        ends before ``stop_at`` (the cursor, or the start of the lookback):
        what follows is older and already collected or outside the window. The
        pages are kept until all have arrived, within one listing allowance.
        With ``day``, only that day's activity is listed.
        """

        if not is_safe_url(base_url):
            raise ValueError(f"Invalid or unsafe {self.label} base URL")

        headers = {"Accept": "application/json"}
        headers.update(self._auth_headers())
        auth = self._basic_auth() if self._auth_mode() == "basic" else None

        all_items: list[dict[str, Any]] = []
        with (
            ingestion_client(
                timeout=30.0,
                follow_redirects=False,
                verify=True,
                headers=headers,
                auth=auth,
            ) as c,
            retained_listing(),
        ):
            page = 1
            while page <= max_pages:
                params = {"page": str(page), "limit": str(limit)}
                if day is not None:
                    params["date"] = day.isoformat()
                r = c.get(
                    f"{base_url.rstrip('/')}/api/v1/repos/{owner}/{repo}/activities/feeds",
                    params=params,
                )
                status_error = _response_status_error(r)
                if status_error:
                    raise RuntimeError(status_error)
                data = decode_json(r.content) or []
                if not isinstance(data, list) or not data:
                    break
                if len(data) > limit:
                    raise ValueError(
                        f"{self.label} returned more items than a page holds"
                    )
                all_items.extend(data)
                if len(data) < limit or _reaches(data[-1], stop_at):
                    break
                page += 1
            else:
                raise ActivityListingIncomplete(
                    "Activity pagination limit reached; cursor retained for retry"
                )

        return all_items

    def _store_api_activity_items(
        self,
        db: Session,
        cur: IngestionCursor,
        *,
        all_items: list[dict[str, Any]],
        cursor_name: str,
        feed_url: str,
        base_url: str,
        host: str,
        owner: str,
        repo: str,
        label: str | None,
        since: datetime,
        cursor_last: datetime | None,
        mode: str = "api",
    ) -> dict[str, Any]:
        created = 0
        newest_ts = cursor_last

        def read(a):
            ts = _activity_time(a)
            if not ts:
                return None
            if ts < since:
                return None
            if cursor_last and ts <= cursor_last:
                return None

            act_user = a.get("act_user") or a.get("user") or {}
            actor = None
            if isinstance(act_user, dict):
                actor = (
                    act_user.get("login")
                    or act_user.get("username")
                    or act_user.get("name")
                )
            actor = actor or a.get("actor")

            op = str(a.get("op_type") or a.get("type") or "activity")
            content = a.get("content")
            title = a.get("title")
            summary_bits = [f"{self.name} {host}", f"{owner}/{repo}", op]
            if actor:
                summary_bits.append(f"by {actor}")
            if title:
                summary_bits.append(str(title))
            elif content and isinstance(content, str):
                summary_bits.append(content[:120])
            summary = " ".join([b for b in summary_bits if b])
            if label:
                summary = f"[{label}] {summary}"

            payload_bytes = json.dumps(a, sort_keys=True, separators=(",", ":")).encode(
                "utf-8"
            )
            a_id = str(a.get("id") or a.get("_id") or "")
            ext_id = fingerprint([cursor_name, a_id, op], payload_bytes)
            key = f"{self.name}/api/{host}/{owner}/{repo}/{ts.date().isoformat()}/{ext_id}.json"

            return dict(
                timestamp=ts,
                source=self.name,
                system=label or f"{host}/{owner}/{repo}",
                actor=actor,
                action=op,
                outcome="info",
                severity=3,
                summary=summary,
                raw_pointer={
                    self.name: {
                        "api": True,
                        "owner": owner,
                        "repo": repo,
                        "host": host,
                        "feed": feed_url,
                        "url": _activity_link(base_url, owner, repo, a),
                    }
                },
                normalized_payload={"activity": a, "feed_url": feed_url},
                external_id=ext_id,
                artifact_kind=f"{self.name}_activity",
                artifact_bytes=payload_bytes,
                artifact_content_type="application/json",
                artifact_key=key,
                captured_by=f"keen:{self.name}",
            )

        reader = RecordReader()
        # The API returns newest-first; process oldest-first for cursor stability.
        for event in reader.each(reversed(all_items), read):
            res = store_event_with_artifact(db, **event)
            if not res.get("deduped"):
                created += 1

            if (newest_ts is None) or (event["timestamp"] > newest_ts):
                newest_ts = event["timestamp"]

        cur.last_ts = newest_ts or cur.last_ts
        cur.updated_at = utc_now_naive()
        db.add(cur)
        db.commit()

        return {
            "feed": feed_url,
            "created_events": created,
            "invalid_records": reader.invalid,
            "cursor_last_ts": iso_or_none(cur.last_ts),
            "mode": mode,
        }

    def _catch_up_by_day(
        self,
        db: Session,
        cur: IngestionCursor,
        *,
        base_url: str,
        cursor_name: str,
        feed_url: str,
        host: str,
        owner: str,
        repo: str,
        label: str | None,
        since: datetime,
    ) -> dict[str, Any]:
        """Collect activity since the cursor one day at a time, oldest first.

        Each day is listed within its own allowance, then stored and committed
        with the cursor before the next is read, so a backlog larger than one
        listing is collected in order and a run that stops keeps what it has.
        The feed selects days in the server's own time zone, so the walk starts
        a day before the cursor and ends a day after today; activity at or
        before the cursor is skipped as already collected.
        """
        created = 0
        day = since.date() - timedelta(days=1)
        last = utc_now_naive().date() + timedelta(days=1)
        while day <= last:
            try:
                items = self._fetch_api_activities(
                    base_url=base_url, owner=owner, repo=repo, stop_at=since, day=day
                )
                stored = self._store_api_activity_items(
                    db,
                    cur,
                    all_items=items,
                    cursor_name=cursor_name,
                    feed_url=feed_url,
                    base_url=base_url,
                    host=host,
                    owner=owner,
                    repo=repo,
                    label=label,
                    since=since,
                    cursor_last=to_utc_naive(cur.last_ts) if cur.last_ts else None,
                    mode="api",
                )
            except Exception as e:
                db.rollback()
                error = (
                    f"{self.label} activity on {day.isoformat()} is larger than "
                    "one collection reads"
                    if isinstance(e, (ListingTooLarge, ActivityListingIncomplete))
                    else collection_error(e)
                )
                return {
                    "feed": feed_url,
                    "created_events": created,
                    "cursor_last_ts": iso_or_none(cur.last_ts),
                    "mode": "failed",
                    "error": (
                        f"{error}; activity before that day is collected and the "
                        "cursor resumes from there"
                    ),
                }
            created += stored["created_events"]
            day += timedelta(days=1)
        return {
            "feed": feed_url,
            "created_events": created,
            "cursor_last_ts": iso_or_none(cur.last_ts),
            "mode": "api",
        }

    def ingest_repo_feed(
        self,
        db: Session,
        *,
        feed_url: str,
        label: str | None = None,
        lookback_days: int = 14,
        max_items: int = 200,
    ) -> dict[str, Any]:
        """Ingest one repository's activity, from the REST API or its RSS feed.

        Prefer the REST API for private repositories because RSS routes may
        require a browser session cookie and redirect PAT-authenticated requests
        to the login page. Fall back to RSS when the API cannot be used.
        """

        if self._auth_headers() or self._basic_auth() or self._setting("token"):
            require_within(feed_url, self._setting("base_url"))
        u = urlparse(feed_url)
        cursor_name = namespace(f"{self.name}:feed:{u.netloc}{u.path}")
        cur = (
            db.query(IngestionCursor)
            .filter(IngestionCursor.name == cursor_name)
            .one_or_none()
        )
        # A cursor this run creates stays uncommitted until the feed is stored.
        new_cursor = cur is None
        if cur is None:
            # Store a redacted URL so query tokens are never persisted in DB.
            cur = IngestionCursor(
                name=cursor_name, last_ts=None, meta={"url": redact_url(feed_url)}
            )
            db.add(cur)
            db.flush()

        now = utc_now_naive()
        since = (
            to_utc_naive(cur.last_ts)
            if cur.last_ts
            else (now - timedelta(days=lookback_days))
        )
        cursor_last = to_utc_naive(cur.last_ts) if cur.last_ts else None
        if not new_cursor:
            db.commit()  # No database transaction spans the remote wait.

        owner, repo = _infer_owner_repo_from_feed_url(feed_url)
        host = u.netloc
        base_url = self._setting("base_url").strip()
        if not base_url and u.scheme and u.netloc:
            base_url = f"{u.scheme}://{u.netloc}"

        api_error: str | None = None
        rss_error: str | None = None

        # --- Prefer the API for repo activity ---
        # Private RSS routes are web routes. Many instances ignore PAT
        # Authorization headers there and redirect to /user/login, while the REST
        # API accepts the same PAT cleanly. Try the API first whenever we can.
        if base_url and owner and repo:
            try:
                all_items = self._fetch_api_activities(
                    base_url=base_url,
                    owner=owner,
                    repo=repo,
                    stop_at=since,
                )
                return self._store_api_activity_items(
                    db,
                    cur,
                    all_items=all_items,
                    cursor_name=cursor_name,
                    feed_url=feed_url,
                    base_url=base_url,
                    host=host,
                    owner=owner,
                    repo=repo,
                    label=label,
                    since=since,
                    cursor_last=cursor_last,
                    mode="api",
                )
            except (ListingTooLarge, ActivityListingIncomplete):
                # The API listing could not be read to the cursor in one go.
                # RSS lists only the newest items and would move the cursor
                # past the rest, so the backlog is read a day at a time instead.
                db.rollback()
                return self._catch_up_by_day(
                    db,
                    cur,
                    base_url=base_url,
                    cursor_name=cursor_name,
                    feed_url=feed_url,
                    host=host,
                    owner=owner,
                    repo=repo,
                    label=label,
                    since=since,
                )
            except Exception as e:
                db.rollback()
                api_error = collection_error(e)
        else:
            api_error = (
                "Could not infer base_url/owner/repo for API ingest. Provide "
                f"KEEN_{self.name.upper()}_BASE_URL or use a standard "
                "/owner/repo.rss URL."
            )

        # --- Fallback to RSS when the API is unavailable/unsupported ---
        try:
            xml = self._fetch_rss(feed_url)
            items = _parse_rss_items(xml, max_items=max_items)

            created = 0
            newest_ts = cursor_last

            def read(it):
                ts = _parse_rfc822_ts(it.get("pubDate"))
                if not ts:
                    return None
                if ts < since:
                    return None
                if cursor_last and ts <= cursor_last:
                    return None

                title = it.get("title") or ""
                action, outcome, severity = _classify_from_title(title)
                author = it.get("author")
                link = it.get("link")
                guid = it.get("guid") or link or title

                summary = (
                    f"{self.name} {host}: {title}"
                    if title
                    else f"{self.name} {host} rss item"
                )
                if label:
                    summary = f"[{label}] {summary}"

                norm = {
                    "feed_url": feed_url,
                    "host": host,
                    "owner": owner,
                    "repo": repo,
                    "item": it,
                }
                payload_bytes = json.dumps(
                    norm, sort_keys=True, separators=(",", ":")
                ).encode("utf-8")
                ext_id = fingerprint([cursor_name, str(guid)], payload_bytes)
                key = f"{self.name}/feeds/{host}/{owner or 'unknown'}/{repo or 'unknown'}/{ts.date().isoformat()}/{ext_id}.json"

                return dict(
                    timestamp=ts,
                    source=self.name,
                    system=label
                    or (f"{host}/{owner}/{repo}" if owner and repo else host),
                    actor=author,
                    action=action,
                    outcome=outcome,
                    severity=severity,
                    summary=summary,
                    raw_pointer={
                        self.name: {
                            "feed": feed_url,
                            "link": link,
                            "guid": guid,
                            "owner": owner,
                            "repo": repo,
                            "host": host,
                        }
                    },
                    normalized_payload={"rss": norm},
                    external_id=ext_id,
                    artifact_kind=f"{self.name}_rss",
                    artifact_bytes=payload_bytes,
                    artifact_content_type="application/json",
                    artifact_key=key,
                    captured_by=f"keen:{self.name}",
                )

            reader = RecordReader()
            # RSS is usually newest-first
            for event in reader.each(reversed(items), read):
                res = store_event_with_artifact(db, **event)
                if not res.get("deduped"):
                    created += 1

                if (newest_ts is None) or (event["timestamp"] > newest_ts):
                    newest_ts = event["timestamp"]

            cur.last_ts = newest_ts or cur.last_ts
            cur.updated_at = utc_now_naive()
            db.add(cur)
            db.commit()
            return {
                "feed": feed_url,
                "created_events": created,
                "invalid_records": reader.invalid,
                "cursor_last_ts": iso_or_none(cur.last_ts),
                "mode": "rss_fallback",
                # The fallback runs only after the API attempt has failed.
                "api_error": api_error,
            }
        except Exception as e:
            db.rollback()
            rss_error = collection_error(e)

        return {
            "feed": feed_url,
            "created_events": 0,
            "cursor_last_ts": iso_or_none(cur.last_ts),
            "mode": "failed",
            "api_error": api_error,
            "rss_error": rss_error,
            "error": f"Could not ingest {self.label} activity via API or RSS.",
        }

    def _discover_repositories(
        self,
        base_url: str,
        section: str,
        name: str,
        reader: RecordReader | None = None,
    ) -> list[dict]:
        """Enumerate accessible repositories owned by one account, without
        following URLs from responses. ``reader`` counts listed repositories
        that are not collected."""
        if (
            section not in ("organizations", "users")
            or not _ACCOUNT_NAME.fullmatch(name)
            or name in (".", "..")
        ):
            raise ValueError(f"Invalid {self.label} account")
        if not is_safe_url(base_url):
            raise ValueError(
                f"Set KEEN_{self.name.upper()}_BASE_URL to a safe HTTPS instance URL"
            )
        route = "orgs" if section == "organizations" else "users"
        url = f"{base_url.rstrip('/')}/api/v1/{route}/{quote(name, safe='')}/repos"
        headers = {"Accept": "application/json", **self._auth_headers()}
        auth = self._basic_auth() if self._auth_mode() == "basic" else None
        repos: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        # Rows refused so far, by the names they gave, so a page that only
        # repeats refused rows is still recognised as a repeat.
        refused: set[tuple[str, str]] = set()
        fresh = [0]

        def read(repo):
            owner = (repo.get("owner") or {}).get("login")
            repo_name = repo.get("name")
            usable = (
                isinstance(owner, str)
                and owner.lower() == name.lower()
                and isinstance(repo_name, str)
                and bool(_ACCOUNT_NAME.fullmatch(repo_name))
                and repo_name not in (".", "..")
            )
            if usable:
                return owner, repo_name
            # A repository listed outside the requested owner is never
            # collected under this account, and neither is an unusable name.
            if isinstance(owner, str) and isinstance(repo_name, str):
                if (owner, repo_name) not in refused:
                    refused.add((owner, repo_name))
                    fresh[0] += 1
            raise UnusableRecord(f"{self.label} listed an unusable repository")

        reader = reader or RecordReader()
        with ingestion_client(
            timeout=30.0,
            follow_redirects=False,
            verify=True,
            headers=headers,
            auth=auth,
        ) as client:
            for page in range(1, 1001):
                # Each page is reduced to names before the next is read.
                response = client.get(url, params={"page": page, "limit": 50})
                error = _response_status_error(response)
                if error:
                    raise RuntimeError(error)
                rows = decode_json(response.content)
                if not isinstance(rows, list):
                    raise ValueError(f"{self.label} repository response must be a list")
                if not rows:
                    return repos
                added = fresh[0] = 0
                for key in reader.each(rows, read):
                    if key not in seen:
                        seen.add(key)
                        # Only the names reach the caller, so the list held
                        # while feeds are collected stays small.
                        repos.append({"owner": {"login": key[0]}, "name": key[1]})
                        added += 1
                if not added and not fresh[0]:
                    raise ValueError(
                        f"{self.label} repeated a repository page; discovery stopped"
                    )
                # Continue to an empty page even if the server caps page size below 50.
        raise ValueError(f"{self.label} repository discovery exceeded 1000 pages")

    def ingest_all(self, db: Session) -> list[dict[str, Any]]:
        cfg = self.load_config(self._setting("config_path"))
        out: list[dict[str, Any]] = []
        feeds = list(cfg.get("feeds", []) or [])
        base = self._setting("base_url").rstrip("/")
        for section, field in (("organizations", "org"), ("users", "user")):
            for entry in cfg.get(section, []) or []:
                name = str(entry.get(field) or "").strip()
                try:
                    reader = RecordReader()
                    repos = self._discover_repositories(base, section, name, reader)
                    out.append(
                        {
                            "scope": section,
                            "account": name,
                            "discovered_repositories": len(repos),
                            "invalid_records": reader.invalid,
                        }
                    )
                    for repo in repos:
                        owner = repo["owner"]["login"]
                        feeds.append(
                            {
                                "url": f"{base}/{owner}/{repo['name']}.rss",
                                "label": entry.get("label") or None,
                            }
                        )
                except Exception as exc:
                    out.append(
                        {
                            "scope": section,
                            "account": name,
                            "error": collection_error(exc),
                        }
                    )
        seen_feeds = set()
        for f in feeds:
            url = f.get("url") or f.get("feed")
            if not url or url in seen_feeds:
                continue
            seen_feeds.add(url)
            try:
                out.append(
                    self.ingest_repo_feed(db, feed_url=url, label=f.get("label"))
                )
            except Exception as e:
                db.rollback()
                out.append({"feed": url, "error": collection_error(e)})
        return out or [
            {
                "skipped": True,
                "reason": f"No {self.label} inputs configured. Open Sources & evidence mapping, select this source and choose Add input. Choose User, Organisation or Feed, enter the account name or repository feed URL, and save.",
            }
        ]
