"""Operator backtest dispatcher + the per-job execution.

``execute_backtest`` is the testable core: it builds the engine config from the
job's reproducibility envelope (baseline config + optional research overrides),
loads candles/funding via injected loaders, runs the in-process engine, and
derives the persisted result shape. All I/O is injected so it unit-tests with
fakes and the real evaluator — no DB, no network.

``BacktestWorker`` is the background dispatcher (same shape as the backfill
worker): reclaim stale → claim ``FOR UPDATE SKIP LOCKED`` → run in a child task
→ persist result + mark terminal.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from backtest_engine_svc.jobs import repository
from backtest_engine_svc.jobs.metrics import (
    avg_trade,
    build_warnings,
    drawdown_curve,
    long_short_breakdown,
    per_regime_breakdown,
    return_pct,
    total_fees_and_slippage,
)
from backtest_engine_svc.jobs.models import BacktestJob, BacktestJobStatus
from backtest_engine_svc.runner import (
    FUNDING_ARB_FAMILY,
    LIQUIDATION_CASCADE_FAMILY,
    PAIRS_TRADING_FAMILY,
    PERP_SPOT_BASIS_FAMILY,
    BacktestConfig,
    BacktestResult,
    Candle,
    run_backtest,
)
from platform_observability import get_logger

logger = get_logger(__name__)

_MIN_CANDLES = 10
INTERVAL_SECONDS: dict[str, int] = {
    "1m": 60,
    "5m": 300,
    "15m": 900,
    "1h": 3600,
    "4h": 14400,
    "1d": 86400,
}

# Loaders return (candle dicts, fallback_source): the dashboard candle dict
# shape (timestamp/open/high/low/close/volume) plus the finer interval the
# bars were aggregated from — None when native rows served the window.
LoadCandles = Callable[..., Awaitable[tuple[list[dict[str, Any]], str | None]]]
LoadFunding = Callable[..., Awaitable[list[dict[str, Any]]]]
RunEngine = Callable[..., BacktestResult]


@dataclass(frozen=True)
class ExecOutcome:
    """Result of executing one backtest job."""

    status: str  # completed | failed
    error: str | None
    result_fields: dict[str, Any] | None
    trades: list[dict[str, Any]] | None


def _dicts_to_candles(rows: list[dict[str, Any]]) -> list[Candle]:
    return [
        Candle(
            timestamp=str(r["timestamp"]),
            open=float(r["open"]),
            high=float(r["high"]),
            low=float(r["low"]),
            close=float(r["close"]),
            volume=float(r.get("volume", 0.0)),
        )
        for r in rows
    ]


def _expected_candles(job: BacktestJob) -> int:
    secs = INTERVAL_SECONDS.get(job.interval)
    if not secs:
        return 0
    span = (job.end_ts - job.start_ts).total_seconds()
    return int(span // secs) if span > 0 else 0


async def execute_backtest(
    job: BacktestJob,
    *,
    load_candles: LoadCandles,
    load_funding: LoadFunding,
    run_engine: RunEngine = run_backtest,
    status_label: str = "",
) -> ExecOutcome:
    """Load data, run the engine in-process, and derive the persisted result."""
    params = {**job.config_snapshot, **(job.overrides or {})}
    config = BacktestConfig(
        strategy_family=job.strategy_family,
        strategy_params=params,
        symbol=job.symbol,
        initial_capital=job.initial_capital,
        slippage_bps=job.slippage_bps,
        fee_rate_bps=job.fee_rate_bps,
    )

    candles_raw, fallback_source = await load_candles(
        symbol=job.symbol, interval=job.interval, start=job.start_ts, end=job.end_ts, exchange=job.exchange
    )
    if len(candles_raw) < _MIN_CANDLES:
        return ExecOutcome(
            "failed",
            f"insufficient candles ({len(candles_raw)}) for {job.symbol} {job.interval} in the requested window",
            None,
            None,
        )
    candles = _dicts_to_candles(candles_raw)
    fallback_notes: list[str] = []
    if fallback_source is not None:
        fallback_notes.append(
            f"{job.interval} bars aggregated on the fly from stored {fallback_source} candles "
            "(native coverage insufficient for the window)"
        )

    partner: list[Candle] | None = None
    funding: list[dict[str, Any]] | None = None
    try:
        if job.strategy_family in (FUNDING_ARB_FAMILY, LIQUIDATION_CASCADE_FAMILY):
            funding = await load_funding(symbol=job.symbol, start=job.start_ts, end=job.end_ts)
        elif job.strategy_family == PAIRS_TRADING_FAMILY:
            partner_symbol = str(params.get("partner_symbol", ""))
            if not partner_symbol:
                return ExecOutcome("failed", "pairs_trading requires partner_symbol in config", None, None)
            partner_raw, partner_fallback = await load_candles(
                symbol=partner_symbol, interval=job.interval, start=job.start_ts, end=job.end_ts, exchange=job.exchange
            )
            partner = _dicts_to_candles(partner_raw)
            if partner_fallback is not None:
                fallback_notes.append(f"partner {partner_symbol} bars aggregated from {partner_fallback}")
        elif job.strategy_family == PERP_SPOT_BASIS_FAMILY:
            spot_raw, spot_fallback = await load_candles(
                symbol=job.symbol, interval=job.interval, start=job.start_ts, end=job.end_ts, exchange="binance_spot"
            )
            partner = _dicts_to_candles(spot_raw)
            if spot_fallback is not None:
                fallback_notes.append(f"spot leg bars aggregated from {spot_fallback}")
    except Exception as exc:  # data-load failure is a job failure, not a crash
        return ExecOutcome("failed", f"data load failed: {exc!s}"[:500], None, None)

    try:
        result = run_engine(candles, config, partner_candles=partner, funding_rates=funding)
    except ValueError as exc:
        return ExecOutcome("failed", str(exc)[:500], None, None)

    result_fields, trades = _derive_result(
        job, result, status_label=status_label, actual_candles=len(candles), extra_warnings=fallback_notes
    )
    return ExecOutcome(BacktestJobStatus.COMPLETED, None, result_fields, trades)


def _derive_result(
    job: BacktestJob,
    result: BacktestResult,
    *,
    status_label: str,
    actual_candles: int,
    extra_warnings: list[str] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    ev = result.evaluation
    long_b, short_b = long_short_breakdown(result.trades)
    fees, slippage = total_fees_and_slippage(result.trades)
    dd_curve = drawdown_curve(result.equity_curve)
    regime = per_regime_breakdown(result.trades, None)  # per-regime deferred to v2 (no regime context wired)

    expected = _expected_candles(job)
    warnings = list(extra_warnings or []) + build_warnings(
        total_trades=ev.total_trades,
        expected_candles=expected,
        actual_candles=actual_candles,
        coverage_gaps=0,
        data_stale=False,
        status_label=status_label,
        window_valid=job.end_ts > job.start_ts,
    )

    result_fields = repository.result_fields_json(
        {
            "total_trades": ev.total_trades,
            "net_pnl": ev.net_pnl,
            "return_pct": return_pct(ev.net_pnl, job.initial_capital),
            "sharpe_ratio": ev.sharpe_ratio,
            "sortino_ratio": ev.sortino_ratio,
            "max_drawdown_pct": ev.max_drawdown_pct,
            "win_rate": ev.win_rate,
            "profit_factor": ev.profit_factor,
            "avg_trade": avg_trade(ev.net_pnl, ev.total_trades),
            "fees_paid": fees,
            "slippage_paid": slippage,
            "long_count": long_b.count,
            "short_count": short_b.count,
            "long_pnl": long_b.pnl,
            "short_pnl": short_b.pnl,
            "final_equity": result.final_equity,
            "equity_curve": [[ts, eq] for ts, eq in result.equity_curve],
            "drawdown_curve": [[ts, dd] for ts, dd in dd_curve],
            "per_regime": regime,
            "warnings": warnings,
        }
    )
    trades = [
        {
            "seq": i,
            "direction": t.direction,
            "entry_at": t.entry_at,
            "entry_price": t.entry_price,
            "exit_at": t.exit_at,
            "exit_price": t.exit_price,
            "quantity": t.quantity,
            "pnl": t.pnl,
            "fee": t.fee,
            "slippage_bps": t.slippage_bps,
            "exit_reason": t.exit_reason,
        }
        for i, t in enumerate(result.trades)
    ]
    return result_fields, trades


class BacktestWorker:
    """Background dispatcher running queued backtest jobs in-process."""

    def __init__(
        self,
        *,
        session_factory,
        clock,
        load_candles: LoadCandles,
        load_funding: LoadFunding,
        max_concurrent_jobs: int = 2,
        poll_interval_s: float = 2.0,
        lease_seconds: float = 300.0,
    ) -> None:
        self._session_factory = session_factory
        self._clock = clock
        self._load_candles = load_candles
        self._load_funding = load_funding
        self._poll_interval_s = poll_interval_s
        self._lease_seconds = lease_seconds
        self._job_slots = asyncio.Semaphore(max_concurrent_jobs)
        self._stopped = asyncio.Event()
        self._loop_task: asyncio.Task[None] | None = None
        self._children: set[asyncio.Task[None]] = set()

    async def start(self) -> None:
        self._stopped.clear()
        self._loop_task = asyncio.create_task(self._run_loop())
        logger.info("backtest_worker_started")

    async def stop(self) -> None:
        self._stopped.set()
        if self._loop_task is not None:
            self._loop_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._loop_task
        for child in list(self._children):
            child.cancel()
        logger.info("backtest_worker_stopped")

    async def _run_loop(self) -> None:
        while not self._stopped.is_set():
            try:
                await self._tick()
            except Exception as exc:
                logger.warning("backtest_worker_tick_error", error=str(exc))
            await asyncio.sleep(self._poll_interval_s)

    async def _tick(self) -> None:
        now = self._clock.now()
        async with self._session_factory() as session:
            reclaimed = await repository.reclaim_stale(session, now=now)
        if reclaimed:
            logger.info("backtest_jobs_reclaimed", count=reclaimed)

        while not self._stopped.is_set():
            try:
                await asyncio.wait_for(self._job_slots.acquire(), timeout=0.001)
            except TimeoutError:
                break
            async with self._session_factory() as session:
                job = await repository.claim_next_queued(
                    session, now=self._clock.now(), lease_seconds=self._lease_seconds
                )
            if job is None:
                self._job_slots.release()
                break
            child = asyncio.create_task(self._run_job_guarded(job))
            self._children.add(child)
            child.add_done_callback(self._children.discard)

    async def _run_job_guarded(self, job: BacktestJob) -> None:
        try:
            outcome = await execute_backtest(
                job,
                load_candles=self._load_candles,
                load_funding=self._load_funding,
                status_label=str(job.model_dependencies.get("status_label", "")),
            )
            async with self._session_factory() as session:
                if await repository.get_status(session, job.id) != BacktestJobStatus.RUNNING:
                    return  # cancelled / reclaimed — don't clobber
                result_id: str | None = None
                if outcome.status == BacktestJobStatus.COMPLETED and outcome.result_fields is not None:
                    result_id = await repository.persist_result(
                        session, job_id=job.id, result_fields=outcome.result_fields, trades=outcome.trades or []
                    )
                await repository.mark_terminal(
                    session,
                    job.id,
                    status=outcome.status,
                    error=outcome.error,
                    now=self._clock.now(),
                    result_id=result_id,
                )
            logger.info("backtest_job_finished", job_id=job.id, status=outcome.status)
        except Exception as exc:
            logger.warning("backtest_job_crashed", job_id=job.id, error=str(exc))
            with contextlib.suppress(Exception):
                async with self._session_factory() as session:
                    await repository.mark_terminal(
                        session,
                        job.id,
                        status=BacktestJobStatus.FAILED,
                        error=f"worker crash: {exc!s}"[:500],
                        now=self._clock.now(),
                    )
        finally:
            self._job_slots.release()
