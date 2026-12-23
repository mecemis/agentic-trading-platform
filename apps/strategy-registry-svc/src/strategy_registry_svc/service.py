"""Strategy registry business logic.

Promotion and retirement mutations both enqueue governance events into
``strategies.event_outbox`` inside the same SQLAlchemy session that
mutates ``strategies.strategies`` and ``strategies.promotion_records``.
Because the router opens a single ``async with get_session() as session``
around the call, the outbox row commits atomically with the state
transition — consumers can no longer observe "strategy is live" without
a matching ``governance.strategy.promoted`` event.
"""

from __future__ import annotations

import os
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from platform_config import get_clock
from platform_events.envelope import EventEnvelope
from platform_events.outbox import OutboxEvent, enqueue_events
from platform_events.payloads.governance import StrategyPromotedPayload
from platform_events.subjects import Subjects
from platform_models.enums import PromotionStage
from platform_observability import get_logger
from platform_observability.metrics import strategy_registry_bucket_utilisation_pct
from strategy_registry_svc.models import PromotionRecord, Strategy
from strategy_registry_svc.outbox import StrategyRegistryOutbox
from strategy_registry_svc.schemas import StrategyCreate, StrategyUpdate

logger = get_logger(__name__)

#: Stages of the earlier, longer path; a strategy still at one moves to approved.
_LEGACY_STAGES: tuple[str, ...] = (
    PromotionStage.WALK_FORWARD,
    PromotionStage.WF_VALIDATED,
    PromotionStage.SANDBOX,
    PromotionStage.SB_VALIDATED,
    PromotionStage.SHADOW,
    PromotionStage.SH_VALIDATED,
)

# Legal stage transitions: from_stage -> the stages it may go to. Two steps to
# paper trading; proposed may also go straight to approved when an operator
# starts a strategy without the gates (promotion-svc records that it did).
_LEGAL_TRANSITIONS: dict[str, frozenset[str]] = {
    PromotionStage.PROPOSED: frozenset({PromotionStage.BACKTESTED, PromotionStage.APPROVED}),
    PromotionStage.BACKTESTED: frozenset({PromotionStage.APPROVED}),
    **{stage: frozenset({PromotionStage.APPROVED}) for stage in _LEGACY_STAGES},
    PromotionStage.APPROVED: frozenset({PromotionStage.LIVE}),
}


def is_legal_transition(current: str, target: str) -> bool:
    """Whether the registry may record ``target`` for a strategy at ``current``."""
    if target == PromotionStage.RETIRED:
        return True
    return target in _LEGAL_TRANSITIONS.get(current, frozenset())


class StrategyNotFoundError(Exception):
    """Raised when a strategy is not found."""

    def __init__(self, strategy_id: str) -> None:
        super().__init__(f"Strategy '{strategy_id}' not found")
        self.strategy_id = strategy_id


class InvalidStageTransitionError(Exception):
    """Raised when a stage transition is not legal."""

    def __init__(self, current_stage: str, target_stage: str) -> None:
        super().__init__(f"Cannot transition from '{current_stage}' to '{target_stage}'")
        self.current_stage = current_stage
        self.target_stage = target_stage


class StrategyAlreadyExistsError(Exception):
    """Raised when a strategy with the same strategy_id already exists."""

    def __init__(self, strategy_id: str) -> None:
        super().__init__(f"Strategy '{strategy_id}' already exists")
        self.strategy_id = strategy_id


#: What a strategy trades; fixed once it leaves ``proposed`` (a change is a new version).
DEFINITION_FIELDS: frozenset[str] = frozenset({"parameters", "parameter_bounds", "symbols", "intervals"})


class StrategyDefinitionFrozenError(Exception):
    """Raised when an update would change what a strategy past ``proposed`` trades.

    The promotion gates judged backtests of the definition as it was; changing
    it afterwards would trade something no gate saw.
    """

    def __init__(self, strategy_id: str, stage: str, fields: list[str]) -> None:
        super().__init__(
            f"Strategy '{strategy_id}' is at stage '{stage}'; {', '.join(fields)} can only change "
            "while proposed. Create a new version instead."
        )
        self.strategy_id = strategy_id
        self.fields = fields


