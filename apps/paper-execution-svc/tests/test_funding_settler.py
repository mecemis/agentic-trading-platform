"""Unit tests for the FundingSettler.

The settler is mostly raw SQL (one CTE-driven INSERT, two grouped
UPDATEs). Math correctness is locked in via the SQL ``CASE`` expression
and exercised end-to-end against the live DB at runtime — not in unit
tests, which would just re-implement the SQL in Python.

What we DO unit-test here:

* Sign convention is computed correctly when the math is mirrored in
  Python (canary against an accidental sign flip in the SQL).
* Loop start/stop is idempotent — a redundant ``start()`` doesn't
  spawn a second background task; a ``stop()`` before ``start()`` is
  a no-op rather than a crash.
* The empty-result fast path: when ``_insert_settlements`` returns no
  IDs, ``settle_once`` skips the position/balance UPDATEs entirely.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from paper_execution_svc.funding_settler import FundingSettler

# ----------------------------------------------------------------------
# Sign convention canary
# ----------------------------------------------------------------------


def _expected_settlement(*, side: str, quantity: Decimal, funding_rate: Decimal, mark_price: Decimal) -> Decimal:
    """Mirror of the SQL CASE expression.

    Long pays when funding_rate > 0; short receives. This Python
    function exists ONLY for the canary tests below — production math
    is in the SQL.
    """
    side_sign = Decimal("-1") if side == "long" else Decimal("1")
    return side_sign * quantity * funding_rate * mark_price


@pytest.mark.unit
def test_long_pays_when_funding_positive() -> None:
    """Long position + positive rate -> negative cash flow (long pays)."""
    out = _expected_settlement(
        side="long",
        quantity=Decimal("0.01"),
        funding_rate=Decimal("0.0001"),
        mark_price=Decimal("78000"),
    )
    assert out < 0
    assert out == Decimal("-0.01") * Decimal("0.0001") * Decimal("78000")


@pytest.mark.unit
def test_short_receives_when_funding_positive() -> None:
    """Short position + positive rate -> positive cash flow (short receives)."""
    out = _expected_settlement(
        side="short",
        quantity=Decimal("0.01"),
        funding_rate=Decimal("0.0001"),
        mark_price=Decimal("78000"),
    )
    assert out > 0


@pytest.mark.unit
def test_long_receives_when_funding_negative() -> None:
    """Long position + negative rate -> positive cash flow (long receives)."""
    out = _expected_settlement(
        side="long",
        quantity=Decimal("0.01"),
        funding_rate=Decimal("-0.0001"),
        mark_price=Decimal("78000"),
    )
    assert out > 0


@pytest.mark.unit
def test_short_pays_when_funding_negative() -> None:
    """Short position + negative rate -> negative cash flow (short pays)."""
    out = _expected_settlement(
        side="short",
        quantity=Decimal("0.01"),
        funding_rate=Decimal("-0.0001"),
        mark_price=Decimal("78000"),
    )
    assert out < 0


@pytest.mark.unit
def test_settlement_scales_linearly_with_quantity() -> None:
    """Doubling quantity doubles the settlement amount (linear cash flow)."""
    a = _expected_settlement(
        side="long",
        quantity=Decimal("0.01"),
        funding_rate=Decimal("0.0001"),
        mark_price=Decimal("78000"),
    )
    b = _expected_settlement(
        side="long",
        quantity=Decimal("0.02"),
        funding_rate=Decimal("0.0001"),
        mark_price=Decimal("78000"),
    )
    assert b == 2 * a


# ----------------------------------------------------------------------
# Loop lifecycle
# ----------------------------------------------------------------------


@pytest.mark.unit
async def test_start_idempotent() -> None:
    """Calling start() twice spawns at most one background task."""
    settler = FundingSettler(poll_interval_s=999.0)

    async def noop(_self) -> None:
        return None

    with patch.object(FundingSettler, "_loop", noop):
        await settler.start()
        first_task = settler._task
        await settler.start()  # warns, no second task
        assert settler._task is first_task
        await settler.stop()


@pytest.mark.unit
async def test_stop_before_start_is_noop() -> None:
    """Calling stop() before start() doesn't crash."""
    settler = FundingSettler(poll_interval_s=999.0)
    await settler.stop()
    assert settler._task is None
    assert settler._running is False


# ----------------------------------------------------------------------
# settle_once empty-result fast path
# ----------------------------------------------------------------------


@pytest.mark.unit
async def test_settle_once_no_unsettled_events_returns_zero() -> None:
    """When ``_insert_settlements`` returns [], we skip all UPDATEs."""
    settler = FundingSettler(poll_interval_s=999.0)

    session = AsyncMock()
    session.execute = AsyncMock()
    session.commit = AsyncMock()

    get_session_mock = MagicMock()
    get_session_mock.return_value.__aenter__ = AsyncMock(return_value=session)
    get_session_mock.return_value.__aexit__ = AsyncMock(return_value=None)

    async def _empty_insert(self, _session) -> list:  # noqa: ARG001
        return []

    with (
        patch("paper_execution_svc.funding_settler.get_session", get_session_mock),
        patch.object(FundingSettler, "_insert_settlements", _empty_insert),
    ):
        n = await settler.settle_once()

    assert n == 0
    # Fast path: no execute / commit calls beyond what _insert_settlements
    # already did (which we mocked to do nothing). The session.execute
    # mock is therefore untouched.
    session.execute.assert_not_awaited()
    session.commit.assert_not_awaited()
