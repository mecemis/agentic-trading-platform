"""B0 — the BIST read surface."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from market_data_svc.bist import repository
from market_data_svc.bist.routes import router

pytestmark = pytest.mark.unit


class _NullSession:
    async def __aenter__(self) -> object:
        return object()

    async def __aexit__(self, *_: object) -> bool:
        return False


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    from market_data_svc.bist import routes as routes_module

    monkeypatch.setattr(routes_module, "get_session", lambda: _NullSession())
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_coverage_reports_an_empty_store_as_zeroes(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """An operator watching a backfill is asking "how much is there", and none
    is a true answer to that."""

    async def _coverage(_s: object) -> dict[str, Any]:
        return {}

    monkeypatch.setattr(repository, "coverage", _coverage)
    body = client.get("/api/v1/bist/coverage").json()
    assert body["sirketler"] == 0
    assert body["satirlar"] == 0
    assert body["ilk"] is None


def test_the_board_refuses_before_the_first_cycle(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """An empty list and "the ingest has not run" are indistinguishable to a
    client, and only one of them needs acting on."""

    async def _board(_s: object, *, limit: int) -> list[dict[str, Any]]:
        return []

    monkeypatch.setattr(repository, "fetch_board", _board)
    assert client.get("/api/v1/bist/board").status_code == 503


def test_the_board_leaves_as_numbers_not_strings(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every one of these columns is arithmetic on the page, and pydantic v2
    ships NUMERIC as a JSON string."""

    async def _board(_s: object, *, limit: int) -> list[dict[str, Any]]:
        return [
            {
                "ticker": "THYAO",
                "unvan": "TÜRK HAVA YOLLARI A.O.",
                "son_seans": date(2026, 9, 2),
                "kapanis": Decimal("291.500000"),
                "piyasa_degeri": Decimal("1018517000000.00"),
                "gunluk_getiri_pct": Decimal("-0.3413"),
            }
        ]

    monkeypatch.setattr(repository, "fetch_board", _board)
    row = client.get("/api/v1/bist/board").json()["shares"][0]
    assert row["kapanis"] == 291.5
    assert row["piyasa_degeri"] == 1018517000000.0
    assert row["gunluk_getiri_pct"] == -0.3413


def test_an_unknown_ticker_is_a_404_not_an_empty_series(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    async def _instrument(_s: object, *, ticker: str) -> dict[str, Any] | None:
        return None

    monkeypatch.setattr(repository, "fetch_instrument", _instrument)
    assert client.get("/api/v1/bist/NOPE").status_code == 404


def test_the_ticker_route_does_not_swallow_the_fixed_ones(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """ "coverage" and "board" are plausible ticker shapes, so `/{ticker}` is
    declared last. If it won, both would 404 on a route that plainly exists."""
    seen: list[str] = []

    async def _coverage(_s: object) -> dict[str, Any]:
        seen.append("coverage")
        return {}

    async def _board(_s: object, *, limit: int) -> list[dict[str, Any]]:
        seen.append("board")
        return [{"ticker": "X"}]

    monkeypatch.setattr(repository, "coverage", _coverage)
    monkeypatch.setattr(repository, "fetch_board", _board)
    assert client.get("/api/v1/bist/coverage").status_code == 200
    assert client.get("/api/v1/bist/board").status_code == 200
    assert seen == ["coverage", "board"]


def test_an_unknown_window_falls_back_rather_than_failing(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    async def _instrument(_s: object, *, ticker: str) -> dict[str, Any] | None:
        return {"ticker": "THYAO", "unvan": "T"}

    async def _series(_s: object, *, ticker: str, since: date) -> list[dict[str, Any]]:
        return []

    monkeypatch.setattr(repository, "fetch_instrument", _instrument)
    monkeypatch.setattr(repository, "fetch_series", _series)
    body = client.get("/api/v1/bist/THYAO", params={"window": "99y"}).json()
    assert body["window"] == "1y"


# --- V1: statements ----------------------------------------------------------


def test_statement_lines_leave_as_numbers_not_strings(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """NUMERIC arrives as a JSON string through pydantic v2, and every figure
    here is arithmetic on the page. The fund lane shipped a screen of dashes to
    exactly this."""

    async def _instrument(_s: object, *, ticker: str) -> dict[str, Any] | None:
        return {"ticker": "THYAO", "sektor": "ULAŞTIRMA VE DEPOLAMA", "mali_grup": "XI_29"}

    async def _statement(_s: object, *, ticker: str, kalemler: list[str] | None) -> list[dict[str, Any]]:
        return [{"kalem_kodu": "3C", "deger": Decimal("408036000000"), "donem": date(2025, 6, 30)}]

    monkeypatch.setattr(repository, "fetch_instrument", _instrument)
    monkeypatch.setattr(repository, "fetch_statement", _statement)

    body = client.get("/api/v1/bist/THYAO/financials").json()

    assert body["lines"][0]["deger"] == 408036000000.0
    assert isinstance(body["lines"][0]["deger"], float)
    assert body["mali_grup"] == "XI_29"


def test_the_response_says_the_figures_are_cumulative(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """``donem_ay=6`` is the first half, not the second quarter. A consumer that
    assumes standalone quarters halves every multiple it builds, so the surface
    states the convention rather than leaving it to be discovered."""

    async def _instrument(_s: object, *, ticker: str) -> dict[str, Any] | None:
        return {"ticker": "THYAO"}

    async def _statement(_s: object, *, ticker: str, kalemler: list[str] | None) -> list[dict[str, Any]]:
        return []

    monkeypatch.setattr(repository, "fetch_instrument", _instrument)
    monkeypatch.setattr(repository, "fetch_statement", _statement)

    assert client.get("/api/v1/bist/THYAO/financials").json()["kumulatif"] is True


def test_item_filter_is_forwarded_as_a_list(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    async def _instrument(_s: object, *, ticker: str) -> dict[str, Any] | None:
        return {"ticker": "THYAO"}

    async def _statement(_s: object, *, ticker: str, kalemler: list[str] | None) -> list[dict[str, Any]]:
        seen["kalemler"] = kalemler
        return []

    monkeypatch.setattr(repository, "fetch_instrument", _instrument)
    monkeypatch.setattr(repository, "fetch_statement", _statement)

    client.get("/api/v1/bist/THYAO/financials", params={"kalemler": "3c, 3D ,"})

    assert seen["kalemler"] == ["3C", "3D"]


def test_unknown_company_statements_are_a_404(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    async def _instrument(_s: object, *, ticker: str) -> dict[str, Any] | None:
        return None

    monkeypatch.setattr(repository, "fetch_instrument", _instrument)

    assert client.get("/api/v1/bist/NOPE/financials").status_code == 404


def test_financials_coverage_is_not_swallowed_by_the_ticker_route(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``/financials/coverage`` is two segments and ``/{ticker}`` is one, so it
    could not have been swallowed — but the fund lane's route-order bug was
    cheap to avoid and expensive to find, so the order is asserted."""
    seen: list[str] = []

    async def _summary(_s: object) -> dict[str, Any]:
        seen.append("summary")
        return {"sirket": 3, "satir": 16516, "ilk_donem": date(2018, 3, 31), "son_donem": date(2026, 6, 30)}

    monkeypatch.setattr(repository, "financial_summary", _summary)

    body = client.get("/api/v1/bist/financials/coverage").json()

    assert seen == ["summary"]
    assert body["sirket"] == 3