class BucketCapExceededError(Exception):
    """Raised when an allocation change would push a bucket over its cap.

    bucket caps are enforced at strategy create /
    update time. The bucket and its cap are determined by the strategy's
    family via ``platform_risk.buckets.get_bucket``.
    """

    def __init__(self, bucket: str, cap_pct: float, would_be_pct: float, reason: str) -> None:
        super().__init__(f"Bucket '{bucket}' cap exceeded: would be {would_be_pct:.1f}% > cap {cap_pct:.1f}%. {reason}")
        self.bucket = bucket
        self.cap_pct = cap_pct
        self.would_be_pct = would_be_pct
        self.reason = reason


class StrategyRegistryService:
    """Business logic for managing strategy definitions and lifecycle."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._audit_tagged = False

    async def _tag_audit_session(self, *, actor: str = "strategy-registry-svc") -> None:
        """Set session GUCs so the audit trigger on strategies.strategies tags
        rows as ``source='strategy-registry-svc'`` rather than ``'direct_sql'``.

        Migration 0021's trigger reads ``app.audit_source`` and
        ``app.audit_actor`` via ``current_setting(..., true)``. Call this
        once per service operation that mutates strategies. ``SET LOCAL``
        scopes to the current transaction so pooled connections don't leak.

        Idempotent: subsequent calls in the same instance are no-ops.
        """
        if self._audit_tagged:
            return
        from sqlalchemy import text  # noqa: PLC0415

        # SET LOCAL doesn't accept bind parameters in Postgres; must use
        # set_config(name, value, is_local=true) function for parameterised
        # GUCs. Equivalent semantics — scoped to current transaction.
        await self._session.execute(text("SELECT set_config('app.audit_source', 'strategy-registry-svc', true)"))
        await self._session.execute(
            text("SELECT set_config('app.audit_actor', :actor, true)"),
            {"actor": actor},
        )
        self._audit_tagged = True

    async def _check_bucket_cap(
        self,
        *,
        family: str,
        proposed_allocation_pct: float,
        exclude_strategy_id: str | None = None,
    ) -> None:
        """bucket-cap enforcement.

        Loads all currently-active strategies and checks whether allocating
        ``proposed_allocation_pct`` to a strategy in ``family``'s bucket
        would push that bucket over its cap.

        ``exclude_strategy_id`` skips a specific strategy from the
        utilization calculation — used when UPDATING a strategy (its old
        allocation should be excluded before checking the new one).

        Raises:
            BucketCapExceededError: If the proposed allocation would
            exceed the bucket's cap.
        """
        # Lazy import to keep platform-risk optional for callers that
        # don't enable bucket enforcement.
        from platform_risk.buckets import (  # noqa: PLC0415
            check_bucket_cap_for_new_allocation,
            get_bucket,
        )

        # Pull all strategies — the bucket helper does its own active filter
        # (matches the helper's contract; safer than relying on a SQL filter
        # that callers might forget).
        result = await self._session.execute(select(Strategy))
        current = [
            {
                "strategy_id": s.strategy_id,
                "family": s.family,
                "max_allocation_pct": float(s.max_allocation_pct),
                "is_active": bool(s.is_active),
            }
            for s in result.scalars().all()
            if exclude_strategy_id is None or s.strategy_id != exclude_strategy_id
        ]
        # Read caps from settings if available, else use defaults
        cap_c = float(os.environ.get("CAPITAL_ALLOCATION_BUCKET_CAP_CONSERVATIVE", "70.0"))
        cap_d = float(os.environ.get("CAPITAL_ALLOCATION_BUCKET_CAP_DYNAMIC", "30.0"))
        allowed, reason = check_bucket_cap_for_new_allocation(
            family=family,
            proposed_allocation_pct=proposed_allocation_pct,
            current_strategies=current,
            cap_conservative=cap_c,
            cap_dynamic=cap_d,
        )
        if not allowed:
            bucket = get_bucket(family)
            cap = cap_c if bucket == "conservative" else cap_d
            # Parse the "would be X% > cap Y%" from the reason
            from re import search  # noqa: PLC0415

            m = search(r"=\s*([\d.]+)%\s*>\s*cap\s*([\d.]+)%", reason)
            would_be = float(m.group(1)) if m else 0.0
            raise BucketCapExceededError(bucket=bucket, cap_pct=cap, would_be_pct=would_be, reason=reason)

    async def create_strategy(self, data: StrategyCreate) -> Strategy:
        """Create a new strategy definition.

        The strategy is created in the 'proposed' stage by default with
        ``is_active=true``, so its allocation immediately counts toward
        the bucket-cap check.

        Raises:
            StrategyAlreadyExistsError: If a strategy with the same strategy_id exists.
            BucketCapExceededError: If the new allocation would push its bucket over cap.
        """
        existing = await self._get_strategy_or_none(data.strategy_id)
        if existing is not None:
            raise StrategyAlreadyExistsError(data.strategy_id)
        await self._tag_audit_session()
        await self._check_bucket_cap(
            family=data.family,
            proposed_allocation_pct=float(data.max_allocation_pct),
        )

        clock = get_clock()
        now = clock.now()

        strategy = Strategy(
            strategy_id=data.strategy_id,
            name=data.name,
            family=data.family,
            version_major=data.version_major,
            version_minor=data.version_minor,
            version_patch=data.version_patch,
            description=data.description,
            parameters=data.parameters,
            parameter_bounds=data.parameter_bounds,
            symbols=data.symbols,
            intervals=data.intervals,
            regime_compatibility=data.regime_compatibility,
            current_stage=PromotionStage.PROPOSED,
            is_active=True,
            max_allocation_pct=data.max_allocation_pct,
            created_by=data.created_by,
            created_at=now,
            updated_at=now,
        )
        self._session.add(strategy)
        await self._session.flush()
        await self._update_bucket_gauge()

        logger.info(
            "strategy_created",
            strategy_id=data.strategy_id,
            family=data.family,
            created_by=data.created_by,
        )
        if not data.regime_compatibility:
            logger.warning(
                "strategy_created_empty_regime_compatibility",
                strategy_id=data.strategy_id,
                note=(
                    "regime_compatibility is empty: the strategy is invisible to "
                    "strategy matching until labels are set."
                ),
            )
        return strategy

    async def get_strategy(self, strategy_id: str) -> Strategy:
        """Retrieve a strategy by its human-readable ID.

        Raises:
            StrategyNotFoundError: If the strategy does not exist.
        """
        strategy = await self._get_strategy_or_none(strategy_id)
        if strategy is None:
            raise StrategyNotFoundError(strategy_id)
        return strategy

    async def list_strategies(
        self,
        *,
        family: str | None = None,
        stage: str | None = None,
        symbol: str | None = None,
        is_active: bool | None = None,
        page: int = 1,
        limit: int = 50,
    ) -> tuple[list[Strategy], int]:
        """List strategies with optional filters and pagination.

        Returns:
            A tuple of (strategy list, total count).
        """
        query = select(Strategy)
        count_query = select(func.count()).select_from(Strategy)

        if family is not None:
            query = query.where(Strategy.family == family)
            count_query = count_query.where(Strategy.family == family)
        if stage is not None:
            query = query.where(Strategy.current_stage == stage)
            count_query = count_query.where(Strategy.current_stage == stage)
        if is_active is not None:
            query = query.where(Strategy.is_active == is_active)
            count_query = count_query.where(Strategy.is_active == is_active)
        if symbol is not None:
            query = query.where(Strategy.symbols.contains([symbol]))
            count_query = count_query.where(Strategy.symbols.contains([symbol]))

        query = query.order_by(Strategy.created_at.desc())
        offset = (page - 1) * limit
        query = query.offset(offset).limit(limit)

        result = await self._session.execute(query)
        strategies = list(result.scalars().all())

        count_result = await self._session.execute(count_query)
        total = count_result.scalar_one()

        return strategies, total

    async def update_strategy(self, strategy_id: str, data: StrategyUpdate) -> Strategy:
        """Partially update a strategy definition.

        if ``max_allocation_pct`` is being changed,
        validates that the new allocation wouldn't push the strategy's
        bucket over cap. Likewise if ``is_active`` is being flipped to
        true (re-activating a strategy adds back its allocation).

        Raises:
            StrategyNotFoundError: If the strategy does not exist.
            StrategyDefinitionFrozenError: If it would change what a strategy past proposed trades.
            BucketCapExceededError: If the change would exceed a bucket cap.
        """
        await self._tag_audit_session()
        strategy = await self.get_strategy(strategy_id)
        clock = get_clock()

        update_fields = data.model_dump(exclude_none=True)

        frozen = sorted(DEFINITION_FIELDS & update_fields.keys())
        if frozen and str(strategy.current_stage) != PromotionStage.PROPOSED.value:
            raise StrategyDefinitionFrozenError(strategy_id, str(strategy.current_stage), frozen)

        # Bucket-cap check when allocation or is_active changes.
        #
        # Only run the cap check when the mutation could *increase* the bucket total.
        # We compare the strategy's EFFECTIVE contribution before and after the update:
        #   effective_before = old_alloc   if currently active,  else 0
        #   effective_after  = new_alloc   if will be active,    else 0
        #
        # If effective_after > effective_before the bucket grows → enforce cap.
        # If effective_after <= effective_before the bucket shrinks or stays flat → skip.
        #
        # This allows:
        #  * Reducing an active strategy's max_allocation_pct (bucket shrinks — always safe).
        #  * Re-activating a strategy at a value ≤ its old allocation (also safe: same or
        #    smaller contribution than before deactivation), even while the bucket
        #    as a whole is over cap.
        #
        # Still enforces cap for:
        #  * Re-activating a strategy at a HIGHER value than before (adds net allocation).
        #  * Raising an active strategy's allocation.
        new_alloc = update_fields.get("max_allocation_pct", float(strategy.max_allocation_pct))
        new_active = update_fields.get("is_active", bool(strategy.is_active))
        effective_before = float(strategy.max_allocation_pct) if strategy.is_active else 0.0
        effective_after = float(new_alloc) if new_active else 0.0
        if effective_after > effective_before:
            await self._check_bucket_cap(
                family=strategy.family,
                proposed_allocation_pct=float(new_alloc),
                exclude_strategy_id=strategy_id,
            )

        if data.regime_compatibility is not None or "is_active" in update_fields:
            effective_compat = (
                data.regime_compatibility
                if data.regime_compatibility is not None
                else list(getattr(strategy, "regime_compatibility", None) or [])
            )
            if new_active and not effective_compat:
                logger.warning(
                    "active_strategy_empty_regime_compatibility",
                    strategy_id=strategy_id,
                    note=(
                        "regime_compatibility is empty: a contains([regime]) filter "
                        "can never match this strategy, so it will not be selected "
                        "in any regime."
                    ),
                )

        for field_name, value in update_fields.items():
            setattr(strategy, field_name, value)

        strategy.updated_at = clock.now()
        await self._session.flush()
        await self._update_bucket_gauge()

        logger.info(
            "strategy_updated",
            strategy_id=strategy_id,
            updated_fields=list(update_fields.keys()),
        )
        return strategy

    async def promote_strategy(
        self,
        strategy_id: str,
        target_stage: str,
        promoted_by: str,
        *,
        gate_checks: dict[str, Any] | None = None,
        evaluation_summary: dict[str, Any] | None = None,
        notes: str | None = None,
    ) -> PromotionRecord:
        """Promote a strategy to a new lifecycle stage.

        Validates the transition is legal, records the promotion, and publishes
        a governance event to NATS.

        Raises:
            StrategyNotFoundError: If the strategy does not exist.
            InvalidStageTransitionError: If the transition is not legal.
        """
        await self._tag_audit_session(actor=f"svc:promote:{promoted_by}")
        strategy = await self.get_strategy(strategy_id)
        current = strategy.current_stage

        # "retired" is reachable from any stage
        if not is_legal_transition(current, target_stage):
            raise InvalidStageTransitionError(current, target_stage)

        clock = get_clock()
        now = clock.now()

        record = PromotionRecord(
            strategy_id=strategy_id,
            from_stage=current,
            to_stage=target_stage,
            promoted_by=promoted_by,
            gate_checks=gate_checks or {},
            evaluation_summary=evaluation_summary or {},
            notes=notes,
            promoted_at=now,
        )
        self._session.add(record)

        strategy.current_stage = target_stage
        strategy.updated_at = now

        # Enqueue the governance event in the SAME transaction. If the
        # session rolls back, neither the state mutation nor the event
        # lands. Downstream services are guaranteed to see the event
        # iff the promotion row is durable.
        event = self._build_promotion_event(
            strategy=strategy,
            from_stage=current,
            to_stage=target_stage,
            promoted_by=promoted_by,
            promoted_at=now,
            evidence=evaluation_summary or {},
        )
        enqueue_events(self._session, StrategyRegistryOutbox, [event])

        await self._session.flush()

        logger.info(
            "strategy_promoted",
            strategy_id=strategy_id,
            from_stage=current,
            to_stage=target_stage,
            promoted_by=promoted_by,
            outbox_enqueued=True,
        )

        return record

    async def retire_strategy(
        self,
        strategy_id: str,
        *,
        deactivation_reason: str = "manual",
        notes: str = "Strategy retired",
    ) -> Strategy:
        """Retire a strategy, marking it as inactive.

        Also enqueues a ``governance.strategy.promoted`` event with
        ``to_stage=retired`` in the same transaction. Retirement is a
        terminal lineage transition and downstream services (risk,
        paper-execution, evaluation) must learn about it or they will
        keep emitting or acting on the retired strategy.

        ``deactivation_reason`` records
        WHY the strategy was retired. Must be one of the controlled-
        vocabulary values; the DB check constraint will reject anything
        else. Defaults to ``"manual"`` for backward-compatibility with
        callers that haven't been updated yet.

        Raises:
            StrategyNotFoundError: If the strategy does not exist.
        """
        await self._tag_audit_session(actor=f"svc:retire:{deactivation_reason}")
        strategy = await self.get_strategy(strategy_id)
        clock = get_clock()
        now = clock.now()

        old_stage = strategy.current_stage
        strategy.current_stage = PromotionStage.RETIRED
        strategy.is_active = False
        strategy.deactivation_reason = deactivation_reason
        strategy.updated_at = now

        record = PromotionRecord(
            strategy_id=strategy_id,
            from_stage=old_stage,
            to_stage=PromotionStage.RETIRED,
            promoted_by="operator",
            gate_checks={},
            evaluation_summary={"deactivation_reason": deactivation_reason},
            notes=notes,
            promoted_at=now,
        )
        self._session.add(record)

        event = self._build_promotion_event(
            strategy=strategy,
            from_stage=old_stage,
            to_stage=PromotionStage.RETIRED,
            promoted_by="operator",
            promoted_at=now,
            evidence={},
        )
        enqueue_events(self._session, StrategyRegistryOutbox, [event])

        await self._session.flush()
        await self._update_bucket_gauge()

        logger.info(
            "strategy_retired",
            strategy_id=strategy_id,
            from_stage=old_stage,
            outbox_enqueued=True,
        )
        return strategy

    async def get_approved_strategies(
        self,
        *,
        symbol: str | None = None,
        regime: str | None = None,
    ) -> list[Strategy]:
        """Return active strategies in 'approved' or 'live' stage.

        Optionally filtered by symbol and regime compatibility.
        """
        query = select(Strategy).where(
            Strategy.current_stage.in_([PromotionStage.APPROVED, PromotionStage.LIVE]),
            Strategy.is_active.is_(True),
        )

        if symbol is not None:
            query = query.where(Strategy.symbols.contains([symbol]))
        if regime is not None:
            query = query.where(Strategy.regime_compatibility.contains([regime]))

        query = query.order_by(Strategy.strategy_id)
        result = await self._session.execute(query)
        return list(result.scalars().all())

    async def get_promotion_history(self, strategy_id: str) -> list[PromotionRecord]:
        """Return the full promotion history for a strategy.

        Raises:
            StrategyNotFoundError: If the strategy does not exist.
        """
        await self.get_strategy(strategy_id)

        query = (
            select(PromotionRecord)
            .where(PromotionRecord.strategy_id == strategy_id)
            .order_by(PromotionRecord.promoted_at.desc())
        )
        result = await self._session.execute(query)
        return list(result.scalars().all())

    async def bucket_utilisation(self) -> dict[str, float]:
        """Return current active max_allocation_pct sum per bucket.

        Returns ``{"conservative": float, "dynamic": float}`` — the raw
        percentage totals (not a ratio). Used by:
          * startup-time bucket-cap audit (main.py lifespan)
          * ``_update_bucket_gauge()`` after every mutation

        Raises nothing — callers should tolerate errors gracefully.
        """
        from platform_risk.buckets import compute_bucket_utilization  # noqa: PLC0415

        result = await self._session.execute(select(Strategy))
        strategies = [
            {
                "family": s.family,
                "max_allocation_pct": float(s.max_allocation_pct),
                "is_active": bool(s.is_active),
            }
            for s in result.scalars().all()
        ]
        util = compute_bucket_utilization(strategies)
        return {
            "conservative": util["conservative"]["utilization_pct"],
            "dynamic": util["dynamic"]["utilization_pct"],
        }

    async def _update_bucket_gauge(self) -> None:
        """Update the Prometheus bucket-utilisation gauge after a mutation.

        Called after every create / update / retire. Errors are swallowed so
        gauge failures never abort a mutation transaction.
        """
        try:
            util = await self.bucket_utilisation()
            for bucket, pct in util.items():
                strategy_registry_bucket_utilisation_pct.labels(bucket=bucket).set(pct)
        except Exception:  # noqa: BLE001
            logger.warning(
                "bucket_gauge_update_failed",
                exc_info=True,
                note="Gauge update is best-effort — mutation already committed",
            )

    async def _get_strategy_or_none(self, strategy_id: str) -> Strategy | None:
        """Fetch a strategy by strategy_id, returning None if not found."""
        query = select(Strategy).where(Strategy.strategy_id == strategy_id)
        result = await self._session.execute(query)
        return result.scalar_one_or_none()

    @staticmethod
    def _build_promotion_event(
        *,
        strategy: Strategy,
        from_stage: str,
        to_stage: str,
        promoted_by: str,
        promoted_at: Any,
        evidence: dict[str, Any],
    ) -> OutboxEvent:
        """Build a ``governance.strategy.promoted`` outbox row.

        Pure — no I/O, no session access — so it's safe to call from
        within the session scope. The returned event is appended to the
        outbox via :func:`platform_events.outbox.enqueue_events`.
        """
        payload = StrategyPromotedPayload(
            strategy_id=strategy.strategy_id,
            strategy_version=(f"{strategy.version_major}.{strategy.version_minor}.{strategy.version_patch}"),
            from_stage=from_stage,
            to_stage=to_stage,
            promoted_by=promoted_by,
            evidence=evidence,
            promoted_at=promoted_at,
        )
        envelope = EventEnvelope.create(
            event_type="governance.strategy.promoted",
            source="strategy-registry-svc",
            environment="paper",
            payload=payload.model_dump(),
        )
        subject = Subjects.STRATEGY_PROMOTED.format(
            strategy_id=strategy.strategy_id,
        )
        return OutboxEvent(
            subject=subject,
            event_type="governance.strategy.promoted",
            envelope=envelope.model_dump(mode="json"),
            aggregate_id=strategy.strategy_id,
        )
