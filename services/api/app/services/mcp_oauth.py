"""AI agent (MCP) clients, consent, grants and tokens.

The OAuth protocol is the MCP SDK's (app.api.mcp adapts it); this module keeps
its records. A person approves a client's request on Keen's consent page,
which creates a grant of the scopes they tick: read scopes, and change scopes
while KEEN_MCP_WRITE_ENABLED is set. The client then holds a one-hour access
token and a refresh token that rotates on every use. Presenting a used code
again revokes the grant, since only a copy could do that, and so does
presenting a used refresh token once its grace period has passed. Within that
period the client is taken to be asking twice, from requests it sent together
or because an answer was lost, and is given the same tokens again.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Annotated
from urllib.parse import urlencode, urlsplit, urlunsplit

from mosp.core.datetime_utils import utc_now_naive
from mosp.security.auth import ROLE_NORMAL
from mosp.security.encoding import digest
from mosp.security.permissions import get_effective_permission_codes
from mosp.services.errors import DomainError
from mosp.services.security_notifications import enqueue as notify
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.models import (
    McpAuthorizationCode,
    McpClient,
    McpConsentRequest,
    McpGrant,
    McpToken,
    User,
)
from app.security.mcp_tokens import (
    ACCESS_PREFIX,
    ACCESS_TOKEN_SECONDS,
    ADMIN_SCOPES,
    AUTHORIZATION_CODE_SECONDS,
    CHAT_CLIENT_ID,
    CHAT_TOKEN_SECONDS,
    CODE_PREFIX,
    CONSENT_PREFIX,
    CONSENT_REQUEST_SECONDS,
    GRANT_SECONDS,
    REFRESH_GRACE_SECONDS,
    REFRESH_PREFIX,
    REFRESH_TOKEN_SECONDS,
    SCOPES,
    WRITE_SCOPES,
    chat_request,
    grantable_scopes,
    granted_scopes,
    new_secret,
    redirect_allowed,
    successor,
    well_formed,
    with_read_scopes,
)
from app.security.permissions import can_chat
from app.services import client_names

# A registration nobody approved within a day is removed.
UNUSED_CLIENT_SECONDS = 24 * 3600
# Last use is recorded at most this often, so reads do not write each time.
LAST_USED_RESOLUTION = timedelta(minutes=5)
# Each cleanup removes at most this many rows of each kind.
_CLEANUP_BATCH = 500
# Registrations waiting for a first approval. Anyone can register a client, so
# past this many Keen makes room by removing one waiting, never by refusing.
UNAPPROVED_CLIENT_LIMIT = 1000


class ConsentLookup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request: str = Field(min_length=1, max_length=64)


class ConsentAnswer(ConsentLookup):
    approve: bool
    scopes: list[Annotated[str, Field(max_length=64)]] = Field(
        default_factory=list, max_length=len(SCOPES)
    )


@dataclass(frozen=True)
class CodeRecord:
    client_id: str
    user_id: str
    scopes: list[str]
    code_challenge: str
    redirect_uri: str
    redirect_uri_provided_explicitly: bool
    expires_at: datetime


@dataclass(frozen=True)
class TokenRecord:
    grant_id: str
    client_id: str
    user_id: str
    scopes: list[str]
    expires_at: datetime


@dataclass(frozen=True)
class IssuedTokens:
    access_token: str
    refresh_token: str
    expires_in: int
    scopes: list[str]


def mcp_url() -> str:
    """The MCP endpoint's public URL, which tokens are issued for."""
    return settings.public_base_url + "/api/v1/mcp"


def issuer_url() -> str:
    return settings.public_base_url + "/api/v1/oauth"


