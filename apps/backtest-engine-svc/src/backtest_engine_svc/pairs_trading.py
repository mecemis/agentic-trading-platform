"""Pairs trading on cointegrating price series.

Reference: Chan, *Algorithmic Trading: Winning Strategies and Their
Rationale* (2013), Section 2.6 (Cointegrated ADF / CADF test) and
Section 3.2 (Bollinger band mean reversion strategy).

Algorithm
---------
1. Compute hedge ratio ``beta`` via OLS regression of ``y`` on ``x``.
2. Form spread series ``s_t = y_t - beta * x_t``.
3. Compute rolling z-score ``z_t`` over a fixed lookback window.
4. Bollinger band rule (symmetric, market-neutral):

   * ``z_t < -entry_zscore`` -> LONG spread (long y, short ``beta * x``)
   * ``z_t > +entry_zscore`` -> SHORT spread (short y, long ``beta * x``)
   * z crosses ``+/- exit_zscore`` toward zero -> close

The hedge ratio is computed once from the initial ``lookback`` window
(in-sample) and held constant for the simulation. Re-estimating
``beta`` on every bar would introduce look-ahead bias proportional to
how the rolling regression sees future returns when computing the
slope. Chan deliberately uses a "frozen" hedge ratio in his GLD-USO
example (Section 3.2, Table 3.2).

Implementation notes
--------------------
* Pure Python: no numpy / scipy / statsmodels. The 3x3 OLS used in the
  ADF test is solved via Gauss-Jordan elimination.
* All public value types are ``@dataclass(frozen=True)``.
* No clock or I/O — fully unit-testable from a list of floats.
"""

from __future__ import annotations

from dataclasses import dataclass

# ---------------------------------------------------------------------------
# Public value types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PairsTradingParams:
    """User-tunable parameters for the Bollinger-band pairs strategy."""

    lookback: int = 20
    """Rolling window length (in bars) used for the z-score and the
    initial hedge-ratio fit."""

    entry_zscore: float = 1.0
    """Absolute z-score threshold for entering a position. Standard
    Chan default: 1.0 (one standard deviation)."""

    exit_zscore: float = 0.0
    """Absolute z-score threshold for closing the position. ``0.0``
    means "exit at the mean" (pure mean reversion)."""

    partner_symbol: str = ""
    """Symbol of the second leg (the ``x`` series)."""


@dataclass(frozen=True)
class PairsTrade:
    """One closed pairs trade — both legs together."""

    side: str
    """``'long_spread'`` (long y, short x) or ``'short_spread'``."""

    entry_idx: int
    exit_idx: int
    entry_y: float
    entry_x: float
    exit_y: float
    exit_x: float
    hedge_ratio: float
    pnl: float
    """Net PnL after slippage + fees on all four trade legs (open y,
    open x, close y, close x)."""


# ---------------------------------------------------------------------------
# Hedge ratio (OLS slope)
# ---------------------------------------------------------------------------


def compute_hedge_ratio(y: list[float], x: list[float]) -> float:
    """Return ``beta`` that minimises ``sum((y - beta*x - alpha)^2)``.

    Centered formula: ``beta = cov(x, y) / var(x)``. We deliberately
    drop ``alpha`` from the return value — for a stationary spread
    ``alpha`` becomes the long-run mean and is absorbed by the rolling
    z-score's mean term.

    Raises
    ------
    ValueError
        If the inputs have different lengths, fewer than 2 points, or
        if ``x`` has zero variance (``beta`` would be undefined).
    """
    if len(y) != len(x):
        raise ValueError("y and x must have the same length")
    if len(y) < 2:
        raise ValueError("y and x must have at least 2 elements")

    n = len(y)
    mean_x = sum(x) / n
    mean_y = sum(y) / n
    cov = 0.0
    var = 0.0
    for i in range(n):
        dx = x[i] - mean_x
        cov += dx * (y[i] - mean_y)
        var += dx * dx
    if var < 1e-18:
        raise ValueError("x has zero variance, cannot compute hedge ratio")
    return cov / var


# ---------------------------------------------------------------------------
# Augmented Dickey-Fuller test (lag = 1, with constant, no trend)
# ---------------------------------------------------------------------------


