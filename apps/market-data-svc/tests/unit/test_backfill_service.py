"""Unit tests for BackfillService (planning + caps) and the repository mapper."""

from __future__ import annotations

import contextlib
from datetime import UTC, datetime
from typing import Any

import pytest
from market_data_svc.backfill import repository
from market_data_svc.backfill.exchange_info import SymbolInfo, SymbolValidation
from market_data_svc.backfill.models import BackfillStatus
from market_data_svc.backfill.planning import BackfillPlanError, LocalCoverage, ResolvedRange
from market_data_svc.backfill.service import (
    BackfillCapError,
    BackfillCaps,
    BackfillService,
)

_NOW = datetime(2026, 7, 5, 12, 0, tzinfo=UTC)


def _dt(y: int, m: int, d: int) -> datetime:
    return datetime(y, m, d, tzinfo=UTC)


class _FakeResult:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def first(self) -> Any:
        return self._rows[0] if self._rows else None

    def all(self) -> list[Any]:
        return self._rows


class _FakeSession:
    def __init__(self, coverage_row: Any) -> None:
        self._coverage_row = coverage_row

    async def execute(self, _stmt: Any, _params: Any = None) -> _FakeResult:
        return _FakeResult([self._coverage_row])


def _session_factory(coverage_row: Any):
    @contextlib.asynccontextmanager
    async def factory():
        yield _FakeSession(coverage_row)

    return factory


class _FakeExchangeInfo:
    def __init__(self, *, valid: bool = True, onboard: datetime | None = None) -> None:
        self._valid = valid
        self._onboard = onboard

    async def validate_symbol(self, *, market_type: str, symbol: str, monotonic: float) -> SymbolValidation:
        info = SymbolInfo(
            symbol=symbol.upper(),
            binance_symbol=symbol.replace("-", ""),
            market_type=market_type,
            status="TRADING" if self._valid else "BREAK",
            is_tradable=self._valid,
            onboard_time=self._onboard,
        )
        return SymbolValidation(valid=self._valid, reason=None if self._valid else "not tradable", info=info)


def _service(
    *, coverage_row: Any, valid: bool = True, onboard: datetime | None = None, caps: BackfillCaps | None = None
):
    return BackfillService(
        session_factory=_session_factory(coverage_row),
        exchange_info_client=_FakeExchangeInfo(valid=valid, onboard=onboard),  # type: ignore[arg-type]
        caps=caps or BackfillCaps(),
        now_fn=lambda: _NOW,
        monotonic_fn=lambda: 0.0,
    )


@pytest.mark.asyncio
async def test_build_plan_valid_symbol_with_gaps() -> None:
    # No local data → whole requested range is a gap.
    svc = _service(coverage_row=(None, None, 0))
    plan = await svc.build_plan(
        exchange="binance",
        symbol="BTC-USDT",
        requested_interval="1h",
        market_type="perp",
        mode="requested_range",
        start=_dt(2026, 1, 1),
        end=_dt(2026, 1, 2),
        requested_by="operator",
    )
    assert plan.symbol_valid is True
    assert plan.stored_interval == "1h"
    assert plan.expected_candles == 24
    assert plan.actionable is True


@pytest.mark.asyncio
async def test_build_plan_invalid_symbol_not_actionable() -> None:
    svc = _service(coverage_row=(None, None, 0), valid=False)
    plan = await svc.build_plan(
        exchange="binance",
        symbol="NOPE-USDT",
        requested_interval="1h",
        market_type="perp",
        mode="requested_range",
        start=_dt(2026, 1, 1),
        end=_dt(2026, 1, 2),
        requested_by="operator",
    )
    assert plan.symbol_valid is False
    assert plan.actionable is False


@pytest.mark.asyncio
async def test_build_plan_flags_cap_violation() -> None:
    svc = _service(coverage_row=(None, None, 0), caps=BackfillCaps(max_candles_per_job=100))
    plan = await svc.build_plan(
        exchange="binance",
        symbol="BTC-USDT",
        requested_interval="1h",
        market_type="perp",
        mode="requested_range",
        start=_dt(2026, 1, 1),
        end=_dt(2026, 2, 1),  # 744h > 100
        requested_by="operator",
    )
    assert plan.cap_violations
    assert plan.actionable is False


@pytest.mark.asyncio
async def test_build_plan_max_history_uses_onboard() -> None:
    svc = _service(coverage_row=(None, None, 0), onboard=_dt(2020, 1, 1))
    plan = await svc.build_plan(
        exchange="binance",
        symbol="BTC-USDT",
        requested_interval="1h",
        market_type="perp",
        mode="max_history",
        start=None,
        end=None,
        requested_by="operator",
    )
    assert plan.start == _dt(2020, 1, 1)
    assert plan.end == _NOW


