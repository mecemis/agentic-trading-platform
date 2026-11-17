"""B11 — simulate_funding_arb with entry_model=ackerer_gap_filter.

After the snapshot-σ pivot (2026-05-19): σ is looked up from
GAP_SIGMA_2026Q2 rather than computed from the causal funding history.
Tests that relied on online σ are updated to use gap magnitudes that
are unambiguously above or below the snapshot σ value.
"""

from __future__ import annotations

import random

import pytest
from backtest_engine_svc.funding_arb import (
    FundingArbParams,
    simulate_funding_arb,
)

from platform_models.funding_gap import GAP_SIGMA_2026Q2, fair_funding_carry

_ETH_SIGMA = GAP_SIGMA_2026Q2["ETH-USDT"]  # 9.5e-5


def _gen_aligned_series(
    n_bars: int,
    n_funding: int,
    *,
    rate_gen,  # callable: idx -> rate
    bar_close_ms_step: int = 60 * 60 * 1000,  # 1h bars
    funding_step_ms: int = 8 * 60 * 60 * 1000,  # 8h funding
    start_ms: int = 1_700_000_000_000,
    price: float = 100.0,
) -> tuple[list[float], list[int], list[float], list[int]]:
    closes = [price] * n_bars
    candle_close_times_ms = [start_ms + i * bar_close_ms_step for i in range(n_bars)]
    funding_rates = [rate_gen(i) for i in range(n_funding)]
    funding_times_ms = [start_ms + i * funding_step_ms for i in range(n_funding)]
    return closes, candle_close_times_ms, funding_rates, funding_times_ms


