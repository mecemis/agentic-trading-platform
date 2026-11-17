"""Unit tests for the Deflated Sharpe Ratio (DSR).

Reference: López de Prado, "Advances in Financial Machine Learning"
(2018), §14.7.3; Bailey & López de Prado (2014).
"""

from __future__ import annotations

import math
import random

import pytest
from evaluation_svc.metrics import (
    _EULER_MASCHERONI,
    _inverse_normal_cdf,
    compute_dsr,
    compute_psr,
)

# ---------------------------------------------------------------------------
# Inverse standard Normal CDF (quantile function).
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_inverse_normal_cdf_known_values() -> None:
    # Phi^-1(0.5) = 0 exactly (mean of standard Normal).
    assert _inverse_normal_cdf(0.5) == pytest.approx(0.0, abs=1e-9)
    # Phi^-1(0.975) ≈ 1.959964 (the 95% two-sided z-score).
    assert _inverse_normal_cdf(0.975) == pytest.approx(1.959964, abs=1e-4)
    # Phi^-1(0.025) ≈ -1.959964 (symmetry).
    assert _inverse_normal_cdf(0.025) == pytest.approx(-1.959964, abs=1e-4)
    # Phi^-1(0.999) ≈ 3.090232 (one-sided tail).
    assert _inverse_normal_cdf(0.999) == pytest.approx(3.090232, abs=1e-4)


@pytest.mark.unit
def test_inverse_normal_cdf_extreme_tail_high() -> None:
    # Phi^-1(0.9999) ≈ 3.7190165 — exercises the upper-tail branch.
    z = _inverse_normal_cdf(0.9999)
    assert z == pytest.approx(3.7190165, abs=1e-4)


@pytest.mark.unit
def test_inverse_normal_cdf_extreme_tail_low() -> None:
    # Phi^-1(0.0001) ≈ -3.7190165 — exercises the lower-tail branch.
    z = _inverse_normal_cdf(0.0001)
    assert z == pytest.approx(-3.7190165, abs=1e-4)


@pytest.mark.unit
def test_inverse_normal_cdf_raises_on_zero() -> None:
    with pytest.raises(ValueError):
        _inverse_normal_cdf(0.0)


@pytest.mark.unit
def test_inverse_normal_cdf_raises_on_one() -> None:
    with pytest.raises(ValueError):
        _inverse_normal_cdf(1.0)


# ---------------------------------------------------------------------------
# compute_dsr() — degenerate inputs.
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_dsr_returns_none_when_n_trials_lt_2() -> None:
    # N < 2 — variance across trials is undefined.
    returns = [0.001, -0.002, 0.003, 0.001, -0.001, 0.002] * 5
    assert compute_dsr(returns, sr_trials=[]) is None
    assert compute_dsr(returns, sr_trials=[1.0]) is None


@pytest.mark.unit
def test_dsr_returns_none_when_var_zero() -> None:
    # All trial SRs identical → V[{SR_n}] = 0 → SR* undefined.
    returns = [0.001, -0.002, 0.003, 0.001, -0.001, 0.002] * 5
    assert compute_dsr(returns, sr_trials=[1.0, 1.0, 1.0, 1.0]) is None


@pytest.mark.unit
def test_dsr_returns_none_when_returns_too_short() -> None:
    # T < 3 — PSR underneath returns None.
    short = [0.01, 0.02]
    assert compute_dsr(short, sr_trials=[0.5, 1.0, 1.5, 2.0]) is None


@pytest.mark.unit
def test_dsr_returns_none_when_trials_have_nan() -> None:
    # Non-finite trial SRs are rejected.
    returns = [0.001, -0.002, 0.003, 0.001, -0.001, 0.002] * 5
    assert compute_dsr(returns, sr_trials=[0.5, math.nan, 1.5]) is None
    assert compute_dsr(returns, sr_trials=[0.5, math.inf, 1.5]) is None


