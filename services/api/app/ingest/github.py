from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlparse, urlsplit, urlunsplit

import httpx2 as httpx
from mosp.core.datetime_utils import (
    iso_or_none,
    parse_iso_datetime_or_none,
    to_utc_naive,
    utc_now_naive,
)
from mosp.security.errors import collection_error
from mosp.security.json_shape import decode_json
from mosp.security.redaction import redact_url
from mosp.security.regex import scan_pattern
from mosp.security.xml import parse_untrusted_xml
from sqlalchemy.orm import Session

from app.db.models import IngestionCursor
from app.ingest.common import RecordReader, fingerprint, store_event_with_artifact
from app.ingest.connections import connection_runs, load_document, namespace, settings
from app.ingest.event_api import member
from app.ingest.http import client as ingestion_client
from app.ingest.http import require_within, retained_listing, within
from app.ingest.links import commit_id, record_number, upstream_page
from app.ingest.registry import HTTP_QUEUE, Source, register
from app.services.ingestion_pause import pausable


def load_github_config(path: str) -> dict[str, Any]:
    return load_document("github", path)


def _client() -> httpx.Client:
    # GitHub recommends specifying an explicit API version header.
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if settings.github_token:
        headers["Authorization"] = f"Bearer {settings.github_token}"
    return ingestion_client(
        base_url=settings.github_base_url.rstrip("/"),
        headers=headers,
        timeout=30.0,
        verify=True,
    )


def _basic_auth() -> tuple[str, str] | None:
    """Return (username, token) for Basic Auth when configured.

    GitHub returns some legacy resources (notably private Atom feeds) only via Basic Auth.
    """

    if settings.github_username and settings.github_token:
        return (settings.github_username, settings.github_token)
    return None


def _parse_iso_ts(value: str | None) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    v = value.strip()
    # Common GitHub forms: 2026-01-07T00:09:08Z or with offset
    return parse_iso_datetime_or_none(v)


_EPOCH = datetime(1970, 1, 1)


def _audit_ts(entry: dict[str, Any]) -> datetime | None:
    """Return when an audit log entry happened, as naive UTC.

    GitHub reports audit log times as Unix epoch milliseconds; ISO 8601 text
    is accepted as well.
    """
    value = entry.get("@timestamp")
    if value is None:
        value = entry.get("created_at")
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            return _EPOCH + timedelta(milliseconds=value)
        except (OverflowError, ValueError):
            return None
    return _parse_iso_ts(value)


def _within_api(url: str) -> bool:
    """Return whether a URL GitHub returned lies within the configured API.

    Pagination links are followed with Keen's token, so they must stay on the
    API origin and under its base path.
    """
    return within(url, settings.github_base_url)


def _web_root() -> str:
    """GitHub's web address for the configured API.

    The public API's is github.com, a GHE.com tenant's is its own host
    without ``api.``, and an Enterprise Server's is the root its ``/api/v3``
    path sits under.
    """
    endpoint = settings.github_base_url.rstrip("/")
    parts = urlsplit(endpoint)
    host = parts.hostname or ""
    if (
        parts.path == ""
        and parts.netloc.startswith("api.")
        and (host == "api.github.com" or host.endswith(".ghe.com"))
    ):
        return urlunsplit((parts.scheme, parts.netloc[len("api.") :], "", "", ""))
    return endpoint.removesuffix("/api/v3")


# What GitHub allows in a repository's full name, a login and an audit action.
# Logins and organisation names may hold underscores on Enterprise (managed
# users' shortcodes); a repository's name is never "." or "..".
_REPO_NAME = scan_pattern(
    r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}/(?!\.\.?$)[A-Za-z0-9_.-]{1,100}"
)
_LOGIN = scan_pattern(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}(?:\[bot\])?")
_AUDIT_ACTION = scan_pattern(r"[A-Za-z0-9_]{1,64}(?:\.[A-Za-z0-9_]{1,64}){0,4}")


