"""What each advisor turn did and cost: usage records, OpenTelemetry spans, Prometheus metrics.

- Every model call goes through ``MeteredClient``, which records the node that
  made it, the model, tokens, cost and seconds. A turn's calls come back on
  ``AdvisorResult.usage`` and in the HTTP answer.
- ``run_turn`` opens an ``advisor.turn`` span and ``traced_node`` one span per
  node under it, with the route, tool, guards that fired and the prompt
  fingerprint as attributes. Without ``init_tracing`` (``advisor serve
  --tracing``) the spans are no-ops.
- Prometheus counters and histograms, served on ``/metrics``, feed the advisor
  dashboard (``infrastructure/grafana/dashboards/advisor_v1.json``).

The usage ledger lives in a context variable set per turn, so concurrent turns
in one process (the HTTP endpoint) never mix their calls.
"""

from __future__ import annotations

import inspect
import time
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

from opentelemetry.trace import Tracer
from platform_llm.base import LLMClient, LLMResult
from prometheus_client import Counter, Histogram

from advisor_agent.guards import GUARDS

_SECONDS_BUCKETS = (0.25, 0.5, 1, 2, 5, 10, 20, 40, 80, 160)

METRICS: dict[str, Any] = {
    "turns": Counter("advisor_turns", "Advisor turns, by route and outcome.", ["route", "outcome"]),
    "turn_seconds": Histogram("advisor_turn_seconds", "Advisor turn latency.", ["route"], buckets=_SECONDS_BUCKETS),
    "guards": Counter("advisor_guard", "Deterministic guards that fired, by guard.", ["guard"]),
    "llm_tokens": Counter("advisor_llm_tokens", "Model tokens, by node, model and kind.", ["node", "model", "kind"]),
    "llm_cost": Counter("advisor_llm_cost_usd", "Model cost in USD (0 for local models).", ["node", "model"]),
    "llm_seconds": Histogram(
        "advisor_llm_seconds", "Model call latency, by node and model.", ["node", "model"], buckets=_SECONDS_BUCKETS
    ),
}

ROUTES = ("corpus", "live_status", "out_of_scope", "none")
OUTCOMES = ("answered", "refused", "clarify", "error")


def _start_series_at_zero() -> None:
    """Prometheus' increase() ignores the first sample of a new series, so a
    counter born at 1 would hide the first guard that ever fires."""
    for guard in GUARDS:
        METRICS["guards"].labels(guard)
    for route in ROUTES:
        for outcome in OUTCOMES:
            METRICS["turns"].labels(route, outcome)


_start_series_at_zero()


@dataclass(frozen=True, slots=True)
class Call:
    node: str
    model: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    seconds: float


@dataclass(frozen=True, slots=True)
class Usage:
    calls: tuple[Call, ...]
    seconds: float

    @property
    def input_tokens(self) -> int:
        return sum(c.input_tokens for c in self.calls)

    @property
    def output_tokens(self) -> int:
        return sum(c.output_tokens for c in self.calls)

    @property
    def cost_usd(self) -> float:
        return sum(c.cost_usd for c in self.calls)


_calls: ContextVar[list[Call] | None] = ContextVar("advisor_calls", default=None)
_node: ContextVar[str] = ContextVar("advisor_node", default="unknown")


class MeteredClient:
    """An ``LLMClient`` that records every call against the node that made it."""

    def __init__(self, inner: LLMClient) -> None:
        self.inner = inner

    async def structured_call(
        self,
        *,
        system: str,
        user: str,
        tool_name: str,
        input_schema: dict[str, Any],
        model: str,
        max_tokens: int,
    ) -> LLMResult:
        start = time.perf_counter()
        result = await self.inner.structured_call(
            system=system, user=user, tool_name=tool_name, input_schema=input_schema, model=model, max_tokens=max_tokens
        )
        node = _node.get()
        call = Call(
            node, model, result.input_tokens, result.output_tokens, result.cost_usd, time.perf_counter() - start
        )
        if (calls := _calls.get()) is not None:
            calls.append(call)
        METRICS["llm_tokens"].labels(node, model, "input").inc(call.input_tokens)
        METRICS["llm_tokens"].labels(node, model, "output").inc(call.output_tokens)
        METRICS["llm_cost"].labels(node, model).inc(call.cost_usd)
        METRICS["llm_seconds"].labels(node, model).observe(call.seconds)
        return result


def traced_node(name: str, fn: Callable[..., Any], tracer: Tracer) -> Callable[..., Any]:
    """``fn`` as a graph node that runs in its own span and tags its model calls with ``name``."""

    def _attributes(span: Any) -> None:
        span.set_attribute("advisor.node", name)

    if inspect.iscoroutinefunction(fn):

        async def run_async(state: Any) -> Any:
            token = _node.set(name)
            try:
                with tracer.start_as_current_span(f"advisor.{name}", set_status_on_exception=False) as span:
                    _attributes(span)
                    out = await fn(state)
                    _tag_calls(span, name)
                    return out
            finally:
                _node.reset(token)

        return run_async

    def run_sync(state: Any) -> Any:
        token = _node.set(name)
        try:
            # clarify raises LangGraph's interrupt on purpose: not an error
            with tracer.start_as_current_span(f"advisor.{name}", set_status_on_exception=False) as span:
                _attributes(span)
                return fn(state)
        finally:
            _node.reset(token)

    return run_sync


def _tag_calls(span: Any, node: str) -> None:
    calls = [c for c in (_calls.get() or []) if c.node == node]
    if calls:
        span.set_attribute("llm.model", calls[-1].model)
        span.set_attribute("llm.input_tokens", sum(c.input_tokens for c in calls))
        span.set_attribute("llm.output_tokens", sum(c.output_tokens for c in calls))


def _outcome(result: Any) -> str:
    if result.error:
        return "error"
    if result.clarification:
        return "clarify"
    if result.answer is not None and result.answer.refused:
        return "refused"
    return "answered"


async def run_turn(
    tracer: Tracer,
    fingerprint: str,
    invoke: Callable[[], Awaitable[Any]],
    finish: Callable[[Any, Usage, str | None], Any],
) -> Any:
    """Run one turn under an ``advisor.turn`` span, with its own usage ledger, and record its metrics.

    ``invoke`` runs the graph; ``finish(state, usage, trace_id)`` builds the result.
    """
    calls: list[Call] = []
    token = _calls.set(calls)
    start = time.perf_counter()
    try:
        with tracer.start_as_current_span("advisor.turn") as span:
            span.set_attribute("advisor.prompts", fingerprint)
            state = await invoke()
            context = span.get_span_context()
            trace_id = format(context.trace_id, "032x") if context.is_valid else None
            result = finish(state, Usage(tuple(calls), time.perf_counter() - start), trace_id)
            guards = tuple(g for g in GUARDS if g in result.trajectory)
            route = result.route or "none"
            span.set_attribute("advisor.route", route)
            span.set_attribute("advisor.outcome", _outcome(result))
            span.set_attribute("advisor.guards", guards)
            if result.tool:
                span.set_attribute("advisor.tool", result.tool)
    finally:
        _calls.reset(token)
    METRICS["turns"].labels(route, _outcome(result)).inc()
    METRICS["turn_seconds"].labels(route).observe(result.usage.seconds)
    for guard in guards:
        METRICS["guards"].labels(guard).inc()
    return result
