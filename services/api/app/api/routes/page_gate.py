"""The checks nginx makes before it serves a page.

nginx asks one of these before serving each page of the application (an
``auth_request``) and writes the ``X-Keen-Shell`` header they return into the
page, so the page knows at once whether the navigation it kept from an earlier
page is still current (``app.services.shell``). They refuse as the
``/v1/auth/check`` and ``/v1/auth/check-admin`` checks do.
"""

from __future__ import annotations

from fastapi import Depends, HTTPException, Request, Response
from mosp.api.context import change_context
from mosp.api.routing import Router
from mosp.security.auth import ROLE_ADMIN, require_authenticated
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.services import shell

router = Router()

SHELL_HEADER = "X-Keen-Shell"


def _page(request: Request, db: Session) -> Response:
    response = Response(status_code=204)
    response.headers[SHELL_HEADER] = shell.navigation_version(
        context=change_context(request), db=db
    )
    return response


@router.get("/v1/auth/page")
def page(request: Request, db: Session = Depends(get_db)) -> Response:
    """204 for a signed-in account, with its navigation's version; else 401."""
    require_authenticated(request)
    return _page(request, db)


@router.get("/v1/auth/page-admin")
def admin_page(request: Request, db: Session = Depends(get_db)) -> Response:
    """As ``/v1/auth/page``, and 403 for an account that is not an administrator."""
    user = require_authenticated(request)
    if (user.effective_role or user.role) != ROLE_ADMIN:
        raise HTTPException(status_code=403, detail="Admin role required")
    return _page(request, db)
