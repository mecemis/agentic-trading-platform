"""Splitting a share's return into the part the world explains and the rest.

The screen can say a company is cheap. It could not say why the price moved, and
"petrochemicals follow oil" is a sentence about a sector, not a measurement of a
company. This module turns it into one.

Three factors, chosen because they are the ones a Turkish share is plausibly
driven by and because we have honest daily data for each:

* **market** — XU100. Most of what any BIST share does on a given day.
* **oil** — XLE, the energy-sector ETF, standing in for crude. Not perfect: it
  carries US equity beta as well as the oil price. It is what exists — the
  actual crude ETFs (USO, BNO, XOP, DBC) have ZERO bars in this database.
* **fx** — USD/TRY. A POSITIVE fx beta means the share rises as the lira weakens,
  which is the exporter's sign; an importer or an FX-indebted balance sheet
  gives the opposite.

**Timing is not cosmetic here.** BIST closes at 18:10 Istanbul — 11:10 in New
York, more than two hours before the NYSE opens. So *today's* XLE return happens
entirely AFTER Istanbul has shut, and regressing on it would fit a share to
information it could not have had. Oil is therefore lagged one session: what
BIST traded on this morning is the energy move that finished last night. The
ECB's USD/TRY fix lands at 16:15 Istanbul, INSIDE the session, so the currency is
contemporaneous and needs no lag.

**The residual is the output that matters.** A move the three factors account for
is not news. A move they cannot account for is company-specific — and the only
honest way to say "this was about the company, not the market" is to have
measured how much the market usually explains and found this one outside it.

Simple returns rather than log returns, because these numbers are read next to a
price change on a screen and have to mean the same thing as the one the operator
already sees. At daily frequency the difference does not change a beta.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date

import numpy as np

#: Factor order is fixed: it is the column order of the design matrix and the
#: field order of every result, and the two must not drift apart.
FACTORS: tuple[str, ...] = ("market", "oil", "fx")

#: Sessions the oil factor is pushed back by, because the US session that
#: produced it had not happened when Istanbul traded. See the module docstring.
OIL_LAG_SESSIONS = 1

#: Estimation windows, in sessions. The short one explains a move that just
#: happened; the long one describes what the company structurally is. They are
#: different claims and are stored side by side rather than averaged.
SHORT_WINDOW = 60
LONG_WINDOW = 250

#: Below this many aligned observations the fit is not reported at all. Four
#: parameters need considerably more than four points before the betas mean
#: anything, and a half-empty window quietly produces confident nonsense.
MIN_OBSERVATIONS = 40

#: A share that barely trades repeats its previous close, and a run of exact
#: zeroes drags every beta toward zero while the R² looks unremarkable. If fewer
#: than this fraction of sessions actually moved, the series is not a price
#: history — it is a placeholder — and no beta is reported.
MIN_MOVING_FRACTION = 0.5

#: How far a residual has to be from zero, in its own standard deviations,
#: before the move is called company-specific rather than ordinary noise.
UNUSUAL_RESIDUAL_Z = 2.0

#: How large a beta has to be relative to its own standard error before it is
#: reported as measured rather than as noise. Sixty sessions of a market whose
#: R2 is routinely 0.15 will hand back an fx beta near 3 for a company that has
#: no currency exposure at all, and a screen that prints that number without
#: qualification has invented a finding. Two standard errors is the ordinary
#: threshold and is applied per factor, because a company can have a solid
#: market beta and a meaningless oil beta in the same fit.
MIN_ABS_T_STATISTIC = 2.0


@dataclass(frozen=True)
class Betas:
    """One company's measured sensitivities over one window."""

    observations: int
    market: float | None
    oil: float | None
    fx: float | None
    r_squared: float | None
    residual_vol: float | None
    #: Standard error of each beta, same order and same units. Stored rather
    #: than derived on read: a beta without its uncertainty is not a
    #: measurement, and a caller that has to recompute it will eventually not.
    market_se: float | None = None
    oil_se: float | None = None
    fx_se: float | None = None
    #: Set when no fit was produced, naming which guard rejected it. A caller
    #: that wants to explain a gap on screen needs the reason, and an empty
    #: result with no reason is the thing that makes a data gap look like a bug.
    skipped: str | None = None

    def beta_for(self, factor: str) -> float | None:
        return {"market": self.market, "oil": self.oil, "fx": self.fx}.get(factor)

    def std_error_for(self, factor: str) -> float | None:
        return {"market": self.market_se, "oil": self.oil_se, "fx": self.fx_se}.get(factor)

    def t_statistic(self, factor: str) -> float | None:
        beta, error = self.beta_for(factor), self.std_error_for(factor)
        if beta is None or not error:
            return None
        return beta / error

    def is_measured(self, factor: str) -> bool:
        """True when this factor's loading is distinguishable from zero.

        False when the t-statistic is unknown, so an un-estimated beta reads as
        "not shown to matter" rather than as a finding.
        """
        t = self.t_statistic(factor)
        return t is not None and abs(t) >= MIN_ABS_T_STATISTIC


