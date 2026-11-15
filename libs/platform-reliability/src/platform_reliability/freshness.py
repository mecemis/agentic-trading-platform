"""Stale-data guard.

Used by consumers (risk engine, strategy agents) to refuse to act on
market data or features older than a declared staleness budget.
This implements the ``fail-closed on stale data`` invariant: if
market data has gone silent, we do not trade on the last-known price.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from platform_config import get_clock


class StaleDataError(Exception):
    """Raised when data is older than the configured budget."""

    def __init__(self, label: str, age_seconds: float, budget_seconds: float) -> None:
        super().__init__(f"Data {label!r} is stale: age={age_seconds:.2f}s > budget={budget_seconds:.2f}s")
        self.label = label
        self.age_seconds = age_seconds
        self.budget_seconds = budget_seconds


@dataclass(frozen=True)
class FreshnessGuard:
    """Freshness budget for a particular data source."""

    label: str
    max_age_seconds: float

    def age_of(self, as_of: datetime) -> float:
        now = get_clock().now()
        # Normalise naive datetimes to UTC so we never silently compare
        # naive-vs-aware — a common source of subtle drift bugs.
        if as_of.tzinfo is None:
            as_of = as_of.replace(tzinfo=UTC)
        if now.tzinfo is None:
            now = now.replace(tzinfo=UTC)
        return (now - as_of).total_seconds()

    def is_fresh(self, as_of: datetime) -> bool:
        return self.age_of(as_of) <= self.max_age_seconds

    def check(self, as_of: datetime) -> None:
        age = self.age_of(as_of)
        if age > self.max_age_seconds:
            raise StaleDataError(self.label, age, self.max_age_seconds)
