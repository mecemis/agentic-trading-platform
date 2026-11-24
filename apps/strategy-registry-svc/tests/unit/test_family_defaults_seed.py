"""Family-defaults seed: one row per evaluator family plus a fallback."""

import pytest
from platform_strategies.evaluators import EVALUATOR_REGISTRY
from strategy_registry_svc.family_defaults_seed import FAMILY_DEFAULTS, GLOBAL_DEFAULT

pytestmark = pytest.mark.unit


def test_every_evaluator_family_has_defaults():
    assert {d["family"] for d in FAMILY_DEFAULTS} == set(EVALUATOR_REGISTRY)


def test_each_family_has_required_fields():
    required = {"family", "exit_method", "leverage_class_mod", "time_stop_bars"}
    for d in FAMILY_DEFAULTS:
        missing = required - d.keys()
        assert not missing, f"family {d['family']} missing {missing}"


def test_trailing_exits_declare_a_multiplier():
    for d in FAMILY_DEFAULTS:
        if "trail" in d["exit_method"]:
            assert d["trail_atr_mult"] is not None, d["family"]


def test_global_default_is_conservative():
    assert GLOBAL_DEFAULT["exit_method"] == "fixed_sl_tp"
    assert GLOBAL_DEFAULT["trail_atr_mult"] is None
    assert GLOBAL_DEFAULT["leverage_class_mod"] <= min(d["leverage_class_mod"] for d in FAMILY_DEFAULTS)