def remove_expired(db: Session) -> None:
    """Delete lapsed consent requests, codes, tokens, grants and unused clients.

    A refresh token that was used stays for as long as its grant does: its row
    is the only record that the token was spent, and presenting a spent token
    revokes the grant. Removed at its own 30-day expiry, a copied token
    replayed later in the grant's 90 days would go unnoticed.
    """
    now = utc_now_naive()
    # A used refresh token's salt is of use only in its grace period.
    db.query(McpToken).filter(
        McpToken.rotation_salt.is_not(None),
        McpToken.used_at <= now - timedelta(seconds=REFRESH_GRACE_SECONDS),
    ).update({McpToken.rotation_salt: None}, synchronize_session=False)
    for model, condition in (
        (McpConsentRequest, McpConsentRequest.expires_at <= now),
        (McpAuthorizationCode, McpAuthorizationCode.expires_at <= now),
        (McpToken, (McpToken.expires_at <= now) & McpToken.used_at.is_(None)),
        (
            McpGrant,
            or_(McpGrant.expires_at <= now, McpGrant.revoked_at.is_not(None)),
        ),
        (
            McpClient,
            (McpClient.created_at <= now - timedelta(seconds=UNUSED_CLIENT_SECONDS))
            & _registered
            & ~McpClient.id.in_(db.query(McpGrant.client_pk))
            & ~McpClient.id.in_(db.query(McpConsentRequest.client_pk)),
        ),
    ):
        ids = db.query(model.id).filter(condition).limit(_CLEANUP_BATCH).subquery()
        db.query(model).filter(model.id.in_(db.query(ids.c.id))).delete(
            synchronize_session=False
        )
    db.commit()


# --- Clients ------------------------------------------------------------------

# Clients that registered themselves, which Keen chat's own client is not.
_registered = McpClient.client_id != CHAT_CLIENT_ID


def register_client(db: Session, *, client_id: str, name: str, info: dict) -> None:
    """Store a client registration. ``info`` is the metadata returned to it."""
    for uri in info["redirect_uris"]:
        if not redirect_allowed(uri, settings.mcp_redirect_uris):
            raise DomainError(
                400,
                "Keen accepts loopback callbacks and the redirect URIs its "
                "administrator lists in KEEN_MCP_REDIRECT_URIS",
            )
    remove_expired(db)
    waiting = (
        db.query(McpClient.id)
        .filter(_registered, ~McpClient.id.in_(db.query(McpGrant.client_pk)))
        .limit(UNAPPROVED_CLIENT_LIMIT)
        .count()
    )
    if waiting >= UNAPPROVED_CLIENT_LIMIT:
        _evict_waiting_client(db)
    db.add(McpClient(client_id=client_id, client_name=name, info=info))
    db.commit()


def _evict_waiting_client(db: Session) -> None:
    """Remove one registration nobody approved, to make room for another.

    A stale one goes first: older than a consent request lasts, with none
    pending. Otherwise the oldest goes, even one in consent: anyone can start
    a consent request without signing in, so neither registrations nor
    consent requests may keep other clients out. A client that has just
    registered is the newest, so it stays while its app opens the consent
    page; pushing it out takes a thousand registrations within its ten
    minutes.
    """
    waiting = _registered & ~McpClient.id.in_(db.query(McpGrant.client_pk))
    stale = (
        McpClient.created_at
        <= utc_now_naive() - timedelta(seconds=CONSENT_REQUEST_SECONDS)
    ) & ~McpClient.id.in_(db.query(McpConsentRequest.client_pk))
    for condition in (waiting & stale, waiting):
        oldest = (
            db.query(McpClient.id)
            .filter(condition)
            .order_by(McpClient.created_at, McpClient.id)
            .limit(1)
            .scalar()
        )
        if oldest is not None:
            db.query(McpConsentRequest).filter_by(client_pk=oldest).delete(
                synchronize_session=False
            )
            # A grant committed meanwhile approves the client, which then stays.
            db.query(McpClient).filter(McpClient.id == oldest, waiting).delete(
                synchronize_session=False
            )
            return


def client_info(db: Session, client_id: str) -> dict | None:
    """A registered client's metadata. Keen chat's client is no OAuth client:
    every OAuth endpoint finds no such client."""
    if client_id == CHAT_CLIENT_ID:
        return None
    client = db.query(McpClient).filter_by(client_id=client_id).one_or_none()
    if client is None:
        return None
    # A callback the administrator has removed since registration is no longer
    # the client's, so no answer, not even an error, is sent there.
    kept = [
        uri
        for uri in client.info.get("redirect_uris") or ()
        if redirect_allowed(uri, settings.mcp_redirect_uris)
    ]
    return {**client.info, "redirect_uris": kept or None}


