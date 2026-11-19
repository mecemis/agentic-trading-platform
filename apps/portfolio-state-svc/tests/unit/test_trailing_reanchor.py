"""Repairing ATR trailing stops that are tighter than market noise.

`atr_at_entry` is snapshotted upstream by strategy-decision-agent. On the live
book it landed at 0.02%–0.2% of price — a 2x multiple of that is a stop an order
of magnitude tighter than a minute of normal movement, so the position exits on
noise rather than on trend. Concretely, on 2026-08-22 tsmom-btc trailed $33
behind the high while BTC's last hour spanned $421.

These pin the repair: reset the ATR to the documented `entry_price × 2.5%`
fallback the multipliers were tuned against, and leave everything else alone.
"""

from decimal import Decimal

import pytest
from portfolio_state_svc.watchdog.trailing import (
    initialize_trailing_state,
    reanchor_atr_trailing_state,
)

PCT = Decimal("2.5")


def _atr_state(*, side: str = "long", atr: str, hwm: str) -> dict:
    state = initialize_trailing_state(
        side=side,  # type: ignore[arg-type]
        entry_price=Decimal(hwm),
        atr=Decimal(atr),
        trail_atr_mult=2.0,
        now_iso="2026-06-30T00:00:00Z",
    )
    return state


def test_a_noise_tight_trail_is_widened_to_the_documented_fallback():
    """The live tsmom-btc case, in miniature."""
    state = _atr_state(atr="16.52", hwm="62000")
    repaired = reanchor_atr_trailing_state(
        state=state,
        side="long",
        entry_price=Decimal("62000"),
        current_price=Decimal("77031"),
        atr_pct_of_entry=PCT,
    )
    assert repaired is not None
    # ATR becomes 2.5% of entry; the 2x multiplier then gives a 5%-of-entry trail.
    assert Decimal(repaired["atr_at_entry"]) == Decimal("1550")
    assert Decimal(repaired["high_water_mark"]) == Decimal("77031")
    assert Decimal(repaired["current_trail_price"]) == Decimal("77031") - Decimal("3100")


def test_the_multiplier_is_left_alone():
    """Only the mis-scaled input is repaired, not the tuned parameter."""
    state = _atr_state(atr="16.52", hwm="62000")
    repaired = reanchor_atr_trailing_state(
        state=state,
        side="long",
        entry_price=Decimal("62000"),
        current_price=Decimal("77031"),
        atr_pct_of_entry=PCT,
    )
    assert repaired is not None
    assert repaired["trail_atr_mult"] == state["trail_atr_mult"]
    assert repaired["activated_at_iso"] == state["activated_at_iso"]


def test_a_bps_trail_is_never_touched():
    """Manual orders are proportional by construction — nothing to repair."""
    state = initialize_trailing_state(
        side="long",
        entry_price=Decimal("100"),
        trail_distance_bps=300,
        now_iso="2026-08-22T00:00:00Z",
    )
    assert (
        reanchor_atr_trailing_state(
            state=state,
            side="long",
            entry_price=Decimal("100"),
            current_price=Decimal("120"),
            atr_pct_of_entry=PCT,
        )
        is None
    )


def test_a_state_with_no_atr_is_left_alone():
    """Nothing to rescale, and inventing one would invent a stop."""
    assert (
        reanchor_atr_trailing_state(
            state={"high_water_mark": "100", "trail_atr_mult": 2.0},
            side="long",
            entry_price=Decimal("100"),
            current_price=Decimal("120"),
            atr_pct_of_entry=PCT,
        )
        is None
    )


def test_a_stale_high_water_mark_advances_to_the_current_price():
    """The watchdog would do this on the next tick anyway; be self-consistent now."""
    state = _atr_state(atr="16.52", hwm="62000")
    repaired = reanchor_atr_trailing_state(
        state=state,
        side="long",
        entry_price=Decimal("62000"),
        current_price=Decimal("77031"),
        atr_pct_of_entry=PCT,
    )
    assert repaired is not None
    assert Decimal(repaired["high_water_mark"]) == Decimal("77031")


def test_a_high_water_mark_above_the_current_price_is_kept():
    """A real peak is information; never walk it backwards into a looser trail."""
    state = _atr_state(atr="16.52", hwm="80000")
    repaired = reanchor_atr_trailing_state(
        state=state,
        side="long",
        entry_price=Decimal("62000"),
        current_price=Decimal("77031"),
        atr_pct_of_entry=PCT,
    )
    assert repaired is not None
    assert Decimal(repaired["high_water_mark"]) == Decimal("80000")


def test_short_side_trails_above_and_takes_the_lower_high_water_mark():
    state = _atr_state(side="short", atr="16.52", hwm="62000")
    repaired = reanchor_atr_trailing_state(
        state=state,
        side="short",
        entry_price=Decimal("62000"),
        current_price=Decimal("55000"),
        atr_pct_of_entry=PCT,
    )
    assert repaired is not None
    # For a short the HWM is the best (lowest) price seen.
    assert Decimal(repaired["high_water_mark"]) == Decimal("55000")
    assert Decimal(repaired["current_trail_price"]) == Decimal("55000") + Decimal("3100")


@pytest.mark.parametrize("pct", [Decimal("1"), Decimal("2.5"), Decimal("5")])
def test_the_repaired_trail_is_always_the_multiplier_times_the_new_atr(pct: Decimal):
    state = _atr_state(atr="16.52", hwm="62000")
    repaired = reanchor_atr_trailing_state(
        state=state,
        side="long",
        entry_price=Decimal("62000"),
        current_price=Decimal("77031"),
        atr_pct_of_entry=pct,
    )
    assert repaired is not None
    expected_distance = Decimal("62000") * pct / Decimal(100) * Decimal("2.0")
    actual = Decimal(repaired["high_water_mark"]) - Decimal(repaired["current_trail_price"])
    assert actual == expected_distance


class TestFamilyDefaultRetirement:
    """Retiring a family's trailing exit has to reach positions already open.

    Changing `strategy_family_defaults` governs only what future intents carry.
    A position opened under the old default keeps `trailing_stop_state` on its
    row, so without clearing it the exit is removed for new positions only —
    the same shape as the VSC time stop, where a persisted barrier_state made
    the fix apply to future positions and nothing else.
    """

    @pytest.mark.unit
    def test_a_bps_trail_is_not_an_atr_trail_and_survives_reanchor(self):
        """Guard on the retirement path: only ATR trails are the family's."""
        manual = initialize_trailing_state(
            side="long",
            entry_price=Decimal("100"),
            trail_distance_bps=300,
            now_iso="2026-08-23T00:00:00Z",
        )
        assert (
            reanchor_atr_trailing_state(
                state=manual,
                side="long",
                entry_price=Decimal("100"),
                current_price=Decimal("120"),
                atr_pct_of_entry=PCT,
            )
            is None
        )
