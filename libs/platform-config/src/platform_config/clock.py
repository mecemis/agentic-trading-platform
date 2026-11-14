"""Clock abstraction for the crypto trading platform.

CRITICAL Phase 0 requirement: direct stdlib clock calls are BANNED in
service code. All time access must go through the Clock abstraction to
enable deterministic testing via SimulationClock and real-time operation
via WallClock.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Protocol, runtime_checkable


@runtime_checkable
class Clock(Protocol):
    """Protocol for time access across the platform.

    Every service must obtain the current time via ``get_clock().now()``
    instead of calling the stdlib clock directly.  This enables
    deterministic replay, backtesting, and simulation.
    """

    def now(self) -> datetime:
        """Return the current time in UTC."""
        ...

    def timestamp(self) -> float:
        """Return the current time as a POSIX timestamp."""
        ...

    async def sleep(self, seconds: float) -> None:
        """Sleep for *seconds*.

        In wall-clock mode this delegates to ``asyncio.sleep``.
        In simulation mode the clock simply advances.
        """
        ...


class WallClock:
    """Real wall-clock implementation backed by the system clock."""

    __slots__ = ()

    def now(self) -> datetime:
        """Return the current UTC datetime."""
        return datetime.now(UTC)  # clock-ban-allow: this IS the clock

    def timestamp(self) -> float:
        """Return the current UTC timestamp as a Unix float."""
        return datetime.now(UTC).timestamp()  # clock-ban-allow: this IS the clock

    async def sleep(self, seconds: float) -> None:
        """Delegate to :func:`asyncio.sleep`."""
        await asyncio.sleep(seconds)


class SimulationClock:
    """Deterministic clock for backtesting and simulation.

    The simulated time only advances when explicitly told to via
    :meth:`advance` or :meth:`set_time`.
    """

    __slots__ = ("_current_time",)

    def __init__(self, start_time: datetime) -> None:
        if start_time.tzinfo is None:
            start_time = start_time.replace(tzinfo=UTC)
        self._current_time = start_time

    def now(self) -> datetime:
        """Return the current simulated time."""
        return self._current_time

    def timestamp(self) -> float:
        """Return the simulated time as a POSIX timestamp."""
        return self._current_time.timestamp()

    async def sleep(self, seconds: float) -> None:
        """Advance the simulated clock by *seconds* (no actual waiting)."""
        self._current_time = self._current_time + timedelta(seconds=seconds)

    def advance(self, delta: timedelta) -> None:
        """Advance the simulated clock by *delta*."""
        self._current_time = self._current_time + delta

    def set_time(self, t: datetime) -> None:
        """Set the simulated clock to an absolute time *t*."""
        if t.tzinfo is None:
            t = t.replace(tzinfo=UTC)
        self._current_time = t


# ---------------------------------------------------------------------------
# Module-level singleton
# ---------------------------------------------------------------------------

_clock: Clock = WallClock()


def get_clock() -> Clock:
    """Return the current platform clock instance."""
    return _clock


def set_clock(clock: Clock) -> None:
    """Replace the platform clock singleton.

    This is typically called once at application startup or in test setup.
    """
    global _clock  # noqa: PLW0603
    _clock = clock
