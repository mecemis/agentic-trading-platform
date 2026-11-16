"""Measuring whether the screen was right.

Definitions and assembly. The heavy aggregation — ranking a hundred and
seventy thousand outcomes and correlating them — belongs in Postgres and lives
in ``repository``; pulling those rows into Python took 53 seconds per market and
grew with the record, which would have hit the gateway's timeout within weeks.
What is left here is pure: the shapes, the horizons, and the arithmetic that
turns aggregates into a verdict.

**Excess return, never absolute.** A 12% gain in a market that rose 20% is a
failure. Every number here is measured against the index the company trades in.

**Spearman, not Pearson.** The claim being tested is that the composite ORDERS
companies correctly, not that it predicts the size of a move. Rank correlation
tests the claim that was made; a linear correlation would be dominated by a
handful of extreme returns and would answer a question nobody asked. The SQL
computes it as a Pearson correlation over AVERAGE ranks, which is the definition
of Spearman — ``rank()`` alone would be the minimum rank and would bias any tie.

**Deciles are formed on the day, not across the sample.** A company's decile is
its standing among the companies scored beside it. Pooling every date first
would put a name from a cheap market into the same bucket as one from an
expensive market and call the difference skill.

**A horizon that has not elapsed is excluded, never counted as zero.** "Not
knowable yet" and "went nowhere" are different facts, and mixing them
understates results early and improves them mysteriously as time passes.

**The sample size is reported twice, and the smaller number is the real one.**
Monthly rankings scored over a twelve-month horizon overlap eleven-twelfths of
the time, so thirty thousand outcomes are not thirty thousand pieces of
evidence: they are a couple of independent twelve-month periods, each observed
across the whole universe. ``independent_periods`` says how many, and a
correlation measured over two of them is a hint no matter how many rows sit
behind it. Reporting only the row count would make the weakest result on this
page look like the best-supported one.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

#: Trading sessions in the horizons the screen claims to work over. It is a
#: medium- and long-term screen, so there is deliberately no one-month bucket:
#: measuring it there would test something it does not claim.
HORIZONS: tuple[int, ...] = (63, 126, 252)

#: Deciles. Ten buckets need enough names to be meaningful in each.
DECILES = 10
MIN_FOR_DECILES = 50

#: Round-trip cost assumption for the H0 feasibility read, as a fraction.
#: Commission plus spread plus, on BIST, the exchange levy. Deliberately on the
#: pessimistic side: a screen that only works at optimistic costs does not work.
DEFAULT_ROUND_TRIP_COST = 0.004


@dataclass(frozen=True)
class DecileStat:
    """One decile's forward performance."""

    decile: int
    count: int
    mean_excess: float
    median_excess: float
    hit_rate: float


@dataclass(frozen=True)
class HorizonReport:
    """What one horizon says about the screen."""

    horizon_sessions: int
    scored: int
    #: Non-overlapping windows the evidence actually spans. See the module
    #: docstring: this, not ``scored``, is what the confidence rests on.
    independent_periods: float | None
    #: Rank correlation between composite and forward excess return. The H1 test.
    spearman_ic: float | None
    #: Top decile minus bottom decile, in excess return. The H1/H0 test.
    decile_spread: float | None
    #: The same spread after a round-trip cost at each rebalance. The H0 test.
    spread_after_costs: float | None
    #: Top decile's excess return against the index. The H2 test.
    top_decile_excess: float | None
    deciles: tuple[DecileStat, ...]
    #: Per-block rank correlation. The H3 test: a block whose IC is zero is
    #: carrying no weight it deserves.
    block_ic: dict[str, float | None]


def forward_return(entry: float, exit_price: float) -> float | None:
    """Simple return. ``None`` on a non-positive entry, which is not a price."""
    if entry is None or exit_price is None or entry <= 0:
        return None
    return exit_price / entry - 1.0


def excess_return(company: float | None, benchmark: float | None) -> float | None:
    """Return above the index.

    Arithmetic difference rather than a ratio of growth factors: over the
    horizons here the two agree to within rounding, and the difference is what
    every reader means by "beat the market by".
    """
    if company is None or benchmark is None:
        return None
    return company - benchmark


def assign_deciles(scores: Sequence[float]) -> list[int] | None:
    """Bucket 1..10 by score, best first. ``None`` when the cohort is too small.

    Refusing rather than producing five-name deciles: a decile of five is a
    sample, not a bucket, and the spread between two of them is noise with a
    confident label.
    """
    if len(scores) < MIN_FOR_DECILES:
        return None
    order = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)
    buckets = [0] * len(scores)
    for position, index in enumerate(order):
        # Integer division spreads the remainder across the first buckets, which
        # is what every decile implementation does and is immaterial at n>=50.
        buckets[index] = min(DECILES, position * DECILES // len(scores) + 1)
    return buckets


def independent_periods(*, run_dates: Sequence[object], horizon_sessions: int, step_sessions: int) -> float | None:
    """How many non-overlapping horizons the run dates actually span.

    ``len(run_dates) * step / horizon``. Thirty-one monthly runs scored over
    twelve months span about two and a half independent years, not thirty-one.
    """
    if not run_dates or horizon_sessions <= 0:
        return None
    span = len(run_dates) * step_sessions
    return span / horizon_sessions


def assemble(
    *,
    horizon_sessions: int,
    scored: int,
    composite_ic: float | None,
    block_ic: Mapping[str, float | None],
    deciles: Sequence[DecileStat],
    round_trip_cost: float = DEFAULT_ROUND_TRIP_COST,
    periods: float | None = None,
) -> HorizonReport:
    """Turn the aggregates Postgres computed into one horizon's verdict.

    The only arithmetic here is the spread and its cost, because that is the one
    step SQL should not own: what a round trip costs is a modelling assumption,
    not a property of the data.
    """
    top = next((d for d in deciles if d.decile == 1), None)
    bottom = next((d for d in deciles if d.decile == DECILES), None)
    spread = None if top is None or bottom is None else top.mean_excess - bottom.mean_excess
    # A long/short spread pays the cost on BOTH legs.
    after_costs = None if spread is None else spread - 2 * round_trip_cost

    return HorizonReport(
        horizon_sessions=horizon_sessions,
        scored=scored,
        independent_periods=periods,
        spearman_ic=composite_ic,
        decile_spread=spread,
        spread_after_costs=after_costs,
        top_decile_excess=None if top is None else top.mean_excess,
        deciles=tuple(deciles),
        block_ic=dict(block_ic),
    )
