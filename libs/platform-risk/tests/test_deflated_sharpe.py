"""Tests for Deflated Sharpe Ratio (DSR) / Probabilistic Sharpe Ratio (PSR).

AFML (Lopez de Prado 2018) Ch 8 / Bailey & Lopez de Prado 2012/2014.
All low-level functions operate in per-period (per-return) units.
"""

from __future__ import annotations

import math

import pytest

from platform_risk.deflated_sharpe import (
    DeflatedSharpeResult,
    deflated_sharpe_ratio,
    evaluate_deflated_sharpe_gate,
    expected_maximum_sharpe,
    probabilistic_sharpe_ratio,
    sharpe_stats,
)

pytestmark = pytest.mark.unit


def _series(mean: float, noise: float, n: int) -> list[float]:
    """Deterministic series with given per-period mean and stddev=noise."""
    return [mean + (noise if i % 2 == 0 else -noise) for i in range(n)]


# --- probabilistic_sharpe_ratio -------------------------------------------


def test_psr_is_half_when_observed_equals_benchmark() -> None:
    assert probabilistic_sharpe_ratio(0.1, 0.1, n_observations=100, skewness=0.0, kurtosis=3.0) == pytest.approx(0.5)


def test_psr_above_half_when_observed_exceeds_benchmark() -> None:
    assert probabilistic_sharpe_ratio(0.2, 0.0, n_observations=100, skewness=0.0, kurtosis=3.0) > 0.5


def test_psr_increases_with_more_observations() -> None:
    few = probabilistic_sharpe_ratio(0.1, 0.0, n_observations=50, skewness=0.0, kurtosis=3.0)
    many = probabilistic_sharpe_ratio(0.1, 0.0, n_observations=500, skewness=0.0, kurtosis=3.0)
    assert many > few


def test_psr_penalises_negative_skew() -> None:
    neutral = probabilistic_sharpe_ratio(0.1, 0.0, n_observations=200, skewness=0.0, kurtosis=3.0)
    neg_skew = probabilistic_sharpe_ratio(0.1, 0.0, n_observations=200, skewness=-2.0, kurtosis=3.0)
    assert neg_skew < neutral


def test_psr_penalises_high_kurtosis() -> None:
    normal = probabilistic_sharpe_ratio(0.1, 0.0, n_observations=200, skewness=0.0, kurtosis=3.0)
    fat = probabilistic_sharpe_ratio(0.1, 0.0, n_observations=200, skewness=0.0, kurtosis=50.0)
    assert fat < normal


def test_psr_bounded_in_unit_interval() -> None:
    assert 0.0 <= probabilistic_sharpe_ratio(5.0, 0.0, n_observations=1000, skewness=0.0, kurtosis=3.0) <= 1.0


def test_psr_raises_on_too_few_observations() -> None:
    with pytest.raises(ValueError):
        probabilistic_sharpe_ratio(0.1, 0.0, n_observations=1, skewness=0.0, kurtosis=3.0)


# --- expected_maximum_sharpe ----------------------------------------------


def test_expected_max_sharpe_zero_for_single_trial() -> None:
    assert expected_maximum_sharpe(sharpe_variance=1.0, n_trials=1) == 0.0


def test_expected_max_sharpe_zero_for_zero_variance() -> None:
    assert expected_maximum_sharpe(sharpe_variance=0.0, n_trials=100) == 0.0


def test_expected_max_sharpe_increases_with_trials() -> None:
    assert expected_maximum_sharpe(1.0, 100) > expected_maximum_sharpe(1.0, 10)


def test_expected_max_sharpe_increases_with_variance() -> None:
    assert expected_maximum_sharpe(2.0, 50) > expected_maximum_sharpe(1.0, 50)


def test_expected_max_sharpe_positive_for_multiple_trials() -> None:
    assert expected_maximum_sharpe(1.0, 10) > 0.0


# --- deflated_sharpe_ratio ------------------------------------------------


