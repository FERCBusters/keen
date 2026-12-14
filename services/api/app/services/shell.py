"""What every signed-in page needs before its own content: its shell.

A page draws its navigation from the account (``/v1/me``) and the framework
list (``/v1/frameworks``), fills its search shortcuts from the saved searches
and its bell from the unread counts. The shell answers all of them in one
request, each part from the same function, under the same checks, as the
request that answers it alone; those requests remain.

The navigation's version is a digest of exactly what the navigation is drawn
from. nginx writes it into each page it serves (``/v1/auth/page``), so a page
can draw a navigation it kept from an earlier page at once when, and only
when, nothing it was drawn from has changed since: a feature switched off, a
permission or group change, a framework enabled. The digest reaches only the
signed-in person, who can read what it is a digest of.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from mosp.security.auth import ROLE_ADMIN
from mosp.services.context import ChangeContext, signed_in_user
from mosp.services.features import state
from pydantic_core import to_jsonable_python
from sqlalchemy.orm import Session

from app.services import frameworks, inbox, me
from app.services import rule_suggestions as suggestions
from app.services.comments import threads as comments

# The bell's parts, by the path the page asks each of when it asks alone.
INBOX_SUMMARY = "/api/v1/me/inbox/summary"
COMMENTS_SUMMARY = "/api/v1/comments/summary"
RULE_SUGGESTIONS_SUMMARY = "/api/v1/admin/rule-suggestions/summary"


def navigation(*, context: ChangeContext, db: Session) -> dict[str, Any]:
    """What the navigation is drawn from: the account and the frameworks."""
    return {
        "me": me.me(context=context, db=db),
        "frameworks": frameworks.list_frameworks(db=db),
    }


def version(drawn_from: dict[str, Any]) -> str:
    """A digest of what a navigation is drawn from."""
    canonical = json.dumps(
        to_jsonable_python(drawn_from), sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode()).hexdigest()[:32]


def navigation_version(*, context: ChangeContext, db: Session) -> str:
    return version(navigation(context=context, db=db))


def shell(*, context: ChangeContext, db: Session) -> dict[str, Any]:
    """The page shell: navigation, its version, saved searches and the bell.

    The bell holds the counts this account may read, as their own requests
    give them: comments while that feature is on, and suggested rules for an
    administrator while evidence is on, as the page's bell asks for them.
    """
    user = signed_in_user(context)
    drawn_from = navigation(context=context, db=db)
    features = state(db)
    bell: dict[str, Any] = {INBOX_SUMMARY: inbox.inbox_summary(db=db, user=user)}
    if features.enabled("comments"):
        bell[COMMENTS_SUMMARY] = comments.unread_count(context=context, db=db)
    if (user.effective_role or user.role) == ROLE_ADMIN and features.enabled(
        "evidence"
    ):
        bell[RULE_SUGGESTIONS_SUMMARY] = suggestions.suggestion_summary(db=db)
    return {
        "version": version(drawn_from),
        **drawn_from,
        "saved_searches": me.list_my_saved_searches(context=context, db=db),
        "bell": bell,
    }
