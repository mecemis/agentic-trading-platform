"""Past quarters: what was expected, what came, and what the stock did.

The source carries four quarters per company — consensus, actual and the date it
was reported. What it does NOT carry is the reaction, and the reaction is the
part that decides whether a beat is worth anything: a company can beat four
times running and fall on three of them, which says the expectation was already
in the price.

So the reaction is measured here, from bars this platform already stores, and
measured over a window that spans both possible sessions. The history does not
say whether a company reported before the open or after the close, and the
difference is not cosmetic — ROST moved -0.3% on its report date and +7.8%
across the span, NVDA +1.3% and -0.5%. A single-session measure would have
attributed half of all reactions to the wrong day and looked precise doing it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from statistics import median
from typing import Any

import httpx

from market_data_svc.equity_calendar.nasdaq import parse_money, parse_us_date
from platform_observability import get_logger

logger = get_logger(__name__)

#: A surprise inside this band is noise dressed as news: sub-cent rounding on a
#: dollar of EPS. Treated as in-line so "beats" means something.
IN_LINE_BAND_PCT = Decimal("0.5")


@dataclass(frozen=True, slots=True)
class EarningsResult:
    """One reported quarter."""

    symbol: str
    report_date: date
    fiscal_quarter_end: str | None = None
    actual_eps: Decimal | None = None
    consensus_eps: Decimal | None = None
    surprise_pct: Decimal | None = None
    move_session_pct: Decimal | None = None
    move_span_pct: Decimal | None = None

    @property
    def beat(self) -> bool | None:
        """True beat, False miss, None when it was in line or unknowable."""
        if self.surprise_pct is None:
            return None
        if abs(self.surprise_pct) <= IN_LINE_BAND_PCT:
            return None
        return self.surprise_pct > 0


@dataclass(frozen=True, slots=True)
class ReactionSummary:
    """What this company's last few reports have been worth."""

    symbol: str
    quarters: int
    beats: int
    misses: int
    in_line: int
    avg_surprise_pct: Decimal | None
    median_abs_move_pct: Decimal | None
    beat_and_fell: int
    direction_hits: int
    measured_moves: int
    last_report_date: date | None


def parse_surprise_rows(payload: dict[str, Any], *, symbol: str) -> list[EarningsResult]:
    """Surprise payload -> quarters. An unknown ticker answers ``data: null``."""
    data = payload.get("data") or {}
    table = data.get("earningsSurpriseTable") or {}
    results: list[EarningsResult] = []
    for row in table.get("rows") or []:
        report_date = parse_us_date(row.get("dateReported"))
        if report_date is None:
            # Without the date there is nothing to join a price move to, which
            # is the only reason this row is being stored.
            continue
        results.append(
            EarningsResult(
                symbol=symbol,
                report_date=report_date,
                fiscal_quarter_end=(str(row.get("fiscalQtrEnd")).strip() or None) if row.get("fiscalQtrEnd") else None,
                actual_eps=parse_money(row.get("eps")),
                consensus_eps=parse_money(row.get("consensusForecast")),
                surprise_pct=parse_money(row.get("percentageSurprise")),
            )
        )
    return results


def summarize(symbol: str, results: list[EarningsResult]) -> ReactionSummary:
    """Aggregate the quarters into the two numbers the agenda shows.

    Counts and moves are tallied separately on purpose: a quarter can have a
    surprise with no usable bars (a name younger than the window) or bars with
    no consensus. Mixing the denominators would make "3 of 4 beat" and "typical
    move" quietly describe different sets of quarters.
    """
    beats = misses = in_line = 0
    surprises: list[Decimal] = []
    moves: list[Decimal] = []
    beat_and_fell = 0
    direction_hits = 0

    for result in results:
        verdict = result.beat
        if verdict is True:
            beats += 1
        elif verdict is False:
            misses += 1
        elif result.surprise_pct is not None:
            in_line += 1
        if result.surprise_pct is not None:
            surprises.append(result.surprise_pct)

        move = result.move_span_pct
        if move is None:
            continue
        moves.append(abs(move))
        if verdict is True and move < 0:
            beat_and_fell += 1
        if verdict is not None and ((verdict and move > 0) or (not verdict and move < 0)):
            direction_hits += 1

    return ReactionSummary(
        symbol=symbol,
        quarters=len(results),
        beats=beats,
        misses=misses,
        in_line=in_line,
        avg_surprise_pct=(sum(surprises, Decimal(0)) / len(surprises)) if surprises else None,
        # Median, not mean: one gap-down quarter would otherwise define what
        # "typical" means for a name that is usually quiet.
        median_abs_move_pct=Decimal(str(median(moves))) if moves else None,
        beat_and_fell=beat_and_fell,
        direction_hits=direction_hits,
        measured_moves=len(moves),
        last_report_date=max((r.report_date for r in results), default=None),
    )


async def fetch_surprise(client: httpx.AsyncClient, *, symbol: str) -> list[EarningsResult]:
    resp = await client.get(f"/api/company/{symbol}/earnings-surprise")
    resp.raise_for_status()
    return parse_surprise_rows(resp.json(), symbol=symbol)