@dataclass(frozen=True)
class Attribution:
    """One session's move, split into what the factors explain and what is left."""

    trade_date: date
    actual: float
    #: Per-factor contribution: the company's beta times that factor's return.
    contributions: Mapping[str, float]
    expected: float
    residual: float
    #: Residual in units of its own historical standard deviation. ``None`` when
    #: the residual volatility is unknown or zero.
    residual_z: float | None
    #: Factors that had no observation this session — a US market holiday while
    #: Istanbul traded, most often. Their contribution is counted as zero and
    #: named here, because dropping the whole session would hide a real price
    #: move from the operator, and silently zeroing it would overstate how much
    #: of the move was company-specific.
    missing: tuple[str, ...] = ()

    @property
    def is_company_specific(self) -> bool:
        """True when the factors cannot account for this move.

        Deliberately false when ``residual_z`` is unknown: "we could not measure
        it" must not read as "it was about the company".
        """
        return self.residual_z is not None and abs(self.residual_z) >= UNUSUAL_RESIDUAL_Z


def returns(series: Sequence[tuple[date, float]]) -> dict[date, float]:
    """Session-over-session simple returns, keyed by the LATER date.

    Consecutive points only — the caller's series may have gaps (a holiday, a
    suspension), and a return spanning a three-week hole is not a daily return.
    Gaps are left out rather than annualised or interpolated, because both of
    those inventions would be indistinguishable from data once stored.
    """
    out: dict[date, float] = {}
    for (_, prev_close), (curr_date, curr_close) in zip(series, series[1:], strict=False):
        if prev_close and prev_close > 0 and curr_close > 0:
            out[curr_date] = (curr_close - prev_close) / prev_close
    return out


def lag(series: Mapping[date, float], dates: Sequence[date]) -> dict[date, float]:
    """Shift a factor back one session along the CALENDAR THE SHARE TRADES ON.

    ``dates`` is the share's own session list, so the lag is one BIST session,
    not one day and not one of the factor's own observations. Shifting by a
    fixed number of days would land on a weekend; shifting along the factor's
    own index would silently skip Turkish holidays.
    """
    out: dict[date, float] = {}
    for previous, current in zip(dates, dates[1:], strict=False):
        value = series.get(previous)
        if value is not None:
            out[current] = value
    return out


def align(
    share: Mapping[date, float],
    factors: Mapping[str, Mapping[date, float]],
) -> tuple[list[date], np.ndarray, np.ndarray]:
    """Dates where the share and EVERY factor have a return, oldest first.

    An inner join, not a fill. A factor carried forward over a day it did not
    publish adds a zero return that never happened, which biases its beta
    downward — the same failure as a repeated close, arriving through a
    different door.
    """
    dated: set[date] = set(share)
    for values in factors.values():
        dated &= set(values)
    common = sorted(dated)
    y = np.array([share[d] for d in common], dtype=float)
    x = np.array([[factors[name][d] for name in FACTORS] for d in common], dtype=float)
    return common, x, y