def _event_link(e: dict[str, Any], repo: str | None) -> str | None:
    """The page on GitHub that shows an Events API event: its pull request,
    issue, comment, review, push, release, branch or wiki page, and the
    repository's own page for an event without one.

    GitHub trims these payloads, leaving numbers and identifiers but not
    always the web addresses, so each link is built from the repository's
    name and the identifiers the event holds.
    """
    if not isinstance(repo, str) or not _REPO_NAME.fullmatch(repo):
        return None
    root = _web_root()
    payload = member(e, "payload")
    kind = e.get("type")

    def page(*path: str | int, fragment: str = "") -> str | None:
        return upstream_page(root, repo, *path, fragment=fragment)

    if kind == "PushEvent":
        head = commit_id(payload.get("head"))
        before = commit_id(payload.get("before"))
        if head and before:
            return page("compare", f"{before}...{head}")
        if head:
            return page("commit", head)
    elif kind in (
        "PullRequestEvent",
        "PullRequestReviewEvent",
        "PullRequestReviewCommentEvent",
    ):
        number = record_number(payload.get("number")) or record_number(
            member(payload, "pull_request").get("number")
        )
        review = record_number(member(payload, "review").get("id"))
        comment = record_number(member(payload, "comment").get("id"))
        if number and kind == "PullRequestReviewEvent" and review:
            return page("pull", number, fragment=f"pullrequestreview-{review}")
        if number and kind == "PullRequestReviewCommentEvent" and comment:
            return page("pull", number, fragment=f"discussion_r{comment}")
        if number:
            return page("pull", number)
    elif kind in ("IssuesEvent", "IssueCommentEvent"):
        number = record_number(member(payload, "issue").get("number"))
        comment = record_number(member(payload, "comment").get("id"))
        if number and kind == "IssueCommentEvent" and comment:
            return page("issues", number, fragment=f"issuecomment-{comment}")
        if number:
            return page("issues", number)
    elif kind == "CommitCommentEvent":
        remark = member(payload, "comment")
        sha = commit_id(remark.get("commit_id"))
        number = record_number(remark.get("id"))
        if sha:
            return page(
                "commit", sha, fragment=f"commitcomment-{number}" if number else ""
            )
    elif kind == "ReleaseEvent":
        tag = member(payload, "release").get("tag_name")
        if isinstance(tag, str) and tag:
            return page("releases", "tag", tag)
    elif kind == "CreateEvent":
        ref = payload.get("ref")
        if payload.get("ref_type") in ("branch", "tag") and isinstance(ref, str):
            return page("tree", ref)
    elif kind == "DiscussionEvent":
        number = record_number(member(payload, "discussion").get("number"))
        if number:
            return page("discussions", number)
    elif kind == "GollumEvent":
        pages = payload.get("pages")
        first = pages[0] if isinstance(pages, list) and pages else None
        name = first.get("page_name") if isinstance(first, dict) else None
        if isinstance(name, str) and name:
            return page("wiki", name)
    elif kind == "ForkEvent":
        fork = member(payload, "forkee").get("full_name")
        if isinstance(fork, str) and _REPO_NAME.fullmatch(fork):
            return upstream_page(root, fork)
    return page()


def _audit_link(org: str, entry: dict[str, Any], ts: datetime) -> str | None:
    """The organisation's audit log on GitHub, searched for the entry's
    action, actor and repository on the day it happened.

    GitHub has no page for one audit log entry, so this search is the
    closest view of it.
    """
    terms = []
    for qualifier, value, pattern in (
        ("action", entry.get("action"), _AUDIT_ACTION),
        ("actor", entry.get("actor"), _LOGIN),
        ("repo", entry.get("repo"), _REPO_NAME),
    ):
        if isinstance(value, str) and pattern.fullmatch(value):
            terms.append(f"{qualifier}:{value}")
    terms.append(f"created:{ts.date().isoformat()}")
    return upstream_page(
        _web_root(),
        "organizations",
        org,
        "settings",
        "audit-log",
        query={"q": " ".join(terms)},
    )


def _fetch_pages(
    c: httpx.Client, path: str, *, per_page: int = 100, max_pages: int = 3
) -> list[dict[str, Any]]:
    """Fetch up to `max_pages` pages from a GitHub REST endpoint.

    The pages are kept until all have arrived, so together they stay within
    one listing allowance."""

    items: list[dict[str, Any]] = []
    with retained_listing():
        for page in range(1, max_pages + 1):
            r = c.get(path, params={"per_page": str(per_page), "page": str(page)})
            r.raise_for_status()
            batch = decode_json(r.content) or []
            if not isinstance(batch, list) or not batch:
                break
            if len(batch) > per_page:
                raise ValueError("GitHub returned more items than a page holds")
            items.extend(item for item in batch if isinstance(item, dict))
            # GitHub returns up to 100 per page; stop early if we received less.
            if len(batch) < per_page:
                break
    return items


