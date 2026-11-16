"""Unit tests for the multi-venue liquidation ingester.

The load-bearing test in this file is ``test_side_conventions_are_inverted``:
Binance and Bybit report opposite meanings in their side field, and every other
guarantee here is worthless if that normalisation is wrong. A single flipped
sign would turn "shorts are being forced out" into "longs are capitulating" —
the two states the Squeeze Radar exists to tell apart.

Also pinned:
* Binance uses ``ap``/``z`` (average fill, filled accumulated) — NOT ``p``/``q``
  (bankruptcy limit price, original qty), which would overstate both price and
  size of every liquidation.
* Non-FILLED Binance partials are skipped so interim frames of one event do not
  fight the unique index.
* Bybit frames can carry several liquidations; unusable entries are skipped
  individually rather than discarding the whole frame.
* Venue-wide junk (dated delivery contracts, unknown quotes, malformed frames)
  is dropped rather than persisted under a fabricated symbol.
* The buffer sheds under backpressure and counts what it shed.
* A socket that opens and never delivers escalates instead of looking healthy.
"""

from __future__ import annotations

import json
import time
from decimal import Decimal

import pytest
from market_data_svc.binance_symbols import from_binance_symbol
from market_data_svc.liquidation_ingester import (
    LiquidationIngester,
    binance_source,
    bybit_source,
    parse_binance_force_order,
    parse_bybit_all_liquidation,
)

_TS_MS = 1717200000000  # 2024-06-01


def _binance_frame(**order_overrides: object) -> dict[str, object]:
    """A well-formed !forceOrder@arr frame with per-test overrides."""
    order: dict[str, object] = {
        "s": "BTCUSDT",
        "S": "SELL",
        "o": "LIMIT",
        "f": "IOC",
        "q": "0.020",
        "p": "9910",
        "ap": "9900",
        "X": "FILLED",
        "l": "0.014",
        "z": "0.014",
        "T": _TS_MS,
    }
    order.update(order_overrides)
    return {"e": "forceOrder", "E": _TS_MS, "o": order}


def _bybit_frame(*entries: dict[str, object]) -> dict[str, object]:
    """A well-formed allLiquidation frame carrying the given entries."""
    default: dict[str, object] = {"T": _TS_MS, "s": "BTCUSDT", "S": "Sell", "v": "0.014", "p": "9900"}
    return {
        "topic": "allLiquidation.BTCUSDT",
        "type": "snapshot",
        "ts": _TS_MS,
        "data": list(entries) or [default],
    }


# --- the one that matters ---------------------------------------------------


@pytest.mark.unit
def test_side_conventions_are_inverted_between_venues() -> None:
    """Binance ``S`` is the engine order side; Bybit ``S`` is the position side.

    Same literal string, opposite meaning. Both must normalise to the position
    that actually died.
    """
    # Binance SELL = engine sold to close => a LONG died.
    binance_sell = parse_binance_force_order(_binance_frame(S="SELL"), exchange="binance")
    assert binance_sell[0]["liquidated_position"] == "long"
    binance_buy = parse_binance_force_order(_binance_frame(S="BUY"), exchange="binance")
    assert binance_buy[0]["liquidated_position"] == "short"

    # Bybit Sell = a SHORT position died. Literally inverted from Binance.
    bybit_sell = parse_bybit_all_liquidation(
        _bybit_frame({"T": _TS_MS, "s": "BTCUSDT", "S": "Sell", "v": "1", "p": "9900"}), exchange="bybit"
    )
    assert bybit_sell[0]["liquidated_position"] == "short"
    bybit_buy = parse_bybit_all_liquidation(
        _bybit_frame({"T": _TS_MS, "s": "BTCUSDT", "S": "Buy", "v": "1", "p": "9900"}), exchange="bybit"
    )
    assert bybit_buy[0]["liquidated_position"] == "long"


# --- symbol resolution ------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize(
    ("flat", "expected"),
    [
        ("BTCUSDT", "BTC-USDT"),
        ("ETHUSDC", "ETH-USDC"),
        ("1000SHIBUSDT", "1000SHIB-USDT"),
        ("btcusdt", "BTC-USDT"),
    ],
)
def test_from_binance_symbol_resolves_known_quotes(flat: str, expected: str) -> None:
    assert from_binance_symbol(flat) == expected


@pytest.mark.unit
@pytest.mark.parametrize(
    "flat",
    [
        "BTCUSDT_250926",  # dated delivery contract, not a perp
        "BTCETH",  # no known quote suffix
        "USDT",  # quote with no base
        "",
    ],
)
def test_from_binance_symbol_rejects_unresolvable(flat: str) -> None:
    assert from_binance_symbol(flat) is None


# --- Binance frame parsing --------------------------------------------------


