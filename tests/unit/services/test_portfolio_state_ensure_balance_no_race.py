"""Unit test for portfolio-state-svc's race-free initial-balance ensure.

Pins the contract that ``_ensure_initial_balance`` issues a single
``INSERT … ON CONFLICT (environment) DO NOTHING`` rather than the
read-then-write pattern that previously crashed the service on
startup whenever the PORTFOLIO JetStream had buffered balance events
for the env being bootstrapped (visible across multiple supervised-
testnet operator sessions: portfolio-state-svc died with
``UniqueViolationError: balances_environment_key`` because the
durable consumer's hydration upserted the row in the gap between
``_get_balance`` returning ``None`` and ``session.add`` flushing).

We don't spin up a real PostgreSQL here. Instead we capture the
executed SQL statement via a fake session and assert its compiled
shape — fast, deterministic, and pinned to exactly the property
that prevents the race.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

_APPS = Path(__file__).resolve().parents[3] / "apps"
for src in [
    _APPS / "portfolio-state-svc" / "src",
]:
    if str(src) not in sys.path:
        sys.path.insert(0, str(src))

from portfolio_state_svc.config import PortfolioStateSettings  # noqa: E402
from portfolio_state_svc.service import PortfolioStateService  # noqa: E402


class _FakeResult:
    """Stand-in for SQLAlchemy ``Result``; ``rowcount`` mirrors a real INSERT."""

    def __init__(self, rowcount: int = 1) -> None:
        self.rowcount = rowcount


class _FakeSession:
    """Captures ``execute`` calls so the test can inspect the SQL emitted."""

    def __init__(self) -> None:
        self.executed: list[Any] = []

    async def execute(self, stmt: Any) -> _FakeResult:
        self.executed.append(stmt)
        return _FakeResult(rowcount=1)

    # The real session is also used as `session.add(...)` in the
    # OLD pattern; track that path too so we can assert it's NOT used.
    def add(self, _: Any) -> None:  # pragma: no cover — must not be called
        raise AssertionError(
            "session.add was called — the fix must use INSERT … ON CONFLICT, not the read-then-add race pattern."
        )

    async def __aenter__(self) -> _FakeSession:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None


def _make_service() -> PortfolioStateService:
    settings = PortfolioStateSettings()
    return PortfolioStateService(settings=settings, redis_client=None)


@pytest.fixture
def fake_session(monkeypatch: pytest.MonkeyPatch) -> _FakeSession:
    """Replace ``get_session`` so ``_ensure_initial_balance`` writes to a capture."""
    session = _FakeSession()

    def _get_session():  # mimics the existing async context-manager helper
        return session

    monkeypatch.setattr(
        "portfolio_state_svc.service.get_session",
        _get_session,
    )
    return session


@pytest.mark.asyncio
@pytest.mark.unit
async def test_ensure_initial_balance_uses_insert_on_conflict_do_nothing(
    fake_session: _FakeSession,
) -> None:
    """Method must emit exactly one INSERT … ON CONFLICT … DO NOTHING.

    Two properties pinned at once:
    * One execute call (no separate SELECT — that's the racy half of
      the previous read-then-write pattern).
    * Compiled SQL contains the ``ON CONFLICT`` + ``DO NOTHING`` clause
      keyed on the ``environment`` column. Without this, two concurrent
      callers (the lifespan bootstrap + the NATS handler hydrating
      from the durable consumer) race on the unique index.
    """
    svc = _make_service()
    await svc._ensure_initial_balance("paper")

    assert len(fake_session.executed) == 1, (
        f"expected exactly one execute() call (no read-before-write), got {len(fake_session.executed)}"
    )

    stmt = fake_session.executed[0]
    compiled = str(stmt.compile(compile_kwargs={"literal_binds": True})).upper()

    assert "INSERT INTO" in compiled
    assert "ON CONFLICT" in compiled, f"compiled SQL missing ON CONFLICT clause:\n{compiled}"
    assert "DO NOTHING" in compiled, f"compiled SQL missing DO NOTHING clause:\n{compiled}"
    assert "ENVIRONMENT" in compiled, f"compiled SQL doesn't reference the environment conflict column:\n{compiled}"


@pytest.mark.asyncio
@pytest.mark.unit
async def test_ensure_initial_balance_is_safe_to_call_twice(
    fake_session: _FakeSession,
) -> None:
    """Two consecutive calls must not raise.

    With ON CONFLICT DO NOTHING the second call is a no-op at the DB
    level; the fake session here just verifies the call surface is
    idempotent and doesn't crash.
    """
    svc = _make_service()
    await svc._ensure_initial_balance("paper")
    await svc._ensure_initial_balance("paper")
    # Both invocations executed exactly once each — SELECT → INSERT
    # patterns would have surfaced as 4 calls (2 SELECT + 2 INSERT)
    # plus a session.add raising via the fake.
    assert len(fake_session.executed) == 2


@pytest.mark.asyncio
@pytest.mark.unit
async def test_ensure_initial_balance_seeds_the_documented_initial_equity(
    fake_session: _FakeSession,
) -> None:
    """The seeded row carries the canonical initial equity ($100k).

    Locks the operator-facing default so a future regression that
    changes the bootstrap balance trips this test rather than silently
    altering paper-mode portfolio analytics.
    """
    svc = _make_service()
    await svc._ensure_initial_balance("paper")

    stmt = fake_session.executed[0]
    compiled = str(stmt.compile(compile_kwargs={"literal_binds": True}))
    # _INITIAL_EQUITY in service.py is 100000
    assert "100000" in compiled, f"compiled SQL missing initial equity literal:\n{compiled}"
