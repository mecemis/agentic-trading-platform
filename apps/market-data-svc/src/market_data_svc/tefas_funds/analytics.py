"""The measurements themselves. Pure functions over a fund's own series.

Nothing here reads a database or a clock, so every rule below is testable from a
handful of numbers — which matters, because most of these rules exist to refuse
an answer rather than to produce one, and a refusal is the easiest thing in a
pipeline to lose track of.

Three refusals are load-bearing:

**A Sharpe ratio needs a real risk-free rate.** Turkish deposit rates ran near
40% over the last year. Substituting zero would not make the number slightly
optimistic, it would make a money-market fund tracking the deposit rate look
like one of the best risk-adjusted performers in the country. Where no deposit
benchmark is stored — and none is, for the three- and five-year windows — the
ratio is ``None``.

**Flow cannot be read across a unit split.** TKM split 10,000-for-1 on
2022-11-28: price fell to 0.0001 of itself, units rose 9108-fold, and the fund's
value barely moved. Multiplying that unit change by the new price reports an
inflow worth 91% of the fund. Eight such events sit in the five years on disk.

**A window needs enough of the window.** A 200-session moving average over 30
sessions is not a slower moving average, it is a different statistic wearing the
same name.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date

#: Turkish market sessions in a year. Used to annualise daily statistics.
SESSIONS_PER_YEAR = 252

#: A day is treated as a split when the fund's value is unchanged while price
#: and units both move hard in opposite directions. The AUM tolerance is wide
#: enough to absorb the day's genuine return and subscriptions, and the price
#: threshold is far outside what any fund does in one session.
SPLIT_PRICE_MOVE = 0.25
SPLIT_AUM_TOLERANCE = 0.10

#: Annualised volatility, in percent, below which a risk-adjusted ratio is
#: refused. Not a guess: across 595 funds with a full year of sessions the
#: lowest reading is 1.12% and even money-market funds sit near 1.45%, so this
#: floor cannot suppress a real measurement. What it catches is a degenerate
#: series — a suspended fund republishing one price — where the denominator
#: collapses towards zero and any excess at all divides out to a spectacular
#: number.
_MIN_VOLATILITY_PCT = 0.5


@dataclass(frozen=True)
class Session:
    """One stored session of a fund."""

    tarih: date
    fiyat: float | None
    pay_adedi: float | None
    portfoy_buyukluk: float | None
    yatirimci_sayisi: int | None


@dataclass(frozen=True)
class Split:
    """A unit split, which makes that day's flow unreadable."""

    tarih: date
    carpan: float
    fiyat_orani: float
    aum_orani: float


@dataclass(frozen=True)
class FlowWindow:
    """Money in or out over a window, and whether it can be trusted."""

    net_akis: float | None
    yuzde: float | None
    yatirimci_degisim: int | None
    bolunme_var: bool


def detect_splits(sessions: list[Session]) -> list[Split]:
    """Days where units were restated rather than bought.

    The test is on the product: a split multiplies units and divides price by
    the same factor, so ``price_ratio * unit_ratio`` stays at 1 while neither
    ratio does. A large subscription moves units without touching price and a
    crash moves price without touching units, so neither is caught here.
    """
    out: list[Split] = []
    for previous, current in zip(sessions, sessions[1:], strict=False):
        if not (previous.fiyat and current.fiyat and previous.pay_adedi and current.pay_adedi):
            continue
        price_ratio = current.fiyat / previous.fiyat
        unit_ratio = current.pay_adedi / previous.pay_adedi
        if abs(price_ratio - 1.0) <= SPLIT_PRICE_MOVE:
            continue
        if abs(price_ratio * unit_ratio - 1.0) > SPLIT_AUM_TOLERANCE:
            continue
        out.append(
            Split(
                tarih=current.tarih,
                carpan=unit_ratio,
                fiyat_orani=price_ratio,
                aum_orani=price_ratio * unit_ratio,
            )
        )
    return out


def daily_returns(sessions: list[Session]) -> list[float]:
    """Session-over-session returns, skipping any pair with a missing price."""
    out: list[float] = []
    for previous, current in zip(sessions, sessions[1:], strict=False):
        if not previous.fiyat or not current.fiyat or previous.fiyat <= 0:
            continue
        out.append(current.fiyat / previous.fiyat - 1.0)
    return out