def _event_external_id(
    cursor_name: str, e: dict[str, Any], payload_bytes: bytes
) -> str:
    # Prefer GitHub's native event id so the same event de-dupes across
    # /orgs/{org}/events and /repos/{owner}/{repo}/events.
    eid = e.get("id")
    if isinstance(eid, str) and eid.strip():
        return eid.strip()
    return fingerprint([cursor_name, str(e.get("type") or "")], payload_bytes)


def _summarize_event(e: dict[str, Any], *, fallback_repo: str | None = None) -> str:
    etype = (e.get("type") or "").strip() or "Event"
    actor = ((e.get("actor") or {}).get("login") or "").strip()
    repo = ((e.get("repo") or {}).get("name") or fallback_repo or "").strip()
    payload = e.get("payload") or {}

    if etype == "PushEvent":
        size = payload.get("size")
        ref = payload.get("ref") or ""
        branch = (ref.split("/")[-1] if ref else "").strip()
        bits = ["GitHub push"]
        if size is not None:
            bits.append(f"{size} commit(s)")
        if repo:
            bits.append(f"to {repo}")
        if branch:
            bits.append(f"({branch})")
        if actor:
            bits.append(f"by {actor}")
        return " ".join(bits)

    if etype == "PullRequestEvent":
        action = payload.get("action") or "updated"
        pr = payload.get("pull_request") or {}
        num = payload.get("number") or pr.get("number")
        title = (pr.get("title") or "").strip()
        bits = [f"GitHub PR {action}"]
        if repo and num is not None:
            bits.append(f"{repo}#{num}")
        elif repo:
            bits.append(repo)
        if title:
            bits.append(f'"{title}"')
        if actor:
            bits.append(f"by {actor}")
        return " ".join(bits)

    if etype in ("IssuesEvent", "IssueCommentEvent"):
        action = payload.get("action") or "updated"
        issue = payload.get("issue") or {}
        num = issue.get("number")
        title = (issue.get("title") or "").strip()
        if etype == "IssueCommentEvent":
            bits = [f"GitHub comment {action}"]
        else:
            bits = [f"GitHub issue {action}"]
        if repo and num is not None:
            bits.append(f"{repo}#{num}")
        elif repo:
            bits.append(repo)
        if title:
            bits.append(f'"{title}"')
        if actor:
            bits.append(f"by {actor}")
        return " ".join(bits)

    if etype == "ReleaseEvent":
        action = payload.get("action") or "published"
        rel = payload.get("release") or {}
        tag = (rel.get("tag_name") or "").strip()
        name = (rel.get("name") or "").strip()
        bits = [f"GitHub release {action}"]
        if repo:
            bits.append(repo)
        if tag:
            bits.append(tag)
        if name and name != tag:
            bits.append(f'"{name}"')
        if actor:
            bits.append(f"by {actor}")
        return " ".join(bits)

    if etype == "DeleteEvent":
        ref = str(payload.get("ref") or "").strip()
        ref_type = str(payload.get("ref_type") or "reference").strip()
        bits = [f"GitHub {ref_type} deletion"]
        if repo:
            bits.append(repo)
        if ref:
            bits.append(ref)
        if actor:
            bits.append(f"by {actor}")
        return " ".join(bits)

    # Generic fallback
    bits = [f"GitHub {etype}"]
    if repo:
        bits.append(repo)
    if actor:
        bits.append(f"by {actor}")
    return " ".join(bits)


