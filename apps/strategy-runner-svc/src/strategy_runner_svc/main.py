"""Strategy runner — approved strategies on paper, one decision per closed bar.

The loop ticks on every closed candle (``market.candle.closed.>``) and at
least every ``poll_seconds``, so a missed event costs a delay, not a bar. Each
tick decides the newest closed bar of every approved strategy once (see
:mod:`strategy_runner_svc.tick`). The HTTP surface reads what the runner
decided and whether its loop is alive; its write routes (behind an operator
token) serve the paper reset.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import datetime
from typing import Any

import httpx
from fastapi import Depends, FastAPI, HTTPException, Query
from platform_security import AuthenticatedPrincipal, JWTSettings, Permission, require_scopes
from pydantic import BaseModel, Field

from platform_config import get_clock
from platform_config.database import close_db, get_session, init_db
from platform_config.nats_client import get_nats
from platform_events.streams import Streams
from platform_observability import get_logger
from platform_observability.app_scaffold import apply_standard_hardening
from strategy_runner_svc.clients import Downstreams
from strategy_runner_svc.config import RunnerSettings
from strategy_runner_svc.manual import close_position
from strategy_runner_svc.store import InMemoryRunnerStore, PostgresRunnerStore, RunnerStore
from strategy_runner_svc.tick import RunnerDeps, TickSummary, run_tick

logger = get_logger(__name__)

SERVICE_NAME = "strategy-runner-svc"
VERSION = "0.1.0"
#: Every symbol and interval of ``Subjects.CANDLE_CLOSED``.
_CANDLES_CLOSED = "market.candle.closed.>"
_DURABLE = "strategy-runner-candles"
_STRATEGY_ID = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$"
_MAX_DECISIONS = 200
_SYMBOL = r"^[A-Z0-9]{2,15}-[A-Z0-9]{2,10}$"
#: What a manual-close outcome is over HTTP; approved and rejected are 200 (the gate answered).
_CLOSE_STATUS = {"no_position": 404, "duplicate": 409, "refused": 503}


class ManualCloseRequest(BaseModel):
    strategy_id: str = Field(pattern=_STRATEGY_ID)
    symbol: str = Field(pattern=_SYMBOL)
    actor: str = Field(min_length=1, max_length=128)


class RunnerLoop:
    """Tick at start, on every closed candle, and at least every ``poll_seconds``."""

    def __init__(
        self, tick: Callable[[], Awaitable[TickSummary]], *, poll_seconds: float, settle_seconds: float
    ) -> None:
        self._tick = tick
        self._poll = poll_seconds
        self._settle = settle_seconds
        self._wake = asyncio.Event()
        self.last_summary: TickSummary | None = None
        self.last_tick_at: datetime | None = None

    async def on_candle_closed(self, _event: dict[str, Any]) -> None:
        self._wake.set()

    async def run(self) -> None:
        while True:
            try:
                self.last_summary = await self._tick()
                self.last_tick_at = get_clock().now()
            except Exception as e:  # noqa: BLE001 — the loop outlives a failed tick
                logger.error("runner_tick_failed", error=repr(e))
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), timeout=self._poll)
            if self._wake.is_set():
                self._wake.clear()
                await asyncio.sleep(self._settle)


def _deps(cfg: RunnerSettings, store: RunnerStore, http: httpx.AsyncClient) -> RunnerDeps:
    downstreams = Downstreams(
        http,
        registry_url=cfg.strategy_registry_url,
        market_data_url=cfg.market_data_url,
        portfolio_url=cfg.portfolio_state_url,
        risk_url=cfg.risk_engine_url,
    )
    return RunnerDeps(
        approved_strategies=downstreams.approved_strategies,
        strategy=downstreams.strategy,
        closed_bars=downstreams.closed_bars,
        position_of=downstreams.position_of,
        paper_equity=downstreams.paper_equity,
        evaluate=downstreams.evaluate,
        publish=get_nats().publish_event,
        store=store,
        now=lambda: get_clock().now(),
    )


async def _start_loop(cfg: RunnerSettings, loop: RunnerLoop) -> asyncio.Task[None]:
    bus = get_nats()
    await bus.connect(cfg.nats_url)
    await bus.subscribe(
        _CANDLES_CLOSED,
        durable=_DURABLE,
        handler=loop.on_candle_closed,
        stream=Streams.for_subject(_CANDLES_CLOSED),
    )
    return asyncio.create_task(loop.run(), name="strategy-runner-loop")


def _operator_guard(cfg: RunnerSettings, jwt_settings: JWTSettings | None) -> Any:
    """``OVERRIDE_RISK`` on write routes, as paper-execution guards its reset."""
    if not cfg.auth_required:

        async def _open() -> None:
            return None

        return Depends(_open)
    return Depends(require_scopes(Permission.OVERRIDE_RISK, settings=jwt_settings or JWTSettings()))


def create_app(
    settings: RunnerSettings | None = None,
    store: RunnerStore | None = None,
    jwt_settings: JWTSettings | None = None,
    deps: RunnerDeps | None = None,
) -> FastAPI:
    """The runner app. Tests pass a store (and ``deps``) and turn the loop off."""
    cfg = settings or RunnerSettings()
    operator = _operator_guard(cfg, jwt_settings)
    owns_db = store is None and cfg.use_postgres_store
    runner_store: RunnerStore = store or (
        PostgresRunnerStore(get_session) if cfg.use_postgres_store else InMemoryRunnerStore()
    )
    http = httpx.AsyncClient(timeout=cfg.downstream_timeout_seconds)

    def current_deps() -> RunnerDeps:
        return deps or _deps(cfg, runner_store, http)

    loop = RunnerLoop(
        lambda: run_tick(current_deps()),
        poll_seconds=cfg.poll_seconds,
        settle_seconds=cfg.settle_seconds,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        logger.info("service_starting", service=SERVICE_NAME, loop=cfg.loop_enabled, durable_store=owns_db)
        if owns_db:
            init_db(cfg.database_url)
        task = await _start_loop(cfg, loop) if cfg.loop_enabled else None
        try:
            yield
        finally:
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
                await get_nats().close()
            await http.aclose()
            if owns_db:
                await close_db()
            logger.info("service_stopping", service=SERVICE_NAME)

    app = FastAPI(title="Strategy Runner", version=VERSION, lifespan=lifespan)
    apply_standard_hardening(
        app,
        service_name=SERVICE_NAME,
        version=VERSION,
        rate_limit_requests=cfg.rate_limit_requests,
        rate_limit_window_seconds=cfg.rate_limit_window_seconds,
    )

    @app.get("/api/v1/runner/decisions", summary="The runner's recent decisions, newest bar first")
    async def decisions(
        strategy_id: str | None = Query(default=None, pattern=_STRATEGY_ID),
        limit: int = Query(default=50, ge=1, le=_MAX_DECISIONS),
    ) -> dict[str, Any]:
        rows = await runner_store.recent(strategy_id, limit)
        manual = await runner_store.recent_manual(strategy_id, limit)
        return {
            "decisions": [{**asdict(r), "bar_open_time": r.bar_open_time.isoformat()} for r in rows],
            "manual_closes": [{**asdict(m), "bar_open_time": m.bar_open_time.isoformat()} for m in manual],
        }

    @app.post("/api/v1/runner/close", summary="Close one strategy's paper position by hand, through the risk gate")
    async def close(body: ManualCloseRequest, principal: AuthenticatedPrincipal | None = operator) -> dict[str, Any]:
        result = await close_position(
            current_deps(), strategy_id=body.strategy_id, symbol=body.symbol, actor=body.actor
        )
        logger.info(
            "runner_manual_close",
            strategy_id=body.strategy_id,
            symbol=body.symbol,
            actor=body.actor,
            caller=principal.subject if principal else "system",
            verdict=result.verdict,
        )
        if result.verdict in _CLOSE_STATUS:
            raise HTTPException(status_code=_CLOSE_STATUS[result.verdict], detail=result.detail)
        return asdict(result)

    @app.post("/api/v1/runner/barriers/clear", summary="Forget every tracked position (part of a paper reset)")
    async def clear_barriers(principal: AuthenticatedPrincipal | None = operator) -> dict[str, int]:
        cleared = await runner_store.clear_barriers()
        logger.info("runner_barriers_cleared", cleared=cleared, actor=principal.subject if principal else "system")
        return {"cleared": cleared}

    @app.get("/api/v1/runner/status", summary="Whether the loop runs, and what its last tick did")
    async def status() -> dict[str, Any]:
        summary = loop.last_summary
        return {
            "loop_enabled": cfg.loop_enabled,
            "poll_seconds": cfg.poll_seconds,
            "last_tick_at": loop.last_tick_at.isoformat() if loop.last_tick_at else None,
            "last_tick": asdict(summary) if summary else None,
        }

    return app


app = create_app()
