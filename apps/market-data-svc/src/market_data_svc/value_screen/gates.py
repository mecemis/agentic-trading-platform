"""What keeps a company out of the ranking, and why it is stored.

A composite score is a weighted average, which means a company can be admitted
to the cheap decile by being spectacular on one measure while failing on
something that should have disqualified it outright. Gates are the things
averaging must not be allowed to smooth over.

Every refusal is recorded by name. "Why isn't X on the list" is the question a
screen gets asked most, and an answer that requires re-running the pipeline is
not an answer.

The liquidity gate differs by market for a reason that is not a preference.
``bist_daily.hacim`` is zero in all 667,909 stored rows — İş Yatırım's history
endpoint simply does not carry turnover — so BIST liquidity is measured by the
value of the free float, which is a size proxy rather than a turnover one. Using
the zero would have refused the entire market, which is exactly the shape of
mistake a ``COALESCE(volume, 0)`` makes.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

#: Minimum tradable size. Below these a position cannot be built or unwound at
#: anything like the screen's prices, so the ranking would be advice nobody can
#: act on.
MIN_FREE_FLOAT_TRY = 250_000_000.0
MIN_DOLLAR_VOLUME_USD = 1_000_000.0
MIN_MARKET_CAP_USD = 100_000_000.0

#: Piotroski below this is a company failing on most of the nine checks at once.
MIN_F_SCORE = 3

#: The safety block's bottom decile inside its cohort. Expressed as a z-score
#: rather than a percentile so it is comparable across cohorts of different size.
MIN_SAFETY_Z = -1.28


@dataclass(frozen=True)
class GateResult:
    """Whether a company is rankable, and every reason it might not be."""

    passed: bool
    failures: tuple[str, ...]

    @property
    def reason(self) -> str | None:
        return ",".join(self.failures) if self.failures else None


def evaluate(
    figures: Mapping[str, Any],
    *,
    market: str,
    market_cap: float | None,
    free_float_value: float | None,
    dollar_volume: float | None,
    safety_z: float | None,
) -> GateResult:
    """Every gate, evaluated together.

    All failures are collected rather than short-circuiting on the first: an
    operator asking why a company is missing wants the whole answer, and a
    company failing three gates is a different situation from one failing a
    single marginal check.
    """
    failures: list[str] = []

    if market == "bist":
        # See the module docstring: turnover is not available in this market.
        if free_float_value is None or free_float_value < MIN_FREE_FLOAT_TRY:
            failures.append("liquidity")
    else:
        if dollar_volume is None or dollar_volume < MIN_DOLLAR_VOLUME_USD:
            failures.append("liquidity")
        if market_cap is None or market_cap < MIN_MARKET_CAP_USD:
            failures.append("size")

    equity = figures.get("equity")
    if equity is None:
        failures.append("no_equity")
    elif float(equity) <= 0:
        # Negative book value is not a cheap company; every book-based measure
        # inverts its meaning there.
        failures.append("negative_equity")

    f_score = figures.get("f_score")
    if f_score is not None and int(f_score) < MIN_F_SCORE:
        failures.append("f_score")

    if safety_z is not None and safety_z < MIN_SAFETY_Z:
        failures.append("safety")

    return GateResult(passed=not failures, failures=tuple(failures))
