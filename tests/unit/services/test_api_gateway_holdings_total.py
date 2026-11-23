"""The holdings total must count each WALLET once, not each venue.

OKX and Bybit run unified accounts: their perp and spot venues are two ways of
trading one pot of money. Summing per venue reports double — and a portfolio
total that is silently 2x is worse than showing no total, because nothing about
it looks wrong.

Caught against a real OKX account during development: ``okx-perp`` and
``okx-spot`` returned identical equity and identical assets.
"""

from __future__ import annotations

from decimal import Decimal

import httpx
import pytest
from api_gateway.main import create_app
from api_gateway.routes.accounts import init_accounts_routes
from api_gateway.service_urls import ServiceURLs
from fastapi.testclient import TestClient

pytestmark = pytest.mark.unit

LIVE_EXEC_URL = "http://live-exec.test"
RECON_URL = "http://recon.test"

#: What one unified OKX account reports, whichever venue asks.
_OKX_EQUITY = "31754.18"


def _handler(request: httpx.Request) -> httpx.Response:
    path = request.url.path

    if request.url.host == "recon.test":
        if path == "/api/v1/holdings":
            return httpx.Response(
                200,
                json={
                    "venues": [
                        {
                            "venue": venue,
                            "market_type": "futures" if venue.endswith("perp") else "spot",
                            "account_scope": "okx",
                            "total_equity": _OKX_EQUITY,
                            "assets": [
                                {
                                    "asset": "XAUT",
                                    "free": "7.28",
                                    "locked": "0",
                                    "total": "7.28",
                                    "quote_value": "31753.76",
                                }
                            ],
                            "error": None,
                        }
                        for venue in ("okx-perp", "okx-spot")
                    ]
                },
            )
        return httpx.Response(404, json={"detail": "not found"})

    if path == "/api/v1/live/venues":
        return httpx.Response(
            200,
            json={
                "default": "binance-global-perp",
                "venues": [
                    {
                        "venue": "binance-global-perp",
                        "exchange": "binance",
                        "market_type": "futures",
                        "network": "testnet",
                        "real_money": False,
                        "is_default": True,
                        "caps": None,
                    }
                ],
            },
        )
    if path == "/api/v1/live/balance":
        return httpx.Response(
            200,
            json={
                "total_equity": "1000.00",
                "available_balance": "1000.00",
                "margin_used": "0",
                "unrealized_pnl": "0",
            },
        )
    if path == "/api/v1/live/positions":
        return httpx.Response(200, json=[])
    if path == "/api/v1/live/holdings":
        return httpx.Response(
            200,
            json=[{"asset": "USDT", "free": "1000.00", "locked": "0", "total": "1000.00", "quote_value": None}],
        )
    return httpx.Response(404, json={"detail": "not found"})


@pytest.fixture()
def client() -> TestClient:
    app = create_app()
    http_client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    init_accounts_routes(
        ServiceURLs(live_execution=LIVE_EXEC_URL, reconciliation=RECON_URL),
        http_client,
    )
    return TestClient(app)


def test_unified_account_is_counted_once(client: TestClient) -> None:
    body = client.get("/api/v1/accounts/holdings").json()

    # ONE OKX wallet, not two. The Binance testnet 1000 is sandbox money and
    # belongs in its own figure, not this one.
    assert Decimal(body["quote_total"]) == Decimal(_OKX_EQUITY)


def test_both_okx_venues_still_appear_with_their_assets(client: TestClient) -> None:
    """Deduping the TOTAL must not hide a venue the operator can trade on."""
    rows = {row["venue"]: row for row in client.get("/api/v1/accounts/holdings").json()["venues"]}

    for venue in ("okx-perp", "okx-spot"):
        assert venue in rows
        assert rows[venue]["assets"][0]["asset"] == "XAUT"
        assert rows[venue]["read_only"] is True
        assert rows[venue]["tradeable"] is False


def test_exactly_one_okx_row_is_marked_as_counted(client: TestClient) -> None:
    """The flag is what lets the UI show which row the total actually used."""
    rows = client.get("/api/v1/accounts/holdings").json()["venues"]
    okx = [row for row in rows if row.get("account_scope") == "okx"]

    assert sum(1 for row in okx if row["counted_in_total"]) == 1


def test_binance_spot_and_futures_are_separate_wallets() -> None:
    """The dedupe must not over-reach: Binance really does hold two wallets."""
    from platform_models.venue import account_scope

    assert account_scope("binance-global-perp") != account_scope("binance-global-spot")
    assert account_scope("okx-perp") == account_scope("okx-spot")
    assert account_scope("bybit-perp") == account_scope("bybit-spot")


def test_reconciliation_down_leaves_tradeable_venues_intact() -> None:
    """A read-only extra must never take the money path's view with it."""
    app = create_app()
    http_client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
    init_accounts_routes(
        ServiceURLs(live_execution=LIVE_EXEC_URL, reconciliation="http://down.test"),
        http_client,
    )
    body = TestClient(app).get("/api/v1/accounts/holdings").json()

    venues = {row["venue"] for row in body["venues"]}
    assert "binance-global-perp" in venues
    # Only the sandbox venue is left, so the real-money headline is zero — and
    # says so, rather than borrowing the sandbox figure to look populated.
    assert Decimal(body["quote_total"]) == Decimal("0")
    assert Decimal(body["sandbox_total"]) == Decimal("1000.00")


def test_sandbox_money_is_kept_out_of_the_headline(client: TestClient) -> None:
    """A testnet wallet is play money the exchange handed out.

    Counting it as "what I have" overstates the operator's position by whatever
    the sandbox happens to be seeded with — here $1,000 of pretend funds against
    a real $31,754.
    """
    body = client.get("/api/v1/accounts/holdings").json()

    assert Decimal(body["quote_total"]) == Decimal(_OKX_EQUITY)
    assert Decimal(body["sandbox_total"]) == Decimal("1000.00")


def test_sandbox_venue_is_still_returned_with_its_balance(client: TestClient) -> None:
    """Excluded from the total is not the same as hidden."""
    rows = {row["venue"]: row for row in client.get("/api/v1/accounts/holdings").json()["venues"]}

    binance = rows["binance-global-perp"]
    assert binance["real_money"] is False
    assert binance["balance"]["total_equity"] == "1000.00"
