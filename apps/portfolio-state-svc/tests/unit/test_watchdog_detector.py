"""Tests for the watchdog detector — pure violation logic."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from portfolio_state_svc.watchdog.detector import (
    DetectorSettings,
    detect_violations,
)
from portfolio_state_svc.watchdog.models import OpenPositionView

_NOW = datetime(2026, 4, 29, 12, 0, 0, tzinfo=UTC)


def _settings(
    *,
    max_age_hours: int = 168,
    max_drawdown_pct: float = 15.0,
) -> DetectorSettings:
    return DetectorSettings(
        max_position_age_hours=max_age_hours,
        max_drawdown_pct=max_drawdown_pct,
    )


def _pos(
    *,
    side: str = "long",
    quantity: float = 1.0,
    avg_entry_price: float = 100.0,
    current_price: float = 100.0,
    unrealized_pnl: float = 0.0,
    opened_hours_ago: float = 1.0,
    strategy_id: str = "s1",
) -> OpenPositionView:
    opened = _NOW - timedelta(hours=opened_hours_ago)
    return OpenPositionView(
        environment="paper",
        venue="binance-global-perp",
        symbol="BTC-USDT",
        strategy_id=strategy_id,
        side=side,
        quantity=quantity,
        avg_entry_price=avg_entry_price,
        current_price=current_price,
        unrealized_pnl=unrealized_pnl,
        opened_at=opened,
        updated_at=_NOW,
    )


@pytest.mark.unit
def test_empty_positions_no_violations() -> None:
    out = detect_violations(positions=[], degraded={}, settings=_settings(), now=_NOW)
    assert out == []


@pytest.mark.unit
def test_flat_position_skipped() -> None:
    p = _pos(side="flat", quantity=0.0)
    out = detect_violations(positions=[p], degraded={}, settings=_settings(), now=_NOW)
    assert out == []


@pytest.mark.unit
def test_stale_position_triggers() -> None:
    p = _pos(opened_hours_ago=200)
    out = detect_violations(positions=[p], degraded={}, settings=_settings(max_age_hours=168), now=_NOW)
    assert len(out) == 1
    assert out[0].violation_kind == "stale_position"
    assert out[0].detail["position_age_hours"] == pytest.approx(200.0, rel=1e-3)


@pytest.mark.unit
def test_position_younger_than_threshold_no_violation() -> None:
    p = _pos(opened_hours_ago=100)
    out = detect_violations(positions=[p], degraded={}, settings=_settings(max_age_hours=168), now=_NOW)
    assert out == []


@pytest.mark.unit
def test_drawdown_breach_long_price_drops() -> None:
    """long 1 BTC entered at 100, price now 80 → unrealized_pnl=-20, drawdown=20%."""
    p = _pos(
        side="long",
        quantity=1.0,
        avg_entry_price=100.0,
        current_price=80.0,
        unrealized_pnl=-20.0,
    )
    out = detect_violations(positions=[p], degraded={}, settings=_settings(max_drawdown_pct=15.0), now=_NOW)
    kinds = [v.violation_kind for v in out]
    assert "drawdown_breach" in kinds


@pytest.mark.unit
def test_drawdown_breach_short_price_rises() -> None:
    """short 1 BTC entered at 100, price now 120 → unrealized_pnl=-20, drawdown=20%."""
    p = _pos(
        side="short",
        quantity=1.0,
        avg_entry_price=100.0,
        current_price=120.0,
        unrealized_pnl=-20.0,
    )
    out = detect_violations(positions=[p], degraded={}, settings=_settings(max_drawdown_pct=15.0), now=_NOW)
    kinds = [v.violation_kind for v in out]
    assert "drawdown_breach" in kinds


@pytest.mark.unit
def test_drawdown_below_threshold_no_violation() -> None:
    """5% drawdown vs 15% threshold."""
    p = _pos(unrealized_pnl=-5.0)
    out = detect_violations(positions=[p], degraded={}, settings=_settings(max_drawdown_pct=15.0), now=_NOW)
    kinds = [v.violation_kind for v in out]
    assert "drawdown_breach" not in kinds


@pytest.mark.unit
def test_degraded_strategy_triggers() -> None:
    p = _pos(strategy_id="bad-strat")
    degraded = {"bad-strat": (_NOW - timedelta(hours=2), "low_sharpe")}
    out = detect_violations(positions=[p], degraded=degraded, settings=_settings(), now=_NOW)
    kinds = [v.violation_kind for v in out]
    assert "degraded_strategy" in kinds
    deg = [v for v in out if v.violation_kind == "degraded_strategy"][0]
    assert deg.detail["degradation_reason"] == "low_sharpe"


@pytest.mark.unit
def test_non_degraded_strategy_no_violation() -> None:
    p = _pos(strategy_id="good-strat")
    degraded = {"bad-strat": (_NOW, None)}  # different strategy
    out = detect_violations(positions=[p], degraded=degraded, settings=_settings(), now=_NOW)
    kinds = [v.violation_kind for v in out]
    assert "degraded_strategy" not in kinds


@pytest.mark.unit
def test_one_position_can_emit_multiple_violations() -> None:
    """Stale AND degraded → both fire; each is its own violation."""
    p = _pos(strategy_id="bad-strat", opened_hours_ago=200)
    degraded = {"bad-strat": (_NOW, "low_sharpe")}
    out = detect_violations(positions=[p], degraded=degraded, settings=_settings(max_age_hours=168), now=_NOW)
    kinds = sorted(v.violation_kind for v in out)
    assert "stale_position" in kinds
    assert "degraded_strategy" in kinds


@pytest.mark.unit
def test_zero_notional_skips_drawdown_check() -> None:
    """quantity * avg_entry_price == 0 → no drawdown_breach (defensive)."""
    p = _pos(quantity=0.0, avg_entry_price=0.0, unrealized_pnl=-100.0)
    out = detect_violations(positions=[p], degraded={}, settings=_settings(), now=_NOW)
    kinds = [v.violation_kind for v in out]
    assert "drawdown_breach" not in kinds


@pytest.mark.unit
def test_opened_at_none_skips_stale_check() -> None:
    p_dict = _pos()
    p = OpenPositionView(
        environment=p_dict.environment,
        venue="binance-global-perp",
        symbol=p_dict.symbol,
        strategy_id=p_dict.strategy_id,
        side=p_dict.side,
        quantity=p_dict.quantity,
        avg_entry_price=p_dict.avg_entry_price,
        current_price=p_dict.current_price,
        unrealized_pnl=p_dict.unrealized_pnl,
        opened_at=None,
        updated_at=p_dict.updated_at,
    )
    out = detect_violations(positions=[p], degraded={}, settings=_settings(), now=_NOW)
    kinds = [v.violation_kind for v in out]
    assert "stale_position" not in kinds


# ---------------------------------------------------------------------------
# Rule D — cumulative_loss
# Catches "death by 1000 cuts" patterns where each individual round-trip
# is small enough to evade Rule B but the sum bleeds material capital.
# Surfaced 2026-05-02 by example-meanrev-v1: 437 orders in 7 days,
# cumulative -$7,651, no other rule fired.
# ---------------------------------------------------------------------------


def _settings_with_cum(
    *,
    max_age_hours: int = 168,
    max_drawdown_pct: float = 15.0,
    max_cumulative_loss_usd: float = 1000.0,
) -> DetectorSettings:
    return DetectorSettings(
        max_position_age_hours=max_age_hours,
        max_drawdown_pct=max_drawdown_pct,
        max_cumulative_loss_usd=max_cumulative_loss_usd,
    )


@pytest.mark.unit
def test_cumulative_loss_below_threshold_no_violation() -> None:
    """A small cumulative loss (above the negative threshold) doesn't trip."""
    p = _pos(strategy_id="s1")
    out = detect_violations(
        positions=[p],
        degraded={},
        settings=_settings_with_cum(max_cumulative_loss_usd=1000.0),
        now=_NOW,
        cumulative_realized_pnl={"s1": -500.0},  # -$500 > -$1000 threshold
    )
    kinds = [v.violation_kind for v in out]
    assert "cumulative_loss" not in kinds


