"""Contract tests for the squeeze-analysis schema.

The schema is the server-side guard on LLM output. Two things matter most here:

1. The model now emits its OWN probability and move range. Those are judgements,
   not measurements, and the only thing keeping them from being read as the
   calibrated numbers is that they live in separate, bounded fields.
2. Nothing in the schema may express a POSITION. The schema now carries three
   prices — an entry, a stop and up to three targets, because the operator asked
   to see them — but size, leverage and order type are still absent, and a level
   set whose stop lands on the wrong side of its entry is dropped rather than
   shipped (``coherent_levels``, exercised below and applied in the analyzer).
"""

from __future__ import annotations

import pytest
from llm_research_svc.squeeze_analysis.models import (
    RESEARCH_DISCLAIMER,
    SqueezeAnalysis,
    SqueezeRankedCandidate,
    coherent_levels,
    squeeze_batch_json_schema,
    squeeze_json_schema,
)
from pydantic import ValidationError


def _payload(**overrides) -> dict:
    base = {
        "pressure": "elevated",
        "conviction": "moderate",
        "summary": "Shorts are crowded and funding is bleeding them.",
        "probability_reading": "21% against a base rate of 8.4% — 2.5x the usual.",
        "move_size_reading": "Conditional on the event: typically 16.65%.",
        "move_status": "starting",
        "move_status_reading": "Travelled 3.4% of an 11.7% qualifying move on 2.4x median volume.",
        "assessed_probability_pct": 24.0,
        "assessed_probability_basis": "Anchored on the calibrated 21%, nudged up by the volume surge.",
        "assessed_move_low_pct": 6.0,
        "assessed_move_high_pct": 14.0,
    }
    base.update(overrides)
    return base


@pytest.mark.unit
def test_assessed_numbers_are_bounded() -> None:
    """A model that answers 4000% must fail here rather than reach a column
    the operator reads as a probability."""
    with pytest.raises(ValidationError):
        SqueezeAnalysis.model_validate(_payload(assessed_probability_pct=4000.0))
    with pytest.raises(ValidationError):
        SqueezeAnalysis.model_validate(_payload(assessed_probability_pct=-1.0))


@pytest.mark.unit
def test_inverted_move_range_is_repaired_not_rejected() -> None:
    """Small models swap the pair often enough that failing the read would cost
    the operator a call they paid for, and the repair is unambiguous."""
    analysis = SqueezeAnalysis.model_validate(_payload(assessed_move_low_pct=14.0, assessed_move_high_pct=6.0))
    assert (analysis.assessed_move_low_pct, analysis.assessed_move_high_pct) == (6.0, 14.0)


@pytest.mark.unit
def test_move_status_vocabulary_matches_the_measured_tape() -> None:
    """Same five words as market-data's tape, so the model either confirms the
    measurement or visibly contradicts it."""
    statuses = squeeze_json_schema()["$defs"]["MoveStatus"]["enum"]
    assert set(statuses) == {"not_started", "starting", "underway", "fired", "faded"}


@pytest.mark.unit
def test_reasoning_fields_cannot_be_returned_empty() -> None:
    """An empty basis would let a bare percentage ship with no stated support —
    the exact failure the probability_reading field was added to prevent."""
    properties = squeeze_json_schema()["properties"]
    for field in ("probability_reading", "move_size_reading", "move_status_reading", "assessed_probability_basis"):
        assert properties[field]["minLength"] == 1


@pytest.mark.unit
def test_schema_still_has_no_field_that_can_express_a_position() -> None:
    """Prices are now allowed; everything that turns one into a position is not.

    The amendment was scoped deliberately: an entry, a stop and targets answer
    "where", which is what the operator asked to see. Size, leverage and order
    type answer "how much" and "how", which nothing on this surface may.
    """
    forbidden = {"size", "quantity", "notional", "leverage", "order_type", "side", "margin"}
    for schema in (squeeze_json_schema(), squeeze_batch_json_schema()):
        assert forbidden.isdisjoint(schema["properties"])


@pytest.mark.unit
def test_level_fields_default_to_no_view() -> None:
    """A backend that omits them shows an empty column, never a fabricated one."""
    analysis = SqueezeAnalysis.model_validate(_payload())
    assert analysis.suggested_entry_price == 0.0
    assert analysis.suggested_stop_price == 0.0
    assert analysis.suggested_target_prices == []


@pytest.mark.unit
def test_negative_prices_are_refused() -> None:
    with pytest.raises(ValidationError):
        SqueezeAnalysis.model_validate(_payload(suggested_entry_price=-1.0))


@pytest.mark.unit
def test_short_squeeze_levels_must_point_up() -> None:
    """The stop below and the targets above — the other way round is not a
    weaker read, it is a wrong one, and it is dropped."""
    assert coherent_levels(entry=100.0, stop=95.0, targets=[110.0, 118.0], direction="short", last_close=100.0)
    assert not coherent_levels(entry=100.0, stop=105.0, targets=[110.0], direction="short", last_close=100.0)
    assert not coherent_levels(entry=100.0, stop=95.0, targets=[90.0], direction="short", last_close=100.0)


@pytest.mark.unit
def test_long_flush_levels_must_point_down() -> None:
    assert coherent_levels(entry=100.0, stop=105.0, targets=[90.0], direction="long", last_close=100.0)
    assert not coherent_levels(entry=100.0, stop=95.0, targets=[90.0], direction="long", last_close=100.0)


@pytest.mark.unit
def test_a_level_far_from_the_live_price_is_a_decimal_slip() -> None:
    """A 10x entry beside a live price destroys the column's credibility, and
    small models produce one often enough to guard for."""
    assert not coherent_levels(entry=1000.0, stop=950.0, targets=[1100.0], direction="short", last_close=100.0)


@pytest.mark.unit
def test_an_empty_level_set_is_not_coherent() -> None:
    """ "No view" is a real answer; it just is not a level set."""
    assert not coherent_levels(entry=0.0, stop=0.0, targets=[], direction="short", last_close=100.0)
    assert not coherent_levels(entry=100.0, stop=95.0, targets=[], direction="short", last_close=100.0)


@pytest.mark.unit
def test_extra_fields_are_refused() -> None:
    with pytest.raises(ValidationError):
        SqueezeAnalysis.model_validate(_payload(position_size=3.0))


@pytest.mark.unit
def test_disclaimer_defaults_to_the_fixed_text() -> None:
    assert SqueezeAnalysis.model_validate(_payload()).disclaimer == RESEARCH_DISCLAIMER


@pytest.mark.unit
def test_batch_candidate_carries_its_own_tape_verdict_and_numbers() -> None:
    """The comparative read is where a spent move most easily wins a ranking it
    should not — so each candidate has to state its own status and number."""
    candidate = SqueezeRankedCandidate.model_validate(
        {
            "symbol": "BTC-USDT",
            "rank": 1,
            "pressure": "elevated",
            "move_status": "underway",
            "assessed_probability_pct": 31.0,
            "assessed_move_low_pct": 4.0,
            "assessed_move_high_pct": 9.0,
            "rationale": "Most of the confluence, and the move has only just started.",
        }
    )
    assert candidate.move_status == "underway"
    assert candidate.assessed_probability_pct == 31.0
