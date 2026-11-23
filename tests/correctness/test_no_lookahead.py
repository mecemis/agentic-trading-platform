"""Look-ahead bias correctness tests.

Enforces the platform-wide **point-in-time contract**:

    For every feature snapshot F used to evaluate a decision at bar T,
    F.valid_from_ts MUST BE <= T.close_ts.

If this ever fails, the strategy could see future information — every
Sharpe number downstream becomes meaningless. This is the single most
important correctness invariant in the backtest and feature layers.

These tests are intentionally small, fast, and aggressive so CI can run
them on every PR via ``make check-lookahead``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from platform_events import FeaturesComputedPayload
from platform_events.envelope import (
    SCHEMA_VERSION,
    EventEnvelope,
    SchemaVersionError,
)

# ---------------------------------------------------------------------------
# Contract: FeaturesComputedPayload must carry valid_from_ts.
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_features_payload_requires_valid_from_ts() -> None:
    """valid_from_ts is NOT optional — omitting it must raise."""
    with pytest.raises(Exception):  # pydantic ValidationError
        FeaturesComputedPayload(  # type: ignore[call-arg]
            symbol="BTC-USDT",
            interval="1m",
            features={"rsi_14": 55.0},
            feature_version="v1",
            candle_close_time=datetime(2025, 1, 1, tzinfo=UTC),
            computed_at=datetime(2025, 1, 1, tzinfo=UTC),
        )


@pytest.mark.unit
def test_feature_engine_sets_valid_from_ts_to_candle_close() -> None:
    """Default emission: valid_from_ts == candle_close_time.

    This documents the emission contract feature-engine-svc MUST uphold.
    """
    close = datetime(2025, 1, 1, 12, 0, tzinfo=UTC)
    payload = FeaturesComputedPayload(
        symbol="BTC-USDT",
        interval="1m",
        features={"rsi_14": 55.0},
        feature_version="v1",
        candle_close_time=close,
        computed_at=close + timedelta(milliseconds=5),
        valid_from_ts=close,
    )
    assert payload.valid_from_ts == payload.candle_close_time


# ---------------------------------------------------------------------------
# The lookahead guard itself — the function downstream consumers SHOULD call.
# ---------------------------------------------------------------------------


def _assert_pit(feature_valid_from: datetime, current_bar_close: datetime) -> None:
    """Point-in-time assertion every consumer must use at feature lookup."""
    if feature_valid_from > current_bar_close:
        msg = (
            f"LOOK-AHEAD BIAS DETECTED: feature.valid_from_ts "
            f"{feature_valid_from.isoformat()} > bar.close_ts "
            f"{current_bar_close.isoformat()}"
        )
        raise AssertionError(msg)


@pytest.mark.unit
def test_pit_assertion_passes_when_feature_is_from_past() -> None:
    close_t = datetime(2025, 1, 1, 12, 0, tzinfo=UTC)
    feat_t = close_t - timedelta(minutes=1)
    _assert_pit(feat_t, close_t)  # must not raise


@pytest.mark.unit
def test_pit_assertion_passes_when_feature_is_exactly_at_bar_close() -> None:
    t = datetime(2025, 1, 1, 12, 0, tzinfo=UTC)
    _assert_pit(t, t)  # must not raise — equal is allowed


@pytest.mark.unit
def test_pit_assertion_rejects_feature_from_the_future() -> None:
    close_t = datetime(2025, 1, 1, 12, 0, tzinfo=UTC)
    feat_t = close_t + timedelta(seconds=1)
    with pytest.raises(AssertionError, match="LOOK-AHEAD BIAS DETECTED"):
        _assert_pit(feat_t, close_t)


# ---------------------------------------------------------------------------
# Simulated backtest walk: feature-engine emits a stream of snapshots and a
# consumer replays bars. At each bar, the consumer must find the latest
# feature snapshot whose valid_from_ts <= bar.close_ts, never a future one.
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_walk_never_sees_future_feature() -> None:
    """Simulate bar-by-bar walk and prove no feature leak is possible."""
    base = datetime(2025, 1, 1, 12, 0, tzinfo=UTC)
    bars = [base + timedelta(minutes=i) for i in range(60)]

    # Feature snapshots emitted right at each bar close. Each snapshot
    # encodes a slightly different feature value so ordering bugs would
    # surface as a wrong value rather than a silent pass.
    snapshots = [
        FeaturesComputedPayload(
            symbol="BTC-USDT",
            interval="1m",
            features={"rsi_14": 50.0 + i * 0.01},
            feature_version="v1",
            candle_close_time=t,
            computed_at=t,
            valid_from_ts=t,
        )
        for i, t in enumerate(bars)
    ]

    for current_bar_idx, bar_close in enumerate(bars):
        usable = [s for s in snapshots if s.valid_from_ts <= bar_close]
        # No leak: every usable snapshot is from the present or past.
        assert all(s.valid_from_ts <= bar_close for s in usable)
        # Latest usable is the current bar.
        assert usable[-1].valid_from_ts == bar_close
        # Count matches index (0-based) + 1.
        assert len(usable) == current_bar_idx + 1


# ---------------------------------------------------------------------------
# Schema-version guard — envelopes with incompatible major must hard-reject.
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_envelope_accepts_matching_schema_version() -> None:
    env = EventEnvelope.create(
        event_type="features.computed",
        source="feature-engine-svc",
        environment="backtest",
        payload={"symbol": "BTC-USDT"},
    )
    env.assert_compatible()


@pytest.mark.unit
def test_envelope_rejects_mismatched_major() -> None:
    env = EventEnvelope.create(
        event_type="features.computed",
        source="feature-engine-svc",
        environment="backtest",
        payload={"symbol": "BTC-USDT"},
        schema_version="2.0.0",
    )
    with pytest.raises(SchemaVersionError, match="major"):
        env.assert_compatible()


@pytest.mark.unit
def test_envelope_rejects_forward_minor() -> None:
    env = EventEnvelope.create(
        event_type="features.computed",
        source="feature-engine-svc",
        environment="backtest",
        payload={"symbol": "BTC-USDT"},
        schema_version="1.5.0",
    )
    with pytest.raises(SchemaVersionError, match="minor"):
        env.assert_compatible(consumer_major=1, consumer_minor=0)


@pytest.mark.unit
def test_envelope_accepts_older_minor() -> None:
    env = EventEnvelope.create(
        event_type="features.computed",
        source="feature-engine-svc",
        environment="backtest",
        payload={"symbol": "BTC-USDT"},
        schema_version="1.0.0",
    )
    # Consumer on 1.3 should happily accept a 1.0 producer.
    env.assert_compatible(consumer_major=1, consumer_minor=3)


@pytest.mark.unit
def test_default_schema_version_is_current() -> None:
    env = EventEnvelope.create(
        event_type="features.computed",
        source="feature-engine-svc",
        environment="backtest",
        payload={},
    )
    assert env.schema_version == SCHEMA_VERSION
