"""Tests for the delta-neutral funding planning primitive (Lever #3, component 1).

Pure planning math — no I/O, no clock, no live wiring. Mirrors the test style of
test_liquidation.py / test_sleeve_breaker.py.
"""

from __future__ import annotations

import math

import pytest

from platform_risk import (
    FUNDING_PERIODS_PER_YEAR,
    DeltaNeutralLeg,
    FundingCandidate,
    annualise_funding_8h,
    build_funding_candidate,
    effective_leverage,
    evaluate_funding_gate,
    evaluate_funding_gate_hysteresis,
    max_safe_leverage,
    net_levered_carry,
    plan_delta_neutral_book,
    size_matched_legs,
    total_carry_rate,
)

pytestmark = pytest.mark.unit


def test_annualise_funding_8h() -> None:
    # 8h funding paid 3×/day → ×3×365.25 = ×1095.75
    assert pytest.approx(3 * 365.25) == FUNDING_PERIODS_PER_YEAR
    # 1 bp / 8h ≈ 10.96%/yr
    assert annualise_funding_8h(0.0001) == pytest.approx(0.0001 * 1095.75)
    assert annualise_funding_8h(0.0) == 0.0
    assert annualise_funding_8h(-0.0001) == pytest.approx(-0.0001 * 1095.75)


def test_funding_gate_deploys_above_floor() -> None:
    assert evaluate_funding_gate(annualised_funding=0.08, floor=0.03) is True


def test_funding_gate_blocks_below_floor() -> None:
    assert evaluate_funding_gate(annualised_funding=0.01, floor=0.03) is False
    # exactly at the floor is NOT deployed (strict)
    assert evaluate_funding_gate(annualised_funding=0.03, floor=0.03) is False


def test_funding_gate_hysteresis_held_stays_in_band() -> None:
    # funding in the (exit_floor, deploy_floor) band: a HELD symbol stays, a FLAT one does not.
    # This is what kills the around-the-floor churn that destroyed the single-threshold gate.
    assert (
        evaluate_funding_gate_hysteresis(
            annualised_funding=0.015, deploy_floor=0.03, exit_floor=0.0, currently_held=True
        )
        is True
    )
    assert (
        evaluate_funding_gate_hysteresis(
            annualised_funding=0.015, deploy_floor=0.03, exit_floor=0.0, currently_held=False
        )
        is False
    )


def test_funding_gate_hysteresis_flat_deploys_above_deploy_floor() -> None:
    assert (
        evaluate_funding_gate_hysteresis(
            annualised_funding=0.05, deploy_floor=0.03, exit_floor=0.0, currently_held=False
        )
        is True
    )


def test_funding_gate_hysteresis_held_exits_below_exit_floor() -> None:
    # only a genuinely negative (below exit_floor) funding flushes a held position
    assert (
        evaluate_funding_gate_hysteresis(
            annualised_funding=-0.01, deploy_floor=0.03, exit_floor=0.0, currently_held=True
        )
        is False
    )


def test_funding_gate_hysteresis_rejects_inverted_floors() -> None:
    with pytest.raises(ValueError):
        evaluate_funding_gate_hysteresis(
            annualised_funding=0.05, deploy_floor=0.0, exit_floor=0.03, currently_held=False
        )


def test_plan_hysteresis_keeps_held_symbol_in_band() -> None:
    # SOL funding 0.015 is below deploy (0.03) but above exit (0.0):
    #   held → stays in target; flat → not deployed.
    cands = [FundingCandidate("SOL-USDT", annualised_funding=0.015, spot_price=20.0, perp_price=20.0)]
    held = plan_delta_neutral_book(
        equity=10_000.0, candidates=cands, floor=0.03, exit_floor=0.0, held_symbols=["SOL-USDT"]
    )
    assert {leg.symbol for leg in held} == {"SOL-USDT"}
    flat = plan_delta_neutral_book(equity=10_000.0, candidates=cands, floor=0.03, exit_floor=0.0, held_symbols=[])
    assert flat == []


def test_plan_without_exit_floor_stays_single_threshold() -> None:
    # backward compat: no exit_floor ⇒ held_symbols is irrelevant ⇒ pure single-threshold gate
    cands = [FundingCandidate("SOL-USDT", annualised_funding=0.015, spot_price=20.0, perp_price=20.0)]
    assert plan_delta_neutral_book(equity=10_000.0, candidates=cands, floor=0.03, held_symbols=["SOL-USDT"]) == []


def test_size_matched_legs_notionals_match() -> None:
    leg = size_matched_legs(symbol="BTC-USDT", notional=10_000.0, spot_price=100.0, perp_price=101.0)
    assert isinstance(leg, DeltaNeutralLeg)
    # both legs carry the SAME notional → net delta ≈ 0
    assert leg.spot_qty * 100.0 == pytest.approx(10_000.0)
    assert leg.perp_qty * 101.0 == pytest.approx(10_000.0)
    assert leg.spot_qty * 100.0 == pytest.approx(leg.perp_qty * 101.0)
    assert leg.notional == pytest.approx(10_000.0)


