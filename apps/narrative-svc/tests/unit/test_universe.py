"""Investable-universe filter -- excludes stablecoins + wrapped/staked proxies."""

from __future__ import annotations

import pytest
from narrative_svc.scoring.universe import is_investable


@pytest.mark.unit
@pytest.mark.parametrize(
    "symbol,name,expected",
    [
        ("UNI", "Uniswap", True),
        ("PEPE", "Pepe", True),
        ("INJ", "Injective", True),
        ("SWISE", "StakeWise", True),  # 'stake' but not 'staked' -> investable
        ("USDT", "Tether", False),
        ("USDC", "USD Coin", False),
        ("DAI", "Dai", False),
        ("USD1", "World Liberty Financial USD", False),
        ("WBTC", "Wrapped Bitcoin", False),
        ("STETH", "Lido Staked Ether", False),
        ("WETH", "WETH", False),
        ("WEETH", "Wrapped eETH", False),
    ],
)
def test_is_investable(symbol: str, name: str, expected: bool) -> None:
    assert is_investable(symbol, name) is expected