def _client(db: Session, client_id: str) -> McpClient:
    return db.query(McpClient).filter_by(client_id=client_id).one()


# --- Consent ------------------------------------------------------------------


def create_consent_request(
    db: Session,
    *,
    client_id: str,
    scopes: list[str] | None,
    state: str | None,
    code_challenge: str,
    redirect_uri: str,
    redirect_uri_provided_explicitly: bool,
) -> str:
    """Record a client's authorisation request; return the consent page's key."""
    if not redirect_allowed(redirect_uri, settings.mcp_redirect_uris):
        # The administrator removed this callback after the client registered.
        raise DomainError(400, "This redirect URI is no longer accepted")
    remove_expired(db)
    secret = new_secret(CONSENT_PREFIX)
    db.add(
        McpConsentRequest(
            request_hash=digest(secret),
            client_pk=_client(db, client_id).id,
            scopes=scopes,
            state=state,
            code_challenge=code_challenge,
            redirect_uri=redirect_uri,
            redirect_uri_provided_explicitly=redirect_uri_provided_explicitly,
            expires_at=utc_now_naive() + timedelta(seconds=CONSENT_REQUEST_SECONDS),
        )
    )
    db.commit()
    return secret


def _consent_request(
    db: Session, secret: str, *, lock: bool = False
) -> McpConsentRequest:
    request = None
    if well_formed(secret, CONSENT_PREFIX):
        query = db.query(McpConsentRequest).filter(
            McpConsentRequest.request_hash == digest(secret),
            McpConsentRequest.expires_at > utc_now_naive(),
        )
        request = (query.with_for_update() if lock else query).one_or_none()
    if request is None:
        raise DomainError(
            404, "This request has expired. Start the connection again from your app."
        )
    return request


def _held(db: Session, user: User) -> set[str]:
    return get_effective_permission_codes(db, user, use_cache=False)


def consent_view(db: Session, *, secret: str, user: User) -> dict:
    """What the consent page shows the signed-in person."""
    request = _consent_request(db, secret)
    if not redirect_allowed(request.redirect_uri, settings.mcp_redirect_uris):
        # Removed since the request was made: it cannot be approved, so the
        # person is not asked.
        raise DomainError(400, "This redirect URI is no longer accepted")
    requested = request.scopes if request.scopes is not None else list(SCOPES)
    offered = grantable_scopes(_held(db, user), write=settings.mcp_write_enabled)
    return {
        "client_name": client_names.shown(request.client.client_name),
        "redirect_uri": request.redirect_uri,
        "redirect_host": urlsplit(request.redirect_uri).netloc,
        "registered_at": request.client.created_at.isoformat(),
        "expires_at": request.expires_at.isoformat(),
        "mcp_url": mcp_url(),
        # Change scopes are listed apart and start unticked: a person turns
        # each on, whatever the app asked for.
        "scopes": [
            {
                "scope": code,
                "description": SCOPES[code][0],
                "requested": code in requested,
                "changes": code in WRITE_SCOPES,
                # The read scope a change scope brings with it.
                "includes": WRITE_SCOPES.get(code),
            }
            for code in offered
        ],
    }


def _with_query(uri: str, values: dict[str, str | None]) -> str:
    parts = urlsplit(uri)
    added = urlencode({key: value for key, value in values.items() if value})
    query = f"{parts.query}&{added}" if parts.query else added
    return urlunsplit(parts._replace(query=query))


