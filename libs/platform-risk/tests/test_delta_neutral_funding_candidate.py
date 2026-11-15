"""Tests for ``build_funding_candidate`` — sleeve component 4's pure core.

Turns a symbol's recent per-8h funding rates + current prices into a gated
``FundingCandidate`` (trailing annualised funding = the mean rate annualised). Pure: the
DB read that supplies the rates lives in the service layer. Returns ``None`` for symbols
with too little funding history or a bad price so the planner simply skips them.
"""

from __future__ import annotations

import pytest

from platform_risk import FUNDING_PERIODS_PER_YEAR, FundingCandidate, build_funding_candidate

pytestmark = pytest.mark.unit


def test_annualises_the_mean_rate() -> None:
    cand = build_funding_candidate(
        symbol="BTC-USDT",
        recent_funding_rates=[0.0001, 0.0002, 0.0003],  # mean 0.0002 per 8h
        spot_price=65000.0,
        perp_price=65000.0,
    )
    assert cand == FundingCandidate(
        symbol="BTC-USDT",
        annualised_funding=pytest.approx(0.0002 * FUNDING_PERIODS_PER_YEAR),
        spot_price=65000.0,
        perp_price=65000.0,
    )


def test_none_when_no_observations() -> None:
    assert (
        build_funding_candidate(symbol="BTC-USDT", recent_funding_rates=[], spot_price=65000.0, perp_price=65000.0)
        is None
    )


def test_respects_min_observations() -> None:
    # only 1 sample but 3 required → too little history to trust → skip
    assert (
        build_funding_candidate(
            symbol="BTC-USDT",
            recent_funding_rates=[0.0001],
            spot_price=65000.0,
            perp_price=65000.0,
            min_observations=3,
        )
        is None
    )


def test_none_when_price_nonpositive() -> None:
    assert (
        build_funding_candidate(symbol="BTC-USDT", recent_funding_rates=[0.0001], spot_price=0.0, perp_price=65000.0)
        is None
    )
    assert (
        build_funding_candidate(symbol="BTC-USDT", recent_funding_rates=[0.0001], spot_price=65000.0, perp_price=-1.0)
        is None
    )


def test_negative_funding_passes_through_for_the_gate_to_reject() -> None:
    """A negative-carry symbol still produces a candidate (negative annualised funding);
    the funding gate, not this builder, decides to skip it."""
    cand = build_funding_candidate(
        symbol="SOL-USDT", recent_funding_rates=[-0.0001, -0.0002], spot_price=150.0, perp_price=150.0
    )
    assert cand is not None
    assert cand.annualised_funding < 0