def moving_average(sessions: list[Session], window: int) -> float | None:
    """Mean close over the last ``window`` sessions, or None if short.

    Refusing a short window is the point: a 200-session average computed over 30
    sessions is a different statistic under the same name, and it would be read
    as the one it is named after.
    """
    prices: list[float] = [s.fiyat for s in sessions if s.fiyat]
    if len(prices) < window:
        return None
    tail = prices[-window:]
    return sum(tail) / float(window)


def annualised_volatility(returns: list[float]) -> float | None:
    """Standard deviation of daily returns, annualised, as a percentage."""
    if len(returns) < 20:
        return None
    mean = sum(returns) / len(returns)
    variance = sum((r - mean) ** 2 for r in returns) / (len(returns) - 1)
    return math.sqrt(variance) * math.sqrt(SESSIONS_PER_YEAR) * 100.0


def annualised_return(sessions: list[Session]) -> float | None:
    """Compound return over the series, annualised on session count, in percent."""
    prices: list[float] = [s.fiyat for s in sessions if s.fiyat and s.fiyat > 0]
    if len(prices) < 20:
        return None
    total = prices[-1] / prices[0]
    years = (len(prices) - 1) / SESSIONS_PER_YEAR
    if years <= 0 or total <= 0:
        return None
    return (math.pow(total, 1.0 / years) - 1.0) * 100.0


def max_drawdown(sessions: list[Session]) -> float | None:
    """Deepest peak-to-trough fall in the series, as a negative percentage."""
    prices: list[float] = [s.fiyat for s in sessions if s.fiyat and s.fiyat > 0]
    if len(prices) < 2:
        return None
    peak = prices[0]
    worst = 0.0
    for price in prices:
        peak = max(peak, price)
        worst = min(worst, price / peak - 1.0)
    return worst * 100.0


def sharpe(sessions: list[Session], *, risk_free_pct: float | None) -> float | None:
    """Excess return per unit of volatility, against a real deposit rate.

    ``risk_free_pct`` is the annual deposit rate in percent, and ``None`` when
    none is stored. It is not defaulted to zero: in a country where cash paid
    40% over the period, a zero rate turns "kept up with the bank" into
    "exceptional", which is the opposite of what the ratio is for.
    """
    if risk_free_pct is None:
        return None
    total = annualised_return(sessions)
    vol = annualised_volatility(daily_returns(sessions))
    if total is None or vol is None or vol < _MIN_VOLATILITY_PCT:
        return None
    return (total - risk_free_pct) / vol


def sortino(sessions: list[Session], *, risk_free_pct: float | None) -> float | None:
    """Sharpe with only downside deviation in the denominator."""
    if risk_free_pct is None:
        return None
    total = annualised_return(sessions)
    returns = daily_returns(sessions)
    if total is None or len(returns) < 20:
        return None
    daily_target = risk_free_pct / 100.0 / SESSIONS_PER_YEAR
    downside = [min(0.0, r - daily_target) for r in returns]
    variance = sum(d * d for d in downside) / len(downside)
    deviation = math.sqrt(variance) * math.sqrt(SESSIONS_PER_YEAR) * 100.0
    if deviation < _MIN_VOLATILITY_PCT:
        return None
    return (total - risk_free_pct) / deviation


def calmar(sessions: list[Session]) -> float | None:
    """Annualised return over the depth of the worst fall."""
    total = annualised_return(sessions)
    drawdown = max_drawdown(sessions)
    if total is None or drawdown is None or drawdown >= 0:
        return None
    return total / abs(drawdown)


def deflate_by_cash(sessions: list[Session], *, annual_rate_pct: float) -> list[Session]:
    """Restate the price series in units of a deposit account.

    In a currency losing a third of its value a year, a rising chart says very
    little: 827 of the 960 funds with enough history trend up on their nominal
    price. Dividing by what cash would have compounded to over the same sessions
    asks the question that has an answer — is this fund gaining on the bank or
    losing to it — and 220 of those "rising" funds turn out to be falling.

    The rate is the trailing one-year deposit benchmark held constant. Rates
    moved over a three-year window, so this is an approximation; it is a fair
    one for the fifty and two-hundred session averages that read it, which are
    dominated by the recent end.
    """
    step = (1.0 + annual_rate_pct / 100.0) ** (1.0 / SESSIONS_PER_YEAR)
    return [
        Session(
            tarih=s.tarih,
            fiyat=(s.fiyat / step**i) if s.fiyat else None,
            pay_adedi=s.pay_adedi,
            portfoy_buyukluk=s.portfoy_buyukluk,
            yatirimci_sayisi=s.yatirimci_sayisi,
        )
        for i, s in enumerate(sessions)
    ]


