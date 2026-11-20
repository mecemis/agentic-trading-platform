"""Deterministic validation gateway.

The gateway is the hard boundary between the (non-deterministic) LLM and the
rest of the platform. It takes a :class:`ResearchSignalDraft` and either
rejects it (dropped, with a reason for metrics) or emits a fully-formed,
immutable :class:`ResearchSignalPayload`.

Order of checks (fail-closed — any failure drops the signal):

1. reduce-only invariant (defense-in-depth on top of the type system)
2. NO_ACTION / neutral drop (nothing worth publishing)
3. confidence >= confidence_min
4. staleness (event too old at decision time)
5. evidence present + well-formed
6. idempotency (dedup_key unseen)
7. rate limit per (symbol, event_type)

None of these can *upgrade* a signal — the gateway only ever drops or passes.
"""

from __future__ import annotations

import hashlib
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from llm_research_svc.models import ResearchSignalDraft
from platform_config import get_clock
from platform_events.payloads.research import (
    ResearchDirection,
    ResearchRiskFlag,
    ResearchSignalPayload,
)

# The only directions / flags allowed past the gateway. These duplicate the
# type-level guarantee on purpose: if the enums ever grow an exposure-
# increasing member, this set is the second line of defense that keeps the
# capital-path invariant intact.
_ALLOWED_DIRECTIONS = frozenset({ResearchDirection.BEARISH, ResearchDirection.NEUTRAL})
_ALLOWED_FLAGS = frozenset(
    {
        ResearchRiskFlag.REDUCE_ONLY,
        ResearchRiskFlag.PAUSE_STRATEGY,
        ResearchRiskFlag.WIDEN_STOPS,
        ResearchRiskFlag.DERISK,
        ResearchRiskFlag.NO_ACTION,
    }
)

_GLOBAL_SYMBOL = "GLOBAL"


@dataclass(frozen=True, slots=True)
class GatewayDecision:
    """Outcome of validating one draft."""

    accepted: bool
    reason: str | None = None
    signal: ResearchSignalPayload | None = None


class SeenStore(Protocol):
    """Idempotency memory for dedup keys."""

    def seen(self, key: str) -> bool: ...

    def mark(self, key: str) -> None: ...


class InMemorySeenStore:
    """Process-local dedup set (authoritative dedup is the DB unique key)."""

    def __init__(self) -> None:
        self._seen: set[str] = set()

    def seen(self, key: str) -> bool:
        return key in self._seen

    def mark(self, key: str) -> None:
        self._seen.add(key)


class RateLimiter(Protocol):
    """Sliding-window limiter keyed by (symbol, event_type)."""

    def allow(self, key: str, now: datetime) -> bool: ...


class InMemoryRateLimiter:
    """Sliding-window limiter: at most ``max_events`` per ``window_s``."""

    def __init__(self, *, window_s: int, max_events: int) -> None:
        self._window = timedelta(seconds=window_s)
        self._max = max_events
        self._hits: dict[str, deque[datetime]] = defaultdict(deque)

    def allow(self, key: str, now: datetime) -> bool:
        hits = self._hits[key]
        cutoff = now - self._window
        while hits and hits[0] < cutoff:
            hits.popleft()
        if len(hits) >= self._max:
            return False
        hits.append(now)
        return True


def compute_dedup_key(draft: ResearchSignalDraft) -> str:
    """Stable idempotency key: type + symbols + hour-bucket + source hashes."""
    hour_bucket = draft.observed_at.strftime("%Y-%m-%dT%H")
    material = "|".join(
        [
            draft.event_type.value,
            ",".join(sorted(draft.symbols)),
            hour_bucket,
            ",".join(sorted(draft.source_hashes)),
        ]
    )
    return hashlib.sha256(material.encode()).hexdigest()


def _is_well_formed_url(url: str) -> bool:
    return url.startswith(("http://", "https://")) and len(url) > len("https://")


class ResearchGateway:
    """Validate drafts into publishable payloads (or drop them)."""

    def __init__(
        self,
        *,
        confidence_min: float,
        staleness_ttl_s: int,
        seen: SeenStore | None = None,
        rate_limiter: RateLimiter | None = None,
    ) -> None:
        self._confidence_min = confidence_min
        self._staleness_ttl_s = staleness_ttl_s
        self._seen = seen or InMemorySeenStore()
        self._rate_limiter = rate_limiter or InMemoryRateLimiter(window_s=3600, max_events=3)

    def validate(self, draft: ResearchSignalDraft) -> GatewayDecision:
        now = get_clock().now()

        # 1. Reduce-only invariant (hard) -----------------------------------
        if draft.direction not in _ALLOWED_DIRECTIONS:
            return GatewayDecision(False, "invariant_direction")
        if any(flag not in _ALLOWED_FLAGS for flag in draft.risk_flags):
            return GatewayDecision(False, "invariant_flag")

        # 2. Nothing actionable --------------------------------------------
        if draft.direction is ResearchDirection.NEUTRAL:
            return GatewayDecision(False, "neutral")
        if set(draft.risk_flags) <= {ResearchRiskFlag.NO_ACTION}:
            return GatewayDecision(False, "no_action")

        # 3. Confidence gate ------------------------------------------------
        if draft.confidence < self._confidence_min:
            return GatewayDecision(False, "low_confidence")

        # 4. Staleness ------------------------------------------------------
        age_s = (now - draft.observed_at).total_seconds()
        if age_s > self._staleness_ttl_s:
            return GatewayDecision(False, "stale")

        # 5. Evidence -------------------------------------------------------
        valid_urls = [u for u in draft.evidence_urls if _is_well_formed_url(u)]
        if not valid_urls:
            return GatewayDecision(False, "no_evidence")

        # 6. Idempotency ----------------------------------------------------
        dedup_key = compute_dedup_key(draft)
        if self._seen.seen(dedup_key):
            return GatewayDecision(False, "duplicate")

        # 7. Rate limit -----------------------------------------------------
        rl_symbol = draft.symbols[0] if draft.symbols else _GLOBAL_SYMBOL
        rl_key = f"{rl_symbol}:{draft.event_type.value}"
        if not self._rate_limiter.allow(rl_key, now):
            return GatewayDecision(False, "rate_limited")

        # Accept — build the immutable payload.
        self._seen.mark(dedup_key)
        signal = ResearchSignalPayload(
            signal_id=uuid.uuid4().hex,
            event_type=draft.event_type,
            symbols=draft.symbols,
            direction=draft.direction,
            risk_flags=draft.risk_flags,
            sentiment_score=draft.sentiment_score,
            confidence=draft.confidence,
            horizon=draft.horizon,
            summary=draft.summary,
            evidence_urls=valid_urls,
            source=draft.source,
            source_hashes=draft.source_hashes,
            model_id=draft.model_id,
            prompt_version=draft.prompt_version,
            observed_at=draft.observed_at,
            as_of=now,
            dedup_key=dedup_key,
        )
        return GatewayDecision(True, None, signal)