@pytest.mark.unit
class TestAckererBT:
    def test_default_entry_model_is_sign_flip(self) -> None:
        """No entry_model kwarg → existing v1 behavior unchanged."""
        random.seed(1)
        closes, ctimes, rates, ftimes = _gen_aligned_series(
            n_bars=300,
            n_funding=40,
            rate_gen=lambda i: 0.0001 * (1 if i % 4 < 2 else -1),
        )
        params = FundingArbParams(lookback_events=8, entry_threshold=5e-5)

        trades_default, eq_default, curve_default = simulate_funding_arb(
            closes=closes,
            candle_close_times_ms=ctimes,
            funding_rates=rates,
            funding_times_ms=ftimes,
            params=params,
        )
        trades_explicit, eq_explicit, curve_explicit = simulate_funding_arb(
            closes=closes,
            candle_close_times_ms=ctimes,
            funding_rates=rates,
            funding_times_ms=ftimes,
            params=params,
            entry_model="sign_flip",
        )
        # Exact equivalence: byte-for-byte same outcome.
        assert [t.entry_idx for t in trades_default] == [t.entry_idx for t in trades_explicit]
        assert eq_default == eq_explicit
        assert curve_default == curve_explicit

    def test_ackerer_produces_fewer_trades_than_baseline_noisy_series(self) -> None:
        """Ackerer is selective: with entry_sigma_mult=2.5 and snapshot σ=9.5e-5,
        only gaps > 2.5 × 9.5e-5 = 2.375e-4 fire.  sign_flip fires on
        every positive/negative window-mean exceedance of 5e-5 — far more
        permissive.  High-variance series (gauss 2e-3) ≫ snapshot σ so
        ackerer fires more often than an ultra-conservative threshold would,
        but sign_flip still fires on far more bars because it uses a tight
        5e-5 absolute threshold, not a per-bar z-score gate.
        seed=21, lookback_events=4 to make sign_flip fire frequently."""
        rng = random.Random(21)
        fair = fair_funding_carry("ETH-USDT")

        def rate_gen(i: int) -> float:  # large variance relative to snapshot σ
            return fair + rng.gauss(0, 2e-3)

        closes, ctimes, rates, ftimes = _gen_aligned_series(
            n_bars=2_000,
            n_funding=250,
            rate_gen=rate_gen,
        )
        params = FundingArbParams(lookback_events=4, entry_threshold=5e-5)

        baseline_trades, _, _ = simulate_funding_arb(
            closes=closes,
            candle_close_times_ms=ctimes,
            funding_rates=rates,
            funding_times_ms=ftimes,
            params=params,
            entry_model="sign_flip",
        )
        ackerer_trades, _, _ = simulate_funding_arb(
            closes=closes,
            candle_close_times_ms=ctimes,
            funding_rates=rates,
            funding_times_ms=ftimes,
            params=params,
            entry_model="ackerer_gap_filter",
            symbol="ETH-USDT",
            entry_sigma_mult=2.5,
            exit_sigma_mult=0.25,
            min_history=21,
        )
        assert len(ackerer_trades) < len(baseline_trades)

    def test_ackerer_below_min_history_no_trades(self) -> None:
        random.seed(3)
        closes, ctimes, rates, ftimes = _gen_aligned_series(
            n_bars=80,
            n_funding=10,
            rate_gen=lambda i: 0.0001,
        )
        params = FundingArbParams(lookback_events=21)
        trades, _, curve = simulate_funding_arb(
            closes=closes,
            candle_close_times_ms=ctimes,
            funding_rates=rates,
            funding_times_ms=ftimes,
            params=params,
            entry_model="ackerer_gap_filter",
            symbol="ETH-USDT",
            min_history=21,
        )
        assert trades == []
        # Strengthen: confirm the _append_mtm skip path runs every bar,
        # populating the curve. A silent short-circuit returning an empty
        # curve would also satisfy `trades == []` but is a different bug.
        assert len(curve) == len(closes)

    def test_unknown_entry_model_raises(self) -> None:
        closes, ctimes, rates, ftimes = _gen_aligned_series(
            n_bars=50,
            n_funding=10,
            rate_gen=lambda i: 0.0001,
        )
        with pytest.raises(ValueError, match="unknown_entry_model"):
            simulate_funding_arb(
                closes=closes,
                candle_close_times_ms=ctimes,
                funding_rates=rates,
                funding_times_ms=ftimes,
                params=FundingArbParams(),
                entry_model="not_a_real_thing",
            )

    def test_ackerer_without_symbol_raises(self) -> None:
        closes, ctimes, rates, ftimes = _gen_aligned_series(
            n_bars=50,
            n_funding=10,
            rate_gen=lambda i: 0.0001,
        )
        with pytest.raises(ValueError, match="ackerer_gap_filter requires symbol"):
            simulate_funding_arb(
                closes=closes,
                candle_close_times_ms=ctimes,
                funding_rates=rates,
                funding_times_ms=ftimes,
                params=FundingArbParams(),
                entry_model="ackerer_gap_filter",
                # symbol intentionally omitted
            )

    def test_ackerer_unknown_symbol_yields_no_trades(self) -> None:
        """Symbols not in GAP_SIGMA_2026Q2 fail closed — no trades produced.

        DOGE-USDT has no snapshot σ. The ackerer path must return 'flat'
        or 'hold' for every bar, producing zero trades rather than raising
        or silently using a stale σ.
        """
        closes, ctimes, rates, ftimes = _gen_aligned_series(
            n_bars=500,
            n_funding=60,
            rate_gen=lambda i: 1e-3,  # large rate — would fire on known symbol
        )
        trades, _, _ = simulate_funding_arb(
            closes=closes,
            candle_close_times_ms=ctimes,
            funding_rates=rates,
            funding_times_ms=ftimes,
            params=FundingArbParams(lookback_events=21),
            entry_model="ackerer_gap_filter",
            symbol="DOGE-USDT",
            entry_sigma_mult=1.0,
            exit_sigma_mult=0.25,
            min_history=1,
        )
        assert trades == []

    def test_ackerer_sigma_override_takes_precedence(self) -> None:
        """gap_sigma_override=0.001 >> snapshot σ=9.5e-5 → strictly fewer trades.

        The override simulates a walk-forward fold where σ is calibrated from
        the train window alone. A very large override σ raises the z-score bar
        so high that the ackerer filter almost never fires, producing fewer
        trades than the snapshot-σ default.
        """

        fair = fair_funding_carry("ETH-USDT")

        # Rates that produce gaps consistently above snapshot σ (9.5e-5)
        # but well below the override σ (0.001).  e.g. fair + 5×snapshot σ.
        gap_size = 5 * _ETH_SIGMA  # ≈ 4.75e-4 — above snapshot, below override
        closes, ctimes, rates, ftimes = _gen_aligned_series(
            n_bars=2_000,
            n_funding=250,
            rate_gen=lambda i: fair + gap_size,
            price=100.0,
        )
        params = FundingArbParams(lookback_events=4, entry_threshold=5e-5)

        # Default snapshot σ = 9.5e-5; gap = 4.75e-4 → z ≈ 5 → fires.
        snapshot_trades, _, _ = simulate_funding_arb(
            closes=closes,
            candle_close_times_ms=ctimes,
            funding_rates=rates,
            funding_times_ms=ftimes,
            params=params,
            entry_model="ackerer_gap_filter",
            symbol="ETH-USDT",
            entry_sigma_mult=1.0,
            exit_sigma_mult=0.25,
            min_history=1,
        )
        # Override σ = 0.001; gap = 4.75e-4 → z ≈ 0.475 < 1.0 → never fires.
        override_trades, _, _ = simulate_funding_arb(
            closes=closes,
            candle_close_times_ms=ctimes,
            funding_rates=rates,
            funding_times_ms=ftimes,
            params=params,
            entry_model="ackerer_gap_filter",
            symbol="ETH-USDT",
            entry_sigma_mult=1.0,
            exit_sigma_mult=0.25,
            min_history=1,
            gap_sigma_override=0.001,
        )
        # Override suppresses all trades.
        assert len(snapshot_trades) > 0, "snapshot should produce trades"
        assert len(override_trades) < len(snapshot_trades), (
            f"override should produce fewer trades: snapshot={len(snapshot_trades)}, override={len(override_trades)}"
        )
