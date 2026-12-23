"""Strategy evaluation metrics — pure computation, no side effects.

All functions accept raw trade/equity data and return metric dicts.
No database access, no I/O — fully testable in isolation.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC
from typing import Any

from platform_config import get_clock
from platform_risk import max_drawdown_fraction


@dataclass(frozen=True)
class TradeRecord:
    """A closed trade for evaluation purposes."""

    symbol: str
    direction: str
    entry_price: float
    exit_price: float
    quantity: float
    pnl: float
    fee: float
    slippage_bps: float
    entry_at: str  # ISO timestamp
    exit_at: str
    exit_reason: str  # stop_loss, take_profit, signal, timeout


@dataclass(frozen=True)
class EquityPoint:
    """A point on the equity curve."""

    timestamp: str
    equity: float
    drawdown_pct: float
    position_count: int


@dataclass(frozen=True)
class EvaluationReport:
    """Complete evaluation output — immutable."""

    # Core
    total_trades: int
    winning_trades: int
    losing_trades: int
    win_rate: float
    total_pnl: float
    total_fees: float
    net_pnl: float
    # Risk-adjusted
    sharpe_ratio: float | None
    sortino_ratio: float | None
    calmar_ratio: float | None
    max_drawdown_pct: float
    max_drawdown_duration_hours: float | None
    profit_factor: float | None
    expectancy: float | None
    avg_win: float | None
    avg_loss: float | None
    # Execution quality
    avg_slippage_bps: float | None
    total_slippage_cost: float | None
    avg_latency_ms: float | None
    # Capital efficiency
    capital_utilization_pct: float | None
    return_on_capital: float | None
    max_exposure: float | None
    # Stability
    rolling_sharpe_std: float | None
    pnl_autocorrelation: float | None
    # Flags
    is_degraded: bool
    degradation_reason: str | None
    drift_flags: list[str]
    # Probabilistic Sharpe Ratio (López de Prado §14.7.2). Optional /
    # backwards-compatible: callers that don't compute it pass None.
    psr: float | None = None
    # Deflated Sharpe Ratio (López de Prado §14.7.3). PSR with a
    # benchmark adjusted for multi-trial selection bias. Optional /
    # backwards-compatible: callers that don't compute it pass None.
    dsr: float | None = None


# ---------------------------------------------------------------------------
# Core evaluation
# ---------------------------------------------------------------------------


def parse_trades(raw: list[dict[str, Any]]) -> list[TradeRecord]:
    """Closed trades from JSON-shaped dicts.

    Raises:
        ValueError: when a trade lacks a required field or a number does not parse.
    """
    trades: list[TradeRecord] = []
    for t in raw:
        try:
            trades.append(
                TradeRecord(
                    symbol=str(t.get("symbol", "")),
                    direction=str(t["direction"]),
                    entry_price=float(t["entry_price"]),
                    exit_price=float(t["exit_price"]),
                    quantity=float(t["quantity"]),
                    pnl=float(t["pnl"]),
                    fee=float(t.get("fee", 0)),
                    slippage_bps=float(t.get("slippage_bps", 0)),
                    entry_at=str(t.get("entry_at", "")),
                    exit_at=str(t.get("exit_at", "")),
                    exit_reason=str(t.get("exit_reason", "unknown")),
                )
            )
        except (KeyError, ValueError, TypeError) as e:
            raise ValueError(f"trade {len(trades)}: {e!r}") from e
    return trades


def evaluate_trades(
    trades: list[TradeRecord],
    equity_curve: list[EquityPoint] | None = None,
    initial_capital: float = 100_000.0,
    risk_free_rate: float = 0.0,
    rolling_window: int = 30,
    sr_trials_in_cohort: list[float] | None = None,
    strategy_capital_at_risk: float | None = None,
    daily_drawdown_threshold_pct: float = -5.0,
    daily_drawdown_min_trades: int = 3,
) -> EvaluationReport:
    """Compute full evaluation report from closed trades.

    This is the primary entry point. All metrics are computed from
    the trade list and optional equity curve.

    ``sr_trials_in_cohort`` (optional): per-period Sharpe ratios of all
    other strategies in the same family/cohort. When provided with at
    least 2 entries, DSR is computed (López de Prado §14.7.3) — the
    selection-bias-corrected version of PSR. When omitted or too short,
    ``EvaluationReport.dsr`` is None and the promotion gate fails closed.
    """
    if not trades:
        return _empty_report()

    pnls = [t.pnl for t in trades]
    fees = [t.fee for t in trades]
    slippages = [t.slippage_bps for t in trades]

    winners = [p for p in pnls if p > 0]
    losers = [p for p in pnls if p <= 0]

    total_pnl = sum(pnls)
    total_fees = sum(fees)
    net_pnl = total_pnl - total_fees

    win_rate = len(winners) / len(pnls) if pnls else 0.0
    avg_win = _mean(winners)
    avg_loss = _mean(losers)

    # Profit factor
    gross_profit = sum(winners) if winners else 0.0
    gross_loss = abs(sum(losers)) if losers else 0.0
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else None

    # Expectancy
    expectancy = _mean(pnls)

    # Drawdown from equity curve or synthetic
    if equity_curve and len(equity_curve) > 1:
        equities = [p.equity for p in equity_curve]
    else:
        equities = _synthetic_equity_curve(pnls, initial_capital)

    max_dd_pct = compute_max_drawdown_pct(equities)
    max_dd_duration = compute_max_drawdown_duration(equity_curve) if equity_curve else None

    # Risk-adjusted ratios
    daily_returns = _to_period_returns(equities)
    sharpe = compute_sharpe_ratio(daily_returns, risk_free_rate)
    sortino = compute_sortino_ratio(daily_returns, risk_free_rate)
    calmar = compute_calmar_ratio(net_pnl, initial_capital, max_dd_pct)
    # PSR is computed against SR* = 0 ("no skill") on the SAME period-
    # frequency returns used for naive Sharpe — see compute_psr docstring.
    psr = compute_psr(daily_returns, sr_benchmark=0.0)
    # DSR (López de Prado §14.7.3) — only computable when the caller
    # supplies a cohort of trial Sharpe ratios with N >= 2. Otherwise
    # carries None; the gate fails closed.
    dsr: float | None = None
    if sr_trials_in_cohort and len(sr_trials_in_cohort) >= 2:
        dsr = compute_dsr(daily_returns, sr_trials=sr_trials_in_cohort)

    # Slippage
    avg_slip = _mean(slippages)
    total_slip_cost = sum(abs(t.entry_price * t.quantity * t.slippage_bps / 10_000) for t in trades)

    # Capital efficiency
    return_on_capital = (net_pnl / initial_capital) * 100 if initial_capital > 0 else None

    # Rolling stability
    rolling_sharpes = _rolling_sharpe(daily_returns, rolling_window, risk_free_rate)
    rolling_sharpe_std = _std(rolling_sharpes) if rolling_sharpes else None

    # PnL autocorrelation
    pnl_autocorr = _autocorrelation(pnls, lag=1) if len(pnls) > 2 else None

    # Drift / degradation flags
    drift_flags = _detect_drift(
        pnls=pnls,
        sharpe=sharpe,
        win_rate=win_rate,
        max_dd_pct=max_dd_pct,
        rolling_sharpe_std=rolling_sharpe_std,
    )
    is_degraded = len(drift_flags) >= 2

    # Daily-drawdown breach override.
    # Fires regardless of len(drift_flags) — a strategy that bleeds 5% of
    # allocated capital in 24h is degraded however many other drift signals
    # are firing, and before the >=10-trade gates could engage.
    if strategy_capital_at_risk is not None and strategy_capital_at_risk > 0:
        daily_dd_flag = _detect_daily_drawdown_breach(
            trades=trades,
            strategy_capital_at_risk=strategy_capital_at_risk,
            threshold_pct=daily_drawdown_threshold_pct,
            min_trades_in_window=daily_drawdown_min_trades,
        )
        if daily_dd_flag is not None:
            drift_flags = drift_flags + [daily_dd_flag]
            is_degraded = True
            # Emit Prometheus counter (best-effort)
            try:
                from platform_observability.metrics import strategy_daily_drawdown_breach_total  # noqa: PLC0415

                strategy_daily_drawdown_breach_total.labels(
                    strategy_id="unknown",
                ).inc()
            except Exception:  # noqa: BLE001
                pass

    degradation_reason = "; ".join(drift_flags) if is_degraded else None

    return EvaluationReport(
        total_trades=len(trades),
        winning_trades=len(winners),
        losing_trades=len(losers),
        win_rate=win_rate,
        total_pnl=total_pnl,
        total_fees=total_fees,
        net_pnl=net_pnl,
        sharpe_ratio=sharpe,
        sortino_ratio=sortino,
        calmar_ratio=calmar,
        max_drawdown_pct=max_dd_pct,
        max_drawdown_duration_hours=max_dd_duration,
        profit_factor=profit_factor,
        expectancy=expectancy,
        avg_win=avg_win,
        avg_loss=avg_loss,
        avg_slippage_bps=avg_slip,
        total_slippage_cost=total_slip_cost,
        avg_latency_ms=None,
        capital_utilization_pct=None,
        return_on_capital=return_on_capital,
        max_exposure=None,
        rolling_sharpe_std=rolling_sharpe_std,
        pnl_autocorrelation=pnl_autocorr,
        is_degraded=is_degraded,
        degradation_reason=degradation_reason,
        drift_flags=drift_flags,
        psr=psr,
        dsr=dsr,
    )


# ---------------------------------------------------------------------------
# Risk-adjusted ratios
# ---------------------------------------------------------------------------


def compute_sharpe_ratio(
    returns: list[float],
    risk_free_rate: float = 0.0,
    annualization_factor: float = 252.0,
) -> float | None:
    """Annualized Sharpe ratio from period returns."""
    if len(returns) < 2:
        return None
    excess = [r - risk_free_rate / annualization_factor for r in returns]
    mu = _mean(excess)
    sigma = _std(excess)
    if mu is None or sigma is None or sigma < 1e-12:
        return None
    return (mu / sigma) * math.sqrt(annualization_factor)


def compute_psr(
    returns: list[float],
    *,
    sr_benchmark: float = 0.0,
    annualization_factor: float = 252.0,
) -> float | None:
    """Probabilistic Sharpe Ratio (Bailey & López de Prado 2012).

    PSR is the probability that the strategy's TRUE Sharpe (in the
    original sampling frequency) exceeds ``sr_benchmark``, given the
    observed returns. It corrects naive Sharpe for:

    - short track records (low T)
    - negative skewness (fat left tail)
    - high kurtosis (fat tails generally)

    Returns a value in [0, 1] or None if the computation is degenerate
    (T < 3, zero variance, non-finite inputs, or non-positive denominator).

    Reference: López de Prado, "Advances in Financial Machine Learning"
    (2018), §14.7.2; Bailey & López de Prado, "The Sharpe Ratio Efficient
    Frontier" (2012).

    The formula is::

        PSR(SR*) = Z[ (SR_hat - SR*) * sqrt(T - 1)
                      / sqrt(1 - skew * SR_hat
                             + ((kurt - 1) / 4) * SR_hat^2) ]

    where Z[.] is the CDF of the standard Normal, T is the number of
    observed returns, SR_hat is the observed Sharpe in the ORIGINAL
    sampling frequency (NOT annualized — annualizing would mismatch the
    units of T in the formula), skew is the sample skewness, and kurt is
    the sample kurtosis (3 for a Normal distribution).

    The ``annualization_factor`` argument is accepted for API symmetry
    with the other ratios in this module but is intentionally not used
    inside the formula itself: PSR must be computed on period-frequency
    SR, otherwise the standard error term and T disagree.
    """
    # Currently unused by the formula but accepted for API symmetry. We
    # touch it so static analysers don't flag it as unused, while making
    # explicit that the formula is computed in period frequency.
    _ = annualization_factor

    n = len(returns)
    if n < 3:
        return None
    if not all(math.isfinite(r) for r in returns):
        return None

    mean_r = sum(returns) / n
    # Sample variance with n-1 denominator (unbiased estimator).
    var_r = sum((r - mean_r) ** 2 for r in returns) / (n - 1)
    if var_r < 1e-18:
        return None
    std_r = math.sqrt(var_r)

    # SR in original sampling frequency — see docstring.
    sr_hat = mean_r / std_r

    # Sample skewness (3rd standardized moment, biased / "fisher" form).
    m3 = sum((r - mean_r) ** 3 for r in returns) / n
    skew = m3 / (std_r**3)

    # Sample kurtosis (4th standardized moment, biased; 3.0 for Gaussian).
    m4 = sum((r - mean_r) ** 4 for r in returns) / n
    kurt = m4 / (std_r**4)

    # Standard error of SR_hat — denominator term inside the Z[.] CDF.
    denom_sq = 1.0 - skew * sr_hat + ((kurt - 1.0) / 4.0) * (sr_hat**2)
    if denom_sq <= 0.0:
        # Pathological combination of skew/kurt makes the SE undefined.
        return None
    se_sr = math.sqrt(denom_sq) / math.sqrt(n - 1)

    z = (sr_hat - sr_benchmark) / se_sr
    # Standard Normal CDF: 0.5 * (1 + erf(z / sqrt(2))).
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


# Euler-Mascheroni constant — appears in the asymptotic expansion of the
# expected maximum of N i.i.d. standard Normals (Bailey & López de Prado).
_EULER_MASCHERONI = 0.5772156649015329


def _inverse_normal_cdf(p: float) -> float:
    """Inverse standard normal CDF via Beasley-Springer-Moro approximation.

    Returns z such that Phi(z) = p, where Phi is the standard Normal CDF.
    Accurate to ~1e-9 in the tails. Pure Python — no scipy dependency.

    Reference: Acklam (2003), "An algorithm for computing the inverse
    normal cumulative distribution function."
    """
    if p <= 0.0 or p >= 1.0:
        raise ValueError(f"p must be in (0, 1), got {p}")

    # Beasley-Springer-Moro coefficients.
    a = [
        -3.969683028665376e01,
        2.209460984245205e02,
        -2.759285104469687e02,
        1.383577518672690e02,
        -3.066479806614716e01,
        2.506628277459239e00,
    ]
    b = [
        -5.447609879822406e01,
        1.615858368580409e02,
        -1.556989798598866e02,
        6.680131188771972e01,
        -1.328068155288572e01,
    ]
    c = [
        -7.784894002430293e-03,
        -3.223964580411365e-01,
        -2.400758277161838e00,
        -2.549732539343734e00,
        4.374664141464968e00,
        2.938163982698783e00,
    ]
    d = [
        7.784695709041462e-03,
        3.224671290700398e-01,
        2.445134137142996e00,
        3.754408661907416e00,
    ]

    p_low = 0.02425
    p_high = 1.0 - p_low

    if p < p_low:
        q = (-2.0 * math.log(p)) ** 0.5
        return float(
            (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5])
            / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0)
        )
    if p <= p_high:
        q = p - 0.5
        r = q * q
        return (
            (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5])
            * q
            / (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1.0)
        )
    q = (-2.0 * math.log(1.0 - p)) ** 0.5
    return float(
        -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5])
        / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0)
    )


def compute_dsr(
    returns: list[float],
    *,
    sr_trials: list[float],
    annualization_factor: float = 252.0,
) -> float | None:
    """Deflated Sharpe Ratio (Bailey & López de Prado 2014).

    DSR is PSR with a benchmark ``SR*`` that reflects the **expected
    maximum Sharpe under the null hypothesis (true SR = 0)**, given the
    number of trials and the variance of their Sharpe estimates.

    This corrects PSR for **multi-trial selection bias** — when many
    strategies are tried and the best one is picked, the best one's
    observed Sharpe is upward-biased.

    Args:
        returns: per-period returns of the strategy being tested.
        sr_trials: list of all observed Sharpe ratios in the cohort
            (in the same period frequency as ``returns``). MUST include
            the strategy under test. ``N = len(sr_trials)``.
        annualization_factor: passed through to ``compute_psr`` for API
            symmetry; PSR/DSR are computed in period-frequency.

    Returns:
        DSR in [0, 1] or None if the computation is degenerate
        (T < 3, sigma=0, N < 2, V[{SR_n}] = 0, non-finite inputs).

    Reference: López de Prado, *Advances in Financial Machine Learning*
    (2018), §14.7.3; Bailey & López de Prado (2014).

    Formula::

        DSR = PSR(SR*)
        SR* = sqrt(V[{SR_n}])
              * ((1 - gamma) * Phi^-1(1 - 1/N)
                 + gamma * Phi^-1(1 - 1/(N * e)))

    where ``gamma`` is the Euler-Mascheroni constant (~0.5772) and
    ``Phi^-1`` is the inverse standard Normal CDF (quantile function).
    """
    n_trials = len(sr_trials)
    if n_trials < 2:
        return None
    if not all(math.isfinite(s) for s in sr_trials):
        return None

    # Variance across trials' SRs (sample variance, not population).
    mean_sr = sum(sr_trials) / n_trials
    var_sr = sum((s - mean_sr) ** 2 for s in sr_trials) / (n_trials - 1)
    if var_sr <= 0 or not math.isfinite(var_sr):
        return None

    sigma_sr_trials = var_sr**0.5

    # Expected-max Sharpe under H0: true SR = 0.
    # SR* = sigma * ((1 - gamma) * Phi^-1(1 - 1/N) + gamma * Phi^-1(1 - 1/(N*e)))
    try:
        z1 = _inverse_normal_cdf(1.0 - 1.0 / n_trials)
        z2 = _inverse_normal_cdf(1.0 - 1.0 / (n_trials * math.e))
    except ValueError:
        return None

    sr_benchmark = sigma_sr_trials * ((1.0 - _EULER_MASCHERONI) * z1 + _EULER_MASCHERONI * z2)

    # DSR = PSR(SR*). PSR's sr_benchmark is in the ORIGINAL sampling
    # frequency (NOT annualized). sr_trials passed in MUST be in the
    # same frequency as returns — caller's responsibility.
    return compute_psr(returns, sr_benchmark=sr_benchmark, annualization_factor=annualization_factor)


def compute_sortino_ratio(
    returns: list[float],
    risk_free_rate: float = 0.0,
    annualization_factor: float = 252.0,
) -> float | None:
    """Annualized Sortino ratio (downside deviation only)."""
    if len(returns) < 2:
        return None
    target = risk_free_rate / annualization_factor
    excess = [r - target for r in returns]
    mu = _mean(excess)
    downside = [min(e, 0.0) ** 2 for e in excess]
    downside_dev = math.sqrt(_mean(downside) or 0.0)
    if mu is None or downside_dev < 1e-12:
        return None
    return (mu / downside_dev) * math.sqrt(annualization_factor)


def compute_calmar_ratio(
    net_pnl: float,
    initial_capital: float,
    max_drawdown_pct: float,
) -> float | None:
    """Calmar ratio = annualized return / max drawdown."""
    if max_drawdown_pct < 0.01 or initial_capital <= 0:
        return None
    annual_return_pct = (net_pnl / initial_capital) * 100
    return annual_return_pct / max_drawdown_pct


def compute_max_drawdown_pct(equities: list[float]) -> float:
    """Maximum drawdown as a percentage of peak equity, bounded to [0, 100].

    Delegates to the canonical ``platform_risk.max_drawdown_fraction`` so the
    platform has a single drawdown definition. The bound matters: a drawdown
    cannot exceed 100% (you cannot lose more than everything). The previous
    unbounded ``(peak - eq) / peak`` reported impossible figures (e.g. -3578%)
    when a leverage-without-liquidation backtest drove cumulative equity
    negative — see ``platform_risk.liquidation``.
    """
    return max_drawdown_fraction(equities) * 100.0


def compute_max_drawdown_duration(curve: list[EquityPoint]) -> float | None:
    """Max drawdown duration in hours from equity curve points."""
    if len(curve) < 2:
        return None
    from datetime import datetime

    peak_equity = curve[0].equity
    peak_time = datetime.fromisoformat(curve[0].timestamp)
    max_duration_hours = 0.0

    for point in curve:
        t = datetime.fromisoformat(point.timestamp)
        if point.equity >= peak_equity:
            peak_equity = point.equity
            peak_time = t
        else:
            duration = (t - peak_time).total_seconds() / 3600.0
            max_duration_hours = max(max_duration_hours, duration)

    return max_duration_hours if max_duration_hours > 0 else None


# ---------------------------------------------------------------------------
# Portfolio-level evaluation
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PortfolioEvaluation:
    """Portfolio-level performance report."""

    portfolio_sharpe: float | None
    portfolio_max_drawdown_pct: float
    portfolio_return_pct: float | None
    gross_exposure_avg: float | None
    net_exposure_avg: float | None
    concentration_hhi_avg: float | None
    diversification_ratio: float | None
    allocation_efficiency: float | None
    hedge_cost_total: float
    hedge_effectiveness: float | None
    strategy_attribution: dict[str, dict[str, float]]
    asset_attribution: dict[str, dict[str, float]]


def evaluate_portfolio(
    equity_curve: list[EquityPoint],
    strategy_pnls: dict[str, list[float]],
    asset_pnls: dict[str, list[float]],
    exposure_history: list[dict[str, float]] | None = None,
    hedge_trades: list[TradeRecord] | None = None,
    initial_capital: float = 100_000.0,
    risk_free_rate: float = 0.0,
) -> PortfolioEvaluation:
    """Compute portfolio-level evaluation metrics."""
    equities = [p.equity for p in equity_curve] if equity_curve else []

    # Portfolio drawdown
    max_dd = compute_max_drawdown_pct(equities) if equities else 0.0

    # Portfolio returns
    returns = _to_period_returns(equities) if len(equities) > 1 else []
    sharpe = compute_sharpe_ratio(returns, risk_free_rate) if returns else None
    total_return = ((equities[-1] - equities[0]) / equities[0] * 100) if len(equities) > 1 and equities[0] > 0 else None

    # Exposure averages
    gross_avg = None
    net_avg = None
    hhi_avg = None
    if exposure_history:
        gross_avg = _mean([e.get("gross", 0.0) for e in exposure_history])
        net_avg = _mean([e.get("net", 0.0) for e in exposure_history])
        hhi_avg = _mean([e.get("hhi", 0.0) for e in exposure_history])

    # Diversification ratio
    strategy_vols = []
    for pnls in strategy_pnls.values():
        if len(pnls) > 1:
            vol = _std(pnls)
            if vol is not None:
                strategy_vols.append(vol)
    portfolio_vol = _std(returns) if returns else None
    div_ratio = None
    if strategy_vols and portfolio_vol and portfolio_vol > 1e-12:
        weighted_vol_sum = sum(strategy_vols)
        div_ratio = weighted_vol_sum / portfolio_vol if portfolio_vol > 0 else None

    # Allocation efficiency (return per unit of allocated capital)
    alloc_eff = None
    if total_return is not None and hhi_avg is not None and hhi_avg > 0:
        alloc_eff = total_return / hhi_avg  # higher is better

    # Hedge analysis
    hedge_cost = sum(t.fee + abs(t.pnl) for t in (hedge_trades or []) if t.pnl < 0)
    hedge_benefit = sum(abs(t.pnl) for t in (hedge_trades or []) if t.pnl > 0)
    hedge_eff = hedge_benefit / hedge_cost if hedge_cost > 0 else None

    # Strategy attribution
    strat_attr = {}
    for sid, pnls in strategy_pnls.items():
        strat_attr[sid] = {
            "total_pnl": sum(pnls),
            "trade_count": len(pnls),
            "win_rate": len([p for p in pnls if p > 0]) / len(pnls) if pnls else 0.0,
        }

    # Asset attribution
    asset_attr = {}
    for symbol, pnls in asset_pnls.items():
        asset_attr[symbol] = {
            "total_pnl": sum(pnls),
            "trade_count": len(pnls),
        }

    return PortfolioEvaluation(
        portfolio_sharpe=sharpe,
        portfolio_max_drawdown_pct=max_dd,
        portfolio_return_pct=total_return,
        gross_exposure_avg=gross_avg,
        net_exposure_avg=net_avg,
        concentration_hhi_avg=hhi_avg,
        diversification_ratio=div_ratio,
        allocation_efficiency=alloc_eff,
        hedge_cost_total=hedge_cost,
        hedge_effectiveness=hedge_eff,
        strategy_attribution=strat_attr,
        asset_attribution=asset_attr,
    )


# ---------------------------------------------------------------------------
# Drift / degradation detection
# ---------------------------------------------------------------------------


# Minimum trade count before sample-size-sensitive drift checks fire.
# Sharpe and win_rate are extremely noisy at low N — a single losing trade
# yields sharpe<<0 and win_rate=0 — and firing on those numbers would flag
# every freshly-activated strategy: with ``is_degraded =
# len(drift_flags) >= 2``, BOTH low_sharpe and low_win_rate fire on a
# losing trade #1.
#
# Other flags (drawdown, recent_loss_streak, negative_recent_expectancy)
# already gate on adequate sample size.
_DRIFT_MIN_TRADES = 10

# Higher floor for COHORT-STABILITY checks (unstable_sharpe,
# negative_recent_expectancy). These look at per-trade dispersion or
# windowed expectancy, which is meaningless at low N: with 20 trades a
# long-cadence strategy's "recent 20" may span 2+ years, and rolling
# Sharpe std at low N is dominated by single-trade variance even on a
# healthy strategy; a slow strategy with a strong walk-forward record
# would otherwise be flagged on these two checks.
# Floor 50 corresponds to >1 year of weekly cadence; appropriate sample
# size for cohort-level stability inferences.
_DRIFT_STABILITY_MIN_TRADES = 50


def _detect_daily_drawdown_breach(
    *,
    trades: list[TradeRecord],
    strategy_capital_at_risk: float,
    threshold_pct: float = -5.0,
    window_hours: int = 24,
    min_trades_in_window: int = 3,
) -> str | None:
    """Detect 24-hour cumulative-loss breach.

    Fills the gap left by the existing _detect_drift flags, which all require
    >=10 trade samples. A strategy that bleeds through 5 intents in 24 hours
    wouldn't trigger any of them.

    TradeRecord uses ``exit_at: str`` (ISO 8601 timestamp string). This
    function parses that field to filter trades to the lookback window.

    Args:
        trades: list of closed TradeRecords.
        strategy_capital_at_risk: max_allocation_pct * current_equity, in USD.
        threshold_pct: negative number; loss as a fraction of capital_at_risk
            that fires the flag (default -5.0 means -5%).
        window_hours: lookback window (default 24h).
        min_trades_in_window: minimum trade count in the window to fire (default 3).
            Below this, the breach is treated as "not enough samples" rather than
            "strategy is bleeding" — protects against single-bad-trade false positives.

    Returns:
        Reason string if triggered, None otherwise.
    """
    if not trades:
        return None
    if strategy_capital_at_risk <= 0:
        return None

    from datetime import datetime, timedelta  # noqa: PLC0415

    cutoff = get_clock().now() - timedelta(hours=window_hours)

    def _parse_iso(s: str) -> datetime | None:
        if not s:
            return None
        try:
            dt = datetime.fromisoformat(s)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=UTC)
            return dt
        except ValueError:
            return None

    recent = [t for t in trades if (parsed := _parse_iso(t.exit_at)) is not None and parsed >= cutoff]

    if len(recent) < min_trades_in_window:
        return None

    cum_pnl = sum(t.pnl for t in recent)
    pct_of_capital = (cum_pnl / strategy_capital_at_risk) * 100.0

    if pct_of_capital >= threshold_pct:  # not bad enough
        return None

    return (
        f"daily_drawdown_breach:cum_pnl={cum_pnl:.2f},pct_of_capital={pct_of_capital:.2f}%,trades_in_24h={len(recent)}"
    )


def _detect_drift(
    *,
    pnls: list[float],
    sharpe: float | None,
    win_rate: float,
    max_dd_pct: float,
    rolling_sharpe_std: float | None,
) -> list[str]:
    """Detect strategy drift and performance degradation.

    Sample-size-sensitive flags (low_sharpe, low_win_rate) fire only when
    ``len(pnls) >= _DRIFT_MIN_TRADES``. Cohort-stability flags
    (unstable_sharpe, negative_recent_expectancy) require
    ``_DRIFT_STABILITY_MIN_TRADES`` because they're meaningless at low N
    on long-cadence strategies. Drawdown / loss-streak flags carry their
    own sample-size gates inline.
    """
    flags: list[str] = []
    sample_n = len(pnls)
    have_sample = sample_n >= _DRIFT_MIN_TRADES
    have_stability_sample = sample_n >= _DRIFT_STABILITY_MIN_TRADES

    # Sharpe degradation — only check at adequate sample size. With <10
    # trades the sharpe estimate is dominated by single-trade noise.
    if have_sample and sharpe is not None and sharpe < 0.5:
        flags.append(f"low_sharpe:{sharpe:.2f}")

    # Win rate collapse — same sample-size gate. With <10 trades, a
    # 0-of-2 sample yields win_rate=0 which is below the 0.35 threshold
    # despite carrying no real signal about strategy edge.
    if have_sample and win_rate < 0.35:
        flags.append(f"low_win_rate:{win_rate:.2f}")

    # Excessive drawdown
    if max_dd_pct > 15.0:
        flags.append(f"excessive_drawdown:{max_dd_pct:.1f}%")

    # Sharpe instability — gate at stability-min sample. At <50 trades,
    # rolling-Sharpe std is dominated by per-trade variance and gives
    # false positives on healthy low-frequency strategies.
    if have_stability_sample and rolling_sharpe_std is not None and rolling_sharpe_std > 1.5:
        flags.append(f"unstable_sharpe:std={rolling_sharpe_std:.2f}")

    # Recent loss streak (last 10 trades)
    if sample_n >= 10:
        recent = pnls[-10:]
        recent_losers = sum(1 for p in recent if p <= 0)
        if recent_losers >= 8:
            flags.append(f"recent_loss_streak:{recent_losers}/10")

    # Negative expectancy over recent window — gate at stability-min.
    # For a strategy at 8 trades/year, "last 20 trades" spans 2.5 years;
    # not actionable as a "recent" signal. _DRIFT_STABILITY_MIN_TRADES
    # ensures the window is at least ~1 year for weekly-cadence strategies.
    if have_stability_sample:
        recent_exp = _mean(pnls[-20:])
        if recent_exp is not None and recent_exp < 0:
            flags.append(f"negative_recent_expectancy:{recent_exp:.2f}")

    return flags


# ---------------------------------------------------------------------------
# Promotion gate criteria
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GateResult:
    """Result of evaluating a promotion gate."""

    passed: bool
    gate_name: str
    criteria: dict[str, Any]
    actual: dict[str, Any]
    reason: str | None


def check_promotion_gates(
    report: EvaluationReport,
    target_stage: str,
    thresholds: Mapping[str, Any] | None = None,
) -> list[GateResult]:
    """Check whether an evaluation report meets promotion gate criteria.

    Gates are split into two classes:

    * **Profit gates (primary objective)** — ``min_net_pnl``, ``min_expectancy``,
      ``min_profit_factor``. These encode "does this strategy actually make
      money?" and tighten sharply as stages approach LIVE.
    * **Risk gates (binding constraint)** — ``min_sharpe``, ``max_drawdown``,
      ``min_win_rate``, ``min_trades``, ``no_degradation``. These cannot be
      relaxed by profit improvements; a strategy must pass every risk gate
      to be eligible for promotion regardless of how profitable it is.

    Gate thresholds tighten as we move toward live:
    - backtested: minimum viability
    - approved: consistency (the forward tier)
    - live: production-ready

    ``thresholds`` overlays an operator's saved values on the stage defaults;
    only :data:`EDITABLE_GATES` keys are taken, so the profit gates stay fixed.
    """
    gates: list[GateResult] = []

    thresholds = {
        **_gate_thresholds(target_stage),
        **{k: v for k, v in (thresholds or {}).items() if k in EDITABLE_GATES},
    }

    # 1. Minimum trades
    min_trades = thresholds["min_trades"]
    gates.append(
        GateResult(
            passed=report.total_trades >= min_trades,
            gate_name="min_trades",
            criteria={"min_trades": min_trades},
            actual={"total_trades": report.total_trades},
            reason=f"Need {min_trades} trades, have {report.total_trades}"
            if report.total_trades < min_trades
            else None,
        )
    )

    # 2. Profit gate — minimum absolute net PnL (primary)
    min_net_pnl = thresholds["min_net_pnl"]
    net_pnl_ok = report.net_pnl >= min_net_pnl
    gates.append(
        GateResult(
            passed=net_pnl_ok,
            gate_name="min_net_pnl",
            criteria={"min_net_pnl": min_net_pnl},
            actual={"net_pnl": report.net_pnl},
            reason=f"Net PnL {report.net_pnl:.2f} < {min_net_pnl:.2f}" if not net_pnl_ok else None,
        )
    )

    # 2b. Profit gate — minimum per-trade expectancy (primary)
    min_expectancy = thresholds["min_expectancy"]
    expectancy_ok = report.expectancy is not None and report.expectancy >= min_expectancy
    gates.append(
        GateResult(
            passed=expectancy_ok,
            gate_name="min_expectancy",
            criteria={"min_expectancy": min_expectancy},
            actual={"expectancy": report.expectancy},
            reason=(f"Expectancy {report.expectancy} < {min_expectancy}" if not expectancy_ok else None),
        )
    )

    # 3. Sharpe ratio
    min_sharpe = thresholds["min_sharpe"]
    sharpe_ok = report.sharpe_ratio is not None and report.sharpe_ratio >= min_sharpe
    gates.append(
        GateResult(
            passed=sharpe_ok,
            gate_name="min_sharpe_ratio",
            criteria={"min_sharpe": min_sharpe},
            actual={"sharpe_ratio": report.sharpe_ratio},
            reason=f"Sharpe {report.sharpe_ratio} < {min_sharpe}" if not sharpe_ok else None,
        )
    )

    # 4. Max drawdown
    max_dd = thresholds["max_drawdown_pct"]
    dd_ok = report.max_drawdown_pct <= max_dd
    gates.append(
        GateResult(
            passed=dd_ok,
            gate_name="max_drawdown",
            criteria={"max_drawdown_pct": max_dd},
            actual={"max_drawdown_pct": report.max_drawdown_pct},
            reason=f"Drawdown {report.max_drawdown_pct:.1f}% > {max_dd}%" if not dd_ok else None,
        )
    )

    # 5. Win rate
    min_wr = thresholds["min_win_rate"]
    wr_ok = report.win_rate >= min_wr
    gates.append(
        GateResult(
            passed=wr_ok,
            gate_name="min_win_rate",
            criteria={"min_win_rate": min_wr},
            actual={"win_rate": report.win_rate},
            reason=f"Win rate {report.win_rate:.2f} < {min_wr}" if not wr_ok else None,
        )
    )

    # 6. Profit factor
    min_pf = thresholds["min_profit_factor"]
    pf_ok = report.profit_factor is not None and report.profit_factor >= min_pf
    gates.append(
        GateResult(
            passed=pf_ok,
            gate_name="min_profit_factor",
            criteria={"min_profit_factor": min_pf},
            actual={"profit_factor": report.profit_factor},
            reason=f"PF {report.profit_factor} < {min_pf}" if not pf_ok else None,
        )
    )

    # 7. No active degradation
    gates.append(
        GateResult(
            passed=not report.is_degraded,
            gate_name="no_degradation",
            criteria={"is_degraded": False},
            actual={"is_degraded": report.is_degraded, "drift_flags": report.drift_flags},
            reason=report.degradation_reason if report.is_degraded else None,
        )
    )

    # 8. Probabilistic Sharpe Ratio (López de Prado §14.7.2). Corrects
    # naive Sharpe for short track records, negative skew, and fat tails.
    # Fail-closed when None — a degenerate input (insufficient samples,
    # zero variance, non-finite returns) cannot satisfy the gate.
    min_psr = thresholds["min_psr"]
    psr_ok = report.psr is not None and report.psr >= min_psr
    gates.append(
        GateResult(
            passed=psr_ok,
            gate_name="min_psr",
            criteria={"min_psr": min_psr},
            actual={"psr": report.psr},
            reason=(f"PSR {report.psr} < {min_psr}" if not psr_ok else None),
        )
    )

    # 9. Deflated Sharpe Ratio (López de Prado §14.7.3). Adds a
    # selection-bias correction on top of PSR — the benchmark is the
    # expected max Sharpe under H0: SR=0 across N trials. Fail-closed
    # when None: missing cohort data cannot satisfy the gate.
    min_dsr = thresholds["min_dsr"]
    dsr_ok = report.dsr is not None and report.dsr >= min_dsr
    gates.append(
        GateResult(
            passed=dsr_ok,
            gate_name="min_dsr",
            criteria={"min_dsr": min_dsr},
            actual={"dsr": report.dsr},
            reason=(f"DSR {report.dsr} < {min_dsr}" if not dsr_ok else None),
        )
    )

    return gates


#: Stages that require evidence from shadow or live execution, not just
#: backtest. Promotion past these stages on a backtest report alone was
#: the gap through which a strategy with a good backtest but no forward
#: evidence could reach the final stages.
_STAGES_REQUIRING_LIVE_EVIDENCE: frozenset[str] = frozenset({"approved", "live"})

#: Evaluation types that count as live evidence. ``backtest`` is
#: explicitly excluded — that's the entire point of the gate.
_LIVE_EVIDENCE_TYPES: frozenset[str] = frozenset({"shadow", "live"})


def check_live_evidence_gate(
    *,
    target_stage: str,
    evaluation_type: str,
) -> GateResult:
    """Forward-evidence gate.

    Refuses to promote a candidate to ``approved`` or ``live`` based on
    a backtest report alone. The strategy must have been observed in
    shadow or live mode and produced evaluation metrics from REAL
    execution before advancing into the production-impact stages.

    Why this gate exists: a backtest alone can look excellent (an
    overfit variant can show a Sharpe near 1) and still fail on real
    prices. Requiring forward evidence before ``approved`` keeps the
    final stages for strategies that have survived out-of-sample.

    Returns a passing GateResult when the target_stage doesn't require
    live evidence (i.e. anything earlier than 'approved'). Returns a
    failing GateResult when a backtest report is used to advance to
    approved/live.
    """
    if target_stage not in _STAGES_REQUIRING_LIVE_EVIDENCE:
        return GateResult(
            passed=True,
            gate_name="live_evidence",
            criteria={"target_stage": target_stage, "required_evaluation_type": "(any)"},
            actual={"evaluation_type": evaluation_type},
            reason=None,
        )

    has_live_evidence = evaluation_type in _LIVE_EVIDENCE_TYPES
    return GateResult(
        passed=has_live_evidence,
        gate_name="live_evidence",
        criteria={
            "target_stage": target_stage,
            "required_evaluation_type": sorted(_LIVE_EVIDENCE_TYPES),
        },
        actual={"evaluation_type": evaluation_type},
        reason=(
            f"target_stage={target_stage!r} requires evidence from "
            f"{sorted(_LIVE_EVIDENCE_TYPES)}, got evaluation_type={evaluation_type!r}"
            if not has_live_evidence
            else None
        ),
    )


#: Promotion gates by lifecycle tier. Generic, textbook-level starting points
#: (Sharpe 0.5 → 1.0, PSR/DSR per Bailey & López de Prado), not tuned values.
#: Profit gates only require a non-negative result: dollar targets depend on
#: account size and belong in an operator's own configuration.
_RESEARCH_GATES: dict[str, Any] = {
    "min_trades": 30,
    "min_sharpe": 0.5,
    "max_drawdown_pct": 25.0,
    "min_win_rate": 0.30,
    "min_profit_factor": 1.0,
    "min_net_pnl": 0.0,
    "min_expectancy": 0.0,
    "min_psr": 0.60,
    # DSR is stricter than PSR by construction — its benchmark is the expected
    # MAX Sharpe under H0: SR=0 across N trials, not zero — so its thresholds
    # sit slightly below PSR's.
    "min_dsr": 0.50,
}
_FORWARD_GATES: dict[str, Any] = {
    **_RESEARCH_GATES,
    "min_sharpe": 0.75,
    "max_drawdown_pct": 20.0,
    "min_win_rate": 0.35,
    "min_profit_factor": 1.1,
    "min_psr": 0.80,
    "min_dsr": 0.70,
}
_PRODUCTION_GATES: dict[str, Any] = {
    **_FORWARD_GATES,
    "min_trades": 50,
    "min_sharpe": 1.0,
    "max_drawdown_pct": 15.0,
    "min_win_rate": 0.40,
    "min_profit_factor": 1.2,
    "min_psr": 0.95,
    "min_dsr": 0.90,
}
#: Lifecycle stage → gate tier. Unknown stages use the research tier.
GATE_TIERS: dict[str, dict[str, Any]] = {
    "backtested": _RESEARCH_GATES,
    "walk_forward": _RESEARCH_GATES,
    "wf_validated": _RESEARCH_GATES,
    "sandbox": _FORWARD_GATES,
    "sb_validated": _FORWARD_GATES,
    "shadow": _FORWARD_GATES,
    "sh_validated": _FORWARD_GATES,
    # Paper approval: the forward tier, so a paper strategy can pass it.
    "approved": _FORWARD_GATES,
    "live": _PRODUCTION_GATES,
}

#: The steps an operator may tune, and the gates they may tune there:
#: key -> (type, lowest, highest). ``min_net_pnl`` and ``min_expectancy`` are
#: not here, and profit factor stops at 1.0: no setting lets a losing run pass.
EDITABLE_STAGES: tuple[str, ...] = ("backtested", "approved")
EDITABLE_GATES: dict[str, tuple[type, float, float]] = {
    "min_trades": (int, 1, 1000),
    "min_sharpe": (float, 0.0, 10.0),
    "max_drawdown_pct": (float, 1.0, 100.0),
    "min_win_rate": (float, 0.0, 1.0),
    "min_profit_factor": (float, 1.0, 10.0),
    "min_psr": (float, 0.0, 1.0),
    "min_dsr": (float, 0.0, 1.0),
}


def default_thresholds(stage: str) -> dict[str, Any]:
    """The built-in thresholds for ``stage``, before any saved values."""
    return _gate_thresholds(stage)


def _gate_thresholds(stage: str) -> dict[str, Any]:
    """Gate thresholds for ``stage``; they tighten as the stage advances.

    Profit gates (``min_net_pnl``, ``min_expectancy``, ``min_profit_factor``)
    encode the primary objective — the strategy must actually be profitable.
    Risk gates (``min_sharpe``, ``max_drawdown_pct``, ``min_win_rate``,
    ``min_trades``, ``min_psr``, ``min_dsr``) are binding constraints.
    """
    return dict(GATE_TIERS.get(stage, _RESEARCH_GATES))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _mean(values: list[float]) -> float | None:
    if not values:
        return None
    return sum(values) / len(values)


def _std(values: list[float]) -> float | None:
    if len(values) < 2:
        return None
    mu = sum(values) / len(values)
    variance = sum((v - mu) ** 2 for v in values) / (len(values) - 1)
    return math.sqrt(variance)


def _synthetic_equity_curve(pnls: list[float], initial: float) -> list[float]:
    """Build equity curve from cumulative PnL."""
    curve = [initial]
    equity = initial
    for p in pnls:
        equity += p
        curve.append(equity)
    return curve


def _to_period_returns(equities: list[float]) -> list[float]:
    """Convert equity series to period-over-period returns."""
    if len(equities) < 2:
        return []
    return [(equities[i] - equities[i - 1]) / equities[i - 1] for i in range(1, len(equities)) if equities[i - 1] != 0]


def _rolling_sharpe(
    returns: list[float],
    window: int,
    risk_free_rate: float,
) -> list[float]:
    """Compute rolling Sharpe ratios."""
    if len(returns) < window:
        return []
    results = []
    for i in range(window, len(returns) + 1):
        chunk = returns[i - window : i]
        s = compute_sharpe_ratio(chunk, risk_free_rate)
        if s is not None:
            results.append(s)
    return results


def _autocorrelation(values: list[float], lag: int = 1) -> float | None:
    """Lag-1 autocorrelation of a series."""
    n = len(values)
    if n <= lag + 1:
        return None
    mu = sum(values) / n
    numerator = sum((values[i] - mu) * (values[i - lag] - mu) for i in range(lag, n))
    denominator = sum((v - mu) ** 2 for v in values)
    if abs(denominator) < 1e-12:
        return None
    return numerator / denominator


def _empty_report() -> EvaluationReport:
    return EvaluationReport(
        total_trades=0,
        winning_trades=0,
        losing_trades=0,
        win_rate=0.0,
        total_pnl=0.0,
        total_fees=0.0,
        net_pnl=0.0,
        sharpe_ratio=None,
        sortino_ratio=None,
        calmar_ratio=None,
        max_drawdown_pct=0.0,
        max_drawdown_duration_hours=None,
        profit_factor=None,
        expectancy=None,
        avg_win=None,
        avg_loss=None,
        avg_slippage_bps=None,
        total_slippage_cost=None,
        avg_latency_ms=None,
        capital_utilization_pct=None,
        return_on_capital=None,
        max_exposure=None,
        rolling_sharpe_std=None,
        pnl_autocorrelation=None,
        is_degraded=False,
        degradation_reason=None,
        drift_flags=[],
        psr=None,
        dsr=None,
    )
