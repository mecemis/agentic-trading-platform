"""Unit tests for the pure calibration math."""

from __future__ import annotations

import pytest
from llm_research_svc.calibration import (
    adverse_move_occurred,
    aggregate_brier,
    brier_score,
    realized_drawdown,
)


def test_adverse_move_threshold():
    assert adverse_move_occurred(ref_price=100, low_over_horizon=94, threshold_pct=0.05) is True
    assert adverse_move_occurred(ref_price=100, low_over_horizon=96, threshold_pct=0.05) is False
    assert adverse_move_occurred(ref_price=0, low_over_horizon=1, threshold_pct=0.05) is False


def test_realized_drawdown():
    assert realized_drawdown(ref_price=100, low_over_horizon=90) == pytest.approx(-0.1)
    assert realized_drawdown(ref_price=0, low_over_horizon=1) == 0.0


def test_brier_score():
    # Confident (0.8) and adverse actually happened -> small error.
    assert brier_score(0.8, adverse=True) == pytest.approx(0.04)
    # Confident but nothing happened -> large error.
    assert brier_score(0.8, adverse=False) == pytest.approx(0.64)


def test_aggregate_brier():
    assert aggregate_brier([]) is None
    assert aggregate_brier([(1.0, True), (0.0, False)]) == pytest.approx(0.0)
    assert aggregate_brier([(0.5, True), (0.5, False)]) == pytest.approx(0.25)
