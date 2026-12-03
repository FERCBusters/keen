"""MCP and its OAuth endpoints, and each person's consent and connections.

The OAuth endpoints are the MCP SDK's handlers (app.api.mcp.server builds them
while MCP is enabled); they authenticate their own clients, codes and tokens,
so security/route_policy.py lists them as public. The MCP endpoint is
FastMCP's, which admits only a current access token. Each answers 404 while
MCP is off.
"""

from __future__ import annotations

from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from mosp.api.routing import Router
from mosp.core.valkey import get_valkey
from mosp.security.auth import require_authenticated
from mosp.security.client_ip import request_ip
from mosp.security.json_shape import decodes_within
from mosp.security.rate_limit import address_window_allow
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import FormData
from starlette.responses import Response

from app.api.mcp import runtime
from app.core.config import settings
from app.db.session import get_db
from app.security.mcp_tokens import CHAT_TRANSPORT, chat_request
from app.security.request_policy import MCP_JSON_VALUES
from app.services import mcp_oauth as service
from app.services.mcp_oauth import ConsentAnswer, ConsentLookup

router = Router()

# Per client address: (requests, window seconds). Clients behind one address,
# such as a hosted assistant's, share an allowance.
_ALLOWANCES = {
    "register": (30, 3600),
    "authorize": (120, 600),
    "token": (300, 60),
    "revoke": (60, 60),
}


def _allowed(request: Request, endpoint: str) -> tuple[bool, int]:
    limit, window = _ALLOWANCES[endpoint]
    return address_window_allow(
        get_valkey(),
        f"mcp-{endpoint}",
        request_ip(request),
        limit,
        window,
        fail_closed=True,
    )


async def _refused(request: Request, endpoint: str) -> Response | None:
    """The answer to a request past its address's allowance, or None."""
    if endpoint not in _ALLOWANCES:
        return None
    allowed, retry_after = await run_in_threadpool(_allowed, request, endpoint)
    if allowed:
        return None
    return JSONResponse(
        {
            "error": "temporarily_unavailable",
            "error_description": "Too many requests; retry later",
        },
        status_code=429,
        headers={"Retry-After": str(retry_after)},
    )


async def _oauth(request: Request, endpoint: str, *, counted: bool = False) -> Response:
    handler = runtime.handlers.get(endpoint)
    if handler is None:
        raise HTTPException(404, "Not Found")
    if not counted and (refused := await _refused(request, endpoint)):
        return refused
    return await handler(request)


@router.get(
    "/.well-known/oauth-protected-resource/api/v1/mcp",
    summary="Protected resource metadata for the MCP endpoint (RFC 9728)",
)
async def protected_resource_metadata(request: Request):
    return await _oauth(request, "resource")


@router.get(
    "/.well-known/oauth-authorization-server/api/v1/oauth",
    summary="Authorization server metadata (RFC 8414)",
)
async def authorization_server_metadata(request: Request):
    return await _oauth(request, "metadata")


@router.get("/v1/oauth/authorize", summary="OAuth authorization endpoint")
async def authorize(request: Request):
    return _with_issuer(await _oauth(request, "authorize"))


def _with_issuer(response: Response) -> Response:
    """Name Keen as the issuer (RFC 9207) on the MCP SDK's error redirects too,
    as a successful answer does, so a client can tell which server answered."""
    location = response.headers.get("location")
    if not location:
        return response
    parts = urlsplit(location)
    query = parse_qsl(parts.query, keep_blank_values=True)
    names = {name for name, _ in query}
    if "error" in names and "iss" not in names:
        query.append(("iss", service.issuer_url()))
        response.headers["location"] = urlunsplit(
            parts._replace(query=urlencode(query))
        )
    return response


@router.post("/v1/oauth/token", summary="OAuth token endpoint")
async def token(request: Request):
    return await _oauth(request, "token")


@router.post("/v1/oauth/register", summary="OAuth dynamic client registration")
async def register(request: Request):
    return await _oauth(request, "register")


