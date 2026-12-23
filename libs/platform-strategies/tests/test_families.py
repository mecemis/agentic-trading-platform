"""Family templates: what a user may set when creating a strategy, and the checks on it."""

from __future__ import annotations

import inspect

import pytest
from platform_strategies.evaluators import EVALUATOR_REGISTRY
from platform_strategies.families import (
    FAMILY_TEMPLATES,
    STRATEGY_INTERVALS,
    get_template,
    parameter_bounds,
    validate_parameters,
)

pytestmark = pytest.mark.unit


def test_every_template_family_has_an_evaluator() -> None:
    assert FAMILY_TEMPLATES
    for family in FAMILY_TEMPLATES:
        assert family in EVALUATOR_REGISTRY, family


def test_every_template_parameter_is_read_by_its_evaluator() -> None:
    """A knob the evaluator never reads would be silently ignored."""
    for family, template in FAMILY_TEMPLATES.items():
        source = inspect.getsource(EVALUATOR_REGISTRY[family])
        for spec in template.parameters:
            assert f'"{spec.name}"' in source, f"{family}: evaluator ignores {spec.name}"


def test_defaults_sit_inside_their_bounds() -> None:
    for template in FAMILY_TEMPLATES.values():
        for spec in template.parameters:
            assert spec.minimum <= spec.default <= spec.maximum, f"{template.family}.{spec.name}"
            assert spec.step > 0


def test_template_defaults_pass_validation() -> None:
    for family, template in FAMILY_TEMPLATES.items():
        if template.described:
            continue  # a described family has no defaults; its rules come from a draft
        assert validate_parameters(family, template.defaults()) == []


def test_unknown_family_has_no_template() -> None:
    assert get_template("pairs_trading") is None
    assert validate_parameters("pairs_trading", {}) == ["family: no template for 'pairs_trading'"]


def test_out_of_bounds_value_is_reported_by_name() -> None:
    params = {**FAMILY_TEMPLATES["momentum"].defaults(), "rsi_upper": 99}
    errors = validate_parameters("momentum", params)
    assert len(errors) == 1
    assert errors[0].startswith("rsi_upper:")


def test_missing_unknown_and_non_numeric_parameters_are_reported() -> None:
    params = {**FAMILY_TEMPLATES["momentum"].defaults(), "surprise": 1, "rsi_lower": "low"}
    del params["atr_multiplier"]
    errors = validate_parameters("momentum", params)
    fields = sorted(e.split(":")[0] for e in errors)
    assert fields == ["atr_multiplier", "rsi_lower", "surprise"]


def test_booleans_are_not_numbers() -> None:
    params = {**FAMILY_TEMPLATES["tsmom"].defaults(), "lookback_bars": True}
    assert [e.split(":")[0] for e in validate_parameters("tsmom", params)] == ["lookback_bars"]


def test_integer_parameters_refuse_fractions() -> None:
    params = {**FAMILY_TEMPLATES["tsmom"].defaults(), "lookback_bars": 100.5}
    assert [e.split(":")[0] for e in validate_parameters("tsmom", params)] == ["lookback_bars"]


def test_parameter_bounds_use_the_registry_shape() -> None:
    bounds = parameter_bounds("momentum")
    assert bounds["rsi_upper"] == {"min": 55, "max": 80, "step": 5, "default": 70}


def test_template_view_is_json_ready() -> None:
    view = FAMILY_TEMPLATES["breakout"].as_dict()
    assert view["family"] == "breakout"
    assert view["parameters"][0].keys() >= {"name", "min", "max", "step", "default", "integer", "description"}
    assert "1h" in STRATEGY_INTERVALS