def answer_consent(
    db: Session,
    *,
    secret: str,
    user: User,
    approve: bool,
    scopes: list[str],
    ip: str | None = None,
) -> dict:
    """Approve or refuse a request; return where the browser goes next.

    Approval grants the chosen scopes the account may grant, within those the
    client asked for; a change scope brings its read scope. The request is
    answered once.
    """
    request = _consent_request(db, secret, lock=True)
    redirect = {"state": request.state, "iss": issuer_url()}
    db.delete(request)
    if not redirect_allowed(request.redirect_uri, settings.mcp_redirect_uris):
        # An administrator removed it from KEEN_MCP_REDIRECT_URIS since the
        # request was made: no code, nor an answer, goes to it.
        db.commit()
        raise DomainError(400, "This redirect URI is no longer accepted")
    if not approve:
        db.commit()
        return {
            "redirect": _with_query(
                request.redirect_uri, {**redirect, "error": "access_denied"}
            )
        }
    requested = request.scopes if request.scopes is not None else list(SCOPES)
    held, write = _held(db, user), settings.mcp_write_enabled
    chosen = granted_scopes(
        [code for code in scopes if code in requested], held, write=write
    )
    now = utc_now_naive()
    grant = McpGrant(
        user_id=user.id,
        client_pk=request.client_pk,
        # The read scope of each change scope granted, which the account holds.
        scopes=granted_scopes(with_read_scopes(chosen), held, write=write),
        session_version=user.session_version,
        mfa_version=user.mfa_version,
        expires_at=now + timedelta(seconds=GRANT_SECONDS),
    )
    db.add(grant)
    db.flush()
    code = new_secret(CODE_PREFIX)
    db.add(
        McpAuthorizationCode(
            code_hash=digest(code),
            grant_id=grant.id,
            code_challenge=request.code_challenge,
            redirect_uri=request.redirect_uri,
            redirect_uri_provided_explicitly=request.redirect_uri_provided_explicitly,
            expires_at=now + timedelta(seconds=AUTHORIZATION_CODE_SECONDS),
        )
    )
    # Someone holding the person's session could connect an app; the person
    # hears of each connection, as of other new ways into their account.
    notify(db, user, "mcp-connected", ip=ip)
    db.commit()
    return {"redirect": _with_query(request.redirect_uri, {"code": code, **redirect})}


# --- Grants, codes and tokens ---------------------------------------------------


def _live(grant: McpGrant, user: User | None, now: datetime) -> bool:
    return (
        settings.mcp_enabled
        and grant.revoked_at is None
        and grant.expires_at > now
        and user is not None
        and user.is_active
        and user.session_version == grant.session_version
        and user.mfa_version == grant.mfa_version
    )


def _revoke(db: Session, grant_id: uuid.UUID) -> None:
    db.query(McpGrant).filter(
        McpGrant.id == grant_id, McpGrant.revoked_at.is_(None)
    ).update({McpGrant.revoked_at: utc_now_naive()}, synchronize_session=False)
    db.commit()


def _issue(
    db: Session,
    grant: McpGrant,
    scopes: list[str],
    pair: tuple[str, str] | None = None,
) -> IssuedTokens:
    """Issue an access and a refresh token: ``pair`` when given, else new."""
    now = utc_now_naive()
    access, refresh = pair or (new_secret(ACCESS_PREFIX), new_secret(REFRESH_PREFIX))
    access_expiry = min(now + timedelta(seconds=ACCESS_TOKEN_SECONDS), grant.expires_at)
    for value, kind, expires_at in (
        (access, "access", access_expiry),
        (
            refresh,
            "refresh",
            min(now + timedelta(seconds=REFRESH_TOKEN_SECONDS), grant.expires_at),
        ),
    ):
        db.add(
            McpToken(
                token_hash=digest(value),
                grant_id=grant.id,
                kind=kind,
                scopes=scopes,
                expires_at=expires_at,
            )
        )
    grant.last_used_at = now
    db.commit()
    return IssuedTokens(
        access_token=access,
        refresh_token=refresh,
        expires_in=int((access_expiry - now).total_seconds()),
        scopes=scopes,
    )


