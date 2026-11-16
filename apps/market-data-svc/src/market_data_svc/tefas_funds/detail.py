"""One fund, assembled: its path, its peers' path, and where the money went.

Three things are put on the same session grid so the chart can draw them
against each other, and each answers a question the others cannot:

* **The fund**, indexed to 100 at the window's start.
* **Its category's median member**, indexed the same way. This is the only
  peer comparison that is fully ours: it is built from the same stored series,
  daily, with no external source and no approximation.
* **Cash**, compounded at the stored deposit rate. This one IS an
  approximation — one rate held flat across the window — and it is labelled as
  such, because in a country where deposits paid 40% it is also the single most
  important line on the chart.

There is deliberately no BIST or inflation line. Neither is ingested daily, and
drawing a straight line between two quarterly points would look like a measured
series while being an interpolation. The point-in-time comparisons live in the
return table, where their nature is visible.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from market_data_svc.tefas_funds import analytics, repository
from market_data_svc.tefas_funds.analytics import Session
from platform_config.database import get_session
from platform_observability import get_logger

logger = get_logger(__name__)

#: Windows the detail chart offers, in trailing days.
WINDOWS: dict[str, int] = {"1y": 366, "3y": 1096, "5y": 1827}
DEFAULT_WINDOW = "1y"

#: How late a fund may have started and still count towards the peer median.
#: Ten days absorbs a holiday cluster at the window edge without admitting a
#: fund that launched mid-window.
_PEER_GRACE_DAYS = 10


def index_series(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rebase a price path to 100 at its first usable close."""
    base: float | None = None
    out: list[dict[str, Any]] = []
    for row in rows:
        price = row.get("fiyat")
        value = float(price) if price is not None else None
        if base is None and value and value > 0:
            base = value
        out.append(
            {
                "tarih": row["tarih"],
                "fiyat": value,
                "endeks": (value / base * 100.0) if base and value else None,
                "pay_adedi": float(row["pay_adedi"]) if row.get("pay_adedi") is not None else None,
                "portfoy_buyukluk": (
                    float(row["portfoy_buyukluk"]) if row.get("portfoy_buyukluk") is not None else None
                ),
                "yatirimci_sayisi": row.get("yatirimci_sayisi"),
            }
        )
    return out


def cash_path(sessions: int, *, annual_rate_pct: float | None) -> list[float] | None:
    """What 100 lira in a deposit account would be worth, session by session.

    ``None`` where no deposit rate is stored: a flat 100 line would say cash
    earned nothing, which in this market is the most wrong thing the chart could
    say.
    """
    if annual_rate_pct is None or sessions <= 0:
        return None
    step = (1.0 + annual_rate_pct / 100.0) ** (1.0 / analytics.SESSIONS_PER_YEAR)
    return [100.0 * step**i for i in range(sessions)]


def monthly_flows(rows: list[dict[str, Any]], *, split_days: set[date]) -> list[dict[str, Any]]:
    """Money in or out per calendar month, and whether a split blocked it."""
    sessions = [
        Session(
            tarih=row["tarih"],
            fiyat=float(row["fiyat"]) if row.get("fiyat") is not None else None,
            pay_adedi=float(row["pay_adedi"]) if row.get("pay_adedi") is not None else None,
            portfoy_buyukluk=(float(row["portfoy_buyukluk"]) if row.get("portfoy_buyukluk") is not None else None),
            yatirimci_sayisi=row.get("yatirimci_sayisi"),
        )
        for row in rows
    ]
    buckets: dict[date, list[Session]] = {}
    previous: Session | None = None
    for session in sessions:
        month = session.tarih.replace(day=1)
        # The previous month's last session opens the bucket, so the first day
        # of a month contributes its own flow instead of being dropped.
        bucket = buckets.setdefault(month, [previous] if previous is not None else [])
        bucket.append(session)
        previous = session

    out: list[dict[str, Any]] = []
    for month in sorted(buckets):
        flow = analytics.net_flow(buckets[month], splits=split_days)
        out.append(
            {
                "ay": month,
                "net_akis": flow.net_akis,
                "yatirimci_degisim": flow.yatirimci_degisim,
                "bolunme_var": flow.bolunme_var,
            }
        )
    return out


async def build(*, fon_kodu: str, window: str, today: date) -> dict[str, Any] | None:
    """Everything the detail page draws. ``None`` when the fund is unknown."""
    days = WINDOWS.get(window, WINDOWS[DEFAULT_WINDOW])
    since = date.fromordinal(today.toordinal() - days)

    async with get_session() as session:
        detail = await repository.fetch_fund_detail(session, fon_kodu=fon_kodu)
        if detail is None:
            return None
        series = await repository.fetch_fund_series(session, fon_kodu=fon_kodu, since=since)
        splits = await repository.fetch_fund_splits(session, fon_kodu=fon_kodu)
        benchmarks = await repository.fetch_all_benchmarks(session)
        deposit = await repository.fetch_risk_free_rate(session, periyod=12)
        kategori = detail.get("kategori")
        announcements = await repository.fetch_disclosures_for_fund(
            session,
            fon_kodu=fon_kodu,
            kurucu_kodu=(str(detail["kurucu_kodu"]) if detail.get("kurucu_kodu") else None),
        )
        peers = (
            await repository.fetch_category_index(
                session, kategori=str(kategori), since=since, grace_days=_PEER_GRACE_DAYS
            )
            if kategori
            else []
        )

    indexed = index_series(series)
    cash = cash_path(len(indexed), annual_rate_pct=deposit)
    # The peer median is keyed by session rather than zipped by position: a fund
    # can miss a session its category traded, and aligning by index would slide
    # the two lines apart by a day for the rest of the chart.
    peer_by_date = {row["tarih"]: float(row["oran"]) * 100.0 for row in peers}
    peer_members = max((int(row["uye"]) for row in peers), default=0)

    points = [
        {
            **point,
            "akran_endeks": peer_by_date.get(point["tarih"]),
            "nakit_endeks": cash[i] if cash is not None else None,
        }
        for i, point in enumerate(indexed)
    ]

    split_days = {row["tarih"] for row in splits}
    logger.info(
        "fund_detail_built",
        fon_kodu=fon_kodu,
        window=window,
        sessions=len(points),
        peer_members=peer_members,
        splits=len(splits),
    )
    return {
        "fund": detail,
        "window": window if window in WINDOWS else DEFAULT_WINDOW,
        "since": since,
        "series": points,
        "peer_members": peer_members,
        # Stated so the page can label the cash line as the approximation it is.
        "cash_rate_pct": deposit,
        "monthly_flows": monthly_flows(series, split_days=split_days),
        "splits": splits,
        "benchmarks": benchmarks,
        "disclosures": announcements,
    }
