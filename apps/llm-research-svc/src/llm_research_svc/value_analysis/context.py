"""Context for a value read: the screen's row, the company's own history, its
peers and the market it sits in.

Recomputes nothing. Every figure comes from market-data-svc over HTTP — the same
payloads the dashboard renders — so the narrative and the table the operator is
looking at cannot disagree about the same number at the same instant.

Four things are gathered, and each answers a question the others cannot.

**The screen row** says why the company is on the list at all: its factors, its
block scores, and which cohort it was measured against.

**Its own period history** is what separates a cheap company from a
deteriorating one. A single trailing-twelve snapshot cannot show a margin
collapsing or debt building; four years of periods can, and that trend is the
substance of a trap verdict.

**Its sector peers** supply the alternative explanation. A company on eight
times earnings inside a sector trading at nine is not cheap, it is ordinary, and
without the peers a model will call it a bargain every time.

**The market regime** is gathered best-effort. A cheap name in a narrow, falling
market is a different proposition from the same name in a broad one — but a
regime outage must degrade the prompt, never fail the request.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import httpx

from platform_observability import get_logger

logger = get_logger(__name__)

_TIMEOUT_S = 30.0

#: Peers pulled from the same cohort. Enough to establish what ordinary looks
#: like without turning the prompt into a table dump.
PEER_LIMIT = 12

#: Reporting periods of the company's own history. Four years of quarters shows
#: a margin trend; one snapshot cannot.
HISTORY_LIMIT = 16


class ValueContextError(RuntimeError):
    """The measured view is unavailable (maps to HTTP 503/404)."""


@dataclass(frozen=True)
class ValueReadContext:
    """Everything one company's read is allowed to reason from."""

    market: str
    symbol: str
    as_of: str
    company: dict[str, Any]
    history: tuple[dict[str, Any], ...]
    peers: tuple[dict[str, Any], ...]
    regime: dict[str, Any] = field(default_factory=dict)


class ValueContextBuilder:
    """Fetches the screen row, the history, the peers and the regime."""

    def __init__(self, *, market_data_url: str) -> None:
        self._market_data_url = market_data_url.rstrip("/")

    async def _get(self, client: httpx.AsyncClient, path: str) -> Any:
        response = await client.get(f"{self._market_data_url}{path}", timeout=_TIMEOUT_S)
        response.raise_for_status()
        return response.json()

    async def build(self, *, market: str, symbol: str) -> ValueReadContext:
        code = symbol.strip().upper()
        key = market.strip().lower()
        async with httpx.AsyncClient(timeout=_TIMEOUT_S) as client:
            try:
                screen = await self._get(client, f"/api/v1/value-screen/{key}?include_excluded=true&limit=1000")
            except httpx.HTTPError as exc:
                raise ValueContextError(f"value screen unavailable: {exc}") from exc

            companies = screen.get("companies") or []
            company = next((row for row in companies if str(row.get("symbol")) == code), None)
            if company is None:
                raise ValueContextError(f"{code} is not in the {key} screen")

            try:
                history_body = await self._get(client, f"/api/v1/fundamentals/{key}/{code}")
                history = tuple((history_body.get("periods") or [])[:HISTORY_LIMIT])
            except httpx.HTTPError as exc:
                # The row alone can still support a read; a missing history costs
                # the trend argument, which the prompt is told to notice.
                logger.warning("value_context_history_failed", symbol=code, error=str(exc))
                history = ()

            peers = _peers(companies, company, limit=PEER_LIMIT)

            regime: dict[str, Any] = {}
            try:
                body = await self._get(client, "/api/v1/market-regime")
                regime = next((row for row in (body.get("markets") or []) if str(row.get("market")) == key), {})
            except httpx.HTTPError as exc:
                logger.warning("value_context_regime_failed", market=key, error=str(exc))

        return ValueReadContext(
            market=key,
            symbol=code,
            as_of=str(screen.get("as_of") or ""),
            company=company,
            history=history,
            peers=peers,
            regime=regime,
        )


def _peers(companies: list[dict[str, Any]], company: dict[str, Any], *, limit: int) -> tuple[dict[str, Any], ...]:
    """The company's cohort, nearest in composite score.

    Nearest rather than best: a list of the cohort's top names would answer "how
    does this compare to the winners", and the question is "what does ordinary
    look like here".
    """
    cohort = company.get("cohort")
    symbol = company.get("symbol")
    members = [
        row
        for row in companies
        if row.get("cohort") == cohort and row.get("symbol") != symbol and row.get("composite") is not None
    ]
    if not members:
        return ()
    anchor = company.get("composite")
    if anchor is None:
        return tuple(members[:limit])
    members.sort(key=lambda row: abs(float(row["composite"]) - float(anchor)))
    return tuple(members[:limit])