def adf_test_statistic(series: list[float]) -> float:
    """Augmented Dickey-Fuller t-statistic on ``lambda``.

    Regression model (Chan, Section 2.4, equation following 2.13)::

        delta_y_t = lambda * y_{t-1} + alpha * delta_y_{t-1} + mu + eps_t

    Tests ``H0: lambda = 0`` (the series has a unit root, i.e. is
    non-stationary). A strongly negative t-statistic rejects ``H0``,
    suggesting the series is mean-reverting.

    Critical values for ``n ~= 250`` (Chan, Table 2.1):

    * 90% : -2.57
    * 95% : -2.87
    * 99% : -3.46

    Returns
    -------
    float
        ``lambda / se(lambda)``. Returns ``0.0`` when the regression
        is degenerate (all rows identical, zero residual variance,
        etc.) — by convention a non-rejection of ``H0``.

    Raises
    ------
    ValueError
        If ``len(series) < 10`` (need a few observations after taking
        first and second differences).
    """
    if len(series) < 10:
        raise ValueError("ADF test requires at least 10 observations")

    n = len(series)
    delta_y = [series[i] - series[i - 1] for i in range(1, n)]  # length n-1
    # The regression is on indices where we have all three: y_{t-1},
    # delta_y_t, and delta_y_{t-1}. We use t = 2 .. n-1, giving n-2
    # observations.
    target: list[float] = delta_y[1:]  # length n-2
    lag_y: list[float] = series[1 : n - 1]  # y_{t-1} for t = 2..n-1
    lag_d: list[float] = [delta_y[i] - 0.0 for i in range(0, n - 2)]  # delta_y_{t-1}

    if len(target) < 4:
        return 0.0

    # Normal equations for a 3-regressor OLS with intercept absorbed
    # into a "1" column (regressors: lag_y, lag_d, 1).
    return _ols_t_stat_first(lag_y, lag_d, target)


# ---------------------------------------------------------------------------
# Cointegration (CADF) test
# ---------------------------------------------------------------------------


def cointegration_test(y: list[float], x: list[float]) -> tuple[float, float]:
    """Run the CADF test: OLS hedge then ADF on the residuals.

    Returns
    -------
    tuple[float, float]
        ``(beta, t_stat)``. The pair is cointegrating at 95%
        (``n ~= 250``) iff ``t_stat < -3.36`` (Chan, Table 2.1, MacKinnon
        critical values for two cointegrating variables).
    """
    beta = compute_hedge_ratio(y, x)
    spread = [y[i] - beta * x[i] for i in range(len(y))]
    return beta, adf_test_statistic(spread)


# ---------------------------------------------------------------------------
# Simulator
# ---------------------------------------------------------------------------