@pytest.mark.unit
def test_binance_uses_average_price_and_filled_qty() -> None:
    rows = parse_binance_force_order(_binance_frame(), exchange="binance")
    assert len(rows) == 1
    # ap=9900 not p=9910; z=0.014 not q=0.020.
    assert rows[0]["price"] == Decimal("9900")
    assert rows[0]["qty"] == Decimal("0.014")
    assert rows[0]["symbol"] == "BTC-USDT"
    assert rows[0]["ts_ms"] == _TS_MS
    assert rows[0]["exchange"] == "binance"


@pytest.mark.unit
@pytest.mark.parametrize("status", ["NEW", "PARTIALLY_FILLED", "CANCELED"])
def test_binance_skips_non_filled_states(status: str) -> None:
    assert parse_binance_force_order(_binance_frame(X=status), exchange="binance") == []


@pytest.mark.unit
@pytest.mark.parametrize(
    "overrides",
    [
        {"s": "BTCUSDT_250926"},  # delivery contract
        {"S": "HOLD"},  # impossible side
        {"ap": "0"},  # zero price
        {"z": "0"},  # zero fill
        {"ap": "not-a-number"},
        {"T": "not-a-timestamp"},
    ],
)
def test_binance_rejects_unusable_frames(overrides: dict[str, object]) -> None:
    assert parse_binance_force_order(_binance_frame(**overrides), exchange="binance") == []


@pytest.mark.unit
@pytest.mark.parametrize("payload", [{}, {"o": "not-a-dict"}, {"e": "forceOrder"}])
def test_binance_rejects_malformed_payloads(payload: dict[str, object]) -> None:
    assert parse_binance_force_order(payload, exchange="binance") == []


# --- Bybit frame parsing ----------------------------------------------------


@pytest.mark.unit
def test_bybit_parses_multiple_entries_per_frame() -> None:
    frame = _bybit_frame(
        {"T": _TS_MS, "s": "BTCUSDT", "S": "Sell", "v": "1.5", "p": "9900"},
        {"T": _TS_MS + 1, "s": "ETHUSDT", "S": "Buy", "v": "10", "p": "3000"},
    )
    rows = parse_bybit_all_liquidation(frame, exchange="bybit")
    assert [r["symbol"] for r in rows] == ["BTC-USDT", "ETH-USDT"]
    assert rows[0]["qty"] == Decimal("1.5")
    assert rows[1]["price"] == Decimal("3000")
    assert rows[1]["ts_ms"] == _TS_MS + 1


@pytest.mark.unit
def test_bybit_skips_only_the_bad_entry() -> None:
    """One malformed entry must not discard its healthy neighbours."""
    frame = _bybit_frame(
        {"T": _TS_MS, "s": "BTCUSDT", "S": "Sell", "v": "1", "p": "9900"},
        {"T": _TS_MS, "s": "BTCUSDT", "S": "Sell", "v": "0", "p": "9900"},  # zero size
        {"T": _TS_MS, "s": "NOTAPAIR", "S": "Buy", "v": "1", "p": "1"},  # unresolvable
        {"T": _TS_MS, "s": "ETHUSDT", "S": "Buy", "v": "2", "p": "3000"},
    )
    rows = parse_bybit_all_liquidation(frame, exchange="bybit")
    assert [r["symbol"] for r in rows] == ["BTC-USDT", "ETH-USDT"]


@pytest.mark.unit
@pytest.mark.parametrize("payload", [{}, {"data": "not-a-list"}, {"data": [42]}, {"topic": "x"}])
def test_bybit_rejects_malformed_payloads(payload: dict[str, object]) -> None:
    assert parse_bybit_all_liquidation(payload, exchange="bybit") == []


# --- source construction ----------------------------------------------------


@pytest.mark.unit
def test_bybit_source_chunks_subscriptions_and_flattens_symbols() -> None:
    symbols = [f"SYM{i}-USDT" for i in range(23)]
    source = bybit_source(lambda: symbols)
    assert source.exchange == "bybit"
    frames = source.subscribe_frames(source.symbols())
    # 23 topics at 10 per frame => 3 frames.
    assert len(frames) == 3
    topics = [t for frame in frames for t in json.loads(frame)["args"]]
    assert len(topics) == 23
    assert topics[0] == "allLiquidation.SYM0USDT"  # dash stripped for the venue


@pytest.mark.unit
def test_bybit_source_reads_the_universe_lazily() -> None:
    """The scan universe is refreshed daily; a subscription resolved once at
    construction would keep watching yesterday's symbols forever."""
    universe = ["BTC-USDT"]
    source = bybit_source(lambda: universe)
    assert source.symbols() == ("BTC-USDT",)
    universe.append("ETH-USDT")
    assert source.symbols() == ("BTC-USDT", "ETH-USDT")


