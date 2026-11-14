"""No-arbitrage funding gap (Ackerer 2024 §3, carry-only).

The Ackerer fair-funding formula is::

    fair_funding(t) = (r_USDT - r_base) / (365 × 3)
                      + 0.5 × (perp_price / spot_price - 1)

We use ONLY the carry term. The premium term requires perp + spot prices
at the same funding-settlement timestamp; our DB has 1h candles whose
closes are not aligned with the 00:00/08:00/16:00 UTC funding times, and
the timestamp mismatch produced premium-term noise 38× larger than the
funding rate std in the validation backtest. Dropping the premium term
is conservative and is documented as Caveat 1 in the validation report
(``docs/research/2026-05-19-b11-no-arb-funding-validation-report.md``).

APY constants are a Q2-2026 snapshot of Binance Earn averages. The
runbook ``docs/runbooks/2026-05-19-b11-promotion-playbook.md`` tracks
the quarterly-refresh cadence.

Gap σ snapshot (``GAP_SIGMA_2026Q2``)
--------------------------------------
Per-symbol full-sample ddof=1 standard deviation of the funding gap
(``actual_funding − fair_carry``), computed over the 2-year ETH fixture
used in the validation backtest
(``docs/research/2026-05-19-b11-no-arb-funding-validation-report.md``).

Using a snapshot σ (constant per symbol) rather than an online σ computed
from recent history:

1. **Matches validation semantics exactly** — the Sharpe Δ +0.93/+1.12/+0.90
   was measured under a constant full-sample σ per symbol.
2. **Eliminates the production bug** — the live path was injecting only
   ``_FUNDING_HISTORY_LIMIT=10`` events (below ``min_history=21``), causing
   the ackerer path to structurally never fire.
3. **Simplifies the signal path** — no rolling σ computation; only the
   latest funding rate is needed at decision time.

Refresh cadence: quarterly, per the B11 promotion playbook. Operator
adds a new quarterly key (e.g. ``GAP_SIGMA_2026Q3``) and updates the
``ackerer_gap_filter`` strategy params to point to the new snapshot. The
old snapshot is kept for audit / rollback purposes.

BTC-USDT is intentionally omitted from ``GAP_SIGMA_2026Q2`` — BTC was
not in the original 3-symbol validation backtest. Add after a dedicated
BTC backtest (see B11 Task 5 / WF gate).
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

USDT_APY_2026Q2: float = 0.045

BASE_APY_2026Q2: Mapping[str, float] = MappingProxyType(
    {
        "BTC-USDT": 0.015,
        "ETH-USDT": 0.030,
        "AVAX-USDT": 0.080,
        "ADA-USDT": 0.050,
        "SOL-USDT": 0.060,  # Added 2026-05-20 (B11 expansion, SOL staking ~6%)
        "XRP-USDT": 0.030,  # Added 2026-05-20 (B11 expansion, XRP no staking — set 3% to match low-yield majors)
    }
)

GAP_SIGMA_2026Q2: Mapping[str, float] = MappingProxyType(
    {
        "ETH-USDT": 9.5e-5,
        "AVAX-USDT": 1.6e-4,
        "ADA-USDT": 1.2e-4,
        "SOL-USDT": 1.61e-4,  # Added 2026-05-20 from 3y σ snapshot — docs/research/2026-05-20-b11-symbol-expansion-report.md (commit 38aaf1f)
        "XRP-USDT": 1.25e-4,  # Added 2026-05-20 from 3y σ snapshot — same report
        # BTC-USDT intentionally omitted — not in the original validation
        # backtest (docs/research/2026-05-19-b11-no-arb-funding-validation-
        # report.md, 3 symbols). Add after a dedicated BTC backtest.
    }
)


def r_per_8h(apy: float) -> float:
    """Convert an annualised rate to a per-8h rate (3 funding bars/day)."""
    return apy / (365.0 * 3.0)


def fair_funding_carry(symbol: str) -> float:
    """No-arb fair funding rate per 8h bar (carry-only, no premium term)."""
    if symbol not in BASE_APY_2026Q2:
        raise KeyError(f"unknown_symbol_for_b11:{symbol}")
    return r_per_8h(USDT_APY_2026Q2) - r_per_8h(BASE_APY_2026Q2[symbol])


def compute_gap(*, actual_funding: float, symbol: str) -> float:
    """gap = actual_funding − fair_funding (carry-only)."""
    return actual_funding - fair_funding_carry(symbol)


@dataclass(frozen=True)
class GapStats:
    """Sample-statistics summary of a gap history window."""

    mean: float
    sigma: float
    n: int


def compute_gap_stats(
    *,
    actual_history: list[float],
    symbol: str,
    window: int | None = None,
) -> GapStats | None:
    """Compute sample mean / σ (ddof=1) of gap over the last ``window``
    funding events. Returns None when fewer than 2 events are available
    (sample std undefined) or if any input is NaN/Inf (non-finite inputs
    are rejected to prevent corruption of downstream z-score comparisons).
    """
    if window is not None and window > 0:
        actual_history = actual_history[-window:]
    if len(actual_history) < 2:
        return None
    # Reject non-finite inputs (NaN, Inf) to prevent silent poisoning of
    # downstream z-score comparisons in risk engine. Corrupted funding feeds
    # must be handled upstream, not silently propagated.
    if any(not math.isfinite(r) for r in actual_history):
        return None
    fair = fair_funding_carry(symbol)
    gaps = [r - fair for r in actual_history]
    n = len(gaps)
    mean = sum(gaps) / n
    var = sum((g - mean) ** 2 for g in gaps) / (n - 1)
    return GapStats(mean=mean, sigma=var**0.5, n=n)
