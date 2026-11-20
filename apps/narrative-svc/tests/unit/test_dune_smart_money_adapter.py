"""Dune smart-money DEX-netflow adapter -- per-token accumulation signal (free tier).

One ``/sql/execute`` call per cycle (free ``performance:"small"`` tier) runs a netflow
query over ``dex.trades`` with known entities (CEX/AMM/bridges) stripped via the free
``labels.owner_addresses`` table, then we poll the execution and read the cached result.
Rows are mapped to our CoinGecko token ids by contract address (symbol fallback) and
reduced to ``smart_money_net_inflow`` (net USD) + ``smart_money_wallets`` (count
accumulating). Display-first monitoring filter, NOT profitability-verified smart money.
"""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest
from narrative_svc.adapters import DuneSmartMoneyAdapter
from narrative_svc.adapters.dune_smart_money import _build_sql

_NOW = datetime(2026, 6, 24, tzinfo=UTC)
_ENDED = "2026-06-24T11:00:00Z"

# contract (lowercased) -> our coingecko id; PRIME is matched by contract, UNI by symbol only.
_CONTRACT_TO_ID = {"0x19ebb35279a16207ec4ba82799cc64715065f7f6": "echelon-prime"}
_SYMBOL_TO_ID = {"UNI": "uniswap"}

_ROWS = [
    {
        "symbol": "PRIME",
        "contract": "0x19EBB35279A16207EC4BA82799CC64715065F7F6",  # mixed case -> must lowercase
        "net_usd": 5903564,
        "accumulating_wallets": 5,
        "active_wallets": 8,
    },
    {
        "symbol": "UNI",
        "contract": "0x1f9840a85d5af5bf1d1762f925bdaddc4201f984",  # not in contract map -> symbol fallback
        "net_usd": -181472,
        "accumulating_wallets": 4,
        "active_wallets": 7,
    },
    {
        "symbol": "GHOST",
        "contract": "0xdeadbeef",  # unmapped both ways -> dropped
        "net_usd": 999999,
        "accumulating_wallets": 3,
        "active_wallets": 3,
    },
]


def _client(handler: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://api.dune.com")


def _make_handler(*, states: list[str], rows: list[dict] | None = None) -> object:
    """Route execute -> status (consuming `states` in order) -> results."""
    calls = {"status": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if req.method == "POST" and path == "/api/v1/sql/execute":
            return httpx.Response(200, json={"execution_id": "EX1", "state": "QUERY_STATE_PENDING"})
        if path.endswith("/status"):
            i = min(calls["status"], len(states) - 1)
            calls["status"] += 1
            return httpx.Response(200, json={"state": states[i], "execution_cost_credits": 0.09})
        if path.endswith("/results"):
            return httpx.Response(
                200,
                json={"execution_ended_at": _ENDED, "result": {"rows": _ROWS if rows is None else rows}},
            )
        return httpx.Response(404)

    return handler


@pytest.mark.unit
async def test_fetch_maps_netflow_to_token_ids() -> None:
    adapter = DuneSmartMoneyAdapter(
        _client(_make_handler(states=["QUERY_STATE_COMPLETED"])),
        _CONTRACT_TO_ID,
        symbol_to_id=_SYMBOL_TO_ID,
        poll_interval=0.0,
    )
    obs = await adapter.fetch(_NOW)

    by_token = {(o.entity_id, o.metric): o for o in obs}
    # PRIME matched by contract -> inflow + wallet count
    assert by_token[("echelon-prime", "smart_money_net_inflow")].value == 5903564.0
    assert by_token[("echelon-prime", "smart_money_wallets")].value == 5.0
    # UNI matched by symbol fallback -> signed (outflow) net
    assert by_token[("uniswap", "smart_money_net_inflow")].value == -181472.0
    # GHOST unmapped both ways -> no obs
    assert "ghost" not in {o.entity_id for o in obs}
    assert all(o.source == "dune" and o.entity_type == "token" for o in obs)
    prime = by_token[("echelon-prime", "smart_money_net_inflow")]
    assert prime.meta["matched_by"] == "contract"
    assert prime.meta["active_wallets"] == 8
    assert prime.meta["window_days"] == 7
    assert prime.meta["as_of"] == _ENDED


@pytest.mark.unit
async def test_polls_until_complete() -> None:
    handler = _make_handler(states=["QUERY_STATE_PENDING", "QUERY_STATE_PENDING", "QUERY_STATE_COMPLETED"])
    adapter = DuneSmartMoneyAdapter(_client(handler), _CONTRACT_TO_ID, poll_interval=0.0)
    obs = await adapter.fetch(_NOW)
    assert any(o.entity_id == "echelon-prime" for o in obs)  # survived two PENDING polls


@pytest.mark.unit
async def test_failed_execution_fails_soft() -> None:
    adapter = DuneSmartMoneyAdapter(
        _client(_make_handler(states=["QUERY_STATE_FAILED"])), _CONTRACT_TO_ID, poll_interval=0.0
    )
    assert await adapter.fetch(_NOW) == []  # logged + skipped, never raised


@pytest.mark.unit
async def test_execute_http_error_fails_soft() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(402, json={"error": "out of credits"})

    adapter = DuneSmartMoneyAdapter(_client(handler), _CONTRACT_TO_ID, poll_interval=0.0)
    assert await adapter.fetch(_NOW) == []


@pytest.mark.unit
async def test_poll_timeout_fails_soft() -> None:
    adapter = DuneSmartMoneyAdapter(
        _client(_make_handler(states=["QUERY_STATE_PENDING"])), _CONTRACT_TO_ID, poll_interval=0.0, max_polls=2
    )
    assert await adapter.fetch(_NOW) == []  # never completes -> timeout -> soft


@pytest.mark.unit
async def test_missing_net_usd_row_skipped() -> None:
    rows = [{"symbol": "PRIME", "contract": next(iter(_CONTRACT_TO_ID)), "net_usd": None, "accumulating_wallets": 5}]
    adapter = DuneSmartMoneyAdapter(
        _client(_make_handler(states=["QUERY_STATE_COMPLETED"], rows=rows)), _CONTRACT_TO_ID, poll_interval=0.0
    )
    assert await adapter.fetch(_NOW) == []


@pytest.mark.unit
def test_build_sql_injects_params_and_uses_free_tables() -> None:
    sql = _build_sql(
        chain="ethereum",
        window_days=14,
        min_trade_usd=25000,
        max_trade_usd=50000000,
        min_net_usd=250000,
        min_wallets=3,
        limit=80,
    )
    assert "dex.trades" in sql
    assert "labels.owner_addresses" in sql  # entity exclusion via free labels
    assert "interval '14' day" in sql
    assert "blockchain = 'ethereum'" in sql
    assert "LIMIT 80" in sql


@pytest.mark.unit
def test_metadata_name_and_tier() -> None:
    adapter = DuneSmartMoneyAdapter(_client(_make_handler(states=["QUERY_STATE_COMPLETED"])), _CONTRACT_TO_ID)
    assert adapter.name == "dune"
    assert adapter.cost_tier == "free"