def ingest_github_repo(
    db: Session,
    owner: str,
    repo: str,
    label: str | None = None,
    collecting_org: str | None = None,
) -> dict[str, Any]:
    cursor_name = namespace(f"github:{owner}/{repo}")
    cur = (
        db.query(IngestionCursor)
        .filter(IngestionCursor.name == cursor_name)
        .one_or_none()
    )
    if cur is None:
        cur = IngestionCursor(name=cursor_name, last_ts=None, meta={})
        db.add(cur)
        db.flush()
    else:
        # A cursor this run creates stays uncommitted until its events are stored.
        db.commit()  # No database transaction spans the remote wait.

    with _client() as c:
        events = _fetch_pages(
            c, f"/repos/{owner}/{repo}/events", per_page=100, max_pages=3
        )

    created = 0
    cursor_last = to_utc_naive(cur.last_ts) if cur.last_ts else None
    newest_ts = cursor_last

    def read(e):
        # created_at is ISO string
        created_at = e.get("created_at")
        if not created_at:
            return None
        ts = _parse_iso_ts(created_at)
        if not ts:
            return None
        # Use < (not <=) to avoid edge misses when multiple events share the
        # same timestamp; de-dupe handles repeats safely.
        if cursor_last and ts < cursor_last:
            return None

        etype = e.get("type") or None
        actor = (e.get("actor") or {}).get("login")
        action = etype
        outcome = "info"
        summary = _summarize_event(e, fallback_repo=f"{owner}/{repo}")
        if label:
            summary = f"[{label}] {summary}"

        payload_bytes = json.dumps(e, sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )
        ext_id = _event_external_id(cursor_name, e, payload_bytes)

        key = f"github/repo-events/{owner}/{repo}/{ts.date().isoformat()}/{ext_id}.json"
        return dict(
            timestamp=ts,
            source="github",
            system=label or f"{owner}/{repo}",
            actor=actor,
            action=action,
            outcome=outcome,
            severity=3,
            summary=summary,
            raw_pointer={
                "github": {
                    "endpoint": "repo_events",
                    "owner": owner,
                    "repo": repo,
                    **({"org": collecting_org} if collecting_org else {}),
                    "id": e.get("id"),
                    "type": etype,
                    "created_at": e.get("created_at"),
                    "url": _event_link(e, f"{owner}/{repo}"),
                }
            },
            normalized_payload={"github_event": e},
            external_id=ext_id,
            artifact_kind="github_event",
            artifact_bytes=payload_bytes,
            artifact_content_type="application/json",
            artifact_key=key,
            captured_by="keen:github",
        )

    reader = RecordReader()
    # GitHub returns newest-first; process oldest-first for cursor stability
    for event in reader.each(reversed(events), read):
        res = store_event_with_artifact(db, **event)
        if not res.get("deduped"):
            created += 1

        if (newest_ts is None) or (event["timestamp"] > newest_ts):
            newest_ts = event["timestamp"]

    # advance cursor
    cur.last_ts = newest_ts or cur.last_ts
    cur.updated_at = utc_now_naive()
    db.add(cur)
    db.commit()

    return {
        "repo": f"{owner}/{repo}",
        "created_events": created,
        "invalid_records": reader.invalid,
        "cursor_last_ts": iso_or_none(cur.last_ts),
    }


def _detect_username(c: httpx.Client) -> str | None:
    """Best-effort detect the authenticated user login."""
    try:
        r = c.get("/user")
        r.raise_for_status()
        login = (decode_json(r.content) or {}).get("login")
        if isinstance(login, str) and login.strip():
            return login.strip()
    except Exception:
        return None
    return None


