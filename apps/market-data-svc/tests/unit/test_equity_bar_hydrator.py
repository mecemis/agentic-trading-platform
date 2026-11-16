"""Unit tests for equity-squeeze bar hydration.

One rule carries this file: Alpaca's free plan serves SIP history EXCEPT the
most recent 15 minutes, and it refuses the whole request with 403 — not a
truncated response — when the window reaches into that period. A hydrator that
asks for "up to now" therefore fetches NOTHING, for every symbol, forever, while
logging a per-symbol warning that looks like a transient network problem. That
is exactly how it shipped, and how it stayed empty on the live node.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from market_data_svc.equity_short.bars import EquityBarHydrator

_NOW = datetime(2026, 8, 17, 15, 0, tzinfo=UTC)


class _CapturingClient:
    """Records the request windows instead of calling Alpaca."""

    def __init__(self) -> None:
        self.windows: list[tuple[int, int]] = []

    async def __aenter__(self) -> _CapturingClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None


@pytest.fixture
def hydrator() -> EquityBarHydrator:
    async def universe() -> list[str]:
        return ["GTY"]

    return EquityBarHydrator(
        api_key_id="k",
        api_secret_key="s",
        universe_source=universe,
        history_days=900,
        sip_delay_minutes=16.0,
    )


@pytest.mark.unit
@pytest.mark.asyncio
async def test_the_request_window_stops_at_the_delayed_edge(monkeypatch, hydrator) -> None:
    """A window ending at `now` is refused outright by the free SIP plan, so the
    hydrator would fetch nothing at all rather than fetch slightly less."""
    from market_data_svc.equity_short import bars

    captured: dict[str, Any] = {}

    async def fake_fetch(client, *, symbol, interval, start_ms, end_ms, feed, adjustment):
        captured["start_ms"] = start_ms
        captured["end_ms"] = end_ms
        return []

    monkeypatch.setattr(bars, "fetch_chunk_alpaca", fake_fetch)
    monkeypatch.setattr(bars, "_load_latest_open_times_from_db", _empty_cursors)
    monkeypatch.setattr(bars.httpx, "AsyncClient", lambda **_: _CapturingClient())
    monkeypatch.setattr(bars, "get_clock", lambda: _FrozenClock())

    await hydrator.run_once()

    edge = _NOW - timedelta(minutes=16)
    assert captured["end_ms"] == int(edge.timestamp() * 1000)
    # …and the history window is measured back from that same edge.
    assert captured["start_ms"] == int((edge - timedelta(days=900)).timestamp() * 1000)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_a_symbol_already_current_to_the_edge_is_not_requested(monkeypatch, hydrator) -> None:
    """Otherwise every cycle re-requests a window that ends before it starts."""
    from market_data_svc.equity_short import bars

    calls = {"n": 0}

    async def fake_fetch(client, **kwargs):
        calls["n"] += 1
        return []

    async def current_cursor(exchange: str, interval: str) -> dict[str, datetime]:
        return {"GTY": _NOW}

    monkeypatch.setattr(bars, "fetch_chunk_alpaca", fake_fetch)
    monkeypatch.setattr(bars, "_load_latest_open_times_from_db", current_cursor)
    monkeypatch.setattr(bars.httpx, "AsyncClient", lambda **_: _CapturingClient())
    monkeypatch.setattr(bars, "get_clock", lambda: _FrozenClock())

    await hydrator.run_once()
    assert calls["n"] == 0


@pytest.mark.unit
@pytest.mark.asyncio
async def test_an_empty_universe_is_a_skip_not_a_crash(monkeypatch) -> None:
    async def nobody() -> list[str]:
        return []

    hydrator = EquityBarHydrator(api_key_id="k", api_secret_key="s", universe_source=nobody)
    assert await hydrator.run_once() == {"symbols": 0, "inserted": 0}


class _FrozenClock:
    def now(self) -> datetime:
        return _NOW


async def _empty_cursors(exchange: str, interval: str) -> dict[str, datetime]:
    return {}


# --- the scorer's dependency on the hydrator --------------------------------


async def _immediate_universe(source, *, worker: str, **_: object) -> list[str]:
    return ["GTY"]


def _scorer(**kwargs):
    from market_data_svc.squeeze.equity_scorer import EquitySqueezeScorer

    async def universe() -> list[str]:
        return ["GTY"]

    return EquitySqueezeScorer(universe_source=universe, **kwargs)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_the_scorer_waits_for_the_first_hydration_cycle() -> None:
    """Hydrating 100 symbols takes minutes. A sweep that runs first scores
    nothing — every symbol skipped for insufficient history — and then waits a
    full interval, which is how the equity tab stayed empty after two deploys."""
    ready = asyncio.Event()
    scorer = _scorer(bars_ready=ready, bars_ready_timeout_s=5.0)

    waiter = asyncio.create_task(scorer._await_bars())
    await asyncio.sleep(0.01)
    assert not waiter.done()  # still held

    ready.set()
    await asyncio.wait_for(waiter, timeout=1.0)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_the_scorer_proceeds_when_no_hydrator_exists() -> None:
    """Without Alpaca keys there is no hydrator and no signal. Waiting for one
    would stop the scan from ever reporting the missing history."""
    await asyncio.wait_for(_scorer(bars_ready=None)._await_bars(), timeout=0.5)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_a_wedged_hydrator_delays_the_sweep_rather_than_cancelling_it() -> None:
    scorer = _scorer(bars_ready=asyncio.Event(), bars_ready_timeout_s=0.02)
    await asyncio.wait_for(scorer._await_bars(), timeout=1.0)  # returns, does not hang


@pytest.mark.unit
@pytest.mark.asyncio
async def test_a_failed_hydration_cycle_still_releases_the_scorer(monkeypatch, hydrator) -> None:
    """Otherwise a feed outage holds the first sweep for the whole timeout."""
    from market_data_svc.equity_short import bars

    async def boom() -> dict[str, int]:
        raise RuntimeError("alpaca down")

    monkeypatch.setattr(hydrator, "run_once", boom)
    monkeypatch.setattr(bars, "wait_for_universe", _immediate_universe)
    hydrator._running = True
    task = asyncio.create_task(hydrator._loop())
    try:
        await asyncio.wait_for(hydrator.first_cycle_complete.wait(), timeout=2.0)
    finally:
        hydrator._running = False
        task.cancel()
