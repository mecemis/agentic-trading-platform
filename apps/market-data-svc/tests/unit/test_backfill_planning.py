"""Unit tests for operator candle-backfill planning (pure logic, no I/O).

Pins the contract the backfill worker + command API depend on:

* Chart interval → native stored interval mapping (15m→1m, 4h/1d→1h).
* Range/mode resolution incl. clamping ``end`` to now and rejecting empties.
* Gap math against local coverage (leading / trailing / fully-covered / empty).
* Expected-candle counting and job-size estimation with the large-job flag.
* Idempotency key stability and sensitivity to each input.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from market_data_svc.backfill.planning import (
    BackfillPlanError,
    Gap,
    LocalCoverage,
    compute_gaps,
    derive_idempotency_key,
    estimate_job_size,
    expected_candle_count,
    resolve_range,
    resolve_stored_interval,
    total_expected_candles,
)

_NOW = datetime(2026, 7, 5, 12, 0, tzinfo=UTC)


def _dt(y: int, m: int, d: int, h: int = 0) -> datetime:
    return datetime(y, m, d, h, tzinfo=UTC)


# --- interval resolution -----------------------------------------------------


@pytest.mark.parametrize(
    ("requested", "stored"),
    [("1m", "1m"), ("5m", "5m"), ("15m", "1m"), ("1h", "1h"), ("4h", "1h"), ("1d", "1h")],
)
def test_resolve_stored_interval_maps_to_native(requested: str, stored: str) -> None:
    assert resolve_stored_interval(requested) == stored


def test_resolve_stored_interval_rejects_unsupported() -> None:
    with pytest.raises(BackfillPlanError):
        resolve_stored_interval("2h")


# --- expected candle count ---------------------------------------------------


def test_expected_candle_count_hourly_over_a_day() -> None:
    assert expected_candle_count(_dt(2026, 1, 1), _dt(2026, 1, 2), "1h") == 24


def test_expected_candle_count_minute_over_an_hour() -> None:
    assert expected_candle_count(_dt(2026, 1, 1, 0), _dt(2026, 1, 1, 1), "1m") == 60


def test_expected_candle_count_zero_when_end_not_after_start() -> None:
    assert expected_candle_count(_dt(2026, 1, 2), _dt(2026, 1, 1), "1h") == 0


# --- gap computation ---------------------------------------------------------


def test_gaps_empty_coverage_is_whole_range() -> None:
    cov = LocalCoverage(first_open_time=None, last_open_time=None, candle_count=0)
    gaps = compute_gaps(start=_dt(2026, 1, 1), end=_dt(2026, 1, 10), coverage=cov, stored_interval="1h")
    assert gaps == (Gap(_dt(2026, 1, 1), _dt(2026, 1, 10)),)


def test_gaps_leading_only() -> None:
    cov = LocalCoverage(first_open_time=_dt(2026, 1, 5), last_open_time=_dt(2026, 1, 20), candle_count=100)
    gaps = compute_gaps(start=_dt(2026, 1, 1), end=_dt(2026, 1, 15), coverage=cov, stored_interval="1h")
    assert gaps == (Gap(_dt(2026, 1, 1), _dt(2026, 1, 5)),)


def test_gaps_trailing_only() -> None:
    cov = LocalCoverage(first_open_time=_dt(2026, 1, 1), last_open_time=_dt(2026, 1, 10), candle_count=100)
    gaps = compute_gaps(start=_dt(2026, 1, 5), end=_dt(2026, 1, 20), coverage=cov, stored_interval="1h")
    assert gaps == (Gap(_dt(2026, 1, 10), _dt(2026, 1, 20)),)


def test_gaps_leading_and_trailing() -> None:
    cov = LocalCoverage(first_open_time=_dt(2026, 1, 5), last_open_time=_dt(2026, 1, 10), candle_count=100)
    gaps = compute_gaps(start=_dt(2026, 1, 1), end=_dt(2026, 1, 20), coverage=cov, stored_interval="1h")
    assert gaps == (Gap(_dt(2026, 1, 1), _dt(2026, 1, 5)), Gap(_dt(2026, 1, 10), _dt(2026, 1, 20)))


def test_gaps_fully_covered_is_empty() -> None:
    cov = LocalCoverage(first_open_time=_dt(2026, 1, 1), last_open_time=_dt(2026, 1, 20), candle_count=100)
    gaps = compute_gaps(start=_dt(2026, 1, 5), end=_dt(2026, 1, 10), coverage=cov, stored_interval="1h")
    assert gaps == ()


# --- range/mode resolution ---------------------------------------------------


def _empty_cov() -> LocalCoverage:
    return LocalCoverage(first_open_time=None, last_open_time=None, candle_count=0)


def test_resolve_requested_range_uses_explicit_bounds() -> None:
    r = resolve_range(
        mode="requested_range",
        requested_start=_dt(2026, 1, 1),
        requested_end=_dt(2026, 2, 1),
        coverage=_empty_cov(),
        earliest_available=None,
        stored_interval="1h",
        now=_NOW,
    )
    assert r.start == _dt(2026, 1, 1)
    assert r.end == _dt(2026, 2, 1)


def test_resolve_clamps_end_to_now() -> None:
    r = resolve_range(
        mode="requested_range",
        requested_start=_dt(2026, 1, 1),
        requested_end=_dt(2027, 1, 1),  # future
        coverage=_empty_cov(),
        earliest_available=None,
        stored_interval="1h",
        now=_NOW,
    )
    assert r.end == _NOW


def test_resolve_rejects_empty_range() -> None:
    with pytest.raises(BackfillPlanError):
        resolve_range(
            mode="custom",
            requested_start=_dt(2026, 2, 1),
            requested_end=_dt(2026, 1, 1),
            coverage=_empty_cov(),
            earliest_available=None,
            stored_interval="1h",
            now=_NOW,
        )


def test_resolve_max_history_from_listing_to_now() -> None:
    r = resolve_range(
        mode="max_history",
        requested_start=None,
        requested_end=None,
        coverage=_empty_cov(),
        earliest_available=_dt(2020, 1, 1),
        stored_interval="1h",
        now=_NOW,
    )
    assert r.start == _dt(2020, 1, 1)
    assert r.end == _NOW


def test_resolve_max_history_requires_listing() -> None:
    with pytest.raises(BackfillPlanError):
        resolve_range(
            mode="max_history",
            requested_start=None,
            requested_end=None,
            coverage=_empty_cov(),
            earliest_available=None,
            stored_interval="1h",
            now=_NOW,
        )


def test_resolve_requested_range_requires_both_bounds() -> None:
    with pytest.raises(BackfillPlanError):
        resolve_range(
            mode="requested_range",
            requested_start=_dt(2026, 1, 1),
            requested_end=None,
            coverage=_empty_cov(),
            earliest_available=None,
            stored_interval="1h",
            now=_NOW,
        )


def test_resolve_naive_datetimes_treated_as_utc() -> None:
    r = resolve_range(
        mode="requested_range",
        requested_start=datetime(2026, 1, 1),  # noqa: DTZ001 — intentionally naive
        requested_end=datetime(2026, 1, 2),  # noqa: DTZ001
        coverage=_empty_cov(),
        earliest_available=None,
        stored_interval="1h",
        now=_NOW,
    )
    assert r.start == _dt(2026, 1, 1)


# --- total expected candles --------------------------------------------------


def test_total_expected_missing_only_counts_gaps() -> None:
    cov = LocalCoverage(first_open_time=_dt(2026, 1, 5), last_open_time=_dt(2026, 1, 10), candle_count=120)
    r = resolve_range(
        mode="missing_only",
        requested_start=_dt(2026, 1, 1),
        requested_end=_dt(2026, 1, 15),
        coverage=cov,
        earliest_available=None,
        stored_interval="1h",
        now=_NOW,
    )
    # 4 days leading (96h) + 5 days trailing (120h) = 216 candles.
    assert total_expected_candles(r, "1h", missing_only=True) == 96 + 120


def test_total_expected_full_range_counts_span() -> None:
    r = resolve_range(
        mode="requested_range",
        requested_start=_dt(2026, 1, 1),
        requested_end=_dt(2026, 1, 2),
        coverage=_empty_cov(),
        earliest_available=None,
        stored_interval="1h",
        now=_NOW,
    )
    assert total_expected_candles(r, "1h", missing_only=False) == 24


# --- job size estimate -------------------------------------------------------


def test_estimate_job_size_calls_and_pacing() -> None:
    est = estimate_job_size(2500)
    assert est.binance_calls == 3  # ceil(2500/1000)
    assert est.est_seconds == pytest.approx(0.8)  # round(3 * 0.25, 1)
    assert est.is_large is False


def test_estimate_job_size_flags_large_request() -> None:
    est = estimate_job_size(500_000)
    assert est.is_large is True


def test_estimate_job_size_zero() -> None:
    est = estimate_job_size(0)
    assert est.binance_calls == 0
    assert est.est_seconds == 0


# --- idempotency key ---------------------------------------------------------


def test_idempotency_key_stable_for_identical_request() -> None:
    kwargs = dict(
        exchange="binance",
        symbol="BTC-USDT",
        stored_interval="1h",
        mode="missing_only",
        start=_dt(2026, 1, 1),
        end=_dt(2026, 2, 1),
        requested_by="operator",
    )
    assert derive_idempotency_key(**kwargs) == derive_idempotency_key(**kwargs)


def test_idempotency_key_differs_on_range() -> None:
    base = dict(
        exchange="binance",
        symbol="BTC-USDT",
        stored_interval="1h",
        mode="missing_only",
        start=_dt(2026, 1, 1),
        requested_by="operator",
    )
    k1 = derive_idempotency_key(**base, end=_dt(2026, 2, 1))
    k2 = derive_idempotency_key(**base, end=_dt(2026, 3, 1))
    assert k1 != k2


def test_idempotency_key_normalizes_symbol_and_exchange_case() -> None:
    k1 = derive_idempotency_key(
        exchange="Binance",
        symbol="btc-usdt",
        stored_interval="1h",
        mode="custom",
        start=_dt(2026, 1, 1),
        end=_dt(2026, 2, 1),
        requested_by="Operator",
    )
    k2 = derive_idempotency_key(
        exchange="binance",
        symbol="BTC-USDT",
        stored_interval="1h",
        mode="custom",
        start=_dt(2026, 1, 1),
        end=_dt(2026, 2, 1),
        requested_by="operator",
    )
    assert k1 == k2
