"""The sector/theme map: which ETF stands for which slice of the market.

Two different things live here and they are not interchangeable.

**Sectors** are the eleven GICS blocks, each with its SPDR proxy. They partition
the market exhaustively: every listed company belongs to exactly one, so a
sector reading can be checked against its own members' breadth.

**Themes** are cross-cutting baskets (semiconductors, biotech, defence, solar,
software, clean energy, disruptive growth). They overlap sectors and each other,
they are NOT a partition, and no breadth number is computed for them — a theme
ETF's holdings are a manager's selection, not a population. They are here
because "which sectors will gain importance" is often really a question about a
theme cutting across two sectors, and a page that only spoke in GICS blocks
would answer it at the wrong resolution.

Most themes do, however, have a population in the screener's *industry*
vocabulary even though they have none in its *sector* vocabulary, and that is
what ``screener_industries`` is for. It gives a theme a company drill-down —
"which software names look strongest" — which is the question a reader clicking
a theme is actually asking. It is deliberately NOT used for breadth: the
industry list is far wider than the ETF's holdings (209 software names vs a
few dozen in IGV), so a breadth number computed over it would describe a
different basket than the row's own return. Themes therefore keep a drill-down
and no breadth.

Three themes have no industry population at all — Solar, Clean Energy and
Disruptive Growth are investment concepts, not industries — and keep saying so
rather than being approximated into something that reads authoritative.

The Nasdaq screener's sector labels are its own vocabulary, not GICS, so the
mapping from those labels onto these blocks is explicit rather than assumed.
"""

from __future__ import annotations

from dataclasses import dataclass

BENCHMARK = "SPY"


@dataclass(frozen=True)
class SectorDef:
    """One tracked slice of the market and the ETF that proxies it."""

    key: str
    etf: str
    label: str
    #: Nasdaq screener sector labels that map onto this block. Empty for themes,
    #: which are not part of the sector partition.
    screener_sectors: tuple[str, ...] = ()
    #: Screener *industry* labels that make up a theme's company population.
    #: Used for the drill-down only, never for breadth — see the module docstring.
    screener_industries: tuple[str, ...] = ()
    is_theme: bool = False


SECTORS: tuple[SectorDef, ...] = (
    SectorDef("technology", "XLK", "Technology", ("Technology",)),
    SectorDef("health_care", "XLV", "Health Care", ("Health Care",)),
    SectorDef("financials", "XLF", "Financials", ("Finance",)),
    SectorDef("consumer_discretionary", "XLY", "Consumer Discretionary", ("Consumer Discretionary",)),
    SectorDef("consumer_staples", "XLP", "Consumer Staples", ("Consumer Staples",)),
    SectorDef("industrials", "XLI", "Industrials", ("Industrials",)),
    SectorDef("energy", "XLE", "Energy", ("Energy",)),
    SectorDef("materials", "XLB", "Materials", ("Basic Materials",)),
    SectorDef("utilities", "XLU", "Utilities", ("Utilities",)),
    SectorDef("real_estate", "XLRE", "Real Estate", ("Real Estate",)),
    SectorDef("communication", "XLC", "Communication Services", ("Telecommunications",)),
    SectorDef("semiconductors", "SMH", "Semiconductors", (), ("Semiconductors",), True),
    SectorDef(
        "biotech",
        "XBI",
        "Biotech",
        (),
        # Drug developers and biologics — XBI's own subject. The diagnostics,
        # lab-instrument and electromedical "Biotechnology:" industries are
        # device businesses whose cycle is not the biotech cycle, so they stay
        # out rather than padding the list.
        (
            "Biotechnology: Pharmaceutical Preparations",
            "Biotechnology: Biological Products (No Diagnostic Substances)",
            "Biotechnology: Commercial Physical & Biological Resarch",
        ),
        True,
    ),
    SectorDef("defense", "ITA", "Aerospace & Defence", (), ("Aerospace", "Military/Government/Technical"), True),
    SectorDef(
        "software",
        "IGV",
        "Software",
        (),
        # "EDP Services" is the screener's label for most cloud/SaaS names, so
        # leaving it out would drop the part of software that matters most.
        ("Computer Software: Prepackaged Software", "Computer Software: Programming Data Processing", "EDP Services"),
        True,
    ),
    SectorDef("solar", "TAN", "Solar", (), (), True),
    SectorDef("clean_energy", "ICLN", "Clean Energy", (), (), True),
    SectorDef("disruptive_growth", "ARKK", "Disruptive Growth", (), (), True),
)

SECTOR_BY_KEY: dict[str, SectorDef] = {s.key: s for s in SECTORS}
SECTOR_BY_ETF: dict[str, SectorDef] = {s.etf: s for s in SECTORS}
#: Every symbol whose adjusted history the sector view needs, benchmark included.
TRACKED_ETFS: tuple[str, ...] = (BENCHMARK, *(s.etf for s in SECTORS))

#: Screener label -> sector key. Built from the definitions so the two can never
#: drift; a label absent here leaves its companies unassigned rather than
#: silently bucketed into whichever sector happened to be first.
SCREENER_LABEL_TO_KEY: dict[str, str] = {label: sector.key for sector in SECTORS for label in sector.screener_sectors}


def sector_key_for_screener_label(label: str | None) -> str | None:
    """Map a Nasdaq screener sector label onto a tracked sector key, or None."""
    if not label:
        return None
    return SCREENER_LABEL_TO_KEY.get(label.strip())
