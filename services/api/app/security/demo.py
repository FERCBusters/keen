"""Demo lifetime is server-owned and applies to every HTTP entry point."""

from datetime import datetime, timezone

from mosp.core.datetime_utils import iso_or_none
from starlette.responses import JSONResponse

from app.core.config import settings


def demo_expired() -> bool:
    if not settings.demo_mode:
        return False
    expiry = settings.demo_expires_at
    # Settings refuse demo mode without an expiry; a missing one counts as ended.
    return expiry is None or datetime.now(timezone.utc) >= expiry


def demo_metadata():
    expiry = settings.demo_expires_at if settings.demo_mode else None
    return {
        "enabled": settings.demo_mode,
        "expires_at": iso_or_none(expiry),
        "consultation_url": settings.demo_consultation_url
        if settings.demo_mode
        else None,
        "expired": demo_expired(),
    }


PAGE_CHECKS = ("/v1/auth/check", "/v1/auth/page", "/v1/auth/page-admin")


class DemoExpiryMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        # Keen serves no WebSocket, so HTTP is the only entry point to guard.
        if (
            scope["type"] == "http"
            and demo_expired()
            and scope["path"] not in ("/v1/auth/methods", "/health")
        ):
            return await JSONResponse(
                {
                    "detail": "This Keen demo has ended.",
                    "consultation_url": settings.demo_consultation_url,
                },
                # The checks nginx makes before serving a page send the
                # browser to sign in.
                status_code=401 if scope["path"] in PAGE_CHECKS else 410,
            )(scope, receive, send)
        return await self.app(scope, receive, send)
