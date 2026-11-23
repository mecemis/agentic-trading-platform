"""A BIST ticker is a plain ticker, and the venue gate has to know that.

The symbols module asks "what SHAPE does this venue's symbols take". That is not
the same question as "when does it trade", and deciding the first from
``EQUITY_EXCHANGES`` — which answers the second — rejected every Borsa Istanbul
ticker as a malformed crypto pair:

    invalid symbol 'NTGAZ'; expected BASE-QUOTE form like BTC-USDT

Which is the module's own documented failure, one level down: a gate written for
one lane silently locks another out of a feature. Caught by adding a real share
to the watchlist rather than by a unit test, which is why this one exists.
"""

from __future__ import annotations

import pytest

from platform_models import EQUITY_EXCHANGES, SESSION_EXCHANGES
from platform_models.symbols import PLAIN_TICKER_EXCHANGES, SymbolFormatError, normalize_symbol

pytestmark = pytest.mark.unit


def test_a_bist_ticker_is_accepted() -> None:
    assert normalize_symbol("THYAO", exchange="bist") == "THYAO"
    assert normalize_symbol(" ntgaz ", exchange="bist") == "NTGAZ"


def test_shape_and_session_are_different_questions() -> None:
    """A venue can use plain tickers without trading New York hours."""
    assert "bist" in PLAIN_TICKER_EXCHANGES
    assert "bist" in SESSION_EXCHANGES
    assert "bist" not in EQUITY_EXCHANGES


def test_every_share_market_uses_plain_tickers() -> None:
    assert EQUITY_EXCHANGES <= PLAIN_TICKER_EXCHANGES
    assert SESSION_EXCHANGES <= PLAIN_TICKER_EXCHANGES


def test_a_pair_sent_to_a_share_market_is_still_refused() -> None:
    """Widening the shape must not make the gate permissive: BTC-USDT is not a
    Borsa Istanbul share."""
    with pytest.raises(SymbolFormatError):
        normalize_symbol("BTC-USDT", exchange="bist")


def test_crypto_and_us_equities_are_unchanged() -> None:
    assert normalize_symbol("BTC-USDT", exchange="binance") == "BTC-USDT"
    assert normalize_symbol("AAPL", exchange="alpaca") == "AAPL"
    with pytest.raises(SymbolFormatError):
        normalize_symbol("AAPL", exchange="binance")
