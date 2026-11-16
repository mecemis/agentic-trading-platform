"""Unit tests for the sweep's startup ordering.

The defect these pin cost the ranked table 93% of its coverage for an hour
after every restart: the scorer and the derivatives ingester start together,
the ingester takes tens of seconds to resolve ~120 symbols, and the scorer
swept immediately against the 8-symbol core — then slept for an hour.
"""

from __future__ import annotations

import pytest
from market_data_svc.derivatives_data_ingester import DerivativesDataIngester
from market_data_svc.squeeze.scorer import SqueezeScorer


@pytest.mark.unit
def test_ingester_is_not_ready_until_the_universe_resolves() -> None:
    ingester = DerivativesDataIngester(symbols=["BTC-USDT"], universe_enabled=True)
    assert ingester.universe_ready is False
    ingester._last_universe_refresh = 1.0
    assert ingester.universe_ready is True


@pytest.mark.unit
def test_ingester_is_immediately_ready_when_the_universe_is_disabled() -> None:
    """With no wide universe there is nothing to wait for."""
    ingester = DerivativesDataIngester(symbols=["BTC-USDT"], universe_enabled=False)
    assert ingester.universe_ready is True


@pytest.mark.unit
async def test_first_sweep_waits_for_the_universe() -> None:
    ready = {"value": False}
    polls = {"count": 0}

    def _ready() -> bool:
        polls["count"] += 1
        # Becomes ready on the third check, as a slow first poll would.
        if polls["count"] >= 3:
            ready["value"] = True
        return ready["value"]

    scorer = SqueezeScorer(
        symbol_source=lambda: ["BTC-USDT"],
        universe_ready=_ready,
        startup_grace_s=60.0,
        readiness_poll_s=0.0,
    )
    scorer._running = True
    await scorer._await_universe()
    assert ready["value"] is True
    assert polls["count"] == 3


@pytest.mark.unit
async def test_waiting_is_bounded_so_an_outage_delays_rather_than_cancels() -> None:
    """A core-only scan beats no scan at all."""
    scorer = SqueezeScorer(
        symbol_source=lambda: ["BTC-USDT"],
        universe_ready=lambda: False,
        startup_grace_s=0.2,
        readiness_poll_s=0.1,
    )
    scorer._running = True
    await scorer._await_universe()  # must return, not hang


@pytest.mark.unit
async def test_no_readiness_callable_means_no_wait() -> None:
    scorer = SqueezeScorer(symbol_source=lambda: ["BTC-USDT"], startup_grace_s=999.0)
    scorer._running = True
    await scorer._await_universe()
