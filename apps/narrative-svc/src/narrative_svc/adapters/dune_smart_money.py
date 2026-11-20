"""Dune smart-money DEX-netflow adapter -- per-token accumulation signal (free tier).

The honest version of "smart money is accumulating / distributing" on free data. Real
smart-money labels (Nansen / Arkham) are proprietary and paid; there is no free labelled
table for them. So instead of pretending, this runs ONE bounded SQL over Dune's free
``dex.trades`` each cycle (the ``/sql/execute`` endpoint, free ``performance:"small"``
tier — verified ~0.09 credits for a 7-day Ethereum window, vs the 2,500/mo budget), and
defines the cohort transparently:

* a trade leg counts only if it is >= ``min_trade_usd`` (significant size), and
* the wallet is NOT a known entity — CEX / AMM / bridge / router addresses are stripped
  via the free ``labels.owner_addresses`` table (``custody_owner IS NOT NULL``).

Per (token, wallet) net USD is summed over the window, then aggregated per token into a
signed net inflow (+ accumulation / − distribution) and a count of net-accumulating
wallets. Rows are mapped to our CoinGecko token ids by **contract address** (precise),
falling back to **symbol**. The result feeds two display-only features —
``smart_money_net_inflow`` and ``smart_money_wallets`` — that are NOT capital-bearing:
at retail latency, following on-chain flow has weak economics, so this is a monitoring
filter, not validated alpha. (A profitability filter on the cohort is a documented v1.1.)

Flow: ``POST /sql/execute`` → poll ``GET /execution/{id}/status`` (cheap) until COMPLETED
→ ``GET /execution/{id}/results`` once. Fail-soft: any error returns ``[]`` (logged), so a
Dune outage / credit exhaustion never sinks the monitoring cycle.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Mapping
from datetime import datetime
from typing import Any

import httpx

from narrative_svc.models import Observation

_CHAIN_RE = re.compile(r"^[a-z_]+$")  # guards the chain literal that goes into the SQL
_TERMINAL_BAD = {"QUERY_STATE_FAILED", "QUERY_STATE_CANCELLED", "QUERY_STATE_EXPIRED"}


def _build_sql(
    *,
    chain: str,
    window_days: int,
    min_trade_usd: int,
    max_trade_usd: int,
    min_net_usd: int,
    min_wallets: int,
    limit: int,
) -> str:
    """Net DEX inflow per token from significant non-entity wallets over the window.

    All interpolated values are integers or a ``[a-z_]`` chain literal (validated by the
    adapter), so there is no untrusted-input injection surface — the SQL is fully
    operator-controlled config."""
    if not _CHAIN_RE.match(chain):
        raise ValueError(f"unsafe chain literal: {chain!r}")
    return f"""
WITH known AS (
  SELECT DISTINCT address FROM labels.owner_addresses
  WHERE blockchain = '{chain}' AND custody_owner IS NOT NULL
),
legs AS (
  SELECT token_bought_address AS token, token_bought_symbol AS sym, taker, amount_usd AS usd
  FROM dex.trades
  WHERE blockchain = '{chain}' AND block_time > now() - interval '{window_days}' day
    AND amount_usd BETWEEN {min_trade_usd} AND {max_trade_usd}
  UNION ALL
  SELECT token_sold_address, token_sold_symbol, taker, -amount_usd
  FROM dex.trades
  WHERE blockchain = '{chain}' AND block_time > now() - interval '{window_days}' day
    AND amount_usd BETWEEN {min_trade_usd} AND {max_trade_usd}
),
by_wallet AS (
  SELECT token, arbitrary(sym) AS sym, taker, sum(usd) AS net
  FROM legs
  WHERE taker NOT IN (SELECT address FROM known)
  GROUP BY token, taker
)
SELECT sym AS symbol, token AS contract,
       round(sum(net)) AS net_usd,
       count(*) FILTER (WHERE net > 0) AS accumulating_wallets,
       count(*) AS active_wallets