def trend_label(price: float | None, ma50: float | None, ma200: float | None) -> str | None:
    """Where a price sits against its own two averages.

    Deliberately not a forecast, and named so it cannot be mistaken for one: it
    says what the series has been doing, which is what the AI layer is later
    required to reason against rather than repeat.

    Applied to a nominal price this is close to uninformative in Turkey — almost
    everything rises. It carries real information when applied to the
    cash-deflated series from :func:`deflate_by_cash`, so both are measured.
    """
    if price is None or ma50 is None or ma200 is None:
        return None
    if price > ma50 and ma50 > ma200:
        return "yukari"
    if price < ma50 and ma50 < ma200:
        return "asagi"
    return "karisik"


def net_flow(sessions: list[Session], *, splits: set[date]) -> FlowWindow:
    """Units issued or redeemed over the window, valued at each session's price.

    Returns a null flow — not a zero — when a split falls inside the window.
    Zero would assert that no money moved; null says the question cannot be
    answered from a unit series that was restated mid-window.
    """
    if len(sessions) < 2:
        return FlowWindow(None, None, None, False)

    hit_split = any(s.tarih in splits for s in sessions)
    investors = None
    if sessions[0].yatirimci_sayisi is not None and sessions[-1].yatirimci_sayisi is not None:
        investors = sessions[-1].yatirimci_sayisi - sessions[0].yatirimci_sayisi
    if hit_split:
        return FlowWindow(None, None, investors, True)

    total = 0.0
    saw_any = False
    for previous, current in zip(sessions, sessions[1:], strict=False):
        if previous.pay_adedi is None or current.pay_adedi is None or not current.fiyat:
            continue
        total += (current.pay_adedi - previous.pay_adedi) * current.fiyat
        saw_any = True
    if not saw_any:
        return FlowWindow(None, None, investors, False)

    opening = sessions[0].portfoy_buyukluk
    share = (total / opening * 100.0) if opening and opening > 0 else None
    return FlowWindow(total, share, investors, False)


def window(sessions: list[Session], *, sessions_back: int) -> list[Session]:
    """The trailing slice, or everything when the series is shorter."""
    return sessions[-sessions_back:] if len(sessions) > sessions_back else sessions


def monthly_returns(sessions: list[Session]) -> dict[date, float]:
    """Month-close to month-close return, keyed by the month's first day.

    A month whose predecessor is not the immediately preceding month is skipped:
    chaining across a gap would label a two-month return as one, and the
    consistency count is a count of months.
    """
    closes: dict[date, tuple[date, float]] = {}
    for s in sessions:
        if not s.fiyat or s.fiyat <= 0:
            continue
        key = s.tarih.replace(day=1)
        stored = closes.get(key)
        if stored is None or s.tarih > stored[0]:
            closes[key] = (s.tarih, s.fiyat)

    out: dict[date, float] = {}
    months = sorted(closes)
    for previous_month, current_month in zip(months, months[1:], strict=False):
        gap = (current_month.year - previous_month.year) * 12 + current_month.month - previous_month.month
        if gap != 1:
            continue
        before = closes[previous_month][1]
        if before <= 0:
            continue
        out[current_month] = closes[current_month][1] / before - 1.0
    return out


def median(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2.0


def months_beating_peers(
    fund_months: dict[date, float], category_median: dict[date, float], *, limit: int
) -> tuple[int, int]:
    """How many of the fund's last ``limit`` months beat its category median.

    Returns the count and the denominator, because they travel together: nine
    out of twenty-four and nine out of eleven are different claims, and a bare
    count reads as the first while a young fund only supports the second.
    """
    shared = sorted(m for m in fund_months if m in category_median)[-limit:]
    if not shared:
        return 0, 0
    beaten = sum(1 for m in shared if fund_months[m] > category_median[m])
    return beaten, len(shared)
