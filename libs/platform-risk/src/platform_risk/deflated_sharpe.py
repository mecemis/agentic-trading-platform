"""Deflated Sharpe Ratio (DSR) and Probabilistic Sharpe Ratio (PSR).

Reference: López de Prado, *Advances in Financial Machine Learning* (2018)
Ch 8; Bailey & López de Prado, "The Sharpe Ratio Efficient Frontier" (2012)
and "The Deflated Sharpe Ratio" (2014).

These quantify how much of an observed Sharpe ratio survives:

* **finite sample length** — a high Sharpe over few observations is weak
  evidence (PSR);
* **non-normal returns** — left skew and fat tails inflate a naive Sharpe
  (PSR adjusts the variance of the Sharpe estimator for skew/kurtosis);
* **multiple testing / selection bias** — the best of N backtested
  configurations has an inflated Sharpe even if all N are worthless. DSR
  deflates against the *expected maximum* Sharpe under N independent trials
  (Marcos' 3rd Law of Backtesting: report a Sharpe with its trial count N).

Motivation in this codebase: the validation ladder's H5 gate is a raw
``portfolio_sharpe ≥ 0.5`` floor with no multiple-testing deflation. This
module adds the missing deflation so candidates can be held to an **H5b
deflated-Sharpe gate** (``evaluate_deflated_sharpe_gate``).

Units: the low-level functions take Sharpe ratios in **per-period** units
(same frequency as the underlying returns) — the caller ensures consistency.
The high-level gate accepts a per-period return series plus *annualised*
trial Sharpes and does the conversions.

Pure stdlib (``math`` + ``statistics``) — no NumPy — matching the style of
``buckets.py`` and the Carver allocator.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from statistics import NormalDist

#: Standard normal for CDF / inverse-CDF.
_NORMAL = NormalDist()

#: Euler–Mascheroni constant, used in the expected-maximum-Sharpe estimator.
_EULER_MASCHERONI = 0.5772156649015329


@dataclass(frozen=True)
class SharpeStats:
    """Per-period Sharpe and its distributional moments.

    * ``sharpe`` — mean/stddev of the return series (per-period, NOT annualised).
    * ``skewness`` — third standardised moment.
    * ``kurtosis`` — fourth standardised moment, NON-excess (3.0 == normal).
    * ``n_observations`` — number of returns.
    """

    sharpe: float
    skewness: float
    kurtosis: float
    n_observations: int


@dataclass(frozen=True)
class DeflatedSharpeResult:
    """Outcome of the H5b deflated-Sharpe gate."""

    passed: bool
    dsr: float
    psr_vs_zero: float
    observed_sharpe_annualized: float
    benchmark_sharpe_annualized: float
    n_trials: int
    n_observations: int
    skewness: float
    kurtosis: float
    dsr_threshold: float
    reason: str


def sharpe_stats(returns: Sequence[float]) -> SharpeStats:
    """Compute per-period Sharpe + skew + (non-excess) kurtosis from returns.

    Raises:
        ValueError: if fewer than 2 returns, or the series has zero volatility
            (Sharpe undefined).
    """
    n = len(returns)
    if n < 2:
        raise ValueError("need at least 2 returns to compute Sharpe statistics")
    mean = statistics.fmean(returns)
    sd = statistics.pstdev(returns)
    if sd <= 0.0:
        raise ValueError("return series has zero volatility; Sharpe undefined")
    z = [(r - mean) / sd for r in returns]
    skewness = statistics.fmean([zi**3 for zi in z])
    kurtosis = statistics.fmean([zi**4 for zi in z])
    return SharpeStats(sharpe=mean / sd, skewness=skewness, kurtosis=kurtosis, n_observations=n)


def probabilistic_sharpe_ratio(
    observed_sharpe: float,
    benchmark_sharpe: float,
    n_observations: int,
    skewness: float,
    kurtosis: float,
) -> float:
    """P(true Sharpe > ``benchmark_sharpe``) given a finite, non-normal sample.

    All Sharpe inputs are per-period. ``kurtosis`` is non-excess (3 == normal).
    Bailey & López de Prado (2012):

        PSR = Φ[ (ŜR − SR*) · √(n−1) / √(1 − γ₃·ŜR + (γ₄−1)/4·ŜR²) ]

    Raises:
        ValueError: if ``n_observations`` < 2.
    """
    if n_observations < 2:
        raise ValueError("need at least 2 observations")
    variance_term = 1.0 - skewness * observed_sharpe + (kurtosis - 1.0) / 4.0 * observed_sharpe**2
    denom = math.sqrt(max(1e-12, variance_term))
    z = (observed_sharpe - benchmark_sharpe) * math.sqrt(n_observations - 1) / denom
    return _NORMAL.cdf(z)


def expected_maximum_sharpe(sharpe_variance: float, n_trials: int) -> float:
    """Expected maximum Sharpe across ``n_trials`` independent trials.

    ``sharpe_variance`` is the variance of the per-period Sharpe estimates
    across the trials. Per Bailey & López de Prado (2014):

        E[max ŜR] ≈ √V · [ (1−γ)·Z⁻¹(1 − 1/N) + γ·Z⁻¹(1 − 1/(N·e)) ]

    Returns 0.0 for a single trial or non-positive variance (no deflation).
    """
    if n_trials < 2 or sharpe_variance <= 0.0:
        return 0.0
    z1 = _NORMAL.inv_cdf(1.0 - 1.0 / n_trials)
    z2 = _NORMAL.inv_cdf(1.0 - 1.0 / (n_trials * math.e))
    return math.sqrt(sharpe_variance) * ((1.0 - _EULER_MASCHERONI) * z1 + _EULER_MASCHERONI * z2)


def deflated_sharpe_ratio(
    observed_sharpe: float,
    sharpe_variance: float,
    n_trials: int,
    n_observations: int,
    skewness: float,
    kurtosis: float,
) -> float:
    """Deflated Sharpe Ratio = PSR evaluated against the expected-max-Sharpe benchmark.

    All Sharpe inputs are per-period. Returns a probability in [0, 1].
    """
    sr_star = expected_maximum_sharpe(sharpe_variance, n_trials)
    return probabilistic_sharpe_ratio(observed_sharpe, sr_star, n_observations, skewness, kurtosis)


def evaluate_deflated_sharpe_gate(
    returns: Sequence[float],
    *,
    trial_sharpes_annualized: Sequence[float],
    n_trials: int | None = None,
    periods_per_year: float = 365.0,
    dsr_threshold: float = 0.95,
) -> DeflatedSharpeResult:
    """H5b gate: does the strategy's Sharpe survive multiple-testing deflation?

    Args:
        returns: per-period (e.g. daily) return series of the candidate.
        trial_sharpes_annualized: annualised Sharpes of the configurations
            searched — used to estimate the cross-trial Sharpe variance. (For
            VSC: the per-symbol Sharpes.)
        n_trials: effective number of trials. Defaults to
            ``len(trial_sharpes_annualized)``; pass a larger value to model a
            wider search space than the observed trials.
        periods_per_year: annualisation factor for the return frequency
            (365 for daily crypto).
        dsr_threshold: pass threshold on the DSR (default 0.95).
    """
    stats = sharpe_stats(returns)
    effective_trials = n_trials if n_trials is not None else len(trial_sharpes_annualized)
    var_annualized = statistics.pvariance(trial_sharpes_annualized) if len(trial_sharpes_annualized) > 1 else 0.0
    var_period = var_annualized / periods_per_year
    sr_star_period = expected_maximum_sharpe(var_period, effective_trials)
    dsr = probabilistic_sharpe_ratio(stats.sharpe, sr_star_period, stats.n_observations, stats.skewness, stats.kurtosis)
    psr_vs_zero = probabilistic_sharpe_ratio(stats.sharpe, 0.0, stats.n_observations, stats.skewness, stats.kurtosis)
    annualize = math.sqrt(periods_per_year)
    passed = dsr >= dsr_threshold
    reason = (
        f"DSR {dsr:.4f} {'>=' if passed else '<'} {dsr_threshold:.2f} "
        f"(ann Sharpe {stats.sharpe * annualize:.2f} vs deflated benchmark "
        f"{sr_star_period * annualize:.2f}; N={effective_trials}, T={stats.n_observations}, "
        f"skew={stats.skewness:.2f}, kurt={stats.kurtosis:.2f})"
    )
    return DeflatedSharpeResult(
        passed=passed,
        dsr=dsr,
        psr_vs_zero=psr_vs_zero,
        observed_sharpe_annualized=stats.sharpe * annualize,
        benchmark_sharpe_annualized=sr_star_period * annualize,
        n_trials=effective_trials,
        n_observations=stats.n_observations,
        skewness=stats.skewness,
        kurtosis=stats.kurtosis,
        dsr_threshold=dsr_threshold,
        reason=reason,
    )


__all__ = [
    "DeflatedSharpeResult",
    "SharpeStats",
    "deflated_sharpe_ratio",
    "evaluate_deflated_sharpe_gate",
    "expected_maximum_sharpe",
    "probabilistic_sharpe_ratio",
    "sharpe_stats",
]
