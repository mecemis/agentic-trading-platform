"""Test Rule F (trailing-stop breach detection)."""

from decimal import Decimal

from portfolio_state_svc.watchdog.detector import _evaluate_trailing_stop


def test_long_position_not_breached_when_above_trail():
    reason = _evaluate_trailing_stop(
        trailing_stop_state={
            "high_water_mark": "79000",
            "current_trail_price": "78000",
            "trail_atr_mult": 2.0,
        },
        side="long",
        current_price=Decimal("78500"),
    )
    assert reason is None


def test_long_position_breached_at_trail():
    reason = _evaluate_trailing_stop(
        trailing_stop_state={
            "high_water_mark": "79000",
            "current_trail_price": "78000",
            "trail_atr_mult": 2.0,
        },
        side="long",
        current_price=Decimal("77999"),
    )
    assert reason is not None
    assert "trailing_stop_breach" in reason


def test_short_position_breached_at_trail():
    reason = _evaluate_trailing_stop(
        trailing_stop_state={
            "high_water_mark": "77000",
            "current_trail_price": "78000",
            "trail_atr_mult": 2.0,
        },
        side="short",
        current_price=Decimal("78001"),
    )
    assert reason is not None
    assert "trailing_stop_breach" in reason


def test_no_state_no_evaluation():
    """If position has no trailing_stop_state (legacy positions), rule is skipped."""
    reason = _evaluate_trailing_stop(
        trailing_stop_state=None,
        side="long",
        current_price=Decimal("78000"),
    )
    assert reason is None
