"""GET /api/v1/notifications — the operator notification feed (READ_DASHBOARD)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from platform_security import JWTSettings, Permission, require_scopes

from notification_svc.feed import notification_feed

# Most recent items an operator page needs; the journals keep the rest.
MAX_FEED_LIMIT = 500
DEFAULT_FEED_LIMIT = 100


def build_feed_router(*, jwt_settings: JWTSettings, auth_required: bool) -> APIRouter:
    """Router for the feed; the guard is a no-op when auth is disabled (tests, dev)."""
    dependencies = [Depends(require_scopes(Permission.READ_DASHBOARD, settings=jwt_settings))] if auth_required else []
    router = APIRouter(prefix="/api/v1/notifications", tags=["notifications"], dependencies=dependencies)

    @router.get("", summary="Operator notifications, newest first")
    async def list_notifications(
        request: Request,
        limit: int = Query(default=DEFAULT_FEED_LIMIT, ge=1, le=MAX_FEED_LIMIT),
    ) -> dict[str, Any]:
        settings = request.app.state.settings
        items = notification_feed(
            alerts_path=settings.alerts_journal_path,
            events_path=settings.events_journal_path,
            limit=limit,
        )
        return {"items": items, "limit": limit}

    return router
