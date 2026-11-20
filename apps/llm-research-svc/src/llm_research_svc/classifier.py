"""Event classifier: classify → self-critique, with deterministic tightening.

Two LLM passes:

1. **classify** — read the event, emit a structured reduce-only assessment.
2. **self-critique** — a second pass that can only *tighten*: lower confidence
   and/or neutralize direction. The tightening is enforced **in code**
   (``min(confidence)``, forced NEUTRAL), never trusted to the model — so even
   a mis-behaving critique cannot make a signal more aggressive.

Everything the classifier emits is reduce-only by type
(:class:`~platform_events.payloads.research.ResearchDirection` has no bullish
member; :class:`~platform_events.payloads.research.ResearchRiskFlag` is a
reduce-only vocabulary).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field

from llm_research_svc.llm.base import LLMClient, LLMResult
from llm_research_svc.llm.cache import Cache, make_cache_key
from llm_research_svc.models import EventCandidate, ResearchSignalDraft
from llm_research_svc.observability import llm_calls_total, llm_cost_usd_total
from platform_events.payloads.research import (
    ResearchDirection,
    ResearchEventType,
    ResearchHorizon,
    ResearchRiskFlag,
)
from platform_observability import get_logger

logger = get_logger(__name__)

_CLASSIFY_TOOL = "classify_event_risk"
_CRITIQUE_TOOL = "critique_event_risk"

_SYSTEM = (
    "You are a conservative crypto event-risk classifier for a delta-aware "
    "trading desk. Your ONLY job is to assess DOWNSIDE risk from an event. "
    "You may never recommend opening or increasing exposure — you can only "
    "flag risk that would reduce, pause, or protect existing positions. "
    "Prefer NO_ACTION and low confidence when the event is routine, priced-in, "
    "ambiguous, or not clearly risk-relevant. Always answer via the tool."
)


def _enum_values(enum_cls: type[StrEnum]) -> list[str]:
    return [e.value for e in enum_cls]


def _classify_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "event_type": {"type": "string", "enum": _enum_values(ResearchEventType)},
            "symbols": {"type": "array", "items": {"type": "string"}},
            "direction": {"type": "string", "enum": _enum_values(ResearchDirection)},
            "risk_flags": {
                "type": "array",
                "items": {"type": "string", "enum": _enum_values(ResearchRiskFlag)},
                "minItems": 1,
            },
            "sentiment_score": {"type": "number", "minimum": -1, "maximum": 1},
            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
            "horizon": {"type": "string", "enum": _enum_values(ResearchHorizon)},
            "summary": {"type": "string"},
        },
        "required": [
            "event_type",
            "direction",
            "risk_flags",
            "sentiment_score",
            "confidence",
            "horizon",
            "summary",
        ],
    }


def _critique_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
            "neutralize": {"type": "boolean"},
            "risk_flags": {
                "type": "array",
                "items": {"type": "string", "enum": _enum_values(ResearchRiskFlag)},
                "minItems": 1,
            },
            "note": {"type": "string"},
        },
        "required": ["confidence", "neutralize", "risk_flags", "note"],
    }


class ClassificationResult(BaseModel):
    event_type: ResearchEventType
    symbols: list[str] = Field(default_factory=list)
    direction: ResearchDirection
    risk_flags: list[ResearchRiskFlag] = Field(min_length=1)
    sentiment_score: float = Field(ge=-1.0, le=1.0)
    confidence: float = Field(ge=0.0, le=1.0)
    horizon: ResearchHorizon
    summary: str


class CritiqueResult(BaseModel):
    confidence: float = Field(ge=0.0, le=1.0)
    neutralize: bool
    risk_flags: list[ResearchRiskFlag] = Field(min_length=1)
    note: str = ""


@dataclass(frozen=True, slots=True)
class ClassifyResult:
    """A classifier pass's output plus the LLM calls that produced it.

    ``calls`` holds one audit record per *real* (cache-miss) LLM invocation —
    the runner persists these to ``research.llm_calls`` against the published
    signal, so a non-deterministic model becomes a reproducible, auditable
    function of its inputs. ``draft`` is ``None`` on model/parse failure
    (fail-soft); ``calls`` still carries whatever completed before the failure.
    """

    draft: ResearchSignalDraft | None
    calls: list[dict[str, Any]]


def _call_record(
    *, tag: str, request: str, result: LLMResult, prompt_version: str, source_hashes: list[str]
) -> dict[str, Any]:
    """Build one ``research.llm_calls`` audit row from a raw LLM result."""
    return {
        "tag": tag,
        "model_id": result.model_id,
        "prompt_version": prompt_version,
        "source_hashes": list(source_hashes),
        "request": request,
        "response": result.data,
        "input_tokens": result.input_tokens,
        "output_tokens": result.output_tokens,
        "cost_usd": result.cost_usd,
    }


def _candidate_prompt(candidate: EventCandidate) -> str:
    hint = candidate.event_type_hint.value if candidate.event_type_hint else "unknown"
    return (
        f"Source: {candidate.source}\n"
        f"Type hint: {hint}\n"
        f"Symbols hint: {', '.join(candidate.symbols) or 'none'}\n"
        f"Observed at: {candidate.observed_at.isoformat()}\n"
        f"Title: {candidate.title}\n"
        f"Body: {candidate.body}\n"
        f"Structured data: {candidate.extra}\n"
    )


class EventClassifier:
    """classify → self-critique → :class:`ResearchSignalDraft`."""

    def __init__(
        self,
        *,
        llm: LLMClient,
        cache: Cache,
        classify_model: str,
        critique_model: str,
        prompt_version: str,
        max_tokens: int = 1024,
        cache_ttl_s: int = 7 * 24 * 3600,
    ) -> None:
        self._llm = llm
        self._cache = cache
        self._classify_model = classify_model
        self._critique_model = critique_model
        self._prompt_version = prompt_version
        self._max_tokens = max_tokens
        self._cache_ttl_s = cache_ttl_s

    async def classify(self, candidate: EventCandidate) -> ClassifyResult:
        """Classify + critique. ``draft`` is None on model/parse failure (fail-soft).

        Returns a :class:`ClassifyResult` so the runner can persist the LLM
        calls (``calls``) that produced the signal — the audit trail that makes
        the non-deterministic model reproducible. Calls are collected
        incrementally, so a classify that succeeds before a failing critique
        still surfaces its audit record.
        """
        calls: list[dict[str, Any]] = []
        try:
            classification, classify_call = await self._run_classify(candidate)
            if classify_call is not None:
                calls.append(classify_call)
            critique, critique_call = await self._run_critique(candidate, classification)
            if critique_call is not None:
                calls.append(critique_call)
        except Exception as exc:  # noqa: BLE001 — a bad LLM response must not crash the cycle
            logger.warning(
                "classify_failed",
                source=candidate.source,
                candidate_id=candidate.candidate_id,
                error=str(exc),
                error_type=type(exc).__name__,
            )
            return ClassifyResult(draft=None, calls=calls)

        return ClassifyResult(draft=self._merge(candidate, classification, critique), calls=calls)

    async def _run_classify(self, candidate: EventCandidate) -> tuple[ClassificationResult, dict[str, Any] | None]:
        """Return the classification and its audit record (None on a cache hit)."""
        key = make_cache_key(
            model_id=self._classify_model,
            prompt_version=self._prompt_version,
            source_hashes=candidate.source_hashes,
            tag="classify",
        )
        data = await self._cache.get(key)
        if data is not None:
            return ClassificationResult.model_validate(data), None

        prompt = _candidate_prompt(candidate)
        result = await self._llm.structured_call(
            system=_SYSTEM,
            user=prompt,
            tool_name=_CLASSIFY_TOOL,
            input_schema=_classify_schema(),
            model=self._classify_model,
            max_tokens=self._max_tokens,
        )
        await self._cache.set(key, result.data, self._cache_ttl_s)
        self._meter(result)
        record = _call_record(
            tag="classify",
            request=prompt,
            result=result,
            prompt_version=self._prompt_version,
            source_hashes=candidate.source_hashes,
        )
        return ClassificationResult.model_validate(result.data), record

    async def _run_critique(
        self, candidate: EventCandidate, classification: ClassificationResult
    ) -> tuple[CritiqueResult, dict[str, Any] | None]:
        """Return the critique and its audit record (None on a cache hit)."""
        key = make_cache_key(
            model_id=self._critique_model,
            prompt_version=self._prompt_version,
            source_hashes=candidate.source_hashes,
            tag="critique",
        )
        data = await self._cache.get(key)
        if data is not None:
            return CritiqueResult.model_validate(data), None

        prompt = (
            f"{_candidate_prompt(candidate)}\n"
            f"Initial assessment: {classification.model_dump(mode='json')}\n\n"
            "Critique it. You may ONLY tighten: lower confidence if the "
            "initial call was overconfident, and set neutralize=true if the "
            "event is routine/priced-in/ambiguous. Never raise confidence."
        )
        result = await self._llm.structured_call(
            system=_SYSTEM,
            user=prompt,
            tool_name=_CRITIQUE_TOOL,
            input_schema=_critique_schema(),
            model=self._critique_model,
            max_tokens=self._max_tokens,
        )
        await self._cache.set(key, result.data, self._cache_ttl_s)
        self._meter(result)
        record = _call_record(
            tag="critique",
            request=prompt,
            result=result,
            prompt_version=self._prompt_version,
            source_hashes=candidate.source_hashes,
        )
        return CritiqueResult.model_validate(result.data), record

    @staticmethod
    def _meter(result: LLMResult) -> None:
        """Count a real (cache-miss) LLM call + its cost on the Prometheus meters."""
        llm_calls_total.labels(model_id=result.model_id, outcome="ok").inc()
        llm_cost_usd_total.inc(result.cost_usd)

    def _merge(
        self,
        candidate: EventCandidate,
        classification: ClassificationResult,
        critique: CritiqueResult,
    ) -> ResearchSignalDraft:
        """Combine the two passes with strictly-monotonic tightening."""
        # Confidence can only go DOWN — enforced regardless of what critique says.
        final_confidence = min(classification.confidence, critique.confidence)

        if critique.neutralize:
            direction = ResearchDirection.NEUTRAL
            risk_flags = [ResearchRiskFlag.NO_ACTION]
        else:
            direction = classification.direction
            risk_flags = critique.risk_flags

        symbols = classification.symbols or candidate.symbols

        return ResearchSignalDraft(
            event_type=classification.event_type,
            symbols=symbols,
            direction=direction,
            risk_flags=risk_flags,
            sentiment_score=classification.sentiment_score,
            confidence=final_confidence,
            horizon=classification.horizon,
            summary=classification.summary,
            evidence_urls=candidate.evidence_urls,
            source=candidate.source,
            source_hashes=candidate.source_hashes,
            observed_at=candidate.observed_at,
            model_id=self._classify_model,
            prompt_version=self._prompt_version,
        )
