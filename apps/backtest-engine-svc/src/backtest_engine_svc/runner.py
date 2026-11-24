"""Backtest replay engine — feeds historical candles through strategy evaluators.

Pure computation module: no database, no I/O. Accepts candle data and strategy
config, produces TradeRecords suitable for the evaluation engine.

Walk-forward validation and parameter sweep runners are also provided.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from evaluation_svc.metrics import (
    EvaluationReport,
    TradeRecord,
    evaluate_trades,
)
from paper_execution_svc.fill_simulator import FillSimulator, SimulatedFill
from platform_strategies.evaluators import (
    EVALUATOR_REGISTRY,
)
from platform_strategies.indicators import (
    compute_atr,
    compute_bbands,
    compute_ema,
    compute_macd,
    compute_rsi,
    compute_sma,
    compute_volume_sma,
)

from backtest_engine_svc.pairs_trading import (
    PairsTradingParams,
    simulate_pairs_trading,
)
from backtest_engine_svc.triple_barrier import (
    TripleBarrierConfig,
    arm_barriers,
)
from backtest_engine_svc.triple_barrier import (
    compute_atr as compute_atr_for_barriers,
)
from backtest_engine_svc.tsmom import (
    TsmomParams,
    simulate_tsmom,
)

# Strategy family key for pairs trading — handled by a dedicated
# dual-symbol code path rather than the per-bar EVALUATOR_REGISTRY.
PAIRS_TRADING_FAMILY = "pairs_trading"

# Strategy family key for time-series momentum — single-symbol but
# the entry/exit logic is bar-aggregated rather than per-bar, so it
# also bypasses the EVALUATOR_REGISTRY and runs through a dedicated
# simulator. See ``backtest_engine_svc.tsmom``.
TSMOM_FAMILY = "tsmom"


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Candle:
    """Single OHLCV candle."""

    timestamp: str  # ISO
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclass(frozen=True)
class BacktestConfig:
    """Configuration for a single backtest run."""

    strategy_family: str  # key into EVALUATOR_REGISTRY
    strategy_params: dict
    symbol: str
    initial_capital: float = 100_000.0
    slippage_bps: float = 5.0
    fee_rate_bps: float = 10.0
    fill_probability: float = 0.95
    max_open_positions: int = 1
    risk_free_rate: float = 0.0
    #: Venue the candles came from — drives execution semantics below.
    exchange: str = "binance"
    #: "close" (legacy: signal bar's close fills the order) or "next_open"
    #: (equities E3.1: decision at close, execution at the NEXT bar's open —
    #: the honest convention for session-gapped daily bars).
    execution_mode: str = "close"
    #: Equities E3.2: an overnight gap through SL/TP fills at the bar's
    #: OPEN, not at the barrier price (you cannot fill better than the
    #: first print). Off by default so crypto baselines stay byte-stable.
    gap_aware_exits: bool = False


@dataclass(frozen=True)
class BacktestResult:
    """Complete output of a backtest run."""

    run_id: str
    config: BacktestConfig
    trades: list[TradeRecord]
    evaluation: EvaluationReport
    equity_curve: list[tuple[str, float]]  # (timestamp, equity)
    final_equity: float


@dataclass(frozen=True)
class WalkForwardWindow:
    """A single train/test split result."""

    window_index: int
    train_start: str
    train_end: str
    test_start: str
    test_end: str
    train_evaluation: EvaluationReport
    test_evaluation: EvaluationReport


@dataclass(frozen=True)
class WalkForwardResult:
    """Walk-forward validation output."""

    run_id: str
    config: BacktestConfig
    windows: list[WalkForwardWindow]
    consistency_score: float  # ratio of profitable test windows
    avg_test_sharpe: float | None
    avg_test_pnl: float


@dataclass(frozen=True)
class SweepPoint:
    """Result at one point in a parameter sweep."""

    params: dict
    evaluation: EvaluationReport
    metric_value: float


@dataclass(frozen=True)
class ParameterSweepResult:
    """Parameter sweep output."""

    run_id: str
    base_config: BacktestConfig
    sweep_param: str
    sweep_values: list
    results: list[SweepPoint]
    best_params: dict
    best_metric_value: float


# ---------------------------------------------------------------------------
# Internal position tracking
# ---------------------------------------------------------------------------


@dataclass
class _OpenPosition:
    """Mutable position tracker used during replay."""

    position_id: str
    direction: str  # "long" or "short"
    entry_price: float
    quantity: float
    entry_at: str
    stop_loss: float | None
    take_profit: float | None
    entry_fee: float
    entry_slippage_bps: float
    # Set when ``exit_method='triple_barrier'`` — bar index of the
    # vertical (time) barrier per López de Prado §3.4. ``None`` for
    # the legacy fixed-pct path.
    time_barrier_idx: int | None = None


# ---------------------------------------------------------------------------
# Core replay engine
# ---------------------------------------------------------------------------


def run_backtest(
    candles: list[Candle],
    config: BacktestConfig,
    *,
    partner_candles: list[Candle] | None = None,
    regime_history: list[str] | None = None,
    regime_filter: frozenset[str] | None = None,
) -> BacktestResult:
    """Replay historical candles through a strategy evaluator.

    For per-symbol families (momentum, mean_reversion, breakout,
    trend_following) each candle is fed through an evaluator that
    emits long/short/close signals. For ``pairs_trading``, ``candles``
    is the y leg and ``partner_candles`` is the x leg — they are
    aligned by timestamp and dispatched to the dedicated dual-symbol
    simulator. ``tsmom`` runs through its own bar-aggregated simulator.

    For each candle (per-symbol path):

    1. Compute technical features from the candle history so far.
    2. Check stop-loss / take-profit on open positions.
    3. Run strategy evaluator to generate signals.
    4. Simulate fills via FillSimulator.
    5. Track equity curve.

    Returns a BacktestResult with trades and evaluation.
    """
    if config.strategy_family == PAIRS_TRADING_FAMILY:
        if partner_candles is None:
            raise ValueError(
                "pairs_trading requires partner_candles (the x leg)",
            )
        return _run_pairs_trading_backtest(
            y_candles=candles,
            x_candles=partner_candles,
            config=config,
            regime_history=regime_history,
            regime_filter=regime_filter,
        )

    if config.strategy_family == TSMOM_FAMILY:
        return _run_tsmom_backtest(
            candles=candles,
            config=config,
            regime_history=regime_history,
            regime_filter=regime_filter,
        )

    if config.strategy_family not in EVALUATOR_REGISTRY:
        raise ValueError(f"Unknown strategy family: {config.strategy_family}")

    # Regime gating for the generic-evaluator dispatch
    # families: breakout, momentum, mean_reversion, trend_following.
    # Same travel-together + length validation as the dedicated
    # simulators (PRs #49, #50, #52). The gate suppresses signal-driven
    # entries and signal-driven closes on non-matching bars; risk-driven
    # exits (SL / TP / time-barrier) and end-of-data force-close run
    # unconditionally because regime is a strategy-logic constraint,
    # not a risk constraint.
    use_regime_filter = regime_filter is not None and regime_history is not None
    if (regime_filter is None) != (regime_history is None):
        raise ValueError(
            "regime_filter and regime_history must both be provided or both omitted",
        )
    if use_regime_filter and regime_history is not None and len(regime_history) != len(candles):
        raise ValueError(
            f"regime_history length ({len(regime_history)}) must match candles length ({len(candles)})",
        )

    evaluator = EVALUATOR_REGISTRY[config.strategy_family]()
    fill_sim = FillSimulator(
        slippage_bps=config.slippage_bps,
        fee_rate_bps=config.fee_rate_bps,
        fill_probability=config.fill_probability,
    )

    # Triple-barrier exit method (López de Prado §3.4) is opt-in via
    # ``strategy_params['exit_method'] = 'triple_barrier'``. When
    # absent or set to ``'fixed_pct'`` the runner falls back to the
    # legacy stop_loss / take_profit emitted by the evaluator —
    # preserving backwards compatibility with v1 strategies.
    tb_config = _build_triple_barrier_config(config.strategy_params)

    run_id = str(uuid.uuid4())
    closes: list[float] = []
    highs: list[float] = []
    lows: list[float] = []
    volumes: list[float] = []

    open_positions: list[_OpenPosition] = []
    closed_trades: list[TradeRecord] = []
    equity = config.initial_capital
    equity_curve: list[tuple[str, float]] = []

    # E3.1 next_open mode: a decision made on bar i executes at bar i+1's
    # open. One slot each — while an entry is pending, later entry signals
    # are ignored (first decision wins; deterministic and order-realistic).
    # ``atr`` in the entry slot is the DECISION-bar ATR snapshot so barrier
    # geometry carries no lookahead; barriers re-anchor on the actual fill.
    pending_entry: tuple[Any, float | None] | None = None  # (signal, atr_at_decision)
    pending_close: Any | None = None  # close_long / close_short signal

    for bar_idx, candle in enumerate(candles):
        closes.append(candle.close)
        highs.append(candle.high)
        lows.append(candle.low)
        volumes.append(candle.volume)

        # --- Execute pending next_open orders at this bar's open (E3.1) ---
        # Resting orders fill at the first print; the day's range can then
        # stop the fresh position out in the SL/TP pass right below.
        if pending_close is not None:
            close_sig = pending_close
            pending_close = None
            target_dir = "long" if close_sig.direction == "close_long" else "short"
            for pos in list(open_positions):
                if pos.direction == target_dir:
                    exit_fill = fill_sim.simulate_market_fill(
                        side="sell" if target_dir == "long" else "buy",
                        quantity=Decimal(str(pos.quantity)),
                        reference_price=Decimal(str(candle.open)),
                    )
                    trade = _close_position(pos, exit_fill, candle.timestamp, "signal")
                    closed_trades.append(trade)
                    equity += trade.pnl - trade.fee
                    open_positions = [p for p in open_positions if p.position_id != pos.position_id]
        if pending_entry is not None and len(open_positions) < config.max_open_positions:
            entry_sig, atr_at_decision = pending_entry
            pending_entry = None
            position_budget = equity * 0.10
            if position_budget > 0 and candle.open > 0:
                tb_sl_p: float | None = None
                tb_tp_p: float | None = None
                tb_idx_p: int | None = None
                armable = True
                if tb_config is not None:
                    if atr_at_decision is None or atr_at_decision <= 0:
                        armable = False  # decision bar had no ATR — drop the order
                    else:
                        tb_tp_p, tb_sl_p, tb_idx_p = arm_barriers(
                            entry_price=candle.open,
                            atr_at_entry=atr_at_decision,
                            direction=entry_sig.direction,
                            config=tb_config,
                            entry_idx=bar_idx,
                        )
                if armable:
                    qty = position_budget / candle.open
                    entry_fill = fill_sim.simulate_market_fill(
                        side="buy" if entry_sig.direction == "long" else "sell",
                        quantity=Decimal(str(qty)),
                        reference_price=Decimal(str(candle.open)),
                    )
                    if tb_config is not None:
                        sl_p = tb_sl_p
                        tp_p = tb_tp_p
                    else:
                        sl_p = float(entry_sig.stop_loss) if entry_sig.stop_loss is not None else None
                        tp_p = float(entry_sig.take_profit) if entry_sig.take_profit is not None else None
                    open_positions.append(
                        _OpenPosition(
                            position_id=str(uuid.uuid4()),
                            direction=entry_sig.direction,
                            entry_price=float(entry_fill.fill_price),
                            quantity=float(entry_fill.quantity),
                            entry_at=candle.timestamp,
                            stop_loss=sl_p,
                            take_profit=tp_p,
                            entry_fee=float(entry_fill.fee),
                            entry_slippage_bps=float(entry_fill.slippage_bps),
                            time_barrier_idx=tb_idx_p,
                        )
                    )
                    equity -= float(entry_fill.fee)
        elif pending_entry is not None:
            pending_entry = None  # capacity taken while waiting — drop

        # --- Check SL/TP/time-barrier on open positions ---
        positions_to_close: list[tuple[_OpenPosition, str, float]] = []
        for pos in open_positions:
            # Time barrier (vertical) takes precedence over SL/TP for
            # the triple-barrier path: when the holding-period limit
            # is reached, exit at the bar's close regardless of where
            # the price barriers sit. See López de Prado §3.4.
            if pos.time_barrier_idx is not None and bar_idx >= pos.time_barrier_idx:
                positions_to_close.append((pos, "time_barrier", candle.close))
                continue
            if pos.direction == "long":
                if pos.stop_loss is not None and candle.low <= pos.stop_loss:
                    ref = min(candle.open, pos.stop_loss) if config.gap_aware_exits else pos.stop_loss
                    positions_to_close.append((pos, "stop_loss", ref))
                elif pos.take_profit is not None and candle.high >= pos.take_profit:
                    ref = max(candle.open, pos.take_profit) if config.gap_aware_exits else pos.take_profit
                    positions_to_close.append((pos, "take_profit", ref))
            elif pos.direction == "short":
                if pos.stop_loss is not None and candle.high >= pos.stop_loss:
                    ref = max(candle.open, pos.stop_loss) if config.gap_aware_exits else pos.stop_loss
                    positions_to_close.append((pos, "stop_loss", ref))
                elif pos.take_profit is not None and candle.low <= pos.take_profit:
                    ref = min(candle.open, pos.take_profit) if config.gap_aware_exits else pos.take_profit
                    positions_to_close.append((pos, "take_profit", ref))

        for pos, reason, exit_price in positions_to_close:
            exit_fill = fill_sim.simulate_market_fill(
                side="sell" if pos.direction == "long" else "buy",
                quantity=Decimal(str(pos.quantity)),
                reference_price=Decimal(str(exit_price)),
            )
            trade = _close_position(pos, exit_fill, candle.timestamp, reason)
            closed_trades.append(trade)
            equity += trade.pnl - trade.fee
            open_positions = [p for p in open_positions if p.position_id != pos.position_id]

        # --- Compute features ---
        features = _compute_features(closes, highs, lows, volumes, candle.close)

        # --- Regime gate ---
        # When the bar's regime is not in the filter set, skip strategy
        # signal evaluation entirely. Risk-driven exits (SL / TP /
        # time-barrier) above already ran. Equity is still marked to
        # market so the curve stays length-equal to candles.
        if (
            use_regime_filter and regime_history is not None and regime_history[bar_idx] not in regime_filter  # type: ignore[operator]
        ):
            unrealized = sum(_unrealized_pnl(p, candle.close) for p in open_positions)
            equity_curve.append((candle.timestamp, equity + unrealized))
            continue

        # --- Evaluate strategy ---
        signal = evaluator.evaluate(
            features=features,
            strategy_params={
                **config.strategy_params,
                "strategy_id": f"bt_{config.strategy_family}",
                "strategy_version": "1.0.0",
                "symbol": config.symbol,
            },
        )

        if signal is not None and config.execution_mode == "next_open":
            # E3.1: decision at this bar's close, execution at the NEXT
            # bar's open. ATR for barrier geometry is snapshotted at the
            # decision bar (no lookahead); the fill re-anchors barriers.
            if signal.direction in ("close_long", "close_short"):
                pending_close = signal
            elif (
                signal.direction in ("long", "short")
                and pending_entry is None
                and len(open_positions) < config.max_open_positions
            ):
                atr_snapshot: float | None = None
                if tb_config is not None:
                    atr_snapshot = compute_atr_for_barriers(highs, lows, closes, tb_config.atr_period)
                pending_entry = (signal, atr_snapshot)
        elif signal is not None:
            # Handle close signals
            if signal.direction in ("close_long", "close_short"):
                target_dir = "long" if signal.direction == "close_long" else "short"
                for pos in list(open_positions):
                    if pos.direction == target_dir:
                        exit_fill = fill_sim.simulate_market_fill(
                            side="sell" if target_dir == "long" else "buy",
                            quantity=Decimal(str(pos.quantity)),
                            reference_price=Decimal(str(candle.close)),
                        )
                        trade = _close_position(pos, exit_fill, candle.timestamp, "signal")
                        closed_trades.append(trade)
                        equity += trade.pnl - trade.fee
                        open_positions = [p for p in open_positions if p.position_id != pos.position_id]

            # Handle entry signals
            elif signal.direction in ("long", "short") and len(open_positions) < config.max_open_positions:
                # Size: use 10% of equity per position
                position_budget = equity * 0.10
                if position_budget > 0 and candle.close > 0:
                    # Triple-barrier path: derive SL/TP/time-barrier
                    # from the ATR at entry. If insufficient history is
                    # available to estimate ATR, skip this entry rather
                    # than silently fall back to fixed-pct.
                    tb_sl: float | None = None
                    tb_tp: float | None = None
                    tb_idx: int | None = None
                    if tb_config is not None:
                        atr_at_entry = compute_atr_for_barriers(highs, lows, closes, tb_config.atr_period)
                        if atr_at_entry is None or atr_at_entry <= 0:
                            # No ATR yet — defer this entry signal.
                            unrealized = sum(_unrealized_pnl(p, candle.close) for p in open_positions)
                            equity_curve.append((candle.timestamp, equity + unrealized))
                            continue
                        tb_tp, tb_sl, tb_idx = arm_barriers(
                            entry_price=candle.close,
                            atr_at_entry=atr_at_entry,
                            direction=signal.direction,
                            config=tb_config,
                            entry_idx=bar_idx,
                        )

                    qty = position_budget / candle.close

                    entry_fill = fill_sim.simulate_market_fill(
                        side="buy" if signal.direction == "long" else "sell",
                        quantity=Decimal(str(qty)),
                        reference_price=Decimal(str(candle.close)),
                    )

                    if tb_config is not None:
                        sl = tb_sl
                        tp = tb_tp
                    else:
                        sl = float(signal.stop_loss) if signal.stop_loss is not None else None
                        tp = float(signal.take_profit) if signal.take_profit is not None else None

                    pos = _OpenPosition(
                        position_id=str(uuid.uuid4()),
                        direction=signal.direction,
                        entry_price=float(entry_fill.fill_price),
                        quantity=float(entry_fill.quantity),
                        entry_at=candle.timestamp,
                        stop_loss=sl,
                        take_profit=tp,
                        entry_fee=float(entry_fill.fee),
                        entry_slippage_bps=float(entry_fill.slippage_bps),
                        time_barrier_idx=tb_idx,
                    )
                    open_positions.append(pos)
                    equity -= float(entry_fill.fee)

        # Record equity (mark open positions to market)
        unrealized = sum(_unrealized_pnl(p, candle.close) for p in open_positions)
        equity_curve.append((candle.timestamp, equity + unrealized))

    # Force-close remaining positions at last candle price
    if candles and open_positions:
        last_candle = candles[-1]
        for pos in open_positions:
            exit_fill = fill_sim.simulate_market_fill(
                side="sell" if pos.direction == "long" else "buy",
                quantity=Decimal(str(pos.quantity)),
                reference_price=Decimal(str(last_candle.close)),
            )
            trade = _close_position(pos, exit_fill, last_candle.timestamp, "timeout")
            closed_trades.append(trade)
            equity += trade.pnl - trade.fee

    # Evaluate
    evaluation = evaluate_trades(
        trades=closed_trades,
        initial_capital=config.initial_capital,
        risk_free_rate=config.risk_free_rate,
    )

    return BacktestResult(
        run_id=run_id,
        config=config,
        trades=closed_trades,
        evaluation=evaluation,
        equity_curve=equity_curve,
        final_equity=equity,
    )


# ---------------------------------------------------------------------------
# Walk-forward validation
# ---------------------------------------------------------------------------


def _compute_warmup_bars_for_family(config: BacktestConfig) -> int:
    """Derive the indicator-warmup bar count for ``config.strategy_family``.

    This is the number of bars the simulator's rolling indicators need
    to compute their first valid value. Used by ``run_walk_forward`` to
    extend the test segment backwards by ``warmup_bars`` so long-warmup
    strategies on short test windows can fire signals starting at the
    actual test boundary.

    Trades fired during the warmup region are filtered out — they do
    NOT count toward the test_evaluation. Only trades whose entry bar
    lies at or after the actual test_start_idx are kept. This preserves
    out-of-sample purity: the rolling indicators see only past data
    (their windows are exclusive of the current bar by design), and
    trades from the warmup region are not part of the test result.

    Without this, a long-warmup strategy on a short test window produces
    no trades at all, because its indicators never become valid.
    """
    params = config.strategy_params or {}
    family = config.strategy_family

    if family == PAIRS_TRADING_FAMILY:
        # Pairs needs ~2× the cointegration test window for clean stats.
        return int(params.get("lookback_bars", 60)) * 2
    if family == TSMOM_FAMILY:
        return int(params.get("lookback_bars", 30))
    # Generic-evaluator families (breakout/momentum/etc.) — conservative 200-bar default.
    return 200


def _filter_trades_to_test_region(
    test_result: BacktestResult,
    extended_test_candles: list[Candle],
    actual_test_start_idx: int,
) -> BacktestResult:
    """Build a new ``BacktestResult`` keeping only trades whose entry bar
    is at or after ``actual_test_start_idx`` within ``extended_test_candles``.

    The simulator stamped ``TradeRecord.entry_at`` with
    ``candles[entry_idx].timestamp`` at the time of conversion. We
    filter trades by comparing ``entry_at`` to the timestamp of the
    actual test-start bar — that timestamp is the bar boundary
    separating warmup region (index < actual_test_start_idx) from the
    actual test region (index >= actual_test_start_idx).

    The filtered ``test_evaluation`` is recomputed from the kept trades
    via ``evaluate_trades`` so all metrics (net_pnl, sharpe, max_dd,
    consistency-related fields) reflect ONLY the actual test region.

    The equity curve is trimmed to the actual test region as well, with
    equity rebased so the first equity-curve point equals
    ``initial_capital``. This is consistent with "the test evaluation
    is what the strategy would look like if started fresh at the test
    boundary with ``initial_capital``".
    """
    if actual_test_start_idx <= 0:
        # No warmup region — no filtering needed.
        return test_result

    if actual_test_start_idx >= len(extended_test_candles):
        # Edge case: actual test region is empty.
        empty_eval = evaluate_trades(
            trades=[],
            initial_capital=test_result.config.initial_capital,
            risk_free_rate=test_result.config.risk_free_rate,
        )
        return BacktestResult(
            run_id=test_result.run_id,
            config=test_result.config,
            trades=[],
            evaluation=empty_eval,
            equity_curve=[],
            final_equity=test_result.config.initial_capital,
        )

    boundary_ts = extended_test_candles[actual_test_start_idx].timestamp
    kept_trades = [t for t in test_result.trades if t.entry_at >= boundary_ts]

    filtered_eval = evaluate_trades(
        trades=kept_trades,
        initial_capital=test_result.config.initial_capital,
        risk_free_rate=test_result.config.risk_free_rate,
    )

    # Trim equity curve to actual test region; rebase to initial_capital
    # at the first kept bar to match "fresh test" semantics. The trade
    # pnls drive the equity rebuild, so we recompute the curve from
    # kept_trades rather than slicing the warmup-tainted curve.
    test_region_timestamps = [c.timestamp for c in extended_test_candles[actual_test_start_idx:]]
    initial = test_result.config.initial_capital
    # Build equity curve: marks-to-equity at the trade-exit moment.
    eq_by_ts: dict[str, float] = dict.fromkeys(test_region_timestamps, initial)
    running_equity = initial
    ts_to_idx = {ts: i for i, ts in enumerate(test_region_timestamps)}
    for trade in kept_trades:
        # Recover net pnl (gross - fee) per trade.
        net_pnl = trade.pnl - trade.fee
        running_equity += net_pnl
        exit_idx = ts_to_idx.get(trade.exit_at)
        if exit_idx is None:
            continue
        # Mark this and all subsequent bars at the new running equity.
        for j in range(exit_idx, len(test_region_timestamps)):
            eq_by_ts[test_region_timestamps[j]] = running_equity
    new_equity_curve: list[tuple[str, float]] = [(ts, eq_by_ts[ts]) for ts in test_region_timestamps]

    return BacktestResult(
        run_id=test_result.run_id,
        config=test_result.config,
        trades=kept_trades,
        evaluation=filtered_eval,
        equity_curve=new_equity_curve,
        final_equity=running_equity,
    )


def run_walk_forward(
    candles: list[Candle],
    config: BacktestConfig,
    n_windows: int = 5,
    train_pct: float = 0.70,
    *,
    warmup_bars: int | None = None,
    partner_candles: list[Candle] | None = None,
    regime_history: list[str] | None = None,
    regime_filter: frozenset[str] | None = None,
) -> WalkForwardResult:
    """Walk-forward validation: split data into train/test windows.

    Divides candles into n_windows overlapping segments. For each:
    - Train on the first train_pct of the window
    - Test on the remaining portion
    - Evaluate both independently

    For ``pairs_trading`` ``partner_candles`` is the x-leg series. It is
    sliced by the same indices as ``candles`` (caller must pre-align them
    by timestamp).

    Returns consistency score (fraction of profitable test windows).
    """
    run_id = str(uuid.uuid4())
    total = len(candles)
    window_size = total // n_windows

    if window_size < 20:
        raise ValueError(f"Not enough candles ({total}) for {n_windows} windows")

    if config.strategy_family == PAIRS_TRADING_FAMILY:
        if partner_candles is None:
            raise ValueError(
                "pairs_trading walk-forward requires partner_candles (the x leg)",
            )
        if len(partner_candles) != total:
            raise ValueError(
                f"partner_candles length ({len(partner_candles)}) must match "
                f"candles length ({total}); align by timestamp before calling",
            )

    # Tier 1 regime gating: the two args travel together, and history
    # must be index-parallel to candles. Routes layer already validates
    # for HTTP callers; this is the safety net for direct callers.
    use_regime_filter = regime_filter is not None and regime_history is not None
    if (regime_filter is None) != (regime_history is None):
        raise ValueError(
            "regime_filter and regime_history must both be provided or both omitted",
        )
    if regime_history is not None and len(regime_history) != total:
        raise ValueError(
            f"regime_history length ({len(regime_history)}) must match candles length ({total})",
        )

    windows: list[WalkForwardWindow] = []

    # Auto-derive warmup_bars if caller didn't supply it. This makes
    # the WF infrastructure transparent to family-specific warmup
    # requirements without forcing every caller to know the formula.
    # Backward compat: caller can pass warmup_bars=0 to force the old
    # behavior; default of None triggers auto-derivation.
    if warmup_bars is None:
        warmup_bars = _compute_warmup_bars_for_family(config)
    if warmup_bars < 0:
        raise ValueError(f"warmup_bars must be >= 0, got {warmup_bars}")

    for i in range(n_windows):
        start = i * window_size
        end = min(start + window_size, total)
        if i == n_windows - 1:
            end = total  # last window gets remainder

        split = start + int((end - start) * train_pct)
        train_candles = candles[start:split]
        test_candles = candles[split:end]

        if len(train_candles) < 10 or len(test_candles) < 5:
            continue

        # WARMUP-EXTENDED TEST SEGMENT (2026-05-12 methodology fix).
        # The test segment is extended backwards by ``warmup_bars`` so
        # the simulator's rolling indicators can warm up before the
        # actual test boundary. Trades fired during the warmup region
        # are FILTERED OUT downstream — only trades at-or-after the
        # actual test_start_idx count toward test_evaluation.
        #
        # No look-ahead leakage: rolling indicators use exclusive
        # windows of past data only (same as production), and the
        # filter removes any trade whose entry bar is in the warmup
        # region. Effectively the simulator gets "data context to
        # initialise its indicators" without contaminating the test
        # result with warmup-region trades.
        ext_test_start_in_global = max(0, split - warmup_bars)
        actual_test_start_idx = split - ext_test_start_in_global
        ext_test_candles = candles[ext_test_start_in_global:end]

        train_partner: list[Candle] | None = None
        ext_test_partner: list[Candle] | None = None
        if partner_candles is not None:
            train_partner = partner_candles[start:split]
            ext_test_partner = partner_candles[ext_test_start_in_global:end]

        # Slice regime_history index-parallel to candles. Filter is
        # window-invariant — the same set governs every window.
        train_regime: list[str] | None = None
        ext_test_regime: list[str] | None = None
        if use_regime_filter and regime_history is not None:
            train_regime = regime_history[start:split]
            ext_test_regime = regime_history[ext_test_start_in_global:end]

        train_result = run_backtest(
            train_candles,
            config,
            partner_candles=train_partner,
            regime_history=train_regime,
            regime_filter=regime_filter,
        )
        raw_test_result = run_backtest(
            ext_test_candles,
            config,
            partner_candles=ext_test_partner,
            regime_history=ext_test_regime,
            regime_filter=regime_filter,
        )
        test_result = _filter_trades_to_test_region(
            raw_test_result,
            ext_test_candles,
            actual_test_start_idx,
        )

        windows.append(
            WalkForwardWindow(
                window_index=i,
                train_start=train_candles[0].timestamp,
                train_end=train_candles[-1].timestamp,
                test_start=test_candles[0].timestamp,
                test_end=test_candles[-1].timestamp,
                train_evaluation=train_result.evaluation,
                test_evaluation=test_result.evaluation,
            )
        )

    profitable_tests = sum(1 for w in windows if w.test_evaluation.net_pnl > 0)
    consistency = profitable_tests / len(windows) if windows else 0.0

    test_sharpes = [w.test_evaluation.sharpe_ratio for w in windows if w.test_evaluation.sharpe_ratio is not None]
    avg_sharpe = sum(test_sharpes) / len(test_sharpes) if test_sharpes else None
    avg_pnl = sum(w.test_evaluation.net_pnl for w in windows) / len(windows) if windows else 0.0

    return WalkForwardResult(
        run_id=run_id,
        config=config,
        windows=windows,
        consistency_score=consistency,
        avg_test_sharpe=avg_sharpe,
        avg_test_pnl=avg_pnl,
    )


# ---------------------------------------------------------------------------
# Parameter sweep
# ---------------------------------------------------------------------------


def run_parameter_sweep(
    candles: list[Candle],
    base_config: BacktestConfig,
    sweep_param: str,
    sweep_values: list,
    optimization_metric: str = "sharpe_ratio",
) -> ParameterSweepResult:
    """Run backtests across a range of parameter values.

    Sweeps sweep_param across sweep_values, running a full backtest for each.
    Returns results sorted by optimization_metric.
    """
    run_id = str(uuid.uuid4())
    results: list[SweepPoint] = []

    for value in sweep_values:
        params = {**base_config.strategy_params, sweep_param: value}
        config = BacktestConfig(
            strategy_family=base_config.strategy_family,
            strategy_params=params,
            symbol=base_config.symbol,
            initial_capital=base_config.initial_capital,
            slippage_bps=base_config.slippage_bps,
            fee_rate_bps=base_config.fee_rate_bps,
            fill_probability=base_config.fill_probability,
            max_open_positions=base_config.max_open_positions,
            risk_free_rate=base_config.risk_free_rate,
        )

        bt_result = run_backtest(candles, config)
        metric_value = _extract_metric(bt_result.evaluation, optimization_metric)

        results.append(
            SweepPoint(
                params=params,
                evaluation=bt_result.evaluation,
                metric_value=metric_value,
            )
        )

    # Sort descending by metric (higher is better for sharpe, PF, etc.)
    results.sort(key=lambda r: r.metric_value, reverse=True)

    best = results[0] if results else None

    return ParameterSweepResult(
        run_id=run_id,
        base_config=base_config,
        sweep_param=sweep_param,
        sweep_values=sweep_values,
        results=results,
        best_params=best.params if best else {},
        best_metric_value=best.metric_value if best else 0.0,
    )


# ---------------------------------------------------------------------------
# Feature computation
# ---------------------------------------------------------------------------


def _compute_features(
    closes: list[float],
    highs: list[float],
    lows: list[float],
    volumes: list[float],
    current_close: float,
) -> dict[str, float]:
    """Compute all technical features from accumulated OHLCV history."""
    features: dict[str, float] = {"close": current_close}

    sma_20 = compute_sma(closes, 20)
    if sma_20 is not None:
        features["sma_20"] = sma_20

    sma_50 = compute_sma(closes, 50)
    if sma_50 is not None:
        features["sma_50"] = sma_50

    ema_12 = compute_ema(closes, 12)
    if ema_12 is not None:
        features["ema_12"] = ema_12

    rsi = compute_rsi(closes, 14)
    if rsi is not None:
        features["rsi_14"] = rsi

    atr = compute_atr(highs, lows, closes, 14)
    if atr is not None:
        features["atr_14"] = atr

    bbands = compute_bbands(closes, 20, 2.0)
    if bbands is not None:
        features["bb_upper"] = bbands["upper"]
        features["bb_lower"] = bbands["lower"]
        features["bb_pct_b"] = bbands["pct_b"]

    macd = compute_macd(closes, 12, 26, 9)
    if macd is not None:
        features["macd"] = macd["macd"]
        features["macd_signal"] = macd["signal"]
        features["macd_histogram"] = macd["histogram"]

    vol_sma = compute_volume_sma(volumes, 20)
    if vol_sma is not None and vol_sma > 0 and volumes:
        features["volume_ratio"] = volumes[-1] / vol_sma

    return features


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _build_triple_barrier_config(strategy_params: dict[str, Any]) -> TripleBarrierConfig | None:
    """Return a :class:`TripleBarrierConfig` when the strategy has opted
    in via ``exit_method='triple_barrier'``, else ``None``.

    Per López de Prado §3.4 the parameters are:

    - ``atr_period``: rolling window for the volatility estimate.
    - ``pt_atr_mult`` / ``sl_atr_mult``: barrier widths in ATR-multiples
      of the entry price (so they adapt to volatility regime).
    - ``max_holding_bars``: vertical (time) barrier in bars.

    Defaults match :class:`TripleBarrierConfig`. Unknown ``exit_method``
    values fall through to the legacy fixed-pct path so misconfigured
    strategies degrade gracefully rather than crash mid-backtest.
    """
    method = str(strategy_params.get("exit_method", "fixed_pct"))
    if method != "triple_barrier":
        return None
    return TripleBarrierConfig(
        atr_period=int(strategy_params.get("atr_period", 14)),
        pt_atr_mult=float(strategy_params.get("pt_atr_mult", 2.0)),
        sl_atr_mult=float(strategy_params.get("sl_atr_mult", 1.5)),
        max_holding_bars=int(strategy_params.get("max_holding_bars", 48)),
    )


def _close_position(
    pos: _OpenPosition,
    exit_fill: SimulatedFill,
    exit_at: str,
    exit_reason: str,
) -> TradeRecord:
    """Create a TradeRecord from closing an open position."""
    exit_price = float(exit_fill.fill_price)
    total_fee = pos.entry_fee + float(exit_fill.fee)
    avg_slippage = (pos.entry_slippage_bps + float(exit_fill.slippage_bps)) / 2.0

    if pos.direction == "long":
        pnl = (exit_price - pos.entry_price) * pos.quantity
    else:
        pnl = (pos.entry_price - exit_price) * pos.quantity

    return TradeRecord(
        symbol="",  # filled by caller if needed
        direction=pos.direction,
        entry_price=pos.entry_price,
        exit_price=exit_price,
        quantity=pos.quantity,
        pnl=pnl,
        fee=total_fee,
        slippage_bps=avg_slippage,
        entry_at=pos.entry_at,
        exit_at=exit_at,
        exit_reason=exit_reason,
    )


def _unrealized_pnl(pos: _OpenPosition, current_price: float) -> float:
    """Compute unrealized PnL for mark-to-market equity tracking."""
    if pos.direction == "long":
        return (current_price - pos.entry_price) * pos.quantity
    return (pos.entry_price - current_price) * pos.quantity


def _extract_metric(report: EvaluationReport, metric: str) -> float:
    """Extract a named metric from an EvaluationReport for comparison."""
    value = getattr(report, metric, None)
    if value is None:
        return float("-inf")
    return float(value)


# ---------------------------------------------------------------------------
# Pairs trading (dual-symbol) dispatch
# ---------------------------------------------------------------------------


def _run_pairs_trading_backtest(
    *,
    y_candles: list[Candle],
    x_candles: list[Candle],
    config: BacktestConfig,
    regime_history: list[str] | None = None,
    regime_filter: frozenset[str] | None = None,
) -> BacktestResult:
    """Pairs trading backtest path.

    1. Align ``y_candles`` and ``x_candles`` by timestamp (intersection).
    2. Build :class:`PairsTradingParams` from ``config.strategy_params``.
    3. Run :func:`simulate_pairs_trading` to get cross-leg trades.
    4. Convert each :class:`PairsTrade` into one ``TradeRecord`` so
       the standard evaluator can compute Sharpe / drawdown / etc.

    The trade record uses the y leg as the "primary" trade — direction
    matches whether we're long or short the spread, prices come from y.
    The x-leg PnL is folded into the net trade PnL but not recorded as
    a separate trade row (single trade per round-trip is what the
    evaluator and the promotion gate expect).

    Regime gating: when both ``regime_history`` and
    ``regime_filter`` are provided, ``regime_history`` is aligned to
    ``aligned_y`` (the timestamp-intersection of y and x) and passed
    to ``simulate_pairs_trading``. Travel-together + length-match
    validation runs against the original ``y_candles`` length so
    callers see consistent error messages whether their candles align
    perfectly or get filtered.
    """
    use_regime_filter = regime_filter is not None and regime_history is not None
    if (regime_filter is None) != (regime_history is None):
        raise ValueError(
            "regime_filter and regime_history must both be provided or both omitted",
        )
    if use_regime_filter and regime_history is not None and len(regime_history) != len(y_candles):
        raise ValueError(
            f"regime_history length ({len(regime_history)}) must match y_candles length ({len(y_candles)})",
        )

    aligned_y, aligned_x, aligned_regime = _align_candles_with_regime(
        y_candles=y_candles,
        x_candles=x_candles,
        regime_history=regime_history,
    )

    params = _params_from_strategy_dict(config.strategy_params)

    y_closes = [c.close for c in aligned_y]
    x_closes = [c.close for c in aligned_x]

    pair_trades, final_equity, _equity_curve = simulate_pairs_trading(
        y_closes,
        x_closes,
        params,
        initial_capital=config.initial_capital,
        slippage_bps=config.slippage_bps,
        fee_rate_bps=config.fee_rate_bps,
        regime_history=aligned_regime,
        regime_filter=regime_filter,
    )

    # Convert PairsTrade -> TradeRecord for the evaluator.
    cost_rate = (config.slippage_bps + config.fee_rate_bps) / 10_000.0
    trade_records: list[TradeRecord] = []
    for pt in pair_trades:
        # Notional of all four legs charged through the cost model.
        notional = abs(pt.entry_y) + abs(pt.hedge_ratio * pt.entry_x) + abs(pt.exit_y) + abs(pt.hedge_ratio * pt.exit_x)
        fee = notional * cost_rate
        # PnL on the trade record is gross-of-fee (the evaluator
        # computes net = pnl - fee). simulate_pairs_trading returned
        # already-net pnl, so re-add the modeled fee for consistency.
        gross = pt.pnl + fee

        trade_records.append(
            TradeRecord(
                symbol=config.symbol,
                direction="long" if pt.side == "long_spread" else "short",
                entry_price=pt.entry_y,
                exit_price=pt.exit_y,
                quantity=1.0,  # one spread-unit
                pnl=gross,
                fee=fee,
                slippage_bps=config.slippage_bps,
                entry_at=aligned_y[pt.entry_idx].timestamp,
                exit_at=aligned_y[pt.exit_idx].timestamp,
                exit_reason="signal",
            )
        )

    evaluation = evaluate_trades(
        trades=trade_records,
        initial_capital=config.initial_capital,
        risk_free_rate=config.risk_free_rate,
    )

    # Equity curve as (timestamp, equity) pairs aligned with y candles.
    # The internal _equity_curve is a list of floats indexed by aligned
    # bar — align it back to ISO timestamps for the BacktestResult shape.
    eq_curve_dated: list[tuple[str, float]] = [
        (aligned_y[i].timestamp, _equity_curve[i]) for i in range(len(aligned_y))
    ]

    return BacktestResult(
        run_id=str(uuid.uuid4()),
        config=config,
        trades=trade_records,
        evaluation=evaluation,
        equity_curve=eq_curve_dated,
        final_equity=final_equity,
    )


def _params_from_strategy_dict(params_dict: dict[str, Any]) -> PairsTradingParams:
    """Build a :class:`PairsTradingParams` from a free-form params dict.

    Unknown / extra keys are silently ignored so the registry's
    full strategy_params blob can be passed through unchanged.
    """
    return PairsTradingParams(
        lookback=int(params_dict.get("lookback", 20)),
        entry_zscore=float(params_dict.get("entry_zscore", 1.0)),
        exit_zscore=float(params_dict.get("exit_zscore", 0.0)),
        partner_symbol=str(params_dict.get("partner_symbol", "")),
    )


def _align_candles_by_timestamp(
    y_candles: list[Candle],
    x_candles: list[Candle],
) -> tuple[list[Candle], list[Candle]]:
    """Return ``(aligned_y, aligned_x)`` containing only matched timestamps.

    Pairs trading is only valid when the two legs trade the same bar.
    We drop any bar that doesn't have a partner. The output preserves
    chronological order.
    """
    aligned_y, aligned_x, _ = _align_candles_with_regime(
        y_candles=y_candles,
        x_candles=x_candles,
        regime_history=None,
    )
    return aligned_y, aligned_x


def _align_candles_with_regime(
    *,
    y_candles: list[Candle],
    x_candles: list[Candle],
    regime_history: list[str] | None,
) -> tuple[list[Candle], list[Candle], list[str] | None]:
    """Align y / x candles by timestamp; align regime_history alongside.

    ``regime_history`` is index-parallel to ``y_candles`` on input.
    Return value is index-parallel to ``aligned_y`` so callers can
    feed it to a simulator that expects regime_history to match its
    primary series.

    When ``regime_history is None`` the third tuple element is also
    ``None`` so callers can spread it conditionally.
    """
    x_by_ts: dict[str, Candle] = {c.timestamp: c for c in x_candles}
    aligned_y: list[Candle] = []
    aligned_x: list[Candle] = []
    aligned_regime: list[str] | None = None if regime_history is None else []
    for i, yc in enumerate(y_candles):
        xc = x_by_ts.get(yc.timestamp)
        if xc is None:
            continue
        aligned_y.append(yc)
        aligned_x.append(xc)
        if aligned_regime is not None and regime_history is not None:
            aligned_regime.append(regime_history[i])
    return aligned_y, aligned_x, aligned_regime


# ---------------------------------------------------------------------------
# Time-series momentum (single-symbol, bar-aggregated) dispatch
# ---------------------------------------------------------------------------


def _run_tsmom_backtest(
    *,
    candles: list[Candle],
    config: BacktestConfig,
    regime_history: list[str] | None = None,
    regime_filter: frozenset[str] | None = None,
) -> BacktestResult:
    """TSMOM backtest path (single-symbol).

    1. Extract close prices and timestamps from ``candles``.
    2. Build :class:`TsmomParams` from ``config.strategy_params``.
    3. Run :func:`simulate_tsmom` to get the trade list and equity
       curve.
    4. Convert each :class:`TsmomTrade` into one ``TradeRecord`` so
       the standard evaluator can compute Sharpe / drawdown / etc.
    """
    closes = [c.close for c in candles]
    timestamps = [c.timestamp for c in candles]

    params = _tsmom_params_from_strategy_dict(config.strategy_params)

    trades, final_equity, equity_curve = simulate_tsmom(
        closes,
        timestamps,
        params,
        initial_capital=config.initial_capital,
        slippage_bps=config.slippage_bps,
        fee_rate_bps=config.fee_rate_bps,
        regime_history=regime_history,
        regime_filter=regime_filter,
    )

    cost_rate = (config.slippage_bps + config.fee_rate_bps) / 10_000.0
    trade_records: list[TradeRecord] = []
    for t in trades:
        # Open + close notional; matches the cost model used inside
        # simulate_tsmom so the modelled fee on the TradeRecord
        # reconciles with the simulator's net PnL.
        notional = abs(t.entry_price * t.quantity) + abs(t.exit_price * t.quantity)
        fee = notional * cost_rate
        # simulate_tsmom returned net-of-cost PnL; the evaluator
        # subtracts ``fee`` from ``pnl`` so we re-add it here for a
        # gross-of-fee record (consistent with the pairs path).
        gross = t.pnl + fee

        trade_records.append(
            TradeRecord(
                symbol=config.symbol,
                direction=t.side,
                entry_price=t.entry_price,
                exit_price=t.exit_price,
                quantity=t.quantity,
                pnl=gross,
                fee=fee,
                slippage_bps=config.slippage_bps,
                entry_at=candles[t.entry_idx].timestamp,
                exit_at=candles[t.exit_idx].timestamp,
                exit_reason=t.exit_reason,
            )
        )

    evaluation = evaluate_trades(
        trades=trade_records,
        initial_capital=config.initial_capital,
        risk_free_rate=config.risk_free_rate,
    )

    eq_curve_dated: list[tuple[str, float]] = [(candles[i].timestamp, equity_curve[i]) for i in range(len(candles))]

    return BacktestResult(
        run_id=str(uuid.uuid4()),
        config=config,
        trades=trade_records,
        evaluation=evaluation,
        equity_curve=eq_curve_dated,
        final_equity=final_equity,
    )


def _tsmom_params_from_strategy_dict(params_dict: dict[str, Any]) -> TsmomParams:
    """Build a :class:`TsmomParams` from a free-form params dict.

    Unknown / extra keys are silently ignored so the registry's full
    strategy_params blob can be passed through unchanged.
    """
    return TsmomParams(
        lookback_bars=int(params_dict.get("lookback_bars", 168)),
        entry_threshold=float(params_dict.get("entry_threshold", 0.0)),
        vol_lookback_bars=int(params_dict.get("vol_lookback_bars", 24)),
        target_annual_vol=float(params_dict.get("target_annual_vol", 0.15)),
        bars_per_year=int(params_dict.get("bars_per_year", 24 * 365)),
        rebalance_every_bars=int(params_dict.get("rebalance_every_bars", 24)),
    )
