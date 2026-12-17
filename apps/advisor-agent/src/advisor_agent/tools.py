"""Read-only tools: what the advisor may look at in the running platform.

The advisor reads with a ``viewer`` token handed to it (``ADVISOR_SERVICE_TOKEN``),
never with the signing secret: with the default HS256 setup, whoever holds the
secret can mint any role, so the advisor process must not. ``advisor mint-token``
is for the operator, run once in a shell that has the secret.

Two layers stop a write. This client has no verb but GET, so a write cannot be
expressed; and if it were, the services would refuse it, because a viewer holds
only read permissions (``platform_security.rbac``).

A failed call (refused, unreachable, a 5xx) is returned as data for the answer
to report, not raised: "the risk engine did not answer" is a true answer.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from datetime import timedelta
from uuid import uuid4

import httpx
from platform_security import JWTSettings, Role, create_access_token
from pydantic_settings import BaseSettings, SettingsConfigDict

TOKEN_SUBJECT = "advisor-agent"
MAX_OUTPUT_CHARS = 4000
TIMEOUT_S = 5.0


class ServiceURLs(BaseSettings):
    """The services the tools read, overridable with ``SERVICE_URL_<NAME>`` as in ``scripts/run_services.sh``."""

    model_config = SettingsConfigDict(env_prefix="SERVICE_URL_", frozen=True)

    risk_engine: str = "http://localhost:8006"
    paper_execution: str = "http://localhost:8008"
    promotion: str = "http://localhost:8011"
    strategy_registry: str = "http://localhost:8012"


@dataclass(frozen=True, slots=True)
class Tool:
    name: str
    description: str
    service: str
    path: str


@dataclass(frozen=True, slots=True)
class ToolOutput:
    tool: str
    ok: bool
    status: int | None
    text: str


TOOLS: tuple[Tool, ...] = (
    Tool(
        "risk_state",
        "kill switch, maintenance mode, drawdown, daily PnL, exposure and disabled symbols right now",
        "risk_engine",
        "/api/v1/risk/state",
    ),
    Tool(
        "risk_limits",
        "the configured risk limits (position size, leverage, exposure, drawdown)",
        "risk_engine",
        "/api/v1/risk/limits",
    ),
    Tool(
        "paper_summary",
        "paper account summary: balance, equity, open position count, PnL",
        "paper_execution",
        "/api/v1/paper/summary",
    ),
    Tool(
        "paper_positions",
        "open paper positions with size, entry and unrealised PnL",
        "paper_execution",
        "/api/v1/paper/positions",
    ),
    Tool(
        "promotion_candidates",
        "strategy candidates in the promotion pipeline and their stage",
        "promotion",
        "/api/v1/promotion/candidates",
    ),
    Tool(
        "strategies",
        "registered strategies, their family and lifecycle stage",
        "strategy_registry",
        "/api/v1/strategies/",
    ),
    Tool("service_health", "which platform services are up or down", "*", "/health"),
)
HEALTH = TOOLS[-1]


def tool_named(name: str) -> Tool:
    for tool in TOOLS:
        if tool.name == name:
            return tool
    raise KeyError(name)


def mint_viewer_token(settings: JWTSettings, *, ttl: timedelta) -> str:
    return create_access_token(
        subject=TOKEN_SUBJECT, roles=[Role.VIEWER.value], settings=settings, token_id=uuid4().hex, ttl=ttl
    )


def _cut(text: str) -> str:
    return text if len(text) <= MAX_OUTPUT_CHARS else text[:MAX_OUTPUT_CHARS] + "\n[truncated]"


class ReadOnlyServices:
    """GETs against the platform services with the advisor's viewer token; nothing else."""

    def __init__(self, urls: ServiceURLs, *, token: str, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._urls = urls
        self._headers = {"Authorization": f"Bearer {token}"}
        self._transport = transport

    async def call(self, tool: Tool) -> ToolOutput:
        async with httpx.AsyncClient(headers=self._headers, timeout=TIMEOUT_S, transport=self._transport) as client:
            if tool is HEALTH:
                return await self._health(client)
            return await self._get(client, tool, f"{getattr(self._urls, tool.service)}{tool.path}")

    async def _get(self, client: httpx.AsyncClient, tool: Tool, url: str) -> ToolOutput:
        try:
            response = await client.get(url)
        except httpx.HTTPError as exc:
            return ToolOutput(tool.name, False, None, f"{type(exc).__name__}: {exc}"[:300])
        if response.status_code != httpx.codes.OK:
            return ToolOutput(tool.name, False, response.status_code, _cut(response.text))
        try:
            text = json.dumps(response.json(), indent=1, sort_keys=True, default=str)
        except ValueError:
            text = response.text
        return ToolOutput(tool.name, True, response.status_code, _cut(text))

    async def _health(self, client: httpx.AsyncClient) -> ToolOutput:
        services = list(ServiceURLs.model_fields)
        outputs = await asyncio.gather(
            *(self._get(client, HEALTH, f"{getattr(self._urls, name)}{HEALTH.path}") for name in services)
        )
        lines = [
            f"{name}: up" if out.ok else f"{name}: down ({out.status or out.text})"
            for name, out in zip(services, outputs, strict=True)
        ]
        return ToolOutput(HEALTH.name, True, None, "\n".join(lines))