def ingest_github_org_events(
    db: Session,
    org: str,
    *,
    label: str | None = None,
    mode: str = "auto",
    per_page: int = 100,
    max_pages: int = 3,
) -> dict[str, Any]:
    """Ingest GitHub org-scoped events.

    Supports two endpoints:
      - /orgs/{org}/events (public org events)
      - /users/{username}/events/orgs/{org} (authenticated user's org dashboard)
    """

    cursor_name = namespace(f"github:org-events:{org}:{mode}")
    cur = (
        db.query(IngestionCursor)
        .filter(IngestionCursor.name == cursor_name)
        .one_or_none()
    )
    if cur is None:
        cur = IngestionCursor(
            name=cursor_name, last_ts=None, meta={"org": org, "mode": mode}
        )
        db.add(cur)
        db.flush()
    else:
        # A cursor this run creates stays uncommitted until its events are stored.
        db.commit()  # No database transaction spans the remote wait.

    with _client() as c:
        endpoint_path: str
        chosen_mode = mode

        if mode == "user" or (
            mode == "auto" and (settings.github_username or settings.github_token)
        ):
            username = settings.github_username or _detect_username(c)
            if username:
                endpoint_path = f"/users/{username}/events/orgs/{org}"
                chosen_mode = "user"
            else:
                endpoint_path = f"/orgs/{org}/events"
                chosen_mode = "org"
        else:
            endpoint_path = f"/orgs/{org}/events"
            chosen_mode = "org"

        events = _fetch_pages(c, endpoint_path, per_page=per_page, max_pages=max_pages)

    created = 0
    cursor_last = to_utc_naive(cur.last_ts) if cur.last_ts else None
    newest_ts = cursor_last

    def read(e):
        ts = _parse_iso_ts(e.get("created_at"))
        if not ts:
            return None
        if cursor_last and ts < cursor_last:
            return None

        repo = ((e.get("repo") or {}).get("name") or "").strip() or None
        actor = (e.get("actor") or {}).get("login")
        etype = e.get("type") or None

        summary = _summarize_event(e, fallback_repo=repo)
        if label:
            summary = f"[{label}] {summary}"

        payload_bytes = json.dumps(e, sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )
        ext_id = _event_external_id(cursor_name, e, payload_bytes)
        key = f"github/org-events/{org}/{ts.date().isoformat()}/{ext_id}.json"

        return dict(
            timestamp=ts,
            source="github",
            system=repo or (label or f"org:{org}"),
            actor=actor,
            action=etype,
            outcome="info",
            severity=3,
            summary=summary,
            raw_pointer={
                "github": {
                    "endpoint": "org_events",
                    "mode": chosen_mode,
                    "org": org,
                    "repo": repo,
                    "id": e.get("id"),
                    "type": etype,
                    "created_at": e.get("created_at"),
                    "url": _event_link(e, repo),
                }
            },
            normalized_payload={"github_event": e},
            external_id=ext_id,
            artifact_kind="github_event",
            artifact_bytes=payload_bytes,
            artifact_content_type="application/json",
            artifact_key=key,
            captured_by="keen:github",
        )

    reader = RecordReader()
    for event in reader.each(reversed(events), read):
        res = store_event_with_artifact(db, **event)
        if not res.get("deduped"):
            created += 1

        if (newest_ts is None) or (event["timestamp"] > newest_ts):
            newest_ts = event["timestamp"]

    cur.last_ts = newest_ts or cur.last_ts
    cur.meta = {**(cur.meta or {}), "mode": chosen_mode}
    cur.updated_at = utc_now_naive()
    db.add(cur)
    db.commit()

    return {
        "org": org,
        "mode": chosen_mode,
        "created_events": created,
        "invalid_records": reader.invalid,
        "events_seen": len(events),
        "cursor_last_ts": iso_or_none(cur.last_ts),
    }


def _list_org_repos(
    c: httpx.Client,
    org: str,
    *,
    per_page: int = 100,
    max_pages: int = 20,
    exclude_archived: bool = True,
    exclude_forks: bool = True,
) -> list[dict[str, Any]]:
    """The organisation's repositories, as their ``full_name`` only.

    Each page is reduced to the name the caller uses before the next is read,
    so the list held while each repository is collected stays small however
    large the upstream's repository records are; a page holds at most the
    items requested, and the listing at most ``max_pages`` pages."""
    repos: list[dict[str, Any]] = []
    for page in range(1, max_pages + 1):
        r = c.get(
            f"/orgs/{org}/repos",
            params={
                "per_page": str(per_page),
                "page": str(page),
                "type": "all",
                "sort": "updated",
                "direction": "desc",
            },
        )
        r.raise_for_status()
        batch = decode_json(r.content) or []
        if not isinstance(batch, list) or not batch:
            break
        if len(batch) > per_page:
            raise ValueError("GitHub returned more items than a page holds")
        for repo in batch:
            if not isinstance(repo, dict):
                continue
            if exclude_archived and repo.get("archived") is True:
                continue
            if exclude_forks and repo.get("fork") is True:
                continue
            full = repo.get("full_name")
            if isinstance(full, str) and 0 < len(full) <= 256:
                repos.append({"full_name": full})
        if len(batch) < per_page:
            break
    return repos


def ingest_github_org_repo_events(
    db: Session,
    org: str,
    *,
    label: str | None = None,
    repo_limit: int | None = None,
    exclude_archived: bool = True,
    exclude_forks: bool = True,
) -> dict[str, Any]:
    """Enumerate org repos then ingest /repos/{owner}/{repo}/events for each."""

    with _client() as c:
        repos = _list_org_repos(
            c,
            org,
            exclude_archived=exclude_archived,
            exclude_forks=exclude_forks,
        )

    if repo_limit and repo_limit > 0:
        repos = repos[:repo_limit]

    created_total = 0
    per_repo: list[dict[str, Any]] = []
    for r in repos:
        full = (r.get("full_name") or "").strip()  # owner/repo
        if not full or "/" not in full:
            continue
        owner, repo = full.split("/", 1)
        try:
            res = ingest_github_repo(db, owner, repo, label=label, collecting_org=org)
            created_total += int(res.get("created_events") or 0)
            per_repo.append(res)
        except Exception as e:
            db.rollback()
            per_repo.append({"repo": full, "error": collection_error(e)})

    return {
        "org": org,
        "repo_count": len(repos),
        "created_events": created_total,
        "per_repo": per_repo,
    }


