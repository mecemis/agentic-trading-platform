"""US-equity short-side data: the FINRA feeds behind the equity squeeze scan.

The crypto scan reads open interest, funding and liquidations — none of which
exist for equities. The equivalent evidence is short interest (semi-monthly
stock) plus Reg SHO short volume (daily flow), both published free by FINRA, and
this package is everything between those files and a scoreable read: parsers,
storage, the periodic pull, the derived universe and its daily bars.
"""

from market_data_svc.equity_short.bars import EquityBarHydrator
from market_data_svc.equity_short.finra import FinraClient, ShortInterestRow, ShortVolumeRow
from market_data_svc.equity_short.ingester import EquityShortIngester
from market_data_svc.equity_short.universe import UniverseMember, derive_universe

__all__ = [
    "EquityBarHydrator",
    "EquityShortIngester",
    "FinraClient",
    "ShortInterestRow",
    "ShortVolumeRow",
    "UniverseMember",
    "derive_universe",
]
