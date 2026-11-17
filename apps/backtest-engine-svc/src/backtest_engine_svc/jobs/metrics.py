"""Pure derivations for the operator backtest result — no I/O.

Turns a raw engine ``BacktestResult`` plus context into the extra series and
breakdowns the Results UI needs beyond what ``EvaluationReport`` already
computes: the drawdown curve, long-vs-short split, optional per-regime split,
and the operator warnings (small sample, incomplete/stale data, killed
strategy, invalid window).
"""

from __future__ import annotations

from dataclasses import dataclass

from evaluation_svc.metrics import TradeRecord

#: Below this trade count a backtest is statistically fragile.
MIN_SAMPLE_TRADES = 30


def drawdown_curve(equity_curve: list[tuple[str, float]]) -> list[tuple[str, float]]:
    """Running drawdown % from peak at each equity point (0 = at high-water mark)."""
    out: list[tuple[str, float]] = []
    peak = float("-inf")
    for ts, equity in equity_curve:
        peak = max(peak, equity)
        dd = 0.0 if peak <= 0 else (equity - peak) / peak * 100.0
        out.append((ts, round(dd, 6)))
    return out


@dataclass(frozen=True)
class DirectionBreakdown:
    count: int
    pnl: float


def long_short_breakdown(trades: list[TradeRecord]) -> tuple[DirectionBreakdown, DirectionBreakdown]:
    """Return (long, short) breakdown of trade count + net pnl (pnl - fee)."""
    long_c = 0
    long_pnl = 0.0
    short_c = 0
    short_pnl = 0.0
    for t in trades:
        net = t.pnl - t.fee
        if t.direction == "long":
            long_c += 1
            long_pnl += net
        elif t.direction == "short":
            short_c += 1
            short_pnl += net
    return DirectionBreakdown(long_c, round(long_pnl, 8)), DirectionBreakdown(short_c, round(short_pnl, 8))


def per_regime_breakdown(
    trades: list[TradeRecord],
    regime_by_timestamp: dict[str, str] | None,
) -> dict[str, dict[str, float]] | None:
    """Bucket trade net-pnl + count by the regime at each trade's entry bar.

    ``regime_by_timestamp`` maps a candle ISO timestamp → regime label. Returns
    None when no regime context is available (per-regime is optional in the UI).
    """
    if not regime_by_timestamp:
        return None
    buckets: dict[str, dict[str, float]] = {}
    for t in trades:
        regime = regime_by_timestamp.get(t.entry_at, "unknown")
        b = buckets.setdefault(regime, {"count": 0.0, "pnl": 0.0})
        b["count"] += 1
        b["pnl"] += t.pnl - t.fee
    for b in buckets.values():
        b["pnl"] = round(b["pnl"], 8)
    return buckets


def total_fees_and_slippage(trades: list[TradeRecord]) -> tuple[float, float]:
    """Total fees paid and total slippage cost (bps→notional) across trades."""
    fees = sum(t.fee for t in trades)
    slippage = sum(abs(t.entry_price * t.quantity) * (t.slippage_bps / 10_000.0) for t in trades)
    return round(fees, 8), round(slippage, 8)


def return_pct(net_pnl: float, initial_capital: float) -> float | None:
    return round(net_pnl / initial_capital * 100.0, 6) if initial_capital > 0 else None


def avg_trade(net_pnl: float, total_trades: int) -> float | None:
    return round(net_pnl / total_trades, 8) if total_trades > 0 else None


def build_warnings(
    *,
    total_trades: int,
    expected_candles: int,
    actual_candles: int,
    coverage_gaps: int,
    data_stale: bool,
    status_label: str,
    window_valid: bool,
) -> list[str]:
    """Operator-facing warnings attached to a completed backtest."""
    warnings: list[str] = []
    if total_trades < MIN_SAMPLE_TRADES:
        warnings.append(f"insufficient sample size: {total_trades} trades (< {MIN_SAMPLE_TRADES})")
    if expected_candles > 0 and actual_candles < expected_candles:
        pct = round(actual_candles / expected_candles * 100.0, 1)
        warnings.append(f"incomplete market data: {actual_candles}/{expected_candles} candles ({pct}%)")
    if coverage_gaps > 0:
        warnings.append(f"market data has {coverage_gaps} gap(s) in the selected window")
    if data_stale:
        warnings.append("market data is stale relative to the requested end")
    if status_label in {"KILLED", "RETIRED"}:
        warnings.append(f"strategy is {status_label} — this is a research re-run, not a live result")
    if not window_valid:
        warnings.append("invalid comparison window (start must be strictly before end)")
    return warnings
