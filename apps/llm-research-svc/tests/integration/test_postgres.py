"""Integration tests against a real Postgres (research schema, migration 0029).

Skips cleanly if the DB/schema is not reachable (run `make docker-up` then
`cd infrastructure/alembic && uv run alembic upgrade head`). Isolates with a
``pgtest-`` id / ``_pgtest`` source prefix and cleans up after each test.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from llm_research_svc.ingest.narrative_reader import NarrativeObservationReader
from llm_research_svc.store.base import OutcomeRecord
from llm_research_svc.store.postgres import PostgresResearchStore
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from platform_events.payloads.research import (
    ResearchDirection,
    ResearchEventType,
    ResearchHorizon,
    ResearchRiskFlag,
    ResearchSignalPayload,
)

pytestmark = pytest.mark.integration

_DB_URL = os.environ.get(
    "LLM_RESEARCH_TEST_DATABASE_URL",
    os.environ.get("DATABASE_URL")
    or os.environ.get("PLATFORM_DATABASE_URL", "postgresql+asyncpg://platform:platform@localhost:5432/platform"),
)


def _signal(*, signal_id: str, dedup_key: str, as_of: datetime, symbols: list[str]) -> ResearchSignalPayload:
    return ResearchSignalPayload(
        signal_id=signal_id,
        event_type=ResearchEventType.TOKEN_UNLOCK,
        symbols=symbols,
        direction=ResearchDirection.BEARISH,
        risk_flags=[ResearchRiskFlag.REDUCE_ONLY],
        sentiment_score=-0.4,
        confidence=0.82,
        horizon=ResearchHorizon.SWING,
        summary="pgtest unlock",
        evidence_urls=["https://defillama.com/unlocks/solana"],
        source="_pgtest",
        source_hashes=["pgtesthash"],
        model_id="claude-test",
        prompt_version="v1",
        observed_at=as_of,
        as_of=as_of,
        dedup_key=dedup_key,
    )


@pytest_asyncio.fixture
async def sessionmaker_fx() -> AsyncIterator[async_sessionmaker]:
    engine = create_async_engine(_DB_URL)
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1 FROM research.signals LIMIT 1"))
    except Exception as exc:  # noqa: BLE001
        await engine.dispose()
        pytest.skip(f"research schema not reachable (docker-up + alembic upgrade head): {exc}")
    sm = async_sessionmaker(engine, expire_on_commit=False)
    try:
        yield sm
    finally:
        async with engine.begin() as conn:
            # llm_calls has no FK to signals (nullable signal_id), so sweep it
            # explicitly; outcomes cascade-delete with their signal.
            await conn.execute(text("DELETE FROM research.llm_calls WHERE signal_id LIKE 'pgtest-%'"))
            await conn.execute(text("DELETE FROM research.signals WHERE source = '_pgtest'"))
            await conn.execute(text("DELETE FROM narrative.observations WHERE source = '_pgtest'"))
        await engine.dispose()


async def test_append_signal_is_idempotent_on_dedup_key(sessionmaker_fx: async_sessionmaker) -> None:
    store = PostgresResearchStore(session_factory=sessionmaker_fx)
    now = datetime.now(UTC)
    sig = _signal(signal_id="pgtest-1", dedup_key="pgtest-dk-1", as_of=now, symbols=["SOL-USDT"])

    first = await store.append_signal(sig, environment="shadow")
    # Same dedup_key, different signal_id -> must NOT create a second row.
    dup = _signal(signal_id="pgtest-2", dedup_key="pgtest-dk-1", as_of=now, symbols=["SOL-USDT"])
    second = await store.append_signal(dup, environment="shadow")

    assert first is True
    assert second is False


async def test_outcome_lifecycle(sessionmaker_fx: async_sessionmaker) -> None:
    store = PostgresResearchStore(session_factory=sessionmaker_fx)
    now = datetime.now(UTC)

    matured = _signal(
        signal_id="pgtest-matured", dedup_key="pgtest-dk-matured", as_of=now - timedelta(hours=2), symbols=["SOL-USDT"]
    )
    fresh = _signal(signal_id="pgtest-fresh", dedup_key="pgtest-dk-fresh", as_of=now, symbols=["SOL-USDT"])
    await store.append_signal(matured, environment="shadow")
    await store.append_signal(fresh, environment="shadow")

    # horizon=1h -> only the matured signal is due; the fresh one is not.
    pending = await store.signals_needing_outcomes(horizon_hours=1)
    pending_ids = {row["signal_id"] for row in pending}
    assert "pgtest-matured" in pending_ids
    assert "pgtest-fresh" not in pending_ids

    await store.record_outcome(
        OutcomeRecord(
            signal_id="pgtest-matured",
            horizon_end=now,
            adverse=True,
            realized_return=-0.07,
            brier=0.04,
        )
    )

    # Once labeled, it drops out of the pending set.
    pending_after = await store.signals_needing_outcomes(horizon_hours=1)
    assert "pgtest-matured" not in {row["signal_id"] for row in pending_after}


async def test_append_llm_call_round_trip(sessionmaker_fx: async_sessionmaker) -> None:
    store = PostgresResearchStore(session_factory=sessionmaker_fx)
    now = datetime.now(UTC)
    sig = _signal(signal_id="pgtest-llm", dedup_key="pgtest-dk-llm", as_of=now, symbols=["SOL-USDT"])
    await store.append_signal(sig, environment="shadow")

    await store.append_llm_call(
        {
            "signal_id": "pgtest-llm",
            "tag": "classify",
            "model_id": "qwen2.5:7b",
            "prompt_version": "v1",
            "source_hashes": ["pgtesthash"],
            "request": "Title: SOL unlock cliff...",
            "response": {"event_type": "token_unlock", "confidence": 0.82},
            "input_tokens": 512,
            "output_tokens": 64,
            "cost_usd": 0.0,
        }
    )

    async with sessionmaker_fx() as session:
        row = (
            await session.execute(
                text(
                    "SELECT tag, model_id, response, input_tokens FROM research.llm_calls "
                    "WHERE signal_id = 'pgtest-llm'"
                )
            )
        ).one()
    assert row.tag == "classify"
    assert row.model_id == "qwen2.5:7b"
    assert row.response["event_type"] == "token_unlock"  # JSONB round-trips as a dict
    assert row.input_tokens == 512


async def test_unscoreable_outcome_round_trip(sessionmaker_fx: async_sessionmaker) -> None:
    # An unscoreable outcome stores NULL metrics + scoreable=false, and still
    # drops the signal from the pending set (terminal state, no re-query leak).
    store = PostgresResearchStore(session_factory=sessionmaker_fx)
    now = datetime.now(UTC)
    sig = _signal(signal_id="pgtest-uns", dedup_key="pgtest-dk-uns", as_of=now - timedelta(hours=2), symbols=[])
    await store.append_signal(sig, environment="shadow")

    await store.record_outcome(
        OutcomeRecord(
            signal_id="pgtest-uns",
            horizon_end=now,
            adverse=None,
            realized_return=None,
            brier=None,
            scoreable=False,
        )
    )

    async with sessionmaker_fx() as session:
        row = (
            await session.execute(
                text("SELECT scoreable, brier, adverse FROM research.outcomes WHERE signal_id = 'pgtest-uns'")
            )
        ).one()
    assert row.scoreable is False
    assert row.brier is None
    assert row.adverse is None

    pending_after = await store.signals_needing_outcomes(horizon_hours=1)
    assert "pgtest-uns" not in {r["signal_id"] for r in pending_after}


async def test_narrative_reader_reads_unlock_observations(sessionmaker_fx: async_sessionmaker) -> None:
    now = datetime.now(UTC)
    async with sessionmaker_fx() as session:
        for metric, value in (("unlock_next_ts", 1_780_000_000.0), ("unlock_30d_tokens", 5_000_000.0)):
            await session.execute(
                text(
                    """
                    INSERT INTO narrative.observations
                        (source, entity_type, entity_id, metric, value, observed_at, ingested_at, meta)
                    VALUES ('_pgtest', 'token', 'pgtest-sol', :metric, :value, :ts, :ts, '{}'::jsonb)
                    ON CONFLICT DO NOTHING
                    """
                ),
                {"metric": metric, "value": value, "ts": now},
            )
        await session.commit()

    reader = NarrativeObservationReader(
        session_factory=sessionmaker_fx,
        lookback_hours=48,
        symbol_map={"pgtest-sol": ["SOL-USDT"]},
    )
    candidates = await reader.fetch()

    mine = [c for c in candidates if c.symbols == ["SOL-USDT"] and "pgtest-sol" in c.candidate_id]
    assert len(mine) == 1
    assert mine[0].event_type_hint is ResearchEventType.TOKEN_UNLOCK
    assert "unlock_30d_tokens" in mine[0].extra
