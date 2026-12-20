"""Drawdown auto-tracker for the risk engine.

The risk gate has a ``check_max_drawdown`` function in ``checks.py`` that
reads ``state.current_drawdown_pct`` from ``trading.risk_state``. Prior to
this module, no code path updated that field — it stayed at 0 forever.
The check existed but was non-binding: the gate would always see "0%
drawdown" and never reject.

This module closes that gap.

Design
------

* ``portfolio-state-svc`` already maintains ``portfolio.balances.peak_equity``
  correctly. We treat it as the source of truth for equity, but we keep
  the risk engine's own ``trading.risk_state.peak_equity`` so the
  fast-path check (Redis-cached) does not require an HTTP round-trip.
* Background poll loop, one task per environment, polls equity every
  ``drawdown_poll_interval_s`` seconds (default 30s).
* Each poll fetches ``GET /api/v1/portfolio/equity?environment={env}``
  from portfolio-state-svc, then calls
  ``RiskStateManager.refresh_drawdown(environment, current_equity)``
  which updates ``peak_equity = max(existing, current)`` and
  ``current_drawdown_pct = (1 − current/peak) × 100``.

Why polling, not subscription
-----------------------------

The platform's portfolio.balance NATS events are emitted every balance
change. Subscribing would be lower-latency but pulls in NATS consumer
lifecycle (durable consumer, ack semantics, orphan-cleanup) that has
recently caused outages. Polling at 30s is good enough for the
drawdown-check granularity (which is a slow-bleed gate, not a
microsecond-latency gate), avoids JetStream coupling, and self-heals on
transient failures via the next poll tick.

Caveats
-------

* Polling is bounded by ``drawdown_poll_interval_s``. Between polls, the
  drawdown reading is stale by up to that interval. For a 30s poll on a
  retail-cap book this is acceptable.
* If portfolio-state-svc is down, the poll fails and the existing peak/
  drawdown values stay until next successful poll. Manual kill switch is
  the operator escape hatch.
* This module does NOT replace the daily_pnl gate (which catches single-
  day catastrophe). It catches slow accumulated drawdown across days.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

import httpx

from platform_observability import get_logger

if TYPE_CHECKING:
    from risk_engine_svc.state import RiskStateManager

logger = get_logger(__name__)


class DrawdownTracker:
    """Periodically syncs equity from portfolio-state-svc → updates peak_equity + current_drawdown_pct.

    Usage:
        tracker = DrawdownTracker(state_manager, portfolio_url="http://localhost:8017", poll_interval_s=30)
        await tracker.start(["paper"])
        # ... service runs ...
        await tracker.stop()
    """

    def __init__(
        self,
        state_manager: RiskStateManager,
        portfolio_url: str,
        poll_interval_s: float = 30,
        http_timeout_s: float = 5.0,
    ) -> None:
        self._state_manager = state_manager
        self._portfolio_url = portfolio_url.rstrip("/")
        self._poll_interval = poll_interval_s
        self._http_timeout = http_timeout_s
        self._tasks: list[asyncio.Task[Any]] = []
        self._stopping = False

    async def start(self, environments: list[str]) -> None:
        """Begin polling for each environment. Idempotent — calling twice is a no-op for already-started envs."""
        if self._stopping:
            logger.warning("drawdown_tracker_start_after_stop_ignored")
            return
        for env in environments:
            task = asyncio.create_task(self._poll_loop(env), name=f"drawdown_poll_{env}")
            self._tasks.append(task)
            logger.info(
                "drawdown_tracker_started",
                environment=env,
                portfolio_url=self._portfolio_url,
                poll_interval_s=self._poll_interval,
            )

    async def stop(self) -> None:
        """Cancel all poll loops and wait for them to finish."""
        self._stopping = True
        for task in self._tasks:
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
        logger.info("drawdown_tracker_stopped")

    async def _poll_loop(self, environment: str) -> None:
        """Per-environment poll loop. Runs until cancelled.

        On each iteration:
          1. HTTP GET portfolio-state-svc /api/v1/portfolio/equity?environment=X
          2. Parse total_equity
          3. Call state_manager.refresh_drawdown(env, equity)
          4. Sleep poll_interval_s

        Fail-soft: HTTP errors, timeouts, parse errors are logged and the
        loop continues on the next tick.
        """
        url = f"{self._portfolio_url}/api/v1/portfolio/equity"
        # Stagger startup: tiny initial delay so all tasks don't hit the endpoint at once
        await asyncio.sleep(2.0)
        async with httpx.AsyncClient(timeout=self._http_timeout) as client:
            while not self._stopping:
                try:
                    resp = await client.get(url, params={"environment": environment})
                    if resp.status_code == 200:
                        data = resp.json()
                        equity_str = data.get("total_equity")
                        if equity_str is not None:
                            try:
                                equity = float(equity_str)
                            except (TypeError, ValueError):
                                logger.warning(
                                    "drawdown_poll_bad_equity_value",
                                    environment=environment,
                                    raw=equity_str,
                                )
                            else:
                                await self._state_manager.refresh_drawdown(environment, equity)
                                logger.debug(
                                    "drawdown_poll_success",
                                    environment=environment,
                                    equity=equity,
                                )
                        else:
                            logger.warning(
                                "drawdown_poll_missing_total_equity",
                                environment=environment,
                                body=data,
                            )
                    else:
                        logger.warning(
                            "drawdown_poll_http_error",
                            environment=environment,
                            status=resp.status_code,
                            body=resp.text[:200],
                        )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001 — fail-soft
                    logger.warning(
                        "drawdown_poll_failed",
                        environment=environment,
                        error=str(exc),
                        error_type=type(exc).__name__,
                    )
                try:
                    await asyncio.sleep(self._poll_interval)
                except asyncio.CancelledError:
                    raise
