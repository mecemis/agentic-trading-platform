"""Unit tests for the seed-data builders.

These tests exercise the pure ``_build_seed_strategies`` helper —
no database, no async. They lock in the v2 strategies that opt into
the triple-barrier exit method (López de Prado §3.4) so the mutator
can evolve their volatility-scaling parameters within bounded ranges.
"""

from __future__ import annotations

import datetime as _dt

import pytest
from strategy_registry_svc.seed import _build_seed_strategies


@pytest.fixture
def seeds() -> list[dict]:
    """Build the seed list with a fixed timestamp for deterministic tests."""
    now = _dt.datetime(2026, 1, 1, tzinfo=_dt.UTC)
    return _build_seed_strategies(now)


# ---------------------------------------------------------------------------
# v2 strategies present
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_seed_includes_v2_strategies(seeds: list[dict]) -> None:
    """The seed list must contain the three v2 strategies that opt into
    the triple-barrier exit method.
    """
    ids = {s["strategy_id"] for s in seeds}
    assert "momentum-btc-v2" in ids
    assert "mean-rev-eth-v2" in ids
    assert "breakout-sol-v2" in ids


@pytest.mark.unit
def test_seed_v1_strategies_unchanged(seeds: list[dict]) -> None:
    """v1 strategies must remain so existing comparisons stay valid."""
    ids = {s["strategy_id"] for s in seeds}
    assert "momentum-btc-v1" in ids
    assert "mean-rev-eth-v1" in ids
    assert "breakout-sol-v1" in ids
    # And v1 strategies must NOT have exit_method set — they keep the
    # legacy fixed-pct path the runner now defaults to.
    for v1_id in ("momentum-btc-v1", "mean-rev-eth-v1", "breakout-sol-v1"):
        v1 = next(s for s in seeds if s["strategy_id"] == v1_id)
        assert "exit_method" not in v1["parameters"]


# ---------------------------------------------------------------------------
# v2 parameters set the triple-barrier opt-in
# ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize(
    "strategy_id",
    ["momentum-btc-v2", "mean-rev-eth-v2", "breakout-sol-v2"],
)
def test_v2_strategy_uses_triple_barrier(seeds: list[dict], strategy_id: str) -> None:
    """Every v2 strategy must set ``exit_method='triple_barrier'``."""
    s = next(s for s in seeds if s["strategy_id"] == strategy_id)
    assert s["parameters"]["exit_method"] == "triple_barrier"
    # Required triple-barrier parameters must be present.
    assert "atr_period" in s["parameters"]
    assert "pt_atr_mult" in s["parameters"]
    assert "sl_atr_mult" in s["parameters"]
    assert "max_holding_bars" in s["parameters"]


# ---------------------------------------------------------------------------
# Parameter bounds permit the mutator to evolve the new params
# ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize(
    "strategy_id",
    ["momentum-btc-v2", "mean-rev-eth-v2", "breakout-sol-v2"],
)
def test_v2_strategy_declares_bounds_for_new_params(
    seeds: list[dict],
    strategy_id: str,
) -> None:
    """The mutator picks new param values within ``parameter_bounds``;
    each triple-barrier knob must declare bounds so it can evolve.
    """
    s = next(s for s in seeds if s["strategy_id"] == strategy_id)
    bounds = s["parameter_bounds"]
    for key in ("atr_period", "pt_atr_mult", "sl_atr_mult", "max_holding_bars"):
        assert key in bounds, f"missing bounds for {key} on {strategy_id}"
        b = bounds[key]
        assert "min" in b and "max" in b and "step" in b and "default" in b
        assert b["min"] < b["max"]
        assert b["min"] <= b["default"] <= b["max"]


@pytest.mark.unit
def test_v2_strategy_default_matches_parameters(seeds: list[dict]) -> None:
    """The ``default`` value in each bound must match the seeded
    ``parameters`` value — otherwise the parent strategy is born with
    a parameter outside its declared bounds.
    """
    for strategy_id in ("momentum-btc-v2", "mean-rev-eth-v2", "breakout-sol-v2"):
        s = next(s for s in seeds if s["strategy_id"] == strategy_id)
        for key in ("atr_period", "pt_atr_mult", "sl_atr_mult", "max_holding_bars"):
            assert s["parameters"][key] == s["parameter_bounds"][key]["default"], (
                f"{strategy_id}.{key}: parameters value does not match bounds default"
            )


# ---------------------------------------------------------------------------
# v2 strategies inherit the family / symbol of their v1 parent
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_v2_strategies_share_family_and_symbol_with_v1(seeds: list[dict]) -> None:
    """The v2 strategies use the same family + symbol as their v1
    parents so head-to-head comparison is apples-to-apples.
    """
    by_id = {s["strategy_id"]: s for s in seeds}
    assert by_id["momentum-btc-v2"]["family"] == by_id["momentum-btc-v1"]["family"]
    assert by_id["momentum-btc-v2"]["symbols"] == by_id["momentum-btc-v1"]["symbols"]
    assert by_id["mean-rev-eth-v2"]["family"] == by_id["mean-rev-eth-v1"]["family"]
    assert by_id["mean-rev-eth-v2"]["symbols"] == by_id["mean-rev-eth-v1"]["symbols"]
    assert by_id["breakout-sol-v2"]["family"] == by_id["breakout-sol-v1"]["family"]
    assert by_id["breakout-sol-v2"]["symbols"] == by_id["breakout-sol-v1"]["symbols"]


# ---------------------------------------------------------------------------
# funding-arb parents (Phase 0.5 batch B)
# ---------------------------------------------------------------------------

_FUNDING_ARB_IDS = [
    "funding-arb-btc-v1",
    "funding-arb-eth-v1",
    "funding-arb-sol-v1",
    "funding-arb-bnb-v1",
    "funding-arb-doge-v1",
    "funding-arb-avax-v1",
    "funding-arb-ada-v1",
]


@pytest.mark.unit
def test_seed_includes_seven_funding_arb_parents(seeds: list[dict]) -> None:
    """All 7 funding-arb parents (one per symbol) are present."""
    ids = {s["strategy_id"] for s in seeds}
    for fid in _FUNDING_ARB_IDS:
        assert fid in ids, f"missing funding-arb seed: {fid}"


@pytest.mark.unit
@pytest.mark.parametrize("strategy_id", _FUNDING_ARB_IDS)
def test_funding_arb_parent_has_required_parameters(
    seeds: list[dict],
    strategy_id: str,
) -> None:
    """Every funding-arb parent declares the four FundingArbParams keys."""
    s = next(s for s in seeds if s["strategy_id"] == strategy_id)
    assert s["family"] == "funding_arb"
    for key in ("lookback_events", "entry_threshold", "exit_threshold", "rebalance_every_bars"):
        assert key in s["parameters"]
        assert key in s["parameter_bounds"]
        b = s["parameter_bounds"][key]
        assert b["min"] <= b["default"] <= b["max"]
        assert s["parameters"][key] == b["default"]
