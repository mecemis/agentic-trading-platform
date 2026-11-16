"""Which cohort a Borsa İstanbul company is ranked against.

A value screen is a cross-sectional ranking, and ranking a bank's price-to-book
against a software company's is meaningless — so the sector is not decoration
here, it is the axis the whole comparison turns on. The BIST lane has been
running without one because the source it uses for identity, KAP's
``/tr/bist-sirketler``, does not carry a sector field.

KAP's ``/tr/Sektorler`` does, for the whole market in one response: 624 listed
companies, 47 sectors, each row carrying the sector name and a hierarchical
``sectorNo`` like ``008000.001000.`` (financial institutions → banks). The
``sector`` query parameter on that URL turns out to filter client-side only,
which is why one request is enough.

The page is server-rendered React, so the rows arrive as escaped JSON inside the
streamed payload rather than from an API — the same shape, and the same parsing
approach, as the company list in :mod:`market_data_svc.bist.client`. Fields are
matched together in one expression so a row cannot borrow its neighbour's
sector: several companies carry two stock codes, and flat per-field lists drift
apart the moment one does.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from platform_observability import get_logger

logger = get_logger(__name__)

SECTORS_URL = "https://www.kap.org.tr/tr/Sektorler"

_ROW = re.compile(
    r'\\"sectorName\\":\\"(?P<sektor>[^"\\]{2,120})\\",'
    r'\\"sectorOid\\":\\"[^"\\]+\\",'
    r'\\"sectorNo\\":\\"(?P<kod>[0-9.\s]{4,32})\\",'
    r'\\"mkkMemberOid\\":\\"[^"\\]+\\",'
    r'\\"stockCode\\":\\"(?P<kodlar>[^"\\]*)\\"'
)


@dataclass(frozen=True)
class SectorAssignment:
    """One ticker and the sector KAP files it under."""

    ticker: str
    sektor: str
    sektor_kodu: str


def parse_sectors(html: str) -> list[SectorAssignment]:
    """Every ticker on the page with its sector, one row per ticker.

    A company with two stock codes yields two assignments: both trade, both are
    ranked, and both belong to the same cohort.
    """
    out: list[SectorAssignment] = []
    seen: set[str] = set()
    for match in _ROW.finditer(html):
        sektor = match.group("sektor").strip()
        kod = match.group("kod").strip()
        for raw in match.group("kodlar").split(","):
            ticker = raw.strip().upper()
            # KAP lists unlisted subsidiaries with an empty stock code, and the
            # same company appears under its sector once per code.
            if not ticker or ticker in seen:
                continue
            seen.add(ticker)
            out.append(SectorAssignment(ticker=ticker, sektor=sektor, sektor_kodu=kod))
    logger.info("bist_sectors_parsed", tickers=len(out), sectors=len({a.sektor for a in out}))
    return out