def authorization_code(db: Session, *, client_id: str, code: str) -> CodeRecord | None:
    """The code's record for ``client_id``, or None.

    A code presented after it was used revokes the grant it produced.
    """
    if not well_formed(code, CODE_PREFIX):
        return None
    # Lapsed records go before anything is spent, so a failed cleanup costs
    # the client a retry and never a spent code.
    remove_expired(db)
    row = db.query(McpAuthorizationCode).filter_by(code_hash=digest(code)).one_or_none()
    if row is None or row.grant.client.client_id != client_id:
        return None
    if row.used_at is not None:
        _revoke(db, row.grant_id)
        return None
    grant = row.grant
    if not _live(grant, db.get(User, grant.user_id), utc_now_naive()):
        return None
    return CodeRecord(
        client_id=client_id,
        user_id=str(grant.user_id),
        scopes=list(grant.scopes),
        code_challenge=row.code_challenge,
        redirect_uri=row.redirect_uri,
        redirect_uri_provided_explicitly=row.redirect_uri_provided_explicitly,
        expires_at=row.expires_at,
    )


def exchange_code(db: Session, *, code: str) -> IssuedTokens | None:
    """Spend a code checked by authorization_code; None if it was spent since."""
    row = db.query(McpAuthorizationCode).filter_by(code_hash=digest(code)).one_or_none()
    if row is None:  # Removed since it was checked: its grant ended
        return None
    spent = (
        db.query(McpAuthorizationCode)
        .filter(
            McpAuthorizationCode.id == row.id, McpAuthorizationCode.used_at.is_(None)
        )
        .update(
            {McpAuthorizationCode.used_at: utc_now_naive()}, synchronize_session=False
        )
    )
    if not spent:
        db.rollback()
        _revoke(db, row.grant_id)
        return None
    return _issue(db, row.grant, list(row.grant.scopes))


def _token_row(db: Session, value: str, prefix: str, kind: str) -> McpToken | None:
    if not well_formed(value, prefix):
        return None
    return (
        db.query(McpToken).filter_by(token_hash=digest(value), kind=kind).one_or_none()
    )


def _record(row: McpToken) -> TokenRecord:
    return TokenRecord(
        grant_id=str(row.grant_id),
        client_id=row.grant.client.client_id,
        user_id=str(row.grant.user_id),
        scopes=list(row.scopes),
        expires_at=row.expires_at,
    )


def _in_grace(row: McpToken, now: datetime) -> bool:
    """Whether a used refresh token may still be answered with what it issued."""
    return (
        row.used_at is not None
        and row.rotation_salt is not None
        and now - row.used_at <= timedelta(seconds=REFRESH_GRACE_SECONDS)
    )


def refresh_token(db: Session, *, client_id: str, token: str) -> TokenRecord | None:
    """The refresh token's record for ``client_id``, or None.

    A refresh token presented after it was used revokes its grant, unless it
    was used moments ago: exchange_refresh then answers with the same tokens.
    """
    if not well_formed(token, REFRESH_PREFIX):
        return None
    # A connection refreshes hourly; its lapsed tokens go before it spends one.
    remove_expired(db)
    row = _token_row(db, token, REFRESH_PREFIX, "refresh")
    now = utc_now_naive()
    if row is None or row.grant.client.client_id != client_id:
        return None
    if row.used_at is not None and not _in_grace(row, now):
        _revoke(db, row.grant_id)
        return None
    if row.expires_at <= now or not _live(
        row.grant, db.get(User, row.grant.user_id), now
    ):
        return None
    return _record(row)


def _issued_again(db: Session, row: McpToken, token: str) -> IssuedTokens | None:
    """The pair a refresh token used moments ago was exchanged for, or None."""
    db.refresh(row)
    now = utc_now_naive()
    if not _in_grace(row, now):
        return None
    access = successor(token, str(row.rotation_salt), ACCESS_PREFIX)
    issued = _token_row(db, access, ACCESS_PREFIX, "access")
    if issued is None or issued.grant_id != row.grant_id:
        return None
    return IssuedTokens(
        access_token=access,
        refresh_token=successor(token, str(row.rotation_salt), REFRESH_PREFIX),
        expires_in=max(0, int((issued.expires_at - now).total_seconds())),
        scopes=list(issued.scopes),
    )


