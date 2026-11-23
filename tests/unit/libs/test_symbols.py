"""Tests for the venue-aware symbol shapes shared by the HTTP boundaries."""

from __future__ import annotations

import pytest

from platform_models.symbols import (
    SymbolFormatError,
    is_equity_venue,
    normalize_symbol,
    normalize_symbol_any_venue,
)


@pytest.mark.unit
class TestVenueDetection:
    def test_alpaca_is_an_equity_venue(self) -> None:
        assert is_equity_venue("alpaca")
        assert is_equity_venue(" ALPACA ")

    def test_crypto_and_unknown_venues_are_not(self) -> None:
        for exchange in ("binance", "binance_spot", "mock", "", "never-heard-of-it"):
            assert not is_equity_venue(exchange)


@pytest.mark.unit
class TestNormalizeSymbol:
    def test_crypto_venue_requires_the_pair_form(self) -> None:
        assert normalize_symbol(" btc-usdt ", exchange="binance") == "BTC-USDT"
        with pytest.raises(SymbolFormatError, match="BASE-QUOTE"):
            normalize_symbol("AAPL", exchange="binance")

    def test_equity_venue_takes_plain_tickers(self) -> None:
        assert normalize_symbol(" aapl ", exchange="alpaca") == "AAPL"
        # Single-character tickers are real (F, V) — the shape must allow them.
        assert normalize_symbol("v", exchange="alpaca") == "V"

    def test_equity_venue_rejects_the_pair_form(self) -> None:
        with pytest.raises(SymbolFormatError, match="plain ticker"):
            normalize_symbol("BTC-USDT", exchange="alpaca")

    def test_missing_exchange_defaults_to_the_crypto_shape(self) -> None:
        assert normalize_symbol("eth-usdt") == "ETH-USDT"
        with pytest.raises(SymbolFormatError):
            normalize_symbol("AAPL")

    def test_junk_is_rejected_on_both_venues(self) -> None:
        for exchange in ("binance", "alpaca"):
            with pytest.raises(SymbolFormatError):
                normalize_symbol("'; DROP TABLE candles; --", exchange=exchange)


@pytest.mark.unit
class TestNormalizeSymbolAnyVenue:
    def test_accepts_either_shape(self) -> None:
        assert normalize_symbol_any_venue("btc-usdt") == "BTC-USDT"
        assert normalize_symbol_any_venue("aapl") == "AAPL"

    def test_still_rejects_malformed_input(self) -> None:
        with pytest.raises(SymbolFormatError):
            normalize_symbol_any_venue("BTC-USDT-PERP-EXTRA")
        with pytest.raises(SymbolFormatError):
            normalize_symbol_any_venue("")
