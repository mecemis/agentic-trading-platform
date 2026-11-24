"""Tests for trailing_stop_state initialization on position open events.

Covers:
  - PositionUpdatedPayload accepts the three new optional fields
  - _maybe_build_trailing_state pure helper: all guard conditions + happy path
"""

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from portfolio_state_svc.service import _maybe_build_trailing_state

from platform_events.payloads.portfolio import PositionUpdatedPayload


def _build_payload(**overrides) -> PositionUpdatedPayload:
    base: dict = dict(
        position_id="pos-test-1",
        symbol="BTC-USDT",
        side="long",
        quantity=Decimal("0.003"),
        entry_price=Decimal("78000"),
        current_price=Decimal("78000"),
        unrealised_pnl=Decimal("0"),
        realised_pnl=Decimal("0"),
        strategy_id="example-tsmom-v1-mop-v1",
        environment="paper",
        updated_at=datetime.now(UTC),
    )
    base.update(overrides)
    return PositionUpdatedPayload(**base)


# ---------------------------------------------------------------------------
# Payload field acceptance
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_payload_accepts_new_fields() -> None:
    payload = _build_payload(
        exit_method="trailing_with_signal_flip",
        trail_atr_mult=2.0,
        atr_at_entry=Decimal("500"),
    )
    assert payload.exit_method == "trailing_with_signal_flip"
    assert payload.trail_atr_mult == 2.0
    assert payload.atr_at_entry == Decimal("500")


@pytest.mark.unit
def test_payload_new_fields_default_none() -> None:
    payload = _build_payload()
    assert payload.exit_method is None
    assert payload.trail_atr_mult is None
    assert payload.atr_at_entry is None


# ---------------------------------------------------------------------------
# _maybe_build_trailing_state happy path
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_trailing_state_built_for_long_open_with_trailing_exit() -> None:
    payload = _build_payload(
        side="long",
        entry_price=Decimal("78000"),
        exit_method="trailing_with_signal_flip",
        trail_atr_mult=2.0,
        atr_at_entry=Decimal("500"),
    )
    state = _maybe_build_trailing_state(payload, now_iso="2026-05-18T00:00:00Z")
    assert state is not None
    assert state["high_water_mark"] == "78000"
    assert state["current_trail_price"] == "77000"  # 78000 - 2*500
    assert state["atr_at_entry"] == "500"
    assert state["trail_atr_mult"] == 2.0
    assert state["activated_at_iso"] == "2026-05-18T00:00:00Z"


@pytest.mark.unit
def test_trailing_state_built_for_short_open() -> None:
    payload = _build_payload(
        side="short",
        entry_price=Decimal("78000"),
        exit_method="trailing_fixed_atr",
        trail_atr_mult=1.5,
        atr_at_entry=Decimal("400"),
    )
    state = _maybe_build_trailing_state(payload, now_iso="2026-05-18T00:00:00Z")
    assert state is not None
    assert state["high_water_mark"] == "78000"
    assert state["current_trail_price"] == "78600"  # 78000 + 1.5*400


# ---------------------------------------------------------------------------
# _maybe_build_trailing_state guard conditions — all must return None
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_trailing_state_skipped_for_flat_side() -> None:
    payload = _build_payload(
        side="flat",
        exit_method="trailing_with_signal_flip",
        trail_atr_mult=2.0,
        atr_at_entry=Decimal("500"),
    )
    state = _maybe_build_trailing_state(payload, now_iso="2026-05-18T00:00:00Z")
    assert state is None


@pytest.mark.unit
def test_trailing_state_skipped_for_non_trailing_exit() -> None:
    payload = _build_payload(
        side="long",
        exit_method="fixed_sl_tp",
        trail_atr_mult=2.0,
        atr_at_entry=Decimal("500"),
    )
    state = _maybe_build_trailing_state(payload, now_iso="2026-05-18T00:00:00Z")
    assert state is None


@pytest.mark.unit
def test_trailing_state_skipped_when_exit_method_is_none() -> None:
    payload = _build_payload(
        side="long",
        exit_method=None,
        trail_atr_mult=2.0,
        atr_at_entry=Decimal("500"),
    )
    state = _maybe_build_trailing_state(payload, now_iso="2026-05-18T00:00:00Z")
    assert state is None


@pytest.mark.unit
def test_trailing_state_skipped_when_atr_missing() -> None:
    payload = _build_payload(
        side="long",
        exit_method="trailing_with_signal_flip",
        trail_atr_mult=2.0,
        atr_at_entry=None,
    )
    state = _maybe_build_trailing_state(payload, now_iso="2026-05-18T00:00:00Z")
    assert state is None


@pytest.mark.unit
def test_trailing_state_skipped_when_mult_missing() -> None:
    payload = _build_payload(
        side="long",
        exit_method="trailing_with_signal_flip",
        trail_atr_mult=None,
        atr_at_entry=Decimal("500"),
    )
    state = _maybe_build_trailing_state(payload, now_iso="2026-05-18T00:00:00Z")
    assert state is None
