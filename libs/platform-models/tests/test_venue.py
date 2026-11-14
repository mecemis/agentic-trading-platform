"""Tests for canonical venue identities.

The two properties that matter:

* **Network is not identity.** Flipping testnet→mainnet must not change which
  venue an intent names, or every strategy's venue silently becomes wrong on
  the day real money is armed.
* **Unknown never resolves.** A venue that cannot be mapped raises. Guessing
  is how a Binance TR order fills on Binance Global.
"""

from __future__ import annotations

import pytest

from platform_models.venue import (
    KNOWN_VENUES,
    LEGACY_CRYPTO_VENUE,
    VENUE_ALPACA_EQUITY,
    VENUE_BINANCE_GLOBAL_PERP,
    VENUE_BINANCE_GLOBAL_SPOT,
    VENUE_BINANCE_TR_SPOT,
    VENUE_BYBIT_PERP,
    VENUE_BYBIT_SPOT,
    VENUE_OKX_PERP,
    VENUE_OKX_SPOT,
    VENUES_WITHOUT_ADAPTER,
    UnknownVenueError,
    env_market_type,
    has_execution_adapter,
    is_equity_venue_id,
    normalize_venue,
    venue_for_symbol,
    venue_from_exchange_and_market,
    venue_from_exchange_label,
)

pytestmark = pytest.mark.unit


def test_legacy_default_is_the_venue_the_platform_actually_traded() -> None:
    """Producers default to this, so V1 must be behaviour-neutral."""
    assert LEGACY_CRYPTO_VENUE == VENUE_BINANCE_GLOBAL_PERP


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("binance", VENUE_BINANCE_GLOBAL_PERP),
        ("BINANCE", VENUE_BINANCE_GLOBAL_PERP),
        ("  binance  ", VENUE_BINANCE_GLOBAL_PERP),
        ("binance-testnet", VENUE_BINANCE_GLOBAL_PERP),
        ("binance_spot", VENUE_BINANCE_GLOBAL_SPOT),
        ("binance-spot", VENUE_BINANCE_GLOBAL_SPOT),
        ("binance_tr", VENUE_BINANCE_TR_SPOT),
        ("alpaca", VENUE_ALPACA_EQUITY),
    ],
)
def test_exchange_labels_map_to_venues(label: str, expected: str) -> None:
    assert venue_from_exchange_label(label) == expected


def test_testnet_label_is_the_same_venue_as_mainnet() -> None:
    """Network is a deployment property, not an identity."""
    assert venue_from_exchange_label("binance-testnet") == venue_from_exchange_label("binance")


def test_unknown_exchange_label_raises() -> None:
    with pytest.raises(UnknownVenueError, match="kraken"):
        venue_from_exchange_label("kraken")


@pytest.mark.parametrize(
    ("exchange", "market", "expected"),
    [
        ("binance", "futures", VENUE_BINANCE_GLOBAL_PERP),
        ("binance", "spot", VENUE_BINANCE_GLOBAL_SPOT),
        ("BINANCE", "SPOT", VENUE_BINANCE_GLOBAL_SPOT),
        ("binance_tr", "spot", VENUE_BINANCE_TR_SPOT),
    ],
)
def test_exchange_and_market_resolve_the_served_venue(exchange: str, market: str, expected: str) -> None:
    assert venue_from_exchange_and_market(exchange, market) == expected


def test_market_type_distinguishes_venues_on_the_same_exchange() -> None:
    """Spot and perp are different books — the "Spot İşlem"/futures bug."""
    assert venue_from_exchange_and_market("binance", "spot") != venue_from_exchange_and_market("binance", "futures")


def test_unknown_exchange_market_pair_raises() -> None:
    with pytest.raises(UnknownVenueError):
        venue_from_exchange_and_market("binance", "options")


def test_normalize_accepts_known_and_rejects_typos() -> None:
    assert normalize_venue("  Binance-Global-Perp ") == VENUE_BINANCE_GLOBAL_PERP
    with pytest.raises(UnknownVenueError):
        normalize_venue("binance-global-perps")  # trailing s


def test_all_known_venues_normalize_to_themselves() -> None:
    for venue in KNOWN_VENUES:
        assert normalize_venue(venue) == venue


def test_equity_venue_classification() -> None:
    assert is_equity_venue_id(VENUE_ALPACA_EQUITY) is True
    assert is_equity_venue_id(VENUE_BINANCE_GLOBAL_PERP) is False


