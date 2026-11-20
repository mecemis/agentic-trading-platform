"""Bot-plan tests: contract validation, presets, planner fallback, API.

No network / no DB — a MockLLMClient drives the planner and fakes stand in
for the context builder, mirroring test_market_analysis's approach. The
validation tests are the core: this contract CAN express a trade
instruction, so every structural failure mode must reject.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from llm_research_svc.bot_plan.api import BotPlanContext, init_bot_plan_api, router
from llm_research_svc.bot_plan.models import (
    BOT_PLAN_DISCLAIMER,
    BotTemplate,
    BotTradePlan,
    bot_trade_plan_json_schema,
    net_reward_risk,
    validate_plan,
    weighted_entry_price,
)
from llm_research_svc.bot_plan.planner import BotPlanner, PlanProposalError, build_deterministic_plan
from llm_research_svc.bot_plan.presets import RISK_PRESETS, BotRiskProfile, get_preset
from llm_research_svc.llm.base import LLMClient, MockLLMClient
from llm_research_svc.market_analysis.context import PairContext, TimeframeFacts
from pydantic import ValidationError

GEN_AT = datetime(2026, 7, 11, 6, 0, tzinfo=UTC)

#: A structurally sound long ladder around last_close=63000, ATR=380.
PLAN_RESPONSE: dict[str, Any] = {
    "side": "long",
    "thesis": "Accumulate into the tested demand cluster below spot; distribute into the 64.3k supply.",
    "confidence": 0.55,
    "horizon": "days",
    "entry_ladder": [
        {"price_low": 62500.0, "price_high": 62900.0, "weight": 0.3, "rationale": "upper demand shelf"},
        {"price_low": 61900.0, "price_high": 62300.0, "weight": 0.3, "rationale": "9-touch support"},
        {"price_low": 61200.0, "price_high": 61600.0, "weight": 0.4, "rationale": "deep untested demand"},
    ],
    "exit_ladder": [
        {"price": 64300.0, "weight": 0.5, "rationale": "7-touch supply"},
        {"price": 65600.0, "weight": 0.5, "rationale": "range high"},
    ],
    "stop": {"price": 60400.0, "kind": "fixed", "trail_atr_mult": None, "rationale": "below the ladder"},
    "time_stop_bars": 168,
    "invalidation_price": 60800.0,
    "invalidation_reason": "1d close below the deepest demand voids the accumulation case",
    "risks": ["macro data burst", "supply overhead at 64.3k"],
}

LEVELS_PAYLOAD: dict[str, Any] = {
    "levels": [
        {"kind": "support", "price": 62700.0, "touches": 9, "strength": 0.8},
        {"kind": "support", "price": 62100.0, "touches": 6, "strength": 0.7},
        {"kind": "support", "price": 61400.0, "touches": 4, "strength": 0.6},
        {"kind": "support", "price": 61350.0, "touches": 2, "strength": 0.3},
        {"kind": "resistance", "price": 64300.0, "touches": 7, "strength": 0.8},
        {"kind": "resistance", "price": 65600.0, "touches": 3, "strength": 0.5},
    ],
    "zones": [],
}


def _context(
    last_close: float = 63000.0, levels: dict[str, Any] | None = None, atr: float | None = 380.0
) -> PairContext:
    tf = TimeframeFacts(
        interval="1h",
        bars=168,
        last_close=last_close,
        change_pct=1.2,
        range_high=64500.0,
        range_low=61000.0,
        atr14=atr,
        rsi14=55.0,
        ema20=62800.0,
        ema50=62500.0,
    )
    return PairContext(
        symbol="BTC-USDT",
        exchange="binance",
        base_asset="BTC",
        generated_at=GEN_AT,
        last_close=last_close,
        change_24h_pct=1.2,
        change_7d_pct=3.4,
        change_30d_pct=-2.0,
        timeframes=(tf,),
        levels=levels,
        articles=(),
    )


def _plan(**overrides: Any) -> BotTradePlan:
    return BotTradePlan.model_validate({**PLAN_RESPONSE, **overrides})


def _violation_codes(
    plan: BotTradePlan,
    *,
    last_close: float = 63000.0,
    atr: float | None = 380.0,
    template: BotTemplate = BotTemplate.ZONE_ACCUMULATE,
) -> set[str]:
    preset = get_preset(BotRiskProfile.BALANCED)
    return {
        v.code
        for v in validate_plan(
            plan,
            last_close=last_close,
            atr=atr,
            template=template,
            min_reward_risk=preset.min_reward_risk,
            min_tranche_spacing_atr=preset.min_tranche_spacing_atr,
        )
    }


#: A hold/dca plan: below-spot entries, EMPTY take-profit ladder, trailing stop.
HOLD_PLAN: dict[str, Any] = {
    **PLAN_RESPONSE,
    "exit_ladder": [],
    "stop": {"price": 60400.0, "kind": "trailing", "trail_atr_mult": 2.0, "rationale": "ride the trailing stop"},
    "time_stop_bars": None,
}

#: A breakout (trend_ride) plan: ascending entry bands ABOVE spot, trailing stop.
BREAKOUT_PLAN: dict[str, Any] = {
    **PLAN_RESPONSE,
    "entry_ladder": [
        {"price_low": 63500.0, "price_high": 63900.0, "weight": 0.6, "rationale": "first break"},
        {"price_low": 64500.0, "price_high": 64900.0, "weight": 0.4, "rationale": "confirmation break"},
    ],
    "exit_ladder": [],
    "stop": {"price": 62000.0, "kind": "trailing", "trail_atr_mult": 2.0, "rationale": "below the break"},
    "invalidation_price": 62500.0,
    "time_stop_bars": 168,
}

#: A free-form HYBRID: dip entries, partial take-profits (sum 0.6) + a trailing
#: runner for the remaining 0.4.
FREEFORM_HYBRID: dict[str, Any] = {
    **PLAN_RESPONSE,
    "entry_style": "limit_below",
    "exit_ladder": [
        {"price": 64300.0, "weight": 0.3, "rationale": "bank some into supply"},
        {"price": 65600.0, "weight": 0.3, "rationale": "bank more at range high"},
    ],
    "stop": {"price": 60400.0, "kind": "trailing", "trail_atr_mult": 2.0, "rationale": "trail the runner"},
    "time_stop_bars": None,
}


def _planner(responses: list[dict[str, Any]]) -> BotPlanner:
    llm = MockLLMClient(responses=responses)

    async def resolver(requested: str | None) -> tuple[LLMClient, str, str]:
        return llm, "mock-model", requested or "ollama"

    return BotPlanner(resolve_backend=resolver)


# --- contract / schema -------------------------------------------------------


def test_schema_is_long_only_and_forces_risks() -> None:
    schema = bot_trade_plan_json_schema()
    assert schema["properties"]["side"]["enum"] == ["long"]
    assert "risks" in schema["required"]
    assert schema["properties"]["risks"]["minItems"] == 1


def test_contract_rejects_extra_fields_and_bad_ladder_sizes() -> None:
    with pytest.raises(ValidationError):
        BotTradePlan.model_validate({**PLAN_RESPONSE, "leverage": 10})
    single_entry = [PLAN_RESPONSE["entry_ladder"][0] | {"weight": 1.0}]
    with pytest.raises(ValidationError):
        BotTradePlan.model_validate({**PLAN_RESPONSE, "entry_ladder": single_entry})


# --- validation --------------------------------------------------------------


def test_valid_plan_passes() -> None:
    assert _violation_codes(_plan()) == set()


def test_short_side_rejected() -> None:
    assert "side_not_allowed" in _violation_codes(_plan(side="short"))


def test_implausible_price_rejected() -> None:
    exits = [{"price": 630000.0, "weight": 1.0, "rationale": "moon"}]
    assert "price_implausible" in _violation_codes(_plan(exit_ladder=exits))


def test_entry_above_spot_rejected() -> None:
    ladder = [dict(t) for t in PLAN_RESPONSE["entry_ladder"]]
    ladder[0] = ladder[0] | {"price_low": 63200.0, "price_high": 63600.0}
    assert "entry_above_spot" in _violation_codes(_plan(entry_ladder=ladder))


def test_overlapping_entries_rejected() -> None:
    ladder = [dict(t) for t in PLAN_RESPONSE["entry_ladder"]]
    ladder[1] = ladder[1] | {"price_high": 62800.0}  # overlaps tranche 0's low of 62500
    assert "entries_overlap_or_unsorted" in _violation_codes(_plan(entry_ladder=ladder))


def test_entries_too_close_rejected() -> None:
    # Midpoints 180 apart (62800 vs 62620) with ATR 380 and spacing floor 0.5 ATR = 190.
    ladder = [
        {"price_low": 62700.0, "price_high": 62900.0, "weight": 0.5, "rationale": "a"},
        {"price_low": 62550.0, "price_high": 62690.0, "weight": 0.5, "rationale": "b"},
    ]
    assert "entries_too_close" in _violation_codes(_plan(entry_ladder=ladder))


def test_bad_weight_sums_rejected() -> None:
    ladder = [dict(t) for t in PLAN_RESPONSE["entry_ladder"]]
    ladder[0] = ladder[0] | {"weight": 0.5}  # sums to 1.2
    codes = _violation_codes(_plan(entry_ladder=ladder))
    assert "entry_weights_bad_sum" in codes


def test_stop_inside_ladder_rejected() -> None:
    stop = {"price": 61500.0, "kind": "fixed", "trail_atr_mult": None, "rationale": "too tight"}
    assert "stop_inside_ladder" in _violation_codes(_plan(stop=stop))


def test_exit_below_entry_rejected() -> None:
    exits = [{"price": 62000.0, "weight": 1.0, "rationale": "below avg entry"}]
    codes = _violation_codes(_plan(exit_ladder=exits))
    assert "exit_below_entry" in codes


def test_reward_risk_floor_enforced() -> None:
    # Stop very deep: risk balloons, reward/risk collapses below 1.5.
    stop = {"price": 55000.0, "kind": "fixed", "trail_atr_mult": None, "rationale": "way down"}
    codes = _violation_codes(_plan(stop=stop, invalidation_price=55500.0))
    assert "reward_risk_below_floor" in codes


def test_net_reward_risk_zero_fees_equals_gross() -> None:
    plan = _plan()
    # gross RR of PLAN_RESPONSE: (64950 - 62000) / (62000 - 60400) = 1.844
    assert net_reward_risk(plan) == pytest.approx(2950 / 1600, abs=1e-6)


def test_net_reward_risk_shrinks_with_fees() -> None:
    plan = _plan()
    gross = net_reward_risk(plan)
    net = net_reward_risk(plan, maker_fee_bps=2.0, stop_exit_fee_bps=10.0)
    assert gross is not None and net is not None
    assert net < gross


def test_fee_floor_rejects_a_plan_that_passes_gross() -> None:
    preset = get_preset(BotRiskProfile.BALANCED)  # floor 1.5
    # PLAN_RESPONSE passes gross (1.844) but exaggerated fees push net below 1.5.
    gross_codes = _violation_codes(_plan())
    assert "reward_risk_below_floor" not in gross_codes
    net_violations = validate_plan(
        _plan(),
        last_close=63000.0,
        atr=380.0,
        template=BotTemplate.ZONE_ACCUMULATE,
        min_reward_risk=preset.min_reward_risk,
        min_tranche_spacing_atr=preset.min_tranche_spacing_atr,
        maker_fee_bps=100.0,
        stop_exit_fee_bps=500.0,
    )
    assert any(v.code == "reward_risk_below_floor" for v in net_violations)


def test_realistic_fees_keep_a_healthy_plan() -> None:
    preset = get_preset(BotRiskProfile.BALANCED)
    violations = validate_plan(
        _plan(),
        last_close=63000.0,
        atr=380.0,
        template=BotTemplate.ZONE_ACCUMULATE,
        min_reward_risk=preset.min_reward_risk,
        min_tranche_spacing_atr=preset.min_tranche_spacing_atr,
        maker_fee_bps=2.0,
        stop_exit_fee_bps=10.0,
    )
    assert not any(v.code == "reward_risk_below_floor" for v in violations)


def test_hold_plan_validates_with_empty_tp_and_trailing_stop() -> None:
    plan = BotTradePlan.model_validate(HOLD_PLAN)
    assert _violation_codes(plan, template=BotTemplate.HOLD) == set()
    assert _violation_codes(plan, template=BotTemplate.DCA_ACCUMULATE) == set()


def test_trailing_only_template_requires_a_trailing_stop() -> None:
    fixed_stop = {**HOLD_PLAN, "stop": {"price": 60400.0, "kind": "fixed", "trail_atr_mult": None, "rationale": "x"}}
    codes = _violation_codes(BotTradePlan.model_validate(fixed_stop), template=BotTemplate.HOLD)
    assert "trailing_stop_required" in codes


def test_zone_accumulate_still_requires_a_take_profit_ladder() -> None:
    no_tp = {**PLAN_RESPONSE, "exit_ladder": []}
    codes = _violation_codes(BotTradePlan.model_validate(no_tp), template=BotTemplate.ZONE_ACCUMULATE)
    assert "exit_ladder_required" in codes


def test_trailing_only_skips_the_reward_risk_floor() -> None:
    # A hold with a very deep stop (gross RR would fail for a TP-ladder plan) is
    # fine for a trailing-only template — there is no fixed reward target.
    deep = {**HOLD_PLAN, "stop": {"price": 55000.0, "kind": "trailing", "trail_atr_mult": 2.0, "rationale": "deep"}}
    codes = _violation_codes(BotTradePlan.model_validate(deep), template=BotTemplate.HOLD)
    assert "reward_risk_below_floor" not in codes


def test_deterministic_fallback_builds_a_hold_plan() -> None:
    preset = get_preset(BotRiskProfile.BALANCED)
    plan = build_deterministic_plan(
        _context(levels=LEVELS_PAYLOAD), preset=preset, atr=380.0, template=BotTemplate.HOLD
    )
    assert plan is not None
    assert plan.exit_ladder == []
    assert plan.stop.kind.value == "trailing"
    assert plan.time_stop_bars is None
    assert _violation_codes(plan, template=BotTemplate.HOLD) == set()


def test_breakout_plan_validates_with_ascending_above_spot_entries() -> None:
    plan = BotTradePlan.model_validate(BREAKOUT_PLAN)
    assert _violation_codes(plan, template=BotTemplate.BREAKOUT_FOLLOW) == set()


def test_breakout_entries_below_spot_are_rejected() -> None:
    # The dip ladder (below spot) is invalid for a breakout template.
    below = {**BREAKOUT_PLAN, "entry_ladder": PLAN_RESPONSE["entry_ladder"]}
    codes = _violation_codes(BotTradePlan.model_validate(below), template=BotTemplate.BREAKOUT_FOLLOW)
    assert "entry_below_spot" in codes


def test_breakout_descending_entries_are_rejected() -> None:
    descending = {
        **BREAKOUT_PLAN,
        "entry_ladder": [
            {"price_low": 64500.0, "price_high": 64900.0, "weight": 0.5, "rationale": "high first"},
            {"price_low": 63500.0, "price_high": 63900.0, "weight": 0.5, "rationale": "low second"},
        ],
    }
    codes = _violation_codes(BotTradePlan.model_validate(descending), template=BotTemplate.BREAKOUT_FOLLOW)
    assert "entries_overlap_or_unsorted" in codes


def test_deterministic_fallback_builds_a_breakout_plan() -> None:
    preset = get_preset(BotRiskProfile.AGGRESSIVE)  # 2 entries — matches the 2 resistances
    plan = build_deterministic_plan(
        _context(levels=LEVELS_PAYLOAD), preset=preset, atr=380.0, template=BotTemplate.BREAKOUT_FOLLOW
    )
    assert plan is not None
    # entries above spot, ascending, trailing stop, no fixed TP
    assert all(t.price_low > 63000.0 for t in plan.entry_ladder)
    assert plan.entry_ladder[0].price_low < plan.entry_ladder[1].price_low
    assert plan.exit_ladder == []
    assert plan.stop.kind.value == "trailing"
    assert _violation_codes(plan, template=BotTemplate.BREAKOUT_FOLLOW) == set()


def test_freeform_hybrid_validates() -> None:
    plan = BotTradePlan.model_validate(FREEFORM_HYBRID)
    assert _violation_codes(plan, template=BotTemplate.FREEFORM) == set()


def test_freeform_hybrid_runner_requires_a_trailing_stop() -> None:
    fixed = {**FREEFORM_HYBRID, "stop": {"price": 60400.0, "kind": "fixed", "trail_atr_mult": None, "rationale": "x"}}
    codes = _violation_codes(BotTradePlan.model_validate(fixed), template=BotTemplate.FREEFORM)
    assert "trailing_stop_required" in codes


def test_freeform_exit_weights_over_one_are_rejected() -> None:
    over = {
        **FREEFORM_HYBRID,
        "exit_ladder": [
            {"price": 64300.0, "weight": 0.7, "rationale": "a"},
            {"price": 65600.0, "weight": 0.7, "rationale": "b"},
        ],
    }
    codes = _violation_codes(BotTradePlan.model_validate(over), template=BotTemplate.FREEFORM)
    assert "exit_weights_bad_sum" in codes


def test_freeform_accepts_a_full_tp_ladder_with_the_rr_floor() -> None:
    # A full ladder (sum 1.0) with a fixed stop is a valid free-form design and
    # is still held to the reward/risk floor.
    full = {**PLAN_RESPONSE, "entry_style": "limit_below"}
    assert _violation_codes(BotTradePlan.model_validate(full), template=BotTemplate.FREEFORM) == set()


def test_freeform_declares_breakout_entry_direction() -> None:
    up = {**BREAKOUT_PLAN, "entry_style": "stop_above"}
    assert _violation_codes(BotTradePlan.model_validate(up), template=BotTemplate.FREEFORM) == set()
    # the SAME above-spot ladder without declaring stop_above is read as a dip
    # ladder and rejected (entries above spot).
    dip_default = {**BREAKOUT_PLAN, "entry_style": "limit_below"}
    codes = _violation_codes(BotTradePlan.model_validate(dip_default), template=BotTemplate.FREEFORM)
    assert "entry_above_spot" in codes


@pytest.mark.unit
@pytest.mark.asyncio
async def test_planner_proposes_a_freeform_hybrid() -> None:
    planner = _planner([FREEFORM_HYBRID])
    plan, source, _ = await planner.propose(
        _context(levels=LEVELS_PAYLOAD),
        template=BotTemplate.FREEFORM,
        preset=get_preset(BotRiskProfile.BALANCED),
    )
    assert source == "llm"
    # partial take-profits + a trailing runner
    assert sum(t.weight for t in plan.exit_ladder) < 1.0
    assert plan.stop.kind.value == "trailing"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_planner_proposes_a_breakout_plan() -> None:
    planner = _planner([BREAKOUT_PLAN])
    plan, source, _ = await planner.propose(
        _context(levels=LEVELS_PAYLOAD),
        template=BotTemplate.BREAKOUT_FOLLOW,
        preset=get_preset(BotRiskProfile.BALANCED),
    )
    assert source == "llm"
    assert all(t.price_low > 63000.0 for t in plan.entry_ladder)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_planner_proposes_a_hold_plan() -> None:
    planner = _planner([HOLD_PLAN])
    plan, source, _ = await planner.propose(
        _context(levels=LEVELS_PAYLOAD),
        template=BotTemplate.HOLD,
        preset=get_preset(BotRiskProfile.BALANCED),
    )
    assert source == "llm"
    assert plan.exit_ladder == []
    assert plan.stop.kind.value == "trailing"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_planner_threads_fee_rates_into_validation() -> None:
    # A planner with punitive fees rejects the (gross-healthy) LLM plan and,
    # finding no fee-clean deterministic fallback, raises.
    llm = MockLLMClient(responses=[PLAN_RESPONSE])

    async def resolver(requested: str | None) -> tuple[LLMClient, str, str]:
        return llm, "mock-model", requested or "ollama"

    planner = BotPlanner(resolve_backend=resolver, maker_fee_bps=100.0, stop_exit_fee_bps=500.0)
    with pytest.raises(PlanProposalError):
        await planner.propose(
            _context(levels=None),
            template=BotTemplate.ZONE_ACCUMULATE,
            preset=get_preset(BotRiskProfile.BALANCED),
        )


def test_trailing_stop_needs_valid_mult() -> None:
    stop = {"price": 60400.0, "kind": "trailing", "trail_atr_mult": None, "rationale": "trail"}
    assert "trail_mult_invalid" in _violation_codes(_plan(stop=stop))
    stop_ok = {"price": 60400.0, "kind": "trailing", "trail_atr_mult": 2.0, "rationale": "trail"}
    assert _violation_codes(_plan(stop=stop_ok)) == set()


def test_invalidation_above_spot_rejected() -> None:
    assert "invalidation_above_spot" in _violation_codes(_plan(invalidation_price=63500.0))


def test_validation_without_atr_skips_spacing_only() -> None:
    # ATR unavailable → spacing check silently skipped, everything else still runs.
    assert _violation_codes(_plan(), atr=None) == set()


# --- deterministic fallback ---------------------------------------------------


def test_deterministic_plan_built_from_levels() -> None:
    preset = get_preset(BotRiskProfile.BALANCED)
    plan = build_deterministic_plan(_context(levels=LEVELS_PAYLOAD), preset=preset, atr=380.0)
    assert plan is not None
    assert plan.side.value == "long"
    assert len(plan.entry_ladder) == preset.entry_tranches[0]
    assert abs(sum(t.weight for t in plan.entry_ladder) - 1.0) < 0.011
    assert plan.stop.price < min(t.price_low for t in plan.entry_ladder)
    # Deeper tranches carry at least the weight of shallower ones.
    weights = [t.weight for t in plan.entry_ladder]
    assert weights == sorted(weights)
    # Its own output must pass the same validator it will be judged by.
    assert _violation_codes(plan) == set()


def test_deterministic_plan_none_without_levels_or_atr() -> None:
    preset = get_preset(BotRiskProfile.BALANCED)
    assert build_deterministic_plan(_context(levels=None), preset=preset, atr=380.0) is None
    assert build_deterministic_plan(_context(levels=LEVELS_PAYLOAD), preset=preset, atr=None) is None


# --- planner ------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.asyncio
async def test_auto_propose_selects_a_template_then_proposes() -> None:
    # First LLM call = strategy selection (hold); second = the hold plan.
    planner = _planner([{"template": "hold", "rationale": "strong dip to accumulate and hold"}, HOLD_PLAN])
    plan, template, rationale, source, _ = await planner.auto_propose(
        _context(levels=LEVELS_PAYLOAD),
        preset=get_preset(BotRiskProfile.BALANCED),
        allowed=[BotTemplate.ZONE_ACCUMULATE, BotTemplate.HOLD, BotTemplate.BREAKOUT_FOLLOW],
    )
    assert template is BotTemplate.HOLD
    assert "accumulate" in rationale
    assert source == "llm"
    assert plan.exit_ladder == []  # the hold plan the selection led to


@pytest.mark.unit
@pytest.mark.asyncio
async def test_auto_propose_picks_breakout_and_builds_a_breakout_plan() -> None:
    planner = _planner([{"template": "breakout_follow", "rationale": "clean break above resistance"}, BREAKOUT_PLAN])
    plan, template, _, _, _ = await planner.auto_propose(
        _context(levels=LEVELS_PAYLOAD),
        preset=get_preset(BotRiskProfile.BALANCED),
        allowed=list(RISK_PRESETS) and [BotTemplate.ZONE_ACCUMULATE, BotTemplate.BREAKOUT_FOLLOW],
    )
    assert template is BotTemplate.BREAKOUT_FOLLOW
    assert all(t.price_low > 63000.0 for t in plan.entry_ladder)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_planner_returns_llm_plan_when_valid() -> None:
    planner = _planner([PLAN_RESPONSE])
    plan, source, meta = await planner.propose(
        _context(levels=LEVELS_PAYLOAD),
        template=BotTemplate.ZONE_ACCUMULATE,
        preset=get_preset(BotRiskProfile.BALANCED),
    )
    assert source == "llm"
    assert plan.disclaimer == BOT_PLAN_DISCLAIMER
    assert weighted_entry_price(plan) < 63000.0
    assert meta["prompt_version"].startswith("bot-plan")


@pytest.mark.unit
@pytest.mark.asyncio
async def test_planner_turkish_localizes_both_calls_and_prompt_version() -> None:
    # i18n P2: TR request → the selection AND proposal calls carry the Turkish
    # directive; the meta prompt_version is language-segmented.
    llm = MockLLMClient(responses=[{"template": "hold", "rationale": "güçlü dip"}, HOLD_PLAN])

    async def resolver(requested: str | None) -> tuple[LLMClient, str, str]:
        return llm, "mock-model", requested or "ollama"

    planner = BotPlanner(resolve_backend=resolver)
    _, template, _, source, meta = await planner.auto_propose(
        _context(levels=LEVELS_PAYLOAD),
        preset=get_preset(BotRiskProfile.BALANCED),
        allowed=[BotTemplate.ZONE_ACCUMULATE, BotTemplate.HOLD],
        language="tr",
    )
    assert template is BotTemplate.HOLD
    assert source == "llm"
    assert meta["prompt_version"] == "bot-plan-v1-tr"
    assert all("TURKISH" in call["system"] for call in llm.calls)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_planner_english_default_keeps_bare_prompt_version() -> None:
    planner = _planner([PLAN_RESPONSE])
    _, _, meta = await planner.propose(
        _context(levels=LEVELS_PAYLOAD),
        template=BotTemplate.ZONE_ACCUMULATE,
        preset=get_preset(BotRiskProfile.BALANCED),
    )
    assert meta["prompt_version"] == "bot-plan-v1"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_planner_falls_back_when_llm_plan_rejected() -> None:
    bad = {**PLAN_RESPONSE, "side": "short"}
    planner = _planner([bad])
    plan, source, _ = await planner.propose(
        _context(levels=LEVELS_PAYLOAD),
        template=BotTemplate.ZONE_ACCUMULATE,
        preset=get_preset(BotRiskProfile.BALANCED),
    )
    assert source == "deterministic_fallback"
    assert plan.side.value == "long"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_planner_raises_when_no_fallback_constructible() -> None:
    bad = {**PLAN_RESPONSE, "side": "short"}
    planner = _planner([bad])
    with pytest.raises(PlanProposalError) as excinfo:
        await planner.propose(
            _context(levels=None),
            template=BotTemplate.ZONE_ACCUMULATE,
            preset=get_preset(BotRiskProfile.BALANCED),
        )
    assert any(v.code == "side_not_allowed" for v in excinfo.value.violations)


# --- presets ------------------------------------------------------------------


def test_every_risk_profile_has_a_preset_with_sane_envelope() -> None:
    for profile in BotRiskProfile:
        preset = RISK_PRESETS[profile]
        assert preset.min_reward_risk >= 1.0
        assert preset.entry_tranches[0] >= 2
        assert preset.envelope.max_replans_per_day >= 0
        assert preset.envelope.min_replan_interval_minutes >= 15


# --- API ----------------------------------------------------------------------


class _FakeBuilder:
    def __init__(self, context: PairContext) -> None:
        self._context = context

    async def build(self, *, symbol: str, exchange: str, interval: str) -> PairContext:
        return self._context


def _client(context: PairContext, responses: list[dict[str, Any]]) -> TestClient:
    llm = MockLLMClient(responses=responses)

    async def resolver(requested: str | None) -> tuple[LLMClient, str, str]:
        return llm, "mock-model", requested or "ollama"

    init_bot_plan_api(
        BotPlanContext(
            builder=_FakeBuilder(context),  # type: ignore[arg-type]
            planner=BotPlanner(resolve_backend=resolver),
            default_backend="ollama",
            allowed_backends=("ollama",),
        )
    )
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_catalog_lists_templates_profiles_and_envelopes() -> None:
    client = _client(_context(levels=LEVELS_PAYLOAD), [PLAN_RESPONSE])
    body = client.get("/bot-plans/catalog").json()
    templates = {t["template"]: t["enabled"] for t in body["templates"]}
    assert templates["zone_accumulate"] is True
    assert templates["dca_accumulate"] is True
    assert templates["hold"] is True
    assert templates["breakout_follow"] is True
    assert body["risk_profiles"]["balanced"]["envelope"]["max_replans_per_day"] == 2
    assert body["available"] is True


def test_auto_endpoint_returns_selected_template_and_rationale() -> None:
    client = _client(
        _context(levels=LEVELS_PAYLOAD),
        [{"template": "hold", "rationale": "accumulate and hold this dip"}, HOLD_PLAN],
    )
    response = client.post("/bot-plans/btc-usdt/auto", json={"risk_profile": "balanced"})
    assert response.status_code == 200
    body = response.json()
    assert body["kind"] == "bot_plan"
    assert body["template"] == "hold"
    assert body["selected_template"] == "hold"
    assert "accumulate" in body["selection_rationale"]
    assert body["plan"]["exit_ladder"] == []


def test_propose_returns_validated_plan_with_envelope() -> None:
    client = _client(_context(levels=LEVELS_PAYLOAD), [PLAN_RESPONSE])
    response = client.post("/bot-plans/btc-usdt/propose", json={"risk_profile": "balanced"})
    assert response.status_code == 200
    body = response.json()
    assert body["kind"] == "bot_plan"
    assert body["symbol"] == "BTC-USDT"
    assert body["source"] == "llm"
    assert body["plan"]["side"] == "long"
    assert body["envelope"]["min_replan_interval_minutes"] == 360
    assert body["plan"]["disclaimer"] == BOT_PLAN_DISCLAIMER


def test_propose_rejects_unknown_template_and_bad_symbol() -> None:
    client = _client(_context(levels=LEVELS_PAYLOAD), [PLAN_RESPONSE])
    # An unknown template string fails contract parsing (422); a malformed symbol too.
    assert client.post("/bot-plans/BTC-USDT/propose", json={"template": "not_a_template"}).status_code == 422
    assert client.post("/bot-plans/nonsense/propose", json={}).status_code == 422


def test_propose_502_with_violations_when_nothing_validates() -> None:
    bad = {**PLAN_RESPONSE, "side": "short"}
    client = _client(_context(levels=None), [bad])
    response = client.post("/bot-plans/BTC-USDT/propose", json={})
    assert response.status_code == 502
    detail = response.json()["detail"]
    assert any(v["code"] == "side_not_allowed" for v in detail["violations"])


@pytest.mark.unit
class TestVenueSymbolGate:
    """Plan proposals follow the venue's symbol shape (equities are plain tickers)."""

    def test_equity_ticker_accepted_on_an_equity_venue(self) -> None:
        client = _client(_context(levels=LEVELS_PAYLOAD), [PLAN_RESPONSE])

        response = client.post("/bot-plans/aapl/propose", json={"exchange": "alpaca"})

        assert response.status_code == 200, response.text
        assert response.json()["symbol"] == "AAPL"

    def test_equity_ticker_rejected_on_a_crypto_venue(self) -> None:
        client = _client(_context(levels=LEVELS_PAYLOAD), [PLAN_RESPONSE])

        response = client.post("/bot-plans/AAPL/propose", json={})

        assert response.status_code == 422
        assert "BASE-QUOTE" in response.json()["detail"]

    def test_auto_endpoint_shares_the_venue_gate(self) -> None:
        client = _client(
            _context(levels=LEVELS_PAYLOAD),
            [{"template": "hold", "rationale": "accumulate and hold"}, HOLD_PLAN],
        )

        response = client.post("/bot-plans/AAPL/auto", json={"exchange": "alpaca"})

        assert response.status_code == 200, response.text
        assert response.json()["symbol"] == "AAPL"
