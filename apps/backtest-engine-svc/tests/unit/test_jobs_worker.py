"""Unit tests for execute_backtest orchestration (fakes + real evaluator)."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from backtest_engine_svc.jobs.models import BacktestJob, BacktestJobStatus
from backtest_engine_svc.jobs.worker import execute_backtest
from backtest_engine_svc.runner import BacktestConfig, BacktestResult, Candle
from evaluation_svc.metrics import TradeRecord, evaluate_trades


def _job(family: str = "tsmom", *, params: dict[str, Any] | None = None, symbol: str = "BTC-USDT") -> BacktestJob:
    return BacktestJob(
        id="job-1",
        idempotency_key="k",
        strategy_id="tsmom-btc-v1",
        strategy_family=family,
        strategy_version="1.0.0",
        config_source="baseline",
        config_snapshot=params or {"lookback_bars": 30},
        overrides=None,
        is_research_override=False,
        symbol=symbol,
        exchange="binance",
        market_type="perp",
        interval="1h",
        start_ts=datetime(2026, 1, 1, tzinfo=UTC),
        end_ts=datetime(2026, 1, 10, tzinfo=UTC),
        initial_capital=100_000.0,
        slippage_bps=5.0,
        fee_rate_bps=10.0,
        leverage=1.0,
        execution_model="fill_simulator",
        code_git_sha="abc",
        engine_version="0.1.0",
        data_policy="available_only",
        status="running",
        progress_pct=0.0,
        error=None,
        requested_by="operator",
    )


def _candle_dicts(n: int) -> list[dict[str, Any]]:
    base = datetime(2026, 1, 1, tzinfo=UTC).timestamp()
    return [
        {
            "timestamp": datetime.fromtimestamp(base + i * 3600, tz=UTC).isoformat(),
            "open": 100.0,
            "high": 101.0,
            "low": 99.0,
            "close": 100.0 + i,
            "volume": 10.0,
        }
        for i in range(n)
    ]


def _fake_engine_with_trades(trades: list[TradeRecord]) -> Any:
    def run_engine(candles: list[Candle], config: BacktestConfig, *, partner_candles=None, funding_rates=None):
        return BacktestResult(
            run_id=str(uuid.uuid4()),
            config=config,
            trades=trades,
            evaluation=evaluate_trades(trades=trades, initial_capital=config.initial_capital),
            equity_curve=[(c.timestamp, config.initial_capital) for c in candles],
            final_equity=config.initial_capital + sum(t.pnl - t.fee for t in trades),
        )

    return run_engine


def _loader(rows: list[dict[str, Any]], fallback_source: str | None = None):
    async def load_candles(**_: Any) -> tuple[list[dict[str, Any]], str | None]:
        return rows, fallback_source

    return load_candles


async def _no_funding(**_: Any) -> list[dict[str, Any]]:
    return []


def _trade(direction: str, pnl: float) -> TradeRecord:
    return TradeRecord(
        symbol="BTC-USDT",
        direction=direction,
        entry_price=100.0,
        exit_price=110.0,
        quantity=1.0,
        pnl=pnl,
        fee=1.0,
        slippage_bps=5.0,
        entry_at="2026-01-02T00:00:00+00:00",
        exit_at="2026-01-03T00:00:00+00:00",
        exit_reason="signal",
    )


@pytest.mark.asyncio
async def test_execute_completes_and_derives_result() -> None:
    trades = [_trade("long", 50.0), _trade("short", -10.0)]
    outcome = await execute_backtest(
        _job(),
        load_candles=_loader(_candle_dicts(30)),
        load_funding=_no_funding,
        run_engine=_fake_engine_with_trades(trades),
        status_label="LIVE",
    )
    assert outcome.status == BacktestJobStatus.COMPLETED
    assert outcome.result_fields is not None
    assert outcome.result_fields["total_trades"] == 2
    assert outcome.result_fields["long_count"] == 1
    assert outcome.result_fields["short_count"] == 1
    assert len(outcome.trades) == 2


@pytest.mark.asyncio
async def test_aggregation_fallback_lands_as_a_result_warning() -> None:
    # 15m has no native rows and 5m history starts 2026-01-30 — when the
    # loader aggregates from a finer interval, the result must say so.
    trades = [_trade("long", 50.0)]
    outcome = await execute_backtest(
        _job(),
        load_candles=_loader(_candle_dicts(30), fallback_source="1m"),
        load_funding=_no_funding,
        run_engine=_fake_engine_with_trades(trades),
        status_label="LIVE",
    )
    assert outcome.status == BacktestJobStatus.COMPLETED
    warnings = json.loads(outcome.result_fields["warnings"])
    assert any("aggregated on the fly from stored 1m" in w for w in warnings)


@pytest.mark.asyncio
async def test_execute_insufficient_candles_fails() -> None:
    outcome = await execute_backtest(
        _job(),
        load_candles=_loader(_candle_dicts(5)),
        load_funding=_no_funding,
        run_engine=_fake_engine_with_trades([]),
    )
    assert outcome.status == BacktestJobStatus.FAILED
    assert "insufficient candles" in (outcome.error or "")


@pytest.mark.asyncio
async def test_execute_engine_value_error_fails() -> None:
    def boom(*_a: Any, **_k: Any):
        raise ValueError("unknown strategy family: bogus")

    outcome = await execute_backtest(
        _job(family="bogus"),
        load_candles=_loader(_candle_dicts(30)),
        load_funding=_no_funding,
        run_engine=boom,
    )
    assert outcome.status == BacktestJobStatus.FAILED
    assert "unknown strategy family" in (outcome.error or "")


@pytest.mark.asyncio
async def test_execute_funding_family_loads_funding() -> None:
    called = {"funding": False}

    async def load_funding(**_: Any) -> list[dict[str, Any]]:
        called["funding"] = True
        return [{"funding_time": "2026-01-02T00:00:00+00:00", "funding_rate": 0.0001, "mark_price": None}]

    await execute_backtest(
        _job(family="funding_arb"),
        load_candles=_loader(_candle_dicts(30)),
        load_funding=load_funding,
        run_engine=_fake_engine_with_trades([_trade("long", 10.0)]),
    )
    assert called["funding"] is True


@pytest.mark.asyncio
async def test_execute_pairs_without_partner_fails() -> None:
    outcome = await execute_backtest(
        _job(family="pairs_trading", params={}),
        load_candles=_loader(_candle_dicts(30)),
        load_funding=_no_funding,
        run_engine=_fake_engine_with_trades([]),
    )
    assert outcome.status == BacktestJobStatus.FAILED
    assert "partner_symbol" in (outcome.error or "")