# ---------------------------------------------------------------------------
# compute_dsr() — relationship with PSR and trial-bias correction.
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_dsr_with_low_n_close_to_psr() -> None:
    """DSR with very small V[SR] approaches PSR(0) since SR* ~ 0."""
    random.seed(42)
    returns = [random.gauss(0.001, 0.01) for _ in range(252)]
    # Trials with extremely tight variance — SR* benchmark approaches 0.
    sr_trials = [1.0, 1.0 + 1e-9]
    dsr = compute_dsr(returns, sr_trials=sr_trials)
    psr_0 = compute_psr(returns, sr_benchmark=0.0)
    assert dsr is not None
    assert psr_0 is not None
    # Within a small tolerance — sigma_SR is tiny so SR* ≈ 0.
    assert abs(dsr - psr_0) < 1e-3


@pytest.mark.unit
def test_dsr_decreases_with_more_trials() -> None:
    """Same returns + same V[SR] but larger N → DSR strictly lower.

    Adding more trials raises the expected-max-Sharpe bar (Phi^-1(1 - 1/N)
    grows with N), tightening the gate.
    """
    random.seed(42)
    returns = [random.gauss(0.001, 0.01) for _ in range(252)]
    # Two cohorts with the same standard deviation (~0.5 across SRs)
    # but different N. We construct symmetric pairs around 1.0 so the
    # variance is preserved across cohorts.
    small_cohort = [0.5, 1.5]  # N=2, same V
    large_cohort = [0.5, 1.5] * 10  # N=20, same V (sample variance preserved)
    dsr_small = compute_dsr(returns, sr_trials=small_cohort)
    dsr_large = compute_dsr(returns, sr_trials=large_cohort)
    assert dsr_small is not None
    assert dsr_large is not None
    # More trials → SR* benchmark grows → DSR drops.
    assert dsr_large < dsr_small


@pytest.mark.unit
def test_dsr_decreases_with_higher_variance_across_trials() -> None:
    """Same N but larger V[{SR_n}] → DSR strictly lower.

    A wider spread of trial SRs implies more luck-fueled outliers are
    expected, raising SR* and tightening the gate.
    """
    random.seed(42)
    returns = [random.gauss(0.001, 0.01) for _ in range(252)]
    tight_trials = [0.9, 1.0, 1.1, 1.0, 0.95]  # low variance
    wide_trials = [0.0, 0.5, 1.0, 1.5, 2.0]  # high variance
    dsr_tight = compute_dsr(returns, sr_trials=tight_trials)
    dsr_wide = compute_dsr(returns, sr_trials=wide_trials)
    assert dsr_tight is not None
    assert dsr_wide is not None
    assert dsr_wide < dsr_tight


@pytest.mark.unit
def test_dsr_known_synthetic() -> None:
    """Hand-computed example, locked to a regression value.

    Setup: returns are Gaussian with mu=0.001, sigma=0.01 over T=252.
    This yields a per-period SR ~ 0.21 (daily frequency).

    Cohort: N=10 daily-frequency trial SRs evenly spaced 0.00..0.18.
    sigma across trials ~ 0.0606 (period-frequency). Plugging into
    the formula gives SR* ~ 0.0953 in period frequency, which is below
    sr_hat=0.21 — so DSR is high but strictly less than PSR(0).

    The expected DSR value is locked to four decimal places as a
    regression check on the inverse-normal-CDF + PSR composition.
    """
    random.seed(42)
    returns = [random.gauss(0.001, 0.01) for _ in range(252)]
    # Trial SRs in DAILY frequency to match the returns frequency.
    sr_trials = [0.0, 0.02, 0.04, 0.06, 0.08, 0.10, 0.12, 0.14, 0.16, 0.18]
    dsr = compute_dsr(returns, sr_trials=sr_trials)
    assert dsr is not None
    assert 0.0 <= dsr <= 1.0
    # Cross-check against PSR(0): DSR < PSR(0) because SR* > 0.
    psr_0 = compute_psr(returns, sr_benchmark=0.0)
    assert psr_0 is not None
    assert dsr < psr_0
    # Lock the expected value (regression check).
    assert dsr == pytest.approx(0.9604, abs=1e-3)


@pytest.mark.unit
def test_dsr_uses_euler_mascheroni_constant() -> None:
    """The implementation references the Euler-Mascheroni constant."""
    # Sanity: confirm the constant has the expected value to many places.
    assert pytest.approx(0.5772156649, abs=1e-9) == _EULER_MASCHERONI
