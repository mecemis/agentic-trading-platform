"""Pair-shape validation shared by every symbol-taking boundary."""

from __future__ import annotations

import pytest

from platform_models.symbols import SymbolFormatError, normalize_symbol

pytestmark = pytest.mark.unit


def test_normalizes_case_and_whitespace() -> None:
    assert normalize_symbol(" btc-usdt ") == "BTC-USDT"


def test_exchange_does_not_change_the_shape() -> None:
    assert normalize_symbol("eth-usdt", exchange="binance_spot") == "ETH-USDT"


@pytest.mark.parametrize("bad", ["BTCUSDT", "BTC/USDT", "", "-USDT", "BTC-"])
def test_rejects_anything_but_the_pair_form(bad: str) -> None:
    with pytest.raises(SymbolFormatError):
        normalize_symbol(bad)