AUDIT_LOG_MAX_PAGES = 10


def ingest_github_org_auditlog(
    db: Session,
    org: str,
    label: str | None = None,
    lookback_days: int = 7,
    per_page: int = 100,
    max_pages: int = AUDIT_LOG_MAX_PAGES,
) -> dict[str, Any]:
    """Ingest GitHub *organization* audit log entries.

    This avoids enumerating every repo. It requires an org owner token with the
    `read:audit_log` scope. Each run asks for entries from the cursor's second
    onwards, oldest first, and follows GitHub's pagination links for up to
    `max_pages` pages. The cursor advances after every page, so a busy period
    continues on the next run.
    """

    cursor_name = namespace(f"github:audit:{org}")
    cur = (
        db.query(IngestionCursor)
        .filter(IngestionCursor.name == cursor_name)
        .one_or_none()
    )
    # A cursor this run creates stays uncommitted until its first page is stored.
    new_cursor = cur is None
    if cur is None:
        cur = IngestionCursor(name=cursor_name, last_ts=None, meta={})
        db.add(cur)
        db.flush()

    now = utc_now_naive()
    since = (
        to_utc_naive(cur.last_ts)
        if cur.last_ts
        else (now - timedelta(days=lookback_days))
    )

    # The audit log search accepts a time to the second; +00:00 marks it as UTC.
    phrase = f"created:>={since.replace(microsecond=0).isoformat()}+00:00"

    created = 0
    seen = 0
    pages = 0
    reader = RecordReader()
    cursor_last = to_utc_naive(cur.last_ts) if cur.last_ts else None
    newest_ts = cursor_last
    if not new_cursor:
        db.commit()  # No database transaction spans the remote wait.

    with _client() as c:
        url: str | None = f"/orgs/{org}/audit-log"
        params: dict[str, str] | None = {
            "per_page": str(per_page),
            "include": "all",
            "order": "asc",
            "phrase": phrase,
        }
        while url and pages < max_pages:
            r = c.get(url, params=params)
            r.raise_for_status()
            pages += 1
            entries = decode_json(r.content) or []
            if not isinstance(entries, list):
                raise ValueError("GitHub audit log response is not a list")

            def read(e):
                nonlocal seen
                if not isinstance(e, dict):
                    return None
                ts = _audit_ts(e)
                if not ts:
                    return None
                seen += 1
                # Entries at the cursor's instant are fetched again; the
                # external ID de-duplicates the ones already stored.
                if cursor_last and ts < cursor_last:
                    return None

                actor = e.get("actor") or e.get("user")
                action = e.get("action") or "audit"
                entry_id = e.get("_document_id") or e.get("_id") or e.get("id")
                # Give the summary a bit of meaning without being overly specific.
                repo = e.get("repo") or e.get("repository")
                target = e.get("target") or e.get("user") or e.get("actor")
                parts = [f"github org {org}", action]
                if repo:
                    parts.append(f"repo={repo}")
                if target and target != actor:
                    parts.append(f"target={target}")
                if actor:
                    parts.append(f"by {actor}")
                summary = " ".join(parts)
                if label:
                    summary = f"[{label}] {summary}"

                payload_bytes = json.dumps(
                    e, sort_keys=True, separators=(",", ":")
                ).encode("utf-8")
                ext_id = fingerprint(
                    [cursor_name, str(entry_id or ""), str(action)],
                    payload_bytes,
                )
                key = f"github/audit/{org}/{ts.date().isoformat()}/{ext_id}.json"

                return dict(
                    timestamp=ts,
                    source="github",
                    system=label or f"org:{org}",
                    actor=actor,
                    action=str(action),
                    outcome="info",
                    severity=3,
                    summary=summary,
                    raw_pointer={
                        "github": {
                            "org": org,
                            "audit": True,
                            "action": action,
                            "id": entry_id,
                            "url": _audit_link(org, e, ts),
                        }
                    },
                    normalized_payload={"audit": e},
                    external_id=ext_id,
                    artifact_kind="github_audit",
                    artifact_bytes=payload_bytes,
                    artifact_content_type="application/json",
                    artifact_key=key,
                    captured_by="keen:github",
                )

            for event in reader.each(entries, read):
                res = store_event_with_artifact(db, **event)
                if not res.get("deduped"):
                    created += 1

                if (newest_ts is None) or (event["timestamp"] > newest_ts):
                    newest_ts = event["timestamp"]

            # Keep each completed page, so a later failure loses nothing.
            cur.last_ts = newest_ts or cur.last_ts
            cur.updated_at = utc_now_naive()
            db.add(cur)
            db.commit()

            url = (r.links.get("next") or {}).get("url") if entries else None
            params = None
            if url and not _within_api(url):
                raise ValueError("GitHub returned a pagination link outside its API")

    return {
        "org": org,
        "created_events": created,
        "entries_seen": seen,
        "invalid_records": reader.invalid,
        "pages": pages,
        "more": bool(url),
        "cursor_last_ts": iso_or_none(cur.last_ts),
    }


