"""The agenda window reaches backward on purpose.

Nasdaq drops a date once it has passed. A report day not captured while it is
still upcoming is gone, and with it the ability to ask later what the stock did
on it — which is the whole point of storing a calendar rather than proxying one.
"""

from __future__ import annotations

from datetime import date

import pytest
from market_data_svc.equity_calendar.ingester import EquityCalendarIngester

pytestmark = pytest.mark.unit

TODAY = date(2026, 8, 20)  # a Thursday


def test_the_window_spans_both_sides_of_today() -> None:
    window = EquityCalendarIngester(days_back=3, days_forward=5)._window(TODAY)
    assert window[0] == date(2026, 8, 17)
    assert window[-1] == date(2026, 8, 25)
    assert TODAY in window


def test_a_zero_backward_window_still_includes_today() -> None:
    window = EquityCalendarIngester(days_back=0, days_forward=2)._window(TODAY)
    assert window == [date(2026, 8, 20), date(2026, 8, 21), date(2026, 8, 22)]


@pytest.mark.asyncio
async def test_weekends_are_not_requested() -> None:
    """Neither feed has rows on a Saturday: a third of the requests for nothing."""
    ingester = EquityCalendarIngester(days_back=0, days_forward=6)
    requested: list[date] = []

    class _Client:
        async def __aenter__(self) -> _Client:
            return self

        async def __aexit__(self, *_: object) -> None:
            return None

    from market_data_svc.equity_calendar import ingester as module

    async def _fetch(_client: object, *, day: date) -> list[object]:
        requested.append(day)
        return []

    async def _no_history(_today: date) -> int:
        return 0

    class _Session:
        async def __aenter__(self) -> _Session:
            return self

        async def __aexit__(self, *_: object) -> None:
            return None

        async def commit(self) -> None:
            return None

    async def _noop_upsert(_session: object, *, events: list[object], now: object) -> int:
        return len(events)

    import unittest.mock as mock

    with (
        mock.patch.object(module.httpx, "AsyncClient", lambda **_: _Client()),
        mock.patch.object(module.nasdaq, "fetch_earnings", _fetch),
        mock.patch.object(module.nasdaq, "fetch_dividends", _fetch),
        mock.patch.object(module, "get_session", lambda: _Session()),
        mock.patch.object(module.repository, "upsert_earnings", _noop_upsert),
        mock.patch.object(module.repository, "upsert_dividends", _noop_upsert),
        mock.patch.object(module, "get_clock", lambda: type("C", (), {"now": staticmethod(lambda: _Now())})()),
        # This test is about which DAYS get requested; the history pass that
        # follows the day loop has its own tests and needs a real session.
        mock.patch.object(ingester, "refresh_history", _no_history),
    ):
        ingester._request_spacing_s = 0
        await ingester.run_once()

    assert all(day.weekday() < 5 for day in requested)
    assert date(2026, 8, 22) not in requested  # Saturday
    assert date(2026, 8, 21) in requested  # Friday


class _Now:
    @staticmethod
    def date() -> date:
        return TODAY
