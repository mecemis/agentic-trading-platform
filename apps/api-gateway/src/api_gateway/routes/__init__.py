"""API Gateway route modules."""

from api_gateway.routes.admin import router as admin_router
from api_gateway.routes.query import router as query_router

__all__ = ["admin_router", "query_router"]