@pytest.mark.unit
def test_cumulative_loss_at_threshold_triggers() -> None:
    """Boundary: exactly -threshold trips (<=, not <)."""
    p = _pos(strategy_id="s1")
    out = detect_violations(
        positions=[p],
        degraded={},
        settings=_settings_with_cum(max_cumulative_loss_usd=1000.0),
        now=_NOW,
        cumulative_realized_pnl={"s1": -1000.0},
    )
    kinds = [v.violation_kind for v in out]
    assert "cumulative_loss" in kinds


@pytest.mark.unit
def test_cumulative_loss_above_threshold_triggers() -> None:
    """The bleeder pattern — well below the threshold — definitely trips."""
    p = _pos(strategy_id="example-meanrev-v1")
    out = detect_violations(
        positions=[p],
        degraded={},
        settings=_settings_with_cum(max_cumulative_loss_usd=1000.0),
        now=_NOW,
        cumulative_realized_pnl={"example-meanrev-v1": -7651.0},
    )
    kinds = [v.violation_kind for v in out]
    assert "cumulative_loss" in kinds
    cum_violation = next(v for v in out if v.violation_kind == "cumulative_loss")
    assert cum_violation.detail["cumulative_realized_pnl"] == pytest.approx(-7651.0)
    assert cum_violation.detail["threshold_usd"] == pytest.approx(-1000.0)


