"""Unit tests for the pure squeeze evidence/scoring core.

What these pin, in priority order:

1. **Direction symmetry.** A short squeeze and a long flush are the same
   mechanic mirrored. If the orientation is wrong anywhere, the surface will
   confidently report the opposite of what is happening — the single worst
   failure this feature can have.
2. **Causality.** Trailing statistics must exclude the current bar. A
   look-ahead here would make every backtest and the whole calibration
   meaningless while looking perfectly healthy.
3. **The crowding-alone guard.** Prior research (2026-07-02 L/S extremes) found
   crowded positioning predicts nothing on its own. The weights must not let a
   crowding-only symbol reach the top band.
4. **Liquidation-cluster modelling** — the arithmetic, and that already-passed
   levels stop counting as fuel.
5. Graceful degradation: missing feeds narrow the evidence, they do not crash.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta

import pytest
from market_data_svc.candle_query import CandleRow
from market_data_svc.squeeze.logic import (
    LABEL_K_ATR,
    LABEL_MIN_MOVE_PCT,
    MIN_CANDLES,
    TAPE_ANCHOR_BARS,
    FundingPoint,
    LiquidationTotals,
    OpenInterestPoint,
    SqueezeComputationError,
    causal_percentile,
    causal_zscore,
    compute_squeeze_read,
    compute_tape,
    label_squeeze_event,
    model_liquidation_fuel,
    wilder_atr,
)

_T0 = datetime(2026, 1, 1, tzinfo=UTC)


def _candles(
    count: int = 200,
    *,
    start: float = 100.0,
    drift: float = 0.0,
    spread: float = 1.0,
    volume: float = 1_000.0,
) -> list[CandleRow]:
    rows: list[CandleRow] = []
    price = start
    for i in range(count):
        price = price * (1.0 + drift)
        rows.append(
            CandleRow(
                open_time=_T0 + timedelta(hours=i),
                open=price,
                high=price + spread,
                low=price - spread,
                close=price,
                volume=volume,
                quote_volume=volume * price,
                trade_count=100,
            )
        )
    return rows


def _oi(count: int = 200, *, base: float = 1_000.0, growth: float = 0.0, price: float = 100.0, **overrides):
    points: list[OpenInterestPoint] = []
    value = base
    for i in range(count):
        value = value * (1.0 + growth)
        points.append(
            OpenInterestPoint(
                ts=_T0 + timedelta(hours=i),
                oi_base=value,
                oi_usd=value * price,
                **overrides,
            )
        )
    return points


def _funding(count: int = 30, *, rate: float = 0.0) -> list[FundingPoint]:
    return [FundingPoint(ts=_T0 + timedelta(hours=8 * i), rate=rate) for i in range(count)]


# --- causality --------------------------------------------------------------


@pytest.mark.unit
def test_causal_zscore_excludes_the_current_point() -> None:
    """Including the current point in its own mean/σ shrinks extremes — a
    silent look-ahead that flatters every extreme reading."""
    # A constant history has zero dispersion, so no z-score is definable no
    # matter how extreme the current point is. Returning a huge number here
    # (which including the current point in σ would permit) is the bug.
    assert causal_zscore([1.0] * 10 + [5.0]) is None

    # With real dispersion the current point is measured against the past only.
    series = [1.0, 2.0, 3.0, 4.0, 10.0]
    history_mean = 2.5
    history_sd = math.sqrt(sum((v - history_mean) ** 2 for v in [1, 2, 3, 4]) / 3)
    assert causal_zscore(series) == pytest.approx((10.0 - history_mean) / history_sd)


@pytest.mark.unit
def test_causal_percentile_is_fraction_of_history_below() -> None:
    assert causal_percentile([1.0, 2.0, 3.0, 4.0, 0.5]) == 0.0
    assert causal_percentile([1.0, 2.0, 3.0, 4.0, 5.0]) == 1.0
    assert causal_percentile([1.0, 2.0, 3.0, 4.0, 2.5]) == 0.5


@pytest.mark.unit
def test_causal_helpers_return_none_when_underpowered() -> None:
    assert causal_zscore([1.0]) is None
    assert causal_percentile([1.0, 2.0]) is None


@pytest.mark.unit
def test_wilder_atr_on_constant_range_equals_the_range() -> None:
    atr = wilder_atr(_candles(60, spread=2.0))
    assert atr == pytest.approx(4.0)  # high-low = 2*spread, flat closes


# --- liquidation cluster model ----------------------------------------------


@pytest.mark.unit
def test_fuel_counts_only_levels_ahead_of_spot() -> None:
    """Short fuel sits ABOVE spot; long fuel below. A model that counted both
    would report a cascade waiting in every direction at all times."""
    candles = _candles(50)
    oi = _oi(50, growth=0.01)

    short = model_liquidation_fuel(oi, candles, direction="short")
    long_ = model_liquidation_fuel(oi, candles, direction="long")

    assert short.assumption_based is True
    # Flat price with rising OI: short liquidations sit above, longs below, and
    # both are reachable — but the ladders are computed independently.
    assert sum(short.notional_usd) > 0
    assert sum(long_.notional_usd) > 0


@pytest.mark.unit
def test_fuel_ladder_is_cumulative_across_bands() -> None:
    ladder = model_liquidation_fuel(_oi(50, growth=0.01), _candles(50), direction="short")
    assert ladder.bands_pct == (2.0, 5.0, 10.0)
    # Each wider band contains the narrower one.
    assert ladder.notional_usd[0] <= ladder.notional_usd[1] <= ladder.notional_usd[2]


@pytest.mark.unit
def test_fuel_ignores_open_interest_declines() -> None:
    """Falling OI is positions CLOSING; treating it as new fuel would invert
    the signal exactly during a deleveraging flush."""
    candles = _candles(50)
    shrinking = _oi(50, growth=-0.01)
    ladder = model_liquidation_fuel(shrinking, candles, direction="short")
    assert sum(ladder.notional_usd) == 0.0


@pytest.mark.unit
def test_fuel_is_empty_without_data() -> None:
    empty = model_liquidation_fuel([], [], direction="short")
    assert empty.notional_usd == (0.0, 0.0, 0.0)


# --- direction symmetry -----------------------------------------------------


@pytest.mark.unit
def test_negative_funding_favours_short_squeeze_not_long_flush() -> None:
    """Negative funding = shorts paying longs = shorts bleeding.

    It must raise the short-squeeze read and lower the long-flush read.
    """
    candles = _candles()
    oi = _oi()
    bleeding_shorts = _funding(rate=-0.0005)

    short = compute_squeeze_read(candles, oi, bleeding_shorts, LiquidationTotals(), direction="short")
    long_ = compute_squeeze_read(candles, oi, bleeding_shorts, LiquidationTotals(), direction="long")

    short_cost = next(c for c in short.components if c.key == "funding_cost")
    long_cost = next(c for c in long_.components if c.key == "funding_cost")
    assert short_cost.value > 0
    assert long_cost.value < 0
    assert short_cost.value == pytest.approx(-long_cost.value)


@pytest.mark.unit
def test_crowded_shorts_favour_the_short_read() -> None:
    """A low long/short position ratio means shorts are crowded."""
    candles = _candles()
    crowded = _oi(toptrader_ls_position=0.4)
    # Give the series dispersion so the percentile is defined and low.
    points = list(crowded)
    points[:-1] = [
        OpenInterestPoint(ts=p.ts, oi_base=p.oi_base, oi_usd=p.oi_usd, toptrader_ls_position=1.5) for p in points[:-1]
    ]

    short = compute_squeeze_read(candles, points, _funding(), LiquidationTotals(), direction="short")
    long_ = compute_squeeze_read(candles, points, _funding(), LiquidationTotals(), direction="long")

    short_crowd = next(c for c in short.components if c.key == "toptrader_position_crowding")
    long_crowd = next(c for c in long_.components if c.key == "toptrader_position_crowding")
    assert short_crowd.value > 0
    assert long_crowd.value == pytest.approx(-short_crowd.value)


@pytest.mark.unit
def test_realized_liquidations_only_credit_their_own_side() -> None:
    candles = _candles()
    oi = _oi()
    shorts_dying = LiquidationTotals(short_usd=5_000_000.0, long_usd=0.0)

    short = compute_squeeze_read(candles, oi, _funding(), shorts_dying, direction="short")
    long_ = compute_squeeze_read(candles, oi, _funding(), shorts_dying, direction="long")

    assert any(c.key == "realized_liquidations" for c in short.components)
    assert not any(c.key == "realized_liquidations" for c in long_.components)


# --- the crowding-alone guard -----------------------------------------------


@pytest.mark.unit
def test_crowding_alone_cannot_reach_the_top_band() -> None:
    """Prior research killed crowding-as-signal. The weights must reflect that:
    maximal crowding with no cost, no fuel and no trigger stays mid-pack."""
    candles = _candles()
    points = _oi(toptrader_ls_position=0.01)
    points[:-1] = [
        OpenInterestPoint(ts=p.ts, oi_base=p.oi_base, oi_usd=p.oi_usd, toptrader_ls_position=9.0) for p in points[:-1]
    ]

    read = compute_squeeze_read(candles, points, _funding(rate=0.0), LiquidationTotals(), direction="short")
    assert read.band != "extreme"


@pytest.mark.unit
def test_score_is_bounded_and_banded() -> None:
    read = compute_squeeze_read(_candles(), _oi(), _funding(), LiquidationTotals(), direction="short")
    assert 0.0 <= read.score <= 1.0
    assert read.band in ("quiet", "building", "elevated", "extreme")


# --- decomposition contract -------------------------------------------------


@pytest.mark.unit
def test_every_component_carries_a_note() -> None:
    """The authorised posture is a decomposed evidence vector, so a component
    without an explanation is a contract violation, not a cosmetic gap."""
    read = compute_squeeze_read(
        _candles(),
        _oi(toptrader_ls_position=0.8, global_ls_account=1.1, taker_ls_vol_ratio=0.85),
        _funding(rate=-0.0004),
        LiquidationTotals(short_usd=1_000.0),
        direction="short",
    )
    assert read.components
    for component in read.components:
        assert component.note.strip()
        assert -1.0 <= component.value <= 1.0


@pytest.mark.unit
def test_fuel_ladder_is_flagged_assumption_based_on_the_read() -> None:
    read = compute_squeeze_read(_candles(), _oi(growth=0.005), _funding(), LiquidationTotals(), direction="short")
    assert read.fuel.assumption_based is True


# --- graceful degradation ---------------------------------------------------


@pytest.mark.unit
def test_missing_feeds_narrow_the_evidence_without_crashing() -> None:
    read = compute_squeeze_read(_candles(), _oi(), [], LiquidationTotals(), direction="short")
    assert "cost: feed unavailable" in read.notes
    assert 0.0 <= read.score <= 1.0


@pytest.mark.unit
def test_a_live_but_quiet_feed_is_not_reported_as_unavailable() -> None:
    """A dead feed and a calm market must not look identical.

    The taker ratio is present here but the divergence condition does not fire.
    That is "no signal", and reporting it as a data gap would send the operator
    chasing an ingestion problem that does not exist.
    """
    quiet_but_present = _oi(taker_ls_vol_ratio=1.0)
    read = compute_squeeze_read(_candles(), quiet_but_present, _funding(), LiquidationTotals(), direction="short")
    assert not any(note.startswith("flow:") for note in read.notes)


@pytest.mark.unit
def test_zero_funding_is_labelled_as_neither_side_paying() -> None:
    read = compute_squeeze_read(_candles(), _oi(), _funding(rate=0.0), LiquidationTotals(), direction="short")
    note = next(c.note for c in read.components if c.key == "funding_cost")
    assert "flat" in note
    assert "paying longs" not in note
    assert "paying shorts" not in note


@pytest.mark.unit
def test_short_window_is_refused_rather_than_guessed() -> None:
    with pytest.raises(SqueezeComputationError, match="at least"):
        compute_squeeze_read(_candles(MIN_CANDLES - 1), _oi(), _funding(), LiquidationTotals(), direction="short")


@pytest.mark.unit
def test_degenerate_candles_are_refused() -> None:
    flat = [
        CandleRow(
            open_time=_T0 + timedelta(hours=i),
            open=100.0,
            high=100.0,
            low=100.0,
            close=100.0,
            volume=0.0,
            quote_volume=0.0,
            trade_count=0,
        )
        for i in range(MIN_CANDLES + 10)
    ]
    with pytest.raises(SqueezeComputationError, match="ATR"):
        compute_squeeze_read(flat, _oi(), _funding(), LiquidationTotals(), direction="short")


@pytest.mark.unit
def test_derived_ratio_features_are_exposed() -> None:
    read = compute_squeeze_read(
        _candles(),
        _oi(circulating_supply=1_000_000.0),
        _funding(),
        LiquidationTotals(),
        direction="short",
    )
    assert read.features["oi_to_mcap"] is not None
    assert read.features["days_to_cover"] is not None


# --- the locked squeeze-event label -----------------------------------------
#
# This label has two consumers — the offline calibration study and the live
# outcome worker — so it is the definition most worth pinning. Its whole
# purpose is the OI condition: without it the label degenerates into "did
# price move", which prior research already tested and killed.


def _flat_oi(n: int, value: float = 1000.0) -> list[float]:
    return [value] * n


@pytest.mark.unit
def test_label_requires_both_move_and_open_interest_drop() -> None:
    """A big move with NO deleveraging is a rally, not a squeeze."""
    highs = [100.0] * 23 + [120.0]  # +20% move, well over threshold
    lows = [100.0] * 24
    assert (
        label_squeeze_event(
            entry_close=100.0,
            forward_highs=highs,
            forward_lows=lows,
            oi_from_entry=_flat_oi(25),  # OI never falls
            atr_pct=1.0,
            direction="short",
        )
        is False
    )

    # Same move, but open interest collapses after the extreme => shorts covered.
    oi = _flat_oi(24) + [900.0]
    assert (
        label_squeeze_event(
            entry_close=100.0,
            forward_highs=highs,
            forward_lows=lows,
            oi_from_entry=oi,
            atr_pct=1.0,
            direction="short",
        )
        is True
    )


@pytest.mark.unit
def test_label_requires_the_drop_to_follow_the_extreme() -> None:
    """OI falling BEFORE the move is someone else's deleveraging, not covering
    driven by this move."""
    highs = [100.0] * 23 + [120.0]
    lows = [100.0] * 24
    # OI collapses at bar 1 then recovers and stays high through the extreme.
    oi = [1000.0, 900.0] + [1200.0] * 23
    assert (
        label_squeeze_event(
            entry_close=100.0,
            forward_highs=highs,
            forward_lows=lows,
            oi_from_entry=oi,
            atr_pct=1.0,
            direction="short",
        )
        is False
    )


@pytest.mark.unit
def test_label_move_threshold_scales_with_volatility() -> None:
    """A 6% move is an event in a calm market and noise in a wild one."""
    highs = [100.0] * 23 + [106.0]  # +6%
    lows = [100.0] * 24
    oi = _flat_oi(24) + [900.0]
    calm = label_squeeze_event(
        entry_close=100.0,
        forward_highs=highs,
        forward_lows=lows,
        oi_from_entry=oi,
        atr_pct=1.0,
        direction="short",
    )
    wild = label_squeeze_event(
        entry_close=100.0,
        forward_highs=highs,
        forward_lows=lows,
        oi_from_entry=oi,
        atr_pct=5.0,
        direction="short",  # threshold = 10%
    )
    assert calm is True
    assert wild is False


@pytest.mark.unit
def test_label_has_a_floor_so_low_vol_cannot_trivially_qualify() -> None:
    """With ATR near zero the 5% floor still governs."""
    oi = _flat_oi(24) + [900.0]
    assert (
        label_squeeze_event(
            entry_close=100.0,
            forward_highs=[100.0] * 23 + [103.0],  # +3%, under the 5% floor
            forward_lows=[100.0] * 24,
            oi_from_entry=oi,
            atr_pct=0.01,
            direction="short",
        )
        is False
    )


@pytest.mark.unit
def test_label_is_mirrored_for_the_long_flush() -> None:
    """The long side reads lows, not highs; the OI condition is unchanged."""
    oi = _flat_oi(24) + [900.0]
    assert (
        label_squeeze_event(
            entry_close=100.0,
            forward_highs=[100.0] * 24,
            forward_lows=[100.0] * 23 + [80.0],  # -20%
            oi_from_entry=oi,
            atr_pct=1.0,
            direction="long",
        )
        is True
    )
    # The same downward move must NOT register as a short squeeze.
    assert (
        label_squeeze_event(
            entry_close=100.0,
            forward_highs=[100.0] * 24,
            forward_lows=[100.0] * 23 + [80.0],
            oi_from_entry=oi,
            atr_pct=1.0,
            direction="short",
        )
        is False
    )


@pytest.mark.unit
@pytest.mark.parametrize(
    ("highs", "lows", "oi", "atr"),
    [
        ([], [], [1000.0], 1.0),  # no forward window
        ([100.0], [100.0, 100.0], [1000.0, 1000.0], 1.0),  # ragged inputs
        ([100.0], [100.0], [1000.0], 0.0),  # no ATR
    ],
)
def test_label_returns_none_when_it_cannot_decide(highs, lows, oi, atr) -> None:
    """None means 'not yet labelled'. A caller must never read it as False —
    that would silently score an unresolved forecast as a miss."""
    assert (
        label_squeeze_event(
            entry_close=100.0,
            forward_highs=highs,
            forward_lows=lows,
            oi_from_entry=oi,
            atr_pct=atr,
            direction="short",
        )
        is None
    )


# --- tape: has the move already started? ------------------------------------


def _tape_candles(
    *,
    excursion_pct: float,
    retrace: float = 0.0,
    volume: float = 1_000.0,
    last_volume: float | None = None,
) -> list[CandleRow]:
    """Flat history, then a directional excursion inside the anchor window.

    ``retrace`` is the share of the excursion given back by the last close, so a
    spike that fully retraced is expressible without hand-building bars.
    """
    rows = _candles(count=200, spread=0.0, volume=volume)
    anchor = rows[-(TAPE_ANCHOR_BARS + 1)].close
    peak = anchor * (1.0 + excursion_pct / 100.0)
    close = anchor + (peak - anchor) * (1.0 - retrace)
    patched = list(rows)
    for i in range(len(rows) - TAPE_ANCHOR_BARS, len(rows)):
        row = rows[i]
        is_last = i == len(rows) - 1
        patched[i] = CandleRow(
            open_time=row.open_time,
            open=anchor,
            high=peak,
            low=anchor,
            close=close if is_last else peak,
            volume=(last_volume if (is_last and last_volume is not None) else volume),
            quote_volume=volume * peak,
            trade_count=100,
        )
    return patched


@pytest.mark.unit
def test_tape_shares_its_threshold_with_the_event_label() -> None:
    """The tape and the forecast must mean the same event. If the tape invented
    its own definition of 'a move', the page could show 'not started' beside a
    probability for an event that had already fired."""
    tape = compute_tape(_tape_candles(excursion_pct=1.0), direction="short", atr_pct=4.0)
    assert tape.threshold_pct == pytest.approx(max(LABEL_K_ATR * 4.0, LABEL_MIN_MOVE_PCT))


@pytest.mark.unit
@pytest.mark.parametrize(
    ("excursion_pct", "expected"),
    [(0.5, "not_started"), (3.0, "starting"), (7.0, "underway"), (12.0, "fired")],
)
def test_tape_buckets_progress_against_the_threshold(excursion_pct: float, expected: str) -> None:
    # atr_pct=5 -> threshold 10%: 0.5% is 5% of it, 12% has cleared it.
    tape = compute_tape(_tape_candles(excursion_pct=excursion_pct), direction="short", atr_pct=5.0)
    assert tape.status == expected


@pytest.mark.unit
def test_a_spike_that_gave_itself_back_is_faded_not_fired() -> None:
    """Retention is what separates a squeeze in progress from one that already
    failed. Both clear the threshold; only one is still happening."""
    tape = compute_tape(_tape_candles(excursion_pct=15.0, retrace=0.9), direction="short", atr_pct=5.0)
    assert tape.status == "faded"
    assert tape.progress is not None and tape.progress > 1.0
    assert tape.retained_pct is not None and tape.retained_pct < tape.excursion_pct


@pytest.mark.unit
def test_tape_excursion_is_oriented_by_direction() -> None:
    """An up-move is progress for the short read and nothing for the long one —
    the same orientation rule the rest of the module follows."""
    candles = _tape_candles(excursion_pct=12.0)
    assert compute_tape(candles, direction="short", atr_pct=5.0).status == "fired"
    long_tape = compute_tape(candles, direction="long", atr_pct=5.0)
    assert long_tape.status == "not_started"
    assert long_tape.excursion_pct is not None and long_tape.excursion_pct <= 0.0


@pytest.mark.unit
def test_volume_ratio_uses_the_median_so_one_prior_spike_does_not_hide_the_next() -> None:
    candles = _tape_candles(excursion_pct=1.0, volume=1_000.0, last_volume=3_000.0)
    # Bury a huge earlier bar inside the baseline window; a mean would absorb it.
    spiked = list(candles)
    idx = len(spiked) - 10
    row = spiked[idx]
    spiked[idx] = CandleRow(
        open_time=row.open_time,
        open=row.open,
        high=row.high,
        low=row.low,
        close=row.close,
        volume=100_000.0,
        quote_volume=row.quote_volume,
        trade_count=row.trade_count,
    )
    tape = compute_tape(spiked, direction="short", atr_pct=5.0)
    assert tape.volume_ratio == pytest.approx(3.0)


@pytest.mark.unit
def test_tape_without_atr_reports_no_progress_rather_than_guessing() -> None:
    tape = compute_tape(_tape_candles(excursion_pct=12.0), direction="short", atr_pct=None)
    assert tape.threshold_pct is None
    assert tape.progress is None
    assert tape.status == "not_started"


@pytest.mark.unit
def test_read_carries_the_tape_and_its_flattened_features() -> None:
    read = compute_squeeze_read(
        _tape_candles(excursion_pct=12.0),
        _oi(),
        _funding(),
        LiquidationTotals(),
        direction="short",
    )
    # The read derives its own ATR, so the threshold widens with the excursion —
    # what is pinned here is that the tape travelled with the read and that the
    # flattened features are the SAME numbers, not a second computation.
    assert read.tape.status != "not_started"
    assert read.features["tape_progress"] == read.tape.progress
    assert read.features["tape_excursion_pct"] == read.tape.excursion_pct
    assert read.features["volume_ratio"] == read.tape.volume_ratio
