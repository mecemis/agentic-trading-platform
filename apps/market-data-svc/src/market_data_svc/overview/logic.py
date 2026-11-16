"""Pure market-overview computations for the Market Pulse page.

DB-free and deterministic: the route layer supplies stored candle closes and
funding rows, these functions turn them into the page's gauges (breadth, movers,
realized volatility, funding sentiment). Kept separate from I/O so every index is
unit-testable without a database or the external Fear & Greed call.

All returns are plain percentages (e.g. 3.2 == +3.2%). Annualisations use simple
scaling, not compounding — a monitoring gauge, not a pricing model.
"""

from __future__ import annotations

import math

__all__ = [
    "FUNDING_PERIODS_PER_YEAR",
    "HOURLY_PERIODS_PER_YEAR",
    "aggregate_funding",
    "build_breadth",
    "build_movers",
    "funding_sentiment",
    "pct_change",
    "realized_vol_annualized_pct",
]

#: Binance USDT-M funding settles every 8h → 3×/day.
FUNDING_PERIODS_PER_YEAR = 3 * 365
#: Hourly bars → annualisation factor for realized volatility.
HOURLY_PERIODS_PER_YEAR = 24 * 365


def pct_change(old: float, new: float) -> float:
    """Percent change from ``old`` to ``new`` (0.0 if ``old`` is non-positive)."""
    if old <= 0.0:
        return 0.0
    return (new / old - 1.0) * 100.0


def realized_vol_annualized_pct(closes: list[float]) -> float:
    """Annualised realized volatility (%) from a series of hourly closes.

    Std of hourly log returns × √(hours per year) × 100. Needs ≥ 2 points;
    returns 0.0 otherwise.
    """
    rets: list[float] = []
    for prev, cur in zip(closes, closes[1:], strict=False):
        if prev > 0.0 and cur > 0.0:
            rets.append(math.log(cur / prev))
    n = len(rets)
    if n < 2:
        return 0.0
    mean = sum(rets) / n
    variance = sum((r - mean) ** 2 for r in rets) / (n - 1)
    return math.sqrt(variance) * math.sqrt(HOURLY_PERIODS_PER_YEAR) * 100.0


def build_breadth(returns_24h: dict[str, float]) -> dict[str, float | int]:
    """Share of the universe with a positive 24h return."""
    total = len(returns_24h)
    above = sum(1 for r in returns_24h.values() if r > 0.0)
    pct = (above / total * 100.0) if total > 0 else 0.0
    return {"above": above, "total": total, "pct": round(pct, 1)}


def build_movers(returns_24h: dict[str, float], *, top_n: int = 3) -> dict[str, list[dict[str, object]]]:
    """Top gainers and losers by 24h return."""
    ranked = sorted(returns_24h.items(), key=lambda kv: kv[1], reverse=True)
    gainers = [{"symbol": s, "pct": round(r, 2)} for s, r in ranked[:top_n] if r > 0.0]
    losers = [
        {"symbol": s, "pct": round(r, 2)}
        for s, r in sorted(returns_24h.items(), key=lambda kv: kv[1])[:top_n]
        if r < 0.0
    ]
    return {"gainers": gainers, "losers": losers}


def aggregate_funding(rows: list[tuple[str, float]]) -> dict[str, object]:
    """Aggregate the latest per-symbol funding rates into a sentiment gauge.

    ``rows`` = (symbol, funding_rate) where ``funding_rate`` is the raw 8h
    fraction (e.g. 6.3e-05). Reports each symbol's rate in bps and annualised %,
    plus the universe mean.
    """
    symbols: list[dict[str, object]] = []
    annualised: list[float] = []
    for symbol, rate in rows:
        ann = rate * FUNDING_PERIODS_PER_YEAR * 100.0
        annualised.append(ann)
        symbols.append({"symbol": symbol, "rate_bps": round(rate * 10_000.0, 3), "annualized_pct": round(ann, 2)})
    symbols.sort(key=lambda s: float(s["annualized_pct"]), reverse=True)  # type: ignore[arg-type]
    mean_ann = sum(annualised) / len(annualised) if annualised else 0.0
    return {
        "mean_annualized_pct": round(mean_ann, 2),
        "mean_bps": round(mean_ann / FUNDING_PERIODS_PER_YEAR * 100.0, 3),
        "sentiment": funding_sentiment(mean_ann),
        "symbols": symbols,
    }


def funding_sentiment(mean_annualized_pct: float) -> str:
    """Label the crowd's leverage tilt from mean annualised funding."""
    if mean_annualized_pct >= 30.0:
        return "very_greedy"  # crowded longs paying up
    if mean_annualized_pct >= 10.0:
        return "greedy"
    if mean_annualized_pct <= -10.0:
        return "fearful"  # crowded shorts / negative carry
    if mean_annualized_pct <= -1.0:
        return "cautious"
    return "neutral"


# ----------------------------------------------------------------------
# US-equity overview helpers (equities roadmap E2.5)
# ----------------------------------------------------------------------


def sma(values: list[float], period: int) -> float | None:
    """Simple moving average of the last ``period`` values (None if short)."""
    if len(values) < period:
        return None
    window = values[-period:]
    return sum(window) / period


def pct_above_sma(closes_by_symbol: dict[str, list[float]], period: int) -> dict[str, float | int]:
    """Share of the universe trading above its own N-day SMA (trend breadth)."""
    above = total = 0
    for closes in closes_by_symbol.values():
        avg = sma(closes, period)
        if avg is None or not closes:
            continue
        total += 1
        if closes[-1] > avg:
            above += 1
    return {
        "period": period,
        "above": above,
        "total": total,
        "pct": round(above / total * 100.0, 1) if total else 0.0,
    }


#: Standard VIX regime bands (close values, not intraday extremes).
_VIX_BANDS: tuple[tuple[float, str], ...] = ((15.0, "calm"), (20.0, "normal"), (30.0, "elevated"))


def vix_classification(last: float) -> str:
    for threshold, label in _VIX_BANDS:
        if last < threshold:
            return label
    return "stressed"


def parse_fred_daily_csv(csv_text: str, *, history_points: int = 31) -> dict[str, object] | None:
    """Parse a FRED fredgraph CSV (observation_date,VALUE) into a gauge.

    Missing observations (holidays) come through as "." and are skipped.
    Returns None when fewer than two rows parse — an HTML error page
    simply fails the float parse and falls through. (Stooq was the first
    candidate source but now fronts a JavaScript proof-of-work check;
    FRED's VIXCLS series is key-less, stable, and government-hosted.)
    """
    closes: list[tuple[str, float]] = []
    for line in csv_text.strip().splitlines()[1:]:
        parts = line.split(",")
        if len(parts) < 2 or parts[1].strip() in ("", "."):
            continue
        try:
            closes.append((parts[0], float(parts[1])))
        except ValueError:
            continue
    if len(closes) < 2:
        return None
    last_date, last = closes[-1]
    prev = closes[-2][1]
    return {
        "last": round(last, 2),
        "change_1d_pct": round(pct_change(prev, last), 2),
        "classification": vix_classification(last),
        "updated_at": last_date,
        "history": [round(c, 2) for _, c in closes[-history_points:]],
    }
