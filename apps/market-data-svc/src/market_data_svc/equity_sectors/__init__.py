"""US-equity sector intelligence: which sectors are moving, and who inside them.

The measured half of the Narrative Intel equity page. Sector and theme rotation
comes from adjusted ETF history; company standing comes from each name measured
against its OWN sector rather than against the market, because that is what
"leading its peers" actually means. Everything here is descriptive — the
forward-looking read is the AI layer's job, and it reasons against these numbers
rather than repeating them.
"""

from market_data_svc.equity_sectors.bars import EquityAdjustedBarHydrator
from market_data_svc.equity_sectors.nasdaq import NasdaqScreenerClient
from market_data_svc.equity_sectors.worker import EquitySectorWorker, universe_symbols

__all__ = [
    "EquityAdjustedBarHydrator",
    "EquitySectorWorker",
    "NasdaqScreenerClient",
    "universe_symbols",
]