def simulate_pairs_trading(
    y: list[float],
    x: list[float],
    params: PairsTradingParams,
    *,
    initial_capital: float = 100_000.0,
    slippage_bps: float = 5.0,
    fee_rate_bps: float = 10.0,
    regime_history: list[str] | None = None,
    regime_filter: frozenset[str] | None = None,
) -> tuple[list[PairsTrade], float, list[float]]:
    """Run the Bollinger-band pairs strategy on aligned price series.

    Trade sizing convention (Chan, Section 3.2): one "spread unit" =
    one share of ``y`` plus ``-beta`` shares of ``x``. PnL is computed
    on this unit basis, so the absolute equity numbers depend on the
    units of ``y`` and ``x``. The strategy is direction-symmetric and
    market-neutral by construction (delta-hedged via beta).

    Costs (slippage + fees) are charged on all four legs of a round-
    trip: open y, open x, close y, close x. ``slippage_bps`` and
    ``fee_rate_bps`` are summed and applied to the absolute notional
    of each leg.

    Regime gating
    -------------
    When ``regime_filter`` is provided (with ``regime_history`` matching
    the length of ``y`` / ``x``), the simulator skips signal evaluation
    on bars whose regime is NOT in the filter set. Open positions still
    accrue equity-curve marks across these bars but neither a new entry
    nor an early exit can fire until the regime returns to a matching
    value. End-of-data force-close runs unconditionally so the trade
    book and equity curve stay consistent.

    The two regime-related parameters must be used together: pass
    ``regime_history`` and ``regime_filter`` (a non-empty
    ``frozenset[str]`` of allowed regime labels), or pass neither —
    ``regime_filter is None`` disables the gate and every bar is
    evaluated regardless of regime.

    Parameters
    ----------
    y, x
        Price series, same length, aligned in time.
    params
        Strategy parameters (see :class:`PairsTradingParams`).
    initial_capital
        Starting equity. Tracked but not used for sizing (one spread
        unit per signal).
    slippage_bps, fee_rate_bps
        Per-leg cost model.
    regime_history
        Per-bar regime label, index-parallel to ``y`` and ``x``. When
        ``None`` (default), the regime gate is disabled.
    regime_filter
        Set of allowed regime labels. When ``None`` (default), the
        regime gate is disabled.

    Returns
    -------
    tuple[list[PairsTrade], float, list[float]]
        ``(trades, final_equity, equity_curve)``. ``equity_curve`` has
        the same length as ``y``; the first ``lookback`` entries are
        the warm-up plateau at ``initial_capital``.
    """
    if len(y) != len(x):
        raise ValueError("y and x must have the same length")
    n = len(y)

    use_regime_filter = regime_filter is not None and regime_history is not None
    if (regime_filter is None) != (regime_history is None):
        raise ValueError("regime_filter and regime_history must both be provided or both omitted")
    if use_regime_filter and regime_history is not None and len(regime_history) != n:
        raise ValueError("regime_history length must equal y / x length when regime filter is in use")

    if n < params.lookback + 2 or params.lookback < 2:
        return ([], initial_capital, [initial_capital] * n)

    # Hedge ratio computed once on the in-sample warm-up window.
    try:
        beta = compute_hedge_ratio(y[: params.lookback], x[: params.lookback])
    except ValueError:
        # Constant partner price (or otherwise degenerate) — no signal.
        return ([], initial_capital, [initial_capital] * n)

    spread = [y[i] - beta * x[i] for i in range(n)]

    trades: list[PairsTrade] = []
    position = 0  # +1 = long spread, -1 = short spread, 0 = flat
    entry_idx = 0
    equity = initial_capital
    equity_curve: list[float] = [initial_capital] * params.lookback

    cost_rate = (slippage_bps + fee_rate_bps) / 10_000.0

    for t in range(params.lookback, n):
        # Regime gating: skip both entry and exit evaluation on bars
        # whose regime is not in the filter set. Open positions hold
        # across these bars (production parity) — the strategy just
        # won't open / flip / close on signal during non-matching
        # regimes. Equity is still appended so the curve stays
        # length-equal to ``y``.
        if use_regime_filter and regime_history is not None and regime_history[t] not in regime_filter:  # type: ignore[operator]
            equity_curve.append(equity)
            continue

        window = spread[t - params.lookback : t]
        mu = sum(window) / params.lookback
        var = sum((s - mu) ** 2 for s in window) / params.lookback
        sigma = var**0.5

        if sigma < 1e-12:
            equity_curve.append(equity)
            continue

        z = (spread[t] - mu) / sigma

        if position == 0:
            if z < -params.entry_zscore:
                position = +1
                entry_idx = t
            elif z > params.entry_zscore:
                position = -1
                entry_idx = t
        else:
            should_exit = (position == +1 and z >= -params.exit_zscore) or (position == -1 and z <= params.exit_zscore)
            if should_exit:
                trade = _close_pairs_trade(
                    y=y,
                    x=x,
                    beta=beta,
                    entry_idx=entry_idx,
                    exit_idx=t,
                    position=position,
                    cost_rate=cost_rate,
                )
                trades.append(trade)
                equity += trade.pnl
                position = 0

        equity_curve.append(equity)

    # Force-close any open position at the last bar so ``trades`` and
    # ``final_equity`` are consistent with the equity curve.
    if position != 0 and n > 0:
        last = n - 1
        trade = _close_pairs_trade(
            y=y,
            x=x,
            beta=beta,
            entry_idx=entry_idx,
            exit_idx=last,
            position=position,
            cost_rate=cost_rate,
        )
        trades.append(trade)
        equity += trade.pnl
        # Replace the last equity-curve value with the post-close
        # equity so the curve agrees with ``final_equity``.
        if equity_curve:
            equity_curve[-1] = equity

    return trades, equity, equity_curve


# ---------------------------------------------------------------------------
# Internals
# ---------------------------------------------------------------------------


def _close_pairs_trade(
    *,
    y: list[float],
    x: list[float],
    beta: float,
    entry_idx: int,
    exit_idx: int,
    position: int,
    cost_rate: float,
) -> PairsTrade:
    """Compute net PnL and build a ``PairsTrade`` record."""
    y_pnl = (y[exit_idx] - y[entry_idx]) * position
    x_pnl = -(x[exit_idx] - x[entry_idx]) * beta * position
    gross = y_pnl + x_pnl

    notional = abs(y[entry_idx]) + abs(beta * x[entry_idx]) + abs(y[exit_idx]) + abs(beta * x[exit_idx])
    costs = notional * cost_rate
    net = gross - costs

    return PairsTrade(
        side="long_spread" if position == +1 else "short_spread",
        entry_idx=entry_idx,
        exit_idx=exit_idx,
        entry_y=y[entry_idx],
        entry_x=x[entry_idx],
        exit_y=y[exit_idx],
        exit_x=x[exit_idx],
        hedge_ratio=beta,
        pnl=net,
    )


