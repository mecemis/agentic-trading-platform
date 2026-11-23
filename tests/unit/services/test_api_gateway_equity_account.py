"""EI-3 — gateway equity paper account proxy.

``GET /api/v1/accounts/equity`` reads the INTERNAL paper accounting from
portfolio-state (not the Binance live wallet), filters to equity tickers,
aggregates per symbol across strategies, and normalizes to the dashboard's
wallet shape (string-valued balance + positions).
"""

from __future__ import annotations

import httpx
import pytest
from api_gateway.main import create_app
from api_gateway.routes.accounts import init_accounts_routes
from api_gateway.service_urls import ServiceURLs
from fastapi.testclient import TestClient

pytestmark = pytest.mark.unit

PS_URL = "http://portfolio.test"

_BALANCE = {
    "environment": "paper",
    "total_equity": 105000.0,
    "available_balance": 98000.0,
    "margin_used": 0.0,
    "unrealized_pnl": 250.0,
    "realized_pnl_today": 0.0,
    "peak_equity": 105000.0,
    "updated_at": "2026-07-16T00:00:00Z",
}

_POSITIONS = [
    # Two AAPL rows across strategies → aggregate to a net 3-share long.
    {
        "symbol": "AAPL",
        "side": "long",
        "quantity": 2.0,
        "avg_entry_price": 200.0,
        "unrealized_pnl": 10.0,
        "strategy_id": "manual",
    },
    {
        "symbol": "AAPL",
        "side": "long",
        "quantity": 1.0,
        "avg_entry_price": 210.0,
        "unrealized_pnl": 5.0,
        "strategy_id": "cb_x",
    },
    # A crypto pair must be filtered out of the equity account.
    {
        "symbol": "BTC-USDT",
        "side": "long",
        "quantity": 0.01,
        "avg_entry_price": 50000.0,
        "unrealized_pnl": 0.0,
        "strategy_id": "manual",
    },
    # A flat/closed equity → omitted (net zero).
    {
        "symbol": "MSFT",
        "side": "flat",
        "quantity": 0.0,
        "avg_entry_price": 0.0,
        "unrealized_pnl": 0.0,
        "strategy_id": "manual",
    },
]


def _make_client(*, balance_status: int = 200) -> TestClient:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v1/portfolio/balance":
            if balance_status != 200:
                return httpx.Response(balance_status, json={"detail": "no balance"})
            return httpx.Response(200, json=_BALANCE)
        if path == "/api/v1/portfolio/positions":
            return httpx.Response(200, json=_POSITIONS)
        return httpx.Response(404, json={"detail": "not found"})

    app = create_app()
    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    init_accounts_routes(ServiceURLs(portfolio_state=PS_URL), http_client)
    return TestClient(app)


def test_equity_account_normalizes_balance_and_aggregates_positions() -> None:
    resp = _make_client().get("/api/v1/accounts/equity")
    assert resp.status_code == 200
    body = resp.json()
    assert body["environment"] == "paper"

    # Balance normalized to strings (WalletBalance shape).
    assert body["balance"]["available_balance"] == "98000.0"
    assert body["balance"]["total_equity"] == "105000.0"

    # AAPL netted to 3 shares; crypto pair + flat position filtered out.
    assert len(body["positions"]) == 1
    pos = body["positions"][0]
    assert pos["symbol"] == "AAPL"
    assert pos["side"] == "long"
    assert float(pos["quantity"]) == pytest.approx(3.0)
    # Weighted avg entry = (2×200 + 1×210) / 3 = 203.33.
    assert float(pos["avg_entry_price"]) == pytest.approx(203.3333, abs=0.01)
    assert float(pos["unrealized_pnl"]) == pytest.approx(15.0)


def test_equity_account_tolerates_missing_paper_balance() -> None:
    # A 404 from portfolio-state balance (fresh paper book) → null balance,
    # positions still served.
    resp = _make_client(balance_status=404).get("/api/v1/accounts/equity")
    assert resp.status_code == 200
    body = resp.json()
    assert body["balance"] is None
    assert body["positions"][0]["symbol"] == "AAPL"
