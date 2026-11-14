"""Tests for funding_gap utility (B11 — no-arb gap filter)."""

from __future__ import annotations

import math

import pytest

from platform_models.funding_gap import (
    BASE_APY_2026Q2,
    GAP_SIGMA_2026Q2,
    USDT_APY_2026Q2,
    compute_gap,
    compute_gap_stats,
    fair_funding_carry,
    r_per_8h,
)


@pytest.mark.unit
class TestRPer8H:
    def test_apy_to_per_8h(self) -> None:
        # 4.5% APY ÷ (365×3) ≈ 4.1096e-5
        assert math.isclose(r_per_8h(0.045), 4.5 / (365 * 3 * 100), rel_tol=1e-6)

    def test_zero_apy_yields_zero(self) -> None:
        assert r_per_8h(0.0) == 0.0


@pytest.mark.unit
class TestFairFundingCarry:
    def test_eth_carry_positive(self) -> None:
        # USDT 4.5% > ETH 3.0%, so r_carry > 0
        fair = fair_funding_carry("ETH-USDT")
        expected = r_per_8h(0.045) - r_per_8h(0.030)
        assert math.isclose(fair, expected, rel_tol=1e-9)
        assert fair > 0

    def test_avax_carry_negative(self) -> None:
        # AVAX 8.0% > USDT 4.5%, so r_carry < 0
        fair = fair_funding_carry("AVAX-USDT")
        assert fair < 0

    def test_unknown_symbol_raises(self) -> None:
        with pytest.raises(KeyError):
            fair_funding_carry("DOGE-USDT")


@pytest.mark.unit
class TestComputeGap:
    def test_gap_is_actual_minus_fair(self) -> None:
        actual = 1e-4
        fair = fair_funding_carry("ETH-USDT")
        gap = compute_gap(actual_funding=actual, symbol="ETH-USDT")
        assert math.isclose(gap, actual - fair, rel_tol=1e-9)


@pytest.mark.unit
class TestComputeGapStats:
    def test_stats_from_history(self) -> None:
        # 5 events for ETH-USDT
        history = [1e-4, 2e-4, -1e-4, 3e-4, 0.0]
        stats = compute_gap_stats(actual_history=history, symbol="ETH-USDT")
        assert stats is not None
        fair = fair_funding_carry("ETH-USDT")
        gaps = [r - fair for r in history]
        mean = sum(gaps) / len(gaps)
        # population std with ddof=1
        var = sum((g - mean) ** 2 for g in gaps) / (len(gaps) - 1)
        std = var**0.5
        assert math.isclose(stats.mean, mean, rel_tol=1e-9)
        assert math.isclose(stats.sigma, std, rel_tol=1e-9)
        assert stats.n == 5

    def test_insufficient_history_returns_none(self) -> None:
        # Need at least 2 events to compute sample std (ddof=1)
        assert compute_gap_stats(actual_history=[1e-4], symbol="ETH-USDT") is None
        assert compute_gap_stats(actual_history=[], symbol="ETH-USDT") is None

    def test_window_truncation(self) -> None:
        # When window_size set, only the last N events are used.
        history = [1e-4] * 100 + [9e-4]  # last value is an outlier
        full = compute_gap_stats(actual_history=history, symbol="ETH-USDT", window=None)
        last_two = compute_gap_stats(actual_history=history, symbol="ETH-USDT", window=2)
        assert full is not None and last_two is not None
        # Last-two sigma is dominated by the outlier; full-history sigma is not.
        assert last_two.sigma > full.sigma

    def test_nan_in_history_returns_none(self) -> None:
        """Corrupted funding feeds with NaN are rejected to prevent silent
        poisoning of downstream z-score comparisons. Returns None rather than
        propagating NaN."""
        assert (
            compute_gap_stats(
                actual_history=[1e-4, float("nan"), 2e-4],
                symbol="ETH-USDT",
            )
            is None
        )

    def test_inf_in_history_returns_none(self) -> None:
        """Infinite funding rates are rejected (non-finite inputs)."""
        assert (
            compute_gap_stats(
                actual_history=[1e-4, float("inf"), 2e-4],
                symbol="ETH-USDT",
            )
            is None
        )
        assert (
            compute_gap_stats(
                actual_history=[1e-4, float("-inf"), 2e-4],
                symbol="ETH-USDT",
            )
            is None
        )


@pytest.mark.unit
class TestConstants:
    def test_apy_snapshot_keys(self) -> None:
        # Snapshot covers the 3 backtest-validated symbols + BTC for future expansion
        for sym in ("ETH-USDT", "AVAX-USDT", "ADA-USDT", "BTC-USDT"):
            assert sym in BASE_APY_2026Q2

    def test_usdt_apy_value(self) -> None:
        assert USDT_APY_2026Q2 == 0.045


@pytest.mark.unit
class TestGapSigmaSnapshot:
    def test_gap_sigma_snapshot_keys(self) -> None:
        """ETH/AVAX/ADA are in the snapshot; BTC is intentionally omitted
        (not in the original 3-symbol validation backtest)."""
        for sym in ("ETH-USDT", "AVAX-USDT", "ADA-USDT"):
            assert sym in GAP_SIGMA_2026Q2
        assert "BTC-USDT" not in GAP_SIGMA_2026Q2

    def test_gap_sigma_values_positive(self) -> None:
        """All σ values must be strictly positive (a zero or negative σ
        would make the z-score threshold degenerate)."""
        for sym, sigma in GAP_SIGMA_2026Q2.items():
            assert sigma > 0, f"{sym} σ={sigma} must be > 0"

    def test_gap_sigma_is_immutable(self) -> None:
        """MappingProxyType must prevent in-place mutation."""
        with pytest.raises(TypeError):
            GAP_SIGMA_2026Q2["ETH-USDT"] = 0.0  # type: ignore[index]
