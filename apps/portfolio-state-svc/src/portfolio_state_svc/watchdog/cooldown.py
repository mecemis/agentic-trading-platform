"""Per-position cooldown between watchdog close publications.

A published close is in flight until the position update comes back. Without a
cooldown the watchdog re-publishes it every tick, and when the execution
service is down those duplicates pile up on its durable consumer — 2026-11-23
found ~105k of them. Process-local by design: a restart forgets the cooldowns,
which costs at most one extra close per breached position.
"""

from __future__ import annotations

from datetime import datetime, timedelta

#: (environment, venue, symbol, strategy_id) — the watchdog's position key.
PositionKey = tuple[str, str, str, str]


class CloseCooldown:
    """Remembers when a close was last published for each position."""

    def __init__(self) -> None:
        self._published_at: dict[PositionKey, datetime] = {}

    def __len__(self) -> int:
        return len(self._published_at)

    def record(self, key: PositionKey, *, at: datetime) -> None:
        self._published_at[key] = at

    def is_cooling(self, key: PositionKey, *, now: datetime, cooldown_seconds: int) -> bool:
        """True while a close for ``key`` was published less than the cooldown ago.

        Also drops every expired entry, so positions that closed (or were never
        seen again) do not accumulate for the life of the process.
        """
        window = timedelta(seconds=cooldown_seconds)
        self._published_at = {k: t for k, t in self._published_at.items() if now - t < window}
        return key in self._published_at
