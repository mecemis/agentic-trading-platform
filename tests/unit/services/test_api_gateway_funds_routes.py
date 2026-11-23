"""F2 — the gateway's fund proxy.

The proxy exists to forward, and the failure that matters is forwarding
incompletely. A query parameter this module does not declare is silently
dropped rather than rejected, so a missing ``kategori`` would serve the whole
universe to a page that asked for one slice, and nothing anywhere would report
an error. That is what these tests pin.

A downstream 503 must also survive the hop with its body: on a cold start it
says "the ingest cycle has not run yet", which is the reason the operator needs.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from api_gateway.main import create_app
from api_gateway.routes.funds import init_funds_routes
from api_gateway.service_urls import ServiceURLs
from fastapi.testclient import TestClient

pytestmark = pytest.mark.unit

MARKET_DATA = "http://market-data.test"


def _client(handler: Any) -> TestClient:
    transport = httpx.MockTransport(handler)
    init_funds_routes(ServiceURLs(market_data=MARKET_DATA), httpx.AsyncClient(transport=transport))
    return TestClient(create_app())


def test_radar_forwards_the_category_filter() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"count": 1, "measured": 1, "funds": [{"fon_kodu": "AAV"}]})

    client = _client(handler)
    response = client.get("/api/v1/funds/radar", params={"kategori": "Serbest Şemsiye Fonu"})
    assert response.status_code == 200
    # A dropped filter here would serve 2000 funds to a page that asked for one
    # category, and no error would be raised anywhere.
    assert "kategori=Serbest" in seen["url"]


def test_radar_forwards_the_limit() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"count": 0, "measured": 0, "funds": []})

    client = _client(handler)
    client.get("/api/v1/funds/radar", params={"limit": 50})
    assert "limit=50" in seen["url"]


def test_cold_start_503_reaches_the_page_with_its_reason() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"detail": "No fund radar yet. The TEFAS cycle ingests…"})

    client = _client(handler)
    response = client.get("/api/v1/funds/radar")
    assert response.status_code == 503
    assert "No fund radar yet" in response.json()["detail"]


def test_an_unreachable_downstream_is_a_502_not_an_empty_board() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    client = _client(handler)
    response = client.get("/api/v1/funds/coverage")
    assert response.status_code == 502


def test_benchmarks_and_splits_are_passed_through() -> None:
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        return httpx.Response(200, json={"count": 0, "benchmarks": [], "splits": []})

    client = _client(handler)
    client.get("/api/v1/funds/benchmarks")
    client.get("/api/v1/funds/splits")
    assert paths == ["/api/v1/funds/benchmarks", "/api/v1/funds/splits"]


def test_disclosures_forward_the_source_filter() -> None:
    """'spk' and 'news' are different claims — a bulletin decision about this
    fund, versus industry news — so the page must be able to ask for one."""
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"count": 0, "disclosures": []})

    client = _client(handler)
    client.get("/api/v1/funds/disclosures", params={"kaynak": "spk", "limit": 10})
    assert "kaynak=spk" in seen["url"]
    assert "limit=10" in seen["url"]


def test_the_fund_path_does_not_swallow_the_fixed_routes() -> None:
    """`/{fon_kodu}` is declared last for this reason. If it caught /radar or
    /disclosures the failure would be a 404 on a route that plainly exists."""
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json={"count": 0, "funds": [], "disclosures": [], "benchmarks": []})

    client = _client(handler)
    for path in ("radar", "disclosures", "benchmarks", "splits", "coverage"):
        client.get(f"/api/v1/funds/{path}")
    assert seen == [f"/api/v1/funds/{p}" for p in ("radar", "disclosures", "benchmarks", "splits", "coverage")]


def test_a_fund_code_reaches_the_detail_endpoint_with_its_window() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"fund": {}, "series": []})

    client = _client(handler)
    client.get("/api/v1/funds/AAV", params={"window": "3y"})
    assert "/api/v1/funds/AAV" in seen["url"]
    assert "window=3y" in seen["url"]


def test_an_absent_filter_is_dropped_not_sent_as_an_empty_string() -> None:
    """httpx serialises a None parameter as "", and FastAPI binds "" as a real
    value — so "no category filter" arrives downstream as "the empty category"
    and matches nothing.

    This shipped: the radar answered its cold-start 503 on a database holding
    1061 funds, and only through the gateway. Calling the service directly
    worked, because nothing was inserting the empty string.
    """
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["params"] = dict(request.url.params)
        return httpx.Response(200, json={"count": 1, "measured": 1, "funds": [{"fon_kodu": "AAV"}]})

    client = _client(handler)
    assert client.get("/api/v1/funds/radar").status_code == 200
    assert "kategori" not in seen["params"]
    assert seen["params"]["limit"] == "3000"

    client.get("/api/v1/funds/disclosures")
    assert "kaynak" not in seen["params"]


# --- F6: holdings -----------------------------------------------------------


def test_holdings_is_reachable_and_not_swallowed_by_the_fund_path() -> None:
    """`/{fon_kodu}` catches anything, so a fixed route declared below it is
    unreachable — `/funds/holdings` would arrive as a request for a fund whose
    code is "holdings". This shipped broken once and is pinned here."""
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json={"count": 0, "holdings": [], "summary": {}})

    client = _client(handler)
    assert client.get("/api/v1/funds/holdings").status_code == 200
    assert seen == ["/api/v1/funds/holdings"]


def test_recording_a_holding_forwards_every_field() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        seen.update(json.loads(request.content))
        seen["method"] = request.method
        return httpx.Response(201, json={"id": 1, "fon_kodu": "AAV"})

    client = _client(handler)
    response = client.post(
        "/api/v1/funds/holdings",
        json={
            "fon_kodu": "AAV",
            "adet": 12.5,
            "birim_maliyet": 63.92,
            "alim_tarihi": "2026-03-01",
            "not_metni": "ilk alım",
        },
    )
    assert response.status_code == 201
    assert seen["method"] == "POST"
    # A dropped date or cost would store a position that cannot be valued.
    assert seen["alim_tarihi"] == "2026-03-01"
    assert seen["birim_maliyet"] == 63.92
    assert seen["not_metni"] == "ilk alım"


def test_a_zero_quantity_is_refused_at_the_gateway() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(201, json={"id": 1})

    client = _client(handler)
    response = client.post(
        "/api/v1/funds/holdings",
        json={"fon_kodu": "AAV", "adet": 0, "birim_maliyet": 10.0, "alim_tarihi": "2026-03-01"},
    )
    assert response.status_code == 422


def test_removing_a_holding_uses_delete() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["path"] = request.url.path
        return httpx.Response(200, json={"id": 7, "removed": True})

    client = _client(handler)
    client.delete("/api/v1/funds/holdings/7")
    assert seen == {"method": "DELETE", "path": "/api/v1/funds/holdings/7"}


def test_the_forecast_log_is_reachable_and_not_read_as_a_fund_code() -> None:
    """ "forecasts" is a plausible fund code shape, and `/{fon_kodu}` sits below
    it — so the route order is the only thing keeping this a log and not a
    lookup for a fund that does not exist."""
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json={"count": 0, "forecasts": [], "scoreboard": []})

    client = _client(handler)
    response = client.get("/api/v1/funds/forecasts")
    assert response.status_code == 200
    assert seen == ["/api/v1/funds/forecasts"]


def test_the_day_view_is_reachable_and_not_read_as_a_fund_code() -> None:
    """ "day" is a plausible fund-code shape and `/{fon_kodu}` sits below it."""
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json={"seans": "2026-09-03", "fon_sayisi": 0})

    client = _client(handler)
    assert client.get("/api/v1/funds/day").status_code == 200
    assert seen == ["/api/v1/funds/day"]


# --- BIST proxy --------------------------------------------------------------


def test_the_bist_ticker_route_does_not_swallow_the_fixed_ones() -> None:
    """ "coverage" and "board" are plausible ticker shapes, and `/{ticker}` sits
    below them — the same ordering trap the funds proxy already carries."""
    from api_gateway.routes.bist import init_bist_routes

    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json={"count": 0, "shares": []})

    transport = httpx.MockTransport(handler)
    init_bist_routes(ServiceURLs(market_data=MARKET_DATA), httpx.AsyncClient(transport=transport))
    client = TestClient(create_app())
    client.get("/api/v1/bist/coverage")
    client.get("/api/v1/bist/board")
    client.get("/api/v1/bist/THYAO")
    assert seen == ["/api/v1/bist/coverage", "/api/v1/bist/board", "/api/v1/bist/THYAO"]


def test_the_bist_board_limit_is_forwarded() -> None:
    """A dropped limit would silently change how much of the market a page
    sees, with no error anywhere."""
    from api_gateway.routes.bist import init_bist_routes

    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"count": 0, "shares": []})

    transport = httpx.MockTransport(handler)
    init_bist_routes(ServiceURLs(market_data=MARKET_DATA), httpx.AsyncClient(transport=transport))
    TestClient(create_app()).get("/api/v1/bist/board", params={"limit": 25})
    assert "limit=25" in seen["url"]