@pytest.mark.unit
def test_bybit_source_dedupes_the_universe() -> None:
    source = bybit_source(lambda: ["BTC-USDT", "ETH-USDT", "BTC-USDT"])
    assert source.symbols() == ("BTC-USDT", "ETH-USDT")


@pytest.mark.unit
def test_binance_source_sends_no_subscribe_frames() -> None:
    source = binance_source()
    assert source.exchange == "binance"
    assert source.symbols() == ()
    assert source.subscribe_frames(()) == ()
    assert source.url.endswith("/ws/!forceOrder@arr")


@pytest.mark.unit
async def test_resubscribe_closes_the_socket_when_the_universe_moves() -> None:
    """Bybit has no 'replace my subscriptions' verb, so a changed universe has
    to drop the connection and let the stream loop resubscribe."""

    class _FakeWs:
        def __init__(self) -> None:
            self.closed = False

        async def close(self) -> None:
            self.closed = True

    universe = ["BTC-USDT"]
    ingester = LiquidationIngester(source=bybit_source(lambda: universe))
    ws = _FakeWs()
    ingester._ws = ws
    ingester._subscribed = ("BTC-USDT",)

    await ingester._resubscribe_if_universe_changed()
    assert ws.closed is False  # unchanged universe must not churn the socket

    universe.append("ETH-USDT")
    await ingester._resubscribe_if_universe_changed()
    assert ws.closed is True


@pytest.mark.unit
async def test_resubscribe_ignores_a_momentarily_empty_universe() -> None:
    """A universe refresh that transiently returns nothing must not tear down a
    healthy subscription."""

    class _FakeWs:
        def __init__(self) -> None:
            self.closed = False

        async def close(self) -> None:
            self.closed = True

    ingester = LiquidationIngester(source=bybit_source(lambda: []))
    ws = _FakeWs()
    ingester._ws = ws
    ingester._subscribed = ("BTC-USDT",)
    await ingester._resubscribe_if_universe_changed()
    assert ws.closed is False


# --- buffering / backpressure ----------------------------------------------


def _bybit_raw() -> str:
    return json.dumps(_bybit_frame())


@pytest.mark.unit
def test_on_message_buffers_valid_frames() -> None:
    ingester = LiquidationIngester(source=bybit_source(lambda: ["BTC-USDT"]))
    ingester._on_message(_bybit_raw())
    assert len(ingester._buffer) == 1


@pytest.mark.unit
def test_on_message_survives_garbage() -> None:
    ingester = LiquidationIngester(source=bybit_source(lambda: ["BTC-USDT"]))
    for raw in ("not json", "[]", "null", '{"data": 5}'):
        ingester._on_message(raw)
    assert ingester._buffer == []


@pytest.mark.unit
def test_subscribe_ack_counts_as_liveness_but_yields_no_rows() -> None:
    ingester = LiquidationIngester(source=bybit_source(lambda: ["BTC-USDT"]))
    ingester._on_message('{"op":"subscribe","success":true,"ret_msg":""}')
    assert ingester._buffer == []
    assert ingester._frames_seen == 1


@pytest.mark.unit
def test_buffer_sheds_and_counts_under_backpressure() -> None:
    ingester = LiquidationIngester(source=bybit_source(lambda: ["BTC-USDT"]), max_buffer=2)
    for _ in range(5):
        ingester._on_message(_bybit_raw())
    assert len(ingester._buffer) == 2
    assert ingester._dropped == 3


# --- silent-socket detection ------------------------------------------------


@pytest.mark.unit
def test_silence_check_fires_once_after_threshold() -> None:
    """A socket that opens and never delivers must escalate, not look healthy."""
    ingester = LiquidationIngester(source=bybit_source(lambda: ["BTC-USDT"]), silence_alert_s=60.0)
    ingester._last_frame_monotonic = time.monotonic() - 120.0

    ingester._check_silence()
    assert ingester._silence_reported is True

    ingester._check_silence()  # must not re-report on every flush tick
    assert ingester._silence_reported is True


@pytest.mark.unit
def test_silence_check_quiet_before_threshold() -> None:
    ingester = LiquidationIngester(source=bybit_source(lambda: ["BTC-USDT"]), silence_alert_s=900.0)
    ingester._last_frame_monotonic = time.monotonic() - 10.0
    ingester._check_silence()
    assert ingester._silence_reported is False


@pytest.mark.unit
def test_frame_arrival_clears_silence_flag() -> None:
    ingester = LiquidationIngester(source=bybit_source(lambda: ["BTC-USDT"]), silence_alert_s=60.0)
    ingester._last_frame_monotonic = time.monotonic() - 120.0
    ingester._check_silence()
    assert ingester._silence_reported is True

    ingester._on_message(_bybit_raw())
    assert ingester._silence_reported is False
    assert ingester._frames_seen == 1
