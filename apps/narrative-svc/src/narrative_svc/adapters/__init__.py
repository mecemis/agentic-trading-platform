"""Source adapters (free-first, source-agnostic)."""

from narrative_svc.adapters.base import SourceAdapter
from narrative_svc.adapters.coingecko import CoinGeckoAdapter
from narrative_svc.adapters.coingecko_dev import CoinGeckoDevActivityAdapter
from narrative_svc.adapters.coingecko_global import CoinGeckoGlobalAdapter
from narrative_svc.adapters.coingecko_markets import CoinGeckoMarketsAdapter
from narrative_svc.adapters.coingecko_members import CoinGeckoCategoryMembersAdapter
from narrative_svc.adapters.coinmarketcap import CoinMarketCapMarketsAdapter
from narrative_svc.adapters.defillama import DeFiLlamaAdapter
from narrative_svc.adapters.defillama_unlocks import DeFiLlamaUnlocksAdapter
from narrative_svc.adapters.dune_smart_money import DuneSmartMoneyAdapter
from narrative_svc.adapters.sosovalue import SoSoValueEtfAdapter
from narrative_svc.adapters.sosovalue_allocation import SoSoValueAllocationAdapter
from narrative_svc.adapters.sosovalue_fundraising import SoSoValueFundraisingAdapter
from narrative_svc.adapters.stablecoins import StablecoinSupplyAdapter

__all__ = [
    "CoinGeckoAdapter",
    "CoinGeckoCategoryMembersAdapter",
    "CoinGeckoDevActivityAdapter",
    "CoinGeckoGlobalAdapter",
    "CoinGeckoMarketsAdapter",
    "CoinMarketCapMarketsAdapter",
    "DeFiLlamaAdapter",
    "DeFiLlamaUnlocksAdapter",
    "DuneSmartMoneyAdapter",
    "SoSoValueAllocationAdapter",
    "SoSoValueEtfAdapter",
    "SoSoValueFundraisingAdapter",
    "SourceAdapter",
    "StablecoinSupplyAdapter",
]