@pytest.mark.unit
def test_cumulative_loss_positive_pnl_no_violation() -> None:
    """A profitable strategy is never flagged by Rule D."""
    p = _pos(strategy_id="winner")
    out = detect_violations(
        positions=[p],
        degraded={},
        settings=_settings_with_cum(),
        now=_NOW,
        cumulative_realized_pnl={"winner": 5000.0},
    )
    kinds = [v.violation_kind for v in out]
    assert "cumulative_loss" not in kinds


@pytest.mark.unit
def test_cumulative_loss_missing_strategy_no_violation() -> None:
    """A position whose strategy is absent from the PnL dict is skipped (defaults to 0)."""
    p = _pos(strategy_id="brand-new")
    out = detect_violations(
        positions=[p],
        degraded={},
        settings=_settings_with_cum(),
        now=_NOW,
        cumulative_realized_pnl={},  # empty dict
    )
    kinds = [v.violation_kind for v in out]
    assert "cumulative_loss" not in kinds


@pytest.mark.unit
def test_cumulative_loss_threshold_zero_disables_rule() -> None:
    """Setting threshold to 0 turns off the rule entirely."""
    p = _pos(strategy_id="s1")
    out = detect_violations(
        positions=[p],
        degraded={},
        settings=_settings_with_cum(max_cumulative_loss_usd=0.0),
        now=_NOW,
        cumulative_realized_pnl={"s1": -100000.0},  # huge loss, but rule disabled
    )
    kinds = [v.violation_kind for v in out]
    assert "cumulative_loss" not in kinds


@pytest.mark.unit
def test_cumulative_loss_default_pnl_arg_skips_rule() -> None:
    """Backwards-compat: callers that omit ``cumulative_realized_pnl`` skip Rule D entirely."""
    p = _pos(strategy_id="s1")
    out = detect_violations(
        positions=[p],
        degraded={},
        settings=_settings_with_cum(max_cumulative_loss_usd=1000.0),
        now=_NOW,
        # No cumulative_realized_pnl arg — should treat as empty dict
    )
    kinds = [v.violation_kind for v in out]
    assert "cumulative_loss" not in kinds


@pytest.mark.unit
def test_cumulative_loss_emits_one_violation_per_open_position() -> None:
    """A single bleeder strategy with two open positions emits two violations
    (one per position) — same pattern as Rule C (degraded_strategy)."""
    p1 = _pos(strategy_id="bleeder", quantity=1.0)
    p2 = OpenPositionView(
        environment="paper",
        venue="binance-global-perp",
        symbol="ETH-USDT",
        strategy_id="bleeder",
        side="short",
        quantity=2.0,
        avg_entry_price=2000.0,
        current_price=2000.0,
        unrealized_pnl=0.0,
        opened_at=_NOW - timedelta(hours=1),
        updated_at=_NOW,
    )
    out = detect_violations(
        positions=[p1, p2],
        degraded={},
        settings=_settings_with_cum(),
        now=_NOW,
        cumulative_realized_pnl={"bleeder": -5000.0},
    )
    cum_vios = [v for v in out if v.violation_kind == "cumulative_loss"]
    assert len(cum_vios) == 2