def fit(x: np.ndarray, y: np.ndarray) -> Betas:
    """Ordinary least squares with an intercept, guarded at both ends.

    The intercept is fitted and then discarded: over a 60-session window it is
    an average daily drift estimated from noise, and reporting it as "alpha"
    would dress up sampling error as a finding.
    """
    n = int(y.size)
    if n < MIN_OBSERVATIONS:
        return _skipped(n, "insufficient_history")

    moving = int(np.count_nonzero(y))
    if moving < MIN_MOVING_FRACTION * n:
        return _skipped(n, "illiquid")

    total = float(np.sum((y - y.mean()) ** 2))
    if total <= 0.0:
        return _skipped(n, "illiquid")

    design = np.column_stack([np.ones(n), x])
    # Rank check before solving: two factors that moved together all window
    # (a lira slide driven by the same shock as the index) leave lstsq free to
    # split the loading between them arbitrarily, and it will, without
    # complaining. Better to report nothing than a beta that is an artefact of
    # which column happened to come first.
    if np.linalg.matrix_rank(design) < design.shape[1]:
        return _skipped(n, "collinear")

    coefficients, *_ = np.linalg.lstsq(design, y, rcond=None)
    residuals = y - design @ coefficients
    residual_ss = float(np.sum(residuals**2))

    # Degrees of freedom: n observations less the four fitted parameters.
    dof = n - design.shape[1]
    residual_vol = float(np.sqrt(residual_ss / dof)) if dof > 0 else None
    errors = _standard_errors(design, residual_ss, dof)

    return Betas(
        observations=n,
        market=float(coefficients[1]),
        oil=float(coefficients[2]),
        fx=float(coefficients[3]),
        r_squared=1.0 - residual_ss / total,
        residual_vol=residual_vol,
        market_se=errors[0],
        oil_se=errors[1],
        fx_se=errors[2],
        skipped=None,
    )


def _standard_errors(design: np.ndarray, residual_ss: float, dof: int) -> tuple[float | None, ...]:
    """Textbook OLS standard errors, one per factor, intercept dropped.

    These assume independent, equal-variance residuals. Daily equity returns
    cluster in volatility, so the true errors are somewhat WIDER than these —
    which means a beta this function calls insignificant genuinely is, while one
    it calls significant is the weaker claim. The bias runs toward saying less,
    which is the correct direction for a number an operator will act on.
    """
    if dof <= 0:
        return (None, None, None)
    try:
        covariance = np.linalg.inv(design.T @ design) * (residual_ss / dof)
    except np.linalg.LinAlgError:
        return (None, None, None)
    variances = np.diag(covariance)[1:]
    return tuple(float(np.sqrt(v)) if v > 0 else None for v in variances)


def attribute(
    betas: Betas, trade_date: date, actual: float, factor_returns: Mapping[str, float | None]
) -> Attribution | None:
    """Split one session's move using an already-measured set of betas.

    ``None`` when the betas were never fitted, rather than falling back to a
    beta of one. An unmeasured company is not an average company.

    Also ``None`` when the MARKET factor is missing: it is the dominant term,
    and a split that omits it would report almost the whole move as
    company-specific. A missing oil or fx observation is survivable and is
    reported in ``missing`` instead.
    """
    if betas.skipped is not None or factor_returns.get("market") is None:
        return None

    contributions: dict[str, float] = {}
    missing: list[str] = []
    for name in FACTORS:
        beta = betas.beta_for(name)
        factor_return = factor_returns.get(name)
        if beta is None:
            return None
        if factor_return is None:
            contributions[name] = 0.0
            missing.append(name)
            continue
        contributions[name] = beta * factor_return

    expected = sum(contributions.values())
    residual = actual - expected
    vol = betas.residual_vol
    return Attribution(
        trade_date=trade_date,
        actual=actual,
        contributions=contributions,
        expected=expected,
        residual=residual,
        residual_z=(residual / vol) if vol else None,
        missing=tuple(missing),
    )


def _skipped(observations: int, reason: str) -> Betas:
    return Betas(
        observations=observations,
        market=None,
        oil=None,
        fx=None,
        r_squared=None,
        residual_vol=None,
        skipped=reason,
    )
