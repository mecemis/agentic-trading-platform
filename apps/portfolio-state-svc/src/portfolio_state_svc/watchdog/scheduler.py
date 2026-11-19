"""Watchdog scheduler — check_once + run_forever (alert + auto-close)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING
from uuid import uuid4

import httpx

from platform_events.envelope import EventEnvelope
from platform_events.subjects import Subjects
from platform_observability import get_logger
from platform_observability.metrics import (
    live_portfolio_drift_rows,
    paper_portfolio_drift_rows,
    watchdog_live_skipped_total,
    watchdog_paper_skipped_total,
)
from portfolio_state_svc.watchdog.closer import (
    build_approved_payload,
    build_close_request,
)
from portfolio_state_svc.watchdog.cooldown import CloseCooldown
from portfolio_state_svc.watchdog.detector import (
    DetectorSettings,
    detect_violations,
)
from portfolio_state_svc.watchdog.models import (
    CloseAttempt,
    CloseOutcome,
    TickSummary,
    Violation,
)
from portfolio_state_svc.watchdog.trailing import update_high_water_mark

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Sequence
    from contextlib import AbstractAsyncContextManager
    from datetime import datetime

    from sqlalchemy.ext.asyncio import AsyncSession

    from portfolio_state_svc.config import PortfolioStateSettings
    from portfolio_state_svc.watchdog.models import OpenPositionView
    from portfolio_state_svc.watchdog.risk_client import RiskEngineClient

logger = get_logger(__name__)


@dataclass
class WatchdogDeps:
    """Injected dependencies — keeps check_once testable."""

    db_session_factory: Callable[[], AbstractAsyncContextManager[AsyncSession]]
    open_positions: Callable[..., Awaitable[Sequence[OpenPositionView]]]
    degraded_strategies: Callable[..., Awaitable[dict[str, tuple[datetime, str | None]]]]
    clock: Callable[[], datetime]
    # Rule D dependency. Returns ``{strategy_id: cumulative_realized_pnl}``
    # summed across all positions (open + flat) for that strategy.
    # Optional for backwards-compat: when None or returning {}, Rule D
    # silently skips. The watchdog wiring supplies the real reader.
    cumulative_realized_pnl: Callable[..., Awaitable[dict[str, float]]] | None = None
    # Rule D windowing (PR #46): the per-strategy PnL anchor that's
    # subtracted from cumulative_realized_pnl before threshold check.
    # ``None`` falls back to legacy all-time semantics — backward-compat
    # for tests + old wiring sites that don't supply it yet.
    watchdog_pnl_anchors: Callable[..., Awaitable[dict[str, float]]] | None = None
    # Auto-close (PR-B). All None when auto_close is disabled — the
    # alert-only path from PR-A is preserved.
    risk_client: RiskEngineClient | None = None
    nats_publish: Callable[[str, EventEnvelope], Awaitable[None]] | None = None
    # Paper-side drift guard. Returns the number of rows where
    # ``portfolio.positions`` paper view disagrees with
    # ``trading.paper_positions``. When > 0, the scheduler drops
    # paper violations from the tick — see
    # ``docs/runbooks/2026-05-08-paper-portfolio-drift-and-fix.md``.
    # ``None`` disables the guard (back-compat for tests + old wirings).
    paper_drift_count: Callable[..., Awaitable[int]] | None = None
    # Live-side analog. Returns the number of rows where
    # ``portfolio.positions`` live view disagrees with the position state
    # derived from aggregated ``live_execution.orders``. Same skip-on-
    # drift semantics as paper. ``None`` disables.
    live_drift_count: Callable[..., Awaitable[int]] | None = None
    # Phase 2 (order-management): advance trailing-stop HWM each tick.
    # Optional for back-compat — when None, the HWM update is skipped.
    update_position_trailing_state: Callable[..., Awaitable[None]] | None = None
    # Remembers published closes between ticks so one in flight is not re-sent
    # every tick (see ``watchdog_close_cooldown_seconds``). ``None`` disables.
    close_cooldown: CloseCooldown | None = None


#: Violations that enforce an exit the position was deliberately OPENED with,
#: rather than a defensive override of the strategy's own judgement. Only these
#: are eligible for the narrow ``watchdog_protective_close_enabled`` gate.
_PROTECTIVE_VIOLATION_KINDS = frozenset({"barrier_breach", "trailing_stop_breach"})


def _is_closable(violation: Violation, *, settings: PortfolioStateSettings) -> bool:
    """Should this tick act on the violation, or only alert on it?

    ``watchdog_auto_close_enabled`` is the blanket switch and covers every rule.
    ``watchdog_protective_close_enabled`` is the narrow one and covers only the
    protective exits — so an operator can make stop-losses binding without also
    making "older than a week" a reason to flatten a winning position.
    """
    if settings.watchdog_auto_close_enabled:
        return True
    return settings.watchdog_protective_close_enabled and violation.violation_kind in _PROTECTIVE_VIOLATION_KINDS


def _may_publish_close(
    key: tuple[str, str, str, str],
    *,
    deps: WatchdogDeps,
    settings: PortfolioStateSettings,
) -> bool:
    """Can a close for this position be published on this tick?

    No when its environment is outside ``watchdog_close_environments`` (nothing
    would consume it), or when a close for it went out within the cooldown.
    Either way the violation itself has already been logged and counted.
    """
    environment = key[0]
    if environment not in settings.watchdog_close_environments:
        logger.info("watchdog_close_skipped_environment", environment=environment, symbol=key[2], strategy_id=key[3])
        return False
    cooldown = deps.close_cooldown
    if cooldown is not None and cooldown.is_cooling(
        key, now=deps.clock(), cooldown_seconds=settings.watchdog_close_cooldown_seconds
    ):
        logger.info("watchdog_close_skipped_cooldown", environment=environment, symbol=key[2], strategy_id=key[3])
        return False
    return True


async def _maybe_update_trailing_state(
    *,
    position: OpenPositionView,
    db: AsyncSession,
    db_update_fn: Callable[..., Awaitable[None]],
) -> None:
    """If position has trailing_stop_state and price moved favorably, advance HWM and persist.

    Reads the trail distance from the state (stored at init time by
    ``trailing.initialize_trailing_state``): either ``trail_distance_bps`` or
    ``atr_at_entry`` + ``trail_atr_mult``. Skips no-op updates by object
    identity (`update_high_water_mark` returns the same dict on no advance),
    including states that carry neither distance.
    """
    if position.trailing_stop_state is None:
        return
    atr_str = position.trailing_stop_state.get("atr_at_entry")
    atr: Decimal | None = None
    if atr_str is not None:
        try:
            atr = Decimal(str(atr_str))
        except (InvalidOperation, TypeError):
            atr = None
    if atr is None and position.trailing_stop_state.get("trail_distance_bps") is None:
        # Legacy state from before atr_at_entry was stored, and no bps
        # distance either — can't compute a new trail.
        return
    new_state = update_high_water_mark(
        state=position.trailing_stop_state,
        side=position.side,
        current_price=Decimal(str(position.current_price)),
        atr=atr,
    )
    if new_state is position.trailing_stop_state:
        return
    await db_update_fn(
        db,
        environment=position.environment,
        venue=position.venue,
        symbol=position.symbol,
        strategy_id=position.strategy_id,
        trailing_stop_state=new_state,
    )
    # Phase 7.2: count HWM advances.
    try:
        from platform_observability.metrics import trailing_stop_hwm_advances_total

        trailing_stop_hwm_advances_total.labels(
            symbol=position.symbol,
            strategy_id=position.strategy_id,
        ).inc()
    except Exception:  # noqa: BLE001
        pass


def _emit_violation(violation: Violation) -> None:
    """Log + Prom-counter side effects for a single violation."""
    logger.info(
        "watchdog_violation",
        environment=violation.environment,
        venue=violation.venue,
        symbol=violation.symbol,
        strategy_id=violation.strategy_id,
        violation_kind=violation.violation_kind,
        detected_at=violation.detected_at.isoformat(),
        quantity=violation.quantity,
        avg_entry_price=violation.avg_entry_price,
        current_unrealized_pnl=violation.current_unrealized_pnl,
        **violation.detail,
    )


def _attempt_record(
    position: OpenPositionView,
    intent_id: str,
    trace_id: str,
) -> CloseAttempt:
    """Build a CloseAttempt for a position before request construction."""
    return CloseAttempt(
        environment=position.environment,
        symbol=position.symbol,
        strategy_id=position.strategy_id,
        side=position.side,
        quantity=position.quantity,
        notional_value=0.0,
        intent_id=intent_id,
        trace_id=trace_id,
    )


async def _attempt_close(
    *,
    deps: WatchdogDeps,
    position: OpenPositionView,
) -> CloseOutcome:
    """Attempt to close one violating position via risk-engine + NATS.

    Returns a CloseOutcome describing the result. Caller (check_once)
    aggregates outcomes into TickSummary counters.
    """
    if deps.risk_client is None or deps.nats_publish is None:
        return CloseOutcome(
            attempt=_attempt_record(position, "", ""),
            result="skipped",
            detail="auto_close not wired",
        )

    trace_id = str(uuid4())
    intent_id = str(uuid4())
    try:
        request = build_close_request(position=position, trace_id=trace_id)
    except ValueError as exc:
        return CloseOutcome(
            attempt=_attempt_record(position, intent_id, trace_id),
            result="skipped",
            detail=str(exc),
        )

    attempt = CloseAttempt(
        environment=position.environment,
        symbol=position.symbol,
        strategy_id=position.strategy_id,
        side=position.side,
        quantity=position.quantity,
        notional_value=float(request.notional_value),
        intent_id=intent_id,
        trace_id=trace_id,
    )

    logger.info("watchdog_close_attempted", **attempt.__dict__)

    try:
        risk_response = await deps.risk_client.evaluate(request)
    except (httpx.TimeoutException, httpx.HTTPError) as exc:
        logger.error(
            "watchdog_close_http_error",
            error=str(exc),
            **attempt.__dict__,
        )
        return CloseOutcome(attempt=attempt, result="http_error", detail=str(exc))

    if risk_response.verdict != "approved":
        rcf = risk_response.checks_failed
        reason = (rcf[0].reason or rcf[0].check_name) if rcf else "no specific check"
        logger.info(
            "watchdog_close_rejected",
            verdict=risk_response.verdict,
            reason=reason,
            **attempt.__dict__,
        )
        return CloseOutcome(attempt=attempt, result="risk_rejected", detail=reason)

    payload = build_approved_payload(
        request=request,
        intent_id=intent_id,
        risk_checks_passed=[c.check_name for c in risk_response.checks_passed],
        now=deps.clock(),
    )
    envelope = EventEnvelope.create(
        event_type="signal.intent.approved",
        source="portfolio-state-svc-watchdog",
        environment=position.environment,  # type: ignore[arg-type]
        payload=payload.model_dump(mode="json"),
        trace_id=trace_id,
    )
    subject = Subjects.INTENT_APPROVED.format(
        env=position.environment,
        symbol=position.symbol,
    )
    try:
        await deps.nats_publish(subject, envelope)
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "watchdog_close_nats_error",
            error=str(exc),
            **attempt.__dict__,
        )
        return CloseOutcome(attempt=attempt, result="nats_error", detail=str(exc))

    logger.info("watchdog_close_published", subject=subject, **attempt.__dict__)
    return CloseOutcome(attempt=attempt, result="approved_and_published")


async def check_once(
    deps: WatchdogDeps,
    *,
    settings: PortfolioStateSettings,
) -> TickSummary:
    """Run one watchdog tick: read state, detect, emit alerts, optionally close."""
    tick_id = uuid4()
    started = deps.clock()
    logger.info("watchdog_tick_started", tick_id=str(tick_id))

    positions_seen = 0
    violations_found = 0
    by_kind: dict[str, int] = {}
    status = "completed"
    close_attempted = 0
    close_approved_published = 0
    close_risk_rejected = 0
    close_http_errors = 0
    close_nats_errors = 0

    paper_drift = 0
    live_drift = 0
    paper_skipped = False
    live_skipped = False
    try:
        async with deps.db_session_factory() as db:
            positions = await deps.open_positions(db)
            degraded = await deps.degraded_strategies(
                db,
                lookback_hours=settings.watchdog_degraded_lookback_hours,
            )
            # Rule D — fetch cumulative realized PnL per strategy. Skip
            # if the dependency wasn't wired (backwards-compat with old
            # WatchdogDeps construction sites + tests).
            cumulative_pnl: dict[str, float] = {}
            if deps.cumulative_realized_pnl is not None:
                cumulative_pnl = await deps.cumulative_realized_pnl(db)
            # Windowed Rule D: per-strategy PnL anchor (set on
            # activation). Missing → empty dict → detector treats
            # anchor=0 → legacy all-time semantics (back-compat).
            pnl_anchors: dict[str, float] = {}
            if deps.watchdog_pnl_anchors is not None:
                pnl_anchors = await deps.watchdog_pnl_anchors(db)
            # Per-env drift guards. When the portfolio.positions mirror
            # disagrees with the source-of-truth ledger (paper:
            # trading.paper_positions; live: live_execution.orders), we
            # can't trust the watchdog's view and must skip violations
            # for that env to avoid acting on stale state. See
            # ``docs/runbooks/2026-05-08-paper-portfolio-drift-and-fix.md``.
            if deps.paper_drift_count is not None:
                paper_drift = await deps.paper_drift_count(db)
            if deps.live_drift_count is not None:
                live_drift = await deps.live_drift_count(db)

        # Always publish the gauges — 0 is the healthy steady state.
        paper_portfolio_drift_rows.set(paper_drift)
        live_portfolio_drift_rows.set(live_drift)
        if paper_drift > 0:
            had_paper_positions = any(p.environment == "paper" for p in positions)
            logger.warning(
                "watchdog_paper_drift_detected",
                drift_rows=paper_drift,
                action="dropping_paper_positions_from_tick",
            )
            positions = [p for p in positions if p.environment != "paper"]
            if had_paper_positions:
                paper_skipped = True
                watchdog_paper_skipped_total.inc()
        if live_drift > 0:
            had_live_positions = any(p.environment == "live" for p in positions)
            logger.warning(
                "watchdog_live_drift_detected",
                drift_rows=live_drift,
                action="dropping_live_positions_from_tick",
            )
            positions = [p for p in positions if p.environment != "live"]
            if had_live_positions:
                live_skipped = True
                watchdog_live_skipped_total.inc()

        positions_seen = len(positions)

        # Phase 2 (order-management): advance HWM for positions with trailing stops.
        # Done in a fresh DB session so the update commits together before
        # detect_violations runs this tick.
        if deps.update_position_trailing_state is not None:
            async with deps.db_session_factory() as db:
                for pos in positions:
                    await _maybe_update_trailing_state(
                        position=pos,
                        db=db,
                        db_update_fn=deps.update_position_trailing_state,
                    )
                await db.commit()

        detector_settings = DetectorSettings(
            max_position_age_hours=settings.watchdog_max_position_age_hours,
            max_drawdown_pct=settings.watchdog_max_drawdown_pct,
            max_cumulative_loss_usd=settings.watchdog_max_cumulative_loss_usd,
            barrier_enforcement_enabled=settings.watchdog_barrier_enforcement_enabled,
            trailing_stop_enforcement_enabled=settings.watchdog_trailing_enforcement_enabled,
        )
        violations = detect_violations(
            positions=positions,
            degraded=degraded,
            settings=detector_settings,
            now=deps.clock(),
            cumulative_realized_pnl=cumulative_pnl,
            watchdog_pnl_anchors=pnl_anchors,
        )
        violations_found = len(violations)
        for v in violations:
            by_kind[v.violation_kind] = by_kind.get(v.violation_kind, 0) + 1
            _emit_violation(v)

        closable = [v for v in violations if _is_closable(v, settings=settings)]
        if closable:
            # Keyed by venue too: positions are per (env, venue, symbol,
            # strategy_id), so a venue-less key collapsed two same-symbol rows
            # into one — closing whichever landed last in the dict and leaving
            # the other's stop unacted on.
            positions_by_key = {(p.environment, p.venue, p.symbol, p.strategy_id): p for p in positions}
            seen: set[tuple[str, str, str, str]] = set()
            for v in closable:
                key = (v.environment, v.venue, v.symbol, v.strategy_id)
                if key in seen:
                    continue
                seen.add(key)
                position = positions_by_key.get(key)
                if position is None:
                    continue
                if not _may_publish_close(key, deps=deps, settings=settings):
                    continue
                outcome = await _attempt_close(deps=deps, position=position)
                close_attempted += 1
                if outcome.result == "approved_and_published":
                    close_approved_published += 1
                    if deps.close_cooldown is not None:
                        deps.close_cooldown.record(key, at=deps.clock())
                elif outcome.result == "risk_rejected":
                    close_risk_rejected += 1
                elif outcome.result == "http_error":
                    close_http_errors += 1
                elif outcome.result == "nats_error":
                    close_nats_errors += 1
    except Exception as exc:  # noqa: BLE001
        logger.exception("watchdog_tick_aborted", error=str(exc))
        status = "failed"

    completed = deps.clock()
    logger.info(
        "watchdog_tick_finished",
        tick_id=str(tick_id),
        status=status,
        positions_seen=positions_seen,
        violations_found=violations_found,
        by_kind=by_kind,
        close_attempted=close_attempted,
        close_approved_published=close_approved_published,
        close_risk_rejected=close_risk_rejected,
        close_http_errors=close_http_errors,
        close_nats_errors=close_nats_errors,
        paper_drift_rows=paper_drift,
        paper_skipped=paper_skipped,
        live_drift_rows=live_drift,
        live_skipped=live_skipped,
    )
    return TickSummary(
        tick_id=tick_id,
        status=status,
        positions_seen=positions_seen,
        violations_found=violations_found,
        by_kind=by_kind,
        started_at=started,
        completed_at=completed,
        close_attempted=close_attempted,
        close_approved_published=close_approved_published,
        close_risk_rejected=close_risk_rejected,
        close_http_errors=close_http_errors,
        close_nats_errors=close_nats_errors,
    )


async def run_forever(
    deps: WatchdogDeps,
    *,
    settings: PortfolioStateSettings,
) -> None:
    """Run check_once on a fixed cadence until cancelled."""
    interval = settings.watchdog_interval_seconds
    logger.info("watchdog_loop_starting", interval_seconds=interval)
    await asyncio.sleep(interval)
    while True:
        try:
            await check_once(deps, settings=settings)
        except asyncio.CancelledError:
            logger.info("watchdog_loop_cancelled")
            raise
        except Exception as exc:  # noqa: BLE001
            logger.exception("watchdog_loop_tick_failed", error=str(exc))
        await asyncio.sleep(interval)
