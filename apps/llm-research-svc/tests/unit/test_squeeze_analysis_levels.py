"""The guard between "the model named three prices" and "the operator sees them".

``coherent_levels`` says whether a set is usable; ``_scrub_levels`` is what
applies that verdict to a validated payload. The distinction the tests below
protect is that a bad set is BLANKED, not fatal: the operator paid for the
narrative too, and an analysis without levels is still worth reading — whereas a
stop rendered on the wrong side of its entry, beside a measured plan, reads as a
second opinion when it is simply wrong.
"""

from __future__ import annotations

import pytest
from llm_research_svc.squeeze_analysis.analyzer import _scrub_levels, build_batch_prompt
from llm_research_svc.squeeze_analysis.context import SqueezeContext

pytestmark = pytest.mark.unit


def _payload(**overrides) -> dict:
    base = {
        "suggested_entry_price": 100.0,
        "suggested_stop_price": 95.0,
        "suggested_target_prices": [112.0, 108.0],
    }
    base.update(overrides)
    return base


def test_a_coherent_set_survives_and_is_ordered_nearest_first() -> None:
    payload = _payload()

    _scrub_levels(payload, direction="short", last_close=100.0, symbol="BTC-USDT")

    assert payload["suggested_entry_price"] == 100.0
    # Nearest first, so the client renders them in the order they would be hit.
    assert payload["suggested_target_prices"] == [108.0, 112.0]


def test_a_long_flush_set_is_ordered_downward() -> None:
    payload = _payload(suggested_stop_price=105.0, suggested_target_prices=[88.0, 94.0])

    _scrub_levels(payload, direction="long", last_close=100.0, symbol="BTC-USDT")

    assert payload["suggested_target_prices"] == [94.0, 88.0]


def test_a_stop_on_the_wrong_side_blanks_the_whole_set() -> None:
    """Not partially repaired: which of the three the model meant is unknowable,
    and a guessed repair would be a fabricated level with extra steps."""
    payload = _payload(suggested_stop_price=105.0)

    _scrub_levels(payload, direction="short", last_close=100.0, symbol="BTC-USDT")

    assert payload["suggested_entry_price"] == 0.0
    assert payload["suggested_stop_price"] == 0.0
    assert payload["suggested_target_prices"] == []


def test_a_level_far_from_the_live_price_blanks_the_set() -> None:
    payload = _payload(suggested_entry_price=1000.0, suggested_stop_price=950.0, suggested_target_prices=[1100.0])

    _scrub_levels(payload, direction="short", last_close=100.0, symbol="BTC-USDT")

    assert payload["suggested_target_prices"] == []


def test_an_explicit_no_view_passes_through_unchanged() -> None:
    """0 / [] is the answer the prompt asks for when the evidence is thin, and
    it must not be logged or treated as a failure."""
    payload = _payload(suggested_entry_price=0.0, suggested_stop_price=0.0, suggested_target_prices=[])

    _scrub_levels(payload, direction="short", last_close=100.0, symbol="BTC-USDT")

    assert payload["suggested_entry_price"] == 0.0
    assert payload["suggested_target_prices"] == []


def test_an_unknown_last_close_blanks_rather_than_trusting_the_model() -> None:
    """A batch member whose close never arrived cannot be range-checked, so its
    levels are unanchored — and unanchored is the state this guard exists for."""
    payload = _payload()

    _scrub_levels(payload, direction="short", last_close=0.0, symbol="???")

    assert payload["suggested_entry_price"] == 0.0


def _context(symbol: str, **overrides) -> SqueezeContext:
    base = {
        "symbol": symbol,
        "exchange": "binance",
        "direction": "short",
        "last_close": 100.0,
        "score": 0.42,
        "band": "elevated",
        "heuristic_band": None,
        "probability": {},
        "expected_move": {},
        "tape": {},
        "plan": {
            "horizon_hours": 24,
            "direction": "short",
            "entry": {"price": 100.0, "pct_from_entry": 0.0, "basis": "signal_close"},
            "stop": {"price": 95.0, "pct_from_entry": -5.0, "basis": "window_extreme"},
            "targets": [{"price": 110.0, "pct_from_entry": 10.0, "basis": "event_threshold"}],
            "trigger": None,
            "stop_atr_multiple": 1.4,
            "stop_floor_applied": False,
            "risk_reward": 2.0,
        },
        "components": (),
        "features": {},
        "fuel": {},
        "gaps": (),
        "news": (),
    }
    base.update(overrides)
    return SqueezeContext(**base)


def test_batch_prompt_gives_every_candidate_its_own_levels_and_close() -> None:
    """A comparison whose members share one price column is a comparison of
    percentages pretending to be prices — each card carries its own anchor."""
    prompt = build_batch_prompt([_context("BTC-USDT"), _context("ETH-USDT", last_close=3200.0)], direction="short")

    assert prompt.count("measured level plan:") == 2
    assert "last close=100.000000" in prompt
    assert "last close=3200.000000" in prompt
    assert "entry 100.000000 stop 95.000000" in prompt


def test_batch_prompt_states_a_missing_plan_rather_than_dropping_the_line() -> None:
    prompt = build_batch_prompt([_context("BTC-USDT", plan={})], direction="short")

    assert "measured level plan: unavailable" in prompt