def ingest_github_atom_feed(
    db: Session,
    feed_url: str,
    label: str | None = None,
    lookback_days: int = 30,
    max_entries: int = 200,
) -> dict[str, Any]:
    """Ingest an Atom feed (e.g. org dashboard feed).

    Note: private GitHub feeds require Basic Auth.
    """

    if _basic_auth():
        # Feeds live on GitHub's web address, never on its API's.
        require_within(feed_url, _web_root())
    # Normalize the cursor name based on the URL path.
    u = urlparse(feed_url)
    cursor_name = namespace(f"github:feed:{u.netloc}{u.path}")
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

    auth = _basic_auth()
    if not new_cursor:
        db.commit()  # No database transaction spans the remote wait.
    with ingestion_client(
        timeout=30.0, follow_redirects=False, verify=True, auth=auth
    ) as c:
        r = c.get(feed_url, headers={"Accept": "application/atom+xml"})
        r.raise_for_status()
        xml = r.text

    root = parse_untrusted_xml(xml)
    ns = {"a": "http://www.w3.org/2005/Atom"}
    entries = root.findall("a:entry", ns)[:max_entries]

    created = 0
    cursor_last = to_utc_naive(cur.last_ts) if cur.last_ts else None
    newest_ts = cursor_last
    newest_in_feed: datetime | None = None

    def _etype_from_eid(eid: str | None) -> str | None:
        """Extract a stable event type from a GitHub Atom entry id.

        Examples:
          tag:github.com,2008:push/7265684130      -> push
          tag:github.com,2008:pr_created/5606866010 -> pr_created
        """
        if not eid:
            return None
        return eid.split(":")[-1].split("/")[0].strip() or None

    def _repo_from_link(href: str | None) -> str | None:
        if not href:
            return None
        try:
            parts = urlparse(href).path.strip("/").split("/")
        except ValueError:
            return None
        if len(parts) >= 2 and parts[0] and parts[1]:
            return f"{parts[0]}/{parts[1]}"
        return None

    def read(entry):
        nonlocal newest_in_feed
        updated = entry.findtext("a:updated", default=None, namespaces=ns)
        ts = _parse_iso_ts(updated)
        if not ts:
            return None

        if (newest_in_feed is None) or (ts > newest_in_feed):
            newest_in_feed = ts

        if ts < since:
            return None
        if cursor_last and ts <= cursor_last:
            return None

        title = (entry.findtext("a:title", default="", namespaces=ns) or "").strip()
        link = None
        for link_el in entry.findall("a:link", ns):
            href = link_el.attrib.get("href")
            if href:
                link = href
                break
        author = (
            entry.findtext("a:author/a:name", default=None, namespaces=ns) or ""
        ).strip() or None
        eid = (entry.findtext("a:id", default="", namespaces=ns) or "").strip()

        etype = _etype_from_eid(eid)
        repo = _repo_from_link(link)

        summary = f"github feed: {title}" if title else "github feed entry"
        if label:
            summary = f"[{label}] {summary}"

        norm = {
            "id": eid,
            "title": title,
            "updated": updated,
            "author": author,
            "link": link,
            "event_type": etype,
            "repo": repo,
            "feed_url": feed_url,
        }
        payload_bytes = json.dumps(norm, sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )
        ext_id = fingerprint([cursor_name, eid or title], payload_bytes)
        key = f"github/feeds/{ts.date().isoformat()}/{ext_id}.json"

        return dict(
            timestamp=ts,
            source="github",
            system=repo or (label or "feed"),
            actor=author,
            action=etype or "feed_entry",
            outcome="info",
            severity=2,
            summary=summary,
            raw_pointer={
                "github": {
                    "feed": feed_url,
                    "label": label,
                    "id": eid,
                    "link": link,
                    "event_type": etype,
                    "repo": repo,
                }
            },
            normalized_payload={"feed": norm},
            external_id=ext_id,
            artifact_kind="github_feed",
            artifact_bytes=payload_bytes,
            artifact_content_type="application/json",
            artifact_key=key,
            captured_by="keen:github",
        )

    reader = RecordReader()
    # Atom feeds are usually newest-first.
    for event in reader.each(reversed(entries), read):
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
        "entries_seen": len(entries),
        "newest_in_feed_ts": iso_or_none(newest_in_feed),
    }