def test_symbol_shape_picks_the_equity_venue() -> None:
    """A plain ticker can only be equities, whatever the crypto default is."""
    assert venue_for_symbol("AAPL") == VENUE_ALPACA_EQUITY
    assert venue_for_symbol("AAPL", crypto_default=VENUE_BINANCE_TR_SPOT) == VENUE_ALPACA_EQUITY


def test_pairs_take_the_callers_crypto_default() -> None:
    assert venue_for_symbol("BTC-USDT") == LEGACY_CRYPTO_VENUE
    assert venue_for_symbol("BTC-USDT", crypto_default=VENUE_BINANCE_GLOBAL_SPOT) == VENUE_BINANCE_GLOBAL_SPOT


def test_bad_crypto_default_raises_rather_than_silently_defaulting() -> None:
    with pytest.raises(UnknownVenueError):
        venue_for_symbol("BTC-USDT", crypto_default="not-a-venue")


# --- Bybit / OKX identities (V5) --------------------------------------------
#
# A venue can be NAMED long before it can be traded. Keeping identity and
# tradeability apart is what lets the id land in config, the UI picker and
# position keys while the adapter is still being written — and what stops an
# order from quietly reaching the mock-adapter fallback in the meantime.


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("bybit", VENUE_BYBIT_PERP),
        ("bybit_spot", VENUE_BYBIT_SPOT),
        ("bybit-spot", VENUE_BYBIT_SPOT),
        ("okx", VENUE_OKX_PERP),
        ("okx_spot", VENUE_OKX_SPOT),
        ("OKX", VENUE_OKX_PERP),
    ],
)
def test_bybit_and_okx_labels_map(label: str, expected: str) -> None:
    assert venue_from_exchange_label(label) == expected


@pytest.mark.parametrize(
    ("venue", "market"),
    [
        (VENUE_BYBIT_SPOT, "spot"),
        (VENUE_BYBIT_PERP, "futures"),
        (VENUE_OKX_SPOT, "spot"),
        (VENUE_OKX_PERP, "futures"),
    ],
)
def test_new_venues_declare_their_market(venue: str, market: str) -> None:
    """An adapter built for the wrong market compares a spot book against a
    futures account — the bug V3b fixed in reconciliation."""
    assert env_market_type(venue) == market


def test_every_named_venue_now_has_an_adapter() -> None:
    """As of 2026-08-09 the set is empty — TR was the last one.

    The *separation* is still the invariant, not the current emptiness: a new
    exchange identity lands in VENUES_WITHOUT_ADAPTER first (so it can appear in
    config, the UI picker and position keys), and only leaves once its adapter
    exists. This asserts the state; ``test_named_venue_without_an_adapter_is_not
    _tradeable`` below asserts the mechanism still works when the set is not
    empty."""
    assert not VENUES_WITHOUT_ADAPTER, "TR was the last venue without an adapter"
    for venue in KNOWN_VENUES:
        assert has_execution_adapter(venue) is True


def test_named_venue_without_an_adapter_is_not_tradeable() -> None:
    """The mechanism, independent of which venues currently lack an adapter —
    otherwise this coverage would have disappeared the moment the set emptied."""
    import platform_models.venue as venue_module

    original = venue_module.VENUES_WITHOUT_ADAPTER
    try:
        venue_module.VENUES_WITHOUT_ADAPTER = frozenset({VENUE_BINANCE_TR_SPOT})
        assert has_execution_adapter(VENUE_BINANCE_TR_SPOT) is False
        assert has_execution_adapter(VENUE_BINANCE_GLOBAL_PERP) is True
    finally:
        venue_module.VENUES_WITHOUT_ADAPTER = original


def test_bybit_and_okx_became_tradeable_once_their_adapters_landed() -> None:
    """Removing a venue from VENUES_WITHOUT_ADAPTER is the switch that opens it
    to orders — flipped only when the adapter exists."""
    for venue in (VENUE_BYBIT_SPOT, VENUE_BYBIT_PERP, VENUE_OKX_SPOT, VENUE_OKX_PERP):
        assert has_execution_adapter(venue) is True


def test_binance_global_venues_are_tradeable() -> None:
    assert has_execution_adapter(VENUE_BINANCE_GLOBAL_PERP) is True
    assert has_execution_adapter(VENUE_BINANCE_GLOBAL_SPOT) is True
