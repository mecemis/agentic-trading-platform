"""Risk-profile presets and the template registry for bot-plan proposals.

Presets are operator policy, defined here in one place: they parameterize
the LLM prompt (how many tranches, how wide a stop), the fail-closed
validator (reward/risk floor, tranche spacing), and the runtime adaptation
envelope (§4.7 of the plan doc). The LLM never sees or emits envelope
fields.

v1 enables ``zone_accumulate`` only; ``breakout_follow`` stays in the enum
so contracts and DB rows are forward-compatible, but proposing it returns
422 until its validation geometry ships.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from llm_research_svc.bot_plan.models import AdaptationEnvelope, BotTemplate

__all__ = [
    "ENABLED_TEMPLATES",
    "RISK_PRESETS",
    "BotRiskProfile",
    "RiskProfilePreset",
    "get_preset",
]


class BotRiskProfile(StrEnum):
    """Operator-selected risk appetite for one bot."""

    CONSERVATIVE = "conservative"
    BALANCED = "balanced"
    AGGRESSIVE = "aggressive"


@dataclass(frozen=True)
class RiskProfilePreset:
    """Everything one risk profile implies for prompting, validation and adaptation."""

    profile: BotRiskProfile
    #: Suggested fraction of the operator's chart-bot budget (informational v1;
    #: the operator sets the actual capital cap at activation).
    capital_fraction: float
    #: (min, max) entry tranches requested from the LLM.
    entry_tranches: tuple[int, int]
    #: (min, max) take-profit tranches requested from the LLM.
    exit_tranches: tuple[int, int]
    #: Stop distance guidance, as an ATR multiple below the weighted entry.
    stop_atr_mult: float
    #: Fail-closed validator floor for weighted reward/risk.
    min_reward_risk: float
    #: Fail-closed validator floor for spacing between adjacent entry tranches.
    min_tranche_spacing_atr: float
    #: Time-stop guidance passed to the prompt (bars on the plan's interval).
    time_stop_bars: int
    #: Runtime adaptation bounds enforced by chart-bot-svc.
    envelope: AdaptationEnvelope


RISK_PRESETS: dict[BotRiskProfile, RiskProfilePreset] = {
    BotRiskProfile.CONSERVATIVE: RiskProfilePreset(
        profile=BotRiskProfile.CONSERVATIVE,
        capital_fraction=0.10,
        entry_tranches=(3, 4),
        exit_tranches=(2, 3),
        stop_atr_mult=3.0,
        min_reward_risk=2.0,
        min_tranche_spacing_atr=0.75,
        time_stop_bars=24 * 14,  # ~2 weeks of 1h bars
        envelope=AdaptationEnvelope(
            max_tranche_shift_atr=0.75,
            max_tp_shift_atr=0.75,
            min_replan_interval_minutes=12 * 60,
            max_replans_per_day=1,
            min_material_change_fraction=0.004,
        ),
    ),
    BotRiskProfile.BALANCED: RiskProfilePreset(
        profile=BotRiskProfile.BALANCED,
        capital_fraction=0.20,
        entry_tranches=(3, 3),
        exit_tranches=(2, 3),
        stop_atr_mult=2.25,
        min_reward_risk=1.5,
        min_tranche_spacing_atr=0.5,
        time_stop_bars=24 * 7,
        envelope=AdaptationEnvelope(
            max_tranche_shift_atr=1.0,
            max_tp_shift_atr=1.0,
            min_replan_interval_minutes=6 * 60,
            max_replans_per_day=2,
            min_material_change_fraction=0.003,
        ),
    ),
    BotRiskProfile.AGGRESSIVE: RiskProfilePreset(
        profile=BotRiskProfile.AGGRESSIVE,
        capital_fraction=0.35,
        entry_tranches=(2, 3),
        exit_tranches=(1, 2),
        stop_atr_mult=1.5,
        min_reward_risk=1.2,
        min_tranche_spacing_atr=0.35,
        time_stop_bars=24 * 3,
        envelope=AdaptationEnvelope(
            max_tranche_shift_atr=1.25,
            max_tp_shift_atr=1.25,
            min_replan_interval_minutes=4 * 60,
            max_replans_per_day=2,
            min_material_change_fraction=0.002,
        ),
    ),
}

#: Templates a proposal may currently target. zone_accumulate distributes into
#: a fixed take-profit ladder; dca_accumulate and hold ride a trailing stop with
#: no fixed targets (hold holds indefinitely). breakout_follow (trend_ride) lands
#: with its own entry mechanic in a later phase.
ENABLED_TEMPLATES: tuple[BotTemplate, ...] = (
    BotTemplate.ZONE_ACCUMULATE,
    BotTemplate.DCA_ACCUMULATE,
    BotTemplate.HOLD,
    BotTemplate.BREAKOUT_FOLLOW,
    BotTemplate.FREEFORM,
)

#: The named strategies the "AI decides" selector chooses among. Free-form is a
#: distinct DESIGN mode (the AI builds its own structure), not a menu pick.
SELECTABLE_TEMPLATES: tuple[BotTemplate, ...] = tuple(t for t in ENABLED_TEMPLATES if t is not BotTemplate.FREEFORM)


def get_preset(profile: BotRiskProfile) -> RiskProfilePreset:
    return RISK_PRESETS[profile]
