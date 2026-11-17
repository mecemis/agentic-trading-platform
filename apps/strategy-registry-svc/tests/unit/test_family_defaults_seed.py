"""Test the family-defaults seed: 10 known families + 1 fallback row."""

from strategy_registry_svc.family_defaults_seed import FAMILY_DEFAULTS, GLOBAL_DEFAULT


def test_ten_known_families():
    """Exactly 10 known families per the design spec section 12."""
    expected_families = {
        "funding_arb",
        "tsmom",
        "momentum",
        "breakout",
        "mean_reversion",
        "volume_spike_continuation",
        "pairs_trading",
        "vol_expansion_breakout",
        "liquidation_cascade",
        "perp_spot_basis",
    }
    actual = {d["family"] for d in FAMILY_DEFAULTS}
    assert actual == expected_families


def test_each_family_has_required_fields():
    required = {"family", "exit_method", "leverage_class_mod", "time_stop_bars"}
    for d in FAMILY_DEFAULTS:
        missing = required - d.keys()
        assert not missing, f"family {d['family']} missing {missing}"


def test_tsmom_defaults_match_spec():
    """tsmom holds until the signal flips; the trail was retired 2026-08-23.

    Calibration found no multiplier that beats no trail — at the shipped 2.0 it
    lost in 0 of 24 walk-forward windows and destroyed 77-92% of capital on
    every symbol, because the trail replaced the signal-flip exit instead of
    supplementing it. See docs/research/2026-08-22-trail-atr-mult-calibration.md
    and migration 0060 (which moves already-deployed rows; this seed only
    governs fresh environments).
    """
    tsmom = next(d for d in FAMILY_DEFAULTS if d["family"] == "tsmom")
    assert tsmom["exit_method"] == "signal_flip_with_safety"
    assert tsmom["trail_atr_mult"] is None
    assert tsmom["leverage_class_mod"] == 1.0
    assert tsmom["time_stop_bars"] == 168


def test_funding_arb_defaults():
    fa = next(d for d in FAMILY_DEFAULTS if d["family"] == "funding_arb")
    assert fa["exit_method"] == "signal_flip_with_safety"
    assert fa["trail_atr_mult"] is None
    assert fa["leverage_class_mod"] == 1.5
    assert fa["time_stop_bars"] == 8


def test_global_default_conservative():
    """GLOBAL_DEFAULT is the failsafe — should be conservative."""
    assert GLOBAL_DEFAULT["exit_method"] == "fixed_sl_tp"
    assert GLOBAL_DEFAULT["trail_atr_mult"] is None
    assert GLOBAL_DEFAULT["leverage_class_mod"] == 0.5
    assert GLOBAL_DEFAULT["time_stop_bars"] == 24
