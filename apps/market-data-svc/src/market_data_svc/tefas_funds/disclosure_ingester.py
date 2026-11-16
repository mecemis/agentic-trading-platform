"""Keeps the announcement feed current: SPK's bulletin, and the newswires.

The two sources are read on very different schedules because they behave
differently. A bulletin is published weekly, never changes once out, and costs a
few hundred kilobytes plus a PDF parse — so it is fetched once and remembered.
News is a rolling window that keeps nothing, so a missed poll is a permanently
missed item and the cycle re-reads all of it every time.

Matching runs against the universe as it stands at ingest and is stored. It is a
judgement made from prose that has been through a PDF text extractor, and
re-deriving it later against a different universe would quietly rewrite what the
page said last week.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any

import httpx

from market_data_svc.tefas_funds import disclosures as spk
from market_data_svc.tefas_funds import repository
from platform_config import get_clock
from platform_config.database import get_session
from platform_observability import get_logger

logger = get_logger(__name__)

#: Bulletins are numbered per year, so a year's index is one page.
_BACKFILL_YEARS = 2

#: Between PDF fetches. SPK is a government site serving a static file; this is
#: courtesy rather than a measured limit.
_PDF_PACE_S = 1.5


class FundDisclosureIngester:
    """SPK bulletin decisions and Turkish newswire items, matched to funds."""

    def __init__(
        self,
        *,
        client: spk.SpkClient | None = None,
        interval_s: float = 21_600.0,
        backfill_years: int = _BACKFILL_YEARS,
        news_enabled: bool = True,
    ) -> None:
        self._client = client or spk.SpkClient()
        self._interval_s = interval_s
        self._backfill_years = backfill_years
        self._news_enabled = news_enabled
        self._task: asyncio.Task[None] | None = None
        self._running = False

    async def start(self) -> None:
        if self._running:
            logger.warning("fund_disclosure_ingester_already_running")
            return
        self._running = True
        self._task = asyncio.create_task(self._loop(), name="fund-disclosure-ingester")
        logger.info("fund_disclosure_ingester_started", interval_s=self._interval_s)

    async def stop(self) -> None:
        self._running = False
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        logger.info("fund_disclosure_ingester_stopped")

    async def _loop(self) -> None:
        while self._running:
            try:
                await self.refresh_bulletins()
                if self._news_enabled:
                    await self.refresh_news()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — one bad cycle must not end the loop
                logger.warning("fund_disclosure_cycle_failed", error=str(exc))
            await asyncio.sleep(self._interval_s)

    async def _universe(self) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
        """Comparison forms, prepared once: titles, brands, fund→founder."""
        async with get_session() as session:
            rows = await repository.fetch_matching_universe(session)
        titles = {r["fon_kodu"]: spk.normalise(r["fon_unvan"]) for r in rows if r["fon_unvan"]}
        brands: dict[str, str] = {}
        founder_of: dict[str, str] = {}
        for row in rows:
            code, unvan = row["kurucu_kodu"], row["kurucu_unvan"]
            if code and unvan:
                founder_of[str(row["fon_kodu"])] = str(code)
                brand = spk.manager_brand(str(unvan))
                if brand:
                    brands[str(code)] = brand
        return titles, brands, founder_of

    async def refresh_bulletins(self) -> int:
        """Read every bulletin not yet processed, newest first."""
        titles, brands, founder_of = await self._universe()
        now = get_clock().now()
        year = now.year

        async with get_session() as session:
            seen = await repository.fetch_seen_bulletins(session)

        written = 0
        for offset in range(self._backfill_years):
            try:
                refs = await self._client.list_bulletins(year=year - offset)
            except httpx.HTTPError as exc:
                logger.warning("spk_index_failed", year=year - offset, error=str(exc))
                continue
            for ref in refs:
                if (ref.year, ref.number) in seen:
                    continue
                written += await self._ingest_bulletin(
                    ref, titles=titles, brands=brands, founder_of=founder_of, now=now
                )
                await asyncio.sleep(_PDF_PACE_S)
        logger.info("spk_bulletins_ingested", items=written)
        return written

    async def _ingest_bulletin(
        self,
        ref: spk.BulletinRef,
        *,
        titles: dict[str, str],
        brands: dict[str, str],
        founder_of: dict[str, str],
        now: datetime,
    ) -> int:
        try:
            pdf = await self._client.fetch_pdf(ref.url)
            body = spk.extract_text(pdf)
            items = spk.split_items(body, year=ref.year, number=ref.number)
            published_on = spk.bulletin_date(body, year=ref.year, number=ref.number)
        except Exception as exc:  # noqa: BLE001 — a malformed PDF must not stop the run
            logger.warning("spk_bulletin_failed", year=ref.year, number=ref.number, error=str(exc))
            return 0

        rows: list[dict[str, Any]] = []
        links: list[dict[str, Any]] = []
        for item in items:
            funds, managers = spk.match_item(item.text, fund_titles=titles, manager_brands=brands)
            if not funds and not managers:
                # A bulletin carries plenty that has nothing to do with funds —
                # listed-company decisions, licensing. Storing those would bury
                # the ones that matter.
                continue
            dis_id = item.key
            rows.append(
                {
                    "kaynak": "spk",
                    "dis_id": dis_id,
                    "baslik": item.heading[:1000],
                    "ozet": item.text[:4000],
                    # The bulletin's own date, not the ingest time. Falling back
                    # to now would sort a March decision above last week's.
                    "yayin_tarihi": (datetime.combine(published_on, now.timetz()) if published_on else now),
                    "url": ref.url,
                    "referans": item.reference[:64],
                    "ingested_at": now,
                }
            )
            for code in funds:
                links.append(
                    {
                        "kaynak": "spk",
                        "dis_id": dis_id,
                        "fon_kodu": code,
                        "kurucu_kodu": founder_of.get(code),
                        "eslesme": "fon",
                    }
                )
            # A manager match without a fund match is recorded against the
            # manager's funds only when the item named no fund of its own —
            # otherwise the named fund is the better answer and the rest of the
            # manager's book is noise.
            if not funds:
                for manager in managers:
                    links.append(
                        {
                            "kaynak": "spk",
                            "dis_id": dis_id,
                            # No fund is identified; the empty string keeps the
                            # composite key valid where the column cannot be null.
                            "fon_kodu": "",
                            "kurucu_kodu": manager,
                            "eslesme": "kurucu",
                        }
                    )

        async with get_session() as session:
            await repository.upsert_disclosures(session, rows)
            await repository.upsert_disclosure_links(session, links)
            await repository.record_bulletin(
                session,
                year=ref.year,
                number=ref.number,
                url=ref.url,
                items=len(rows),
                published_on=published_on,
                now=now,
            )
        logger.info("spk_bulletin_ingested", year=ref.year, number=ref.number, items=len(rows), links=len(links))
        return len(rows)

    async def refresh_news(self) -> int:
        """Poll the newswires and keep only items that name a manager.

        Turkish economy feeds are mostly macro; an item that names no portfolio
        company has nothing to attach to and is dropped rather than stored as
        general news, which this lane is not.
        """
        _titles, brands, _founder_of = await self._universe()
        now = get_clock().now()
        rows: list[dict[str, Any]] = []
        links: list[dict[str, Any]] = []

        for source, url in spk.NEWS_FEEDS:
            try:
                async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
                    response = await client.get(url, headers={"User-Agent": "Mozilla/5.0"})
                response.raise_for_status()
            except httpx.HTTPError as exc:
                logger.warning("fund_news_feed_failed", source=source, error=str(exc))
                continue

            for item in spk.parse_rss(response.text, source=source):
                haystack = f"{item.title} {item.summary or ''}"
                _funds, managers = spk.match_item(haystack, fund_titles={}, manager_brands=brands)
                # Three tiers, kept distinct because they read differently on the
                # page: an item naming a manager, an item about the fund
                # industry, and everything else — which is dropped, since this
                # lane is not a general news feed.
                sector = not managers and spk.is_sector_news(haystack)
                if not managers and not sector:
                    continue
                published = datetime.combine(item.published, now.timetz()) if item.published else now
                rows.append(
                    {
                        "kaynak": "news",
                        "dis_id": item.link[:512],
                        "baslik": item.title[:1000],
                        "ozet": (item.summary or "")[:4000] or None,
                        "yayin_tarihi": published,
                        "url": item.link,
                        "referans": source[:64],
                        "ingested_at": now,
                    }
                )
                if managers:
                    links += [
                        {
                            "kaynak": "news",
                            "dis_id": item.link[:512],
                            "fon_kodu": "",
                            "kurucu_kodu": manager,
                            "eslesme": "kurucu",
                        }
                        for manager in managers
                    ]
                else:
                    links.append(
                        {
                            "kaynak": "news",
                            "dis_id": item.link[:512],
                            "fon_kodu": "",
                            "kurucu_kodu": None,
                            "eslesme": "sektor",
                        }
                    )

        async with get_session() as session:
            await repository.upsert_disclosures(session, rows)
            await repository.upsert_disclosure_links(session, links)
        logger.info("fund_news_ingested", items=len(rows), links=len(links))
        return len(rows)
