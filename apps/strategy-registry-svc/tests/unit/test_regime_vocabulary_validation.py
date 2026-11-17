"""Regime-vocabulary validation on StrategyCreate / StrategyUpdate.

Origin: 2026-07-02 signal-chain diagnosis — 10/13 live strategies were
silently unreachable because their regime_compatibility was empty or held a
label the classifier never emits ("normal" is a VOL-regime label). These
tests pin the guardrail that stops that class of seeding bug at the API.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError
from strategy_registry_svc.schemas import (
    CLASSIFIER_REGIME_VOCABULARY,
    StrategyCreate,
    StrategyUpdate,
)


def _create_kwargs(**overrides):
    base = {
        "strategy_id": "test-strat-v1",
        "name": "Test Strategy",
        "family": "momentum",
        "symbols": ["BTC-USDT"],
    }
    base.update(overrides)
    return base


@pytest.mark.unit
class TestRegimeVocabularyValidation:
    def test_create_accepts_all_classifier_labels(self) -> None:
        s = StrategyCreate(**_create_kwargs(regime_compatibility=sorted(CLASSIFIER_REGIME_VOCABULARY)))
        assert set(s.regime_compatibility) == CLASSIFIER_REGIME_VOCABULARY

    def test_create_rejects_vol_regime_label_normal(self) -> None:
        # The exact bug that made funding-arb-sol-v2-noarb unreachable.
        with pytest.raises(ValidationError, match="normal"):
            StrategyCreate(**_create_kwargs(regime_compatibility=["normal"]))

    def test_create_rejects_unknown_label_among_valid_ones(self) -> None:
        with pytest.raises(ValidationError, match="sideways"):
            StrategyCreate(**_create_kwargs(regime_compatibility=["trending_up", "sideways"]))

    def test_create_allows_empty_list(self) -> None:
        # Empty stays legal at the schema level (inactive drafts) — the
        # service logs a WARNING instead. See service.create_strategy.
        s = StrategyCreate(**_create_kwargs(regime_compatibility=[]))
        assert s.regime_compatibility == []

    def test_update_rejects_unknown_label(self) -> None:
        with pytest.raises(ValidationError, match="high_volatility"):
            StrategyUpdate(regime_compatibility=["high_volatility"])

    def test_update_none_passthrough(self) -> None:
        assert StrategyUpdate(regime_compatibility=None).regime_compatibility is None

    def test_update_accepts_valid_labels(self) -> None:
        u = StrategyUpdate(regime_compatibility=["ranging", "neutral"])
        assert u.regime_compatibility == ["ranging", "neutral"]
