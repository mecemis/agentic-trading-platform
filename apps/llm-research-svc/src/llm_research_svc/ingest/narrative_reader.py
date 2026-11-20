"""Read-only ingestion from ``narrative.observations``.

narrative-svc already ingests token unlocks, listings, ETF flows, and
stablecoin metrics into an append-only bitemporal store. This adapter reads
recent rows (never writes) and turns event-like metrics into
:class:`EventCandidate` objects for the LLM to classify.

The metric→event-type mapping lives in :data:`DEFAULT_METRIC_RULES`; it must
stay reconciled with the adapter metric names in
``apps/narrative-svc/src/narrative_svc/adapters/``. Today the unlock metrics
(``unlock_next_ts`` / ``unlock_30d_tokens``) are wired concretely; other
structured event types are added here as their metrics are confirmed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from llm_research_svc.ingest.normalizer import content_hash
from llm_research_svc.models import EventCandidate
from platform_events.payloads.research import ResearchEventType
from platform_observability import get_logger

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class MetricRule:
    """Maps a set of observation metrics to a research event type."""

    metrics: frozenset[str]
    event_type: ResearchEventType
    evidence_base: str  # canonical URL prefix, e.g. https://defillama.com/unlocks


DEFAULT_METRIC_RULES: tuple[MetricRule, ...] = (
    MetricRule(
        metrics=frozenset({"unlock_next_ts", "unlock_30d_tokens"}),
        event_type=ResearchEventType.TOKEN_UNLOCK,
        evidence_base="https://defillama.com/unlocks",
    ),
)

# Minimal gecko-id -> platform-symbol map for the common majors. Unknown ids
# yield empty symbols and let the LLM infer from context.
DEFAULT_SYMBOL_MAP: dict[str, list[str]] = {
    "bitcoin": ["BTC-USDT"],
    "ethereum": ["ETH-USDT"],
    "solana": ["SOL-USDT"],
    "binancecoin": ["BNB-USDT"],
    "dogecoin": ["DOGE-USDT"],
    "avalanche-2": ["AVAX-USDT"],
    "cardano": ["ADA-USDT"],
}


@dataclass
class _Group:
    source: str
    entity_id: str
    observed_at: Any
    metrics: dict[str, float] = field(default_factory=dict)
    meta: dict[str, Any] = field(default_factory=dict)


def rows_to_candidates(
    rows: list[Any],
    *,
    rules: tuple[MetricRule, ...] = DEFAULT_METRIC_RULES,
    symbol_map: dict[str, list[str]] | None = None,
) -> list[EventCandidate]:
    """Pure transform: observation rows -> event candidates.

    Rows must expose ``source, entity_id, metric, value, observed_at, meta``.
    Rows are grouped by (source, entity_id, observed_at); a group becomes a
    candidate iff its metrics match a rule.
    """
    symbol_map = symbol_map if symbol_map is not None else DEFAULT_SYMBOL_MAP

    groups: dict[tuple[str, str, Any], _Group] = {}
    for row in rows:
        key = (row.source, row.entity_id, row.observed_at)
        grp = groups.get(key)
        if grp is None:
            grp = _Group(source=row.source, entity_id=row.entity_id, observed_at=row.observed_at)
            groups[key] = grp
        grp.metrics[row.metric] = row.value
        if getattr(row, "meta", None):
            grp.meta.update(row.meta)

    candidates: list[EventCandidate] = []
    for grp in groups.values():
        rule = _match_rule(set(grp.metrics), rules)
        if rule is None:
            continue
        symbols = symbol_map.get(grp.entity_id, [])
        evidence_url = grp.meta.get("url") or f"{rule.evidence_base}/{grp.entity_id}"
        observed_iso = grp.observed_at.isoformat()
        candidates.append(
            EventCandidate(
                candidate_id=f"{grp.source}:{grp.entity_id}:{observed_iso}",
                title=f"{rule.event_type.value} for {grp.entity_id}",
                body=_describe(rule.event_type, grp),
                source=grp.source,
                observed_at=grp.observed_at,
                evidence_urls=[evidence_url],
                source_hashes=[content_hash(grp.entity_id, str(sorted(grp.metrics.items())), observed_iso)],
                event_type_hint=rule.event_type,
                symbols=symbols,
                extra={**grp.metrics, "meta": grp.meta},
            )
        )
    return candidates


def _match_rule(metrics: set[str], rules: tuple[MetricRule, ...]) -> MetricRule | None:
    for rule in rules:
        if metrics & rule.metrics:
            return rule
    return None


def _describe(event_type: ResearchEventType, grp: _Group) -> str:
    parts = ", ".join(f"{k}={v}" for k, v in sorted(grp.metrics.items()))
    return f"{event_type.value} event for {grp.entity_id}: {parts}"


class NarrativeObservationReader:
    """Read-only adapter over ``narrative.observations``."""

    name = "narrative_reader"

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        lookback_hours: int = 48,
        rules: tuple[MetricRule, ...] = DEFAULT_METRIC_RULES,
        symbol_map: dict[str, list[str]] | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._lookback_hours = lookback_hours
        self._rules = rules
        self._symbol_map = symbol_map
        self._all_metrics = sorted({m for r in rules for m in r.metrics})

    async def fetch(self) -> list[EventCandidate]:
        """Query recent event-like observations. Fail-soft -> [] on error."""
        try:
            async with self._session_factory() as session:
                result = await session.execute(
                    text(
                        """
                        SELECT source, entity_id, metric, value, observed_at, meta
                        FROM narrative.observations
                        WHERE metric = ANY(:metrics)
                          AND observed_at > NOW() - make_interval(hours => :lookback)
                        ORDER BY observed_at DESC
                        """
                    ),
                    {"metrics": self._all_metrics, "lookback": self._lookback_hours},
                )
                rows = list(result)
        except Exception as exc:  # noqa: BLE001 — a source failure must not kill the cycle
            logger.warning("narrative_reader_query_failed", error=str(exc), error_type=type(exc).__name__)
            return []

        return rows_to_candidates(rows, rules=self._rules, symbol_map=self._symbol_map)
