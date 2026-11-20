"""Investable-universe filter.

Stablecoins and wrapped / staked / bridged derivatives track another asset — they
max out the size/liquidity/low-dilution score yet aren't narrative "opportunities"
(they're cash or BTC/ETH proxies). Exclude them from scoring so the opportunity
list is real tokens. Same intent as the research H0 universe filter.
"""

from __future__ import annotations

_STABLE_SYMBOLS = {
    "usdt",
    "usdc",
    "dai",
    "usds",
    "usde",
    "tusd",
    "fdusd",
    "busd",
    "bfusd",
    "pyusd",
    "gusd",
    "usdd",
    "frax",
    "lusd",
    "ustc",
    "eurc",
    "eurt",
    "gho",
    "usdt0",
    "usd1",
    "rlusd",
    "usdf",
    "usdx",
    "deusd",
    "buidl",
    "ousg",
    "syrupusdc",
}
_DERIVATIVE_SYMBOLS = {
    "weth",
    "wbtc",
    "cbbtc",
    "tbtc",
    "lbtc",
    "solvbtc",
    "msol",
    "jitosol",
    "jupsol",
    "bnsol",
    "steth",
    "wsteth",
    "reth",
    "weeth",
    "ezeth",
    "rseth",
    "wbeth",
    "sfrxeth",
    "meth",
    "oseth",
    "cmeth",
    "rsweth",
    "wbnb",
    "wsol",
    "wpol",
}
# name substrings — note " eur" keeps a leading space so it doesn't match "Euler".
_BAD_NAME_PARTS = (
    "usd",
    "stable",
    "wrapped",
    "staked",
    "restake",
    "bridged",
    "tether",
    " eur",
    "gbp",
    "peg ",
    "pegged",
)


def is_investable(symbol: str | None, name: str | None) -> bool:
    sym = (symbol or "").lower()
    nm = (name or "").lower()
    if sym in _STABLE_SYMBOLS or sym in _DERIVATIVE_SYMBOLS:
        return False
    return not any(part in nm for part in _BAD_NAME_PARTS)