# ---------------------------------------------------------------------------
# Rule D — windowed — anchor subtracted before threshold check
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_windowed_loss_with_anchor_does_not_fire_on_legacy_loss() -> None:
    """The Day-8 antipattern: legacy loss past threshold + fresh activation.

    Pre-PR-#46: cumulative=-1866 → fired Rule D every tick.
    Post-PR-#46: anchor=-1866 (set on activation) → windowed=0 → no fire.
    """
    p = _pos(strategy_id="example-tsmom-bnb-v1")
    out = detect_violations(
        positions=[p],
        degraded={},
        settings=_settings_with_cum(max_cumulative_loss_usd=1000.0),
        now=_NOW,
        cumulative_realized_pnl={"example-tsmom-bnb-v1": -1866.0},
        watchdog_pnl_anchors={"example-tsmom-bnb-v1": -1866.0},
    )
    kinds = [v.violation_kind for v in out]
    assert "cumulative_loss" not in kinds


@pytest.mark.unit
def test_windowed_loss_fires_on_post_anchor_accumulation() -> None:
    """Real losses after activation still trip the rule.

    Anchor=-1866 (legacy), cumulative=-2900 → windowed=-1034 → fires.
    """
    p = _pos(strategy_id="example-tsmom-bnb-v1")
    out = detect_violations(
        positions=[p],
        degraded={},
        settings=_settings_with_cum(max_cumulative_loss_usd=1000.0),
        now=_NOW,
        cumulative_realized_pnl={"example-tsmom-bnb-v1": -2900.0},
        watchdog_pnl_anchors={"example-tsmom-bnb-v1": -1866.0},
    )
    kinds = [v.violation_kind for v in out]
    assert "cumulative_loss" in kinds
    cum = next(v for v in out if v.violation_kind == "cumulative_loss")
    assert cum.detail["watchdog_pnl_anchor"] == pytest.approx(-1866.0)
    assert cum.detail["windowed_loss"] == pytest.approx(-1034.0)


@pytest.mark.unit
def test_windowed_loss_missing_anchor_defaults_to_zero() -> None:
    """A strategy without an anchor uses 0 → windowed equals all-time.

    Back-compat: pre-PR-#46 strategies (or never-activated-by-tool) get
    the legacy semantics (windowed_loss == cumulative_realized_pnl).
    """
    p = _pos(strategy_id="legacy-strat")
    out = detect_violations(
        positions=[p],
        degraded={},
        settings=_settings_with_cum(max_cumulative_loss_usd=1000.0),
        now=_NOW,
        cumulative_realized_pnl={"legacy-strat": -1500.0},
        watchdog_pnl_anchors={},  # missing -> 0
    )
    kinds = [v.violation_kind for v in out]
    assert "cumulative_loss" in kinds


@pytest.mark.unit
def test_windowed_loss_anchor_dict_omitted_treated_as_empty() -> None:
    """Backwards-compat: callers that omit ``watchdog_pnl_anchors`` get legacy.

    The default ``None`` is treated like an empty dict (all anchors=0),
    so callers that predate the anchors still get the all-time behavior.
    """
    p = _pos(strategy_id="s1")
    out = detect_violations(
        positions=[p],
        degraded={},
        settings=_settings_with_cum(max_cumulative_loss_usd=1000.0),
        now=_NOW,
        cumulative_realized_pnl={"s1": -1500.0},
        # No watchdog_pnl_anchors arg
    )
    kinds = [v.violation_kind for v in out]
    assert "cumulative_loss" in kinds


@pytest.mark.unit
def test_windowed_loss_positive_anchor_protects_genuinely_profitable_strategy() -> None:
    """Anchor=+500 (profitable strategy reactivated after consolidation).

    Loss of -$300 since reactivation: cumulative=200, anchor=500,
    windowed=200-500=-300 → not below -$1000 threshold → no fire.

    Big loss of -$1500 since reactivation: cumulative=-1000, anchor=500,
    windowed=-1500 → fires.
    """
    p = _pos(strategy_id="winner")

    # Small post-anchor loss — no fire
    out = detect_violations(
        positions=[p],
        degraded={},
        settings=_settings_with_cum(max_cumulative_loss_usd=1000.0),
        now=_NOW,
        cumulative_realized_pnl={"winner": 200.0},
        watchdog_pnl_anchors={"winner": 500.0},
    )
    assert "cumulative_loss" not in [v.violation_kind for v in out]

    # Big post-anchor loss — fires
    out = detect_violations(
        positions=[p],
        degraded={},
        settings=_settings_with_cum(max_cumulative_loss_usd=1000.0),
        now=_NOW,
        cumulative_realized_pnl={"winner": -1000.0},
        watchdog_pnl_anchors={"winner": 500.0},
    )
    assert "cumulative_loss" in [v.violation_kind for v in out]
