"""NATS subject patterns for all platform events.

Each subject is a class with a ``pattern`` attribute and a ``format``
helper that substitutes placeholders.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Subject:
    """A single NATS subject pattern with placeholder substitution."""

    pattern: str

    def format(self, **kwargs: str) -> str:
        """Return the subject with placeholders replaced by *kwargs*.

        Raises :exc:`KeyError` if a required placeholder is missing.
        """
        result = self.pattern
        for key, value in kwargs.items():
            placeholder = "{" + key + "}"
            if placeholder not in result:
                msg = f"Placeholder '{placeholder}' not found in pattern '{self.pattern}'"
                raise KeyError(msg)
            result = result.replace(placeholder, value)
        # Verify no unreplaced placeholders remain.
        if "{" in result:
            import re

            missing = re.findall(r"\{(\w+)\}", result)
            msg = f"Missing placeholders in subject '{self.pattern}': {missing}"
            raise KeyError(msg)
        return result


class Subjects:
    """All NATS subject patterns used across the platform."""

    # Market data
    CANDLE_CLOSED = Subject("market.candle.closed.{symbol}.{interval}")
    TICKER_UPDATED = Subject("market.ticker.updated.{symbol}")

    # Feature pipeline
    FEATURES_COMPUTED = Subject("features.computed.{symbol}.{interval}")

    # Signals
    REGIME_DETECTED = Subject("signals.regime.detected.{symbol}")
    # Shadow-mode HMM regime label. Same payload shape as REGIME_DETECTED
    # but published on a parallel subject so downstream consumers
    # (decision-agent) keep using the canonical REGIME_DETECTED while
    # operators / monitoring can compare HMM against the rule-based
    # output. Promoted to REGIME_DETECTED only after shadow-mode A/B
    # validates the HMM. R11 Part 2, 2026-05-10.
    REGIME_DETECTED_SHADOW = Subject("signals.regime.detected.shadow.{symbol}")
    INTENT_CREATED = Subject("signals.{env}.intent.created.{symbol}")
    INTENT_SIZED = Subject("signals.{env}.intent.sized.{symbol}")
    INTENT_APPROVED = Subject("signals.{env}.intent.approved.{symbol}")
    INTENT_REJECTED = Subject("signals.{env}.intent.rejected.{symbol}")

    # Orders
    ORDER_CREATED = Subject("orders.{env}.created.{symbol}")
    ORDER_FILLED = Subject("orders.{env}.filled.{symbol}")
    ORDER_TERMINAL = Subject("orders.{env}.terminal.{symbol}")

    # Portfolio
    POSITION_UPDATED = Subject("portfolio.{env}.position.updated.{symbol}")
    BALANCE_UPDATED = Subject("portfolio.{env}.balance.updated")
    ALLOCATION_UPDATED = Subject("portfolio.{env}.allocation.updated")
    PORTFOLIO_ANALYTICS = Subject("portfolio.{env}.analytics.updated")
    HEDGE_PROPOSED = Subject("portfolio.{env}.hedge.proposed")

    # Governance
    STRATEGY_PROMOTED = Subject("gov.strategy.promoted.{strategy_id}")
    # Push-based kill switch. Broadcast by the risk engine whenever
    # ``kill_switch_active`` transitions. Execution services subscribe
    # and MUST halt order submission within one event delivery (target:
    # <100ms) in addition to their existing 5s poll fallback.
    KILL_SWITCH_ENGAGED = Subject("gov.kill_switch.engaged")
    KILL_SWITCH_RELEASED = Subject("gov.kill_switch.released")

    # Research layer (advisory LLM event-risk classifier)
    # Emitted by llm-research-svc. Shadow-then-promote, mirroring the
    # REGIME_DETECTED / REGIME_DETECTED_SHADOW precedent above: v1
    # publishes ONLY to the ``.shadow`` subject with envelope
    # ``environment="shadow"`` and NOTHING consumes it — it is a
    # measurement/calibration stream. Promotion to the canonical
    # subject happens only after shadow calibration (Brier) validates
    # the signal AND the execution stack has passed its soak. The
    # ``{symbol}`` placeholder is the platform symbol (e.g. SOL-USDT);
    # portfolio-wide / MACRO signals use the sentinel ``GLOBAL``.
    RESEARCH_SIGNAL_DETECTED = Subject("research.signal.detected.{symbol}")
    RESEARCH_SIGNAL_DETECTED_SHADOW = Subject("research.signal.detected.shadow.{symbol}")

    # Reconciliation (exchange-truth vs local-projection)
    # Emitted by reconciliation-svc after each cycle. Paper/live
    # isolation follows the rest of the platform: ``reconciliation.paper.*``
    # vs ``reconciliation.live.*``. Paper is deterministic in-process so
    # in v1 only ``live`` cycles actually publish; the pattern is still
    # env-scoped to avoid future retrofitting.
    RECONCILIATION_CYCLE_COMPLETED = Subject("reconciliation.{env}.cycle.completed")
    RECONCILIATION_ORDER_ORPHAN = Subject("reconciliation.{env}.order.orphan_detected.{symbol}")
    RECONCILIATION_ORDER_MISSING_LOCAL = Subject("reconciliation.{env}.order.missing_local.{symbol}")
    RECONCILIATION_POSITION_DRIFT = Subject("reconciliation.{env}.position.drift_detected.{symbol}")
    RECONCILIATION_BALANCE_DRIFT = Subject("reconciliation.{env}.balance.drift_detected")

    # System
    AGENT_HEARTBEAT = Subject("system.agent.heartbeat.{agent_id}")