def _ols_t_stat_first(
    x1: list[float],
    x2: list[float],
    target: list[float],
) -> float:
    """OLS ``target ~ b1*x1 + b2*x2 + b0`` -> t-stat for ``b1``.

    Solves the 3x3 normal equations directly via Gauss-Jordan. Returns
    ``0.0`` on a singular system or zero residual variance, both of
    which represent "no information" rather than a failed test.
    """
    n = len(target)
    if n < 4 or len(x1) != n or len(x2) != n:
        return 0.0

    # Build X'X (3x3 symmetric) and X'y (length 3).
    # X columns are [x1, x2, 1].
    s11 = s12 = s10 = 0.0
    s22 = s20 = 0.0
    s00 = float(n)
    sy1 = sy2 = sy0 = 0.0

    for i in range(n):
        a = x1[i]
        b = x2[i]
        ti = target[i]
        s11 += a * a
        s12 += a * b
        s10 += a
        s22 += b * b
        s20 += b
        sy1 += a * ti
        sy2 += b * ti
        sy0 += ti

    # Augmented matrix [X'X | X'y | I_3] for combined solve + inverse.
    # We need both the coefficient vector and (X'X)^{-1}[0, 0] for the
    # variance of b1. Easiest: invert X'X via Gauss-Jordan, multiply
    # by X'y for the coefficients, read off [0, 0] of the inverse.
    m: list[list[float]] = [
        [s11, s12, s10, 1.0, 0.0, 0.0],
        [s12, s22, s20, 0.0, 1.0, 0.0],
        [s10, s20, s00, 0.0, 0.0, 1.0],
    ]

    if not _gauss_jordan_inplace(m):
        return 0.0

    # Inverse is now in columns 3..5; coefficients = inverse @ X'y.
    inv: list[list[float]] = [[m[i][3 + j] for j in range(3)] for i in range(3)]
    xty: list[float] = [sy1, sy2, sy0]
    b1: float = inv[0][0] * xty[0] + inv[0][1] * xty[1] + inv[0][2] * xty[2]
    b2: float = inv[1][0] * xty[0] + inv[1][1] * xty[1] + inv[1][2] * xty[2]
    b0: float = inv[2][0] * xty[0] + inv[2][1] * xty[1] + inv[2][2] * xty[2]

    # Residual variance: sigma^2 = SSR / (n - k), k = 3.
    ssr = 0.0
    for i in range(n):
        pred = b1 * x1[i] + b2 * x2[i] + b0
        e = target[i] - pred
        ssr += e * e
    dof = n - 3
    if dof <= 0:
        return 0.0
    sigma2 = ssr / dof
    if sigma2 <= 0.0:
        return 0.0

    var_b1 = sigma2 * inv[0][0]
    if var_b1 <= 0.0:
        return 0.0
    se_b1 = float(var_b1**0.5)
    return float(b1) / se_b1


def _gauss_jordan_inplace(m: list[list[float]]) -> bool:
    """Reduce ``m`` (3 rows, 6 cols) to RREF; left half becomes I.

    Returns ``False`` if the left half is singular (no unique inverse).
    """
    rows = len(m)
    cols_left = rows  # invert a square block on the left
    for col in range(cols_left):
        # Partial pivot.
        pivot_row = col
        pivot_val = abs(m[col][col])
        for r in range(col + 1, rows):
            if abs(m[r][col]) > pivot_val:
                pivot_val = abs(m[r][col])
                pivot_row = r
        if pivot_val < 1e-18:
            return False
        if pivot_row != col:
            m[col], m[pivot_row] = m[pivot_row], m[col]

        # Normalize pivot row.
        pv = m[col][col]
        for j in range(len(m[col])):
            m[col][j] /= pv

        # Eliminate the column from all other rows.
        for r in range(rows):
            if r == col:
                continue
            factor = m[r][col]
            if factor == 0.0:
                continue
            for j in range(len(m[r])):
                m[r][j] -= factor * m[col][j]

    return True