def exchange_refresh(
    db: Session, *, token: str, scopes: list[str]
) -> IssuedTokens | None:
    """Rotate a refresh token checked by refresh_token.

    The first request to present a token marks it used and is issued a pair
    derived from the token and a new salt. A request that finds it used waits
    for that one to finish, then is given the same pair within the grace
    period; after it, the grant is revoked and the answer is None.
    """
    row = _token_row(db, token, REFRESH_PREFIX, "refresh")
    if row is None:  # Removed since it was checked: its grant ended
        return None
    salt = new_secret("")
    spent = (
        db.query(McpToken)
        .filter(McpToken.id == row.id, McpToken.used_at.is_(None))
        .update(
            {McpToken.used_at: utc_now_naive(), McpToken.rotation_salt: salt},
            synchronize_session=False,
        )
    )
    if not spent:
        db.rollback()
        again = _issued_again(db, row, token)
        if again is None:
            _revoke(db, row.grant_id)
        return again
    return _issue(
        db,
        row.grant,
        [code for code in row.scopes if code in scopes],
        (
            successor(token, salt, ACCESS_PREFIX),
            successor(token, salt, REFRESH_PREFIX),
        ),
    )


def access_token(db: Session, token: str, *, chat: bool = False) -> TokenRecord | None:
    """A current access token's record, or None. Records the grant's use.

    A Keen chat token is current only on Keen chat's own requests (``chat``),
    and only while its person may use Keen chat; a connection's token is
    never accepted on them.
    """
    row = _token_row(db, token, ACCESS_PREFIX, "access")
    now = utc_now_naive()
    if row is None or row.expires_at <= now:
        return None
    grant = row.grant
    user = db.get(User, grant.user_id)
    if not _live(grant, user, now):
        return None
    record = _record(row)
    if (record.client_id == CHAT_CLIENT_ID) is not chat:
        return None
    if chat and not can_chat(db, user):
        return None
    if grant.last_used_at is None or grant.last_used_at < now - LAST_USED_RESOLUTION:
        grant.last_used_at = now
        db.commit()
    return record


def revoke_token(db: Session, token: str) -> None:
    """Revoke the grant an access or refresh token belongs to."""
    row = _token_row(db, token, ACCESS_PREFIX, "access") or _token_row(
        db, token, REFRESH_PREFIX, "refresh"
    )
    if row is not None:
        _revoke(db, row.grant_id)


def scoped_user(db: Session, token: str) -> tuple[User, TokenRecord] | None:
    """The account behind a current access token, narrowed to its scopes.

    The account acts with no role and with only the permissions that both the
    token's scopes and its current permissions allow; change scopes count only
    while KEEN_MCP_WRITE_ENABLED is set. Returns the account and the token's
    record.
    """
    record = access_token(db, token, chat=chat_request.get())
    if record is None:
        return None
    user = db.get(User, uuid.UUID(record.user_id))
    assert user is not None  # access_token checked the account is active
    allowed = granted_scopes(
        record.scopes, _held(db, user), write=settings.mcp_write_enabled
    )
    user.effective_role = ROLE_NORMAL
    user.effective_permission_codes = set(allowed)
    # Each scope counts for its own domain only, on every route a tool reaches.
    user.scope_limited = True
    return user, record


# --- The account's own grants -------------------------------------------------


def grants_for(db: Session, *, user: User) -> dict:
    now = utc_now_naive()
    rows = (
        db.query(McpGrant)
        .join(McpClient, McpGrant.client_pk == McpClient.id)
        .filter(
            _registered,
            McpGrant.user_id == user.id,
            McpGrant.revoked_at.is_(None),
            McpGrant.expires_at > now,
            McpGrant.session_version == user.session_version,
            McpGrant.mfa_version == user.mfa_version,
        )
        .order_by(McpGrant.created_at.desc())
        .limit(100)
        .all()
    )
    return {
        "enabled": settings.mcp_enabled,
        "mcp_url": mcp_url(),
        "grants": [
            {
                "id": str(grant.id),
                "client_name": client_names.shown(grant.client.client_name),
                "redirect_host": urlsplit(grant.client.info["redirect_uris"][0]).netloc,
                "scopes": list(grant.scopes),
                # The scopes that add and update records.
                "changes": [code for code in grant.scopes if code in WRITE_SCOPES],
                "created_at": grant.created_at.isoformat(),
                "last_used_at": grant.last_used_at.isoformat()
                if grant.last_used_at
                else None,
                "expires_at": grant.expires_at.isoformat(),
            }
            for grant in rows
        ],
    }


