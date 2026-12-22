"""Seed catalog: small, textbook, and consistent with its own bounds."""

from __future__ import annotations

import datetime as _dt

import pytest
from platform_strategies.evaluators import EVALUATOR_REGISTRY
from strategy_registry_svc.seed import _build_seed_strategies

from platform_models.enums import PromotionStage

pytestmark = pytest.mark.unit


@pytest.fixture
def seeds() -> list[dict]:
    return _build_seed_strategies(_dt.datetime(2026, 1, 1, tzinfo=_dt.UTC))


def test_seed_ids_are_unique_examples(seeds: list[dict]) -> None:
    ids = [s["strategy_id"] for s in seeds]
    assert len(ids) == len(set(ids))
    assert all(i.startswith("example-") for i in ids)


def test_every_seed_family_has_an_evaluator(seeds: list[dict]) -> None:
    for s in seeds:
        assert s["family"] in EVALUATOR_REGISTRY, s["strategy_id"]


def test_seeds_start_at_the_beginning_of_the_lifecycle(seeds: list[dict]) -> None:
    """Nothing is pre-approved: promotion goes through the gates and a human."""
    assert {s["current_stage"] for s in seeds} == {PromotionStage.PROPOSED}


def test_parameters_are_the_declared_bound_defaults(seeds: list[dict]) -> None:
    for s in seeds:
        assert s["parameters"].keys() == s["parameter_bounds"].keys()
        for key, b in s["parameter_bounds"].items():
            assert b["min"] <= b["default"] <= b["max"], f"{s['strategy_id']}.{key}"
            assert s["parameters"][key] == b["default"]


def test_seed_parameters_are_read_by_the_evaluator(seeds: list[dict]) -> None:
    """A seeded knob the evaluator never reads would be silently ignored."""
    import inspect

    for s in seeds:
        source = inspect.getsource(EVALUATOR_REGISTRY[s["family"]])
        for key in s["parameters"]:
            assert f'"{key}"' in source, f"{s['strategy_id']}: evaluator ignores {key}"


def test_seed_bounds_come_from_the_family_templates(seeds: list[dict]) -> None:
    """The dashboard form and the seed offer the same knobs and bounds."""
    from platform_strategies.families import FAMILY_TEMPLATES, parameter_bounds

    for s in seeds:
        assert s["family"] in FAMILY_TEMPLATES, s["strategy_id"]
        assert s["parameter_bounds"] == parameter_bounds(s["family"]), s["strategy_id"]
        assert s["regime_compatibility"] == list(FAMILY_TEMPLATES[s["family"]].regimes)