@router.post("/v1/oauth/revoke", summary="OAuth token revocation")
async def revoke(request: Request):
    # The SDK's revocation form requires a client_secret field, which a public
    # client (RFC 7009 section 2.1) leaves out; it is read here as empty.
    # parse_form keeps the parsed form on the request for every later reader.
    # The allowance is counted before the form is read.
    if runtime.handlers.get("revoke") is None:
        raise HTTPException(404, "Not Found")
    if refused := await _refused(request, "revoke"):
        return refused
    form = await request.form()
    if "client_secret" not in form:
        request._form = FormData([*form.multi_items(), ("client_secret", "")])
    return await _oauth(request, "revoke", counted=True)


class _Delegated(Response):
    """Hand the request to another ASGI application: a POST body only once it
    has been read whole and counted, then replayed; other requests unread."""

    def __init__(self, app) -> None:
        self.app = app
        self.background = None

    async def __call__(self, scope, receive, send) -> None:
        marked = chat_request.set(scope.get(CHAT_TRANSPORT) is True)
        try:
            if scope.get("method") == "POST":
                body = await _body(receive)
                if body is None:  # The client left before sending it all.
                    return
                # Counted, not decoded: this runs before the bearer is checked.
                if not decodes_within(body, MCP_JSON_VALUES):
                    await JSONResponse(
                        {"detail": "Request body holds too many values"},
                        status_code=413,
                    )(scope, receive, send)
                    return
                receive = _replay(body, receive)
            await self.app(scope, receive, send)
        finally:
            chat_request.reset(marked)


async def _body(receive) -> bytes | None:
    """The request's body, or None when the client left before sending all of
    it, so a part is never passed on as the whole. Its size is already limited
    (request_policy)."""
    chunks = []
    while True:
        message = await receive()
        if message["type"] != "http.request":
            return None
        chunks.append(message.get("body", b""))
        if not message.get("more_body", False):
            break
    return b"".join(chunks)


def _replay(body: bytes, receive):
    """A receive channel that gives ``body`` first, then the request's own."""
    sent = False

    async def replayed():
        nonlocal sent
        if sent:
            return await receive()
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    return replayed


def _mcp_endpoint() -> Response:
    if runtime.mcp_app is None:
        raise HTTPException(404, "Not Found")
    return _Delegated(runtime.mcp_app)


# Streamable HTTP uses POST for client messages, GET for the server-to-client
# event stream and DELETE to end a session. Each must reach FastMCP's app: it
# checks the bearer on the methods it serves and refuses the others with 405,
# which an MCP client reads as "no event stream". Keen's browser middleware
# answers 401, which the client instead reads as an expired token and refreshes
# on every connection until a rotated refresh token is reused.
@router.post("/v1/mcp", summary="MCP Streamable HTTP endpoint (OAuth bearer token)")
async def mcp_endpoint():
    return _mcp_endpoint()


@router.get("/v1/mcp", summary="MCP Streamable HTTP event stream (OAuth bearer token)")
async def mcp_event_stream():
    return _mcp_endpoint()


@router.delete(
    "/v1/mcp", summary="MCP Streamable HTTP session end (OAuth bearer token)"
)
async def mcp_session_end():
    return _mcp_endpoint()


def _enabled() -> None:
    if not settings.mcp_enabled:
        raise HTTPException(404, "AI agent access is not enabled")


@router.post("/v1/me/mcp/consent/view")
def view_consent(
    payload: ConsentLookup,
    user=Depends(require_authenticated),
    db: Session = Depends(get_db),
):
    _enabled()
    return service.consent_view(db, secret=payload.request, user=user)


@router.post("/v1/me/mcp/consent")
def answer_consent(
    payload: ConsentAnswer,
    request: Request,
    user=Depends(require_authenticated),
    db: Session = Depends(get_db),
):
    _enabled()
    return service.answer_consent(
        db,
        secret=payload.request,
        user=user,
        approve=payload.approve,
        scopes=payload.scopes,
        ip=request_ip(request),
    )


@router.get("/v1/me/mcp")
def my_connections(user=Depends(require_authenticated), db: Session = Depends(get_db)):
    return service.grants_for(db, user=user)


@router.delete("/v1/me/mcp/grants/{grant_id}")
def revoke_connection(
    grant_id: str, user=Depends(require_authenticated), db: Session = Depends(get_db)
):
    return service.revoke_own_grant(db, user=user, grant_id=grant_id)
