"""Unit tests for the conditional move-size layer.

The numbers here are measurements, so most of these tests pin the *shape* of
the claim rather than the values: that the threshold agrees with the label the
whole feature is defined by, that the conditional figures sit above it and the
non-event figure sits below, and that an unmeasured cell yields nothing rather
than borrowing another cell's multiple.
"""

from __future__ import annotations

import pytest
from market_data_svc.squeeze.logic import LABEL_K_ATR, LABEL_MIN_MOVE_PCT, label_squeeze_event
from market_data_svc.squeeze.magnitude import (
    MAGNITUDE_VERSION,
    expected_move,
    expected_move_payload,
)


@pytest.mark.unit
@pytest.mark.parametrize("direction", ["short", "long"])
@pytest.mark.parametrize("horizon", [24, 72])
def test_threshold_matches_the_label_that_defines_the_event(direction: str, horizon: int) -> None:
    """The column's floor and the label's condition (1) must be the same
    inequality. If they ever drift, the page shows a qualifying move that would
    not actually qualify — and nothing else in the system would notice."""
    atr_pct = 5.85
    move = expected_move(atr_pct=atr_pct, direction=direction, horizon=horizon)  # type: ignore[arg-type]
    assert move is not None
    assert move.threshold_pct == pytest.approx(max(LABEL_K_ATR * atr_pct, LABEL_MIN_MOVE_PCT), abs=0.01)


@pytest.mark.unit
def test_threshold_agrees_with_the_labeller_on_a_borderline_move() -> None:
    """Cross-check against the real labeller rather than re-deriving the rule:
    a move a hair under the reported threshold must not label, one over must."""
    atr_pct = 3.0  # threshold = 6.0%
    move = expected_move(atr_pct=atr_pct, direction="short", horizon=24)
    assert move is not None and move.threshold_pct == pytest.approx(6.0)

    entry = 100.0
    oi_falling = [100.0] + [100.0] * 12 + [90.0] * 12  # a clean 10% cover
    just_under = label_squeeze_event(
        entry_close=entry,
        forward_highs=[entry * 1.059] * 24,
        forward_lows=[entry] * 24,
        oi_from_entry=oi_falling,
        atr_pct=atr_pct,
        direction="short",
    )
    just_over = label_squeeze_event(
        entry_close=entry,
        forward_highs=[entry * 1.061] * 24,
        forward_lows=[entry] * 24,
        oi_from_entry=oi_falling,
        atr_pct=atr_pct,
        direction="short",
    )
    assert just_under is False
    assert just_over is True


@pytest.mark.unit
@pytest.mark.parametrize("direction", ["short", "long"])
def test_conditional_figures_straddle_the_typical_and_clear_the_threshold(direction: str) -> None:
    """An event cannot fire below the threshold, so every conditional figure
    must sit above it — a p25 under the floor would be arithmetically
    impossible and would mean the multiples were mis-transcribed."""
    move = expected_move(atr_pct=4.0, direction=direction, horizon=24)  # type: ignore[arg-type]
    assert move is not None
    assert move.threshold_pct < move.low_pct < move.typical_pct < move.high_pct


@pytest.mark.unit
@pytest.mark.parametrize("direction", ["short", "long"])
def test_quiet_bar_move_is_well_below_the_conditional_one(direction: str) -> None:
    """The whole justification for rendering this column is the separation
    between event bars and ordinary ones. If it ever collapses, the number
    carries no information and this test should fail loudly."""
    move = expected_move(atr_pct=4.0, direction=direction, horizon=24)  # type: ignore[arg-type]
    assert move is not None
    assert move.quiet_pct < move.threshold_pct
    assert move.typical_pct / move.quiet_pct > 3.0


@pytest.mark.unit
def test_floor_binds_only_for_symbols_calmer_than_the_label_floor() -> None:
    """2 x ATR = 5% is the crossover. Below it the label's floor is doing the
    work and the reader is told, because the figure then says more about the
    definition than about this symbol."""
    calm = expected_move(atr_pct=1.0, direction="short", horizon=24)
    wild = expected_move(atr_pct=5.0, direction="short", horizon=24)
    assert calm is not None and wild is not None
    assert calm.floor_binds is True
    assert calm.threshold_pct == pytest.approx(LABEL_MIN_MOVE_PCT)
    assert wild.floor_binds is False


@pytest.mark.unit
@pytest.mark.parametrize("atr_pct", [None, 0.0, -1.0])
def test_missing_or_degenerate_atr_yields_nothing(atr_pct: float | None) -> None:
    """There is nothing to scale, and a default would be an invented number."""
    assert expected_move(atr_pct=atr_pct, direction="short", horizon=24) is None
    assert expected_move_payload(atr_pct=atr_pct, direction="short", horizon=24) is None


@pytest.mark.unit
def test_unmeasured_horizon_yields_nothing_rather_than_borrowing() -> None:
    """Only 24h and 72h were measured. A 48h cell must be absent, not filled in
    with the nearest multiple — that would be an unmeasured claim rendered as a
    measured one."""
    assert expected_move(atr_pct=4.0, direction="short", horizon=48) is None


@pytest.mark.unit
def test_payload_carries_the_disclaimer_and_the_sample_size() -> None:
    """A client must be able to render provenance without knowing the study."""
    payload = expected_move_payload(atr_pct=4.0, direction="long", horizon=24)
    assert payload is not None
    assert payload["version"] == MAGNITUDE_VERSION
    assert int(payload["sample_size"]) > 0  # type: ignore[arg-type]
    assert "Do NOT multiply by the probability" in str(payload["disclaimer"])


@pytest.mark.unit
def test_short_and_long_are_measured_separately() -> None:
    """They came out close, but they are two distributions and are carried as
    two. Collapsing them would silently assume a symmetry nobody verified."""
    short = expected_move(atr_pct=4.0, direction="short", horizon=72)
    long_ = expected_move(atr_pct=4.0, direction="long", horizon=72)
    assert short is not None and long_ is not None
    assert short.typical_pct != long_.typical_pct


@pytest.mark.unit
def test_volatility_far_beyond_the_panel_is_flagged_but_the_threshold_stays_exact() -> None:
    """BEAT-USDT scores an ATR of 22% against a panel p99 of 3.56%. The multiple
    was never observed there, so 1.42x is a guess — but the threshold is still
    arithmetic on the symbol's own ATR and remains exact."""
    wild = expected_move(atr_pct=22.35, direction="long", horizon=24)
    assert wild is not None
    assert wild.extrapolated is True
    assert wild.threshold_pct == pytest.approx(44.7)

    payload = expected_move_payload(atr_pct=22.35, direction="long", horizon=24)
    assert payload is not None
    assert "extrapolation_note" in payload


@pytest.mark.unit
@pytest.mark.parametrize("atr_pct", [0.3, 1.0, 2.4, 3.5, 4.3])
def test_ordinary_volatility_is_not_flagged(atr_pct: float) -> None:
    """A flag that fires on most of the scan is one the reader learns to skip —
    the same failure mode model.py documents. Everything inside the panel's
    range, plus the margin, must stay unflagged."""
    move = expected_move(atr_pct=atr_pct, direction="short", horizon=24)
    assert move is not None
    assert move.extrapolated is False
