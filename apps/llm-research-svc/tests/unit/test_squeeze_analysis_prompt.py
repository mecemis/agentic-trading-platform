"""Unit tests for the squeeze-analysis prompt.

The prompt is where this feature can most easily undo the rest of the work: a
model handed a bare "38%" narrates it as alarming, and the whole surface exists
to stop a number being read without its context. So the tests here are mostly
about what the prompt is REQUIRED to carry.
"""

from __future__ import annotations

import pytest
from llm_research_svc.squeeze_analysis.analyzer import build_squeeze_prompt
from llm_research_svc.squeeze_analysis.context import SqueezeContext


def _context(**overrides) -> SqueezeContext:
    base = {
        "symbol": "BTC-USDT",
        "exchange": "binance",
        "direction": "short",
        "last_close": 62394.0,
        "score": 0.42,
        "band": "elevated",
        "heuristic_band": "quiet",
        "probability": {
            "calibrated": True,
            "model_version": "v1",
            "horizons": {"24": {"probability": 0.21, "base_rate": 0.084, "lift": 2.5, "extrapolated": False}},
        },
        "expected_move": {
            "24": {
                "threshold_pct": 11.7,
                "typical_pct": 16.65,
                "low_pct": 13.69,
                "high_pct": 21.99,
                "quiet_pct": 4.07,
                "floor_binds": False,
                "sample_size": 24809,
                "version": "v1",
            }
        },
        "tape": {
            "status": "starting",
            "excursion_pct": 3.4,
            "retained_pct": 2.9,
            "threshold_pct": 11.7,
            "progress": 0.29,
            "volume_ratio": 2.4,
            "volume_z": 1.8,
            "anchor_bars": 24,
        },
        "plan": {
            "horizon_hours": 24,
            "direction": "short",
            "entry": {"price": 62394.0, "pct_from_entry": 0.0, "basis": "signal_close"},
            "stop": {"price": 59754.0, "pct_from_entry": -4.23, "basis": "window_extreme"},
            "targets": [
                {"price": 69694.1, "pct_from_entry": 11.7, "basis": "event_threshold"},
                {"price": 72782.6, "pct_from_entry": 16.65, "basis": "conditional_typical"},
                {"price": 76115.4, "pct_from_entry": 21.99, "basis": "conditional_high"},
            ],
            "trigger": {"price": 64000.0, "pct_from_entry": 2.57, "basis": "trigger_break"},
            "stop_atr_multiple": 1.8,
            "stop_floor_applied": False,
            "risk_reward": 3.9,
        },
        "components": ({"key": "oi_z", "value": 0.45, "note": "open interest +2.2σ vs its trailing 30d"},),
        "features": {"oi_z": 2.2, "days_to_cover": 1.35},
        "fuel": {"assumption_based": True, "bands_pct": [2.0, 5.0], "notional_usd": [1234567.0, 7654321.0]},
        "gaps": (),
        "news": (),
    }
    base.update(overrides)
    return SqueezeContext(**base)


@pytest.mark.unit
def test_prompt_carries_the_base_rate_and_lift_with_the_probability() -> None:
    """A probability without its prior is the failure this feature exists to
    avoid; handing the model the bare number reintroduces it."""
    prompt = build_squeeze_prompt(_context())
    assert "probability=0.2100" in prompt
    assert "base_rate=0.0840" in prompt
    assert "lift=2.50x" in prompt


@pytest.mark.unit
def test_prompt_uses_no_thousands_separators() -> None:
    """A price written 62,394 comes back from the model as 62.394 — the
    separator reads as a decimal point across locales."""
    prompt = build_squeeze_prompt(_context())
    assert "62394" in prompt
    assert "62,394" not in prompt
    assert "1234567" in prompt  # fuel notional, also unseparated
    assert "1,234,567" not in prompt


@pytest.mark.unit
def test_uncalibrated_context_forbids_converting_the_score() -> None:
    prompt = build_squeeze_prompt(_context(probability={"calibrated": False}))
    assert "ORDERING device only" in prompt
    assert "Do NOT convert it into a likelihood" in prompt


@pytest.mark.unit
def test_extrapolated_probability_is_marked_in_the_prompt() -> None:
    prompt = build_squeeze_prompt(
        _context(
            probability={
                "calibrated": True,
                "model_version": "v1",
                "horizons": {"24": {"probability": 0.38, "base_rate": 0.084, "lift": 4.5, "extrapolated": True}},
                "extrapolated": True,
                "extrapolation_note": "inputs clamped",
            }
        )
    )
    assert "EXTRAPOLATED" in prompt
    assert "inputs clamped" in prompt


