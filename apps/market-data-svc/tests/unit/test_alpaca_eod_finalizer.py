"""Unit tests for AlpacaEodFinalizer (equities roadmap E1.3 + E1.8).

Pins the idempotent upsert contract:

* empty store → official bars INSERTed and published;
* store already matching (at the DB's 8-dp scale) → **zero writes,
  zero events** — the job can run any number of times;
* stored bar differs from the official one → UPDATE + re-publish for
  that symbol only;
* rounding-only differences (recomputed quote_volume beyond 8 dp)
  count as matching — no spurious daily re-emit;
* insert racing the poller's grace-tail write (uq_candle) is swallowed
  without publishing a duplicate event.

Scheduling: ``_last_finalizable_session`` returns the most recent
session whose close + delay has passed (previous trading day before
that instant, same day after; early closes shift the trigger earlier;
weekends resolve to Friday). The run loop finalizes a session exactly
once per process (memo) — verified end-to-end with a mock transport.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import httpx
import pytest
from market_data_svc.alpaca_eod import (
    AlpacaEodFinalizer,
    StoredDailyCandle,
    _matches,
)

from platform_events.payloads.market import CandleClosedPayload
from platform_models import get_calendar

_CALENDAR = get_calendar("alpaca")

# Mon 2026-07-13: regular NYSE session 13:30-20:00 UTC (EDT).
_MONDAY = date(2026, 7, 13)
_MONDAY_SESSION = _CALENDAR.session_on(_MONDAY)
assert _MONDAY_SESSION is not None
#: Daily-bar open_time = midnight America/New_York = 04:00Z in July.
_MONDAY_OPEN = datetime(2026, 7, 13, 4, 0, tzinfo=UTC)


def _bar(t: str, *, c: float = 211.7, v: int = 1_000, n: int = 50, vw: float = 211.55) -> dict[str, Any]:
    return {"t": t, "o": 211.2, "h": 212.0, "l": 210.9, "c": c, "v": v, "n": n, "vw": vw}


def _stored_matching_bar(*, close: str = "211.7") -> StoredDailyCandle:
    """Stored row equal to ``_bar()`` after the DB rounded to 8 dp."""
    return StoredDailyCandle(
        open=Decimal("211.20000000"),
        high=Decimal("212.00000000"),
        low=Decimal("210.90000000"),
        close=Decimal(close),
        volume=Decimal("1000.00000000"),
        quote_volume=Decimal("211550.00000000"),  # 1000 × 211.55
        trade_count=50,
        close_time=datetime(2026, 7, 13, 20, 0, tzinfo=UTC),
    )


class StubStore:
    def __init__(self, rows: dict[str, StoredDailyCandle] | None = None, *, insert_error: Exception | None = None):
        self.rows = rows or {}
        self.insert_error = insert_error
        self.fetch_calls: list[datetime] = []
        self.inserted: list[CandleClosedPayload] = []
        self.updated: list[CandleClosedPayload] = []

    async def fetch(self, *, open_time: datetime) -> dict[str, StoredDailyCandle]:
        self.fetch_calls.append(open_time)
        return dict(self.rows)

    async def insert(self, payload: CandleClosedPayload, *, created_at: datetime) -> None:
        if self.insert_error is not None:
            raise self.insert_error
        self.inserted.append(payload)

    async def update(self, payload: CandleClosedPayload) -> None:
        self.updated.append(payload)


class StubBus:
    def __init__(self) -> None:
        self.published: list[tuple[str, Any]] = []

    async def publish_event(self, subject: str, envelope: Any) -> None:
        self.published.append((subject, envelope))


def _make_finalizer(
    handler: Any,
    *,
    store: StubStore,
    now: datetime,
    check_interval_s: float = 0.02,
) -> tuple[AlpacaEodFinalizer, StubBus, dict[str, datetime]]:
    bus = StubBus()
    holder: dict[str, datetime] = {"now": now}
    finalizer = AlpacaEodFinalizer(
        api_key_id="test-key",
        api_secret_key="test-secret",
        symbols=["AAPL", "MSFT"],
        nats_bus=bus,  # type: ignore[arg-type] — stub implements publish_event
        trading_env="paper",
        check_interval_s=check_interval_s,
        transport=httpx.MockTransport(handler),
        now_fn=lambda: holder["now"],
        store=store,
    )
    return finalizer, bus, holder


def _bars_response(bars: dict[str, list[dict[str, Any]]]) -> httpx.Response:
    return httpx.Response(200, json={"bars": bars, "next_page_token": None})


# ----------------------------------------------------------------------
# Scheduling
# ----------------------------------------------------------------------


@pytest.mark.unit
def test_last_finalizable_session_flips_at_close_plus_delay() -> None:
    finalizer, _, _ = _make_finalizer(None, store=StubStore(), now=datetime(2026, 7, 13, 12, 0, tzinfo=UTC))

    # 20:10Z — Monday's close (20:00) + 20 min delay has NOT passed yet:
    # the most recent finalizable session is Friday 2026-07-10.
    before = finalizer._last_finalizable_session(datetime(2026, 7, 13, 20, 10, tzinfo=UTC))
    assert before is not None and before.trading_date == date(2026, 7, 10)

    # 20:25Z — past close + delay: Monday itself.
    after = finalizer._last_finalizable_session(datetime(2026, 7, 13, 20, 25, tzinfo=UTC))
    assert after is not None and after.trading_date == _MONDAY

    # Saturday resolves to Friday.
    weekend = finalizer._last_finalizable_session(datetime(2026, 7, 11, 15, 0, tzinfo=UTC))
    assert weekend is not None and weekend.trading_date == date(2026, 7, 10)


@pytest.mark.unit
def test_early_close_day_finalizes_earlier() -> None:
    # Fri 2026-11-27 (day after Thanksgiving): 13:00 EST close = 18:00 UTC.
    finalizer, _, _ = _make_finalizer(None, store=StubStore(), now=datetime(2026, 11, 27, 12, 0, tzinfo=UTC))
    at = datetime(2026, 11, 27, 18, 25, tzinfo=UTC)  # close + 20m passed
    session = finalizer._last_finalizable_session(at)
    assert session is not None
    assert session.trading_date == date(2026, 11, 27)
    assert session.is_early_close


# ----------------------------------------------------------------------
# Finalization + idempotency
# ----------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.unit
async def test_empty_store_inserts_and_publishes() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return _bars_response({"AAPL": [_bar("2026-07-13T04:00:00Z")], "MSFT": [_bar("2026-07-13T04:00:00Z", c=500.1)]})

    store = StubStore()
    finalizer, bus, _ = _make_finalizer(handler, store=store, now=datetime(2026, 7, 13, 20, 25, tzinfo=UTC))

    await finalizer.finalize_session(_MONDAY_SESSION)
    await finalizer.stop()

    assert {p.symbol for p in store.inserted} == {"AAPL", "MSFT"}
    assert store.updated == []
    assert {s for s, _ in bus.published} == {
        "market.candle.closed.AAPL.1d",
        "market.candle.closed.MSFT.1d",
    }
    # Official-bar request shape: the exact session window, 1Day frame.
    params = requests[0].url.params
    assert params["timeframe"] == "1Day"
    assert params["start"] == "2026-07-13T04:00:00Z"
    assert params["end"] == "2026-07-13T20:00:00Z"


@pytest.mark.asyncio
@pytest.mark.unit
async def test_matching_store_is_a_complete_noop() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _bars_response({"AAPL": [_bar("2026-07-13T04:00:00Z")]})

    store = StubStore({"AAPL": _stored_matching_bar()})
    finalizer, bus, _ = _make_finalizer(handler, store=store, now=datetime(2026, 7, 13, 20, 25, tzinfo=UTC))

    await finalizer.finalize_session(_MONDAY_SESSION)
    await finalizer.finalize_session(_MONDAY_SESSION)  # run twice on purpose
    await finalizer.stop()

    assert store.inserted == []
    assert store.updated == []
    assert bus.published == []


@pytest.mark.asyncio
@pytest.mark.unit
async def test_revised_bar_updates_and_republishes_only_that_symbol() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _bars_response(
            {
                "AAPL": [_bar("2026-07-13T04:00:00Z", c=212.9)],  # revised close
                "MSFT": [_bar("2026-07-13T04:00:00Z")],  # matches store
            }
        )

    store = StubStore(
        {
            "AAPL": _stored_matching_bar(),  # stored close 211.7 ≠ official 212.9
            "MSFT": _stored_matching_bar(),
        }
    )
    finalizer, bus, _ = _make_finalizer(handler, store=store, now=datetime(2026, 7, 13, 20, 25, tzinfo=UTC))

    await finalizer.finalize_session(_MONDAY_SESSION)
    await finalizer.stop()

    assert store.inserted == []
    assert [p.symbol for p in store.updated] == ["AAPL"]
    assert store.updated[0].close == Decimal("212.9")
    assert [s for s, _ in bus.published] == ["market.candle.closed.AAPL.1d"]


@pytest.mark.asyncio
@pytest.mark.unit
async def test_insert_race_with_poller_does_not_republish() -> None:
    from sqlalchemy.exc import IntegrityError

    def handler(request: httpx.Request) -> httpx.Response:
        return _bars_response({"AAPL": [_bar("2026-07-13T04:00:00Z")]})

    store = StubStore(insert_error=IntegrityError("uq_candle", None, Exception("dup")))
    finalizer, bus, _ = _make_finalizer(handler, store=store, now=datetime(2026, 7, 13, 20, 25, tzinfo=UTC))

    await finalizer.finalize_session(_MONDAY_SESSION)
    await finalizer.stop()

    assert store.inserted == []
    assert bus.published == [], "poller already published this bar — no duplicate event"


@pytest.mark.asyncio
@pytest.mark.unit
async def test_unexpected_bar_timestamp_is_skipped() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        # Friday's bar returned for a Monday finalization — must be ignored.
        return _bars_response({"AAPL": [_bar("2026-07-10T04:00:00Z")]})

    store = StubStore()
    finalizer, bus, _ = _make_finalizer(handler, store=store, now=datetime(2026, 7, 13, 20, 25, tzinfo=UTC))

    await finalizer.finalize_session(_MONDAY_SESSION)
    await finalizer.stop()

    assert store.inserted == []
    assert bus.published == []


@pytest.mark.unit
def test_matches_treats_rounding_only_diff_as_equal() -> None:
    stored = _stored_matching_bar()
    official = CandleClosedPayload(
        symbol="AAPL",
        interval="1d",
        open=Decimal("211.2"),
        high=Decimal("212.0"),
        low=Decimal("210.9"),
        close=Decimal("211.7"),
        volume=Decimal("1000"),
        # More precision than Numeric(20,8) keeps — rounds to the stored value.
        quote_volume=Decimal("211550.000000004"),
        trade_count=50,
        open_time=_MONDAY_OPEN,
        close_time=datetime(2026, 7, 13, 20, 0, tzinfo=UTC),
        exchange="alpaca",
    )
    assert _matches(stored, official)

    revised = official.model_copy(update={"close": Decimal("211.71")})
    assert not _matches(stored, revised)


# ----------------------------------------------------------------------
# Run loop
# ----------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.unit
async def test_run_loop_finalizes_a_session_exactly_once() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return _bars_response({"AAPL": [_bar("2026-07-13T04:00:00Z")], "MSFT": [_bar("2026-07-13T04:00:00Z")]})

    store = StubStore()
    finalizer, bus, _ = _make_finalizer(handler, store=store, now=datetime(2026, 7, 13, 20, 25, tzinfo=UTC))

    await finalizer.start()
    await asyncio.sleep(0.15)  # several check ticks
    await finalizer.stop()

    assert calls["n"] == 1, "memoized date must prevent re-finalization on later ticks"
    assert {p.symbol for p in store.inserted} == {"AAPL", "MSFT"}
    assert len(bus.published) == 2


@pytest.mark.asyncio
@pytest.mark.unit
async def test_run_loop_retries_after_transient_failure() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(500, json={"message": "internal"})
        return _bars_response({"AAPL": [_bar("2026-07-13T04:00:00Z")], "MSFT": [_bar("2026-07-13T04:00:00Z")]})

    store = StubStore()
    finalizer, bus, _ = _make_finalizer(handler, store=store, now=datetime(2026, 7, 13, 20, 25, tzinfo=UTC))

    await finalizer.start()
    await asyncio.sleep(0.15)
    await finalizer.stop()

    assert calls["n"] >= 2, "failed pass must not memoize the date"
    assert {p.symbol for p in store.inserted} == {"AAPL", "MSFT"}