FROM by_wallet
GROUP BY token, sym
HAVING abs(sum(net)) > {min_net_usd} AND count(*) >= {min_wallets} AND sym <> ''
ORDER BY abs(sum(net)) DESC
LIMIT {limit}
""".strip()


class DuneSmartMoneyAdapter:
    name = "dune"
    cost_tier = "free"

    def __init__(
        self,
        client: httpx.AsyncClient,
        contract_to_id: Mapping[str, str],
        *,
        symbol_to_id: Mapping[str, str] | None = None,
        chain: str = "ethereum",
        window_days: int = 7,
        min_trade_usd: int = 25_000,
        max_trade_usd: int = 50_000_000,
        min_net_usd: int = 250_000,
        min_wallets: int = 3,
        # Ordered by |net|, so stablecoins/LSTs (filtered out of scoring downstream by
        # is_investable) crowd the top — a generous limit keeps real tokens in frame.
        # Export cost is trivial and the dex.trades scan cost is limit-independent.
        limit: int = 200,
        performance: str = "small",  # the only free execution tier; medium/large are paid
        poll_interval: float = 2.0,
        max_polls: int = 30,
        execute_path: str = "/api/v1/sql/execute",
        execution_path: str = "/api/v1/execution",
    ) -> None:
        self._client = client
        self._contract_to_id = {k.lower(): v for k, v in contract_to_id.items()}
        self._symbol_to_id = {k.upper(): v for k, v in (symbol_to_id or {}).items()}
        self._chain = chain
        self._window_days = window_days
        self._performance = performance
        self._poll_interval = poll_interval
        self._max_polls = max_polls
        self._execute_path = execute_path
        self._execution_path = execution_path
        self._sql = _build_sql(
            chain=chain,
            window_days=window_days,
            min_trade_usd=min_trade_usd,
            max_trade_usd=max_trade_usd,
            min_net_usd=min_net_usd,
            min_wallets=min_wallets,
            limit=limit,
        )

    async def fetch(self, now: datetime) -> list[Observation]:
        # Lazy import: platform_observability <-> platform_config cold-import cycle.
        from platform_observability import get_logger

        log = get_logger(__name__)
        try:
            rows, ended_at = await self._run_query()
        except Exception as exc:  # noqa: BLE001 - a Dune outage must not sink the cycle
            log.warning("smart_money_query_failed", error=str(exc))
            return []
        out: list[Observation] = []
        for row in rows:
            out.extend(self._row_observations(row, now, ended_at))
        return out

    def _resolve(self, contract: str, symbol: str) -> tuple[str | None, str]:
        """(coingecko id, how-matched). Contract is precise; symbol is the fallback."""
        cid = self._contract_to_id.get(contract.lower())
        if cid is not None:
            return cid, "contract"
        cid = self._symbol_to_id.get(symbol.upper())
        return (cid, "symbol") if cid is not None else (None, "")

    def _row_observations(self, row: dict[str, Any], now: datetime, ended_at: str | None) -> list[Observation]:
        contract = str(row.get("contract") or "")
        symbol = str(row.get("symbol") or "")
        token_id, matched_by = self._resolve(contract, symbol)
        net = row.get("net_usd")
        if token_id is None or net is None:
            return []  # not in our universe, or no net value to report
        accumulating = row.get("accumulating_wallets")
        meta: dict[str, Any] = {
            "symbol": symbol,
            "contract": contract.lower(),
            "active_wallets": row.get("active_wallets"),
            "accumulating_wallets": accumulating,
            "window_days": self._window_days,
            "chain": self._chain,
            "matched_by": matched_by,
            "as_of": ended_at,
        }
        out = [self._obs(token_id, "smart_money_net_inflow", float(net), now, meta)]
        if accumulating is not None:
            out.append(self._obs(token_id, "smart_money_wallets", float(accumulating), now, meta))
        return out

    def _obs(self, token_id: str, metric: str, value: float, now: datetime, meta: dict[str, Any]) -> Observation:
        return Observation(
            source=self.name,
            entity_type="token",
            entity_id=token_id,
            metric=metric,
            value=value,
            observed_at=now,
            ingested_at=now,
            meta=meta,
        )

    async def _run_query(self) -> tuple[list[dict[str, Any]], str | None]:
        resp = await self._client.post(self._execute_path, json={"sql": self._sql, "performance": self._performance})
        resp.raise_for_status()
        execution_id = resp.json()["execution_id"]
        for _ in range(self._max_polls):
            status = await self._client.get(f"{self._execution_path}/{execution_id}/status")
            status.raise_for_status()
            state = status.json().get("state")
            if state == "QUERY_STATE_COMPLETED":
                break
            if state in _TERMINAL_BAD:
                raise ValueError(f"dune execution {state}")
            await asyncio.sleep(self._poll_interval)
        else:
            raise TimeoutError("dune execution did not complete in time")
        results = await self._client.get(f"{self._execution_path}/{execution_id}/results")
        results.raise_for_status()
        body = results.json()
        result = body.get("result") or {}
        return result.get("rows") or [], body.get("execution_ended_at")
