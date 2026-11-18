"""Tests for the running daily_pnl accumulator in the risk-engine state.

The Tier 1 risk gate makes sign-driven decisions on the running ``daily_pnl``
that's updated on every fill. Float ``+=`` over a NUMERIC(18, 8) column
accumulates binary-float rounding error; for fast-cycling strategies this
moves the gate boundary by cents per fill. The accumulator is now Decimal
end-to-end internally, with float at the boundary for callers and the wire
format. These tests pin the invariant:

  - sum of N float fill_pnls whose Decimal-sum is exact must produce a
    Decimal that round-trips to the same exact value, regardless of N.
  - alternating positive/negative fills that net to zero must accumulate
    to exactly zero.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from risk_engine_svc.state import _accumulate_daily_pnl


@pytest.mark.unit
def test_accumulate_zero_starts_at_zero() -> None:
    result = _accumulate_daily_pnl(Decimal("0"), 0.0)
    assert result == Decimal("0")


@pytest.mark.unit
def test_accumulate_decimal_running_total_is_exact() -> None:
    """A series of float fill_pnls whose Decimal-sum is exact must produce
    the exact Decimal sum, regardless of the float drift introduced by
    summing them with `+=`.
    """
    running = Decimal("0")
    fills = [0.1, 0.2, -0.3] * 1000  # nets to zero per Decimal
    for fill in fills:
        running = _accumulate_daily_pnl(running, fill)
    # Exact zero — float would drift to ~1e-13 over 3000 ops.
    assert running == Decimal("0")


@pytest.mark.unit
def test_accumulate_alternating_signs_lands_exact() -> None:
    """Many small alternating fill_pnls — the Tier 1 gate's worst case.
    The boundary `daily_pnl < -threshold` must not flip due to drift.
    """
    running = Decimal("0")
    # 10000 fills of +0.01, -0.01 — sums to zero per Decimal.
    for i in range(10000):
        running = _accumulate_daily_pnl(running, 0.01 if i % 2 == 0 else -0.01)
    assert running == Decimal("0")


@pytest.mark.unit
def test_accumulate_accepts_float_or_decimal_current() -> None:
    """The accumulator should accept either a Decimal or float as the
    current value (because SQLAlchemy may return Decimal from NUMERIC
    columns or float depending on dialect / cache state).
    """
    via_decimal = _accumulate_daily_pnl(Decimal("100.00"), 25.50)
    via_float = _accumulate_daily_pnl(100.0, 25.50)
    assert via_decimal == Decimal("125.50")
    assert via_float == Decimal("125.50")


@pytest.mark.unit
def test_accumulate_str_repr_of_float_avoids_pollution() -> None:
    """Decimal(str(x)) round-trips via the shortest decimal repr — that's
    what NUMERIC(18, 8) effectively stores. Using `Decimal(float)` would
    inherit the binary-float artifact (e.g. 0.1 → 0.1000000000000000055...).
    """
    result = _accumulate_daily_pnl(Decimal("0"), 0.1)
    # str(0.1) == '0.1', so Decimal(str(0.1)) == Decimal('0.1') exactly.
    assert result == Decimal("0.1")
    assert str(result) == "0.1"