def revoke_own_grant(db: Session, *, user: User, grant_id: str) -> dict:
    try:
        ident = uuid.UUID(grant_id)
    except ValueError:
        ident = None
    grant = db.get(McpGrant, ident) if ident else None
    if (
        grant is None
        or grant.user_id != user.id
        or grant.client.client_id == CHAT_CLIENT_ID
    ):
        raise DomainError(404, "Connection not found")
    _revoke(db, grant.id)
    return {"ok": True}


# --- Keen chat ------------------------------------------------------------------


def chat_scopes(db: Session, user: User) -> list[str]:
    """The scopes Keen chat acts with for ``user``: every scope the account may
    grant, read scopes and, while KEEN_MCP_WRITE_ENABLED is set, change scopes,
    except the administrators' mapping-rules scope."""
    held = _held(db, user)
    return [
        code
        for code in grantable_scopes(held, write=settings.mcp_write_enabled)
        if code not in ADMIN_SCOPES
    ]


def issue_chat_token(db: Session, *, user: User) -> str:
    """An access token for one turn of Keen chat, acting as ``user``.

    The person is signed in and asked Keen itself, so no consent page is
    involved: the grant holds the scopes chat_scopes names, renewed on every
    turn, and every request is narrowed to them and to the account's current
    permissions as for any connection. The token lasts CHAT_TOKEN_SECONDS;
    end_chat_token removes it when the turn ends. No refresh token is issued.
    """
    db.execute(
        insert(McpClient)
        .values(
            id=uuid.uuid4(),
            client_id=CHAT_CLIENT_ID,
            client_name="Keen chat",
            info={},
            created_at=utc_now_naive(),
        )
        .on_conflict_do_nothing(index_elements=["client_id"])
    )
    client = _client(db, CHAT_CLIENT_ID)
    now = utc_now_naive()
    expires_at = now + timedelta(seconds=CHAT_TOKEN_SECONDS)
    scopes = chat_scopes(db, user)
    grant = (
        db.query(McpGrant)
        .filter(
            McpGrant.user_id == user.id,
            McpGrant.client_pk == client.id,
            McpGrant.revoked_at.is_(None),
            McpGrant.expires_at > expires_at,
            McpGrant.session_version == user.session_version,
            McpGrant.mfa_version == user.mfa_version,
        )
        .order_by(McpGrant.created_at.desc())
        .first()
    )
    if grant is None:
        grant = McpGrant(
            user_id=user.id,
            client_pk=client.id,
            scopes=scopes,
            session_version=user.session_version,
            mfa_version=user.mfa_version,
            expires_at=now + timedelta(seconds=GRANT_SECONDS),
        )
        db.add(grant)
        db.flush()
    grant.scopes = scopes
    grant.last_used_at = now
    token = new_secret(ACCESS_PREFIX)
    db.add(
        McpToken(
            token_hash=digest(token),
            grant_id=grant.id,
            kind="access",
            scopes=scopes,
            expires_at=expires_at,
        )
    )
    db.commit()
    return token


def chat_read_scopes(db: Session, *, token: str) -> list[str]:
    """The read scopes a turn's token holds: whatever the turn reads, it reads
    with one of these, so its results record them all."""
    row = _token_row(db, token, ACCESS_PREFIX, "access")
    return [] if row is None else [c for c in row.scopes if c not in WRITE_SCOPES]


def end_chat_token(db: Session, *, token: str) -> None:
    """Remove a turn's access token, leaving its grant for the next turn."""
    db.query(McpToken).filter(
        McpToken.token_hash == digest(token), McpToken.kind == "access"
    ).delete(synchronize_session=False)
    db.commit()