def test_size_matched_legs_rejects_nonpositive() -> None:
    for bad in ({"notional": 0.0}, {"spot_price": 0.0}, {"perp_price": -1.0}):
        kwargs = {"symbol": "X", "notional": 1000.0, "spot_price": 10.0, "perp_price": 10.0, **bad}
        with pytest.raises(ValueError):
            size_matched_legs(**kwargs)  # type: ignore[arg-type]


def test_plan_equal_weights_deployed_symbols() -> None:
    cands = [
        FundingCandidate("BTC-USDT", annualised_funding=0.08, spot_price=100.0, perp_price=100.0),
        FundingCandidate("ETH-USDT", annualised_funding=0.06, spot_price=50.0, perp_price=50.0),
        FundingCandidate("SOL-USDT", annualised_funding=0.01, spot_price=20.0, perp_price=20.0),  # below floor
    ]
    legs = plan_delta_neutral_book(equity=20_000.0, candidates=cands, floor=0.03)
    # only BTC + ETH clear the floor → equity split equally = 10_000 notional each
    assert {leg.symbol for leg in legs} == {"BTC-USDT", "ETH-USDT"}
    assert all(leg.notional == pytest.approx(10_000.0) for leg in legs)
    # net delta per leg ≈ 0 (matched)
    assert all(
        math.isclose(leg.spot_qty * c.spot_price, leg.perp_qty * c.perp_price)
        for leg, c in zip(legs, cands[:2], strict=True)
    )


def test_plan_all_below_floor_returns_empty() -> None:
    cands = [FundingCandidate("BTC-USDT", annualised_funding=0.01, spot_price=100.0, perp_price=100.0)]
    assert plan_delta_neutral_book(equity=10_000.0, candidates=cands, floor=0.03) == []


def test_plan_empty_candidates_returns_empty() -> None:
    assert plan_delta_neutral_book(equity=10_000.0, candidates=[], floor=0.03) == []


# --- leverage-aware sizing (lever #2, 2026-06-16) ---------------------------------------------------


def test_net_levered_carry_borrow_drag() -> None:
    # 5x on 8% carry, 6% borrow: 5*0.08 - 4*0.06 = 0.16
    assert net_levered_carry(gross_carry=0.08, leverage=5.0, borrow_rate=0.06) == pytest.approx(0.16)
    # 1x = the gross carry (no borrowed notional)
    assert net_levered_carry(gross_carry=0.08, leverage=1.0, borrow_rate=0.06) == pytest.approx(0.08)
    # leverage on sub-borrow carry DESTROYS value (negative): 5*0.04 - 4*0.06 = -0.04
    assert net_levered_carry(gross_carry=0.04, leverage=5.0, borrow_rate=0.06) == pytest.approx(-0.04)


def test_net_levered_carry_rejects_sub_unit_leverage() -> None:
    with pytest.raises(ValueError):
        net_levered_carry(gross_carry=0.08, leverage=0.5, borrow_rate=0.06)


def test_max_safe_leverage_hard_cap_binds_for_majors() -> None:
    # tight basis (10% shock + 0.5% mm) → 1/0.105 ≈ 9.5x, but hard-capped at 5
    assert max_safe_leverage(maintenance_margin_frac=0.005, basis_shock_frac=0.10) == pytest.approx(5.0)


def test_max_safe_leverage_basis_shock_binds() -> None:
    # a severe 30% basis shock caps BELOW the hard cap: 1/0.30 ≈ 3.33x
    assert max_safe_leverage(maintenance_margin_frac=0.0, basis_shock_frac=0.30) == pytest.approx(1.0 / 0.30)


def test_max_safe_leverage_zero_shock_returns_hard_cap() -> None:
    assert max_safe_leverage(maintenance_margin_frac=0.0, basis_shock_frac=0.0, hard_cap=4.0) == pytest.approx(4.0)


def test_max_safe_leverage_rejects_negative() -> None:
    with pytest.raises(ValueError):
        max_safe_leverage(maintenance_margin_frac=-0.01, basis_shock_frac=0.1)


def test_effective_leverage_levers_when_carry_beats_borrow() -> None:
    assert effective_leverage(
        target_leverage=5.0, gross_carry=0.08, borrow_rate=0.06, max_leverage=5.0
    ) == pytest.approx(5.0)


def test_effective_leverage_stays_flat_when_carry_below_or_at_borrow() -> None:
    # levering carry <= borrow destroys value → do not lever (1x)
    assert effective_leverage(target_leverage=5.0, gross_carry=0.04, borrow_rate=0.06, max_leverage=5.0) == 1.0
    assert effective_leverage(target_leverage=5.0, gross_carry=0.06, borrow_rate=0.06, max_leverage=5.0) == 1.0