@pausable("github")
@connection_runs("github")
def ingest_github_all(db: Session) -> list[dict[str, Any]]:
    cfg = load_github_config(settings.github_config_path)
    out = []

    # --- Org-level ingestion ---
    # Supports:
    #   - org events API
    #   - per-repo events API (enumerate repos in org)
    #   - (optional) org audit log (requires `read:audit_log` scope)
    for o in cfg.get("organizations", []) or cfg.get("orgs", []) or []:
        org = o.get("org") or o.get("name") or o.get("owner")
        if not org:
            continue

        include_raw = (o.get("include") or "events").lower()
        # split on commas / pluses / spaces
        include_parts = {
            p.strip()
            for p in include_raw.replace("+", ",").replace(" ", ",").split(",")
            if p.strip()
        }
        if "all" in include_parts:
            include_parts |= {"events", "repo_events"}

        label = o.get("label")
        mode = (o.get("org_events_mode") or o.get("mode") or "auto").lower()
        repo_limit = o.get("repo_limit")
        exclude_archived = bool(o.get("exclude_archived", True))
        exclude_forks = bool(o.get("exclude_forks", True))

        # 1) Org events
        if include_parts & {"events", "org_events", "org-events"}:
            try:
                out.append(
                    ingest_github_org_events(db, org=org, label=label, mode=mode)
                )
            except Exception as e:
                db.rollback()
                out.append(
                    {"org": org, "error": collection_error(e), "stage": "org_events"}
                )

        # 2) Per-repo events (enumerate repos in org)
        if include_parts & {"repo_events", "repos", "repo-events", "repo"}:
            try:
                out.append(
                    ingest_github_org_repo_events(
                        db,
                        org=org,
                        label=label,
                        repo_limit=repo_limit,
                        exclude_archived=exclude_archived,
                        exclude_forks=exclude_forks,
                    )
                )
            except Exception as e:
                db.rollback()
                out.append(
                    {"org": org, "error": collection_error(e), "stage": "repo_events"}
                )

        # 3) Optional: audit log (Enterprise / org owner token with read:audit_log)
        if include_parts & {"audit", "audit_log", "audit-log"}:
            try:
                out.append(ingest_github_org_auditlog(db, org=org, label=label))
            except Exception as e:
                db.rollback()
                out.append(
                    {"org": org, "error": collection_error(e), "stage": "audit_log"}
                )

    # --- Optional: Atom feeds ---
    for f in cfg.get("feeds", []) or []:
        url = f.get("url")
        if not url:
            continue
        try:
            out.append(ingest_github_atom_feed(db, feed_url=url, label=f.get("label")))
        except Exception as e:
            db.rollback()
            out.append({"feed": url, "error": collection_error(e)})

    # --- Repository-level ingestion for individually listed repositories ---
    for r in cfg.get("repos", []) or []:
        try:
            out.append(ingest_github_repo(db, r["owner"], r["repo"], r.get("label")))
        except Exception as e:
            db.rollback()
            out.append(
                {
                    "repo": f"{r.get('owner')}/{r.get('repo')}",
                    "error": collection_error(e),
                }
            )
    return out


register(
    Source(
        name="github",
        module=__name__,
        queue=HTTP_QUEUE,
        schedule=6600.0,
        config_setting="github_config_path",
        public_fields=("base_url", "username"),
        secret_fields=("token",),
        input_sections=("organizations", "orgs", "repos", "feeds"),
        section="organizations",
        id_field="org",
        definition_sections=("organizations", "repos", "feeds"),
        key_field="org",
    )
)