def test_dsr_decreases_with_more_trials() -> None:
    common = {
        "observed_sharpe": 0.15,
        "sharpe_variance": 0.01,
        "n_observations": 700,
        "skewness": 0.0,
        "kurtosis": 3.0,
    }
    few = deflated_sharpe_ratio(n_trials=5, **common)
    many = deflated_sharpe_ratio(n_trials=1000, **common)
    assert many < few


def test_dsr_bounded_in_unit_interval() -> None:
    d = deflated_sharpe_ratio(0.15, sharpe_variance=0.01, n_trials=100, n_observations=700, skewness=0.0, kurtosis=3.0)
    assert 0.0 <= d <= 1.0


# --- sharpe_stats ----------------------------------------------------------


def test_sharpe_stats_raises_on_too_few_returns() -> None:
    with pytest.raises(ValueError):
        sharpe_stats([0.01])


def test_sharpe_stats_raises_on_zero_variance() -> None:
    with pytest.raises(ValueError):
        sharpe_stats([0.01, 0.01, 0.01])


def test_sharpe_stats_positive_for_positive_mean_series() -> None:
    s = sharpe_stats(_series(0.01, 0.005, 100))
    assert s.sharpe > 0
    assert s.n_observations == 100


def test_sharpe_stats_symmetric_series_has_near_zero_skew() -> None:
    s = sharpe_stats(_series(0.0, 0.01, 200))  # zero mean → perfectly symmetric ±noise
    assert abs(s.skewness) < 1e-6


# --- evaluate_deflated_sharpe_gate (H5b) ----------------------------------


def test_gate_passes_for_strong_series_few_trials() -> None:
    returns = _series(0.004, 0.004, 600)  # per-period Sharpe ~1.0 → huge
    res = evaluate_deflated_sharpe_gate(
        returns, trial_sharpes_annualized=[1.0, 1.2, 0.9, 1.1, 0.8, 1.3], periods_per_year=365.0
    )
    assert isinstance(res, DeflatedSharpeResult)
    assert res.passed is True
    assert res.dsr >= res.dsr_threshold


def test_gate_fails_under_aggressive_trial_count() -> None:
    returns = _series(0.0003, 0.02, 400)  # weak edge
    res = evaluate_deflated_sharpe_gate(
        returns, trial_sharpes_annualized=[0.3, 1.5, 0.2, 2.0], n_trials=5000, periods_per_year=365.0
    )
    assert res.passed is False
    assert res.dsr < res.dsr_threshold


def test_gate_defaults_n_trials_to_number_of_trial_sharpes() -> None:
    returns = _series(0.002, 0.01, 300)
    res = evaluate_deflated_sharpe_gate(returns, trial_sharpes_annualized=[0.5, 0.6, 0.7])
    assert res.n_trials == 3


def test_gate_reports_annualized_observed_sharpe() -> None:
    returns = _series(0.001, 0.01, 366)  # even n → per-period SR = 0.1 exactly → annualised ~1.91
    res = evaluate_deflated_sharpe_gate(returns, trial_sharpes_annualized=[1.0, 1.0], periods_per_year=365.0)
    assert res.observed_sharpe_annualized == pytest.approx(0.1 * math.sqrt(365), rel=1e-6)


def test_gate_reason_is_populated_and_differs_by_outcome() -> None:
    strong = evaluate_deflated_sharpe_gate(_series(0.004, 0.004, 600), trial_sharpes_annualized=[1.0, 1.1])
    weak = evaluate_deflated_sharpe_gate(_series(0.0003, 0.02, 400), trial_sharpes_annualized=[0.3, 1.5], n_trials=5000)
    assert strong.reason and weak.reason
    assert strong.reason != weak.reason


def test_gate_passed_iff_dsr_meets_threshold() -> None:
    res = evaluate_deflated_sharpe_gate(
        _series(0.002, 0.01, 500), trial_sharpes_annualized=[0.5, 0.6, 0.7], dsr_threshold=0.95
    )
    assert res.passed == (res.dsr >= 0.95)