@pytest.mark.unit
def test_fuel_block_states_it_is_assumption_based() -> None:
    prompt = build_squeeze_prompt(_context())
    assert "ASSUMPTION-BASED" in prompt


@pytest.mark.unit
def test_gaps_are_named_rather_than_omitted() -> None:
    """Silence about a missing feed reads as confirmation."""
    prompt = build_squeeze_prompt(_context(gaps=("cost: feed unavailable",)))
    assert "cost: feed unavailable" in prompt
    assert build_squeeze_prompt(_context()).count("UNAVAILABLE EVIDENCE BLOCKS: none") == 1


@pytest.mark.unit
def test_disagreeing_heuristic_band_is_disclosed() -> None:
    prompt = build_squeeze_prompt(_context())
    assert "heuristic score alone would say: quiet" in prompt


@pytest.mark.unit
def test_direction_is_stated_in_words_not_just_a_flag() -> None:
    assert "SHORT SQUEEZE" in build_squeeze_prompt(_context(direction="short"))
    assert "LONG FLUSH" in build_squeeze_prompt(_context(direction="long"))


@pytest.mark.unit
@pytest.mark.parametrize(
    ("lift", "expected"),
    [
        (2.5, "2.50 times MORE likely"),
        (0.15, "6.67 times LESS likely"),
        (1.0, "about as likely"),
    ],
)
def test_lift_is_spelled_out_not_left_as_arithmetic(lift: float, expected: str) -> None:
    """qwen2.5:7b read 'lift=0.15x' as '15 times less likely'. A wrong multiple
    in the narrative is worse than none — it reads as precision."""
    prompt = build_squeeze_prompt(
        _context(
            probability={
                "calibrated": True,
                "model_version": "v1",
                "horizons": {"24": {"probability": 0.0123, "base_rate": 0.084, "lift": lift}},
            }
        )
    )
    assert expected in prompt


@pytest.mark.unit
def test_prompt_carries_the_conditional_move_size_with_its_quiet_bar_control() -> None:
    """The magnitude is only meaningful against what an ordinary bar does. A
    "typically 16.65%" with nothing to compare against reads as a price target."""
    prompt = build_squeeze_prompt(_context())
    assert "threshold=11.70%" in prompt
    assert "typical=16.65%" in prompt
    assert "13.69% to 21.99%" in prompt
    assert "when NO event fires the move is typically 4.07%" in prompt


@pytest.mark.unit
def test_prompt_forbids_multiplying_magnitude_by_probability() -> None:
    """Handed "37% chance" and "typically 16%" one line apart, a model will
    volunteer "so ~6% expected" — a tradability claim this family does not have.
    The prohibition has to be in the prompt, not merely in the system message."""
    prompt = build_squeeze_prompt(_context())
    assert "Do NOT multiply them by the probability" in prompt
    assert "expected return" in prompt


@pytest.mark.unit
def test_move_direction_is_stated_so_a_long_flush_reads_as_down() -> None:
    """An unsigned percentage under a 'long flush' heading gets misread."""
    assert "move is UP" in build_squeeze_prompt(_context(direction="short"))
    assert "move is DOWN" in build_squeeze_prompt(_context(direction="long"))


@pytest.mark.unit
def test_missing_move_size_is_stated_rather_than_omitted() -> None:
    """A silently absent block lets the model assume the magnitude was ordinary."""
    prompt = build_squeeze_prompt(_context(expected_move={}))
    assert "EXPECTED MOVE SIZE: unavailable" in prompt


@pytest.mark.unit
def test_floor_bound_threshold_is_flagged() -> None:
    """When the 5% floor sets the threshold, the number is about the label's
    definition rather than about this symbol's volatility — a different claim."""
    move = dict(_context().expected_move["24"])
    move["floor_binds"] = True
    prompt = build_squeeze_prompt(_context(expected_move={"24": move}))
    assert "the 5% floor sets this, not volatility" in prompt


