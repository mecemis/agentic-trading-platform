"""Unit tests for the Probabilistic Sharpe Ratio (PSR).

Reference: López de Prado, "Advances in Financial Machine Learning"
(2018), §14.7.2; Bailey & López de Prado, "The Sharpe Ratio Efficient
Frontier" (2012).
"""

from __future__ import annotations

import math
import random

import pytest
from evaluation_svc.metrics import compute_psr


@pytest.mark.unit
def test_psr_returns_none_for_too_few_observations() -> None:
    # T < 3 is degenerate.
    assert compute_psr([0.01, 0.02]) is None
    assert compute_psr([]) is None
    assert compute_psr([0.01]) is None


@pytest.mark.unit
def test_psr_returns_none_for_zero_variance() -> None:
    # All returns equal → std = 0 → SR undefined.
    assert compute_psr([0.01, 0.01, 0.01, 0.01, 0.01]) is None


@pytest.mark.unit
def test_psr_returns_none_for_nan_input() -> None:
    assert compute_psr([0.01, math.nan, 0.02, 0.03, 0.04]) is None
    # Also reject infinities.
    assert compute_psr([0.01, math.inf, 0.02, 0.03, 0.04]) is None


@pytest.mark.unit
def test_psr_high_when_sharpe_is_high_and_t_is_large() -> None:
    # Synthetic: 252 daily returns at mu=0.001, sigma=0.01.
    # SR_hat ≈ 0.1 per day = ~1.6 annualized. With 252 obs and gaussian
    # returns, PSR vs SR*=0 should be very close to 1.
    random.seed(42)
    returns = [random.gauss(0.001, 0.01) for _ in range(252)]
    psr = compute_psr(returns, sr_benchmark=0.0)
    assert psr is not None
    assert psr > 0.95


@pytest.mark.unit
def test_psr_low_when_sharpe_is_zero() -> None:
    # Mean-zero returns → naive SR ≈ 0 → PSR vs SR*=0 ≈ 0.5.
    # We pick a seed that yields a near-zero sample SR (within ~0.03)
    # so the PSR test isn't flaky against random sampling noise.
    random.seed(100)
    returns = [random.gauss(0.0, 0.01) for _ in range(252)]
    psr = compute_psr(returns, sr_benchmark=0.0)
    assert psr is not None
    assert 0.3 < psr < 0.7  # near 50% under H0


@pytest.mark.unit
def test_psr_decreases_with_negative_skew_at_same_sharpe() -> None:
    # Two return series with the same baseline distribution but different
    # skew. The negatively-skewed one should have a LOWER PSR.
    base = [0.01, 0.01, 0.01, 0.01, 0.01, 0.01, 0.01, 0.01, 0.01, 0.01] * 10
    pos_skew = base.copy()
    pos_skew[0] = 0.50  # one big positive outlier
    neg_skew = base.copy()
    neg_skew[0] = -0.48  # one big negative outlier (offset slightly)

    psr_pos = compute_psr(pos_skew, sr_benchmark=0.0)
    psr_neg = compute_psr(neg_skew, sr_benchmark=0.0)
    assert psr_pos is not None
    assert psr_neg is not None
    # If the skew-adjustment is correct, positive-skew PSR > negative-skew PSR.
    assert psr_pos > psr_neg


@pytest.mark.unit
def test_psr_increases_with_more_data_at_same_sharpe() -> None:
    # Same return distribution, longer track record → higher PSR.
    random.seed(42)
    short_series = [random.gauss(0.001, 0.01) for _ in range(30)]
    random.seed(42)
    long_series = [random.gauss(0.001, 0.01) for _ in range(300)]
    psr_short = compute_psr(short_series, sr_benchmark=0.0)
    psr_long = compute_psr(long_series, sr_benchmark=0.0)
    assert psr_short is not None
    assert psr_long is not None
    assert psr_long > psr_short
