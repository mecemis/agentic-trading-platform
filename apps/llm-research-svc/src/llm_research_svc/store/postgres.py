"""Postgres-backed research store (``research`` schema, migration 0029).

Append-only. ``append_signal`` relies on the UNIQUE(dedup_key) constraint for
authoritative idempotency (INSERT ... ON CONFLICT DO NOTHING), so at-least-once
delivery / overlapping cycles cannot double-publish the same event.
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from llm_research_svc.store.base import OutcomeRecord
from platform_events.payloads.research import ResearchSignalPayload


class PostgresResearchStore:
    """SignalStore backed by the ``research`` schema."""

    def __init__(self, *, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def append_signal(self, signal: ResearchSignalPayload, *, environment: str) -> bool:
        params = {
            "signal_id": signal.signal_id,
            "dedup_key": signal.dedup_key,
            "event_type": signal.event_type.value,
            "symbols": json.dumps(list(signal.symbols)),
            "direction": signal.direction.value,
            "risk_flags": json.dumps([f.value for f in signal.risk_flags]),
            "sentiment_score": signal.sentiment_score,
            "confidence": signal.confidence,
            "horizon": signal.horizon.value,
            "summary": signal.summary,
            "evidence_urls": json.dumps(list(signal.evidence_urls)),
            "source": signal.source,
            "source_hashes": json.dumps(list(signal.source_hashes)),
            "model_id": signal.model_id,
            "prompt_version": signal.prompt_version,
            "environment": environment,
            "observed_at": signal.observed_at,
            "as_of": signal.as_of,
        }
        async with self._session_factory() as session:
            result = await session.execute(
                text(
                    """
                    INSERT INTO research.signals (
                        signal_id, dedup_key, event_type, symbols, direction, risk_flags,
                        sentiment_score, confidence, horizon, summary, evidence_urls, source,
                        source_hashes, model_id, prompt_version, environment, observed_at, as_of
                    ) VALUES (
                        :signal_id, :dedup_key, :event_type, CAST(:symbols AS JSONB), :direction,
                        CAST(:risk_flags AS JSONB), :sentiment_score, :confidence, :horizon, :summary,
                        CAST(:evidence_urls AS JSONB), :source, CAST(:source_hashes AS JSONB),
                        :model_id, :prompt_version, :environment, :observed_at, :as_of
                    )
                    ON CONFLICT (dedup_key) DO NOTHING
                    RETURNING signal_id
                    """
                ),
                params,
            )
            inserted = result.first() is not None
            await session.commit()
        return inserted

    async def append_llm_call(self, record: dict[str, Any]) -> None:
        params = {
            "signal_id": record.get("signal_id"),
            "tag": record["tag"],
            "model_id": record["model_id"],
            "prompt_version": record["prompt_version"],
            "source_hashes": json.dumps(record.get("source_hashes", [])),
            "request": record.get("request", ""),
            "response": json.dumps(record.get("response", {})),
            "input_tokens": record.get("input_tokens", 0),
            "output_tokens": record.get("output_tokens", 0),
            "cost_usd": record.get("cost_usd", 0.0),
        }
        async with self._session_factory() as session:
            await session.execute(
                text(
                    """
                    INSERT INTO research.llm_calls (
                        signal_id, tag, model_id, prompt_version, source_hashes,
                        request, response, input_tokens, output_tokens, cost_usd
                    ) VALUES (
                        :signal_id, :tag, :model_id, :prompt_version, CAST(:source_hashes AS JSONB),
                        :request, CAST(:response AS JSONB), :input_tokens, :output_tokens, :cost_usd
                    )
                    """
                ),
                params,
            )
            await session.commit()

    async def record_outcome(self, outcome: OutcomeRecord) -> None:
        async with self._session_factory() as session:
            await session.execute(
                text(
                    """
                    INSERT INTO research.outcomes
                        (signal_id, horizon_end, adverse, realized_return, brier, scoreable)
                    VALUES (:signal_id, :horizon_end, :adverse, :realized_return, :brier, :scoreable)
                    ON CONFLICT (signal_id) DO NOTHING
                    """
                ),
                {
                    "signal_id": outcome.signal_id,
                    "horizon_end": outcome.horizon_end,
                    "adverse": outcome.adverse,
                    "realized_return": outcome.realized_return,
                    "brier": outcome.brier,
                    "scoreable": outcome.scoreable,
                },
            )
            await session.commit()

    async def signals_needing_outcomes(self, *, horizon_hours: int) -> list[dict[str, Any]]:
        """Signals whose horizon has elapsed and that lack an outcome row."""
        async with self._session_factory() as session:
            result = await session.execute(
                text(
                    """
                    SELECT s.signal_id, s.event_type, s.symbols, s.confidence, s.observed_at, s.as_of
                    FROM research.signals s
                    LEFT JOIN research.outcomes o ON o.signal_id = s.signal_id
                    WHERE o.signal_id IS NULL
                      AND s.as_of + make_interval(hours => :horizon) <= NOW()
                    ORDER BY s.as_of ASC
                    LIMIT 500
                    """
                ),
                {"horizon": horizon_hours},
            )
            return [dict(row._mapping) for row in result]
