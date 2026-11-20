"""SoSoValue ETF adapter -- US spot BTC/ETH ETF daily net flows.

`GET /etfs/summary-history?symbol=BTC&country_code=US` returns a `{code,message,data}`
envelope whose `data` is a reverse-chronological daily series. Live quirk (verified
2026-06-21): recent dates can carry *multiple* rows with the same `date` but different
`total_net_inflow` — only the FIRST (which equals the cumulative-net-inflow difference)
is the settled value; the rest are intraday/erroneous noise. The adapter dedupes by
date, first-wins.
"""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest
from narrative_svc.adapters import SoSoValueEtfAdapter

_NOW = datetime(2026, 6, 21, tzinfo=UTC)


def _envelope(rows: list[dict[str, object]]) -> dict[str, object]:
    return {"code": 0, "message": "success", "data": rows, "details": None}


# 06-18 appears 3x (settled -90.6M first, then intraday noise); 06-17 once.
_BTC_ROWS = [
    {"date": "2026-06-18", "total_net_inflow": -90_656_609.0, "total_net_assets": 7.83e10, "cum_net_inflow": 5.3397e10},
    {
        "date": "2026-06-18",
        "total_net_inflow": -226_842_241.0,
        "total_net_assets": 7.83e10,
        "cum_net_inflow": 5.3397e10,
    },
    {"date": "2026-06-17", "total_net_inflow": -82_163_665.0, "total_net_assets": 7.84e10, "cum_net_inflow": 5.3488e10},
]


def _client(handler: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://openapi.sosovalue.com")


@pytest.mark.unit
async def test_fetch_emits_per_date_etf_flow_observations() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        assert req.url.path.endswith("/etfs/summary-history")
        assert req.url.params["symbol"] == "BTC"
        assert req.url.params["country_code"] == "US"
        return httpx.Response(200, json=_envelope(_BTC_ROWS))

    obs = await SoSoValueEtfAdapter(_client(handler), symbols=("BTC",)).fetch(_NOW)

    assert all(o.entity_type == "etf" and o.entity_id == "us-btc-spot" for o in obs)
    assert all(o.source == "sosovalue" for o in obs)
    inflow = {o.observed_at.date().isoformat(): o.value for o in obs if o.metric == "etf_net_inflow"}
    # two distinct dates only (06-18 deduped), and 06-18 keeps the FIRST (settled) value
    assert set(inflow) == {"2026-06-18", "2026-06-17"}
    assert inflow["2026-06-18"] == -90_656_609.0
    assert inflow["2026-06-17"] == -82_163_665.0


@pytest.mark.unit
async def test_fetch_emits_assets_and_cumulative_metrics() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_envelope(_BTC_ROWS))

    obs = await SoSoValueEtfAdapter(_client(handler), symbols=("BTC",)).fetch(_NOW)

    metrics = {o.metric for o in obs}
    assert metrics == {"etf_net_inflow", "etf_net_assets", "etf_cum_net_inflow"}
    latest = max((o for o in obs if o.metric == "etf_net_assets"), key=lambda o: o.observed_at)
    assert latest.observed_at == datetime(2026, 6, 18, tzinfo=UTC)
    assert latest.value == 7.83e10


@pytest.mark.unit
async def test_two_symbols_map_to_two_etf_entities() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        sym = req.url.params["symbol"]
        row = {"date": "2026-06-18", "total_net_inflow": 1.0, "total_net_assets": 2.0, "cum_net_inflow": 3.0}
        return httpx.Response(200, json=_envelope([{**row, "symbol": sym}]))

    obs = await SoSoValueEtfAdapter(_client(handler), symbols=("BTC", "ETH")).fetch(_NOW)

    assert {o.entity_id for o in obs} == {"us-btc-spot", "us-eth-spot"}


@pytest.mark.unit
async def test_one_failing_symbol_does_not_sink_the_rest() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.params["symbol"] == "BTC":
            return httpx.Response(200, json={"code": 50001, "message": "rate limited", "data": None})
        row = {"date": "2026-06-18", "total_net_inflow": 1.0, "total_net_assets": 2.0, "cum_net_inflow": 3.0}
        return httpx.Response(200, json=_envelope([row]))

    obs = await SoSoValueEtfAdapter(_client(handler), symbols=("BTC", "ETH")).fetch(_NOW)

    assert {o.entity_id for o in obs} == {"us-eth-spot"}  # BTC failed soft, ETH survived
