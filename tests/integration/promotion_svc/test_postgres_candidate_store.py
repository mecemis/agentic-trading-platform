"""Durability tests for :class:`PostgresCandidateStore`.

These tests require a live Postgres with the ``strategies`` schema and
the ``0005_promotion_candidate_store`` migration applied. Run with::

    docker-compose up -d postgres
    make migrate
    uv run pytest -m integration tests/integration/promotion_svc/

If the target schema is missing (e.g. the developer hasn't run migrations
locally) the tests skip with a clear message rather than failing noisily.

The key invariant under test is: **state survives a fresh engine**. We
instantiate a store, save candidates, dispose the engine, open a new
engine against the same database, and verify the stored candidate plus
its artifacts round-trip unchanged. This is the property we rely on to
keep long-running paper validation sessions resilient to service
restarts.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import pytest
from evaluation_svc.metrics import EvaluationReport, GateResult
from promotion_svc.candidates import (
    CandidateArtifact,
    CandidateLineage,
    StrategyCandidate,
    advance_candidate,
    create_candidate,
    evaluate_promotion,
    reject_candidate,
)
from promotion_svc.store import PostgresCandidateStore
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from platform_models.enums import PromotionStage

pytestmark = pytest.mark.integration

_TEST_FAMILY_PREFIX = "itest_"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
async def engine(database_url: str) -> AsyncIterator[AsyncEngine]:
    """Async engine against the integration DB.

    Skips the test if the required schema isn't present — this matches
    the behaviour we want when a developer runs the full ``tests/`` suite
    without having booted docker-compose.
    """
    eng = create_async_engine(database_url, pool_size=2, max_overflow=2)
    try:
        async with eng.connect() as conn:
            result = await conn.execute(
                text(
                    "SELECT 1 FROM information_schema.tables "
                    "WHERE table_schema = 'strategies' "
                    "AND table_name = 'promotion_candidates'"
                )
            )
            if result.first() is None:
                pytest.skip("strategies.promotion_candidates missing; run `make migrate`")
    except Exception as exc:  # pragma: no cover - skip path
        await eng.dispose()
        pytest.skip(f"Postgres not reachable: {exc}")

    try:
        yield eng
    finally:
        await eng.dispose()


@pytest.fixture()
def session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


@pytest.fixture()
async def clean_tables(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[None]:
    """Remove test-owned rows before and after each test.

    Uses the ``itest_`` prefix on ``strategy_family`` as the scoping key
    so we never touch rows that aren't ours. Artifacts are cascade-deleted
    via the FK.
    """
    async with session_factory() as session:
        await session.execute(
            text("DELETE FROM strategies.promotion_candidates WHERE strategy_family LIKE :prefix"),
            {"prefix": f"{_TEST_FAMILY_PREFIX}%"},
        )
        await session.commit()
    yield
    async with session_factory() as session:
        await session.execute(
            text("DELETE FROM strategies.promotion_candidates WHERE strategy_family LIKE :prefix"),
            {"prefix": f"{_TEST_FAMILY_PREFIX}%"},
        )
        await session.commit()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _lineage() -> CandidateLineage:
    return CandidateLineage(
        parent_strategy_id=None,
        parent_candidate_id=None,
        origin="manual",
        mutation_description="integration test",
    )


def _strong_report(net_pnl: float = 4680.0, expectancy: float = 80.0) -> EvaluationReport:
    """A report shaped to pass every promotion gate."""
    return EvaluationReport(
        total_trades=60,
        winning_trades=36,
        losing_trades=24,
        win_rate=0.6,
        total_pnl=4800.0,
        total_fees=120.0,
        net_pnl=net_pnl,
        sharpe_ratio=1.5,
        sortino_ratio=2.0,
        calmar_ratio=1.0,
        max_drawdown_pct=0.5,
        max_drawdown_duration_hours=None,
        profit_factor=3.0,
        expectancy=expectancy,
        avg_win=200.0,
        avg_loss=-100.0,
        avg_slippage_bps=1.0,
        total_slippage_cost=None,
        avg_latency_ms=None,
        capital_utilization_pct=None,
        return_on_capital=4.68,
        max_exposure=None,
        rolling_sharpe_std=None,
        pnl_autocorrelation=None,
        is_degraded=False,
        degradation_reason=None,
        drift_flags=[],
        psr=0.99,
        dsr=0.95,
    )


def _artifact(stage: str, report: EvaluationReport) -> CandidateArtifact:
    return CandidateArtifact(
        artifact_id=f"art-{uuid.uuid4().hex[:8]}",
        artifact_type="backtest",
        stage=stage,
        evaluation_report=report,
        gate_results=[
            GateResult(
                passed=True,
                gate_name="min_trades",
                criteria={"min_trades": 30},
                actual={"total_trades": 60},
                reason=None,
            ),
        ],
        metadata={"note": "integration"},
        created_at="2026-04-18T00:00:00Z",
    )


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


async def test_save_then_get_round_trips_fields(
    session_factory: async_sessionmaker[AsyncSession],
    clean_tables: None,
) -> None:
    """A saved candidate comes back byte-equivalent on read."""
    store = PostgresCandidateStore(session_factory=session_factory)
    original = create_candidate(
        strategy_family=f"{_TEST_FAMILY_PREFIX}roundtrip",
        name="alpha",
        version="1.0.0",
        parameters={"rsi_upper": 70.0, "atr_mult": 1.5},
        symbols=["BTCUSDT", "ETHUSDT"],
        lineage=_lineage(),
    )

    await store.save(original)
    got = await store.get(original.candidate_id)

    assert got is not None
    assert got.candidate_id == original.candidate_id
    assert got.strategy_family == original.strategy_family
    assert got.name == original.name
    assert got.version == original.version
    assert got.parameters == {"rsi_upper": 70.0, "atr_mult": 1.5}
    assert got.symbols == ["BTCUSDT", "ETHUSDT"]
    assert got.current_stage == PromotionStage.PROPOSED
    assert got.is_active is True
    assert got.rejection_reason is None
    assert got.artifacts == []


async def test_durability_across_engine_recycle(
    database_url: str,
    clean_tables: None,
) -> None:
    """State saved by engine A is visible to a brand-new engine B.

    Simulates a service restart: create engine + store, save state,
    dispose the engine entirely, open a fresh engine, and verify the
    candidate and its full artifact list still come back.
    """
    engine_a = create_async_engine(database_url, pool_size=2, max_overflow=2)
    factory_a = async_sessionmaker(engine_a, class_=AsyncSession, expire_on_commit=False)
    store_a = PostgresCandidateStore(session_factory=factory_a)

    original = create_candidate(
        strategy_family=f"{_TEST_FAMILY_PREFIX}durable",
        name="persist_me",
        version="1.0.0",
        parameters={"x": 1},
        symbols=["BTCUSDT"],
        lineage=_lineage(),
    )
    await store_a.save(original)

    # Advance one stage and attach an artifact — this is the realistic
    # shape of state we need to survive a restart.
    report = _strong_report()
    decision = evaluate_promotion(original, report)
    artifact = _artifact(PromotionStage.BACKTESTED, report)
    advanced = advance_candidate(original, decision, artifact)
    await store_a.save(advanced)

    # Hard-dispose engine A so no cached connection can satisfy the next read.
    await engine_a.dispose()

    engine_b = create_async_engine(database_url, pool_size=2, max_overflow=2)
    try:
        factory_b = async_sessionmaker(engine_b, class_=AsyncSession, expire_on_commit=False)
        store_b = PostgresCandidateStore(session_factory=factory_b)

        got = await store_b.get(original.candidate_id)
        assert got is not None, "candidate lost after engine recycle"
        assert got.current_stage == PromotionStage.BACKTESTED
        assert got.parameters == {"x": 1}
        assert len(got.artifacts) == 1
        assert got.artifacts[0].artifact_id == artifact.artifact_id
        assert got.artifacts[0].evaluation_report.net_pnl == pytest.approx(4680.0)
        assert got.artifacts[0].gate_results[0].gate_name == "min_trades"
        assert got.artifacts[0].metadata == {"note": "integration"}
    finally:
        await engine_b.dispose()


async def test_get_by_identity_and_exists(
    session_factory: async_sessionmaker[AsyncSession],
    clean_tables: None,
) -> None:
    """Identity lookup + existence check find the right row."""
    store = PostgresCandidateStore(session_factory=session_factory)
    original = create_candidate(
        strategy_family=f"{_TEST_FAMILY_PREFIX}identity",
        name="beta",
        version="2.0.0",
        parameters={},
        symbols=["ETHUSDT"],
        lineage=_lineage(),
    )
    await store.save(original)

    found = await store.get_by_identity(f"{_TEST_FAMILY_PREFIX}identity", "beta", "2.0.0")
    assert found is not None
    assert found.candidate_id == original.candidate_id

    missing = await store.get_by_identity(f"{_TEST_FAMILY_PREFIX}identity", "beta", "9.9.9")
    assert missing is None

    assert await store.exists_by_identity(f"{_TEST_FAMILY_PREFIX}identity", "beta", "2.0.0")
    assert not await store.exists_by_identity(f"{_TEST_FAMILY_PREFIX}identity", "beta", "9.9.9")


async def test_list_all_returns_our_rows(
    session_factory: async_sessionmaker[AsyncSession],
    clean_tables: None,
) -> None:
    """list_all returns every candidate we saved (filtered by our prefix)."""
    store = PostgresCandidateStore(session_factory=session_factory)
    saved_ids: set[str] = set()
    for i in range(3):
        c = create_candidate(
            strategy_family=f"{_TEST_FAMILY_PREFIX}list_{i}",
            name=f"c{i}",
            version="1.0.0",
            parameters={"i": i},
            symbols=["BTCUSDT"],
            lineage=_lineage(),
        )
        await store.save(c)
        saved_ids.add(c.candidate_id)

    items = await store.list_all()
    mine = {c.candidate_id for c in items if c.strategy_family.startswith(_TEST_FAMILY_PREFIX)}
    assert mine == saved_ids


async def test_save_is_upsert_on_candidate_id(
    session_factory: async_sessionmaker[AsyncSession],
    clean_tables: None,
) -> None:
    """Repeated save() with the same candidate_id updates the row in place.

    The service advances a candidate by creating a new frozen
    ``StrategyCandidate`` and saving it; the row with the original
    candidate_id must reflect the new stage/parameters/artifacts rather
    than duplicate-key error.
    """
    store = PostgresCandidateStore(session_factory=session_factory)
    original = create_candidate(
        strategy_family=f"{_TEST_FAMILY_PREFIX}upsert",
        name="up",
        version="1.0.0",
        parameters={"v": 1},
        symbols=["BTCUSDT"],
        lineage=_lineage(),
    )
    await store.save(original)

    # Advance + replace parameters
    report = _strong_report()
    decision = evaluate_promotion(original, report)
    artifact = _artifact(PromotionStage.BACKTESTED, report)
    advanced = advance_candidate(original, decision, artifact)
    replaced = StrategyCandidate(
        candidate_id=advanced.candidate_id,
        strategy_family=advanced.strategy_family,
        name=advanced.name,
        version=advanced.version,
        parameters={"v": 2},
        parameter_bounds=advanced.parameter_bounds,
        symbols=advanced.symbols,
        lineage=advanced.lineage,
        current_stage=advanced.current_stage,
        is_active=advanced.is_active,
        rejection_reason=advanced.rejection_reason,
        artifacts=advanced.artifacts,
        approved_by=advanced.approved_by,
        approved_at=advanced.approved_at,
    )
    await store.save(replaced)

    got = await store.get(original.candidate_id)
    assert got is not None
    assert got.parameters == {"v": 2}
    assert got.current_stage == PromotionStage.BACKTESTED
    assert len(got.artifacts) == 1

    # Exactly one row — upsert not double-insert.
    items = await store.list_all()
    mine = [c for c in items if c.candidate_id == original.candidate_id]
    assert len(mine) == 1


async def test_save_replaces_artifacts_wholesale(
    session_factory: async_sessionmaker[AsyncSession],
    clean_tables: None,
) -> None:
    """Artifacts are replaced on each save, matching in-memory semantics."""
    store = PostgresCandidateStore(session_factory=session_factory)
    original = create_candidate(
        strategy_family=f"{_TEST_FAMILY_PREFIX}artifacts",
        name="ar",
        version="1.0.0",
        parameters={},
        symbols=["BTCUSDT"],
        lineage=_lineage(),
    )
    await store.save(original)

    # First advance → 1 artifact
    report = _strong_report()
    decision = evaluate_promotion(original, report)
    first_art = _artifact(PromotionStage.BACKTESTED, report)
    after_first = advance_candidate(original, decision, first_art)
    await store.save(after_first)

    # Second step, the approval → 2 artifacts
    decision2 = evaluate_promotion(after_first, report)
    assert decision2.requires_human_approval
    second_art = _artifact(PromotionStage.APPROVED, report)
    after_second = advance_candidate(
        after_first, decision2, second_art, approved_by="operator@example.com", approved_at="2026-05-01T00:00:00Z"
    )
    await store.save(after_second)

    got = await store.get(original.candidate_id)
    assert got is not None
    assert len(got.artifacts) == 2
    assert got.artifacts[0].artifact_id == first_art.artifact_id
    assert got.artifacts[1].artifact_id == second_art.artifact_id
    assert got.current_stage == PromotionStage.APPROVED


async def test_reject_persists_rejection_fields(
    session_factory: async_sessionmaker[AsyncSession],
    clean_tables: None,
) -> None:
    """Rejected candidate returns with is_active=False + reason on re-read."""
    store = PostgresCandidateStore(session_factory=session_factory)
    original = create_candidate(
        strategy_family=f"{_TEST_FAMILY_PREFIX}reject",
        name="rj",
        version="1.0.0",
        parameters={},
        symbols=["BTCUSDT"],
        lineage=_lineage(),
    )
    await store.save(original)

    rejected = reject_candidate(original, "failed integration check")
    await store.save(rejected)

    got = await store.get(original.candidate_id)
    assert got is not None
    assert got.current_stage == PromotionStage.RETIRED
    assert got.is_active is False
    assert got.rejection_reason == "failed integration check"


async def test_approval_fields_round_trip(
    session_factory: async_sessionmaker[AsyncSession],
    clean_tables: None,
) -> None:
    """approved_by + approved_at survive a save/get cycle.

    These fields matter because approval is the only human-in-the-loop
    signal for APPROVED → LIVE — losing it on restart would break the
    audit trail.
    """
    store = PostgresCandidateStore(session_factory=session_factory)
    # Walk the candidate up to SH_VALIDATED so the next advance expects
    # human approval. We cheat by constructing the candidate at that
    # stage directly rather than advancing through every gate.
    base = create_candidate(
        strategy_family=f"{_TEST_FAMILY_PREFIX}approve",
        name="ap",
        version="1.0.0",
        parameters={},
        symbols=["BTCUSDT"],
        lineage=_lineage(),
    )
    at_sh = StrategyCandidate(
        candidate_id=base.candidate_id,
        strategy_family=base.strategy_family,
        name=base.name,
        version=base.version,
        parameters=base.parameters,
        parameter_bounds=base.parameter_bounds,
        symbols=base.symbols,
        lineage=base.lineage,
        current_stage=PromotionStage.SH_VALIDATED,
        is_active=True,
        rejection_reason=None,
        artifacts=[],
        approved_by=None,
        approved_at=None,
    )
    report = _strong_report()
    decision = evaluate_promotion(at_sh, report)
    assert decision.requires_human_approval
    artifact = _artifact(PromotionStage.APPROVED, report)
    approved = advance_candidate(
        at_sh,
        decision,
        artifact,
        approved_by="operator@example.com",
        approved_at="2026-05-01T00:00:00Z",
    )
    await store.save(approved)

    got = await store.get(base.candidate_id)
    assert got is not None
    assert got.current_stage == PromotionStage.APPROVED
    assert got.approved_by == "operator@example.com"
    assert got.approved_at == "2026-05-01T00:00:00Z"