@pytest.mark.asyncio
async def test_create_job_rejects_invalid_symbol() -> None:
    svc = _service(coverage_row=(None, None, 0), valid=False)
    plan = await svc.build_plan(
        exchange="binance",
        symbol="NOPE-USDT",
        requested_interval="1h",
        market_type="perp",
        mode="requested_range",
        start=_dt(2026, 1, 1),
        end=_dt(2026, 1, 2),
        requested_by="operator",
    )
    with pytest.raises(BackfillPlanError):
        await svc.create_job(plan, requested_by="operator", correlation_id=None)


@pytest.mark.asyncio
async def test_create_job_enforces_concurrency_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    svc = _service(coverage_row=(None, None, 0), caps=BackfillCaps(max_concurrent_jobs=1))
    plan = await svc.build_plan(
        exchange="binance",
        symbol="BTC-USDT",
        requested_interval="1h",
        market_type="perp",
        mode="requested_range",
        start=_dt(2026, 1, 1),
        end=_dt(2026, 1, 2),
        requested_by="operator",
    )

    async def fake_count_active(_session: Any, *, requested_by: str | None = None) -> int:
        return 1  # already at cap

    monkeypatch.setattr(repository, "count_active", fake_count_active)
    with pytest.raises(BackfillCapError, match="max concurrent"):
        await svc.create_job(plan, requested_by="operator", correlation_id=None)


# --- repository row mapper ----------------------------------------------------


def test_row_to_job_maps_fields() -> None:
    mapping = {
        "id": "abc",
        "idempotency_key": "k",
        "exchange": "binance",
        "symbol": "BTC-USDT",
        "binance_symbol": "BTCUSDT",
        "interval": "1h",
        "requested_interval": "4h",
        "market_type": "perp",
        "mode": "missing_only",
        "requested_start": _dt(2026, 1, 1),
        "requested_end": _dt(2026, 2, 1),
        "status": "running",
        "progress_pct": 42.5,
        "cursor_open_time": _dt(2026, 1, 10),
        "expected_candles": 744,
        "candles_fetched": 300,
        "candles_inserted": 295,
        "candles_skipped": 5,
        "gaps_remaining": [["2026-01-10T00:00:00+00:00", "2026-02-01T00:00:00+00:00"]],
        "error": None,
        "requested_by": "operator",
        "correlation_id": "corr-1",
    }
    job = repository._row_to_job(mapping)
    assert job.id == "abc"
    assert job.interval == "1h"
    assert job.requested_interval == "4h"
    assert job.progress_pct == 42.5
    assert job.status == "running"
    assert job.status not in BackfillStatus.TERMINAL
    assert job.candles_inserted == 295


# --- interior-gap detection (count-gated) -------------------------------------


class _BoomSession:
    async def execute(self, *_a: Any, **_k: Any) -> Any:
        raise AssertionError("interior scan should be skipped for a dense series")


class _InteriorSession:
    """Returns interior-gap rows for the find_interior_gaps LEAD-window query."""

    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    async def execute(self, *_a: Any, **_k: Any) -> _FakeResult:
        return _FakeResult(self._rows)


@pytest.mark.asyncio
async def test_all_gaps_dense_series_skips_interior_scan() -> None:
    svc = _service(coverage_row=(None, None, 0))
    # 4 days of 1h = 96 candles between first and last; dense count = 96 + 1 = 97.
    cov = LocalCoverage(first_open_time=_dt(2026, 1, 1), last_open_time=_dt(2026, 1, 5), candle_count=97)
    resolved = ResolvedRange(start=_dt(2026, 1, 1), end=_dt(2026, 1, 5), gaps=())
    gaps = await svc._all_gaps(_BoomSession(), "binance", "BTC-USDT", "1h", cov, resolved)  # noqa: SLF001
    assert gaps == ()  # dense → no interior scan (would raise) → no gaps


@pytest.mark.asyncio
async def test_all_gaps_includes_interior_holes_when_sparse() -> None:
    svc = _service(coverage_row=(None, None, 0))
    cov = LocalCoverage(first_open_time=_dt(2026, 1, 1), last_open_time=_dt(2026, 1, 5), candle_count=90)  # < 97
    resolved = ResolvedRange(start=_dt(2026, 1, 1), end=_dt(2026, 1, 5), gaps=())
    # one interior hole: present_before=Jan-02 00:00, present_after=Jan-03 00:00 → missing (Jan-02 01:00, Jan-03)
    session = _InteriorSession([(_dt(2026, 1, 2), _dt(2026, 1, 3))])
    gaps = await svc._all_gaps(session, "binance", "BTC-USDT", "1h", cov, resolved)  # noqa: SLF001
    assert len(gaps) == 1
    assert gaps[0].start == datetime(2026, 1, 2, 1, tzinfo=UTC)  # present_before + 1h
    assert gaps[0].end == _dt(2026, 1, 3)
