"""Test StrategyFamilyDefaults ORM model.

Verifies the model maps correctly to the strategies.strategy_family_defaults table
created in migration 0022. We test direct instantiation here; integration with the
DB session is covered by tests/integration.
"""

from decimal import Decimal

from strategy_registry_svc.models import StrategyFamilyDefaults


def test_family_defaults_instantiation():
    defaults = StrategyFamilyDefaults(
        family="tsmom",
        exit_method="trailing_with_signal_flip",
        trail_atr_mult=Decimal("2.0"),
        leverage_class_mod=Decimal("1.0"),
        time_stop_bars=168,
        notes="Trend-following — trail at 2-ATR, exit on signal flip",
    )
    assert defaults.family == "tsmom"
    assert defaults.exit_method == "trailing_with_signal_flip"
    assert defaults.trail_atr_mult == Decimal("2.0")
    assert defaults.time_stop_bars == 168


def test_family_defaults_optional_trail():
    """Some families don't use trailing — trail_atr_mult is nullable."""
    defaults = StrategyFamilyDefaults(
        family="funding_arb",
        exit_method="signal_flip_with_safety",
        trail_atr_mult=None,
        leverage_class_mod=Decimal("1.5"),
        time_stop_bars=8,
    )
    assert defaults.trail_atr_mult is None