def test_effective_leverage_clamps_to_max_and_target() -> None:
    # target above the safe cap → clamp to cap
    assert effective_leverage(
        target_leverage=8.0, gross_carry=0.10, borrow_rate=0.06, max_leverage=5.0
    ) == pytest.approx(5.0)
    # target below the cap → target binds
    assert effective_leverage(
        target_leverage=3.0, gross_carry=0.10, borrow_rate=0.06, max_leverage=5.0
    ) == pytest.approx(3.0)


def test_effective_leverage_rejects_sub_unit() -> None:
    with pytest.raises(ValueError):
        effective_leverage(target_leverage=0.5, gross_carry=0.1, borrow_rate=0.06, max_leverage=5.0)


def test_plan_applies_book_leverage() -> None:
    cands = [
        FundingCandidate("BTC-USDT", annualised_funding=0.08, spot_price=100.0, perp_price=100.0),
        FundingCandidate("ETH-USDT", annualised_funding=0.06, spot_price=50.0, perp_price=50.0),
    ]
    legs = plan_delta_neutral_book(equity=20_000.0, candidates=cands, floor=0.03, leverage=3.0)
    # 3x: per-leg notional = 3 * 20_000 / 2 = 30_000 each; net delta still ≈ 0
    assert all(leg.notional == pytest.approx(30_000.0) for leg in legs)
    btc = next(leg for leg in legs if leg.symbol == "BTC-USDT")
    assert btc.spot_qty == pytest.approx(30_000.0 / 100.0)
    assert btc.spot_qty * 100.0 == pytest.approx(btc.perp_qty * 100.0)


def test_plan_default_leverage_is_unlevered() -> None:
    cands = [FundingCandidate("BTC-USDT", annualised_funding=0.08, spot_price=100.0, perp_price=100.0)]
    legs = plan_delta_neutral_book(equity=10_000.0, candidates=cands, floor=0.03)
    assert legs[0].notional == pytest.approx(10_000.0)  # 1x unchanged (backward compatible)


def test_plan_rejects_sub_unit_leverage() -> None:
    cands = [FundingCandidate("BTC-USDT", annualised_funding=0.08, spot_price=100.0, perp_price=100.0)]
    with pytest.raises(ValueError):
        plan_delta_neutral_book(equity=10_000.0, candidates=cands, floor=0.03, leverage=0.5)


# --- spot-yield accounting (lever #3, 2026-06-16) --------------------------------------------------


def test_total_carry_rate_unlevered_adds_spot_yield() -> None:
    # 1x: funding + spot_yield, no borrow
    assert total_carry_rate(funding_rate=0.06, spot_yield=0.03, borrow_rate=0.06, leverage=1.0) == pytest.approx(0.09)


def test_total_carry_rate_levered_cex_yield_on_base_only() -> None:
    # CEX default: borrowed spot is locked collateral, not stakeable → yield on the 1x base only.
    # 5*0.08 - 4*0.06 + 1*0.03 = 0.16 + 0.03 = 0.19
    assert total_carry_rate(funding_rate=0.08, spot_yield=0.03, borrow_rate=0.06, leverage=5.0) == pytest.approx(0.19)


def test_total_carry_rate_levered_lst_yield_on_full_notional() -> None:
    # LST-as-collateral: the whole 5x spot earns → 0.16 + 5*0.03 = 0.31
    assert total_carry_rate(
        funding_rate=0.08, spot_yield=0.03, borrow_rate=0.06, leverage=5.0, levered_spot_yield=True
    ) == pytest.approx(0.31)


def test_total_carry_rate_zero_yield_equals_net_levered() -> None:
    assert total_carry_rate(funding_rate=0.08, spot_yield=0.0, borrow_rate=0.06, leverage=5.0) == pytest.approx(
        net_levered_carry(gross_carry=0.08, leverage=5.0, borrow_rate=0.06)
    )


def test_total_carry_rate_rejects_sub_unit_leverage() -> None:
    with pytest.raises(ValueError):
        total_carry_rate(funding_rate=0.08, spot_yield=0.03, borrow_rate=0.06, leverage=0.5)


def test_funding_candidate_spot_yield_defaults_zero() -> None:
    c = FundingCandidate("ETH-USDT", annualised_funding=0.05, spot_price=2000.0, perp_price=2000.0)
    assert c.spot_yield == 0.0
    c2 = FundingCandidate("ETH-USDT", annualised_funding=0.05, spot_price=2000.0, perp_price=2000.0, spot_yield=0.035)
    assert c2.spot_yield == pytest.approx(0.035)


def test_build_funding_candidate_threads_spot_yield() -> None:
    c = build_funding_candidate(
        symbol="ETH-USDT", recent_funding_rates=[0.0001], spot_price=2000.0, perp_price=2000.0, spot_yield=0.035
    )
    assert c is not None
    assert c.spot_yield == pytest.approx(0.035)
