"""The runner's durable state: one decision per strategy and bar, and the open barriers.

``claim`` is the idempotency point: the decision for a (strategy, bar) is
inserted once, and a second tick that reaches the same bar (a restart, an
overlapping poll) finds it taken and does nothing. ``barriers`` holds the stop
and target of the position the runner opened, which the paper book does not
keep. ``manual_closes`` (migration 0006) holds the closes an operator asked
for by hand, claimed by intent id so a repeat sends nothing.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Protocol

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from strategy_runner_svc.decision import Decision


@dataclass(frozen=True)
class DecisionRecord:
    strategy_id: str
    bar_open_time: datetime
    action: str
    direction: str | None
    reason: str
    intent_id: str | None = None
    verdict: str | None = None
    detail: str | None = None


@dataclass(frozen=True)
class ManualClose:
    """An operator's close of one strategy's position, priced at one closed 1m bar."""

    intent_id: str
    strategy_id: str
    symbol: str
    bar_open_time: datetime
    direction: str
    quantity: float
    actor: str
    verdict: str | None = None
    detail: str | None = None


@dataclass(frozen=True)
class Barriers:
    side: str
    stop_loss: float | None
    take_profit: float | None


class RunnerStore(Protocol):
    async def claim(self, strategy_id: str, bar_open_time: datetime, decision: Decision) -> bool: ...

    async def finish(
        self, strategy_id: str, bar_open_time: datetime, *, intent_id: str | None, verdict: str, detail: str | None
    ) -> None: ...

    async def barriers(self, strategy_id: str) -> Barriers | None: ...

    async def set_barriers(self, strategy_id: str, barriers: Barriers | None) -> None: ...

    async def held_strategy_ids(self) -> list[str]:
        """Strategies the runner opened a position for and still tracks."""
        ...

    async def clear_barriers(self) -> int:
        """Forget every tracked position (a paper reset); how many were dropped."""
        ...

    async def recent(self, strategy_id: str | None, limit: int) -> list[DecisionRecord]: ...

    async def claim_manual(self, record: ManualClose) -> bool:
        """Record a manual close before it is sent; False when its intent id is taken."""
        ...

    async def finish_manual(self, intent_id: str, verdict: str, detail: str | None) -> None: ...

    async def recent_manual(self, strategy_id: str | None, limit: int) -> list[ManualClose]: ...


class InMemoryRunnerStore:
    """For tests and a throwaway run without Postgres."""

    def __init__(self) -> None:
        self.decisions: dict[tuple[str, datetime], DecisionRecord] = {}
        self._barriers: dict[str, Barriers] = {}
        self.manual: dict[str, ManualClose] = {}

    async def claim(self, strategy_id: str, bar_open_time: datetime, decision: Decision) -> bool:
        key = (strategy_id, bar_open_time)
        if key in self.decisions:
            return False
        self.decisions[key] = DecisionRecord(
            strategy_id, bar_open_time, decision.action, decision.direction, decision.reason
        )
        return True

    async def finish(
        self, strategy_id: str, bar_open_time: datetime, *, intent_id: str | None, verdict: str, detail: str | None
    ) -> None:
        key = (strategy_id, bar_open_time)
        self.decisions[key] = replace(self.decisions[key], intent_id=intent_id, verdict=verdict, detail=detail)

    async def barriers(self, strategy_id: str) -> Barriers | None:
        return self._barriers.get(strategy_id)

    async def set_barriers(self, strategy_id: str, barriers: Barriers | None) -> None:
        if barriers is None:
            self._barriers.pop(strategy_id, None)
        else:
            self._barriers[strategy_id] = barriers

    async def held_strategy_ids(self) -> list[str]:
        return sorted(self._barriers)

    async def clear_barriers(self) -> int:
        cleared = len(self._barriers)
        self._barriers = {}
        return cleared

    async def recent(self, strategy_id: str | None, limit: int) -> list[DecisionRecord]:
        rows = [r for r in self.decisions.values() if strategy_id is None or r.strategy_id == strategy_id]
        return sorted(rows, key=lambda r: r.bar_open_time, reverse=True)[:limit]

    async def claim_manual(self, record: ManualClose) -> bool:
        if record.intent_id in self.manual:
            return False
        self.manual[record.intent_id] = record
        return True

    async def finish_manual(self, intent_id: str, verdict: str, detail: str | None) -> None:
        self.manual[intent_id] = replace(self.manual[intent_id], verdict=verdict, detail=detail)

    async def recent_manual(self, strategy_id: str | None, limit: int) -> list[ManualClose]:
        rows = [r for r in self.manual.values() if strategy_id is None or r.strategy_id == strategy_id]
        return sorted(rows, key=lambda r: r.bar_open_time, reverse=True)[:limit]


SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]

_CLAIM = text(
    """
    INSERT INTO strategy_runner.decisions (strategy_id, bar_open_time, action, direction, reason)
    VALUES (:sid, :bar, :action, :direction, :reason)
    ON CONFLICT (strategy_id, bar_open_time) DO NOTHING
    RETURNING strategy_id
    """
)
_FINISH = text(
    """
    UPDATE strategy_runner.decisions
    SET intent_id = :intent_id, verdict = :verdict, detail = :detail, finished_at = now()
    WHERE strategy_id = :sid AND bar_open_time = :bar
    """
)
_GET_BARRIERS = text("SELECT side, stop_loss, take_profit FROM strategy_runner.barriers WHERE strategy_id = :sid")
_PUT_BARRIERS = text(
    """
    INSERT INTO strategy_runner.barriers (strategy_id, side, stop_loss, take_profit)
    VALUES (:sid, :side, :sl, :tp)
    ON CONFLICT (strategy_id) DO UPDATE
    SET side = EXCLUDED.side, stop_loss = EXCLUDED.stop_loss, take_profit = EXCLUDED.take_profit, updated_at = now()
    """
)
_HELD = text("SELECT strategy_id FROM strategy_runner.barriers ORDER BY strategy_id")
_DELETE_BARRIERS = text("DELETE FROM strategy_runner.barriers WHERE strategy_id = :sid")
_CLEAR_BARRIERS = text("DELETE FROM strategy_runner.barriers RETURNING strategy_id")
_RECENT = text(
    """
    SELECT strategy_id, bar_open_time, action, direction, reason, intent_id, verdict, detail
    FROM strategy_runner.decisions
    WHERE (CAST(:sid AS text) IS NULL OR strategy_id = :sid)
    ORDER BY bar_open_time DESC
    LIMIT :limit
    """
)
_CLAIM_MANUAL = text(
    """
    INSERT INTO strategy_runner.manual_closes
        (intent_id, strategy_id, symbol, bar_open_time, direction, quantity, actor)
    VALUES (:intent_id, :sid, :symbol, :bar, :direction, :quantity, :actor)
    ON CONFLICT (intent_id) DO NOTHING
    RETURNING intent_id
    """
)
_FINISH_MANUAL = text(
    """
    UPDATE strategy_runner.manual_closes
    SET verdict = :verdict, detail = :detail, finished_at = now()
    WHERE intent_id = :intent_id
    """
)
_RECENT_MANUAL = text(
    """
    SELECT intent_id, strategy_id, symbol, bar_open_time, direction, quantity, actor, verdict, detail
    FROM strategy_runner.manual_closes
    WHERE (CAST(:sid AS text) IS NULL OR strategy_id = :sid)
    ORDER BY created_at DESC
    LIMIT :limit
    """
)


def _float(value: Any) -> float | None:
    return float(value) if value is not None else None


class PostgresRunnerStore:
    """``strategy_runner.decisions`` and ``strategy_runner.barriers`` (migration 0005)."""

    def __init__(self, session_factory: SessionFactory) -> None:
        self._session = session_factory

    async def claim(self, strategy_id: str, bar_open_time: datetime, decision: Decision) -> bool:
        params = {
            "sid": strategy_id,
            "bar": bar_open_time,
            "action": decision.action,
            "direction": decision.direction,
            "reason": decision.reason[:500],
        }
        async with self._session() as session:
            claimed = (await session.execute(_CLAIM, params)).first() is not None
            await session.commit()
        return claimed

    async def finish(
        self, strategy_id: str, bar_open_time: datetime, *, intent_id: str | None, verdict: str, detail: str | None
    ) -> None:
        params = {
            "sid": strategy_id,
            "bar": bar_open_time,
            "intent_id": intent_id,
            "verdict": verdict,
            "detail": detail[:500] if detail else None,
        }
        async with self._session() as session:
            await session.execute(_FINISH, params)
            await session.commit()

    async def barriers(self, strategy_id: str) -> Barriers | None:
        async with self._session() as session:
            row = (await session.execute(_GET_BARRIERS, {"sid": strategy_id})).first()
        if row is None:
            return None
        return Barriers(side=row.side, stop_loss=_float(row.stop_loss), take_profit=_float(row.take_profit))

    async def set_barriers(self, strategy_id: str, barriers: Barriers | None) -> None:
        async with self._session() as session:
            if barriers is None:
                await session.execute(_DELETE_BARRIERS, {"sid": strategy_id})
            else:
                await session.execute(
                    _PUT_BARRIERS,
                    {"sid": strategy_id, "side": barriers.side, "sl": barriers.stop_loss, "tp": barriers.take_profit},
                )
            await session.commit()

    async def held_strategy_ids(self) -> list[str]:
        async with self._session() as session:
            return [r.strategy_id for r in (await session.execute(_HELD)).all()]

    async def clear_barriers(self) -> int:
        async with self._session() as session:
            cleared = len((await session.execute(_CLEAR_BARRIERS)).all())
            await session.commit()
        return cleared

    async def recent(self, strategy_id: str | None, limit: int) -> list[DecisionRecord]:
        async with self._session() as session:
            rows = (await session.execute(_RECENT, {"sid": strategy_id, "limit": limit})).all()
        return [
            DecisionRecord(
                strategy_id=r.strategy_id,
                bar_open_time=r.bar_open_time,
                action=r.action,
                direction=r.direction,
                reason=r.reason,
                intent_id=r.intent_id,
                verdict=r.verdict,
                detail=r.detail,
            )
            for r in rows
        ]

    async def claim_manual(self, record: ManualClose) -> bool:
        params = {
            "intent_id": record.intent_id,
            "sid": record.strategy_id,
            "symbol": record.symbol,
            "bar": record.bar_open_time,
            "direction": record.direction,
            "quantity": record.quantity,
            "actor": record.actor[:128],
        }
        async with self._session() as session:
            claimed = (await session.execute(_CLAIM_MANUAL, params)).first() is not None
            await session.commit()
        return claimed

    async def finish_manual(self, intent_id: str, verdict: str, detail: str | None) -> None:
        params = {"intent_id": intent_id, "verdict": verdict, "detail": detail[:500] if detail else None}
        async with self._session() as session:
            await session.execute(_FINISH_MANUAL, params)
            await session.commit()

    async def recent_manual(self, strategy_id: str | None, limit: int) -> list[ManualClose]:
        async with self._session() as session:
            rows = (await session.execute(_RECENT_MANUAL, {"sid": strategy_id, "limit": limit})).all()
        return [
            ManualClose(
                intent_id=r.intent_id,
                strategy_id=r.strategy_id,
                symbol=r.symbol,
                bar_open_time=r.bar_open_time,
                direction=r.direction,
                quantity=float(r.quantity),
                actor=r.actor,
                verdict=r.verdict,
                detail=r.detail,
            )
            for r in rows
        ]
