"""The full-rewrite schedule survives a restart.

The adjusted series is periodically re-read in full because corporate actions
rewrite the past. The marker for "when did that last happen" used to live in
memory, on the reasoning that a restart counting as a refresh boundary makes a
restart self-healing. That held while restarts were rare; once every merge
deployed the whole stack it meant a 3,737-symbol, 4.36M-row re-read per deploy —
four of them on 2026-08-19 alone, eleven minutes each, every one delaying the
sector view rebuild queued behind it.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from market_data_svc.equity_sectors.bars import EquityAdjustedBarHydrator

pytestmark = [pytest.mark.unit, pytest.mark.asyncio]

_NOW = datetime(2026, 8, 19, 12, 0, tzinfo=UTC)


class _FakeSessionCM:
    async def __aenter__(self) -> object:
        return object()

    async def __aexit__(self, *_: object) -> bool:
        return False


def _hydrator() -> EquityAdjustedBarHydrator:
    async def universe() -> list[str]:
        return ["AAPL"]

    return EquityAdjustedBarHydrator(
        api_key_id="k",
        api_secret_key="s",
        universe_source=universe,
        full_refresh_interval_days=7.0,
    )


def _stub_store(monkeypatch: Any, *, stored: datetime | None, fail: bool = False) -> dict[str, Any]:
    from market_data_svc.equity_sectors import bars

    calls: dict[str, Any] = {"written": None, "reads": 0}

    async def _read(_session: object, *, job: str) -> datetime | None:
        calls["reads"] += 1
        if fail:
            raise RuntimeError("db down")
        return stored

    async def _write(_session: object, *, job: str, at: datetime) -> None:
        calls["written"] = at

    monkeypatch.setattr(bars, "get_session", lambda: _FakeSessionCM())
    monkeypatch.setattr(bars.repository, "last_full_refresh_at", _read)
    monkeypatch.setattr(bars.repository, "record_full_refresh", _write)
    return calls


async def test_a_recent_rewrite_is_not_repeated_after_a_restart(monkeypatch: Any) -> None:
    _stub_store(monkeypatch, stored=_NOW - timedelta(days=2))
    hydrator = _hydrator()
    await hydrator._load_boundary()

    assert hydrator._needs_full_refresh(_NOW) is False


async def test_a_rewrite_older_than_the_interval_still_happens(monkeypatch: Any) -> None:
    _stub_store(monkeypatch, stored=_NOW - timedelta(days=8))
    hydrator = _hydrator()
    await hydrator._load_boundary()

    assert hydrator._needs_full_refresh(_NOW) is True


async def test_a_series_that_was_never_rewritten_gets_rewritten(monkeypatch: Any) -> None:
    _stub_store(monkeypatch, stored=None)
    hydrator = _hydrator()
    await hydrator._load_boundary()

    assert hydrator._needs_full_refresh(_NOW) is True


async def test_an_unreadable_boundary_errs_towards_doing_the_work(monkeypatch: Any) -> None:
    # A database wobble should cost one expensive-but-correct rewrite, not a
    # skipped one the series may genuinely have needed.
    _stub_store(monkeypatch, stored=_NOW, fail=True)
    hydrator = _hydrator()
    await hydrator._load_boundary()

    assert hydrator._needs_full_refresh(_NOW) is True


async def test_the_boundary_is_read_once_per_process_not_once_per_cycle(monkeypatch: Any) -> None:
    calls = _stub_store(monkeypatch, stored=_NOW - timedelta(days=1))
    hydrator = _hydrator()
    await hydrator._load_boundary()
    await hydrator._load_boundary()

    assert calls["reads"] == 1


class _NoopClient:
    async def __aenter__(self) -> _NoopClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None


async def test_a_completed_rewrite_is_recorded_so_the_next_restart_skips_it(monkeypatch: Any) -> None:
    from market_data_svc.equity_sectors import bars

    calls = _stub_store(monkeypatch, stored=None)
    monkeypatch.setattr(bars.httpx, "AsyncClient", lambda **_: _NoopClient())
    monkeypatch.setattr(bars, "get_clock", lambda: type("C", (), {"now": staticmethod(lambda: _NOW)})())

    hydrator = _hydrator()

    async def _no_fetch(*_a: object, **_k: object) -> int:
        return 0

    monkeypatch.setattr(hydrator, "_hydrate_batch", _no_fetch)
    await hydrator.run_once()

    assert calls["written"] == _NOW


async def test_an_incremental_cycle_does_not_touch_the_boundary(monkeypatch: Any) -> None:
    from market_data_svc.equity_sectors import bars

    calls = _stub_store(monkeypatch, stored=_NOW - timedelta(days=1))
    monkeypatch.setattr(bars.httpx, "AsyncClient", lambda **_: _NoopClient())
    monkeypatch.setattr(bars, "get_clock", lambda: type("C", (), {"now": staticmethod(lambda: _NOW)})())
    monkeypatch.setattr(bars.repository, "latest_bar_dates", lambda _s: _empty_cursors())

    hydrator = _hydrator()

    async def _no_fetch(*_a: object, **_k: object) -> int:
        return 0

    monkeypatch.setattr(hydrator, "_hydrate_batch", _no_fetch)
    await hydrator.run_once()

    assert calls["written"] is None


async def _empty_cursors() -> dict[str, object]:
    return {}
