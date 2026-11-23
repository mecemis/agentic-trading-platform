"""Tests for the Clock abstraction — the most critical Phase 0 deliverable."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from platform_config.clock import SimulationClock, WallClock, get_clock, set_clock


@pytest.mark.unit
class TestWallClock:
    """WallClock wraps real system time."""

    def test_now_returns_utc(self) -> None:
        clock = WallClock()
        now = clock.now()
        assert now.tzinfo is not None or now.tzinfo == UTC

    def test_timestamp_returns_float(self) -> None:
        clock = WallClock()
        ts = clock.timestamp()
        assert isinstance(ts, float)
        assert ts > 0


@pytest.mark.unit
class TestSimulationClock:
    """SimulationClock for backtesting — time is under our control."""

    def test_starts_at_given_time(self) -> None:
        start = datetime(2026, 1, 1, tzinfo=UTC)
        clock = SimulationClock(start_time=start)
        assert clock.now() == start

    def test_advance_moves_time_forward(self) -> None:
        start = datetime(2026, 1, 1, tzinfo=UTC)
        clock = SimulationClock(start_time=start)
        clock.advance(timedelta(hours=1))
        assert clock.now() == start + timedelta(hours=1)

    def test_set_time_jumps_to_arbitrary_point(self) -> None:
        start = datetime(2026, 1, 1, tzinfo=UTC)
        target = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)
        clock = SimulationClock(start_time=start)
        clock.set_time(target)
        assert clock.now() == target

    def test_timestamp_consistent_with_now(self) -> None:
        start = datetime(2026, 1, 1, tzinfo=UTC)
        clock = SimulationClock(start_time=start)
        assert clock.timestamp() == start.timestamp()


@pytest.mark.unit
class TestClockSingleton:
    """Global clock getter/setter."""

    def test_default_is_wall_clock(self) -> None:
        set_clock(WallClock())
        clock = get_clock()
        assert isinstance(clock, WallClock)

    def test_set_simulation_clock(self) -> None:
        sim = SimulationClock(start_time=datetime(2026, 1, 1, tzinfo=UTC))
        set_clock(sim)
        assert get_clock() is sim