@pytest.mark.unit
def test_batch_prompt_carries_a_compact_move_line_per_candidate() -> None:
    """The comparative view needs the separating facts. Size is one of them —
    but only at 24h, or a dozen candidates bury the comparison."""
    from llm_research_svc.squeeze_analysis.analyzer import build_batch_prompt

    prompt = build_batch_prompt([_context(), _context(symbol="ETH-USDT")], direction="long")
    assert prompt.count("move if it fires: if it fires, typically 16.65%") == 2
    assert "quiet bars 4.07%" in prompt


@pytest.mark.unit
def test_batch_prompt_states_a_missing_move_rather_than_dropping_the_line() -> None:
    """A candidate silently missing the line would look comparable to one that
    has it, which is precisely the comparison the batch is making."""
    from llm_research_svc.squeeze_analysis.analyzer import build_batch_prompt

    prompt = build_batch_prompt([_context(expected_move={})], direction="short")
    assert "move size unavailable" in prompt


# --- tape: the half the scan never used to say ------------------------------


@pytest.mark.unit
def test_prompt_carries_the_measured_tape_with_its_volume() -> None:
    """A probability reads completely differently beside 'the move is 90% spent'.
    Both halves have to reach the model, or it narrates a fresh setup."""
    prompt = build_squeeze_prompt(_context())
    assert "CURRENT TAPE" in prompt
    assert "status: starting" in prompt
    assert "3.40%" in prompt  # travelled so far
    assert "0.29 of it is already spent" in prompt
    assert "2.40x" in prompt  # volume vs trailing median


@pytest.mark.unit
def test_tape_says_a_spent_move_is_a_worse_setup_not_a_better_one() -> None:
    """Without this the model reliably reads a big excursion as confirmation."""
    prompt = build_squeeze_prompt(_context(tape={"status": "fired", "progress": 1.4, "anchor_bars": 24}))
    assert "WORSE setup" in prompt
    assert "ALREADY HAPPENED" in prompt


@pytest.mark.unit
def test_missing_tape_is_stated_rather_than_omitted() -> None:
    """A silently absent block reads as 'nothing has moved', which is a claim."""
    assert "CURRENT TAPE: unavailable." in build_squeeze_prompt(_context(tape={}))


@pytest.mark.unit
def test_batch_prompt_carries_each_candidate_s_tape() -> None:
    from llm_research_svc.squeeze_analysis.analyzer import build_batch_prompt

    prompt = build_batch_prompt([_context(), _context(symbol="ETH-USDT")], direction="short")
    assert prompt.count("tape (measured): starting") == 2
    assert "0.29 spent" in prompt


@pytest.mark.unit
def test_tape_direction_orients_the_qualifying_move() -> None:
    """On the long tab the qualifying move is DOWN; an unsigned tape beside a
    'long flush' heading is exactly what gets misread in a hurry."""
    assert "qualifying move here is DOWN" in build_squeeze_prompt(_context(direction="long"))


@pytest.mark.unit
def test_prompt_carries_the_measured_level_plan_with_each_basis() -> None:
    """The model is given the four levels AND why each one is where it is.

    Handing it only a last close makes it invent a round number; handing it a
    stated basis lets it agree, tighten, or say why it would sit elsewhere.
    """
    prompt = build_squeeze_prompt(_context())
    assert "MEASURED LEVEL PLAN" in prompt
    assert "entry: 62394.000000" in prompt
    assert "stop: 59754.000000" in prompt
    assert "target 1: 69694.100000" in prompt
    assert "target 3: 76115.400000" in prompt
    # The basis, not just the number.
    assert "the last close" in prompt
    assert "undoes the setup" in prompt


@pytest.mark.unit
def test_plan_block_repeats_that_no_exit_rule_survived_testing() -> None:
    """The one finding a model must not narrate away: these levels are a
    restatement of measurements, not a validated strategy."""
    prompt = build_squeeze_prompt(_context())
    assert "every exit rule tested on this signal lost net of costs" in prompt
    assert "1-ATR stop was taken out by noise" in prompt


@pytest.mark.unit
def test_a_widened_stop_says_so_in_the_prompt() -> None:
    plan = dict(_context().plan)
    plan["stop_floor_applied"] = True
    prompt = build_squeeze_prompt(_context(plan=plan))
    assert "widened to the quiet-bar floor" in prompt


@pytest.mark.unit
def test_missing_plan_is_stated_rather_than_omitted() -> None:
    """A silently absent block reads as "no levels exist here", which is a
    different claim from "they could not be computed"."""
    prompt = build_squeeze_prompt(_context(plan={}))
    assert "MEASURED LEVEL PLAN: unavailable" in prompt
