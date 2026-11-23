"""F0 — the fund lane's read surface.

Coverage answers with zeroes on an empty store because "how much is there" has
a true answer when the answer is none, and that is what an operator watching a
running backfill is asking. The universe endpoint refuses instead: an empty
fund list and "the first cycle has not finished" are indistinguishable to a
client, and only one of them needs acting on.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from market_data_svc.tefas_funds import repository
from market_data_svc.tefas_funds.routes import router

pytestmark = pytest.mark.unit


class _NullSession:
    async def __aenter__(self) -> object:
        return object()

    async def __aexit__(self, *_: object) -> bool:
        return False


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    from market_data_svc.tefas_funds import routes as routes_module

    monkeypatch.setattr(routes_module, "get_session", lambda: _NullSession())
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_coverage_reports_an_empty_store_as_zeroes(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    async def _coverage(_session: object) -> dict[str, Any]:
        return {}

    monkeypatch.setattr(repository, "coverage", _coverage)
    body = client.get("/api/v1/funds/coverage").json()
    assert body["funds"] == 0
    assert body["daily_rows"] == 0
    assert body["oldest"] is None


def test_coverage_reports_the_stored_span(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    async def _coverage(_session: object) -> dict[str, Any]:
        return {
            "funds": 2044,
            "rows": 42670,
            "sessions": 21,
            "oldest": date(2021, 9, 1),
            "newest": date(2026, 8, 31),
            "returns_as_of": date(2026, 8, 31),
            "benchmarks_as_of": date(2026, 8, 31),
        }

    monkeypatch.setattr(repository, "coverage", _coverage)
    body = client.get("/api/v1/funds/coverage").json()
    assert body["funds"] == 2044
    assert body["daily_rows"] == 42670
    assert body["oldest"] == "2021-09-01"


def test_universe_refuses_rather_than_serving_an_empty_list(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _universe(_session: object, **_: object) -> list[dict[str, Any]]:
        return []

    monkeypatch.setattr(repository, "fetch_universe", _universe)
    response = client.get("/api/v1/funds")
    assert response.status_code == 503
    assert "No funds stored yet" in response.json()["detail"]


def test_universe_defaults_to_tradeable_funds_only(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """The daily feed carries every investment fund, including ones no retail
    investor can buy. Listing those by default would offer the operator funds
    they cannot act on."""
    seen: dict[str, Any] = {}

    async def _universe(_session: object, **kwargs: Any) -> list[dict[str, Any]]:
        seen.update(kwargs)
        return [{"fon_kodu": "AAV"}]

    monkeypatch.setattr(repository, "fetch_universe", _universe)
    client.get("/api/v1/funds")
    assert seen["tefas_only"] is True
    client.get("/api/v1/funds?tefas_only=false&kategori=Serbest%20%C5%9Eemsiye%20Fonu")
    assert seen["tefas_only"] is False
    assert seen["kategori"] == "Serbest Şemsiye Fonu"


def test_benchmarks_are_served_flat(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    async def _benchmarks(_session: object) -> list[dict[str, Any]]:
        return [
            {"benchmark_kod": "TUFE", "periyod": 12, "getiri": 31.7566, "as_of": date(2026, 8, 31)},
            {"benchmark_kod": "MEVDUAT FAIZI", "periyod": 12, "getiri": 40.01, "as_of": date(2026, 8, 31)},
        ]

    monkeypatch.setattr(repository, "fetch_latest_benchmarks", _benchmarks)
    body = client.get("/api/v1/funds/benchmarks").json()
    assert body["count"] == 2
    assert {b["benchmark_kod"] for b in body["benchmarks"]} == {"TUFE", "MEVDUAT FAIZI"}


# --- F1: the radar ---------------------------------------------------------


def test_radar_refuses_before_the_first_cycle(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    async def _radar(_session: object, **_: object) -> list[dict[str, Any]]:
        return []

    monkeypatch.setattr(repository, "fetch_radar", _radar)
    response = client.get("/api/v1/funds/radar")
    assert response.status_code == 503


def test_radar_reports_how_many_rows_carry_measurements(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """A fund too young to measure is listed but has no trend. Without this
    count the page cannot tell blank cells apart from zeroes."""

    async def _radar(_session: object, **_: object) -> list[dict[str, Any]]:
        return [
            {"fon_kodu": "AAV", "trend": "yukari", "trend_nakit": "asagi", "getiri_1y": 24.07},
            {"fon_kodu": "NEW", "trend": None, "trend_nakit": None, "getiri_1y": None},
        ]

    monkeypatch.setattr(repository, "fetch_radar", _radar)
    body = client.get("/api/v1/funds/radar").json()
    assert body["count"] == 2
    assert body["measured"] == 1
    assert body["funds"][1]["getiri_1y"] is None


def test_radar_passes_the_category_filter_through(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    async def _radar(_session: object, **kwargs: Any) -> list[dict[str, Any]]:
        seen.update(kwargs)
        return [{"fon_kodu": "AAV", "trend": "yukari"}]

    monkeypatch.setattr(repository, "fetch_radar", _radar)
    client.get("/api/v1/funds/radar?kategori=Serbest%20%C5%9Eemsiye%20Fonu&limit=50")
    assert seen["kategori"] == "Serbest Şemsiye Fonu"
    assert seen["limit"] == 50


def test_splits_are_published_because_they_explain_a_missing_flow(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _splits(_session: object) -> list[dict[str, Any]]:
        return [{"fon_kodu": "TKM", "tarih": date(2022, 11, 28), "carpan": 9108.57}]

    monkeypatch.setattr(repository, "fetch_splits", _splits)
    body = client.get("/api/v1/funds/splits").json()
    assert body["count"] == 1
    assert body["splits"][0]["fon_kodu"] == "TKM"


# --- The wire contract ------------------------------------------------------


def test_numeric_columns_leave_as_numbers_not_strings(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """Postgres NUMERIC is a Decimal, and this stack quotes those.

    INTEGER columns go out as numbers and NUMERIC ones as strings, which is
    invisible in a payload dump and total in the page: a string fails every
    `Number.isFinite` guard, so a fund's returns, size, volatility and Sharpe
    all render as "–" while its investor count renders fine. The radar shipped
    exactly that on its first build, with no error anywhere to say so.
    """

    async def _radar(_session: object, **_: object) -> list[dict[str, Any]]:
        return [
            {
                "fon_kodu": "TLY",
                "portfoy_buyukluk": Decimal("273338637911.78"),
                "getiri_1y": Decimal("668.6675"),
                "sharpe_1y": Decimal("27.7021"),
                # Integers already travel as numbers; they must survive intact.
                "yatirimci_sayisi": 111176,
                "trend": "yukari",
                "akis_bolunme_var": False,
                "getiri_5y": None,
            }
        ]

    monkeypatch.setattr(repository, "fetch_radar", _radar)
    row = client.get("/api/v1/funds/radar").json()["funds"][0]

    assert isinstance(row["portfoy_buyukluk"], float)
    assert isinstance(row["getiri_1y"], float)
    assert row["getiri_1y"] == pytest.approx(668.6675)
    assert isinstance(row["yatirimci_sayisi"], int)
    assert row["trend"] == "yukari"
    assert row["akis_bolunme_var"] is False
    # Absence still travels as absence, not as 0.0.
    assert row["getiri_5y"] is None


def test_benchmarks_also_leave_as_numbers(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    async def _benchmarks(_session: object) -> list[dict[str, Any]]:
        return [{"benchmark_kod": "TUFE", "periyod": 12, "getiri": Decimal("31.7566")}]

    monkeypatch.setattr(repository, "fetch_latest_benchmarks", _benchmarks)
    row = client.get("/api/v1/funds/benchmarks").json()["benchmarks"][0]
    assert isinstance(row["getiri"], float)
    assert row["getiri"] == pytest.approx(31.7566)


# --- F9: the forward-call log ----------------------------------------------


def test_the_forecast_log_leaves_as_numbers_not_strings(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """NUMERIC columns serialise as JSON strings through pydantic v2, and the
    page arithmetic on the hit rate would silently concatenate instead of add.
    This lane has already shipped a screen of dashes to this exact cause."""

    async def _rows(_session: object, *, limit: int) -> list[dict[str, Any]]:
        return [
            {
                "id": 1,
                "fon_kodu": "AAK",
                "ufuk": "kisa",
                "yon": "nakdi_yener",
                "baz_fiyat": Decimal("4.250000"),
                "gerceklesen_getiri_pct": Decimal("12.5000"),
                "nakit_getiri_pct": Decimal("9.1000"),
                "isabet": True,
            }
        ]

    async def _board(_session: object) -> list[dict[str, Any]]:
        return [{"ufuk": "kisa", "toplam": 3, "puanlanan": 1, "isabet": 1, "ort_getiri": Decimal("12.5")}]

    monkeypatch.setattr(repository, "fetch_recent_forecasts", _rows)
    monkeypatch.setattr(repository, "fetch_forecast_scoreboard", _board)
    body = client.get("/api/v1/funds/forecasts").json()
    row = body["forecasts"][0]
    assert row["baz_fiyat"] == 4.25
    assert row["gerceklesen_getiri_pct"] == 12.5
    assert body["scoreboard"][0]["ort_getiri"] == 12.5
    # The counts stay integers, and a settled call keeps its boolean verdict.
    assert body["scoreboard"][0]["toplam"] == 3
    assert row["isabet"] is True


def test_the_forecast_log_publishes_when_each_horizon_settles(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """So the page can say "nothing has come due yet" with a date attached
    rather than showing an empty hit rate that reads as a failed one."""

    async def _rows(_session: object, *, limit: int) -> list[dict[str, Any]]:
        return []

    async def _board(_session: object) -> list[dict[str, Any]]:
        return []

    monkeypatch.setattr(repository, "fetch_recent_forecasts", _rows)
    monkeypatch.setattr(repository, "fetch_forecast_scoreboard", _board)
    body = client.get("/api/v1/funds/forecasts").json()
    assert set(body["horizon_days"]) == {"kisa", "orta", "uzun"}


def test_forecasts_is_not_swallowed_by_the_fund_code_route(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """`/{fon_kodu}` is declared last. If it caught this, the log would 404 as a
    fund named "forecasts"."""

    async def _rows(_session: object, *, limit: int) -> list[dict[str, Any]]:
        return []

    async def _board(_session: object) -> list[dict[str, Any]]:
        return []

    monkeypatch.setattr(repository, "fetch_recent_forecasts", _rows)
    monkeypatch.setattr(repository, "fetch_forecast_scoreboard", _board)
    assert client.get("/api/v1/funds/forecasts").status_code == 200


def test_a_fund_read_can_log_its_horizon_views(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """The per-fund read makes forward claims too, so it is held to the same
    standard as the board forecast rather than going ungraded."""
    stored: list[dict[str, Any]] = []

    async def _price(_session: object, *, fon_kodu: str) -> tuple[date, float] | None:
        return (date(2026, 9, 1), 2.2)

    async def _insert(_session: object, rows: list[dict[str, Any]]) -> int:
        stored.extend(rows)
        return len(rows)

    from market_data_svc.tefas_funds import forecast_service

    monkeypatch.setattr(forecast_service, "get_session", lambda: _NullSession())
    monkeypatch.setattr(repository, "fetch_latest_price", _price)
    monkeypatch.setattr(repository, "insert_forecasts", _insert)
    body = client.post(
        "/api/v1/funds/forecasts/outlook",
        json={
            "fon_kodu": "tp2",
            "analysis": {
                "kisa_vade": {"stance": "beats_cash", "conviction": "strong", "reasoning": "r"},
                "orta_vade": {"stance": "insufficient", "conviction": "insufficient", "reasoning": "r"},
                "uzun_vade": {"stance": "trails_cash", "conviction": "weak", "reasoning": "r"},
            },
        },
    ).json()
    # Two calls, one refusal — and the refusal is reported rather than hidden.
    assert body == {"logged": 2, "calls": 2, "skipped_horizons": 1}
    assert [row["ufuk"] for row in stored] == ["kisa", "uzun"]
    # The code is normalised, so the log and the fund pages agree on the key.
    assert {row["fon_kodu"] for row in stored} == {"TP2"}
    assert all(row["baz_fiyat"] == 2.2 for row in stored)


def test_a_read_that_declined_every_horizon_logs_nothing(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """And says so, rather than reporting a log entry it did not make."""

    async def _price(_session: object, *, fon_kodu: str) -> tuple[date, float] | None:
        return (date(2026, 9, 1), 2.2)

    async def _insert(_session: object, rows: list[dict[str, Any]]) -> int:
        return len(rows)

    from market_data_svc.tefas_funds import forecast_service

    monkeypatch.setattr(forecast_service, "get_session", lambda: _NullSession())
    monkeypatch.setattr(repository, "fetch_latest_price", _price)
    monkeypatch.setattr(repository, "insert_forecasts", _insert)
    body = client.post(
        "/api/v1/funds/forecasts/outlook",
        json={
            "fon_kodu": "TP2",
            "analysis": {"kisa_vade": {"stance": "insufficient", "conviction": "insufficient", "reasoning": "r"}},
        },
    ).json()
    assert body["logged"] == 0


# --- F10: the day, and the zero-price rows underneath it --------------------


def test_the_day_view_refuses_before_the_first_cycle(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """An empty universe and "the ingest has not run" are indistinguishable to
    a client, and only one of them needs acting on."""

    async def _moves(_session: object) -> list[dict[str, Any]]:
        return []

    async def _rate(_session: object, *, kod: str, periyod: int) -> float | None:
        return 40.0

    monkeypatch.setattr(repository, "fetch_day_moves", _moves)
    monkeypatch.setattr(repository, "fetch_benchmark_return", _rate)
    assert client.get("/api/v1/funds/day").status_code == 503


def test_the_day_view_leaves_as_numbers_not_strings(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """NUMERIC serialises as a JSON string through pydantic v2, and the page
    does arithmetic on the breadth percentage."""

    async def _moves(_session: object) -> list[dict[str, Any]]:
        return [
            {
                "fon_kodu": "AAA",
                "fon_unvan": "A FONU",
                "kategori": "Hisse Senedi Şemsiye Fonu",
                "seans": date(2026, 9, 3),
                "onceki_seans": date(2026, 9, 2),
                "gunluk_getiri_pct": Decimal("1.2500"),
                "fiyat": Decimal("10.500000"),
                "portfoy_buyukluk": Decimal("1000000.00"),
            }
        ]

    async def _rate(_session: object, *, kod: str, periyod: int) -> float | None:
        return 40.0

    monkeypatch.setattr(repository, "fetch_day_moves", _moves)
    monkeypatch.setattr(repository, "fetch_benchmark_return", _rate)
    body = client.get("/api/v1/funds/day").json()
    assert body["medyan_pct"] == 1.25
    assert body["yukselenler"][0]["fiyat"] == 10.5
    assert body["fon_sayisi"] == 1


def test_day_is_not_swallowed_by_the_fund_code_route(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """`/{fon_kodu}` is declared last; "day" is a plausible fund-code shape."""

    async def _moves(_session: object) -> list[dict[str, Any]]:
        return []

    async def _rate(_session: object, *, kod: str, periyod: int) -> float | None:
        return None

    monkeypatch.setattr(repository, "fetch_day_moves", _moves)
    monkeypatch.setattr(repository, "fetch_benchmark_return", _rate)
    # 503 rather than 404: it reached the day handler, not the fund lookup.
    assert client.get("/api/v1/funds/day").status_code == 503
