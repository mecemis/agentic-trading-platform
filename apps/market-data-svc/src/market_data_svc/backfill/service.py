"""Application service for candle backfill — planning, cap enforcement, creation.

The command API (``ops_routes``) calls this; the worker consumes the jobs it
creates. ``build_plan`` is the dry-run: it validates the symbol against Binance,
reads local coverage, resolves the range/gaps, estimates size, and reports any
cap violations — WITHOUT writing anything. ``create_job`` performs the caps
check + idempotent insert (only after the operator confirms).
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from market_data_svc.backfill import repository
from market_data_svc.backfill.coverage import fetch_coverage, find_interior_gaps
from market_data_svc.backfill.exchange_info import ExchangeInfoClient
from market_data_svc.backfill.fetcher import to_binance_symbol
from market_data_svc.backfill.models import BackfillJob
from market_data_svc.backfill.planning import (
    BackfillPlanError,
    Gap,
    JobSizeEstimate,
    LocalCoverage,
    ResolvedRange,
    derive_idempotency_key,
    estimate_job_size,
    expected_candle_count,
    resolve_range,
    resolve_stored_interval,
)
from platform_models import EQUITY_EXCHANGES

#: Alpaca's free SIP history starts here — the earliest an equity backfill reaches.
_EQUITY_DATA_FLOOR = datetime(2016, 1, 1, tzinfo=UTC)
#: NATS-subject-safe ticker (the platform's equity symbol convention, D6).
_EQUITY_SYMBOL_RE = re.compile(r"[A-Z0-9]+")


def _validate_equity_symbol(symbol: str) -> tuple[bool, str | None]:
    """Equity symbols aren't Binance-listed, so validate the ticker SHAPE instead
    of hitting Binance exchangeInfo. A bad ticker that slips through fetches zero
    bars from Alpaca and completes empty rather than corrupting anything."""
    if _EQUITY_SYMBOL_RE.fullmatch(symbol.strip().upper()):
        return True, None
    return False, f"{symbol!r} is not a valid equity ticker (expected [A-Z0-9]+)"


@dataclass(frozen=True)
class BackfillCaps:
    """Server-side ceilings. A browser can never exceed these."""

    max_candles_per_job: int = 2_000_000
    max_history_days: int = 3650
    max_concurrent_jobs: int = 3
    max_jobs_per_requester: int = 2


class BackfillCapError(RuntimeError):
    """A request would exceed a server-side cap (maps to HTTP 429/422)."""


@dataclass(frozen=True)
class BackfillPlan:
    """Dry-run plan for a backfill request (no DB write)."""

    exchange: str
    symbol: str
    market_type: str
    requested_interval: str
    stored_interval: str
    mode: str
    start: datetime
    end: datetime
    expected_candles: int
    gaps: tuple[Gap, ...]
    estimate: JobSizeEstimate
    symbol_valid: bool
    symbol_reason: str | None
    onboard_time: datetime | None
    cap_violations: tuple[str, ...]
    idempotency_key: str

    @property
    def actionable(self) -> bool:
        return self.symbol_valid and self.expected_candles > 0 and not self.cap_violations


class BackfillService:
    """Planning + creation. Collaborators injected for testability."""

    def __init__(
        self,
        *,
        session_factory,  # () -> async context manager yielding a session
        exchange_info_client: ExchangeInfoClient,
        caps: BackfillCaps,
        now_fn,  # () -> aware datetime
        monotonic_fn=time.monotonic,
    ) -> None:
        self._session_factory = session_factory
        self._exchange_info = exchange_info_client
        self._caps = caps
        self._now = now_fn
        self._monotonic = monotonic_fn

    async def build_plan(
        self,
        *,
        exchange: str,
        symbol: str,
        requested_interval: str,
        market_type: str,
        mode: str,
        start: datetime | None,
        end: datetime | None,
        requested_by: str,
    ) -> BackfillPlan:
        stored_interval = resolve_stored_interval(requested_interval, exchange=exchange)  # raises → 422
        # Equity venues aren't Binance-listed: validate the ticker shape and floor
        # the earliest reach at Alpaca's SIP history start, instead of hitting
        # Binance exchangeInfo (which would reject every equity symbol).
        if exchange in EQUITY_EXCHANGES:
            symbol_valid, symbol_reason = _validate_equity_symbol(symbol)
            onboard: datetime | None = _EQUITY_DATA_FLOOR
        else:
            validation = await self._exchange_info.validate_symbol(
                market_type=market_type, symbol=symbol, monotonic=self._monotonic()
            )
            symbol_valid, symbol_reason = validation.valid, validation.reason
            onboard = validation.info.onboard_time if validation.info is not None else None

        now = self._now()
        async with self._session_factory() as session:
            coverage = await fetch_coverage(session, exchange=exchange, symbol=symbol, stored_interval=stored_interval)
            resolved = resolve_range(
                mode=mode,
                requested_start=start,
                requested_end=end,
                coverage=coverage,
                earliest_available=onboard,
                stored_interval=stored_interval,
                now=now,
            )
            gaps = await self._all_gaps(session, exchange, symbol, stored_interval, coverage, resolved)

        # The worker fetches only these gap sub-ranges (never re-fetches covered
        # data — inserts are idempotent), so the expected count is the gap total
        # for every mode. A fully-covered request → 0 → create_job rejects it.
        expected = sum(g.expected_candles(stored_interval, exchange=exchange) for g in gaps)
        estimate = estimate_job_size(expected)

        violations: list[str] = []
        if expected > self._caps.max_candles_per_job:
            violations.append(
                f"expected {expected:,} candles exceeds max_candles_per_job ({self._caps.max_candles_per_job:,})"
            )
        range_days = (resolved.end - resolved.start).days
        if range_days > self._caps.max_history_days:
            violations.append(f"range {range_days}d exceeds max_history_days ({self._caps.max_history_days}d)")

        key = derive_idempotency_key(
            exchange=exchange,
            symbol=symbol,
            stored_interval=stored_interval,
            mode=mode,
            start=resolved.start,
            end=resolved.end,
            requested_by=requested_by,
        )

        return BackfillPlan(
            exchange=exchange,
            symbol=symbol.strip().upper(),
            market_type=market_type,
            requested_interval=requested_interval,
            stored_interval=stored_interval,
            mode=mode,
            start=resolved.start,
            end=resolved.end,
            expected_candles=expected,
            gaps=gaps,
            estimate=estimate,
            symbol_valid=symbol_valid,
            symbol_reason=symbol_reason,
            onboard_time=onboard,
            cap_violations=tuple(violations),
            idempotency_key=key,
        )

    async def _all_gaps(
        self,
        session: Any,
        exchange: str,
        symbol: str,
        stored_interval: str,
        coverage: LocalCoverage,
        resolved: ResolvedRange,
    ) -> tuple[Gap, ...]:
        """Leading/trailing gaps (from coverage min/max) plus interior holes.

        The interior-hole detection is a LEAD-window scan, so it only runs when a
        cheap count check proves holes exist: a series with exactly the expected
        candle count between its first and last bar is dense and is skipped.
        Merged and sorted by start so the worker walks them in order.
        """
        gaps = list(resolved.gaps)
        if coverage.first_open_time is not None and coverage.last_open_time is not None:
            dense_count = (
                expected_candle_count(
                    coverage.first_open_time, coverage.last_open_time, stored_interval, exchange=exchange
                )
                + 1
            )
            if coverage.candle_count < dense_count:
                gaps.extend(
                    await find_interior_gaps(
                        session,
                        exchange=exchange,
                        symbol=symbol,
                        stored_interval=stored_interval,
                        start=resolved.start,
                        end=resolved.end,
                    )
                )
        return tuple(sorted(gaps, key=lambda g: g.start))

    async def create_job(
        self,
        plan: BackfillPlan,
        *,
        requested_by: str,
        correlation_id: str | None,
    ) -> tuple[BackfillJob, bool]:
        """Enforce caps + idempotently insert a queued job. Raises on violations."""
        if not plan.symbol_valid:
            raise BackfillPlanError(plan.symbol_reason or "symbol not tradable")
        if plan.cap_violations:
            raise BackfillCapError("; ".join(plan.cap_violations))
        if plan.expected_candles <= 0:
            raise BackfillPlanError("nothing to backfill (range already fully covered)")

        async with self._session_factory() as session:
            active = await repository.count_active(session)
            if active >= self._caps.max_concurrent_jobs:
                raise BackfillCapError(f"max concurrent jobs reached ({self._caps.max_concurrent_jobs})")
            mine = await repository.count_active(session, requested_by=requested_by)
            if mine >= self._caps.max_jobs_per_requester:
                raise BackfillCapError(f"max jobs per requester reached ({self._caps.max_jobs_per_requester})")

            gaps_json = json.dumps([[g.start.isoformat(), g.end.isoformat()] for g in plan.gaps])
            return await repository.create_or_get(
                session,
                idempotency_key=plan.idempotency_key,
                exchange=plan.exchange,
                symbol=plan.symbol,
                binance_symbol=to_binance_symbol(plan.symbol),
                interval=plan.stored_interval,
                requested_interval=plan.requested_interval,
                market_type=plan.market_type,
                mode=plan.mode,
                requested_start=plan.start,
                requested_end=plan.end,
                expected_candles=plan.expected_candles,
                gaps_remaining_json=gaps_json,
                requested_by=requested_by,
                correlation_id=correlation_id,
            )

    async def get_job(self, job_id: str) -> BackfillJob | None:
        async with self._session_factory() as session:
            return await repository.get_job(session, job_id)

    async def list_jobs(self, *, status: str | None, limit: int) -> list[BackfillJob]:
        async with self._session_factory() as session:
            return await repository.list_jobs(session, status=status, limit=limit)

    async def cancel_job(self, job_id: str) -> bool:
        async with self._session_factory() as session:
            return await repository.request_cancel(session, job_id, now=self._now())
